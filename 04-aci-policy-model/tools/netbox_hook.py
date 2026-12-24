#!/usr/bin/env python
"""8-17 NetBox 변경 → 자동 배포 (SoT 가 주도하는 GitOps).

NetBox Event Rule(ipam.prefix · ipam.vlan 생성/수정/삭제) → 웹훅 → 이 수신기(서버 B :8765) →
  1 끌어오기 : NetBox → 테넌트(자원) + prefix 의 epg 필드(EPG 소속). 계약은 git(policy/aci.yml) 그대로
  2 검사     : lab5 규칙 + lab8 규칙
  3 영향     : 지금 정책과 비교 (analysis.diff) + SoT 위험 (EPG 소속 바뀜 · 네트워크 삭제)
  4 판정     : 오류 → 거부 / 위험 → 보류 (사람 승인 = 8-7 의 risk-approved) / 그 밖 → 자동 배포
  5 배포     : 시험 호스트 방화벽(8-1) 규칙이 바뀌면 다시 적용 → probe 재검증 → 8-9 기준 스냅샷 갱신
  6 되알림   : 바뀐 NetBox 객체에 저널(성공·경고·위험) 남김
나눔: NetBox = 자원 + EPG 소속, git = 계약 (8-10 과 같음)

사용: python tools/netbox_hook.py serve            (서버 B 에서, 수신기)
      python tools/netbox_hook.py rule [url]       (NetBox 에 웹훅 + Event Rule 만들기)
      python tools/netbox_hook.py demo             (맥에서: 시나리오 두 개 → 저널 확인 → 원복)
결과: out/netbox_hook.md
"""
import copy
import datetime
import http.server
import json
import os
import queue
import sys
import threading
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
sys.path.insert(0, HERE)
import analysis as A  # noqa: E402
import compile as C  # noqa: E402
import model as M  # noqa: E402
import netbox_sync as NS  # noqa: E402

POLICY = os.path.join(LAB8, "policy", "aci.yml")
WORK = os.path.join(LAB8, "out", "gitops")
LOG = os.path.join(LAB8, "out", "netbox_hook.md")
DEPLOY_TENANT = "TN-DAEHAN-PAY"     # 시험 호스트가 있는 테넌트 (8-1)
PORT = 8765


def log(lines):
    new = not os.path.exists(LOG)
    with open(LOG, "a") as f:
        if new:
            f.write("# 8-17 NetBox 변경 → 자동 배포 기록\n\n")
        f.write("\n".join(lines) + "\n\n")
    print("\n".join(lines), flush=True)


# ---------------------------------------------------------------------
def membership(nb):
    """{(테넌트, 네트워크): epg} — prefix 의 epg 필드"""
    out = {}
    for p in nb.all("/api/ipam/prefixes/"):
        epg = (p.get("custom_fields") or {}).get("epg")
        if epg and p.get("tenant") and p.get("vlan"):
            out[(p["tenant"]["name"], p["vlan"]["name"])] = epg
    return out


def candidate(nb):
    """NetBox 내용으로 후보 정책 파일을 만들고 경로를 돌려줌"""
    os.makedirs(WORK, exist_ok=True)
    tenants = NS.pull(nb)
    tfile = os.path.join(WORK, "tenants_candidate.yml")
    yaml.safe_dump({"version": 1, **{k: v for k, v in yaml.safe_load(open(_base_path())).items() if k != "tenants"},
                    "tenants": tenants}, open(tfile, "w"), allow_unicode=True, sort_keys=False, width=140)
    raw = yaml.safe_load(open(POLICY))
    raw["base"] = os.path.relpath(tfile, os.path.dirname(POLICY))
    raw["inventory"] = os.path.relpath(os.path.join(os.path.dirname(POLICY), raw["inventory"]), os.path.dirname(POLICY))
    mem = membership(nb)
    in_nb = {t["name"] for t in tenants}
    for t, tp in raw["policies"].items():
        if t not in in_nb:
            continue          # add_tenants (lab8 시험용) 은 NetBox 에 없음 → git 그대로
        epgs = {e: [] for e in tp.get("epgs") or {}}
        for (tn, net), e in sorted(mem.items()):
            if tn == t:
                epgs.setdefault(e, []).append(net)
        tp["epgs"] = epgs         # 비어도 EPG 는 남김 (계약이 가리키므로)
    cfile = os.path.join(os.path.dirname(POLICY), ".aci_candidate.yml")
    yaml.safe_dump(raw, open(cfile, "w"), allow_unicode=True, sort_keys=False, width=140)
    return cfile


def snapshot(cfile, tag):
    """후보 정책을 tag 이름으로 굳혀 둠 (tenants 파일까지 따로 복사 — 다음 후보가 덮어쓰지 않게)"""
    raw = yaml.safe_load(open(cfile))
    tsrc = os.path.normpath(os.path.join(os.path.dirname(cfile), raw["base"]))
    tdst = os.path.join(WORK, f"tenants_{tag}.yml")
    open(tdst, "w").write(open(tsrc).read())
    raw["base"] = os.path.relpath(tdst, os.path.dirname(POLICY))
    dst = os.path.join(os.path.dirname(POLICY), f".aci_{tag}.yml")
    yaml.safe_dump(raw, open(dst, "w"), allow_unicode=True, sort_keys=False, width=140)
    return dst


def deployed():
    """마지막으로 배포한 정책 (처음엔 git 정책)"""
    p = os.path.join(os.path.dirname(POLICY), ".aci_deployed.yml")
    return p if os.path.exists(p) else POLICY


def _base_path():
    raw = yaml.safe_load(open(POLICY))
    return os.path.normpath(os.path.join(os.path.dirname(POLICY), raw["base"]))


def sot_risks(m_old, m_new):
    """NetBox 쪽 변경만으로 생기는 위험 (계약 파일은 그대로라 analysis.risks 가 못 봄)"""
    out, info = [], []
    for t in m_old.pol:
        if t not in m_new.pol:
            continue
        old = {n: e for e, ns in (m_old.pol[t].get("epgs") or {}).items() for n in ns}
        new = {n: e for e, ns in (m_new.pol[t].get("epgs") or {}).items() for n in ns}
        for n in sorted(set(old) | set(new)):
            if n in old and n in new and old[n] != new[n]:
                out.append(f"{t}: 네트워크 {n} 의 EPG 가 {old[n]} → {new[n]} 로 바뀜 (그 서브넷의 모든 허용·차단이 바뀜)")
            elif n in old and n not in new:
                out.append(f"{t}: 네트워크 {n} 이 EPG {old[n]} 에서 빠짐 (whitelist 에서 모두 차단)")
            elif n in new and n not in old:
                info.append(f"{t}: 네트워크 {n} 이 EPG {new[n]} 에 추가됨 (같은 EPG 계약을 그대로 받음)")
        on = {n["name"] for n in m_old.nets(t).values()}
        nn = {n["name"] for n in m_new.nets(t).values()}
        for n in sorted(on - nn):
            out.append(f"{t}: 네트워크 {n} 삭제")
    return out, info


def host_rules_all(m):
    return {e: C.host_rules(m, DEPLOY_TENANT, e) for e in m.epgs(DEPLOY_TENANT, external=False)}


def _otype(ev):
    """NetBox 4.x 웹훅 본문은 object_type ("ipam.prefix"), 옛 형식은 model ("prefix")"""
    if ev.get("object_type"):
        return ev["object_type"]
    m = ev.get("model")
    return {"prefix": "ipam.prefix", "vlan": "ipam.vlan", "tenant": "tenancy.tenant"}.get(m) if m else None


def journal(nb, events, kind, text):
    seen = set()
    ten = nb.one("/api/tenancy/tenants/", slug="tn-daehan-pay")
    if ten:     # 테넌트에는 항상 (삭제된 객체에는 저널을 달 수 없어서)
        events = list(events) + [{"object_type": "tenancy.tenant", "event": "updated", "data": {"id": ten["id"]}}]
    for ev in events:
        key = (_otype(ev), (ev.get("data") or {}).get("id"))
        if None in key or key in seen or ev.get("event") == "deleted":
            continue
        seen.add(key)
        obj = key[0]
        try:
            nb._raw("POST", "/api/extras/journal-entries/",
                    {"assigned_object_type": obj, "assigned_object_id": key[1], "kind": kind, "comments": text})
        except SystemExit as e:
            print("저널 실패:", e)


def pipeline(events, force=False):
    import lab_endpoints as LE
    import remediate as R
    t0 = time.time()
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    what = sorted({f"{e.get('event')} {_otype(e) or e.get('model')} {(e.get('data') or {}).get('display') or (e.get('data') or {}).get('prefix') or ''}"
                   for e in events})
    nb = NS.NetBox()
    try:
        cfile = candidate(nb)
        m_old, m_new = M.Model(deployed()), M.Model(cfile)
        E, W = M.validate(m_new)
        risky, info = sot_risks(m_old, m_new)
        try:
            d = A.diff(m_old, m_new)
            risky += d["risks"]
        except Exception as e:      # noqa: BLE001
            d = dict(opened=[], closed=[], devices=[])
            E.append(f"영향 계산 실패: {type(e).__name__} {e}")
        L = [f"## {ts} · NetBox 변경 {len(events)}건", ""] + [f"- 받은 이벤트: {w}" for w in what]
        L += [f"- 검사: 오류 {len(E)} · 경고 {len(W)}"] + [f"  - {x}" for x in E[:5]]
        L += [f"- 영향: 새로 열림 {len(d['opened'])} · 닫힘 {len(d['closed'])} · 장비 설정 바뀜 {len(d['devices'])}대"]
        L += [f"  - {x}" for x in info] + [f"  - ⚠ {x}" for x in risky]
        if E:
            verdict, kind = "거부 (정책 검사 오류)", "danger"
        elif risky and not force:
            verdict, kind = "보류 — 위험 변경, 사람 승인 필요 (8-7 risk-approved · POST /approve)", "warning"
        else:
            if risky:
                L += ["- 사람 승인으로 진행 (/approve)"]
            old_r, new_r = host_rules_all(m_old), host_rules_all(m_new)
            changed = {e: (len(old_r.get(e, [])), len(new_r[e])) for e in new_r if old_r.get(e) != new_r[e]}
            if not changed:
                snapshot(cfile, "deployed")
                verdict, kind = "통과 — 배포할 것 없음 (시험 호스트 규칙 같음)", "info"
            else:
                L += [f"- 배포: {DEPLOY_TENANT} 시험 호스트 규칙 바뀜 " + ", ".join(f"{e} {a}→{b}줄" for e, (a, b) in changed.items())]
                LE.apply(m_new)
                pr = LE.probe(m_new)
                ok = sum(1 for p in pr if p["expected"] == p["got"])
                L += [f"- 재검증: probe {ok}/{len(pr)} 기대값 일치"]
                if ok == len(pr):
                    R.golden_save(m_new)
                    snapshot(cfile, "deployed")
                    L += ["- 8-9 기준 스냅샷 갱신 (이제 이 상태가 '원하는 상태')"]
                    verdict, kind = "자동 배포 완료", "success"
                else:
                    LE.apply(m_old)
                    verdict, kind = "배포 뒤 재검증 실패 → 이전 규칙으로 되돌림", "danger"
        L += [f"- **판정: {verdict}** ({time.time() - t0:.1f}초)"]
        log(L)
        journal(nb, events, kind, "lab8 파이프라인: " + verdict + "\n\n" + "\n".join(L[2:]))
        json.dump(dict(time=ts, events=what, verdict=verdict, risky=risky, info=info, errors=E),
                  open(os.path.join(WORK, "last.json"), "w"), ensure_ascii=False, indent=1)
    finally:
        nb.close()


# ---------------------------------------------------------------------
Q = queue.Queue()


class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
            if self.path.startswith("/approve"):
                body = {"event": "approve", "model": "사람 승인", "data": {}, "_force": True}
            Q.put(body)
            self.send_response(200)
        except ValueError:
            self.send_response(400)
        self.end_headers()

    def log_message(self, *a):
        pass


def worker():
    while True:
        evs = [Q.get()]
        time.sleep(4)                  # 몰아서 온 변경(VLAN·prefix·IP)을 한 번에
        while not Q.empty():
            evs.append(Q.get())
        try:
            pipeline(evs, force=any(e.get("_force") for e in evs))
        except BaseException as e:     # noqa: BLE001  수신기는 죽지 않게
            log([f"## 파이프라인 오류: {type(e).__name__} {e}"])


def serve():
    threading.Thread(target=worker, daemon=True).start()
    print(f"수신 대기 :{PORT}", flush=True)
    http.server.ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()


def rule(url):
    nb = NS.NetBox()
    try:
        wh, st = nb.ensure("/api/extras/webhooks/", {"name": "lab8-gitops"},
                           {"name": "lab8-gitops", "payload_url": url, "http_method": "POST",
                            "http_content_type": "application/json", "ssl_verification": False})
        er, st2 = nb.ensure("/api/extras/event-rules/", {"name": "lab8-gitops"},
                            {"name": "lab8-gitops", "object_types": ["ipam.prefix", "ipam.vlan"], "enabled": True,
                             "event_types": ["object_created", "object_updated", "object_deleted"],
                             "action_type": "webhook", "action_object_type": "extras.webhook", "action_object_id": wh["id"]})
        print("웹훅", st, wh["id"], "· Event Rule", st2, er["id"], "→", url)
    finally:
        nb.close()


# ---------------------------------------------------------------------
def wait_journal(nb, obj, oid, after, timeout=150):
    end = time.time() + timeout
    while time.time() < end:
        js = [j for j in nb.all("/api/extras/journal-entries/", assigned_object_type=obj, assigned_object_id=oid)
              if j["created"] > after]
        if js:
            return js[-1]
        time.sleep(5)
    return None


def demo():
    nb = NS.NetBox()
    out = ["## 시연", ""]
    try:
        ten = nb.one("/api/tenancy/tenants/", slug="tn-daehan-pay")
        vrf = nb.one("/api/ipam/vrfs/", name="TN-DAEHAN-PAY")
        site_b = nb.one("/api/dcim/sites/", slug="site-b")
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        print("시나리오 1: NetBox 에 PAY-WEB2 (VLAN 223, 10.2.223.1/24, epg=web) 추가")
        vl = nb._raw("POST", "/api/ipam/vlans/", {"vid": 223, "name": "PAY-WEB2", "tenant": ten["id"], "status": "active",
                                                  "custom_fields": {"vni": 10223, "mfo_sites": "B", "mfo_order": 698}})
        ip = nb._raw("POST", "/api/ipam/ip-addresses/", {"address": "10.2.223.1/24", "vrf": vrf["id"], "tenant": ten["id"],
                                                         "role": "anycast", "status": "active"})
        pf = nb._raw("POST", "/api/ipam/prefixes/", {"prefix": "10.2.223.0/24", "vrf": vrf["id"], "tenant": ten["id"], "vlan": vl["id"],
                                                     "status": "active", "scope_type": "dcim.site", "scope_id": site_b["id"],
                                                     "custom_fields": {"epg": "web"}})
        j1 = wait_journal(nb, "ipam.prefix", pf["id"], now)
        out += ["### 1. 네트워크 추가 (낮은 위험)", "", f"- 저널: {j1['kind'] if j1 else '없음'}", "", "```",
                (j1 or {}).get("comments", "(시간 안에 저널 없음)"), "```", ""]
        time.sleep(3)
        db = nb.one("/api/ipam/prefixes/", prefix="10.2.221.0/24")
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        print("시나리오 2: PAY-DB 서브넷의 epg 를 db → web 으로 (EPG 소속 변경)")
        nb._raw("PATCH", f"/api/ipam/prefixes/{db['id']}/", {"custom_fields": {"epg": "web"}})
        j2 = wait_journal(nb, "ipam.prefix", db["id"], now)
        out += ["### 2. EPG 소속 변경 (위험)", "", f"- 저널: {j2['kind'] if j2 else '없음'}", "", "```",
                (j2 or {}).get("comments", "(시간 안에 저널 없음)"), "```", ""]
        print("원복 1: PAY-DB epg=db (보류됐던 변경 되돌림)")
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        nb._raw("PATCH", f"/api/ipam/prefixes/{db['id']}/", {"custom_fields": {"epg": "db"}})
        j3 = wait_journal(nb, "ipam.prefix", db["id"], now)
        out += ["### 3. EPG 소속 원복", "", f"- 저널: {j3['kind'] if j3 else '없음'}", "", "```",
                (j3 or {}).get("comments", "(시간 안에 저널 없음)"), "```", ""]
        time.sleep(3)
        print("원복 2: PAY-WEB2 삭제 (네트워크 삭제 = 위험 → 보류 예상)")
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        nb._raw("DELETE", f"/api/ipam/prefixes/{pf['id']}/")
        nb._raw("DELETE", f"/api/ipam/ip-addresses/{ip['id']}/")
        nb._raw("DELETE", f"/api/ipam/vlans/{vl['id']}/")
        j4 = wait_journal(nb, "tenancy.tenant", ten["id"], now)
        out += ["### 4. 네트워크 삭제 (위험)", "", f"- 저널: {j4['kind'] if j4 else '없음'}", "", "```",
                (j4 or {}).get("comments", "(시간 안에 저널 없음)"), "```", ""]
        print("사람 승인: POST /approve")
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        import subprocess     # 수신기는 서버 B 에서만 받음 (ufw: PNET 만) → 서버 B 안에서 승인 요청
        subprocess.run(["sshpass", "-e", "ssh", "-o", "StrictHostKeyChecking=no", "-o", "LogLevel=ERROR", "ubuntu@10.99.34.113",
                        f"curl -s -X POST http://127.0.0.1:{PORT}/approve -d '{{}}'"], env=dict(os.environ, SSHPASS="CHANGE_ME"),
                       timeout=30)
        j5 = wait_journal(nb, "tenancy.tenant", ten["id"], now)
        out += ["### 5. 사람 승인 뒤 배포", "", f"- 저널: {j5['kind'] if j5 else '없음'}", "", "```",
                (j5 or {}).get("comments", "(시간 안에 저널 없음)"), "```", ""]
    finally:
        nb.close()
    with open(LOG.replace(".md", "_demo.md"), "w") as f:
        f.write("# 8-17 NetBox 변경 → 자동 배포 시연\n\n" + "\n".join(out) + "\n")
    print("\n".join(out))


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if act == "serve":
        serve()
    elif act == "rule":
        rule(sys.argv[2] if len(sys.argv) > 2 else f"http://10.99.34.113:{PORT}/netbox")
    elif act == "demo":
        demo()


if __name__ == "__main__":
    main()

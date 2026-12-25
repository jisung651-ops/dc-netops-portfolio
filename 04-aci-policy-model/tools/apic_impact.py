"""8-2 영향 분석 ↔ 진짜 APIC (12/25).
바꾸기 전 예측(analysis.diff: 열리는 · 닫히는 통신)을 DevNet ACI Simulator 에서 실제 리프 규칙(zoning rule) 변화와 맞댄다.

  1) 지금 정책(aci.yml) 배포 + 리프 배치 → 리프 101 규칙 찍기
  2) 변경안 적용: 새 객체는 그대로 올리고, 빠진 계약 · 필터 연결은 APIC 에서 찾아 지움
  3) 다시 찍어 규칙 차이 → 예측과 비교 → out/apic_impact.md
  4) 정리 (--keep 이면 남김)

  APIC_URL=… APIC_USER=… APIC_PASS=… python tools/apic_impact.py [policy/aci.yml policy/aci_change_example.yml] [--keep]
"""
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))
import analysis as AN  # noqa: E402
import apic_deploy as D  # noqa: E402
import apic_push as P  # noqa: E402
import model as M  # noqa: E402
import render_apic as RA  # noqa: E402

LAB8 = os.path.join(os.path.dirname(__file__), "..")
PORTNAME = {"http": "80", "https": "443", "dns": "53", "ssh": "22", "smtp": "25", "ftpData": "20", "pop3": "110", "rtsp": "554"}


def norm(f):
    """'tcp/http (출발 dns)' → 'tcp/80 (출발 53)'"""
    # 단어 단위로 바꿈: 문자열 치환이면 https 가 http 에 먼저 걸려 '80s' 가 됨 (8-34 에서 발견)
    return re.sub(r"(/|출발 )([A-Za-z]+)\b", lambda x: x[1] + PORTNAME.get(x[2], x[2]), f)


def snapshot(api, m):
    rows = D.rules(api, m)["nodes"][D.NODES[0]]
    return {(r["vrf"], r["src"], r["dst"], norm(f), r["action"]) for r in rows for f in r["filter"]}


def expected(m, t, cons, prov, svc):
    """흐름 하나 → 리프에 생겨야 할 (정방향, 역방향) 규칙 키"""
    tp = m.pol[t]
    ext = tp.get("external_epgs") or {}
    vrf = RA.PREFIX + t

    def name(e, out):
        if e in ext and "0.0.0.0/0" in str(ext[e]):
            return "(pcTag 15)" if out else f"VRF:{t}"  # 0/0 외부: 나가는 쪽 도착 15, 들어오는 쪽 출발 VRF
        return "외부:" + e if e in ext else e
    proto, _, port = svc.partition("/")
    if proto == "icmp" and "any" not in (cons, prov):  # render_apic: 소비 → 제공 echo, 제공 → 소비 echo-rep
        return ((vrf, name(cons, False), name(prov, True), "icmp echo", "permit"),
                (vrf, name(prov, False), name(cons, True), "icmp echo-rep", "permit"))
    fw = (vrf, name(cons, False), name(prov, True), f"{proto}/{port}" if port else proto, "permit")
    bw = (vrf, name(prov, False), name(cons, True), f"{proto} (출발 {port})" if port else proto, "permit")
    return fw, bw


def apply_change(api, old, new):
    """새 정책 객체를 올리고, 새 정책에 없는 계약 · 계약 연결 · 주제-필터 연결은 APIC 에서 찾아 지움"""
    dele = lambda dn: api.op.open(urllib.request.Request(f"{api.url}/api/mo/{dn}.json", method="DELETE"), timeout=30)  # noqa: E731
    log = []
    for t in new.pol:
        tn = RA.PREFIX + t
        oc = {c["name"]: c for c in old.pol.get(t, {}).get("contracts") or []}
        nc = {c["name"]: c for c in new.pol[t].get("contracts") or []}
        for c in set(oc) - set(nc):
            for cls in ("fvRsCons", "fvRsProv", "vzRsAnyToCons", "vzRsAnyToProv"):
                for x in api.get(f"/api/mo/uni/tn-{tn}.json?query-target=subtree&target-subtree-class={cls}")["imdata"]:
                    a = x[cls]["attributes"]
                    if a.get("tnVzBrCPName") == c:
                        dele(a["dn"])
                        log.append(f"삭제 {a['dn'].replace('uni/', '')}")
            dele(f"uni/tn-{tn}/brc-{c}")
            log.append(f"삭제 계약 {tn}/{c}")
        for c in set(oc) & set(nc):
            gone = set(oc[c].get("filters") or []) - set(nc[c].get("filters") or [])
            for x in api.get(f"/api/mo/uni/tn-{tn}/brc-{c}.json?query-target=subtree&target-subtree-class=vzRsSubjFiltAtt")["imdata"]:
                a = x["vzRsSubjFiltAtt"]["attributes"]
                if a["tnVzFilterName"] in gone:
                    dele(a["dn"])
                    log.append(f"삭제 필터 연결 {tn}/{c}/{a['tnVzFilterName']}")
    r = api.post("/api/mo/uni.json", RA.payload(new, list(new.pol)))
    log.append(f"새 정책 올림 {r['imdata'][:1] or 'OK'}")
    return log


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    po = os.path.join(LAB8, args[0] if args else "policy/aci.yml")
    pn = os.path.join(LAB8, args[1] if len(args) > 1 else "policy/aci_change_example.yml")
    old, new = M.Model(po), M.Model(pn)
    api = P.Apic(os.environ["APIC_URL"], os.environ["APIC_USER"], os.environ["APIC_PASS"])
    pred = AN.diff(old, new)
    print("예측: 열림", pred["opened"], "닫힘", pred["closed"])

    t0 = time.time()
    api.post("/api/mo/uni.json", RA.payload(old, list(old.pol)))
    D.apply(api, old)
    time.sleep(25)
    before = snapshot(api, old)
    print(f"변경 전 규칙 {len(before)}줄")

    log = apply_change(api, old, new)
    D.apply(api, new)  # 새 EPG 가 생겼을 수 있음 (이 예시에는 없음)
    t1 = time.time()
    after = before
    for _ in range(20):  # 리프에 내려갈 때까지 2초마다 다시 찍기 → 반영 시간
        time.sleep(2)
        after = snapshot(api, new)
        if after != before:
            time.sleep(4)
            after2 = snapshot(api, new)
            if after2 == after:
                break
            after = after2
    t_apply = time.time() - t1
    added, removed = after - before, before - after
    print(f"변경 후 규칙 {len(after)}줄 · 추가 {len(added)} · 삭제 {len(removed)} · 반영 {t_apply:.1f}초")

    rows = []
    hit_add, hit_rem = set(), set()
    already = []
    for kind, flows, pool, hit in (("열림", pred["opened"], added, hit_add), ("닫힘", pred["closed"], removed, hit_rem)):
        for (t, c, p, svc) in flows:
            fw, bw = expected(new if kind == "열림" else old, t, c, p, svc)
            # 리프에는 계약마다 역방향 규칙이 있음 → 정책상 '새로 열림'이어도 이미 있던 규칙일 수 있음 (닫힘도 마찬가지)
            same = (fw in before and bw in before) if kind == "열림" else (fw in after and bw in after)
            if same:
                note = "이미 있음 (다른 계약의 역방향 규칙)" if kind == "열림" else "남아 있음 (다른 계약이 허용)"
                already.append((kind, t, c, p, svc))
                rows.append(f"| {kind} | {t} | {c} → {p} | {svc} | ＝ `{fw[1]}→{fw[2]} {fw[3]}` {note} | "
                            f"＝ `{bw[1]}→{bw[2]} {bw[3]}` |")
                continue
            ok_f, ok_b = fw in pool, bw in pool
            hit |= {k for k in (fw, bw) if k in pool}
            rows.append(f"| {kind} | {t} | {c} → {p} | {svc} | {'✓' if ok_f else '✗'} `{fw[1]}→{fw[2]} {fw[3]}` | "
                        f"{'✓' if ok_b else '✗'} `{bw[1]}→{bw[2]} {bw[3]}` |")
    extra = sorted((added - hit_add) | (removed - hit_rem))
    match = all("✗" not in r for r in rows) and not extra

    L = ["# 8-2 영향 분석 ↔ 진짜 APIC (DevNet ACI Simulator)", "",
         "| 항목 | 값 |", "|---|---|",
         f"| 비교 | `{os.path.relpath(po, LAB8)}` → `{os.path.relpath(pn, LAB8)}` |",
         f"| 예측 (장비 없이) | 열림 {len(pred['opened'])} · 닫힘 {len(pred['closed'])} · 위험 {len(pred['risks'])}: {'; '.join(pred['risks'])} |",
         f"| APIC 리프 101 규칙 | 변경 전 {len(before)}줄 → 후 {len(after)}줄 (추가 {len(added)} · 삭제 {len(removed)}) |",
         f"| 반영 시간 | 변경 요청 → 리프 규칙 바뀜까지 약 {t_apply:.0f}초 (2초 간격 측정, 시뮬레이터) |",
         f"| 결과 | {'**예측과 일치** — 예측한 흐름마다 정방향 · 역방향 규칙이 생기거나 사라졌고, 예측 밖 변화 없음' if match else '차이 있음 (아래)'}"
         f"{f' · 단 {len(already)}건은 리프에서 이미 같은 상태 (＝ 표시)' if already else ''} |", "",
         "## 예측한 흐름 → 리프 규칙", "",
         "| 종류 | 테넌트 | 소비 → 제공 | 서비스 | 정방향 규칙 | 역방향 규칙 |", "|---|---|---|---|---|---|"] + rows
    if already:
        L += ["", "## 발견: 정책상 변화 ≠ 리프 변화", "",
              "계약은 한 방향(소비 → 제공)이지만 APIC 는 계약마다 **역방향 규칙**을 같이 내려 보낸다 (무상태 리프).",
              "icmp 처럼 포트가 없는 필터는 역방향 규칙이 정방향과 똑같아서, 반대 방향 계약을 새로 만들어도 리프 규칙은 하나도 안 바뀐다.",
              "우리 리프 ACL(compile.leaf_rules)은 icmp 역방향을 echo-reply 로 좁혀 두어서, 우리 장비에서는 이 변경이 정말 새로 여는 것이 맞다.",
              "→ APIC 에서도 같게 하려면 icmp 필터를 icmpv4T echo / echo-rep 로 나눠야 한다 (지금 render_apic 은 icmp 전체). 예측기는 우리 모델 기준이라 그대로 둠.", ""] + \
             [f"- {k} {t} {c} → {p} {svc}" for (k, t, c, p, svc) in already]
    L += ["", "## 예측 밖 규칙 변화", ""] + ([f"- {'추가' if k in added else '삭제'} `{k}`" for k in extra] or ["없음"])
    L += ["", "## APIC 에 한 변경", ""] + [f"- {x}" for x in log]
    open(os.path.join(LAB8, "out", "apic_impact.md"), "w").write("\n".join(L) + "\n")
    json.dump(dict(pred={k: pred[k] for k in ("opened", "closed", "risks")}, before=sorted(before), after=sorted(after),
                   apply_s=round(t_apply, 1), match=match, already=already, log=log, total_s=round(time.time() - t0)),
              open(os.path.join(LAB8, "out", "apic_impact.json"), "w"), ensure_ascii=False, indent=1)
    print("\n".join(L))

    if "--keep" not in sys.argv:
        api.post("/api/mo/uni.json", RA.payload(new, list(new.pol), delete=True))
        sys.argv = [sys.argv[0], "--delete"]
        D.main()


if __name__ == "__main__":
    main()

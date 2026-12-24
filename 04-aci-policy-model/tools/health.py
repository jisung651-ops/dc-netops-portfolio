#!/usr/bin/env python
"""8-5 테넌트 상태 점수 (ACI Health Score 흉내) — 0~100.

ACI 는 "100 - 폴트 가중치"로 점수를 낸다. 여기서는 우리 시스템에서 얻을 수 있는 네 가지를 폴트로 본다.
  정책   : lab8 검사 오류 -25, 경고 -5
  배포   : MFO 드리프트(콘솔 /api/drift)에서 이 테넌트 VRF·네트워크가 어긋난 장비 칸마다 -10
  장비   : Zabbix 에서 이 테넌트가 올라간 장비의 지금 문제 (심각도 5:-20 4:-15 3:-10 2:-5 1:-2, 합계 최대 -40)
  계약   : 최근 실측(out/verify.json)에서 정책 기대와 다른 항목마다 -15 (실측 없는 테넌트는 해당 없음)

사용: python tools/health.py [policy/aci.yml] [--offline]
결과: out/health.md, out/health.json
"""
import http.cookiejar
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402

ZBX = "http://10.99.34.111/zabbix/api_jsonrpc.php"
MFO = "http://10.99.34.111:8080"
SEV = {5: 20, 4: 15, 3: 10, 2: 5, 1: 2, 0: 0}


def zabbix_problems():
    def call(method, params, tok=None):
        h = {"Content-Type": "application/json-rpc"}
        if tok:
            h["Authorization"] = "Bearer " + tok
        body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
        r = json.load(urllib.request.urlopen(urllib.request.Request(ZBX, body, h), timeout=15))
        if "error" in r:
            raise RuntimeError(r["error"])
        return r["result"]
    tok = call("user.login", {"username": "Admin", "password": "CHANGE_ME"})
    trg = call("trigger.get", {"output": ["description", "priority"], "selectHosts": ["host"], "filter": {"value": 1},
                               "monitored": True, "skipDependent": True, "expandDescription": True}, tok)
    out = {}
    for t in trg:
        for h in t["hosts"]:
            out.setdefault(h["host"], []).append((int(t["priority"]), t["description"]))
    return out


def mfo_drift():
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    h = {"X-MFO": "1", "Content-Type": "application/json"}
    op.open(urllib.request.Request(MFO + "/api/login", json.dumps({"user": "admin", "password": "CHANGE_ME"}).encode(), h), timeout=15)
    return json.load(op.open(urllib.request.Request(MFO + "/api/drift", headers=h), timeout=30))["drift"]


def tenant_devices(m, t):
    devs = set()
    for net in m.nets(t):
        for d, _ in m.leaves_for(t, net):
            devs.add(d["name"])
    for xd in (m.pol[t].get("external_epgs") or {}).values():
        devs |= set((xd.get("l3out") or {}).keys())
    return sorted(devs)


def score(m, t, E, W, drift, zbx, verify):
    faults = []
    for e in [x for x in E if t in x]:
        faults.append(("정책", 25, e))
    for w in [x for x in W if t in x]:
        faults.append(("정책", 5, w))
    deployed = t in [x["name"] for x in m.base.get("tenants") or []]
    if not deployed:
        faults.append(("배포", 0, "lab8 시험 테넌트 — 장비 미배포 (점검 제외)"))
    elif drift is None:
        faults.append(("배포", 0, "MFO 드리프트 조회 못 함 (점검 제외)"))
    else:
        keys = {f"vrf:{t}"} | {f"net:{n}" for n in m.nets(t)}
        for dn, dv in (drift.get("devices") or {}).items():
            for k, cell in (dv.get("cells") or {}).items():
                if k in keys and cell.get("state") not in ("ok", None):
                    faults.append(("배포", 10, f"{dn} {k} = {cell.get('state')}"))
    devs = tenant_devices(m, t) if deployed else []
    zpen = 0
    if zbx is None:
        faults.append(("장비", 0, "Zabbix 조회 못 함 (점검 제외)"))
    for d in devs:
        for sev, desc in (zbx or {}).get(d, []):
            p = min(SEV.get(sev, 0), 40 - zpen)
            zpen += p
            faults.append(("장비", p, f"{d}: {desc} (심각도 {sev})"))
    if verify and t == verify.get("tenant"):
        for r in verify.get("enforced", []):
            if r["expected"] != r["got"]:
                faults.append(("계약", 15, f"{r['src']}→{r['dst']} {r['svc']} 기대 {'허용' if r['expected'] else '차단'} 실측 {'통함' if r['got'] else '막힘'}"))
    val = max(0, 100 - sum(f[1] for f in faults))
    return dict(tenant=t, score=val, devices=devs, faults=faults,
                verified=bool(verify and t == verify.get("tenant")), deployed=deployed)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    m = M.Model(args[0] if args else os.path.join(LAB8, "policy", "aci.yml"))
    E, W = M.validate(m)
    drift = zbx = None
    if "--offline" not in sys.argv:
        try:
            drift = mfo_drift()
        except Exception as e:  # noqa: BLE001
            print("MFO 드리프트 조회 실패:", e)
        try:
            zbx = zabbix_problems()
        except Exception as e:  # noqa: BLE001
            print("Zabbix 조회 실패:", e)
    vp = os.path.join(LAB8, "out", "verify.json")
    verify = json.load(open(vp)) if os.path.exists(vp) else None
    if verify is not None:
        verify.setdefault("tenant", "TN-DAEHAN-PAY")
    res = [score(m, t, E, W, drift, zbx, verify) for t in m.pol]
    L = ["# 테넌트 상태 점수", "", f"- MFO 드리프트: {drift['time'] if drift else '조회 안 함'} · Zabbix: {'조회' if zbx is not None else '조회 안 함'}"
         f" · 실측: {verify['time'] if verify else '없음'}", "",
         "| 테넌트 | 점수 | 관련 장비 | 실측 | 감점 |", "|---|---|---|---|---|"]
    for r in res:
        pen = "<br>".join(f"{c} -{p} {d}" if p else f"{c}: {d}" for c, p, d in r["faults"]) or "-"
        L.append(f"| {r['tenant']} | **{r['score']}** | {', '.join(r['devices']) or '-'} | {'있음' if r['verified'] else '-'} | {pen} |")
    md = "\n".join(L) + "\n"
    os.makedirs(os.path.join(LAB8, "out"), exist_ok=True)
    open(os.path.join(LAB8, "out", "health.md"), "w").write(md)
    json.dump(res, open(os.path.join(LAB8, "out", "health.json"), "w"), ensure_ascii=False, indent=1)
    print(md)


if __name__ == "__main__":
    main()

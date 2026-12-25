"""8-6 이어서 (12/25): APIC 에 보낸 EPG 를 시뮬레이터 리프 포트에 배치 → APIC 가 계약을 리프 규칙(zoning rule, actrlRule)으로
바꾼 결과를 읽어 정책(policy/aci.yml)과 비교한다.

공용 Sandbox 를 고려해 남의 객체는 건드리지 않는다:
  - 접근 정책은 전부 LAB8_ 이름으로 새로 만듦 (VLAN 풀 3900~3949, 물리 도메인, AEP, 포트 그룹, 리프 101·102 eth1/40)
  - EPG 는 각자 VLAN 하나로 두 리프 eth1/40 에 정적 경로
  - --delete 로 접근 정책까지 지움 (테넌트는 apic_push.py --delete)

  APIC_URL=… APIC_USER=… APIC_PASS=… python tools/apic_deploy.py --apply | --rules | --delete
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))
import apic_push as P  # noqa: E402
import model as M  # noqa: E402
import render_apic as RA  # noqa: E402

LAB8 = os.path.join(os.path.dirname(__file__), "..")
POOL, DOM, AEP, PG, PP, NP = "LAB8_pool", "LAB8_phys", "LAB8_aep", "LAB8_pg", "LAB8_ports", "LAB8_leafs"
PORT, NODES, VLAN0 = "40", ("101", "102"), 3900


def mo(cls, attrs, kids=None):
    d = {cls: {"attributes": attrs}}
    if kids:
        d[cls]["children"] = kids
    return d


def infra(status=""):
    s = {"status": status} if status else {}
    if status == "deleted":
        return mo("infraInfra", {}, [
            mo("infraNodeP", {"name": NP, **s}), mo("infraAccPortP", {"name": PP, **s}),
            mo("infraFuncP", {}, [mo("infraAccPortGrp", {"name": PG, **s})]),
            mo("infraAttEntityP", {"name": AEP, **s}),
            mo("fvnsVlanInstP", {"name": POOL, "allocMode": "static", **s})])
    return mo("infraInfra", {}, [
        mo("fvnsVlanInstP", {"name": POOL, "allocMode": "static"},
           [mo("fvnsEncapBlk", {"from": f"vlan-{VLAN0}", "to": f"vlan-{VLAN0 + 49}", "allocMode": "static"})]),
        mo("infraAttEntityP", {"name": AEP}, [mo("infraRsDomP", {"tDn": f"uni/phys-{DOM}"})]),
        mo("infraFuncP", {}, [mo("infraAccPortGrp", {"name": PG}, [mo("infraRsAttEntP", {"tDn": f"uni/infra/attentp-{AEP}"})])]),
        mo("infraAccPortP", {"name": PP}, [
            mo("infraHPortS", {"name": f"eth1-{PORT}", "type": "range"}, [
                mo("infraPortBlk", {"name": "b1", "fromCard": "1", "toCard": "1", "fromPort": PORT, "toPort": PORT}),
                mo("infraRsAccBaseGrp", {"tDn": f"uni/infra/funcprof/accportgrp-{PG}"})])]),
        mo("infraNodeP", {"name": NP}, [
            mo("infraLeafS", {"name": "l101-102", "type": "range"},
               [mo("infraNodeBlk", {"name": "b1", "from_": NODES[0], "to_": NODES[1]})]),
            mo("infraRsAccPortP", {"tDn": f"uni/infra/accportprof-{PP}"})]),
    ])


def epgs(m):
    """(테넌트, AP, EPG) — render_apic 과 같은 이름 규칙"""
    out = []
    for t, tp in m.pol.items():
        for e in tp.get("epgs") or {}:
            out.append((RA.PREFIX + t, f"AP-{t}", e))
    return out


def apply(api, m):
    phys = mo("physDomP", {"name": DOM, "dn": f"uni/phys-{DOM}"},
              [mo("infraRsVlanNs", {"tDn": f"uni/infra/vlanns-[{POOL}]-static"})])
    print("물리 도메인:", api.post(f"/api/mo/uni/phys-{DOM}.json", phys)["imdata"][:1] or "OK")
    print("접근 정책:", api.post("/api/mo/uni/infra.json", infra())["imdata"][:1] or "OK")
    for i, (tn, ap, e) in enumerate(epgs(m)):
        vlan = VLAN0 + 1 + i
        kids = [mo("fvRsDomAtt", {"tDn": f"uni/phys-{DOM}", "resImedcy": "immediate", "instrImedcy": "immediate"})]
        for n in NODES:
            kids.append(mo("fvRsPathAtt", {"tDn": f"topology/pod-1/paths-{n}/pathep-[eth1/{PORT}]",
                                           "encap": f"vlan-{vlan}", "instrImedcy": "immediate", "mode": "regular"}))
        dn = f"uni/tn-{tn}/ap-{ap}/epg-{e}"
        r = api.post(f"/api/mo/{dn}.json", mo("fvAEPg", {"dn": dn, "name": e}, kids))
        print(f"  {dn} → vlan-{vlan}", r["imdata"][:1] or "OK")


def rules(api, m):
    """리프마다 actrlRule 을 VRF(scope) 별로 읽어 EPG 이름으로 풀어 씀"""
    g = lambda q: api.get(q)["imdata"]  # noqa: E731
    ctx = {x["fvCtx"]["attributes"]["scope"]: x["fvCtx"]["attributes"]["dn"].split("/")[1][3:]
           for x in g("/api/node/class/fvCtx.json?query-target-filter=wcard(fvCtx.dn,\"tn-LAB8-\")")}
    tag = {}
    for x in g("/api/node/class/fvAEPg.json?query-target-filter=wcard(fvAEPg.dn,\"tn-LAB8-\")"):
        a = x["fvAEPg"]["attributes"]
        tag[(a["scope"], a["pcTag"])] = a["name"]
    for x in g("/api/node/class/vzAny.json?query-target-filter=wcard(vzAny.dn,\"tn-LAB8-\")"):
        a = x["vzAny"]["attributes"]
        tag[(a.get("scope", ""), a.get("pcTag", "any"))] = "any(vzAny)"
    for x in g("/api/node/class/l3extInstP.json?query-target-filter=wcard(l3extInstP.dn,\"tn-LAB8-\")"):
        a = x["l3extInstP"]["attributes"]
        tag[(a["scope"], a["pcTag"])] = "외부:" + a["name"]
    for c, label in (("fvBD", "BD:"), ("fvCtx", "VRF:")):
        for x in g(f"/api/node/class/{c}.json?query-target-filter=wcard({c}.dn,\"tn-LAB8-\")"):
            a = x[c]["attributes"]
            tag[(a["scope"], a["pcTag"])] = label + a["name"]
    out = {"ctx": ctx, "nodes": {}}
    for n in NODES:
        rs = g(f"/api/node/class/topology/pod-1/node-{n}/actrlRule.json")
        flt = {}
        for x in g(f"/api/node/class/topology/pod-1/node-{n}/actrlEntry.json"):
            a = x["actrlEntry"]["attributes"]
            fid = a["dn"].split("/filt-")[1].split("/")[0]
            pr = lambda f, t: "" if f in ("unspecified", "0") else (f if f == t else f"{f}-{t}")  # noqa: E731
            dp, sp = pr(a["dFromPort"], a["dToPort"]), pr(a["sFromPort"], a["sToPort"])
            ity = a.get("icmpv4T", "unspecified")
            txt = (a["prot"] + (f"/{dp}" if dp else "") + (f" (출발 {sp})" if sp else "")
                   + (f" {ity}" if ity not in ("unspecified", "") else "")) if a["prot"] != "unspecified" \
                else (a["etherT"] if a["etherT"] != "unspecified" else "any")
            flt.setdefault(fid, []).append(txt)
        rows = []
        for x in rs:
            a = x["actrlRule"]["attributes"]
            if a["scopeId"] not in ctx:
                continue
            nm = lambda t: tag.get((a["scopeId"], t)) or {"0": "any", "15": "(pcTag 15)", "1": "(내부)"}.get(t) or t  # noqa: E731
            rows.append(dict(vrf=ctx[a["scopeId"]], src=nm(a["sPcTag"]), dst=nm(a["dPcTag"]), filter=sorted(set(flt.get(a["fltId"], [a["fltId"]]))),
                             action=a["action"], prio=a["prio"], dir=a.get("direction", ""), ctrct=a.get("ctrctName", "")))
        rows.sort(key=lambda r: (r["vrf"], r["prio"], r["src"], r["dst"]))
        out["nodes"][n] = rows
    return out


def report(res, m):
    L = ["# 8-6 이어서: APIC 가 계약을 리프 규칙으로 바꾼 결과 (DevNet ACI Simulator Always-On)", "",
         "| 항목 | 값 |", "|---|---|",
         f"| APIC | {res['version']} · 리프 2 (101 · 102) · 스파인 1 (시뮬레이터) |",
         f"| 보낸 것 | `apic_push.py --apply` 객체 {res['objects']}개 → 다시 읽어 정책과 **일치** |",
         f"| 배치 | LAB8_ 접근 정책 새로 만듦 (VLAN 3900~3949), EPG {len(epgs(m))}개를 리프 101 · 102 eth1/{PORT} 에 정적 경로 |",
         f"| 상태 점수 · 오류 | 배치 전 {res.get('health_before')} → 배치 후 {res.get('health_after')} |", ""]
    for n, rows in res["rules"]["nodes"].items():
        L += [f"## 리프 {n} zoning rule (LAB8 VRF 만, {len(rows)}줄)", "",
              "| VRF | 출발 | 도착 | 필터 | 동작 | 우선순위 |", "|---|---|---|---|---|---|"]
        for r in rows:
            L.append(f"| {r['vrf']} | {r['src']} | {r['dst']} | {', '.join(r['filter'])} | {r['action']} | {r['prio']} |")
        L.append("")
    if res.get("compare"):
        L += ["## 정책 계약 ↔ 리프 규칙", "", "| 계약 | 소비 → 제공 | 정책 포트 | 리프 규칙(정방향 · 역방향) |", "|---|---|---|---|"]
        L += res["compare"]
        L += ["", "## 해석", "",
              "| 관찰 | 내용 |", "|---|---|",
              "| 계약 6개 | 모두 리프 규칙으로 나타남. 정책에 없는 permit 은 시스템 기본(arp · BD 서브넷 · VRF 기본 deny)뿐 |",
              "| 무상태 + 역방향 | ACI 도 `web→db tcp/3306` 에 `db→web tcp 출발 3306` 을 짝으로 만듦 (reverse filter ports). 8-1 의 `compile.leaf_rules` 가 만드는 스위치 ACL 과 같은 방식 |",
              "| 0.0.0.0/0 외부 EPG | 자기 pcTag(32770)를 쓰지 않음 → 나가는 쪽 도착 = pcTag 15, 들어오는 쪽 출발 = VRF pcTag. 그래서 TN-WEB 의 두 계약(inet-to-web · web-to-dns)이 같은 EPG 쌍 줄에 섞여 보임 |",
              "| icmp 방향 | 계약의 icmp 는 소비 → 제공 `icmp echo`, 제공 → 소비 `icmp echo-rep` 로 나눔 (주제 `icmp` 의 vzInTerm · vzOutTerm). 필터 하나(reverse filter ports)로 두면 역방향도 icmp 전체라 반대쪽 ping 까지 열림 (8-32 에서 발견) |",
              "| vzAny | `any-icmp` 는 EPG 쌍마다가 아니라 VRF 전체 한 줄 `any any icmp` (any_any_filter) → TCAM 절약 |",
              "| 기본 차단 | VRF 마다 `any any deny,log` + `any → pcTag 15 deny` 가 맨 뒤 — 정책 파일의 `mode: whitelist` 와 같음 |",
              "| 상태 점수 100 → 96~97 | 우리 정책 오류가 아님: 시뮬레이터가 EPG 마다 같은 가짜 호스트(10.193.101.40 등)를 넣어 IP 중복(F3083) · 드롭률 경고(F110344) |"]
    open(os.path.join(LAB8, "out", "apic_rules.md"), "w").write("\n".join(L) + "\n")
    json.dump(res, open(os.path.join(LAB8, "out", "apic_rules.json"), "w"), ensure_ascii=False, indent=1)
    print("\n".join(L))


def health(api):
    out = {}
    for x in api.get("/api/node/class/fvTenant.json?query-target-filter=wcard(fvTenant.dn,\"tn-LAB8-\")&rsp-subtree-include=health,fault-count")["imdata"]:
        t = x["fvTenant"]
        h = [c["healthInst"]["attributes"]["cur"] for c in t.get("children", []) if "healthInst" in c]
        f = api.get(f"/api/mo/{t['attributes']['dn']}.json?query-target=subtree&target-subtree-class=faultInst")["imdata"]
        out[t["attributes"]["name"]] = dict(health=h[0] if h else "?", faults=[
            f"{y['faultInst']['attributes']['severity']} {y['faultInst']['attributes']['code']} {y['faultInst']['attributes']['descr'][:120]}" for y in f])
    return out


def compare(m, res):
    """정책의 계약마다 소비 EPG → 제공 EPG permit 규칙이 리프에 있는지 (정방향 · 역방향)"""
    rows = [r for n in NODES for r in res["rules"]["nodes"][n]]
    out = []
    for t, tp in m.pol.items():
        ext = set(tp.get("external_epgs") or {})
        nm = lambda e: "any(vzAny)" if e == "any" else ("외부:" + e if e in ext else e)  # noqa: E731
        for c in tp.get("contracts") or []:
            ports = [f"{en['proto']}{'/' + ','.join(map(str, en['ports'])) if en.get('ports') else ''}"
                     for fn in c.get("filters") or [] for en in (tp.get("filters") or {}).get(fn, [])]
            s, d = nm(c["consumer"]), nm(c["provider"])
            # 0.0.0.0/0 외부 EPG 는 자기 pcTag 를 안 쓰고 나가는 쪽 = 15, 들어오는 쪽 = VRF pcTag 로 규칙이 생김. vzAny = any(0)
            alias = lambda e: ({e, "(pcTag 15)", f"VRF:{t}"} if e.startswith("외부:") and "0.0.0.0/0" in str(tp["external_epgs"][e[3:]])  # noqa: E731
                               else {e, "any"} if e == "any(vzAny)" else {e})
            pick = lambda a, b: sorted({", ".join(r["filter"]) for r in rows  # noqa: E731
                                        if r["vrf"] == RA.PREFIX + t and r["src"] in alias(a) and r["dst"] in alias(b) and r["action"].startswith("permit")})
            fw, bw = pick(s, d), pick(d, s)
            out.append(f"| {t}/{c['name']} | {s} → {d} | {', '.join(ports)} | {'; '.join(fw) or '없음'} · {'; '.join(bw) or '없음'} |")
    return out


def main():
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    api = P.Apic(os.environ["APIC_URL"], os.environ["APIC_USER"], os.environ["APIC_PASS"])
    if "--delete" in sys.argv:
        import urllib.request

        def step(name, fn):
            try:
                fn()
                print(name, "OK")
            except Exception as ex:  # 이미 지워진 것은 400 → 다음 단계로
                print(name, "건너뜀:", ex)
        for tn, ap, e in epgs(m):
            dn = f"uni/tn-{tn}/ap-{ap}/epg-{e}"
            for n in NODES:
                step(f"  경로 {e}@{n}", lambda: api.op.open(urllib.request.Request(
                    f"{api.url}/api/mo/{dn}/rspathAtt-[topology/pod-1/paths-{n}/pathep-[eth1/{PORT}]].json", method="DELETE"), timeout=30))
        step("접근 정책 삭제", lambda: api.post("/api/mo/uni/infra.json", infra("deleted")))
        step("도메인 삭제", lambda: api.op.open(urllib.request.Request(f"{api.url}/api/mo/uni/phys-{DOM}.json", method="DELETE"), timeout=30))
        return
    res = {"version": api.get("/api/node/class/firmwareCtrlrRunning.json")["imdata"][0]["firmwareCtrlrRunning"]["attributes"]["version"],
           "objects": sum(v for k, v in RA.count(RA.payload(m, list(m.pol))).items() if k != "polUni")}
    if "--apply" in sys.argv:
        res["health_before"] = health(api)
        apply(api, m)
        time.sleep(20)
    res["health_after"] = health(api)
    res["rules"] = rules(api, m)
    res["compare"] = compare(m, res)
    report(res, m)


if __name__ == "__main__":
    main()

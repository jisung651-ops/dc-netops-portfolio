#!/usr/bin/env python
"""8-36 정책 파일의 service_graphs(PBR) → 진짜 APIC 서비스 그래프 → 리프에 redirect 규칙이 생기는지.

render_apic 은 PBR 목적지(vnsSvcRedirectPol)까지만 만든다. 여기서 나머지를 붙인다.
  1. L4-L7 장치 (vnsLDevVip, 관리 안 함 · GoTo · one-arm, 물리 도메인 LAB8_phys, 구체 장치 fw1 = 리프 101 eth1/40)
  2. 서비스 그래프 템플릿 (vnsAbsGraph: 소비 끝 T1 → 방화벽 N1(Redirect) → 제공 끝 T2)
  3. 장치 선택 정책 (vnsLDevCtx: 계약 · 그래프 · 노드 → 장치, 양쪽 커넥터 = 서비스 BD + PBR 목적지)
  4. 계약 주제에 그래프 연결 (vzRsSubjGraphAtt)
확인: 그래프 인스턴스 상태 · 폴트, 리프 101 actrlRule 중 redir · 목적지 그룹(svcredirDestGrp)
lab8 쪽 기대(compile)는 web → app tcp/8080 을 10.2.249.10 으로, 돌아오는 길도 같은 방화벽으로.

사용: APIC_URL=... APIC_USER=... APIC_PASS=... python tools/apic_pbr.py [--keep]
"""
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import apic_deploy as D  # noqa: E402
import apic_push as P  # noqa: E402
import model as M  # noqa: E402
import render_apic as RA  # noqa: E402

T = "TN-3TIER"
mo = D.mo
FW_VLAN = D.VLAN0 + 49  # 풀 3900~3949 의 끝 (EPG 는 3901 부터)


class Sub:
    """D.apply 에 TN-3TIER 만 넘기려고"""
    def __init__(self, m, t):
        self.pol = {t: m.pol[t]}


def service(m, t):
    tn = RA.PREFIX + t
    base = f"uni/tn-{tn}"
    tp = m.pol[t]
    out = []
    for sg in tp.get("service_graphs") or []:
        node = sg["node"]
        dev, graph, ctr = node["name"], f"SG-{sg['name']}", sg["contract"]
        svc_bd = next(n for n in m.nets(t) if n.endswith("-SVC"))  # 서비스 장비 자리 네트워크
        pbr = f"{base}/svcCont/svcRedirectPol-PBR-{sg['name']}"
        ldev = f"{base}/lDevVip-{dev}"
        out.append(mo("vnsLDevVip", {"name": dev, "devtype": "PHYSICAL", "svcType": "FW", "managed": "no", "funcType": "GoTo",
                                     "contextAware": "single-Context", "trunking": "no"}, [
            mo("vnsRsALDevToPhysDomP", {"tDn": f"uni/phys-{D.DOM}"}),
            mo("vnsCDev", {"name": "fw1"}, [
                mo("vnsCIf", {"name": "eth1"}, [mo("vnsRsCIfPathAtt", {"tDn": f"topology/pod-1/paths-{D.NODES[0]}/pathep-[eth1/{D.PORT}]"})])]),
            mo("vnsLIf", {"name": "one-arm", "encap": f"vlan-{FW_VLAN}"}, [mo("vnsRsCIfAttN", {"tDn": f"{ldev}/cDev-fw1/cIf-[eth1]"})])]))
        g = f"{base}/AbsGraph-{graph}"
        out.append(mo("vnsAbsGraph", {"name": graph}, [
            mo("vnsAbsTermNodeCon", {"name": "T1"}, [mo("vnsAbsTermConn", {"name": "1"}), mo("vnsInTerm", {}), mo("vnsOutTerm", {})]),
            mo("vnsAbsTermNodeProv", {"name": "T2"}, [mo("vnsAbsTermConn", {"name": "1"}), mo("vnsInTerm", {}), mo("vnsOutTerm", {})]),
            mo("vnsAbsNode", {"name": "N1", "funcTemplateType": "FW_ROUTED", "funcType": "GoTo", "routingMode": "Redirect", "managed": "no"}, [
                mo("vnsAbsFuncConn", {"name": "consumer"}), mo("vnsAbsFuncConn", {"name": "provider"}),
                mo("vnsRsNodeToLDev", {"tDn": ldev})]),
            mo("vnsAbsConnection", {"name": "C1", "connDir": "provider", "connType": "external", "adjType": "L3", "unicastRoute": "yes"}, [
                mo("vnsRsAbsConnectionConns", {"tDn": f"{g}/AbsTermNodeCon-T1/AbsTConn"}),
                mo("vnsRsAbsConnectionConns", {"tDn": f"{g}/AbsNode-N1/AbsFConn-consumer"})]),
            mo("vnsAbsConnection", {"name": "C2", "connDir": "provider", "connType": "external", "adjType": "L3", "unicastRoute": "yes"}, [
                mo("vnsRsAbsConnectionConns", {"tDn": f"{g}/AbsNode-N1/AbsFConn-provider"}),
                mo("vnsRsAbsConnectionConns", {"tDn": f"{g}/AbsTermNodeProv-T2/AbsTConn"})])]))
        lifctx = lambda c: mo("vnsLIfCtx", {"connNameOrLbl": c}, [  # noqa: E731
            mo("vnsRsLIfCtxToBD", {"tDn": f"{base}/BD-{svc_bd}"}),
            mo("vnsRsLIfCtxToSvcRedirectPol", {"tDn": pbr}),
            mo("vnsRsLIfCtxToLIf", {"tDn": f"{ldev}/lIf-one-arm"})])
        out.append(mo("vnsLDevCtx", {"ctrctNameOrLbl": ctr, "graphNameOrLbl": graph, "nodeNameOrLbl": "N1"}, [
            mo("vnsRsLDevCtxToLDev", {"tDn": ldev}), lifctx("consumer"), lifctx("provider")]))
        out.append(mo("vzBrCP", {"name": ctr}, [mo("vzSubj", {"name": "subj"}, [mo("vzRsSubjGraphAtt", {"tnVnsAbsGraphName": graph})])]))
    return mo("fvTenant", {"name": tn}, out)


def count_cls(x, out=None):
    out = {} if out is None else out
    (c, b), = x.items()
    out[c] = out.get(c, 0) + 1
    for k in b.get("children") or []:
        count_cls(k, out)
    return out


def main():
    env = os.environ
    api = P.Apic(env["APIC_URL"], env["APIC_USER"], env["APIC_PASS"])
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    tn = RA.PREFIX + T
    t0 = time.time()
    print("테넌트:", api.post("/api/mo/uni.json", RA.payload(m, [T]))["imdata"][:1] or "OK")
    D.apply(api, Sub(m, T))
    body = service(m, T)
    print("서비스 객체:", {k: v for k, v in count_cls(body).items() if k != "fvTenant"})
    r = api.post(f"/api/mo/uni/tn-{tn}.json", body)
    print("서비스 그래프:", r["imdata"][:1] or "OK")
    res = dict(objects=sum(count_cls(body).values()) - 1)
    g = lambda q: api.get(q)["imdata"]  # noqa: E731
    redir, tries = [], 0
    while tries < 20:
        time.sleep(5)
        tries += 1
        rs = D.rules(api, Sub(m, T))["nodes"]
        redir = {n: [x for x in rows if x["vrf"] == tn and "redir" in x["action"]] for n, rows in rs.items()}
        print(f"  {tries}회째: redir 규칙 " + ", ".join(f"{n} {len(v)}" for n, v in redir.items()), flush=True)
        if all(redir.values()):
            break
    res["sec"] = round(time.time() - t0)
    res["rules"] = rs
    res["redir"] = redir
    gi = g(f"/api/node/class/vnsGraphInst.json?query-target-filter=wcard(vnsGraphInst.dn,\"tn-{tn}\")")
    res["graph_inst"] = [{k: x["vnsGraphInst"]["attributes"].get(k) for k in ("dn", "configSt", "descr")} for x in gi]
    nodeinst = g(f"/api/node/class/vnsNodeInst.json?query-target-filter=wcard(vnsNodeInst.dn,\"tn-{tn}\")")
    res["node_inst"] = [x["vnsNodeInst"]["attributes"].get("dn") for x in nodeinst]
    flt = g(f"/api/node/mo/uni/tn-{tn}.json?rsp-subtree-include=faults,no-scoped,subtree")
    res["faults"] = sorted({(x["faultInst"]["attributes"]["code"], x["faultInst"]["attributes"]["severity"],
                             x["faultInst"]["attributes"]["descr"][:160]) for x in flt if "faultInst" in x})
    dg = []
    for n in D.NODES:
        for x in g(f"/api/node/class/topology/pod-1/node-{n}/svcredirDest.json"):
            a = x["svcredirDest"]["attributes"]
            dg.append(dict(node=n, ip=a.get("ip"), mac=a.get("vMac") or a.get("mac"), state=a.get("operSt"), dn=a["dn"]))
    res["dest"] = dg
    json.dump(res, open(os.path.join(LAB8, "out", "apic_pbr.json"), "w"), ensure_ascii=False, indent=1, default=str)
    report(res, tn)
    if "--keep" not in sys.argv:
        print("정리:", api.post("/api/mo/uni.json", RA.payload(m, [T], delete=True))["imdata"][:1] or "OK")
        time.sleep(3)
        print("접근 정책:", api.post("/api/mo/uni/infra.json", D.infra("deleted"))["imdata"][:1] or "OK")
        api.op.open(urllib.request.Request(f"{api.url}/api/mo/uni/phys-{D.DOM}.json", method="DELETE"), timeout=30)
        print("도메인 삭제 OK")


def report(r, tn):
    L = ["# 8-36 PBR 서비스 그래프 ↔ 진짜 APIC", "",
         "`policy/aci.yml` 의 TN-3TIER `service_graphs: fw-web-app` (web-to-app 계약을 방화벽 10.2.249.10 으로) 를 APIC 서비스 그래프로 배포. "
         "장치는 관리하지 않는(unmanaged) GoTo 방화벽 1대, one-arm (서비스 BD T3-SVC). 리프 배치는 8-6 과 같은 eth1/40.", "",
         f"서비스 쪽 객체 {r['objects']}개 · 배포부터 확인까지 {r['sec']}초", "",
         "## 리프 redirect 규칙", ""]
    for n, rows in r["redir"].items():
        L.append(f"리프 {n}: redir {len(rows)}줄")
        for x in rows:
            L.append(f"- `{x['src']} → {x['dst']}` {', '.join(x['filter'])} · {x['action']} · 계약 {x['ctrct']}")
        L.append("")
    L += ["## 리프 규칙 전체 (리프 101, TN-3TIER)", "", "| 출발 | 도착 | 필터 | 동작 |", "|---|---|---|---|"]
    for x in r["rules"].get(D.NODES[0], []):
        if x["vrf"] == tn:
            L.append(f"| {x['src']} | {x['dst']} | {', '.join(x['filter'])} | {x['action']} |")
    L += ["", "읽는 법: `49155` 는 APIC 가 서비스 노드(방화벽 커넥터)에 붙인 숨은 EPG(shadow EPG)의 pcTag. 방화벽에서 나온 패킷이 web · app 으로 가도록 permit 이 따로 생긴다. "
          "redir 두 줄은 lab8 compile 이 기대한 것(web → app tcp/8080 과 돌아오는 길 모두 방화벽)과 같다.", "",
          "## 목적지 · 그래프 상태", ""]
    L += [f"- 목적지 리프 {d['node']}: {d['ip']} {d['mac']} 상태 {d['state']}" for d in r["dest"]] or ["- 리프에 목적지(svcredirDest) 없음"]
    L += [f"- 그래프 인스턴스 `{g['dn'].split('/')[-1]}` configSt={g['configSt']}" for g in r["graph_inst"]] or ["- 그래프 인스턴스 없음"]
    L += [f"- 노드 인스턴스 {len(r['node_inst'])}개"]
    L += ["", "시뮬레이터라 데이터 평면이 없어 목적지 operSt 는 disabled, 그래프 인스턴스는 ID 할당 폴트(F0758 등)가 남는다. 그래도 정책 해석 결과인 리프 redir 규칙은 만들어진다.",
          "", "## 폴트", ""] + ([f"- {c} ({s}) {d}" for c, s, d in r["faults"]] or ["없음"])
    open(os.path.join(LAB8, "out", "apic_pbr.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--report"]:  # 저장한 결과로 보고서만 다시
        report(json.load(open(os.path.join(LAB8, "out", "apic_pbr.json"))), RA.PREFIX + T)
    else:
        main()

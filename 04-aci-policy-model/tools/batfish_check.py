#!/usr/bin/env python
"""8-7 Batfish 로 배포 전 검증 (설정 디지털 트윈).

Site B 실제 설정(lab5 evidence 12/12) + lab8 이 만든 ACL 을 합친 스냅샷을 Batfish 에 넣고
  1) 파싱 상태 · 정의 안 된 참조 · BGP 세션 호환성 (설정 자체 점검)
  2) 계약 형식 검증 — 우리 계산기(compile.py)와 독립된 방법으로 ACL 을 전수 탐색:
     EPG 쌍마다 "새 연결(출발지 포트 49152~65535, ICMP echo)" 중 계약에 없는 것이
     ACL 에서 하나라도 permit 되면 위반. searchFilters 가 반례 패킷을 찾아 준다.
     계약에 있는 서비스는 testFilters 로 permit 확인.

사용: BATFISH_HOST=<host> python tools/batfish_check.py   (pybatfish 필요, 서비스 포트 9996)
결과: out/batfish.md (위반 있으면 종료 코드 4)
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
ROOT = os.path.dirname(LAB8)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402
import compile as C  # noqa: E402
import render_switch as RS  # noqa: E402

# 공개본: Site B 장비 실제 설정(running-config) 은 넣지 않음 (해시 · 팀 공동 작업). 가진 사람은 폴더를 지정.
EVID = os.environ.get("LAB5_SITEB_CONFIGS", os.path.join(ROOT, "lab5_final_project", "evidence", "1212_최종상태", "SiteB"))
EPHEMERAL = "49152-65535"


def snapshot(m, tmp):
    cfgdir = os.path.join(tmp, "configs")
    os.makedirs(cfgdir)
    added = {}
    for fn in sorted(os.listdir(EVID)):
        if not fn.endswith("_설정.txt"):
            continue
        name = fn.replace("_설정.txt", "")
        text = open(os.path.join(EVID, fn), encoding="utf-8").read().rstrip()
        if text.endswith("\nend"):
            text = text[:-4]
        d = m.device(name)
        extra = []
        if d:
            extra, _ = RS.device_config(m, d)
            extra = [ln for ln in extra if not ln.startswith(("class-map", "policy-map", "   10 class", "      set nexthop",
                                                                "   service-policy"))]   # PBR 은 이 검사 대상 아님
        if extra:
            added[name] = len(extra)
            text += "\n!\n! ---- lab8 ----\n" + "\n".join(extra)
        open(os.path.join(cfgdir, name + ".cfg"), "w").write(text + "\nend\n")
    return added


def _complement(ports):
    """허용 포트 구간들의 여집합 → '1-3305,3307-65535'"""
    ivs = sorted(ports)
    out, nxt = [], 1
    for lo, hi in ivs:
        if lo > nxt:
            out.append(f"{nxt}-{lo - 1}")
        nxt = max(nxt, hi + 1)
    if nxt <= 65535:
        out.append(f"{nxt}-65535")
    return ",".join(out)


def contract_checks(bf, m, node):
    from pybatfish.datamodel.flow import HeaderConstraints as H
    rows = []
    for t in m.pol:
        if m.pol[t].get("mode", "whitelist") != "whitelist":
            continue
        epg_of = m.epg_of_net(t)
        for net, src in epg_of.items():
            if not any(d["name"].lower() == node.lower() for d, _ in m.leaves_for(t, net)):
                continue
            acl = RS.acl_name("EPG", t, net)
            spfx = m.net_prefixes(m.nets(t)[net])[0]
            for dst in m.epgs(t):
                if dst == src:
                    continue
                for dpfx in m.epg_prefixes(t, dst):
                    if m.is_external(t, dst):     # 외부 EPG 는 VRF 내부 대역을 뺀 나머지 (최장 일치 분류)
                        dpfx = dpfx + "".join(f" \\ {p}" for p in m.internal_prefixes(t))
                    allow = [p for p in C.pairs(m, t) if p["consumer"] == src and p["provider"] == dst]
                    for proto in ("tcp", "udp"):
                        ok = [p["ports"] for p in allow if p["proto"] in (proto, "ip") and p["ports"]]
                        full = any(p["proto"] in (proto, "ip") and not p["ports"] for p in allow)
                        if full:
                            continue
                        comp = _complement(ok)
                        hc = H(srcIps=spfx, dstIps=dpfx, ipProtocols=[proto], srcPorts=EPHEMERAL, dstPorts=comp)
                        ans = bf.q.searchFilters(headers=hc, action="permit", filters=acl, nodes=node).answer().frame()
                        rows.append(dict(tenant=t, src=src, dst=dst, check=f"{proto} 계약 밖 포트 ({comp[:30]})",
                                         ok=len(ans) == 0, example=str(ans.iloc[0]["Flow"]) if len(ans) else ""))
                        for lo, hi in ok:
                            hc2 = H(srcIps=spfx, dstIps=dpfx, ipProtocols=[proto], srcPorts="50000", dstPorts=str(lo))
                            a2 = bf.q.testFilters(headers=hc2, filters=acl, nodes=node).answer().frame()
                            act = a2.iloc[0]["Action"] if len(a2) else "?"
                            rows.append(dict(tenant=t, src=src, dst=dst, check=f"{proto}/{lo} 계약 허용",
                                             ok=act == "PERMIT", example=f"Action={act}"))
                    icmp_ok = any(p["proto"] in ("icmp", "ip") for p in allow)
                    hc = H(srcIps=spfx, dstIps=dpfx, ipProtocols=["icmp"], icmpTypes=[8])
                    ans = bf.q.searchFilters(headers=hc, action="permit", filters=acl, nodes=node).answer().frame()
                    rows.append(dict(tenant=t, src=src, dst=dst, check="icmp echo " + ("허용이어야" if icmp_ok else "차단이어야"),
                                     ok=(len(ans) > 0) == icmp_ok, example=str(ans.iloc[0]["Flow"]) if len(ans) else ""))
    return rows


def main():
    from pybatfish.client.session import Session
    host = os.environ.get("BATFISH_HOST", "localhost")
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    tmp = tempfile.mkdtemp(prefix="l8bf_")
    try:
        added = snapshot(m, tmp)
        bf = Session(host=host)
        bf.set_network("lab8")
        bf.init_snapshot(tmp, name="siteB_lab8", overwrite=True)
        ps = bf.q.fileParseStatus().answer().frame()
        undef = bf.q.undefinedReferences().answer().frame()
        bgp = bf.q.bgpSessionCompatibility().answer().frame()
        rows = contract_checks(bf, m, "b-lf-1")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    bad = [r for r in rows if not r["ok"]]
    L = ["# Batfish 배포 전 검증", "", f"- 스냅샷: Site B 설정 {len(ps)}개 (12/12 evidence) + lab8 ACL {added}", ""]
    L += ["## 설정 점검", "", "| 항목 | 결과 |", "|---|---|"]
    L.append("| 파싱 | " + ", ".join(f"{s} {n}" for s, n in ps["Status"].value_counts().items()) + " |")
    L.append(f"| 정의 안 된 참조 | {len(undef)}건 |")
    if len(bgp):
        L.append("| BGP 세션 호환 | " + ", ".join(f"{s} {n}" for s, n in bgp["Configured_Status"].value_counts().items()) + " |")
    if len(undef):
        L += ["", "정의 안 된 참조:", ""] + [f"- {r.File_Name}: {r.Struct_Type} {r.Ref_Name} ({r.Context})" for r in undef.itertuples()][:20]
    L += ["", f"## 계약 형식 검증 (B-LF-1 EPG ACL, {len(rows)}항목, 위반 {len(bad)})", "",
          "| 테넌트 | 출발 EPG | 도착 EPG | 검사 | 결과 | 반례·비고 |", "|---|---|---|---|---|---|"]
    for r in rows:
        L.append(f"| {r['tenant']} | {r['src']} | {r['dst']} | {r['check']} | {'○' if r['ok'] else '✕ 위반'} | {r['example'][:80]} |")
    md = "\n".join(L) + "\n"
    open(os.path.join(LAB8, "out", "batfish.md"), "w").write(md)
    print(md)
    sys.exit(4 if bad else 0)


if __name__ == "__main__":
    main()

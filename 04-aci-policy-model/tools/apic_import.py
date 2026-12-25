#!/usr/bin/env python
"""8-34 기존 ACI 테넌트 가져오기: APIC → 정책 파일(aci.yml 형식) → 다시 배포해서 같은지 확인.

이미 APIC 로 운영 중인 테넌트를 코드 관리(정책 파일)로 옮기는 상황을 흉내 낸다.
남의 테넌트는 읽기만 하고, 확인은 이름에 LAB8-IMP- 를 붙인 복사본으로 한다.

1. 테넌트 읽기: AP · EPG · BD · 외부 EPG · 계약(없으면 common 에서 찾음) · 필터 · vzAny
2. 계약 범위(scope)를 풀어서 실제로 허용되는 (소비 EPG, 제공 EPG, 필터 항목) 쌍을 만든다
   - application-profile 범위면 같은 AP 안의 쌍만, context 면 같은 VRF 안 전부
3. 쌍마다 계약 하나로 정책 파일을 쓴다 (policy/aci_imported.yml). 지원하지 않는 것은 목록으로 남김
4. 정책 파일 → render_apic → APIC 에 LAB8-IMP-<테넌트> 로 배포 → 리프 배치
5. 확인 두 가지
   a. 원본과 복사본을 같은 방법으로 다시 읽어 '허용 쌍' 집합이 같은지 (이름 · AP 구조는 달라도 뜻이 같은지)
   b. 복사본 리프 규칙(zoning rule)이 정책 파일에서 계산한 규칙과 같은지

사용: APIC_URL=... APIC_USER=... APIC_PASS=... python tools/apic_import.py [Heroes SnV] [--keep]
"""
import json
import os
import sys
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import apic_deploy as D  # noqa: E402
import apic_impact as AI  # noqa: E402
import apic_push as P  # noqa: E402
import model as M  # noqa: E402
import render_apic as RA  # noqa: E402

PORTNUM = {k: int(v) for k, v in AI.PORTNAME.items()}


def _port(p):
    return None if p in ("unspecified", "0", "") else PORTNUM.get(p, None) if not p.isdigit() else int(p)


def entry(e, notes, where):
    """vzEntry → (proto, (from, to) 또는 None). 출발 포트 · 상태 기반 등 못 옮기는 것은 notes 에"""
    a = e["attributes"] if "attributes" in e else e
    proto = a["prot"] if a.get("prot", "unspecified") != "unspecified" else {"ip": "ip", "arp": "arp"}.get(a["etherT"], "any")
    if proto == "any":
        notes.append(f"{where}: etherT unspecified(모든 프레임) → ip 로 옮김 (IP 아닌 것은 빠짐)")
        proto = "ip"
    if _port(a.get("sFromPort", "unspecified")) is not None:
        notes.append(f"{where}: 출발 포트 조건 {a['sFromPort']}-{a['sToPort']} 은 정책 파일 형식에 없음 (빠짐)")
    if a.get("stateful") == "yes" or a.get("tcpRules"):
        notes.append(f"{where}: stateful/tcpRules({a.get('tcpRules')}) 는 옮기지 않음")
    if a.get("icmpv4T", "unspecified") not in ("unspecified", ""):
        notes.append(f"{where}: icmp 종류 {a['icmpv4T']} 는 옮기지 않음 (icmp 전체로)")
    f, t = _port(a.get("dFromPort", "unspecified")), _port(a.get("dToPort", "unspecified"))
    if proto in ("tcp", "udp") and f is not None:
        return proto, (f, t if t is not None else f)
    return proto, None


def kids(o):
    for ch in o.get("children") or []:
        for cls, b in ch.items():
            yield cls, b


def read(api, tn, notes):
    """테넌트 하나를 읽어 이름 · 관계 · 계약 · 필터로 정리"""
    tree = api.get(f"/api/mo/uni/tn-{tn}.json?rsp-subtree=full&rsp-prop-include=config-only")["imdata"][0]["fvTenant"]
    common = {}
    for x in api.get("/api/class/vzBrCP.json?query-target-filter=wcard(vzBrCP.dn,\"uni/tn-common/\")&rsp-subtree=full&rsp-prop-include=config-only")["imdata"]:
        common[x["vzBrCP"]["attributes"]["name"]] = x["vzBrCP"]
    cflt = {}
    for x in api.get("/api/class/vzFilter.json?query-target-filter=wcard(vzFilter.dn,\"uni/tn-common/\")&rsp-subtree=full&rsp-prop-include=config-only")["imdata"]:
        cflt[x["vzFilter"]["attributes"]["name"]] = x["vzFilter"]
    R = dict(name=tn, epgs={}, ext={}, bds={}, vrfs={}, contracts={}, filters={}, vzany={"cons": [], "prov": []}, from_common=set())
    raw_epgs = []
    lflt, lbrc = {}, {}
    for cls, b in kids(tree):
        a = b["attributes"]
        if cls == "fvAp":
            for c2, e in kids(b):
                if c2 != "fvAEPg":
                    if c2 == "fvESg":
                        notes.append(f"{tn}: ESG {e['attributes']['name']} 는 옮기지 않음")
                    continue
                ea = e["attributes"]
                info = dict(ap=a["name"], name=ea["name"], bd=None, cons=[], prov=[])
                for c3, r in kids(e):
                    if c3 == "fvRsBd":
                        info["bd"] = r["attributes"]["tnFvBDName"]
                    elif c3 == "fvRsCons":
                        info["cons"].append(r["attributes"]["tnVzBrCPName"])
                    elif c3 == "fvRsProv":
                        info["prov"].append(r["attributes"]["tnVzBrCPName"])
                    elif c3 in ("fvRsIntraEpg", "fvRsConsIf", "fvRsProtBy"):
                        notes.append(f"{tn}/{a['name']}/{ea['name']}: {c3} 는 옮기지 않음")
                if ea.get("prefGrMemb") == "include":
                    notes.append(f"{tn}/{ea['name']}: preferred group 멤버 → 옮기지 않음 (계약 없이 서로 통하는 무리)")
                if ea.get("isAttrBasedEPg") == "yes":
                    notes.append(f"{tn}/{ea['name']}: uSeg EPG → 옮기지 않음")
                raw_epgs.append(info)
        elif cls == "fvBD":
            subs, vrf = [], None
            for c2, s in kids(b):
                if c2 == "fvSubnet":
                    subs.append(s["attributes"]["ip"])
                elif c2 == "fvRsCtx":
                    vrf = s["attributes"]["tnFvCtxName"]
            R["bds"][a["name"]] = dict(subnets=subs, vrf=vrf)
        elif cls == "fvCtx":
            R["vrfs"][a["name"]] = a.get("pcEnfPref", "enforced")
            for c2, z in kids(b):
                if c2 == "vzAny":
                    for c3, r in kids(z):
                        if c3 == "vzRsAnyToCons":
                            R["vzany"]["cons"].append(r["attributes"]["tnVzBrCPName"])
                        elif c3 == "vzRsAnyToProv":
                            R["vzany"]["prov"].append(r["attributes"]["tnVzBrCPName"])
        elif cls == "l3extOut":
            vrf = None
            for c2, x in kids(b):
                if c2 == "l3extRsEctx":
                    vrf = x["attributes"]["tnFvCtxName"]
            for c2, x in kids(b):
                if c2 != "l3extInstP":
                    continue
                info = dict(name=x["attributes"]["name"], prefixes=[], cons=[], prov=[], vrf=vrf, l3out=a["name"])
                for c3, r in kids(x):
                    if c3 == "l3extSubnet":
                        info["prefixes"].append(r["attributes"]["ip"])
                    elif c3 == "fvRsCons":
                        info["cons"].append(r["attributes"]["tnVzBrCPName"])
                    elif c3 == "fvRsProv":
                        info["prov"].append(r["attributes"]["tnVzBrCPName"])
                R["ext"][info["name"]] = info
            notes.append(f"{tn}: L3Out {a['name']} 의 노드 · 인터페이스 · 라우팅(정적 경로 등)은 옮기지 않음 — 외부 EPG(접두사 · 계약)만")
        elif cls == "vzBrCP":
            lbrc[a["name"]] = b
        elif cls == "vzFilter":
            lflt[a["name"]] = b
        elif cls == "vzTaboo":
            notes.append(f"{tn}: taboo 계약 {a['name']} 는 옮기지 않음 (정책 파일은 허용 목록만)")
    # EPG 이름: 테넌트 안에서 겹치면 AP 이름을 붙임
    cnt = {}
    for e in raw_epgs:
        cnt[e["name"]] = cnt.get(e["name"], 0) + 1
    for e in raw_epgs:
        q = e["name"] if cnt[e["name"]] == 1 else f"{e['ap']}-{e['name']}"
        e["q"] = q
        e["vrf"] = R["bds"].get(e["bd"], {}).get("vrf")
        R["epgs"][q] = e
    # 계약: 테넌트 → 없으면 common (APIC 이름 찾기 순서와 같음)
    used = {c for e in raw_epgs for c in e["cons"] + e["prov"]} | {c for x in R["ext"].values() for c in x["cons"] + x["prov"]} \
        | set(R["vzany"]["cons"]) | set(R["vzany"]["prov"])
    for c in sorted(used):
        src = lbrc.get(c) or common.get(c)
        if src is None:
            notes.append(f"{tn}: 계약 {c} 를 찾지 못함 (연결만 있고 계약 없음)")
            continue
        if c not in lbrc:
            R["from_common"].add(c)
        subj = []
        for c2, s in kids(src):
            if c2 != "vzSubj":
                continue
            sa = s["attributes"]
            fl = [r["attributes"]["tnVzFilterName"] for c3, r in kids(s) if c3 == "vzRsSubjFiltAtt"
                  and r["attributes"].get("action", "permit") == "permit"]
            if any(c3 in ("vzInTerm", "vzOutTerm") for c3, _ in kids(s)):
                notes.append(f"{tn}/{c}/{sa['name']}: 방향별 필터(vzInTerm/vzOutTerm) 는 옮기지 않음")
            if any(c3 == "vzRsSubjGraphAtt" for c3, _ in kids(s)):
                notes.append(f"{tn}/{c}/{sa['name']}: 서비스 그래프 연결은 옮기지 않음")
            if any(c3 == "vzRsSubjFiltAtt" and r["attributes"].get("action") == "deny" for c3, r in kids(s)):
                notes.append(f"{tn}/{c}/{sa['name']}: deny 필터는 옮기지 않음")
            subj.append(dict(name=sa["name"], rev=sa.get("revFltPorts", "yes") == "yes", filters=fl))
            for f in fl:
                fo = lflt.get(f) or cflt.get(f)
                if fo is None:
                    notes.append(f"{tn}/{c}: 필터 {f} 없음")
                    continue
                if f not in R["filters"]:
                    R["filters"][f] = sorted({entry(e, notes, f"{tn}/필터 {f}") for c3, e in kids(fo) if c3 == "vzEntry"},
                                             key=str)
        R["contracts"][c] = dict(scope=src["attributes"].get("scope", "context"), subjects=subj)
    return R


def pairs(R, notes):
    """계약 범위를 풀어 실제 허용 쌍 → {(소비, 제공, proto, (f,t)|None, rev)}"""
    out = set()
    side = {}  # 이름 → (종류, ap, vrf)
    for q, e in R["epgs"].items():
        side[q] = ("epg", e["ap"], e["vrf"])
    for n, x in R["ext"].items():
        side["외부:" + n] = ("ext", None, x["vrf"])
    cons, prov = {}, {}
    for q, e in R["epgs"].items():
        for c in e["cons"]:
            cons.setdefault(c, []).append(q)
        for c in e["prov"]:
            prov.setdefault(c, []).append(q)
    for n, x in R["ext"].items():
        for c in x["cons"]:
            cons.setdefault(c, []).append("외부:" + n)
        for c in x["prov"]:
            prov.setdefault(c, []).append("외부:" + n)
    for c in R["vzany"]["cons"]:
        cons.setdefault(c, []).append("any")
    for c in R["vzany"]["prov"]:
        prov.setdefault(c, []).append("any")
    for c, cd in R["contracts"].items():
        sc = cd["scope"]
        for a in cons.get(c, []):
            for b in prov.get(c, []):
                if a == b:
                    continue
                sa, sb = side.get(a, ("any", None, None)), side.get(b, ("any", None, None))
                if sc == "application-profile" and not (sa[0] == sb[0] == "epg" and sa[1] == sb[1]):
                    continue
                if sc in ("context", "tenant", "application-profile") and sa[2] and sb[2] and sa[2] != sb[2]:
                    continue
                for s in cd["subjects"]:
                    for f in s["filters"]:
                        for proto, pr in R["filters"].get(f, []):
                            out.add((a, b, proto, pr, s["rev"]))
        if not cons.get(c) or not prov.get(c):
            notes.append(f"{R['name']}: 계약 {c} 는 {'소비' if not cons.get(c) else '제공'} 쪽이 없어 허용 쌍이 없음")
    return out


def EN(q):
    """EPG 이름 → 정책 파일 형식 (소문자 · 숫자 · -). 외부 · any 는 그대로"""
    return q if q == "any" or q.startswith("외부:") else q.lower().replace("_", "-")


def BN(b):
    """BD 이름 → 네트워크 이름 (대문자 · 숫자 · -)"""
    return b.upper().replace("_", "-")


def TN(n):
    return "IMP-" + n.upper().replace("_", "-")


def mapped(pr):
    return {(EN(a), EN(b), p, r, v) for a, b, p, r, v in pr}


def to_policy(srcs, notes):
    """읽은 테넌트들 → aci.yml 형식 (add_tenants + policies)"""
    add, pol = [], {}
    vlan, vni = 2800, 12800
    for R, pr in srcs:
        t = TN(R["name"])
        nets = []
        for bn, bd in R["bds"].items():
            if not bd["subnets"]:
                notes.append(f"{R['name']}/BD {bn}: 서브넷 없음 → 게이트웨이 없이")
            if len(bd["subnets"]) > 1:
                notes.append(f"{R['name']}/BD {bn}: 서브넷 {len(bd['subnets'])}개 중 첫 번째({bd['subnets'][0]})만 옮김 (정책 파일은 네트워크당 게이트웨이 하나)")
            vlan += 1
            vni += 1
            nets.append(dict(name=BN(bn), vlan=vlan, vni=vni, gw=bd["subnets"][0] if bd["subnets"] else None, sites=["B"]))
        if len(R["vrfs"]) > 1:
            notes.append(f"{R['name']}: VRF {len(R['vrfs'])}개 → 정책 파일은 테넌트당 VRF 하나라 하나로 합침")
        add.append(dict(name=t, description=f"APIC 테넌트 {R['name']} 에서 가져옴 (8-34)", overlay="evpn",
                        l3vni=50800 + len(add), l3vni_vlan=3800 + len(add), l3_multisite=False, external=False, networks=nets))
        fl = {}
        for f, ents in R["filters"].items():
            fl[f] = [dict(proto=p, **({"ports": [pr[0] if pr[0] == pr[1] else f"{pr[0]}-{pr[1]}"]} if pr else {})) for p, pr in ents]
        # 쌍마다 계약 하나. 같은 원래 계약에서 나온 쌍은 이름 뒤에 소비--제공
        contracts = []
        grouped = {}
        for c, cd in R["contracts"].items():
            fset = [f for s in cd["subjects"] for f in s["filters"] if f in fl]
            for (a, b) in sorted({(a, b) for a, b, *_ in pr if (a, b) in _pairs_of(R, c)}):
                grouped.setdefault(c, []).append((a, b, fset))
        for c, lst in grouped.items():
            for a, b, fset in lst:
                a, b = EN(a).replace("외부:", ""), EN(b).replace("외부:", "")
                nm = c if len(lst) == 1 else f"{c}--{a}--{b}"
                contracts.append(dict(name=nm, consumer=a, provider=b,
                                      filters=sorted(set(fset))))
        if any(not s["rev"] for cd in R["contracts"].values() for s in cd["subjects"]):
            notes.append(f"{R['name']}: revFltPorts=no 주제가 있음 → 정책 파일은 항상 역방향 포트를 씀")
        p = dict(mode="whitelist" if all(v == "enforced" for v in R["vrfs"].values()) else "permit-all",
                 epgs={EN(q): [BN(e["bd"])] for q, e in R["epgs"].items()}, filters=fl, contracts=contracts)
        if R["ext"]:
            p["external_epgs"] = {n: dict(prefixes=x["prefixes"]) for n, x in R["ext"].items()}
        pol[t] = p
    return dict(version=1, base="../../lab5_final_project/mfo/policy/tenants.yml",
                inventory="../../lab5_final_project/mfo/inventory/devices.yml", add_tenants=add, policies=pol)


_PAIR_CACHE = {}


def _pairs_of(R, c):
    """계약 c 에서 나온 (소비, 제공) 쌍 (범위 적용)"""
    key = (R["name"], c)
    if key not in _PAIR_CACHE:
        one = dict(R, contracts={c: R["contracts"][c]})
        _PAIR_CACHE[key] = {(a, b) for a, b, *_ in pairs(one, [])}
    return _PAIR_CACHE[key]


def leaf_expect(t, pr, ext00):
    """허용 쌍 → 리프에 생겨야 할 규칙 (VRF, 출발, 도착, 필터) — apic_deploy.rules 표기"""
    vrf = RA.PREFIX + t
    out = set()
    for a, b, proto, prr, rev in pr:
        def nm(e, outbound):
            if e.startswith("외부:") and e[3:] in ext00:
                return "(pcTag 15)" if outbound else f"VRF:{t}"
            return e
        port = f"{prr[0]}" if prr and prr[0] == prr[1] else (f"{prr[0]}-{prr[1]}" if prr else "")
        f_fw = f"{proto}/{port}" if port else proto
        f_bw = (f"{proto} (출발 {port})" if port and rev else f_fw)
        out.add((vrf, nm(a, False), nm(b, True), f_fw))
        out.add((vrf, nm(b, False), nm(a, True), f_bw))
    return out


def main():
    names = [a for a in sys.argv[1:] if not a.startswith("--")] or ["Heroes", "SnV"]
    env = os.environ
    api = P.Apic(env["APIC_URL"], env["APIC_USER"], env["APIC_PASS"])
    notes, srcs, orig = [], [], {}
    for n in names:
        R = read(api, n, notes)
        pr = pairs(R, notes)
        srcs.append((R, pr))
        orig[n] = pr
        print(f"{n}: EPG {len(R['epgs'])} · 외부 EPG {len(R['ext'])} · 계약 {len(R['contracts'])} (common 에서 {len(R['from_common'])}) · 허용 쌍(항목 단위) {len(pr)}")
    pdoc = to_policy(srcs, notes)
    path = os.path.join(LAB8, "policy", "aci_imported.yml")
    with open(path, "w", encoding="utf-8") as f:
        f.write("# 8-34 APIC 에서 가져온 정책 (tools/apic_import.py 가 만듦). 원본: " + ", ".join(names) + "\n")
        yaml.safe_dump(pdoc, f, allow_unicode=True, sort_keys=False, width=200)
    m = M.Model(path)
    E, W = M.validate(m)
    print("정책 파일:", os.path.relpath(path, LAB8), "검사 오류", len(E), "경고", len(W))
    tenants = list(m.pol)
    body = RA.payload(m, tenants, icmp_split=False)  # 원본 뜻 그대로 (icmp 나누기 안 함)
    t0 = time.time()
    print("배포:", api.post("/api/mo/uni.json", body)["imdata"][:1] or "OK")
    D.apply(api, m)
    time.sleep(3)
    # a. 원본 ↔ 복사본 허용 쌍
    rt = []
    for n in names:
        cn = RA.PREFIX + TN(n)
        cp = pairs(read(api, cn, []), [])
        o = mapped(orig[n])  # 이름 형식만 바꾼 원본
        same = cp == o
        rt.append(dict(tenant=n, orig=len(o), copy=len(cp), same=same,
                       only_orig=sorted(map(str, o - cp))[:10], only_copy=sorted(map(str, cp - o))[:10]))
        print(f"  왕복 {n}: 원본 {len(orig[n])} · 복사본 {len(cp)} → {'같음' if same else '다름'}")
    # b. 복사본 리프 규칙 ↔ 정책 파일에서 계산
    exp = set()
    for (R, pr) in srcs:
        t = TN(R["name"])
        ext00 = {n for n, x in R["ext"].items() if "0.0.0.0/0" in x["prefixes"]}
        exp |= leaf_expect(t, mapped(pr), ext00)
    got, tries = set(), 0
    while tries < 30:
        time.sleep(3)
        tries += 1
        rs = D.rules(api, m)["nodes"][D.NODES[0]]
        got = {(r["vrf"], r["src"], r["dst"], AI.norm(f)) for r in rs if r["vrf"].startswith(RA.PREFIX + "IMP-")
               and r["action"].startswith("permit") and r["src"] != "any" and r["dst"] != "any"
               and not r["dst"].startswith("BD:") and not r["src"].startswith("BD:") for f in r["filter"]}
        print(f"    리프 규칙 {tries}회째: 계산 {len(exp)} 중 {len(exp & got)} 있음", flush=True)
        if exp <= got:
            break
    t_rules = time.time() - t0
    miss, extra = sorted(exp - got), sorted(got - exp)
    print(f"  리프 규칙: 계산 {len(exp)} · 실제 {len(got)} · 빠짐 {len(miss)} · 남음 {len(extra)} ({t_rules:.0f}초)")
    naive = {}
    for R, pr in srcs:  # 범위(scope)를 무시하고 VRF 전체로 펼쳤다면?
        flat = dict(R, contracts={c: dict(cd, scope="context") for c, cd in R["contracts"].items()})
        naive[R["name"]] = len({(a, b) for a, b, *_ in pairs(flat, [])})
    report(names, srcs, pdoc, notes, rt, exp, got, miss, extra, naive, E, W, t_rules)
    if "--keep" not in sys.argv:
        print("정리:", api.post("/api/mo/uni.json", RA.payload(m, tenants, delete=True))["imdata"][:1] or "OK")
        sys.argv = [sys.argv[0], "--delete"]
        D.main()


def report(names, srcs, pdoc, notes, rt, exp, got, miss, extra, naive, E, W, t_rules):
    L = ["# 8-34 기존 ACI 테넌트 가져오기 (APIC → 정책 파일 → 다시 배포)", "",
         "DevNet ACI Simulator 에 원래 있던 테넌트를 읽어 `policy/aci_imported.yml` 로 바꾸고, 그 파일을 `LAB8-IMP-<이름>` 으로 다시 배포해 확인했다. 원본은 읽기만 함.", "",
         "| 원본 | EPG | 외부 EPG | 계약 (common 에서) | 허용 쌍 (EPG 쌍) | 범위 무시하면 | 왕복 (허용 항목) |", "|---|---|---|---|---|---|---|"]
    for (R, pr), r in zip(srcs, rt):
        L.append(f"| {R['name']} | {len(R['epgs'])} | {len(R['ext'])} | {len(R['contracts'])} ({len(R['from_common'])}) | "
                 f"{len({(a, b) for a, b, *_ in pr})} | {naive[R['name']]} | 원본 {r['orig']} · 복사본 {r['copy']} → {'**같음**' if r['same'] else '다름'} |")
    L += ["", f"리프 101 규칙 (복사본): 정책 파일에서 계산 {len(exp)}줄 · 실제 {len(got)}줄 · 빠짐 {len(miss)} · 남음 {len(extra)} "
          f"→ {'**일치**' if not miss and not extra else '차이 있음'} (배포부터 {t_rules:.0f}초)", ""]
    if miss or extra:
        L += [f"- 빠짐 `{x}`" for x in miss] + [f"- 남음 `{x}`" for x in extra] + [""]
    L += ["## 허용 쌍 (범위 적용 뒤)", "", "| 원본 | 소비 → 제공 | 필터 항목 |", "|---|---|---|"]
    for R, pr in srcs:
        g = {}
        for a, b, proto, prr, rev in pr:
            g.setdefault((a, b), []).append(f"{proto}/{prr[0]}" + (f"-{prr[1]}" if prr and prr[1] != prr[0] else "") if prr else proto)
        for (a, b), fs in sorted(g.items()):
            L.append(f"| {R['name']} | {a} → {b} | {', '.join(sorted(set(fs)))} |")
    L += ["", "## 옮기면서 알게 된 것", "",
          "- 계약 범위(scope)가 중요하다. SnV 의 `database` 계약은 application-profile 범위라 AP 4개 안에서만 Web → Database 가 열린다 (4쌍). "
          "범위를 무시하고 VRF 전체로 펼치면 16쌍이 열려 4배로 넓어진다. 정책 파일은 계약마다 소비 · 제공 한 쌍이라, 가져올 때 범위를 풀어서 쌍으로 적었다.",
          "- 이름 찾기 순서: Heroes 는 계약을 하나도 갖고 있지 않고 `sql` · `web` · `power_up` 을 common 테넌트에서 빌려 쓴다. 가져올 때 common 의 계약 · 필터를 복사해 테넌트 안으로 넣었다.",
          "- 같은 이름의 EPG(SnV 는 AP 마다 Web · Database)가 있어 이름에 AP 를 붙였다. 정책 파일은 테넌트 안에서 EPG 이름이 하나여야 한다.",
          "- 원본 테넌트는 리프에 계약 규칙이 없다 (사전 조사 때 기본 규칙 4줄뿐). 그래서 리프 비교는 복사본으로 했다.",
          f"- **구조 차이: BD 하나에 EPG 여러 개.** Heroes 는 BD 1개에 EPG 3개, SnV 는 BD 1개에 EPG 8개다. ACI 는 EPG 를 포트 · VLAN 으로 가르니 같은 서브넷 안에서도 EPG 가 나뉜다. "
          f"우리 정책 모델은 네트워크(서브넷) 하나 = EPG 하나이고 리프 ACL 이 IP 대역으로 EPG 를 가르기 때문에, 이런 테넌트는 정책 파일 검사에서 걸린다 (검사 오류 {sum('둘 다에 있음' in e for e in E)}건). "
          "APIC 에는 그대로 배포되고 리프 규칙도 맞지만, lab5 장비(NX-OS · EOS ACL)로는 같은 서브넷 안 EPG 를 나눌 수 없다. 옮기려면 서브넷을 나누거나 호스트 단위(/32) EPG 로 바꿔야 한다.", ""]
    L += ["## 옮기지 못한 것 · 바꾼 것", ""] + ([f"- {x}" for x in sorted(set(notes))] or ["없음"])
    L += ["", f"정책 파일 검사(lab5 규칙 포함): 오류 {len(E)} · 경고 {len(W)}"] + [f"- {x}" for x in (E + W)[:8]]
    open(os.path.join(LAB8, "out", "apic_import.md"), "w").write("\n".join(L) + "\n")
    json.dump(dict(roundtrip=rt, leaf=dict(expect=len(exp), got=len(got), miss=miss, extra=extra), naive=naive, notes=sorted(set(notes))),
              open(os.path.join(LAB8, "out", "apic_import.json"), "w"), ensure_ascii=False, indent=1, default=str)
    print("\n".join(L))


if __name__ == "__main__":
    main()

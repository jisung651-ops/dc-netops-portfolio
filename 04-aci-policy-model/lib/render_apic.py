"""lab8 정책 → APIC REST 객체 (8-6).

같은 정책을 진짜 ACI 객체 모델로 바꿔 본다. 대응:
  테넌트 → fvTenant (공유 Sandbox 에서 겹치지 않게 접두사 LAB8-)
  VRF    → fvCtx            네트워크 → fvBD + fvSubnet
  EPG    → fvAp/fvAEPg      계약     → vzBrCP/vzSubj (reverse filter ports) + vzFilter/vzEntry, icmp 는 vzInTerm echo / vzOutTerm echo-rep
  any    → fvCtx/vzAny      외부 EPG → l3extOut/l3extInstP + l3extSubnet (import-security)
  서비스 그래프 → vnsSvcCont/vnsSvcRedirectPol (PBR 목적지만. 그래프 템플릿·장치 등록은 범위 밖)
"""
import ipaddress

import compile as C

PREFIX = "LAB8-"


def _mo(cls, attrs, children=None):
    d = {"attributes": dict(attrs)}
    if children:
        d["children"] = children
    return {cls: d}


def _entry(proto, pr):
    a = {"name": C._svc(proto, pr).replace("/", "-"), "etherT": "ip"}
    if proto != "ip":
        a["prot"] = proto
    if pr:
        a.update(dFromPort=str(pr[0]), dToPort=str(pr[1]))
    return _mo("vzEntry", a)


def tenant(m, t, icmp_split=True):
    tn = m.tenants[t]
    tp = m.pol[t]
    vrf = t
    nets = m.nets(t)
    kids = [_mo("fvCtx", {"name": vrf, "pcEnfPref": "enforced" if tp.get("mode", "whitelist") == "whitelist" else "unenforced"},
                _vzany(m, t))]
    for n in nets.values():
        subs = []
        gw = n.get("gw")
        for g in (gw.values() if isinstance(gw, dict) else [gw] if gw else []):
            subs.append(_mo("fvSubnet", {"ip": str(ipaddress.ip_interface(g)), "scope": "private"}))
        kids.append(_mo("fvBD", {"name": n["name"], "descr": f"VLAN {n['vlan']} VNI {n['vni']}"},
                        [_mo("fvRsCtx", {"tnFvCtxName": vrf})] + subs))
    # 필터
    for fn, ents in (tp.get("filters") or {}).items():
        es = []
        for ent in ents:
            for pr in C._ports(ent):
                es.append(_entry(ent["proto"], pr))
        kids.append(_mo("vzFilter", {"name": fn}, es))
    # 계약
    # icmp: 우리 리프 ACL 은 소비 → 제공 echo, 제공 → 소비 echo-reply 만 연다 (compile.leaf_rules).
    # APIC 에서 필터 하나로 두면 역방향 규칙도 icmp 전체라 반대쪽 ping 까지 열림 (8-32 발견) →
    # 주제(subject)를 하나 더 두고 vzInTerm(echo) / vzOutTerm(echo-rep) 로 방향을 나눈다. vzAny(any↔any)는 그대로.
    fdef = tp.get("filters") or {}
    only_icmp = lambda f: bool(fdef.get(f)) and all(e["proto"] == "icmp" for e in fdef[f])  # noqa: E731
    split_used = False
    for c in tp.get("contracts") or []:
        split = icmp_split and "any" not in (c["consumer"], c["provider"])
        icmp_f = [f for f in c["filters"] if split and only_icmp(f)]
        rest = [f for f in c["filters"] if f not in icmp_f]
        subjs = []
        if rest:
            subjs.append(_mo("vzSubj", {"name": "subj", "revFltPorts": "yes"},
                             [_mo("vzRsSubjFiltAtt", {"tnVzFilterName": f}) for f in rest]))
        if icmp_f:
            split_used = True
            subjs.append(_mo("vzSubj", {"name": "icmp"}, [
                _mo("vzInTerm", {}, [_mo("vzRsFiltAtt", {"tnVzFilterName": "icmp-echo"})]),
                _mo("vzOutTerm", {}, [_mo("vzRsFiltAtt", {"tnVzFilterName": "icmp-reply"})])]))
        kids.append(_mo("vzBrCP", {"name": c["name"], "scope": "context"}, subjs))
    if split_used:
        for fn, ty in (("icmp-echo", "echo"), ("icmp-reply", "echo-rep")):
            kids.append(_mo("vzFilter", {"name": fn}, [_mo("vzEntry", {"name": ty, "etherT": "ip", "prot": "icmp", "icmpv4T": ty})]))
    # EPG
    epgs = []
    for e, ns in (tp.get("epgs") or {}).items():
        epgs.append(_mo("fvAEPg", {"name": e}, [_mo("fvRsBd", {"tnFvBDName": ns[0]})] + _rels(tp, e, "fvRsCons", "fvRsProv")))
    kids.append(_mo("fvAp", {"name": f"AP-{t}"}, epgs))
    # 외부 EPG
    for x, xd in (tp.get("external_epgs") or {}).items():
        insts = [_mo("l3extSubnet", {"ip": p, "scope": "import-security"}) for p in xd["prefixes"]]
        insts += _rels(tp, x, "fvRsCons", "fvRsProv")
        kids.append(_mo("l3extOut", {"name": f"L3OUT-{x}", "descr": "logical objects only (no node/interface profiles)"},
                        [_mo("l3extRsEctx", {"tnFvCtxName": vrf}), _mo("l3extInstP", {"name": x}, insts)]))
    # 서비스 그래프 PBR 목적지
    sgs = []
    for sg in tp.get("service_graphs") or []:
        node = sg["node"]
        sgs.append(_mo("vnsSvcRedirectPol", {"name": f"PBR-{sg['name']}"},
                       [_mo("vnsRedirectDest", {"ip": node["ip"], "mac": node["mac"].upper(), "descr": node["name"]})]))
    if sgs:
        kids.append(_mo("vnsSvcCont", {}, sgs))
    # APIC descr 은 영문·일부 기호만 받고 \u 이스케이프를 풀지 않음 (12/25 GUI 에서 깨져 보임) → ASCII 로
    return _mo("fvTenant", {"name": PREFIX + t, "descr": f"lab8 policy/aci.yml {t} (EPG/contract, whitelist)"}, kids)


def _rels(tp, epg, cons_cls, prov_cls):
    out = []
    for c in tp.get("contracts") or []:
        if c["consumer"] == epg:
            out.append(_mo(cons_cls, {"tnVzBrCPName": c["name"]}))
        if c["provider"] == epg:
            out.append(_mo(prov_cls, {"tnVzBrCPName": c["name"]}))
    return out


def _vzany(m, t):
    rel = []
    for c in m.pol[t].get("contracts") or []:
        if c["consumer"] == "any":
            rel.append(_mo("vzRsAnyToCons", {"tnVzBrCPName": c["name"]}))
        if c["provider"] == "any":
            rel.append(_mo("vzRsAnyToProv", {"tnVzBrCPName": c["name"]}))
    return [_mo("vzAny", {}, rel)] if rel else None


def payload(m, tenants=None, delete=False, icmp_split=True):
    kids = []
    for t in tenants or list(m.pol):
        tn = tenant(m, t, icmp_split)
        if delete:
            tn = _mo("fvTenant", {"name": PREFIX + t, "status": "deleted"})
        kids.append(tn)
    return _mo("polUni", {}, kids)


def count(obj, out=None):
    """객체 종류별 개수 (검증·보고용)"""
    out = out if out is not None else {}
    for cls, body in obj.items():
        out[cls] = out.get(cls, 0) + 1
        for ch in body.get("children") or []:
            count(ch, out)
    return out

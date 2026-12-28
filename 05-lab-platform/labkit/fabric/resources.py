"""자원 관리 (NDFC Resource Manager 처럼): VLAN · VNI · 주소 풀을 어디에 얼마나 썼는지, 다음 빈 값, 패브릭 사이 겹침.

  POOLS                     기본 풀. 의도 pools: 로 바꿀 수 있고, 모델이 테넌트 값이 풀 안인지 확인한다
  usage(fab, others)        풀마다 사용 · 전체 · 항목 · 다음 빈 값, 주소 대역 사용량, 다른 패브릭과 겹치는 것
"""
import ipaddress

POOLS = {"vlan": "2-3899", "l3vlan": "3900-3967", "l2vni": "10000-49999", "l3vni": "50000-59999"}
LABEL = {"vlan": "VLAN", "l3vlan": "L3 VLAN (NX-OS 리프)", "l2vni": "L2 VNI", "l3vni": "L3 VNI"}


def parse_range(text):
    """'2-3899' 또는 '10,20,100-200' → [(시작, 끝)]"""
    out = []
    for part in str(text).replace(" ", "").split(","):
        if not part:
            continue
        a, _, b = part.partition("-")
        a, b = int(a), int(b or a)
        if a > b:
            raise ValueError(f"풀 범위가 거꾸로: {part}")
        out.append((a, b))
    if not out:
        raise ValueError("풀이 비어 있음")
    return out


def pools(raw):
    p = {**POOLS, **{k: str(v) for k, v in ((raw or {}).get("pools") or {}).items() if k in POOLS}}
    return {k: parse_range(v) for k, v in p.items()}


def inside(rs, n):
    return any(a <= n <= b for a, b in rs)


def size(rs):
    return sum(b - a + 1 for a, b in rs)


def next_free(rs, used, count=1):
    out = []
    for a, b in rs:
        for n in range(a, b + 1):
            if n not in used:
                out.append(n)
                if len(out) == count:
                    return out
    return out


def check(raw, tenants):
    """테넌트 값이 풀 밖이면 ValueError (모델 parse 에서 부름)"""
    ps = pools(raw)
    for t in tenants:
        if not inside(ps["l3vni"], t["l3vni"]):
            raise ValueError(f"테넌트 {t['name']} L3 VNI {t['l3vni']} 가 풀({_pool_text(raw, 'l3vni')}) 밖")
        if not inside(ps["l3vlan"], t["l3vlan"]):
            raise ValueError(f"테넌트 {t['name']} L3 VLAN {t['l3vlan']} 가 풀({_pool_text(raw, 'l3vlan')}) 밖")
        for v in t["vlans"]:
            if not inside(ps["vlan"], v["id"]):
                raise ValueError(f"VLAN {v['id']} 이 풀({_pool_text(raw, 'vlan')}) 밖")
            if not inside(ps["l2vni"], v["vni"]):
                raise ValueError(f"VNI {v['vni']} 가 풀({_pool_text(raw, 'l2vni')}) 밖")


def _pool_text(raw, k):
    return str(((raw or {}).get("pools") or {}).get(k) or POOLS[k])


def _net_use(net, used, label):
    n = ipaddress.ip_network(net, strict=False)
    return {"name": label, "net": str(n), "used": len(used), "total": n.num_addresses, "items": sorted(used, key=ipaddress.ip_address)}


def usage(fab, others=()):
    ps = pools(fab.raw)
    used = {"vlan": {}, "l3vlan": {}, "l2vni": {}, "l3vni": {}}
    for t in fab.tenants:
        used["l3vlan"][t["l3vlan"]] = t["name"]
        used["l3vni"][t["l3vni"]] = t["name"]
        for v in t["vlans"]:
            used["vlan"][v["id"]] = f"{t['name']} · {v['gateway']}"
            used["l2vni"][v["vni"]] = f"{t['name']} VLAN {v['id']}"
    out = []
    for k in ("vlan", "l2vni", "l3vni", "l3vlan"):
        out.append({"pool": k, "label": LABEL[k], "range": _pool_text(fab.raw, k), "total": size(ps[k]),
                    "used": len(used[k]), "items": [{"value": n, "by": by} for n, by in sorted(used[k].items())],
                    "next": next_free(ps[k], used[k], 3)})
    u = fab.raw.get("underlay") or {}
    nets = [_net_use(u["loopback0"], [d.lo0 for d in fab.devices], "Loopback0 (라우터 ID · EVPN)"),
            _net_use(u["vtep"], [d.vtep for d in fab.by_role("leaf")], "VTEP (Loopback1)"),
            _net_use(u["p2p"], [p.ip for d in fab.devices for p in d.links], "P2P /31 (패브릭 링크)")]
    if fab.mgmt:
        nets.append(_net_use(fab.mgmt["net"], [d.mgmt_ip for d in fab.devices], "관리망"))
    for t in fab.tenants:
        for v in t["vlans"]:
            hs = [h.ip.split("/")[0] for h in fab.hosts if h.vlan == v["id"]] + [v["gw_ip"]]
            nets.append(_net_use(str(v["net"]), hs, f"{t['name']} VLAN {v['id']} (게이트웨이 · 호스트)"))
    asn = [{"device": d.name, "asn": d.asn} for d in fab.devices]

    # 다른 패브릭과 겹치는 것: 관리 주소는 충돌, VNI 는 같은 테넌트 이름이면 정상(멀티 패브릭 테넌트), 아니면 주의
    clash = []
    mine_mgmt = {d.mgmt_ip: d.name for d in fab.devices if d.mgmt_ip}
    mine_vni = {**{v["vni"]: (t["name"], f"VLAN {v['id']}") for t in fab.tenants for v in t["vlans"]},
                **{t["l3vni"]: (t["name"], "L3") for t in fab.tenants}}
    for o in others:
        if o.name == fab.name:
            continue
        for d in o.devices:
            if d.mgmt_ip and d.mgmt_ip in mine_mgmt:
                clash.append({"level": "bad", "fabric": o.name, "what": f"관리 주소 {d.mgmt_ip}",
                              "detail": f"{mine_mgmt[d.mgmt_ip]} ↔ {o.name} {d.name}"})
        for t in o.tenants:
            for vni, what in [(v["vni"], f"VLAN {v['id']}") for v in t["vlans"]] + [(t["l3vni"], "L3")]:
                if vni in mine_vni:
                    same = mine_vni[vni][0] == t["name"]
                    clash.append({"level": "info" if same else "warn", "fabric": o.name, "what": f"VNI {vni}",
                                  "detail": (f"같은 테넌트 {t['name']} ({what}) — 여러 패브릭 테넌트로 맞춤" if same
                                             else f"여기 {mine_vni[vni][0]} {mine_vni[vni][1]} ↔ {o.name} {t['name']} {what} — 패브릭을 잇는다면 겹침")})
    return {"pools": out, "nets": nets, "asn": asn, "clash": clash}

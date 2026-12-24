"""규칙 → 스위치 설정 (Arista EOS · Cisco NX-OS).

주의 (12/23 실측): 우리 가상 장비는 데이터 평면 ACL 을 집행하지 않는다.
  - vEOS-lab 4.29 : SVI · 포트 'ip access-group' 명령 자체를 거부 (not supported on this hardware platform)
  - N9Kv 10.3     : 명령은 받지만 카운터 0, 패킷 그대로 통과
→ 여기서 만든 설정은 실장비용. 실습망 실증은 호스트 방화벽(render_host)으로 한다.
"""
import ipaddress

import compile as C


def acl_name(*parts):
    return "-".join(p.upper() for p in parts)[:63]


def _addr(p, platform):
    if p == "any":
        return "any"
    n = ipaddress.ip_network(p)
    if n.prefixlen == 32:
        return f"host {n.network_address}"
    return str(n)


def _port(pr):
    if pr is None:
        return ""
    return f" eq {pr[0]}" if pr[0] == pr[1] else f" range {pr[0]} {pr[1]}"


def acl_lines(rules, platform):
    """규칙 → 'seq permit ...' 줄 목록 (EOS · NX-OS 문법이 이 범위에선 같음)"""
    out, seq = [], 10
    for r in rules:
        out.append(f"{seq} remark {r['note']}"[:100])
        seq += 10
        proto = r["proto"]
        src = _addr(r["src"], platform) + _port(r["sport"])
        dst = _addr(r["dst"], platform) + _port(r["dport"])
        ic = f" {r['icmp']}" if r.get("icmp") else ""
        out.append(f"{seq} {r['action']} {proto} {src} {dst}{ic}")
        seq += 10
    return out


def _acl_block(name, lines, platform):
    ind = "   " if platform == "eos" else "  "
    head = f"ip access-list {name}"
    body = [f"{ind}statistics per-entry"] if platform == "nxos" else ["   counters per-entry"]
    return [head] + body + [ind + ln for ln in lines]


def leaf_config(m, device):
    """이 장비(리프)에 들어갈 EPG ACL 전부 → (설정 줄, 요약 목록)"""
    plat = device["platform"]
    ind = "   " if plat == "eos" else "  "
    cfg, summ = [], []
    for t, tp in m.pol.items():
        epg_of = m.epg_of_net(t)
        for net_name, epg in epg_of.items():
            for d, n in m.leaves_for(t, net_name):
                if d["name"] != device["name"]:
                    continue
                rules = C.leaf_rules(m, t, epg, net_name)
                if not rules:
                    continue
                name = acl_name("EPG", t, net_name)
                cfg += [f"! {t} / EPG {epg} / {net_name} (VLAN {n['vlan']})"]
                cfg += _acl_block(name, acl_lines(rules, plat), plat)
                cfg += [f"interface Vlan{n['vlan']}", f"{ind}ip access-group {name} in", "!"]
                summ.append(dict(tenant=t, epg=epg, network=net_name, vlan=n["vlan"], acl=name, rules=len(rules)))
    return cfg, summ


def border_config(m, device):
    plat = device["platform"]
    ind = "   " if plat == "eos" else "  "
    cfg, summ = [], []
    for t, tp in m.pol.items():
        for ext, xd in (tp.get("external_epgs") or {}).items():
            ifn = (xd.get("l3out") or {}).get(device["name"])
            if not ifn:
                continue
            rules = C.border_rules(m, t, ext)
            if not rules:
                continue
            name = acl_name("L3OUT", t, ext)
            cfg += [f"! {t} / 외부 EPG {ext} ({', '.join(xd['prefixes'])})"]
            cfg += _acl_block(name, acl_lines(rules, plat), plat)
            cfg += [f"interface {ifn}", f"{ind}ip access-group {name} in", "!"]
            summ.append(dict(tenant=t, epg=ext, interface=ifn, acl=name, rules=len(rules)))
    return cfg, summ


def delete_config(summ, device):
    """요약(leaf_config · border_config 결과) → 되돌리기 설정"""
    ind = "   " if device["platform"] == "eos" else "  "
    out = []
    for s in summ:
        if "graph" in s:          # PBR
            if device["platform"] == "eos":
                out += [f"interface Vlan{s['vlan']}", f"   no service-policy type pbr input {s['policy']}",
                        f"no policy-map type pbr {s['policy']}", f"no class-map type pbr {s['acl']}", f"no ip access-list {s['acl']}"]
            else:
                out += [f"interface Vlan{s['vlan']}", f"  no ip policy route-map {s['policy']}",
                        f"no route-map {s['policy']}", f"no ip access-list {s['acl']}"]
            continue
        out += [f"interface {s.get('interface') or 'Vlan' + str(s['vlan'])}", f"{ind}no ip access-group {s['acl']} in",
                f"no ip access-list {s['acl']}"]
    return _uniq_blocks(out)


def _uniq_blocks(lines):
    """같은 'no ...' 줄이 두 번 나오지 않게 (interface 줄은 그대로)"""
    seen, out = set(), []
    for ln in lines:
        if ln.startswith("no ") and ln in seen:
            continue
        seen.add(ln)
        out.append(ln)
    return out


# ---------------------------------------------------------------------
# 8-4 서비스 그래프 (PBR)
# ---------------------------------------------------------------------
def sg_rules(m, t, sg):
    """서비스 그래프 = 계약 트래픽을 서비스 장비로 돌림. 양방향(대칭) 필요
    fwd : consumer SVI 에서 consumer → provider (목적지 포트)
    rev : provider SVI 에서 provider → consumer (출발지 포트)"""
    c = next(c for c in m.pol[t]["contracts"] if c["name"] == sg["contract"])
    fwd, rev = [], []
    for proto, pr in C.entries(m, t, c):
        for s in m.epg_prefixes(t, c["consumer"]):
            for d in m.epg_prefixes(t, c["provider"]):
                fwd.append(C._r("permit", proto, s, d, dport=pr, note=f"{sg['name']} 가는 길"))
                rev.append(C._r("permit", proto, d, s, sport=pr, note=f"{sg['name']} 오는 길"))
    return c, fwd, rev


def sg_config(m, device):
    plat = device["platform"]
    cfg, summ = [], []
    for t, tp in m.pol.items():
        epg_of = m.epg_of_net(t)
        for sg in tp.get("service_graphs") or []:
            c, fwd, rev = sg_rules(m, t, sg)
            hop = sg["node"]["ip"]
            for side, rules, epg in (("FWD", fwd, c["consumer"]), ("REV", rev, c["provider"])):
                for net_name in [n for n, e in epg_of.items() if e == epg]:
                    for d, n in m.leaves_for(t, net_name):
                        if d["name"] != device["name"]:
                            continue
                        acl = acl_name("SG", t, sg["name"], side)
                        pol = acl_name("PBR", t, net_name)
                        lines = [ln for ln in acl_lines(rules, plat) if " remark " not in ln]
                        if plat == "eos":
                            cfg += _acl_block(acl, lines, plat)[:1] + ["   " + ln for ln in lines]
                            cfg += [f"class-map type pbr match-any {acl}", f"   10 match ip access-group {acl}",
                                    f"policy-map type pbr {pol}", f"   10 class {acl}", f"      set nexthop {hop}",
                                    f"interface Vlan{n['vlan']}", f"   service-policy type pbr input {pol}", "!"]
                        else:
                            cfg += ["feature pbr"] if "feature pbr" not in cfg else []
                            cfg += _acl_block(acl, lines, plat)[:1] + ["  " + ln for ln in lines]
                            cfg += [f"route-map {pol} permit 10", f"  match ip address {acl}", f"  set ip next-hop {hop}",
                                    f"interface Vlan{n['vlan']}", f"  ip policy route-map {pol}", "!"]
                        summ.append(dict(tenant=t, graph=sg["name"], side=side, vlan=n["vlan"], acl=acl, policy=pol, next_hop=hop))
    return cfg, summ


def device_config(m, device):
    """장비 하나의 lab8 설정 전체 (EPG ACL + L3Out ACL + PBR)"""
    out, summ = [], []
    for fn in (leaf_config, border_config, sg_config):
        c, s = fn(m, device)
        out += c
        summ += s
    return out, summ

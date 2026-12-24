"""계약 → 규칙 계산 (장비·호스트·APIC 공통의 중간 형태).

규칙 하나 = dict(action, proto, src, dst, sport, dport, note)
  src/dst  : 접두사 문자열 또는 "any"
  sport/dport : (lo, hi) 또는 None
ACI 동작을 따름
  - 같은 EPG 안은 계약 없이 허용
  - 계약 = consumer 가 provider 의 포트로 시작하는 통신 허용, 응답은 반대 방향(reverse filter ports)
  - any = vzAny (VRF 안 모든 EPG, 외부 EPG 포함)
  - 내부 EPG 서브넷을 외부 EPG(0.0.0.0/0 등)보다 먼저 분류 (최장 일치)
"""
import ipaddress

from model import ANY


def _ports(ent):
    if ent["proto"] not in ("tcp", "udp") or not ent.get("ports"):
        return [None]
    out = []
    for p in ent["ports"]:
        if isinstance(p, int):
            out.append((p, p))
        else:
            a, b = str(p).split("-")
            out.append((int(a), int(b)))
    return out


def entries(m, t, contract):
    """계약의 필터 항목을 (proto, (lo,hi)|None) 목록으로"""
    filters = m.pol[t].get("filters") or {}
    out = []
    for fn in contract["filters"]:
        for ent in filters[fn]:
            for pr in _ports(ent):
                out.append((ent["proto"], pr))
    return out


def _side(m, t, name, me=None):
    """계약 한쪽 → 실제 EPG 목록 (any 는 VRF 안 모든 EPG)"""
    if name == ANY:
        return [e for e in m.epgs(t) if e != me]
    return [name]


def pairs(m, t):
    """(consumer, provider, contract, proto, ports) — any 를 풀어서"""
    out = []
    for c in m.pol[t].get("contracts") or []:
        for cons in _side(m, t, c["consumer"]):
            for prov in _side(m, t, c["provider"]):
                if cons == prov:
                    continue
                if m.is_external(t, cons) and m.is_external(t, prov):
                    continue
                for proto, pr in entries(m, t, c):
                    out.append(dict(consumer=cons, provider=prov, contract=c["name"], proto=proto, ports=pr))
    return out


def _pmatch(rule_proto, rule_ports, proto, port):
    if rule_proto == "ip":
        return True
    if rule_proto != proto:
        return False
    if rule_ports is None or port is None:
        return rule_ports is None
    return rule_ports[0] <= port <= rule_ports[1]


def allowed(m, t, src, dst, proto, port=None):
    """src EPG 가 dst EPG 로 (proto, port) 통신을 시작할 수 있나 → 허용 근거 목록 (빈 목록 = 차단)"""
    mode = m.pol[t].get("mode", "whitelist")
    if mode == "permit-all":
        return ["permit-all"]
    if src == dst:
        return ["같은 EPG"]
    return sorted({p["contract"] for p in pairs(m, t)
                   if p["consumer"] == src and p["provider"] == dst and _pmatch(p["proto"], p["ports"], proto, port)})


def _svc(proto, pr):
    if proto in ("icmp", "ip") or pr is None:
        return proto
    return f"{proto}/{pr[0]}" if pr[0] == pr[1] else f"{proto}/{pr[0]}-{pr[1]}"


def matrix(m, t):
    """{(consumer, provider): ["tcp/3306 (web-to-db)", ...]} — 허용 표"""
    out = {}
    for p in pairs(m, t):
        out.setdefault((p["consumer"], p["provider"]), []).append(f"{_svc(p['proto'], p['ports'])} ({p['contract']})")
    return {k: sorted(set(v)) for k, v in out.items()}


# ---------------------------------------------------------------------
def _pfx(p):
    return "any" if ipaddress.ip_network(p).prefixlen == 0 else p


def _r(action, proto, src, dst, sport=None, dport=None, note="", icmp=None):
    """icmp: None(모든 종류) | "echo"(요청) | "echo-reply"(응답) — 상태 없는 ACL 에서 시작 방향을 가르기 위해"""
    return dict(action=action, proto=proto, src=_pfx(src) if src != "any" else "any",
                dst=_pfx(dst) if dst != "any" else "any", sport=sport, dport=dport, note=note,
                icmp=icmp if proto == "icmp" else None)


def leaf_rules(m, t, epg, net_name):
    """리프 SVI(이 네트워크) 들어오는 방향 ACL — 출발지는 이 네트워크 서브넷"""
    if m.pol[t].get("mode", "whitelist") == "permit-all":
        return []
    nets = m.nets(t)
    mine = m.net_prefixes(nets[net_name])
    gw = nets[net_name]["gw"]
    gws = sorted({str(ipaddress.ip_interface(g).ip) for g in (gw.values() if isinstance(gw, dict) else [gw])})
    internal, external = [], []
    for src in mine:
        for g in gws:
            internal.append(_r("permit", "icmp", src, f"{g}/32", note="자기 게이트웨이", icmp="echo"))
        for other in m.epg_prefixes(t, epg):
            if other not in mine:
                internal.append(_r("permit", "ip", src, other, note=f"같은 EPG {epg}"))
        for p in pairs(m, t):
            if p["consumer"] == epg:            # 내가 시작
                for dst in m.epg_prefixes(t, p["provider"]):
                    r = _r("permit", p["proto"], src, dst, dport=p["ports"], note=f"{p['contract']} → {p['provider']}", icmp="echo")
                    (external if m.is_external(t, p["provider"]) else internal).append(r)
            if p["provider"] == epg:            # 응답
                for dst in m.epg_prefixes(t, p["consumer"]):
                    r = _r("permit", p["proto"], src, dst, sport=p["ports"], note=f"{p['contract']} 응답 → {p['consumer']}",
                           icmp="echo-reply")
                    (external if m.is_external(t, p["consumer"]) else internal).append(r)
    # 자기 서브넷도 넣는다: 빼 두면 외부(any) 허용 줄이 자기 서브넷 쪽 패킷까지 허용 (8-19 Batfish 차등 분석이 찾음)
    deny_internal = [_r("deny", "ip", "any", d, note="VRF 안 다른 EPG (계약 없음)" if d not in mine else "자기 서브넷 (SVI 로 올 일 없음)")
                     for d in m.internal_prefixes(t)]
    return _dedup(internal + deny_internal + external + [_r("deny", "ip", "any", "any", note="whitelist 기본 차단")])


def border_rules(m, t, ext):
    """보더 리프 L3Out 인터페이스 들어오는 방향 — 외부 → 내부"""
    if m.pol[t].get("mode", "whitelist") == "permit-all":
        return []
    out = []
    srcs = m.epg_prefixes(t, ext)
    for p in pairs(m, t):
        for src in srcs:
            if p["consumer"] == ext:
                for dst in m.epg_prefixes(t, p["provider"]):
                    out.append(_r("permit", p["proto"], src, dst, dport=p["ports"], note=f"{p['contract']} → {p['provider']}", icmp="echo"))
            if p["provider"] == ext:
                for dst in m.epg_prefixes(t, p["consumer"]):
                    out.append(_r("permit", p["proto"], src, dst, sport=p["ports"], note=f"{p['contract']} 응답 → {p['consumer']}",
                                  icmp="echo-reply"))
    out += [_r("deny", "ip", "any", d, note="내부 EPG (계약 없음)") for d in m.internal_prefixes(t)]
    out.append(_r("permit", "ip", "any", "any", note="그 밖 (BGP · 통과) — 내부 EPG 가 아니면 이 ACL 대상 아님"))
    return _dedup(out)


def host_rules(m, t, epg):
    """엔드포인트(호스트) 들어오는 방향 — 상태 기반. provider 쪽에서 막는다 (분산 방화벽)"""
    if m.pol[t].get("mode", "whitelist") == "permit-all":
        return []
    internal, external = [], []
    for src in m.epg_prefixes(t, epg):
        internal.append(_r("permit", "ip", src, "any", note=f"같은 EPG {epg}"))
    for p in pairs(m, t):
        if p["provider"] != epg:
            continue
        for src in m.epg_prefixes(t, p["consumer"]):
            r = _r("permit", p["proto"], src, "any", dport=p["ports"], note=f"{p['contract']} ← {p['consumer']}")
            (external if m.is_external(t, p["consumer"]) else internal).append(r)
    deny_internal = [_r("deny", "ip", d, "any", note="VRF 안 다른 EPG") for d in m.internal_prefixes(t)
                     if d not in m.epg_prefixes(t, epg)]
    return _dedup(internal + deny_internal + external + [_r("deny", "ip", "any", "any", note="whitelist 기본 차단")])


def _dedup(rules):
    seen, out = set(), []
    for r in rules:
        k = (r["action"], r["proto"], r["src"], r["dst"], r["sport"], r["dport"], r.get("icmp"))
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def evaluate(rules, src_ip, dst_ip, proto, sport=None, dport=None, icmp="echo"):
    """규칙 목록을 위에서부터 따라가 첫 일치 → (action, rule). 시험·영향 분석용 모의 장비"""
    a, b = ipaddress.ip_address(src_ip), ipaddress.ip_address(dst_ip)
    for r in rules:
        if r["src"] != "any" and a not in ipaddress.ip_network(r["src"]):
            continue
        if r["dst"] != "any" and b not in ipaddress.ip_network(r["dst"]):
            continue
        if r["proto"] != "ip" and r["proto"] != proto:
            continue
        if r.get("icmp") and r["icmp"] != icmp:
            continue
        if r["sport"] and not (sport and r["sport"][0] <= sport <= r["sport"][1]):
            continue
        if r["dport"] and not (dport and r["dport"][0] <= dport <= r["dport"][1]):
            continue
        return r["action"], r
    return "permit", None    # 규칙 없음 = ACL 없음

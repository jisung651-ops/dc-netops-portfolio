"""장비 running-config 읽기 → 테넌트 정보 / 정책과 비교(점검·드리프트) / 정책 반영 제안(가져오기)

입력은 중앙 백업 저장소(backups.git)에 모인 장비별 설정 파일. 장비에 직접 붙지 않는다.
  facts(platform, text)        → 장비에 실제로 있는 VRF·네트워크
  expected(policy, inv, dev)   → 정책대로라면 있어야 할 VRF·네트워크 (lib/policy.placement 와 같은 규칙)
  compare(exp, got)            → 항목별 일치/없음/다름/정책에 없음
  missing_lines(want, running) → 넣을 설정 중 장비에 없는 줄 (Ansible match: line 과 같은 방식, 미리보기용)
  propose(policy, inv, facts)  → 장비에서 읽은 값으로 정책을 채우는 제안 (게이트웨이, 정책에 없는 테넌트·네트워크)
"""
import re

import policy as P

SKIP_VRF = {"management", "default", "mgmt", "MGMT"}


# ---------------------------------------------------------------------
# 설정 → 들여쓰기 트리
# ---------------------------------------------------------------------
def tree(text):
    """[(줄, [자식...]), ...] — '!' 주석·빈 줄은 뺀다"""
    root = []
    stack = [(-1, root)]
    for raw in text.splitlines():
        line = raw.rstrip()
        s = line.strip()
        if not s or s.startswith("!") or s.startswith("#"):
            continue
        ind = len(line) - len(line.lstrip())
        while stack and ind <= stack[-1][0]:
            stack.pop()
        node = (s, [])
        stack[-1][1].append(node)
        stack.append((ind, node[1]))
    return root


def paths(text):
    """설정의 모든 줄을 (부모 줄..., 줄) 튜플 집합으로"""
    out = set()

    def walk(nodes, parents):
        for s, ch in nodes:
            p = parents + (s,)
            out.add(p)
            walk(ch, p)
    walk(tree(text), ())
    return out


def missing_lines(want, running):
    """want(넣을 설정)에서 running(장비 설정)에 없는 줄 → 들여쓰기 유지한 줄 목록 (부모 줄은 문맥으로 포함)"""
    have = paths(running)
    out = []

    def walk(nodes, parents, depth):
        for s, ch in nodes:
            p = parents + (s,)
            if s.startswith("no "):
                if p not in have:                   # 'no shutdown'·'no ip redirects' 처럼 running 에 그대로 보이는 줄은 이미 있음 (12/01)
                    out.append(("+", depth, s, parents))
                continue
            sub_before = len(out)
            if p not in have:
                out.append(("+", depth, s, parents))
                walk(ch, p, depth + 1)
            else:
                walk(ch, p, depth + 1)
                if len(out) > sub_before:       # 자식이 바뀌면 부모 줄을 문맥으로
                    out.insert(sub_before, (" ", depth, s, parents))
    walk(tree(want), (), 0)
    return [(mark, "  " * d + s) for mark, d, s, _ in out]


def related(text, pats):
    """설정에서 pats(정규식) 중 하나라도 맞는 줄(+ 그 하위 전부)과, 맞는 줄을 품은 부모 줄(문맥)만 골라
    [(깊이, 줄, 경로)] — 드리프트 화면에서 항목별 '정책 줄 / 장비 줄'을 보여 줄 때 씀 (12/01)"""
    rx = [re.compile(p) for p in pats]

    def every(nodes, parents, depth):
        res = []
        for s, ch in nodes:
            p = parents + (s,)
            res.append((depth, s, p))
            res.extend(every(ch, p, depth + 1))
        return res

    def walk(nodes, parents, depth):
        res = []
        for s, ch in nodes:
            p = parents + (s,)
            if any(r.search(s) for r in rx):
                res.append((depth, s, p))
                res.extend(every(ch, p, depth + 1))
            else:
                sub = walk(ch, p, depth + 1)
                if sub:
                    res.append((depth, s, p))
                    res.extend(sub)
        return res
    return walk(tree(text), (), 0)


def side_by_side(want, running, pats):
    """항목 관련 줄을 양쪽에서 골라 표시: 정책 쪽 '+' = 장비에 없음, 장비 쪽 '-' = 정책에 없음, ' ' = 같음"""
    wp, rp = paths(want), paths(running)
    w = [("+" if p not in rp else " ", "  " * d + s) for d, s, p in related(want, pats)]
    r = [("-" if p not in wp else " ", "  " * d + s) for d, s, p in related(running, pats)]
    return w, r


# ---------------------------------------------------------------------
# 설정 → 테넌트 정보
# ---------------------------------------------------------------------
def _ints(spec):
    out = []
    for part in spec.split(","):
        part = part.strip()
        if re.fullmatch(r"\d+-\d+", part):
            a, b = map(int, part.split("-"))
            out += list(range(a, b + 1))
        elif part.isdigit():
            out.append(int(part))
    return out


def _mac(m):
    h = re.sub(r"[^0-9a-f]", "", str(m).lower())
    return f"{h[0:4]}.{h[4:8]}.{h[8:12]}" if len(h) == 12 else str(m)


def _rt(s):
    """'65000:50201' 형식만 (auto 등은 그대로)"""
    return s.strip()


def facts(platform, text):
    """{'vrfs': {이름: {l3vni, rt:set, rd}}, 'nets': {vlan: {name, vni, vrf, gw, nve, evpn, rt:set}}, 'anycast_mac'}"""
    t = tree(text)
    vrfs, nets = {}, {}
    mac = None
    plists = set()                                       # BGW 사이트 간 필터 대역 줄 (이름, seq, 대역) — permit 만 (12/03)

    def net(v):
        return nets.setdefault(v, {"name": None, "vni": None, "vrf": None, "gw": None,
                                   "nve": False, "evpn": False, "rt": set(), "rd": None})

    def vrf(n):
        return vrfs.setdefault(n, {"l3vni": None, "rt": set(), "rd": None, "bgp": False})

    for s, ch in t:
        m = re.fullmatch(r"vlan (\S+)", s)
        if m:
            ids = _ints(m.group(1))
            for v in ids:
                if len(ids) == 1:
                    n = net(v)
                    for c, _ in ch:
                        if c.startswith("name "):
                            n["name"] = c[5:].strip()
                        elif c.startswith("vn-segment "):
                            n["vni"] = int(c.split()[1])
            continue
        m = re.fullmatch(r"vrf (?:context|instance) (\S+)", s)
        if m:
            if m.group(1) in SKIP_VRF:
                continue
            v = vrf(m.group(1))
            for c, cc in ch:
                if c.startswith("vni "):
                    v["l3vni"] = int(c.split()[1])
                elif c.startswith("rd "):
                    v["rd"] = c[3:].strip()
                elif c.startswith("address-family"):
                    for g, _ in cc:
                        m2 = re.fullmatch(r"route-target (both|import|export) (\S+)( evpn)?", g)
                        if m2 and m2.group(3):
                            dirs = ["import", "export"] if m2.group(1) == "both" else [m2.group(1)]
                            v["rt"].update(f"{d}:{_rt(m2.group(2))}" for d in dirs)
            continue
        m = re.fullmatch(r"interface Vlan(\d+)", s, re.I)
        if m:
            vid = int(m.group(1))
            vrf_name, gw, vip = None, None, None
            for c, cc in ch:
                m2 = re.fullmatch(r"vrf (?:member )?(\S+)", c)
                if m2:
                    vrf_name = m2.group(1)
                m2 = re.fullmatch(r"ip address (?:virtual )?(\S+/\d+)", c)
                if m2:
                    gw = m2.group(1)
                if re.fullmatch(r"hsrp \d+", c):            # F&L 중앙 게이트웨이: HSRP 가상 IP 가 게이트웨이 (12/01)
                    for g, _ in cc:
                        m3 = re.fullmatch(r"ip (\d+\.\d+\.\d+\.\d+)", g)
                        if m3:
                            vip = m3.group(1)
            if vip and gw:
                gw = f"{vip}/{gw.split('/')[1]}"
            if vrf_name and vrf_name not in SKIP_VRF:
                n = net(vid)
                n["vrf"], n["gw"] = vrf_name, gw
            continue
        if s == "interface nve1":
            for c, cc in ch:
                m2 = re.fullmatch(r"member vni (\d+)( associate-vrf)?", c)
                if m2 and not m2.group(2):
                    vni = int(m2.group(1))
                    for n in nets.values():
                        if n["vni"] == vni:
                            n["nve"] = True
            continue
        if s == "interface Vxlan1":
            for c, _ in ch:
                m2 = re.fullmatch(r"vxlan vlan (\S+) vni (\S+)", c)
                if m2:
                    for v, vni in zip(_ints(m2.group(1)), _ints(m2.group(2))):
                        n = net(v)
                        n["vni"], n["nve"] = vni, True
                m2 = re.fullmatch(r"vxlan vrf (\S+) vni (\d+)", c)
                if m2 and m2.group(1) not in SKIP_VRF:
                    vrf(m2.group(1))["l3vni"] = int(m2.group(2))
            continue
        if s == "evpn":                                  # NX-OS L2 VNI
            for c, cc in ch:
                m2 = re.fullmatch(r"vni (\d+) l2", c)
                if m2:
                    vni = int(m2.group(1))
                    for n in nets.values():
                        if n["vni"] == vni:
                            n["evpn"] = True
                            for g, _ in cc:
                                m3 = re.fullmatch(r"route-target (both|import|export) (\S+)", g)
                                if m3:
                                    dirs = ["import", "export"] if m3.group(1) == "both" else [m3.group(1)]
                                    n["rt"].update(f"{d}:{m3.group(2)}" for d in dirs)
                                elif g.startswith("rd "):
                                    n["rd"] = g[3:].strip()
            continue
        m = re.fullmatch(r"router bgp (\d+)", s)
        if m:
            for c, cc in ch:
                m2 = re.fullmatch(r"vrf (\S+)", c)
                if m2 and m2.group(1) not in SKIP_VRF:
                    v = vrf(m2.group(1))
                    v["bgp"] = True
                    for g, _ in cc:                      # EOS: route-target import evpn X
                        m3 = re.fullmatch(r"route-target (both|import|export) evpn (\S+)", g)
                        if m3:
                            dirs = ["import", "export"] if m3.group(1) == "both" else [m3.group(1)]
                            v["rt"].update(f"{d}:{m3.group(2)}" for d in dirs)
                        elif g.startswith("rd "):
                            v["rd"] = g[3:].strip()
                m2 = re.fullmatch(r"vlan (\d+)", c)      # EOS MAC-VRF
                if m2:
                    n = net(int(m2.group(1)))
                    n["evpn"] = True
                    for g, _ in cc:
                        m3 = re.fullmatch(r"route-target (both|import|export) (\S+)", g)
                        if m3:
                            dirs = ["import", "export"] if m3.group(1) == "both" else [m3.group(1)]
                            n["rt"].update(f"{d}:{m3.group(2)}" for d in dirs)
                        elif g.startswith("rd "):
                            n["rd"] = g[3:].strip()
            continue
        m = re.fullmatch(r"ip prefix-list (\S+) seq (\d+) permit (\S+)", s)
        if m:
            plists.add((m.group(1), int(m.group(2)), m.group(3)))
            continue
        m = re.fullmatch(r"(?:fabric forwarding anycast-gateway-mac|ip virtual-router mac-address) (\S+)", s)
        if m:
            mac = _mac(m.group(1))
    # Nexus: L3 VNI용 VLAN(vn-segment = VRF vni)은 네트워크가 아님
    l3 = {v["l3vni"] for v in vrfs.values() if v["l3vni"]}
    nets = {k: v for k, v in nets.items() if v["vni"] not in l3}
    # VXLAN 과 상관없는 VLAN(MLAG·vPC 피어 등)은 뺌
    nets = {k: v for k, v in nets.items() if v["vni"] or v["vrf"]}
    return {"vrfs": vrfs, "nets": nets, "anycast_mac": mac, "plists": plists}


# ---------------------------------------------------------------------
# 정책 → 장비에 있어야 할 것
# ---------------------------------------------------------------------
def expected(policy, device, inv=None):
    """F&L 사이트(12/01): BVTEP·리프 VRF 는 L3 VNI 없음(있기만 하면 됨), 네트워크는 EVPN·RT 없음,
    게이트웨이는 BVTEP(vtep)의 HSRP 가상 IP. BGW 는 EVPN 쪽이라 2세대와 같음"""
    if inv is not None and "overlay" not in device:
        device = dict(device, overlay=(inv.get("sites") or {}).get(device["site"], {}).get("overlay", "evpn"))
    fl = device.get("overlay") == "flood-learn"
    vrfs, nets = P.placement(policy, device)
    rt = policy["defaults"]["rt_asn"]
    lo = P.lo0(inv, device) if inv else None
    ev = {}
    for t in vrfs:
        if fl and device["role"] != "bgw":
            ev[t["name"]] = {"l3vni": None, "rt": set(), "rd": None}
        else:
            ev[t["name"]] = {"l3vni": t["l3vni"], "rt": {f"import:{rt}:{t['l3vni']}", f"export:{rt}:{t['l3vni']}"},
                             "rd": P.vrf_rd(policy["defaults"], lo, t["l3vni"], device["platform"]) if lo or device["platform"] != "eos" else None}
    gw_role = "vtep" if fl else "leaf"
    en = {}
    for n in nets:
        en[n["vlan"]] = {"name": n["name"], "vni": n["vni"], "tenant": n["tenant"],
                         "vrf": n["tenant"] if device["role"] == gw_role and n.get("gw") else None,
                         "gw": n.get("gw") if device["role"] == gw_role else None,
                         "rt": set() if fl else {f"import:{rt}:{n['vni']}", f"export:{rt}:{n['vni']}"},
                         "evpn": not fl}
    return {"vrfs": ev, "nets": en, "filters": P.evpn_filters(policy, device),
            "anycast_mac": _mac(policy["defaults"]["anycast_gw_mac"]) if device["role"] == "leaf" and nets and not fl else None}


def compare(exp, got):
    """항목 목록 [{kind: vrf|net, key, label, tenant, state: ok|missing|diff|extra, detail:[...], note}]"""
    items = []
    for name, e in exp["vrfs"].items():
        g = got["vrfs"].get(name)
        it = {"kind": "vrf", "key": f"vrf:{name}", "label": name, "tenant": name}
        if e["l3vni"] is None:                       # F&L 중앙 게이트웨이 VRF — 있기만 하면 됨
            it.update(state="ok" if g else "missing", detail=[] if g else [f"VRF {name} 없음"])
        elif not g or not g["l3vni"]:
            it.update(state="missing", detail=[f"VRF {name} (L3 VNI {e['l3vni']}) 없음"])
        else:
            d = []
            if g["l3vni"] != e["l3vni"]:
                d.append(f"L3 VNI {g['l3vni']} (정책 {e['l3vni']})")
            lack = sorted(e["rt"] - g["rt"])
            if lack:
                d.append("RT 없음: " + ", ".join(lack))
            for f in exp.get("filters") or []:       # BGW 대역 줄 (L3 확장 네트워크, 12/03)
                if f["tenant"] == name and (f["list"], f["seq"], f["prefix"]) not in got.get("plists", set()):
                    d.append(f"BGW 대역 줄 없음: ip prefix-list {f['list']} seq {f['seq']} permit {f['prefix']}")
            it.update(state="diff" if d else "ok", detail=d)
            if e.get("rd") and g.get("rd") and g["rd"] != e["rd"]:     # RD 는 사이트 안에서만 쓰여 드리프트로 세지 않고 참고만
                it["note"] = f"RD {g['rd']} (정책 규칙 {e['rd']})"
        items.append(it)
    for vid, e in exp["nets"].items():
        g = got["nets"].get(vid)
        it = {"kind": "net", "key": f"net:{e['name']}", "label": f"{e['name']} (VLAN {vid})", "tenant": e["tenant"]}
        if not g or not g["vni"]:
            it.update(state="missing", detail=[f"VLAN {vid} / VNI {e['vni']} 없음"])
        else:
            d = []
            if g["vni"] != e["vni"]:
                d.append(f"VNI {g['vni']} (정책 {e['vni']})")
            if not g["nve"]:
                d.append("VXLAN(nve/Vxlan1)에 VNI 없음")
            lack = sorted(e["rt"] - g["rt"])
            if g["rt"] and lack:
                d.append("RT 없음: " + ", ".join(lack))
            elif not g["evpn"] and e.get("evpn", True):
                d.append("EVPN(MAC-VRF)에 없음")
            if e["gw"] and g["gw"] != e["gw"]:
                d.append(f"게이트웨이 {g['gw'] or '없음'} (정책 {e['gw']})")
            if e["vrf"] and g["vrf"] != e["vrf"]:
                d.append(f"VRF {g['vrf'] or '없음'} (정책 {e['vrf']})")
            it.update(state="diff" if d else "ok", detail=d)
        items.append(it)
    for name, g in got["vrfs"].items():
        if name not in exp["vrfs"] and g["l3vni"]:
            items.append({"kind": "vrf", "key": f"vrf:{name}", "label": name, "tenant": name, "state": "extra",
                          "detail": [f"정책에 없는 VRF {name} (L3 VNI {g['l3vni']})"]})
    for vid, g in got["nets"].items():
        if vid not in exp["nets"] and g["vni"]:
            items.append({"kind": "net", "key": f"net:{g['name'] or vid}", "label": f"{g['name'] or '이름 없음'} (VLAN {vid})",
                          "tenant": g["vrf"], "state": "extra", "detail": [f"정책에 없는 네트워크 VLAN {vid} / VNI {g['vni']}"]})
    return items


def gw_notes(policy, device, got):
    """정책 gw 가 비어 있는데 장비에는 게이트웨이가 있으면 안내 (드리프트로 세지 않음)"""
    out = []
    if device["role"] != "leaf":
        return out
    _, nets = P.placement(policy, device)
    for n in nets:
        g = got["nets"].get(n["vlan"])
        if not n.get("gw") and g and g.get("gw"):
            out.append((f"net:{n['name']}", f"장비 게이트웨이 {g['gw']} — 정책 gw 비어 있음 (가져오기로 채움)"))
    return out


# ---------------------------------------------------------------------
# 가져오기 — 장비에서 읽은 값으로 정책 제안
# ---------------------------------------------------------------------
def propose(policy, inv, dev_facts):
    """dev_facts: {장비이름: facts} → {'gw': [(망, gw, 근거)], 'nets': [(테넌트, 망dict)], 'tenants': [테넌트dict], 'conflicts': [..]}"""
    devs = {d["name"]: d for d in inv["devices"]}
    known_t = {t["name"]: t for t in policy.get("tenants") or []}
    known_n = {n["vlan"]: (t["name"], n) for t in known_t.values() for n in t.get("networks") or []}
    out = {"gw": [], "nets": [], "tenants": [], "conflicts": []}

    # 장비 전체에서 VLAN·VRF 별로 모으기
    by_vlan, by_vrf = {}, {}
    for name, f in dev_facts.items():
        d = devs.get(name)
        if not d:
            continue
        for vid, n in f["nets"].items():
            by_vlan.setdefault(vid, []).append((d, n))
        for vn, v in f["vrfs"].items():
            if v["l3vni"]:
                by_vrf.setdefault(vn, []).append((d, v))

    def pick_gw(rows):
        gws = {}
        for d, n in rows:
            if d["role"] in ("leaf", "vtep") and n.get("gw"):          # vtep = F&L 사이트 중앙 게이트웨이 (12/01)
                gws.setdefault(n["gw"], []).append(d["name"])
        return gws

    # 1) 정책에 있는 네트워크의 빈 게이트웨이 채우기 — 사이트별로 비교 (gw 가 {사이트: 값} 이면 그 사이트 값만 고침, 12/01)
    for vid, (tn, n) in known_n.items():
        per_site = isinstance(n.get("gw"), dict)
        by_site = {}
        for d, x in by_vlan.get(vid, []):
            by_site.setdefault(d["site"], []).append((d, x))
        for site, rows in sorted(by_site.items()):
            gws = pick_gw(rows)
            if not gws:
                continue
            if len(gws) > 1:
                out["conflicts"].append(f"{n['name']} (Site {site}): 장비마다 게이트웨이가 다름 {gws}")
                continue
            gw, who = next(iter(gws.items()))
            old = P.gw_for(n, site)
            if old != gw:
                out["gw"].append({"network": n["name"], "site": site if per_site else None,
                                  "old": old, "gw": gw, "from": who})

    # 2) 정책에 없는 테넌트 (장비에 L3 VNI 가 있는 VRF)
    for vn, rows in sorted(by_vrf.items()):
        if vn in known_t:
            continue
        l3s = {v["l3vni"] for _, v in rows}
        if len(l3s) > 1:
            out["conflicts"].append(f"{vn}: 장비마다 L3 VNI 가 다름 {sorted(l3s)}")
        l3 = min(l3s)
        nets = []
        for vid, nrows in sorted(by_vlan.items()):
            if vid in known_n:
                continue
            vrfs = {n["vrf"] for _, n in nrows if n.get("vrf")}
            if vn not in vrfs:
                continue
            vni = next((n["vni"] for _, n in nrows if n["vni"]), 10000 + vid)
            sites = sorted({d["site"] for d, _ in nrows if d["role"] in ("leaf", "bgw")})
            nm = next((n["name"] for _, n in nrows if n.get("name") and P.NAME_RE.match(n["name"])), f"{vn}-V{vid}"[:31])
            gws = pick_gw(nrows)
            nets.append({"name": nm, "vlan": vid, "vni": vni, "gw": next(iter(gws)) if len(gws) == 1 else None, "sites": sites})
        roles = {d["role"] for d, _ in rows}
        out["tenants"].append({"name": vn, "description": "장비에서 가져옴", "l3vni": l3, "l3vni_vlan": 3000 + l3 % 1000,
                               "l3_multisite": "bgw" in roles, "external": "border" in roles, "networks": nets,
                               "_seen": sorted(d["name"] for d, _ in rows)})

    # 3) 정책 테넌트에 속하는데 정책에 없는 네트워크
    for vid, nrows in sorted(by_vlan.items()):
        if vid in known_n:
            continue
        vrfs = {n["vrf"] for _, n in nrows if n.get("vrf")}
        tn = next((v for v in vrfs if v in known_t), None)
        if not tn:
            continue
        vni = next((n["vni"] for _, n in nrows if n["vni"]), 10000 + vid)
        sites = sorted({d["site"] for d, _ in nrows if d["role"] in ("leaf", "bgw")})
        nm = next((n["name"] for _, n in nrows if n.get("name") and P.NAME_RE.match(n["name"])), f"{tn}-V{vid}"[:31])
        gws = pick_gw(nrows)
        out["nets"].append({"tenant": tn, "net": {"name": nm, "vlan": vid, "vni": vni,
                                                  "gw": next(iter(gws)) if len(gws) == 1 else None, "sites": sites}})
    return out

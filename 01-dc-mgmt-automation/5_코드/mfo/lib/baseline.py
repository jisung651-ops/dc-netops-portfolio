"""정책 기준선 (12/02) — 테넌트 밖 영역도 정책 파일에 적고, 장비 백업과 비교해 드리프트로 알린다

정책 파일(tenants.yml)의 세 절:
  mgmt:       관리 기본 설정  — mode: manage (Day-1 01_mgmt_baseline 이 넣음, 점검이 감시)
  multisite:  사이트 간 BGW   — mode: watch  (장비에 넣지 않음. 다르면 드리프트, 고치는 건 DCI 담당)
  underlay:   언더레이 핵심   — mode: watch  (루프백 · 스파인-리프 링크 · OSPF · 오버레이 BGP 이웃 · VTEP 출발지)

  extract(platform, text)          장비 설정 → 기준선 값 (가져오기용)
  import_sections(inv, texts)      장비 전체 설정 → multisite · underlay 절 (지금을 기점으로)
  want(policy, inv, dev)           정책 기준선 → 장비에 있어야 할 설정 줄 {영역: 설정 문장}
  check(policy, inv, dev, text)    백업과 비교 → 영역별 항목 [{key, label, state, detail, want}]
"""
import ipaddress
import re

import devconf as D

AREAS = [("mgmt", "관리 기본 설정"), ("edge", "호스트 포트 보호"), ("protect", "보조 보호"), ("os", "OS 이미지"), ("multisite", "사이트 간 (BGW)"), ("underlay", "언더레이")]
UNDERLAY_NET = ipaddress.ip_network("172.18.0.0/16")     # 스파인-리프 P2P
DCI_NET = ipaddress.ip_network("172.19.0.0/16")          # BGW-DCI 라우터
PEER_NET = ipaddress.ip_network("172.21.0.0/16")         # vPC · MLAG 쌍 사이 예비 언더레이 SVI · keepalive
OVERLAY_NET = ipaddress.ip_network("172.16.0.0/16")      # 루프백0 (BGP 이웃)


def _in(ip, net):
    try:
        return ipaddress.ip_interface(ip).ip in net
    except ValueError:
        return False


def _area(a):
    """'0.0.0.1' → 1, '0' → 0"""
    a = str(a)
    return int(ipaddress.ip_address(a)) if "." in a else int(a)


def _dotted(n):
    return str(ipaddress.ip_address(int(n)))


# ---------------------------------------------------------------------
# 장비 설정 → 기준선 값
# ---------------------------------------------------------------------
def extract(platform, text):
    t = D.tree(text)
    eos = platform == "eos"
    out = {"loopbacks": {}, "links": {}, "ospf": None, "bgp": None, "vtep_src": None, "pim": [],
           "ms": None}
    ms = {"site_id": None, "opts": [], "vip_if": None, "fabric_ifs": [], "dci_ifs": {}, "peers": {}}
    for s, ch in t:
        m = re.fullmatch(r"interface ([Ll]oopback)(\d+)", s)
        if m:
            ips = [c.split()[2] for c, _ in ch if re.fullmatch(r"ip address \S+/32( secondary)?", c)]
            area = next((_area(c.split()[-1]) for c, _ in ch if c.startswith("ip router ospf ")), None)
            pim = any(c == "ip pim sparse-mode" for c, _ in ch)
            if ips:
                out["loopbacks"][f"{m.group(1).lower()}{m.group(2)}"] = {"ips": ips, "area": area, "pim": pim}
            continue
        m = re.fullmatch(r"interface (Vlan\d+)", s, re.I)
        if m:
            kids = [c for c, _ in ch]
            ip = next((c.split()[2] for c in kids if re.fullmatch(r"ip address \S+/\d+", c)), None)
            if ip and _in(ip, PEER_NET) and not any(c.startswith("vrf ") for c in kids):
                out["links"][m.group(1)] = {
                    "ip": ip, "pim": "ip pim sparse-mode" in kids,
                    "area": next((_area(c.split()[-1]) for c in kids if c.startswith("ip router ospf ")), None)}
            continue
        m = re.fullmatch(r"interface (Ethernet\S+)", s)
        if m:
            kids = [c for c, _ in ch]
            ip = next((c.split()[2] for c in kids if re.fullmatch(r"ip address \S+/\d+", c)), None)
            if not ip or any(c.startswith("vrf ") for c in kids):
                pass
            elif _in(ip, UNDERLAY_NET):
                out["links"][m.group(1)] = {
                    "ip": ip, "pim": "ip pim sparse-mode" in kids,
                    "up": ("shutdown" not in kids) if eos else ("no shutdown" in kids),   # 12/03 미사용 포트 감시 (Nexus 는 내리면 'no shutdown' 이 사라짐)
                    "area": next((_area(c.split()[-1]) for c in kids if c.startswith("ip router ospf ")), None)}
            elif _in(ip, DCI_NET) and "evpn multisite dci-tracking" in kids:
                ms["dci_ifs"][m.group(1)] = ip
            if "evpn multisite fabric-tracking" in kids:
                ms["fabric_ifs"].append(m.group(1))
            continue
        m = re.fullmatch(r"router ospf (\S+)", s)
        if m:
            o = {"name": m.group(1), "rid": None, "networks": []}
            for c, _ in ch:
                if c.startswith("router-id "):
                    o["rid"] = c.split()[1]
                m2 = re.fullmatch(r"network (\S+) area (\S+)", c)
                if m2:
                    o["networks"].append(f"{m2.group(1)} area {_area(m2.group(2))}")
            out["ospf"] = o
            continue
        m = re.fullmatch(r"router bgp (\d+)", s)
        if m:
            b = {"asn": int(m.group(1)), "rid": None, "neighbors": {}}
            for c, cc in ch:
                if c.startswith("router-id "):
                    b["rid"] = c.split()[1]
                m2 = re.fullmatch(r"neighbor (\d+\.\d+\.\d+\.\d+)(?: (.*))?", c)
                if m2:
                    nb = b["neighbors"].setdefault(m2.group(1), {})
                    rest = m2.group(2) or ""
                    if rest.startswith("remote-as "):
                        nb["as"] = int(rest.split()[1])
                    elif rest.startswith("peer group "):
                        nb["group"] = rest.split()[2]
                    for g, _ in cc:
                        if g.startswith("remote-as "):
                            nb["as"] = int(g.split()[1])
                        elif g.startswith("inherit peer "):
                            nb["group"] = g.split()[2]
                        elif g == "peer-type fabric-external":
                            nb["fabric_external"] = True
                        elif g.startswith("ebgp-multihop "):
                            nb["multihop"] = int(g.split()[1])
            out["bgp"] = b
            continue
        if s in ("interface nve1", "interface Vxlan1"):
            for c, _ in ch:
                m2 = re.fullmatch(r"(?:vxlan )?source-interface (\S+)", c)
                if m2:
                    out["vtep_src"] = m2.group(1).lower()
                m2 = re.fullmatch(r"multisite border-gateway interface (\S+)", c)
                if m2:
                    ms["vip_if"] = m2.group(1).lower()
            continue
        m = re.fullmatch(r"evpn multisite border-gateway (\d+)", s)
        if m:
            ms["site_id"] = int(m.group(1))
            ms["opts"] = [c for c, _ in ch]
            continue
        if re.match(r"ip pim (rp-address|anycast-rp|ssm range) ", s):
            out["pim"].append(s)
    if ms["site_id"] is not None:
        out["ms"] = ms
    if eos:
        out["pim"] = []
    return out


# ---------------------------------------------------------------------
# 가져오기 — 지금 장비 설정을 기준선으로
# ---------------------------------------------------------------------
def import_sections(inv, texts):
    """texts: {장비: running-config} → (multisite 절, underlay 절)"""
    lo0 = {}
    facts = {}
    for d in inv["devices"]:
        if d["name"] not in texts:
            continue
        f = extract(d["platform"], texts[d["name"]])
        facts[d["name"]] = (d, f)
        lb = f["loopbacks"].get("loopback0")
        if lb:
            lo0[lb["ips"][0].split("/")[0]] = d["name"]
    ms = {"mode": "watch", "bgws": {}}
    ul = {"mode": "watch", "devices": {}}
    for name, (d, f) in facts.items():
        if f["ms"] and d["role"] == "bgw":
            m = f["ms"]
            vip = f["loopbacks"].get(m["vip_if"], {}).get("ips", [None])[0]
            peers = {}
            for ip, nb in (f["bgp"] or {}).get("neighbors", {}).items():
                if nb.get("fabric_external") or _in(ip, DCI_NET):
                    p = {"as": nb.get("as")}
                    if nb.get("fabric_external"):
                        p["fabric_external"] = True
                    if nb.get("multihop"):
                        p["multihop"] = nb["multihop"]
                    peers[ip] = p
            ms["bgws"][name] = {"site_id": m["site_id"], "options": m["opts"], "vip_if": m["vip_if"],
                                "vip": vip.split("/")[0] if vip else None, "fabric_ifs": m["fabric_ifs"],
                                "dci_ifs": m["dci_ifs"], "peers": peers}
        e = {}
        lbs = {k: v for k, v in f["loopbacks"].items() if k in ("loopback0", "loopback1")}
        for k, v in lbs.items():
            e[k] = " ".join(x.split("/")[0] for x in v["ips"])
        areas = {v["area"] for v in list(lbs.values()) + list(f["links"].values()) if v["area"] is not None}
        if len(areas) == 1:
            e["area"] = areas.pop()
        if any(v["pim"] for v in list(lbs.values()) + list(f["links"].values())):
            e["pim"] = True
        links = {}
        for ifn, v in sorted(f["links"].items(), key=lambda x: [int(n) for n in re.findall(r"\d+", x[0])]):
            s = v["ip"]
            if v["area"] is not None and v["area"] != e.get("area"):
                s += f" area {v['area']}"
            links[ifn] = s
        e["links"] = links
        if f["ospf"]:
            e["ospf"] = f["ospf"]["name"] + (f" id {f['ospf']['rid']}" if f["ospf"]["rid"] else "")
            if f["ospf"]["networks"]:
                e["ospf_networks"] = f["ospf"]["networks"]
        if f["bgp"]:
            nbs = [ip for ip in f["bgp"]["neighbors"]
                   if _in(ip, OVERLAY_NET) and not f["bgp"]["neighbors"][ip].get("fabric_external")]
            e["bgp"] = f"{f['bgp']['asn']}" + (f" id {f['bgp']['rid']}" if f["bgp"]["rid"] else "")
            e["evpn_peers"] = [f"{ip} {lo0.get(ip, '?')}" for ip in nbs]
        if f["vtep_src"]:
            e["vtep_src"] = f["vtep_src"]
        if f["pim"]:
            e["pim_global"] = f["pim"]
        ul["devices"][name] = e
    return ms, ul


# ---------------------------------------------------------------------
# 정책 → 장비에 있어야 할 줄
# ---------------------------------------------------------------------
def _ifname(platform, lo):
    n = re.sub(r"\D", "", lo)
    return f"Loopback{n}" if platform == "eos" else f"loopback{n}"


def want_multisite(policy, inv, dev):
    b = ((policy.get("multisite") or {}).get("bgws") or {}).get(dev["name"])
    if not b:
        return ""
    asn = inv["sites"][dev["site"]]["asn"]
    L = [f"evpn multisite border-gateway {b['site_id']}"] + [f"  {o}" for o in b.get("options") or []]
    if b.get("vip_if"):
        L += ["interface nve1", f"  multisite border-gateway interface {b['vip_if']}"]
        if b.get("vip"):
            L += [f"interface {b['vip_if']}", f"  ip address {b['vip']}/32"]
    for i in b.get("fabric_ifs") or []:
        L += [f"interface {i}", "  evpn multisite fabric-tracking"]
    for i, ip in (b.get("dci_ifs") or {}).items():
        L += [f"interface {i}", f"  ip address {ip}", "  evpn multisite dci-tracking"]
    L.append(f"router bgp {asn}")
    for ip, p in (b.get("peers") or {}).items():
        L += [f"  neighbor {ip}", f"    remote-as {p['as']}"]
        if p.get("multihop"):
            L.append(f"    ebgp-multihop {p['multihop']}")
        if p.get("fabric_external"):
            L.append("    peer-type fabric-external")
    return "\n".join(L) + "\n"


def want_underlay(policy, inv, dev):
    e = ((policy.get("underlay") or {}).get("devices") or {}).get(dev["name"])
    if not e:
        return ""
    eos = dev["platform"] == "eos"
    sp = "   " if eos else "  "
    ospf = (e.get("ospf") or "").split()
    oname = ospf[0] if ospf else None
    L = []
    for lo in ("loopback0", "loopback1"):
        if not e.get(lo):
            continue
        ips = str(e[lo]).split()
        L.append(f"interface {_ifname(dev['platform'], lo)}")
        L.append(f"{sp}ip address {ips[0]}/32")
        L += [f"{sp}ip address {x}/32 secondary" for x in ips[1:]]
        if not eos and oname and e.get("area") is not None:
            L.append(f"{sp}ip router ospf {oname} area {_dotted(e['area'])}")
        if e.get("pim"):
            L.append(f"{sp}ip pim sparse-mode")
    for ifn, spec in (e.get("links") or {}).items():
        parts = str(spec).split()
        area = int(parts[2]) if len(parts) >= 3 and parts[1] == "area" else e.get("area")
        if ifn.lower().startswith("vlan"):                # vPC · MLAG 쌍 사이 SVI — 주소 · OSPF 만
            L += [f"interface {ifn}", f"{sp}ip address {parts[0]}"]
        else:
            L += [f"interface {ifn}", f"{sp}no switchport", f"{sp}mtu 9000", f"{sp}ip address {parts[0]}",
                  f"{sp}ip ospf network point-to-point"]
        if not eos and oname and area is not None:
            L.append(f"{sp}ip router ospf {oname} area {_dotted(area)}")
        if e.get("pim") and not eos:
            L.append(f"{sp}ip pim sparse-mode")
    if oname:
        L.append(f"router ospf {oname}")
        if len(ospf) >= 3 and ospf[1] == "id":
            L.append(f"{sp}router-id {ospf[2]}")
        L += [f"{sp}network {n.split()[0]} area {_dotted(n.split()[2])}" for n in e.get("ospf_networks") or []]
    if e.get("bgp"):
        bg = str(e["bgp"]).split()
        L.append(f"router bgp {bg[0]}")
        if len(bg) >= 3 and bg[1] == "id":
            L.append(f"{sp}router-id {bg[2]}")
        for p in e.get("evpn_peers") or []:
            ip = p.split()[0]
            if eos:
                L.append(f"{sp}neighbor {ip} peer group SPINE" if dev["role"] != "spine" else f"{sp}neighbor {ip}")
            else:
                L.append(f"{sp}neighbor {ip}")
    if e.get("vtep_src"):
        if eos:
            L += ["interface Vxlan1", f"{sp}vxlan source-interface {_ifname('eos', e['vtep_src'])}"]
        else:
            L += ["interface nve1", f"{sp}source-interface {e['vtep_src']}"]
    L += e.get("pim_global") or []
    return "\n".join(L) + "\n"


def ztp_underlay_vars(policy, inv, dev):
    """ZTP Day-0 언더레이 값 (12/03) — 정책 underlay 절이 원본. 모양(공통 줄)은 templates/ztp_underlay_eos.j2.
    포트 설명 TO-<상대> 는 같은 /31 을 가진 정책 장비에서 찾는다. 정책에 없으면 None"""
    ul = (policy.get("underlay") or {}).get("devices") or {}
    e = ul.get(dev["name"])
    if not e:
        return None
    nets = {}
    for other, oe in ul.items():
        for ifn, spec in (oe.get("links") or {}).items():
            nets.setdefault(str(ipaddress.ip_interface(str(spec).split()[0]).network), []).append((other, ifn))
    links = []
    for ifn, spec in (e.get("links") or {}).items():
        ip = str(spec).split()[0]
        if ifn.lower().startswith("vlan"):
            continue
        peer = next((f"{o}" for o, _ in nets.get(str(ipaddress.ip_interface(ip).network), []) if o != dev["name"]), None)
        links.append({"ifn": ifn, "ip": ip, "peer": peer or "UNKNOWN"})
    ospf, bgp = str(e.get("ospf") or "").split(), str(e.get("bgp") or "").split()
    return {"links": links, "lo0": str(e["loopback0"]).split()[0], "lo1": str(e.get("loopback1") or "").split()[0],
            "asn": bgp[0], "bgp_id": bgp[2] if len(bgp) >= 3 else str(e["loopback0"]).split()[0],
            "peers": [{"ip": p.split()[0], "name": p.split()[1] if len(p.split()) > 1 else p.split()[0]} for p in e.get("evpn_peers") or []],
            "ospf": ospf[0], "ospf_id": ospf[2] if len(ospf) >= 3 else str(e["loopback0"]).split()[0],
            "networks": [f"{n.split()[0]} area {_dotted(n.split()[2])}" for n in e.get("ospf_networks") or []]}


def want_edge(policy, inv, dev):
    """호스트 포트 보호 (12/02) — BPDU guard(edge 포트 전부) · errdisable 자동 복구 · 포트별 storm-control.
    Day-1(01_mgmt_baseline)이 관리 기본 설정 뒤에 붙여 넣는다 (render --mgmt)"""
    e = policy.get("edge") or {}
    ports = (e.get("ports") or {}).get(dev["name"])
    if not ports:
        return ""
    eos = dev["platform"] == "eos"
    sp = "   " if eos else "  "
    L = []
    if e.get("bpduguard") == "default":
        L.append("spanning-tree edge-port bpduguard default" if eos else "spanning-tree port type edge bpduguard default")
    rec = int(e.get("errdisable_recovery") or 0)
    if rec:
        L.append("errdisable recovery cause bpduguard")
        if rec != 300:                                   # 300초는 NX-OS · EOS 기본값이라 설정에 안 보임 → 줄을 만들지 않음
            L.append(f"errdisable recovery interval {rec}")
    st = e.get("storm") or {}
    if dev["platform"] not in (e.get("storm_on") or ["nxos", "eos"]):   # vEOS 는 storm-control 미지원 (12/02 확인)
        st = {}
    for p in ports if st else []:
        L.append(f"interface {p}")
        for k in ("broadcast", "multicast"):
            if st.get(k) is not None:
                L.append(f"{sp}storm-control {k} level {st[k] if eos else format(float(st[k]), '.2f')}")
        if st and not eos:
            L.append(f"{sp}storm-control action trap")
    return "\n".join(L) + "\n"


def want_protect(policy, inv, dev):
    """보조 보호 (12/02) — 관리 세션 유휴 종료, Nexus CoPP 프로파일, BGW eBGP 경로 수 상한.
    Day-1(01_mgmt_baseline)이 관리 기본 설정 뒤에 붙여 넣는다. sites 에 든 사이트만"""
    p = policy.get("protect") or {}
    if not p or dev["site"] not in (p.get("sites") or []):
        return ""
    eos = dev["platform"] == "eos"
    sp = "   " if eos else "  "
    L = []
    t = p.get("session_timeout")
    if t:
        L += ["management ssh", f"{sp}idle-timeout {t}"] if eos else ["line vty", f"{sp}exec-timeout {t}"]
    if p.get("copp") and not eos:
        L.append(f"copp profile {p['copp']}")
    mp = p.get("bgw_max_prefix") or {}
    b = ((policy.get("multisite") or {}).get("bgws") or {}).get(dev["name"])
    if mp and b and dev["role"] == "bgw" and not eos:
        tail = f" {mp['threshold']}" if mp.get("threshold") else ""
        tail += f" restart {mp['restart']}" if mp.get("restart") else ""
        L.append(f"router bgp {inv['sites'][dev['site']]['asn']}")
        for ip, peer in (b.get("peers") or {}).items():
            bgw = peer.get("fabric_external")
            L += [f"  neighbor {ip}", f"    address-family {'l2vpn evpn' if bgw else 'ipv4 unicast'}",
                  f"      maximum-prefix {mp['bgw' if bgw else 'dci']}{tail}"]
    return "\n".join(L) + "\n" if L else ""


def want(policy, inv, dev, mgmt_text=""):
    return {"mgmt": mgmt_text or "", "edge": want_edge(policy, inv, dev), "protect": want_protect(policy, inv, dev), "multisite": want_multisite(policy, inv, dev),
            "underlay": want_underlay(policy, inv, dev)}


def os_image(platform, text):
    """장비 백업에서 OS 이미지 — Nexus 'boot nxos bootflash:/<파일>', Arista 첫 줄 '! device: <이름> (<모델>, EOS-<버전>)' (12/02)"""
    if platform == "eos":
        m = re.search(r"^! device: \S+ \([^,]+, (EOS-\S+)\)", text, re.M)
    else:
        m = re.search(r"^boot nxos bootflash:/*(\S+)", text, re.M)
    return m.group(1) if m else None


def import_os(inv, texts):
    """지금 장비 OS 이미지 → os 절 (감시). standard = 지금 쓰는 이미지 종류 (플랫폼별)"""
    devs, std = {}, {}
    for d in inv["devices"]:
        if d["name"] in texts:
            img = os_image(d["platform"], texts[d["name"]])
            if img:
                devs[d["name"]] = img
                std.setdefault(d["platform"], set()).add(img)
    return {"mode": "watch", "standard": {k: sorted(v) for k, v in std.items()}, "devices": devs}


def _os_item(policy, dev, running):
    o = policy.get("os") or {}
    want_img = (o.get("devices") or {}).get(dev["name"])
    if not want_img:
        return None
    got = os_image(dev["platform"], running)
    it = {"kind": "base", "key": "base:os", "label": "OS 이미지", "tenant": None, "mode": o.get("mode", "watch"),
          "want": [(" ", want_img)], "lines": 1}
    det = []
    if got != want_img:
        det.append(f"이미지 {got or '알 수 없음'} (정책 {want_img})")
    if got and got not in ((o.get("standard") or {}).get(dev["platform"]) or [got]):
        det.append(f"표준 이미지 아님: {got}")
    it.update(state="diff" if det else "ok", detail=det)
    return it


# ---------------------------------------------------------------------
# 비교
# ---------------------------------------------------------------------
USER_RE = re.compile(r"^username (\S+) (?:password \S+ role (\S+)|privilege \d+ role (\S+) secret \S+)$")


def _eos_bgp_prefix_ok(missing, running):
    """Arista 는 'neighbor X peer group SPINE' 대신 다른 그룹 이름일 수 있음 → 이웃 주소만 있으면 통과"""
    have = {p[-1] for p in D.paths(running)}
    out = []
    for mark, line in missing:
        m = re.fullmatch(r"\s*neighbor (\S+) peer group \S+", line)
        if m and any(h.startswith(f"neighbor {m.group(1)} ") for h in have):
            continue
        out.append((mark, line))
    # 부모 줄만 남은 경우 정리
    return [x for i, x in enumerate(out) if x[0] == "+" or any(y[0] == "+" for y in out[i + 1:i + 2])]


def _mgmt_items(text, running):
    users = [m for m in (USER_RE.match(l.strip()) for l in text.splitlines()) if m]
    body = "\n".join(l for l in text.splitlines() if not l.startswith("username "))
    miss = D.missing_lines(body, running)
    for m in users:
        role = m.group(2) or m.group(3)
        if not re.search(rf"(?m)^username {re.escape(m.group(1))} .*role {re.escape(role)}", running):
            miss.append(("+", f"username {m.group(1)} ... role {role}"))
    return miss


def _extra_underlay(policy, dev, running):
    """정책에 없는데 장비에 있는 것 — 스파인-리프 링크(172.18) · 오버레이 BGP 이웃(172.16)"""
    e = ((policy.get("underlay") or {}).get("devices") or {}).get(dev["name"]) or {}
    f = extract(dev["platform"], running)
    out = []
    for ifn, v in f["links"].items():
        if ifn not in (e.get("links") or {}):
            out.append(f"정책에 없는 링크 {ifn} {v['ip']}")
        elif "unused" in str(e["links"][ifn]).split() and v.get("up"):     # 12/03: 상대 장비를 만들지 않은 포트 — 꺼져 있어야 함
            out.append(f"미사용 포트가 켜짐 {ifn} {v['ip']} (정책: shutdown)")
    known = {p.split()[0] for p in e.get("evpn_peers") or []}
    ms = ((policy.get("multisite") or {}).get("bgws") or {}).get(dev["name"]) or {}
    known |= set((ms.get("peers") or {}).keys())
    for ip, nb in ((f["bgp"] or {}).get("neighbors") or {}).items():
        if _in(ip, OVERLAY_NET) and ip not in known:
            out.append(f"정책에 없는 BGP 이웃 {ip}")
    return out


def check(policy, inv, dev, running, mgmt_text=""):
    """영역별 항목. state: ok | missing(정책 줄이 장비에 없음) | extra(정책에 없는 것이 장비에 있음)"""
    w = want(policy, inv, dev, mgmt_text)
    items = []
    for area, label in AREAS:
        if area == "os":
            it = _os_item(policy, dev, running)
            if it:
                items.append(it)
            continue
        if not w[area].strip():
            continue
        if area == "mgmt":
            miss = _mgmt_items(w[area], running)
        else:
            miss = D.missing_lines(w[area], running)
            if dev["platform"] == "eos":
                miss = _eos_bgp_prefix_ok(miss, running)
        lack = [l for m, l in miss if m == "+"]
        extra = _extra_underlay(policy, dev, running) if area == "underlay" else []
        mode = (policy.get(area) or {}).get("mode", "watch")
        it = {"kind": "base", "key": f"base:{area}", "label": label, "tenant": None, "mode": mode,
              "want": [(" ", l) for l in w[area].splitlines()][:120], "lines": len(w[area].splitlines())}
        if lack:
            it.update(state="missing", detail=[f"{len(lack)}줄 없음"] + [l.strip() for l in lack[:6]] + extra[:4],
                      miss=miss[:80])
        elif extra:
            it.update(state="extra", detail=extra[:8])
        else:
            it.update(state="ok", detail=[])
        items.append(it)
    return items

"""경로 분석 (Nexus Dashboard Insights 의 Connectivity Analysis 처럼): 두 엔드포인트 사이를 장비 표로 따라간다.

  resolve(fab, ref)        호스트 이름 · IP · MAC → {name, mac, ip, vlan, tenant, leaf, port}
  analyze(fab, src, dst)   홉 목록과 판정. 장비에는 읽기 명령만 보낸다 (MAC 표 · 경로 표 · 포트 상태)

판정: 같은 테넌트면 '통해야 함', 다른 테넌트면 '막혀야 함'(VRF 에 경로가 없어야 함).
같은 VLAN 은 L2 VNI(원격 MAC → VTEP), 다른 VLAN 은 대칭 IRB(VRF 경로 → VTEP, L3 VNI), 그 뒤 언더레이로 VTEP 까지.
"""
import ipaddress

from . import api, endpoints, ports


def _rows(j, table, row):
    r = ((j or {}).get(table) or {}).get(row) or []
    return r if isinstance(r, list) else [r]


def resolve(fab, ref):
    ref = str(ref or "").strip()
    if not ref:
        raise ValueError("출발지 · 목적지를 넣으세요 (호스트 이름 · IP · MAC)")
    m = endpoints.mac(ref)
    ep = endpoints.view(fab.name)
    for e in sorted(ep, key=lambda e: not e["active"]):
        if (m and e["mac"] == m) or ref in e["ips"] or (e["host"] and e["host"] == ref):
            return {"name": e["host"] or e["mac"], "mac": e["mac"], "ip": (e["ips"] or [""])[0], "vlan": e["vlan"],
                    "tenant": e["tenant"], "leaf": e["leaf"], "port": e["port"], "seen": e["active"]}
    for h in fab.hosts:                       # 엔드포인트 표에 아직 없으면 의도의 호스트
        if ref in (h.name, h.ip.split("/")[0]):
            return {"name": h.name, "mac": "", "ip": h.ip.split("/")[0], "vlan": h.vlan, "tenant": h.tenant,
                    "leaf": h.leaf, "port": h.leaf_if, "seen": False}
    try:
        ip = ipaddress.ip_address(ref)
    except ValueError:
        raise ValueError(f"{ref} 를 찾지 못함 (엔드포인트 표 · 호스트에 없음)") from None
    for t in fab.tenants:                     # 대역만 아는 IP: 테넌트 · VLAN 만 정해짐
        for v in t["vlans"]:
            if ip in v["net"]:
                return {"name": str(ip), "mac": "", "ip": str(ip), "vlan": v["id"], "tenant": t["name"],
                        "leaf": "", "port": "", "seen": False}
    raise ValueError(f"{ref} 는 어느 테넌트 대역에도 없음")


def _route(platform, j, vrf):
    """경로 조회 결과 → [(다음 홉 IP 또는 VTEP, 인터페이스)] · 직접 연결이면 [('attached', '')]"""
    out = []
    if platform == "nxos":
        for v in _rows(j, "TABLE_vrf", "ROW_vrf"):
            for a in _rows(v, "TABLE_addrf", "ROW_addrf"):
                for p in _rows(a, "TABLE_prefix", "ROW_prefix"):
                    if str(p.get("attached")) == "true":
                        out.append(("attached", ""))
                    for x in _rows(p, "TABLE_path", "ROW_path"):
                        if x.get("ipnexthop"):
                            out.append((str(x["ipnexthop"]), str(x.get("ifname", ""))))
    else:
        for r in (((j or {}).get("vrfs") or {}).get(vrf) or {}).get("routes", {}).values():
            if r.get("directlyConnected"):
                out.append(("attached", ""))
            for v in r.get("vias") or []:
                out.append((v.get("vtepAddr") or v.get("nexthopAddr") or "", v.get("interface") or v.get("localInterface", "")))
    return [x for x in out if x[0]]


def _mac_where(platform, c, mac, vlan):
    """원격이면 ('vtep', IP), 로컬이면 ('port', 이름), 없으면 (None, '')"""
    if platform == "nxos":
        j = c.show_json(f"show mac address-table address {mac[0:2]}{mac[3:5]}.{mac[6:8]}{mac[9:11]}.{mac[12:14]}{mac[15:17]}")
        for r in _rows(j, "TABLE_mac_address", "ROW_mac_address"):
            if str(r.get("disp_vlan")) == str(vlan):
                port = str(r.get("disp_port", ""))
                if port.startswith("nve"):
                    return "vtep", port[port.find("(") + 1:port.find(")")]
                return "port", port.replace("Eth", "Ethernet", 1) if port.startswith("Eth") and not port.startswith("Ethernet") else port
        return None, ""
    j = c.show_json(f"show vxlan address-table address {mac}")
    for r in (j or {}).get("addresses") or []:
        if int(r.get("vlanId") or 0) == int(vlan):
            return "vtep", str(r.get("vtep", ""))
    j = c.show_json(f"show mac address-table address {mac}")
    for r in ((j or {}).get("unicastTable") or {}).get("tableEntries") or []:
        if int(r.get("vlanId") or 0) == int(vlan) and str(r.get("interface", "")).startswith("Ethernet"):
            return "port", r["interface"]
    return None, ""


def analyze(fab, src_ref, dst_ref, timeout=20):
    src, dst = resolve(fab, src_ref), resolve(fab, dst_ref)
    hops, cli = [], {}
    by_vtep = {d.vtep: d for d in fab.by_role("leaf")}

    def client(dn):
        if dn not in cli:
            c = api.client(fab, fab.device(dn))
            c.timeout = timeout
            cli[dn] = c
        return cli[dn]

    def hop(device, what, detail, ok):
        hops.append({"device": device, "what": what, "detail": detail, "ok": ok})
        return ok

    expect = "통함" if src["tenant"] == dst["tenant"] else "막힘"
    kind = "격리" if expect == "막힘" else ("L2" if src["vlan"] == dst["vlan"] else "L3")
    if not src["leaf"]:
        raise ValueError(f"{src['name']} 가 붙은 리프를 모름 — 엔드포인트 표에 보일 때 다시 하세요")
    sdev = fab.device(src["leaf"])
    pf = sdev.platform.name

    # 1) 출발지 포트
    try:
        st = ports.parse(pf, client(sdev.name).show_json(ports.CMD[pf])).get(src["port"], {})
        hop(sdev.name, f"{src['port']} (VLAN {src['vlan']})", f"{src['name']} 가 붙은 포트 · 상태 {st.get('oper', '?')}",
            st.get("oper") == "connected")
    except Exception as e:
        return _done(src, dst, kind, expect, hops + [{"device": sdev.name, "what": "API", "detail": str(e)[:200], "ok": False}])

    vtep = None
    if kind == "격리":
        r = _route(pf, client(sdev.name).show_json(f"show ip route {dst['ip']} vrf {src['tenant']}"
                                                     if pf == "nxos" else f"show ip route vrf {src['tenant']} {dst['ip']}"), src["tenant"])
        hop(sdev.name, f"VRF {src['tenant']} 에서 {dst['ip']}", "경로 없음 — 테넌트가 달라 막혀야 정상" if not r
            else f"경로가 있음 ({', '.join(a for a, _ in r)}) — 테넌트 사이가 새고 있음", not r)
        return _done(src, dst, kind, expect, hops)
    if kind == "L2":
        if not dst["mac"]:
            hop(sdev.name, "MAC 조회", f"{dst['name']} 의 MAC 을 모름 (엔드포인트 표에 없음)", None)
        else:
            where, val = _mac_where(pf, client(sdev.name), dst["mac"], dst["vlan"])
            if where == "vtep":
                vtep = val
                hop(sdev.name, f"L2 VNI · MAC {dst['mac']}", f"원격 VTEP {val} 로 캡슐화", True)
            elif where == "port":
                hop(sdev.name, f"L2 · MAC {dst['mac']}", f"같은 리프 {val} 로 바로 보냄", True)
            else:
                hop(sdev.name, f"L2 VNI · MAC {dst['mac']}", "MAC 표에 없음 — EVPN 경로가 안 왔거나 호스트가 조용함 (BUM 으로 찾음)", None)
    else:
        q = f"show ip route {dst['ip']} vrf {src['tenant']}" if pf == "nxos" else f"show ip route vrf {src['tenant']} {dst['ip']}"
        r = _route(pf, client(sdev.name).show_json(q), src["tenant"])
        nh = [a for a, _ in r if a != "attached"]
        if nh and nh[0] in by_vtep:
            vtep = nh[0]
            hop(sdev.name, f"VRF {src['tenant']} → {dst['ip']}", f"대칭 IRB: L3 VNI 로 원격 VTEP {vtep}", True)
        elif (r and r[0][0] == "attached") or dst["leaf"] == sdev.name:
            hop(sdev.name, f"VRF {src['tenant']} → {dst['ip']}", "같은 리프 안에서 라우팅 (애니캐스트 게이트웨이)", True)
        else:
            hop(sdev.name, f"VRF {src['tenant']} → {dst['ip']}", f"원격 경로 없음 ({', '.join(nh) or '없음'})", False)

    # 2) 언더레이: 출발 리프 → 스파인 → 도착 리프 VTEP
    if vtep:
        want = fab.device(dst["leaf"]).vtep if dst["leaf"] else None
        if want and vtep != want:
            hop(sdev.name, "VTEP 확인", f"가리키는 VTEP {vtep} 가 {dst['leaf']} 의 VTEP {want} 와 다름 (MAC 이동 · 오래된 경로)", False)
        nhs = _route(pf, client(sdev.name).show_json(f"show ip route {vtep}"), "default")
        links = {p.peer_ip: p for p in sdev.links}
        via = [links[a] for a, _ in nhs if a in links]
        hop(sdev.name, f"언더레이 → {vtep}", "ECMP " + ", ".join(f"{p.ifname} → {p.peer}" for p in via) if via
            else f"VTEP 경로 없음 ({', '.join(a for a, _ in nhs) or '없음'})", bool(via))
        tleaf = by_vtep.get(vtep)
        for p in via:
            sp = fab.device(p.peer)
            try:
                n2 = _route(sp.platform.name, client(sp.name).show_json(f"show ip route {vtep}"), "default")
                l2 = {x.peer_ip: x for x in sp.links}
                nxt = [l2[a] for a, _ in n2 if a in l2]
                good = tleaf is not None and any(x.peer == tleaf.name for x in nxt)
                hop(sp.name, f"언더레이 → {vtep}", ", ".join(f"{x.ifname} → {x.peer}" for x in nxt) or "경로 없음", good)
            except Exception as e:
                hop(sp.name, "API", str(e)[:200], False)
        if tleaf:
            hop(tleaf.name, f"VTEP {vtep}", "VXLAN 풀어서 " + ("L2 VNI" if kind == "L2" else f"VRF {dst['tenant']}"), True)

    # 3) 도착 포트
    if dst["leaf"]:
        ddev = fab.device(dst["leaf"])
        try:
            st = ports.parse(ddev.platform.name, client(ddev.name).show_json(ports.CMD[ddev.platform.name])).get(dst["port"], {})
            hop(ddev.name, f"{dst['port']} (VLAN {dst['vlan']})", f"{dst['name']} 가 붙은 포트 · 상태 {st.get('oper', '?')}",
                st.get("oper") == "connected")
        except Exception as e:
            hop(ddev.name, "API", str(e)[:200], False)
    return _done(src, dst, kind, expect, hops)


def _done(src, dst, kind, expect, hops):
    bad = [h for h in hops if h["ok"] is False]
    unk = [h for h in hops if h["ok"] is None]
    verdict = "문제" if bad else ("확인 필요" if unk else ("막힘 (의도대로)" if expect == "막힘" else "통함"))
    return {"src": src, "dst": dst, "kind": kind, "expect": expect, "verdict": verdict, "hops": hops}

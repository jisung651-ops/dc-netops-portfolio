"""MFO 정책 파일 공통 모듈 — 읽기, 검사, 장비별 배치 계산.

검사(validate_policy.py)와 설정 생성(render.py)이 같은 규칙을 쓰도록 한곳에 둔다.
"""
import ipaddress
import re

import yaml

MAC_RE = re.compile(r"^[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}$")
NAME_RE = re.compile(r"^[A-Z][A-Z0-9-]{1,30}$")


def load_yaml(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


# ---------------------------------------------------------------------
# 검사
# ---------------------------------------------------------------------
def validate(policy):
    """정책을 검사해 (errors, warnings) 목록을 돌려준다.

    errors   : 배포하면 안 되는 문제 (번호 규칙 위반, 중복 등)
    warnings : 배포는 막지 않지만 알아야 할 것 (게이트웨이 비어 있음 등)
    """
    E, W = [], []
    if not isinstance(policy, dict):
        return ["파일이 YAML 사전 형식이 아님"], []
    if policy.get("version") != 1:
        E.append(f"version 은 1 이어야 함 (현재 {policy.get('version')!r})")

    d = policy.get("defaults") or {}
    for key in ("rt_asn", "rd", "anycast_gw_mac"):
        if key not in d:
            E.append(f"defaults.{key} 없음")
    if "anycast_gw_mac" in d and not MAC_RE.match(str(d["anycast_gw_mac"]).lower()):
        E.append(f"defaults.anycast_gw_mac 형식 오류: {d['anycast_gw_mac']} (예: 0000.2222.3333)")
    if d.get("rd", "auto") not in ("auto", "manual"):
        E.append(f"defaults.rd 는 auto 또는 manual (현재 {d.get('rd')!r})")

    sites = policy.get("sites") or {}
    if not sites:
        E.append("sites 가 비어 있음")

    tenants = policy.get("tenants") or []
    if not tenants:
        E.append("tenants 가 비어 있음")
    for t in tenants:   # 테넌트를 받을 패브릭 방식 (선택, 12/01 Site A 1·2세대 공존)
        if isinstance(t, dict) and t.get("overlay") not in (None,) + OVERLAYS:
            E.append(f"테넌트 {t.get('name')}: overlay 는 {'/'.join(OVERLAYS)} (현재 {t.get('overlay')!r})")

    seen_tenant, seen_l3vni, seen_vlan, seen_vni, seen_net = {}, {}, {}, {}, {}
    gw_nets = []  # (네트워크, ip_network, 테넌트)

    for t in tenants:
        tn = t.get("name", "?")
        where = f"테넌트 {tn}"
        if not NAME_RE.match(str(tn)):
            E.append(f"{where}: 이름은 대문자·숫자·하이픈만 (예: TN-WEB)")
        if tn in seen_tenant:
            E.append(f"{where}: 테넌트 이름 중복")
        seen_tenant[tn] = True

        l3vni, l3vlan = t.get("l3vni"), t.get("l3vni_vlan")
        if l3vni is None and l3vlan is None and t.get("overlay") == "flood-learn" and not t.get("l3_multisite"):
            pass        # 12/03: 1세대 F&L 은 L2 전용 — VRF · 게이트웨이 장비가 없어 L3 VNI 가 필요 없음
        elif not isinstance(l3vni, int) or not 50000 <= l3vni <= 59999:
            E.append(f"{where}: l3vni 는 50000~59999 정수 (현재 {l3vni!r})")
        else:
            if l3vni in seen_l3vni:
                E.append(f"{where}: l3vni {l3vni} 가 {seen_l3vni[l3vni]} 와 중복")
            seen_l3vni[l3vni] = tn
            if l3vlan != 3000 + l3vni % 1000:
                E.append(f"{where}: l3vni_vlan 은 3000 + L3 VNI 끝 세 자리 = {3000 + l3vni % 1000} (현재 {l3vlan!r})")
        if isinstance(l3vlan, int):
            if l3vlan in seen_vlan:
                E.append(f"{where}: l3vni_vlan {l3vlan} 가 {seen_vlan[l3vlan]} 와 겹침")
            seen_vlan[l3vlan] = f"{tn} L3 VNI"
        if not isinstance(t.get("l3_multisite", False), bool):
            E.append(f"{where}: l3_multisite 는 true/false")
        if t.get("handoff") not in (None, "manual"):
            E.append(f"{where}: handoff 는 manual 만 (구축 담당이 만든 BVTEP↔BGW 핸드오프 — MFO 가 안 만듦)")
        if not isinstance(t.get("external", False), bool):
            E.append(f"{where}: external 은 true/false")

        nets = t.get("networks") or []
        if not nets:
            W.append(f"{where}: networks 가 비어 있음 (VRF만 만들어짐)")
        for n in nets:
            nn = n.get("name", "?")
            nw = f"{where} / 네트워크 {nn}"
            if not NAME_RE.match(str(nn)):
                E.append(f"{nw}: 이름은 대문자·숫자·하이픈만 (예: WEB-SVC)")
            if nn in seen_net:
                E.append(f"{nw}: 네트워크 이름이 {seen_net[nn]} 와 중복")
            seen_net[nn] = tn

            vlan, vni = n.get("vlan"), n.get("vni")
            if not isinstance(vlan, int) or not 2 <= vlan <= 2999:
                E.append(f"{nw}: vlan 은 2~2999 정수 (3000번대는 L3 VNI용, 현재 {vlan!r})")
            else:
                if vlan in seen_vlan:
                    E.append(f"{nw}: vlan {vlan} 가 {seen_vlan[vlan]} 와 중복")
                seen_vlan[vlan] = nn
                if vni != 10000 + vlan:
                    E.append(f"{nw}: vni 는 10000 + VLAN = {10000 + vlan} (현재 {vni!r})")
            if isinstance(vni, int):
                if vni in seen_vni:
                    E.append(f"{nw}: vni {vni} 가 {seen_vni[vni]} 와 중복")
                seen_vni[vni] = nn

            ns = n.get("sites")
            if not isinstance(ns, list) or not ns:
                E.append(f"{nw}: sites 는 [A], [B], [A, B] 처럼 목록이어야 함")
            else:
                bad = [s for s in ns if s not in sites]
                if bad:
                    E.append(f"{nw}: 정의되지 않은 사이트 {bad}")
                if len(set(ns)) != len(ns):
                    E.append(f"{nw}: sites 에 같은 사이트가 두 번")
                if len(set(ns)) > 1 and not t.get("l3_multisite"):
                    W.append(f"{nw}: 사이트 간 확장인데 테넌트 l3_multisite 가 false — L2만 넘어가고 사이트 간 라우팅(Type-5)은 안 됨")

            if "bgw_l2" in n and not isinstance(n["bgw_l2"], bool):
                E.append(f"{nw}: bgw_l2 는 true/false (현재 {n['bgw_l2']!r})")
            if n.get("bgw_l2") and not t.get("l3_multisite"):
                W.append(f"{nw}: bgw_l2 는 사이트 간 연동(l3_multisite) 테넌트에서만 의미 있음")

            gw = n.get("gw")
            if gw is None and t.get("overlay") == "flood-learn":
                pass        # 12/03: 1세대 F&L 은 L2 전용이 정상 (게이트웨이 장비 없음)
            elif gw is None:
                W.append(f"{nw}: gw 비어 있음 — 게이트웨이(SVI) 없이 L2만 배포됨 (구축 후 장비에서 읽어 와 채움)")
            else:
                # 사이트별 게이트웨이 {A: .., B: ..} = 사이트마다 서브넷이 다름 → L2 는 사이트 안, 사이트 간은 BGW·DCI L3 (12/01)
                items = list(gw.items()) if isinstance(gw, dict) else [(None, gw)]
                if isinstance(gw, dict):
                    bad = [s for s in gw if s not in (ns or [])]
                    if bad:
                        E.append(f"{nw}: gw 의 사이트 {bad} 가 sites 에 없음")
                    miss = [s for s in (ns or []) if s not in gw]
                    if miss:
                        W.append(f"{nw}: 사이트 {miss} 게이트웨이 비어 있음 (구축 후 장비에서 읽어 와 채움)")
                for s, g in items:
                    if g is None:
                        continue
                    try:
                        iface = ipaddress.ip_interface(str(g))
                        if iface.network.prefixlen >= 31 or iface.ip == iface.network.network_address:
                            raise ValueError
                        gw_nets.append((nn if s is None else f"{nn}@{s}", iface.network, tn))
                    except ValueError:
                        E.append(f"{nw}: gw 형식 오류 {g!r} (예: 10.1.110.1/24 또는 {{A: 10.3.1.1/24, B: 10.3.2.1/24}})")

    for i, (a, na, ta) in enumerate(gw_nets):
        for b, nb, tb in gw_nets[i + 1:]:
            if na.overlaps(nb) and ta == tb:
                E.append(f"서브넷 겹침: {a} {na} ↔ {b} {nb} (같은 테넌트 {ta})")
            elif na.overlaps(nb):
                W.append(f"서브넷 겹침: {a} {na} ↔ {b} {nb} (테넌트가 달라 동작은 하지만 ASA·연동 시 혼동)")

    m = policy.get("mgmt")
    if m is not None:
        if m.get("mode") not in ("manage", "watch"):
            E.append(f"mgmt.mode 는 manage/watch (현재 {m.get('mode')!r})")
        for k, v in [("central", m.get("central"))] + [(f"sites.{s}.{x}", (sv or {}).get(x)) for s, sv in (m.get("sites") or {}).items() for x in ("server", "ntp")]:
            try:
                ipaddress.ip_address(str(v))
            except ValueError:
                E.append(f"mgmt.{k} 주소 형식 오류 {v!r}")
        acc = m.get("accounts") or {}
        for k in ("admin", "mfo", "zabbix"):
            if not acc.get(k):
                E.append(f"mgmt.accounts.{k} 없음")
    ed = policy.get("edge")
    if ed is not None:
        if ed.get("mode") not in ("manage", "watch"):
            E.append(f"edge.mode 는 manage/watch (현재 {ed.get('mode')!r})")
        for k, v in (ed.get("storm") or {}).items():
            if k not in ("broadcast", "multicast") or not isinstance(v, (int, float)) or not 0 < v <= 100:
                E.append(f"edge.storm.{k} 는 broadcast/multicast, 0 초과 100 이하 % (현재 {v!r})")
        for pf in ed.get("storm_on") or []:
            if pf not in ("nxos", "eos"):
                E.append(f"edge.storm_on 은 nxos/eos (현재 {pf!r})")
        for dn, ps in (ed.get("ports") or {}).items():
            for pn in ps or []:
                if not re.fullmatch(r"Ethernet[\d/]+", str(pn)):
                    E.append(f"edge.ports.{dn}: 호스트 포트 이름 형식 오류 {pn!r} (예: Ethernet6, Ethernet1/5)")
    pr = policy.get("protect")
    if pr is not None:
        if pr.get("mode") not in ("manage", "watch"):
            E.append(f"protect.mode 는 manage/watch (현재 {pr.get('mode')!r})")
        t = pr.get("session_timeout")
        if t is not None and (not isinstance(t, int) or not 1 <= t <= 60):
            E.append(f"protect.session_timeout 은 1~60 분 (현재 {t!r})")
        if pr.get("copp") not in (None, "strict", "moderate", "lenient", "dense"):
            E.append(f"protect.copp 는 strict/moderate/lenient/dense (현재 {pr.get('copp')!r})")
        mp = pr.get("bgw_max_prefix") or {}
        for k in ("dci", "bgw"):
            if mp and (not isinstance(mp.get(k), int) or mp[k] < 10):
                E.append(f"protect.bgw_max_prefix.{k} 는 10 이상 정수 (현재 {mp.get(k)!r})")
        for s in pr.get("sites") or []:
            if s not in (policy.get("sites") or {}):
                E.append(f"protect.sites: 없는 사이트 {s!r}")
    os_ = policy.get("os")
    if os_ is not None:
        if os_.get("mode") != "watch":
            E.append("os.mode 는 watch 만 (OS 는 감시만 — 업그레이드는 사람이)")
        std = {i for v in (os_.get("standard") or {}).values() for i in v}
        for dn, img in (os_.get("devices") or {}).items():
            if std and img not in std:
                W.append(f"os.devices.{dn}: 표준 목록에 없는 이미지 {img}")
    for sec in ("multisite", "underlay"):
        x = policy.get(sec)
        if x is not None and x.get("mode") != "watch":
            E.append(f"{sec}.mode 는 watch 만 (감시 전용 — 장비에 넣지 않음)")
    for name, b in ((policy.get("multisite") or {}).get("bgws") or {}).items():
        for i, ip in (b.get("dci_ifs") or {}).items():
            try:
                ipaddress.ip_interface(str(ip))
            except ValueError:
                E.append(f"multisite {name} {i}: 주소 형식 오류 {ip!r}")
        ef = b.get("evpn_filter")
        if ef is not None and not (isinstance(ef, dict) and all(isinstance(v, str) and re.fullmatch(r"[A-Za-z][\w-]{0,62}", v) for v in ef.values())):
            E.append(f"multisite {name} evpn_filter: {{사이트: prefix-list 이름}} 형식이어야 함")
    for name, e in ((policy.get("underlay") or {}).get("devices") or {}).items():
        for i, spec in (e.get("links") or {}).items():
            try:
                ipaddress.ip_interface(str(spec).split()[0])
            except ValueError:
                E.append(f"underlay {name} {i}: 주소 형식 오류 {spec!r}")
            rest = str(spec).split()[1:]
            if rest[:1] == ["area"]:
                rest = rest[2:]
            if rest not in ([], ["unused"]):          # 12/03: 뒤에는 'area N' · 'unused'(꺼 둔 포트) 만
                E.append(f"underlay {name} {i}: 주소 뒤에는 'area N' 또는 'unused' 만 (현재 {spec!r})")

    for a in policy.get("acls") or []:
        an = a.get("name", "?")
        tn = a.get("tenant")
        tnt = next((t for t in tenants if t.get("name") == tn), None)
        if tnt is None:
            E.append(f"ACL {an}: 없는 테넌트 {tn!r}")
        elif a.get("apply_to") not in [n.get("name") for n in tnt.get("networks") or []]:
            E.append(f"ACL {an}: apply_to {a.get('apply_to')!r} 는 테넌트 {tn} 의 네트워크가 아님")
        if a.get("direction") not in ("in", "out"):
            E.append(f"ACL {an}: direction 은 in/out")
        for r in a.get("rules") or []:
            if r.get("action") not in ("permit", "deny"):
                E.append(f"ACL {an}: action 은 permit/deny ({r})")

    return E, W


# ---------------------------------------------------------------------
# 장비 목록 검사 · 관리 기본 설정 값
# ---------------------------------------------------------------------
OVERLAYS = ("evpn", "flood-learn")
TENANT_ROLES = ("leaf", "border", "bgw", "vtep")   # 테넌트 설정 대상 (spine은 관리 기본 설정만). vtep = Site A BVTEP (12/01 포함)


def annotate(inv):
    """장비마다 방식(overlay: evpn / flood-learn)을 붙임 — 배치·템플릿 선택이 장비 dict 만 보고 판단하게 (12/01)
    장비에 overlay 를 적으면 그 값, 없으면 사이트 기본값 (12/01 밤: Site A 안에 1세대 F&L + 2세대 EVPN 패브릭 공존)"""
    for d in inv.get("devices") or []:
        d.setdefault("overlay", (inv.get("sites") or {}).get(d.get("site"), {}).get("overlay", "evpn"))
    return inv


def template_name(device, delete=False):
    """F&L 사이트 Nexus = nxos_fl.j2 (1세대: 멀티캐스트 BUM, BVTEP HSRP 게이트웨이, BGW 핸드오프), 그 밖 = <platform>.j2"""
    base = "nxos_fl" if device.get("overlay") == "flood-learn" and device["platform"] == "nxos" else device["platform"]
    return f"{base}_delete.j2" if delete else f"{base}.j2"


def mcast_group(vlan):
    """F&L BUM 멀티캐스트 그룹 = 239.1.<VLAN 백 자리>.<VLAN 끝 두 자리> (Site A 구축 값: 110 → 239.1.1.10, 310 → 239.1.3.10)"""
    return f"239.1.{vlan // 100}.{vlan % 100}"


def handoffs(inv, device, tenant):
    """F&L 사이트 BVTEP ↔ BGW 테넌트별 L3 핸드오프 (dot1q 서브인터페이스 + eBGP) — 이 장비 쪽 목록
    주소: 172.20.1.<8 × (L3 VNI 끝 두 자리 − 1) + 링크 base>/31 (BGW 짝수, BVTEP 홀수), 태그 = 테넌트 L3 VNI 용 VLAN
    TN-INTERLINK(50301)는 구축 담당이 손으로 만든 핸드오프(dot1q 310)라 정책의 handoff: manual 로 건너뜀 (12/01)"""
    if tenant.get("handoff") == "manual" or not tenant.get("l3_multisite"):
        return []
    hs = (inv.get("handoffs") or {}).get(device["site"]) or {}
    net = ipaddress.ip_network(hs.get("pool", "172.20.1.0/24"))
    block = 8 * (tenant["l3vni"] % 100 - 1)
    tag = tenant["l3vni_vlan"]
    site = inv["sites"][device["site"]]
    out = []
    for l in hs.get("links") or []:
        a_ip = net.network_address + block + l["base"]
        if device["name"] == l["bgw"]:
            out.append({"port": l["bgw_port"], "tag": tag, "ip": f"{a_ip}/31", "peer_ip": str(a_ip + 1),
                        "peer": l["vtep"], "peer_as": site["vtep_asn"], "known": l.get("bgw_port_known", True)})
        elif device["name"] == l["vtep"]:
            out.append({"port": l["vtep_port"], "tag": tag, "ip": f"{a_ip + 1}/31", "peer_ip": str(a_ip),
                        "peer": l["bgw"], "peer_as": site["asn"], "known": l.get("vtep_port_known", True)})
    return out


def validate_inventory(inv):
    E = []
    sites = inv.get("sites") or {}
    names, ips = set(), set()
    for d in inv.get("devices") or []:
        n = d.get("name", "?")
        if n in names:
            E.append(f"장비 {n}: 이름 중복")
        names.add(n)
        if d.get("site") not in sites:
            E.append(f"장비 {n}: 정의되지 않은 사이트 {d.get('site')!r}")
            continue
        if d.get("role") not in ("spine", "leaf", "border", "bgw", "vtep"):
            E.append(f"장비 {n}: role 은 spine/leaf/border/bgw/vtep")
        if d.get("platform") not in ("nxos", "eos"):
            E.append(f"장비 {n}: platform 은 nxos/eos")
        if d.get("overlay") not in (None,) + OVERLAYS:
            E.append(f"장비 {n}: overlay 는 {'/'.join(OVERLAYS)}")
        if d.get("ztp") not in (None, "pending", "done"):
            E.append(f"장비 {n}: ztp 는 pending/done")
        try:
            ip = ipaddress.ip_address(str(d.get("mgmt_ip")))
            zone = ipaddress.ip_network(sites[d["site"]]["mgmt_zone"])
            if ip not in zone:
                E.append(f"장비 {n}: 관리 IP {ip} 가 사이트 관리 존 {zone} 밖")
            if ip in (zone.network_address + 1, zone.network_address + 10):
                E.append(f"장비 {n}: 관리 IP {ip} 는 관리 라우터(.1)·사이트 서버(.10) 주소")
            if ip in ips:
                E.append(f"장비 {n}: 관리 IP {ip} 중복")
            ips.add(ip)
        except (ValueError, KeyError):
            E.append(f"장비 {n}: 관리 IP 형식 오류 {d.get('mgmt_ip')!r}")
    return E


def lo0(inv, device):
    """장비 Lo0 = 172.16.<사이트 관리 존 셋째 자리>.<관리 IP 끝자리> (세부설계 주소 규칙). 장비 목록에 lo0 가 있으면 그 값"""
    if device.get("lo0"):
        return str(device["lo0"])
    zone = ipaddress.ip_network(inv["sites"][device["site"]]["mgmt_zone"])
    return f"172.16.{str(zone.network_address).split('.')[2]}.{str(device['mgmt_ip']).split('.')[-1]}"


def vrf_rd(defaults, lo0_ip, l3vni, platform):
    """VRF RD — manual(팀원 장비 값 그대로): <Lo0>:<L3 VNI> (Arista 11/30, Nexus 12/01 Site B 재구축 B-BGW-1) / auto: 모두 auto"""
    if defaults.get("rd") == "manual":
        return f"{lo0_ip}:{l3vni}"
    return defaults.get("rd", "auto")


def mgmt_context(inv, device, password, community, policy=None):
    """관리 기본 설정 템플릿 변수 — 정책 mgmt: 절이 있으면 그 값 (12/02), 없으면 장비 목록 규칙(존 .1 = NTP, .10 = 사이트 서버)"""
    zone = ipaddress.ip_network(inv["sites"][device["site"]]["mgmt_zone"])
    m = (policy or {}).get("mgmt") or {}
    site = (m.get("sites") or {}).get(device["site"]) or {}
    return {
        "site_server": str(site.get("server") or zone.network_address + 10),
        "ntp": str(site.get("ntp") or zone.network_address + 1),
        "central": str(m.get("central") or inv["mgmt"]["central_server"]),
        "accounts": m.get("accounts") or inv["mgmt"]["accounts"],
        "password": password,
        "community": community,
    }


# ---------------------------------------------------------------------
# 장비별 배치 계산
# ---------------------------------------------------------------------
def gw_for(net, site):
    """네트워크의 그 사이트 게이트웨이 — gw 가 한 값이면 그대로, {사이트: 값} 이면 그 사이트 값"""
    gw = net.get("gw")
    return gw.get(site) if isinstance(gw, dict) else gw


def l2_stretched(net):
    """L2 를 사이트 사이로 늘리는지 — 두 사이트 이상이고 게이트웨이가 사이트별로 나뉘지 않은 경우만.
    사이트별 게이트웨이(서브넷이 다름)면 L2 는 사이트 안, 사이트 간은 BGW·DCI 를 거치는 L3 (12/01 팀 구조)"""
    return len(net["sites"]) > 1 and not isinstance(net.get("gw"), dict)


def placement(policy, device):
    """이 장비에 들어가야 할 VRF와 네트워크를 계산한다.

    leaf   : 자기 사이트에 네트워크가 하나라도 있는 테넌트의 VRF + 그 네트워크(게이트웨이 포함)
    border : external 테넌트 중 자기 사이트에 네트워크가 있는 것의 VRF만 (서버 네트워크 없음,
             외부망과의 L3 연결은 구축·EXTERNAL 담당)
    bgw    : l3_multisite 테넌트의 VRF + L2 를 실제로 늘리는 네트워크(stretched)의 L2 VNI·multisite 복제만
             + bgw_l2: true 네트워크의 L2 VNI (사이트 안만, multisite 복제 없음 — 12/02 9000v: 리프가 BGW PIP 를
               NVE 피어로 알려면 BGW 에 L2 VNI 가 하나는 있어야 함. 없으면 BGW 가 PIP 로 보낸 VXLAN 을 리프가 버림)
             (BGW에는 게이트웨이를 두지 않는다. 사이트별 게이트웨이 네트워크는 L3 연동이라 BGW 에 L2 없음 — 12/02 팀 결정,
              새 A-BGW-1 구축 모양과 같음)
    네트워크의 gw 는 이 장비 사이트 값으로 풀어서 돌려준다
    """
    site, role = device["site"], device["role"]
    vrfs, networks = [], []
    if role not in TENANT_ROLES:      # spine 등은 테넌트 설정 없음
        return vrfs, networks
    policy = for_fabric(policy, device)
    if device.get("overlay") == "flood-learn":
        return _placement_fl(policy, device)
    if role == "vtep":                # vtep 역할은 F&L 사이트에만 있음
        return vrfs, networks
    for t in policy.get("tenants") or []:
        mine = [n for n in t.get("networks") or [] if site in n["sites"]]
        if role == "leaf":
            nets = mine
            need_vrf = bool(mine)
        elif role == "border":
            nets = []
            need_vrf = bool(mine) and bool(t.get("external"))
        else:  # bgw — L2 를 실제로 늘리는 네트워크만 (사이트별 게이트웨이 = L3 연동이면 BGW 에 L2 없음, 12/02)
            nets = [n for n in mine if l2_stretched(n) or n.get("bgw_l2")]
            # l3_multisite 테넌트는 로컬 네트워크가 없어도 양 BGW에 VRF를 둔다 (상대 사이트로 Type-5 전달)
            need_vrf = bool(t.get("l3_multisite"))
        if need_vrf:
            vrfs.append(t)
        for n in nets:
            networks.append(dict(n, tenant=t["name"], gw=gw_for(n, site), stretched=l2_stretched(n)))
    return vrfs, networks


def for_fabric(policy, device):
    """테넌트에 overlay 가 적혀 있으면 같은 방식의 장비에만 둔다 (12/01 밤 결정)
    Site A: 1세대 F&L = 범용 서비스(NTP-SVC · SYSLOG-SVC, overlay: flood-learn, 12/03 인트라에서 변경) / 2세대 EVPN + Site B = 퍼블릭 DC (overlay: evpn)
    → 같은 Site A 안에서도 1세대 장비는 범용 서비스만, 2세대 장비는 퍼블릭 테넌트만 받음. 1·2세대 사이 통신 없음
    overlay 가 없는 테넌트는 전처럼 그 사이트 모든 패브릭에 둠"""
    ts = [t for t in policy.get("tenants") or [] if t.get("overlay") in (None, device.get("overlay", "evpn"))]
    return dict(policy, tenants=ts)


def _placement_fl(policy, device):
    """F&L 사이트 (Site A, 12/01)
    leaf : 자기 사이트 네트워크의 L2 만 (VLAN·VNI·멀티캐스트 그룹). 게이트웨이·VRF 없음
    vtep : 자기 사이트 네트워크 L2 + 테넌트 VRF + 게이트웨이(SVI·HSRP) — 중앙 게이트웨이
    bgw  : 사이트 간 연동(l3_multisite) 테넌트의 VRF + L3 VNI (EVPN Multi-Site 쪽). L2 VNI 없음 (L2 는 사이트 안)"""
    site, role = device["site"], device["role"]
    vrfs, networks = [], []
    for t in policy.get("tenants") or []:
        mine = [n for n in t.get("networks") or [] if site in n["sites"]]
        if role == "bgw":
            if t.get("l3_multisite") and mine:
                vrfs.append(t)
            continue
        if role not in ("leaf", "vtep") or not mine:
            continue
        if role == "vtep":
            vrfs.append(t)
        for n in mine:
            networks.append(dict(n, tenant=t["name"], gw=gw_for(n, site) if role == "vtep" else None,
                                 stretched=False, mcast=mcast_group(n["vlan"])))
    return vrfs, networks


def removed(old_policy, new_policy, device):
    """old → new 로 바뀔 때 이 장비에서 빼야 할 VRF·네트워크 (웹 이전 회수 등)."""
    ov, on = placement(old_policy, device)
    nv, nn = placement(new_policy, device)
    keep_v = {t["name"] for t in nv}
    keep_n = {n["vlan"] for n in nn}     # 12/03: VLAN 번호로 비교 — 이름만 바꾼 네트워크(INTRA-SVC → NTP-SVC, VLAN 110)를 지우지 않게
    return ([t for t in ov if t["name"] not in keep_v],
            [n for n in on if n["vlan"] not in keep_n])


# ---------------------------------------------------------------------
# BGW 사이트 간 경로 필터의 테넌트 대역 줄 (12/03 팀 결정)
#   BGW route-map 틀(RM-EVPN-IN/OUT 10~40)과 기본 경로(0.0.0.0/0) 줄은 BGW/DCI 담당.
#   MFO 는 L3 확장 네트워크(사이트별 gw)의 대역만 그 사이트 prefix-list 에 seq <L2 VNI> 로 넣고 뺀다.
#   목록 이름은 정책 multisite.bgws.<BGW>.evpn_filter {사이트: 이름} — 없으면(필터 없는 BGW) 아무것도 안 함
# ---------------------------------------------------------------------
def evpn_filters(policy, device):
    """[{list, seq, prefix, tenant, net}] — 이 BGW 에 있어야 할 대역 줄"""
    if device.get("role") != "bgw" or device.get("overlay") == "flood-learn":
        return []
    ef = (((policy.get("multisite") or {}).get("bgws") or {}).get(device["name"]) or {}).get("evpn_filter") or {}
    if not ef:
        return []
    out = []
    for t in for_fabric(policy, device).get("tenants") or []:
        if not t.get("l3_multisite"):
            continue
        for n in t.get("networks") or []:
            if l2_stretched(n) or not isinstance(n.get("gw"), dict) or len(n["sites"]) < 2:
                continue                      # L2 확장(호스트 경로로 넘어감)·한 사이트 네트워크는 대역 줄 없음
            for s in n["sites"]:
                g = n["gw"].get(s)
                if g and s in ef:
                    out.append({"list": ef[s], "seq": n["vni"], "prefix": str(ipaddress.ip_interface(g).network),
                                "tenant": t["name"], "net": n["name"]})
    return out


def removed_filters(old_policy, new_policy, device):
    """old → new 에서 이 BGW 에서 빼야 할 대역 줄 (테넌트·네트워크 회수, 대역 변경)"""
    keep = {(f["list"], f["seq"], f["prefix"]) for f in evpn_filters(new_policy, device)}
    return [f for f in evpn_filters(old_policy, device) if (f["list"], f["seq"], f["prefix"]) not in keep]

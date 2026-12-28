"""fabric.yml → 계획(장비·주소·링크·호스트). 제조사와 무관하고 ESXi·PNET 없이 계산만 한다.

주소 규칙 (모두 fabric.yml 에서 바꿀 수 있음)
  loopback0  라우터 ID · EVPN 세션     스파인 1..S, 리프 S+1..S+L 번째 주소
  vtep       리프 loopback1 (VXLAN 출발지)   리프 j → j 번째 주소
  p2p        리프 j ↔ 스파인 k 링크 /31   n = (j-1)*S + (k-1), 스파인 2n · 리프 2n+1
  ASN        스파인 공통 spine_asn, 리프 j = leaf_asn + j - 1 (eBGP 언더레이·오버레이)
  호스트      리프마다 hosts_per_leaf 대, 테넌트 VLAN 을 차례로 돌려 붙임, 주소는 게이트웨이 대역 .101 부터
  관리망      mgmt 절이 있으면 장비 0번 인터페이스(mgmt0 · Management1)를 PNET 클라우드(pnet0)에 붙이고
             mgmt.ips 의 주소를 준다 → 컨트롤러가 API(NX-API · eAPI)로 테넌트 정책 · 관제 · 백업
  BGW (데모)  bgw 절이 있으면 EVPN Multi-Site 경계 게이트웨이 k 를 스파인 포트 8+k 에 리프처럼 붙인다.
             lo0 200+k 번째 · PIP(loopback1) vtep 대역 200+k 번째 · VIP(loopback100) vtep 대역 250 번째,
             ASN leaf_asn + 10 + k - 1, DCI 포트는 스파인 수 + 1 번 → PNET 클라우드 bgw.dci_network(pnet9).
             site_id 가 2 이상이고 underlay 를 따로 안 정했으면 사이트마다 겹치지 않는 값으로 (site_underlay)
  multisite   다른 사이트 BGW 와 잇는 값 (오케스트레이터가 채움): DCI 주소 · 상대 BGW 목록
"""
import ipaddress
import os
import re
from dataclasses import dataclass, field

import yaml

from . import platforms, resources

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,23}$")
DEFAULTS = {
    "hosts_per_leaf": 2,
    "underlay": {"spine_asn": 65000, "leaf_asn": 65001, "loopback0": "10.0.0.0/24",
                 "vtep": "10.0.1.0/24", "p2p": "10.0.2.0/24", "mtu": 9214},
    "overlay": {"anycast_mac": "0000.2222.3333", "rt_asn": 65000},
    "host_base": 101,
    "admin": {"user": "admin", "password_env": "LABKIT_FABRIC_PASS"},
}


@dataclass
class Port:
    index: int           # PNET 인터페이스 번호
    ifname: str
    peer: str
    peer_if: str = ""
    ip: str = ""         # 내 쪽 /31 (라우티드 링크만)
    peer_ip: str = ""
    peer_asn: int = 0
    vlan: int = 0        # 호스트 포트만


@dataclass
class Device:
    name: str
    role: str            # spine | leaf | bgw
    index: int           # 역할 안 번호 (1부터)
    image: str
    platform: platforms.Platform
    asn: int
    lo0: str
    vtep: str = ""
    links: list = field(default_factory=list)       # 패브릭 링크 Port
    host_ports: list = field(default_factory=list)  # 호스트 Port
    evpn_peers: list = field(default_factory=list)  # {"name","ip","asn"}
    mgmt_ip: str = ""    # 관리 주소 (mgmt 절이 있을 때)
    ports: dict = field(default_factory=dict)       # 포트 설정 (의도 interfaces:) {이름: {description, shutdown, vlan}}
    freeform: list = field(default_factory=list)    # 장비별 자유 설정 줄 (의도 freeform:) — 템플릿 밖 설정
    vip: str = ""        # BGW: Multi-Site VIP (loopback100, 사이트 안 BGW 공통)
    dci: Port = None     # BGW: DCI 포트 (주소는 multisite 가 있을 때)
    dci_peers: list = field(default_factory=list)   # BGW: 다른 사이트 BGW {"name","site","ip"(DCI),"lo0","asn"}

    @property
    def vtep_role(self):
        """NVE 가 있는 장비 (리프 · BGW)"""
        return self.role in ("leaf", "bgw")

    @property
    def ethernet(self):
        used = max([p.index for p in self.links + self.host_ports + ([self.dci] if self.dci else [])] or [0])
        return max(self.platform.ethernet, used + 1)

    def port_names(self):
        return [self.platform.ifname(i) for i in range(1, self.ethernet)]

    def port_kind(self, ifname):
        """fabric | host | free"""
        if any(p.ifname == ifname for p in self.links):
            return "fabric"
        if any(p.ifname == ifname for p in self.host_ports):
            return "host"
        if self.dci and self.dci.ifname == ifname:
            return "dci"
        return "free"

    def port(self, ifname):
        return self.ports.get(ifname) or {}

    @property
    def free_ports(self):
        """설정이 있는 빈 포트 [(이름, 설정)] — 템플릿용"""
        return [(n, c) for n, c in self.ports.items() if self.port_kind(n) == "free"]


@dataclass
class Host:
    name: str
    leaf: str
    leaf_if: str
    tenant: str
    vlan: int
    ip: str              # 192.168.10.101/24
    gateway: str         # 192.168.10.1


@dataclass
class Fabric:
    name: str
    raw: dict
    devices: list
    hosts: list
    tenants: list
    admin_user: str
    admin_password: str
    anycast_mac: str
    mtu: int
    mgmt: dict = None    # {"network","prefix","gateway","routes"} — 없으면 콘솔만
    bgw: dict = None     # {"count","site_id","dci_network"} — 없으면 BGW 없음
    multisite: dict = None   # {"prefix","mtu","peers"} — 다른 사이트와 이어졌을 때

    @property
    def lab(self):
        return f"labkit-{self.name}"

    def device(self, name):
        return next(d for d in self.devices if d.name == name)

    def by_role(self, role):
        return [d for d in self.devices if d.role == role]


def device_names(d):
    """정의에서 장비 이름만 (주소 배정용, parse 전에)"""
    s = int((d.get("spine") or {}).get("count", 2))
    l = int((d.get("leaf") or {}).get("count", 2))
    b = int((d.get("bgw") or {}).get("count", 0))
    return ([f"spine-{k}" for k in range(1, s + 1)] + [f"leaf-{j}" for j in range(1, l + 1)]
            + [f"bgw-{k}" for k in range(1, b + 1)])


def site_underlay(site_id):
    """사이트마다 겹치지 않는 언더레이 기본값: 사이트 1 = 기본값, n 은 AS +100(n-1) · 10.(n-1).x"""
    n = int(site_id) - 1
    return {"spine_asn": 65000 + 100 * n, "leaf_asn": 65001 + 100 * n, "loopback0": f"10.{n}.0.0/24",
            "vtep": f"10.{n}.1.0/24", "p2p": f"10.{n}.2.0/24"}


def site_host_base(site_id):
    """늘인 VLAN 에서 사이트끼리 호스트 주소가 안 겹치게: 사이트 1 = .101, 2 = .121 …"""
    return 101 + 20 * (int(site_id) - 1)


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def _nth(net, n, what):
    net = ipaddress.ip_network(net, strict=False)
    if n >= net.num_addresses:
        raise ValueError(f"{what} 대역 {net} 이 작음 ({n} 번째 주소 필요)")
    return net.network_address + n


def _tenants(items):
    out, seen_vlan, seen_vni = [], set(), set()
    for t in items or []:
        name = str(t["name"])
        if not re.match(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$", name):
            raise ValueError(f"테넌트 이름이 올바르지 않음: {name}")
        vlans = []
        for v in t.get("vlans") or []:
            vid, vni = int(v["id"]), int(v["vni"])
            if not 2 <= vid <= 3967 or vid in seen_vlan:
                raise ValueError(f"VLAN {vid} 이 범위 밖이거나 겹침")
            if vni in seen_vni:
                raise ValueError(f"VNI {vni} 겹침")
            gw = ipaddress.ip_interface(v["gateway"])
            if gw.network.prefixlen > 29:
                raise ValueError(f"VLAN {vid} 게이트웨이 대역이 너무 작음: {gw}")
            seen_vlan.add(vid)
            seen_vni.add(vni)
            vlans.append({"id": vid, "vni": vni, "gateway": str(gw), "gw_ip": str(gw.ip),
                          "prefix": gw.network.prefixlen, "net": gw.network, "name": v.get("name") or f"{name}-V{vid}"})
        l3vni, l3vlan = int(t["l3vni"]), int(t.get("l3vlan", 3900 + len(out)))
        if l3vni in seen_vni or l3vlan in seen_vlan:
            raise ValueError(f"테넌트 {name} 의 L3 VNI/VLAN 이 겹침")
        seen_vni.add(l3vni)
        seen_vlan.add(l3vlan)
        out.append({"name": name, "l3vni": l3vni, "l3vlan": l3vlan, "vlans": vlans})
    if not out:
        raise ValueError("테넌트가 하나는 있어야 함 (tenants:)")
    return out


DESC_RE = re.compile(r"^[\w .:/()#@,+=-]{0,64}$")


def _interfaces(items, devices, tenants):
    """의도 interfaces: [{device, name, description?, shutdown?, vlan?}] → 장비마다 ports.
    VLAN 은 리프의 빈 포트에만 (테넌트 L2 VLAN 이어야 함). 호스트 포트 VLAN 은 호스트가 정한다."""
    by = {d.name: d for d in devices}
    l2 = {v["id"] for t in tenants for v in t["vlans"]}
    for it in items or []:
        dn, name = str(it.get("device", "")), str(it.get("name", ""))
        d = by.get(dn)
        if not d:
            raise ValueError(f"interfaces: 없는 장비 {dn}")
        if name not in d.port_names():
            raise ValueError(f"interfaces: {dn} 에 {name} 포트가 없음 (쓸 수 있는 포트 {d.port_names()[0]}~{d.port_names()[-1]})")
        if name in d.ports:
            raise ValueError(f"interfaces: {dn} {name} 가 두 번 나옴")
        c = {}
        desc = it.get("description")
        if desc not in (None, ""):
            desc = str(desc).strip()
            if not DESC_RE.match(desc):
                raise ValueError(f"interfaces: {dn} {name} 설명은 64자 이내 영문·숫자·기호 일부만")
            c["description"] = desc
        if it.get("shutdown"):
            c["shutdown"] = True
        if it.get("vlan") not in (None, "", 0):
            vid = int(it["vlan"])
            kind = d.port_kind(name)
            if kind != "free" or d.role != "leaf":
                raise ValueError(f"interfaces: {dn} {name} — VLAN 은 리프의 빈 포트에만 ({'호스트가 쓰는 포트' if kind == 'host' else '패브릭 링크' if kind == 'fabric' else '스파인'})")
            if vid not in l2:
                raise ValueError(f"interfaces: {dn} {name} 의 VLAN {vid} 이 테넌트에 없음")
            c["vlan"] = vid
        if c:
            d.ports[name] = c


# 자유 설정에 넣으면 안 되는 것: 장비를 끄거나 지우는 명령, 관리 접속 · 관리자 계정을 바꾸는 줄 (labkit 이 장비를 잃음)
FREEFORM_DENY = re.compile(r"^\s*(reload|write\s+erase|erase|delete|format|install|copy|boot\s|username\s|"
                           r"no\s+feature\s+nxapi|no\s+nxapi|no\s+management\s+api|management\s+api|nxapi|"
                           r"interface\s+(mgmt0|management1)|vrf\s+context\s+management|vrf\s+instance\s+mgmt|"
                           r"hostname\s|router\s+bgp|interface\s+(nve1|vxlan1))", re.I)


def _freeform(m, devices):
    by = {d.name: d for d in devices}
    for dn, text in (m or {}).items():
        d = by.get(str(dn))
        if not d:
            raise ValueError(f"freeform: 없는 장비 {dn}")
        lines = [l.rstrip() for l in str(text or "").splitlines() if l.strip() and not l.lstrip().startswith(("!", "#"))]
        if len(lines) > 200:
            raise ValueError(f"freeform: {dn} 줄이 너무 많음 (200줄까지)")
        for l in lines:
            if FREEFORM_DENY.match(l) or len(l) > 200:
                raise ValueError(f"freeform: {dn} '{l.strip()[:60]}' 는 넣을 수 없음 (관리 접속 · 계정 · 패브릭 기본 설정은 labkit 이 관리)")
        if lines and lines[0].startswith(" "):
            raise ValueError(f"freeform: {dn} 첫 줄은 들여쓰기 없이 시작해야 함")
        d.freeform = lines


def _mgmt(m, devices):
    """mgmt 절 → 설정값, 장비마다 mgmt_ip. 절이 없으면 None"""
    if not m:
        return None
    prefix = int(m.get("prefix", 24))
    if not 8 <= prefix <= 30:
        raise ValueError("mgmt.prefix 는 8~30")
    ips = m.get("ips") or {}
    seen = set()
    for d in devices:
        ip = ips.get(d.name)
        if not ip:
            raise ValueError(f"mgmt.ips 에 {d.name} 주소가 없음")
        ip = str(ipaddress.IPv4Address(str(ip)))
        if ip in seen:
            raise ValueError(f"관리 주소 {ip} 가 겹침")
        seen.add(ip)
        d.mgmt_ip = ip
    extra = set(ips) - {d.name for d in devices}
    if extra:
        raise ValueError(f"mgmt.ips 에 없는 장비: {', '.join(sorted(extra))}")
    net = ipaddress.ip_interface(f"{devices[0].mgmt_ip}/{prefix}").network
    if any(ipaddress.IPv4Address(d.mgmt_ip) not in net for d in devices):
        raise ValueError(f"관리 주소가 한 대역({net}) 안에 있어야 함")
    gw = m.get("gateway")
    if gw:
        gw = str(ipaddress.IPv4Address(str(gw)))
        if ipaddress.IPv4Address(gw) not in net:
            raise ValueError(f"mgmt.gateway {gw} 가 {net} 밖")
    routes = []
    for r in m.get("routes") or []:
        routes.append({"to": str(ipaddress.ip_network(str(r["to"]), strict=False)),
                       "via": str(ipaddress.IPv4Address(str(r["via"])))})
    if gw:
        routes.insert(0, {"to": "0.0.0.0/0", "via": gw})
    col = m.get("collector")           # 컨트롤러 주소: 장비가 syslog 를 보낼 곳
    col = str(ipaddress.IPv4Address(str(col))) if col else None
    return {"network": str(m.get("network", "pnet0")), "prefix": prefix, "gateway": gw, "routes": routes,
            "net": str(net), "collector": col}


def _bgw(b):
    if not b or not int(b.get("count", 0)):
        return None
    n = int(b["count"])
    if not 1 <= n <= 2:
        raise ValueError("bgw 수는 0~2")
    sid = int(b.get("site_id", 1))
    if not 1 <= sid <= 50:
        raise ValueError("bgw.site_id 는 1~50")
    net = str(b.get("dci_network") or "pnet9")
    if not re.match(r"^pnet[1-9]$", net):
        raise ValueError("bgw.dci_network 는 pnet1~pnet9 (PNET 클라우드)")
    return {"count": n, "site_id": sid, "dci_network": net, "image": str(b.get("image") or "")}


def _multisite(m, bgws, site_id):
    """multisite: {prefix, mtu, ips: {bgw-1: 주소}, peers: [{site, name, ip, lo0, asn}]} → BGW 마다 DCI 주소 · 상대"""
    if not m:
        return None
    if not bgws:
        raise ValueError("multisite 는 BGW 가 있는 패브릭에만 (bgw.count)")
    prefix = int(m.get("prefix", 24))
    if not 16 <= prefix <= 29:
        raise ValueError("multisite.prefix 는 16~29")
    mtu = int(m.get("mtu", 9000))
    if not 1500 <= mtu <= 9216:
        raise ValueError("multisite.mtu 는 1500~9216")
    ips = m.get("ips") or {}
    peers = []
    for p in m.get("peers") or []:
        x = {"site": int(p["site"]), "name": str(p["name"]), "ip": str(ipaddress.IPv4Address(str(p["ip"]))),
             "lo0": str(ipaddress.IPv4Address(str(p["lo0"]))), "asn": int(p["asn"])}
        if x["site"] == site_id:
            raise ValueError(f"multisite: 상대 {x['name']} 가 같은 사이트 번호 {site_id}")
        if not re.match(r"^[a-z][a-z0-9-]{0,40}$", x["name"]):
            raise ValueError(f"multisite: 상대 이름이 올바르지 않음 {x['name']}")
        peers.append(x)
    if not peers:
        raise ValueError("multisite: 상대 BGW 가 없음")
    net = None
    for b in bgws:
        ip = ips.get(b.name)
        if not ip:
            raise ValueError(f"multisite.ips 에 {b.name} DCI 주소가 없음")
        itf = ipaddress.ip_interface(f"{ipaddress.IPv4Address(str(ip))}/{prefix}")
        net = net or itf.network
        if itf.network != net:
            raise ValueError("BGW DCI 주소가 한 대역 안에 있어야 함")
        b.dci.ip = str(itf.ip)
        b.dci_peers = peers
    for p in peers:
        if ipaddress.IPv4Address(p["ip"]) not in net:
            raise ValueError(f"multisite: 상대 {p['name']} DCI 주소 {p['ip']} 가 {net} 밖")
    seen = [b.dci.ip for b in bgws] + [p["ip"] for p in peers]
    if len(seen) != len(set(seen)):
        raise ValueError("multisite: DCI 주소가 겹침")
    return {"prefix": prefix, "mtu": mtu, "net": str(net), "peers": peers}


def parse(d, env=os.environ):
    bgw = _bgw(d.get("bgw"))
    if bgw and bgw["site_id"] > 1:            # 사이트 번호만 정하면 겹치지 않는 언더레이 · 호스트 주소
        d = dict(d)
        d.setdefault("underlay", site_underlay(bgw["site_id"]))
        d.setdefault("host_base", site_host_base(bgw["site_id"]))
    d = _merge(DEFAULTS, d)
    name = str(d.get("name", ""))
    if not NAME_RE.match(name):
        raise ValueError("name 은 소문자로 시작하는 영문·숫자·- 24자 이내")
    u = d["underlay"]
    spec, imgs = {}, {}
    for role in ("spine", "leaf"):
        r = d.get(role) or {}
        n = int(r.get("count", 2))
        if not 1 <= n <= (4 if role == "spine" else 8):
            raise ValueError(f"{role} 수가 범위 밖: {n}")
        # images: [장비1, 장비2, …] 로 장비마다 다른 이미지 (리프 제조사 섞기). 모자라면 image 로 채움
        each = [str(x) for x in (r.get("images") or [])][:n]
        each += [str(r.get("image") or (each[-1] if each else ""))] * (n - len(each))
        if not all(each):
            raise ValueError(f"{role} image 가 없음")
        imgs[role] = [(i, platforms.of_image(i)) for i in each]
        spec[role] = (n, each[0], imgs[role][0][1])
    S, L = spec["spine"][0], spec["leaf"][0]
    hpl = int(d["hosts_per_leaf"])
    if not 0 <= hpl <= 4:
        raise ValueError("hosts_per_leaf 는 0~4")
    host_base = int(d["host_base"])
    if not 2 <= host_base <= 240:
        raise ValueError("host_base 는 2~240")
    if bgw:
        bimg = bgw["image"] or spec["spine"][1]
        bpf = platforms.of_image(bimg)
        if bpf.name != "nxos":
            raise ValueError("BGW 는 NX-OS 이미지만 (EVPN Multi-Site)")
        imgs["bgw"] = [(bimg, bpf)] * bgw["count"]
        bgw["image"] = bimg

    adm = d["admin"]
    pw = adm.get("password") or env.get(adm.get("password_env") or "", "")
    if not pw:
        raise ValueError(f"장비 관리자 암호가 비어 있음 ({adm.get('password_env')} 환경 변수)")
    allp = [pf for role in imgs for _, pf in imgs[role]]
    need = max(pf.min_password for pf in allp)
    if len(pw) < need:
        raise ValueError(f"장비 관리자 암호는 {need}자 이상 (NX-OSv 첫 부팅 규칙)")
    if any(pf.name == "nxos" for pf in allp) and not (
            re.search(r"[A-Z]", pw) and re.search(r"[a-z]", pw) and re.search(r"[0-9]", pw)):
        # 첫 부팅 질문이 꼬여 NX-OS 강한 암호 검사가 켜져도 통과하도록 (12/26 겪음)
        raise ValueError("NX-OS 가 있으면 장비 관리자 암호에 대문자·소문자·숫자를 모두 넣으세요 (예: 8자 이상 Lab…1)")

    devices = []
    for k in range(1, S + 1):
        devices.append(Device(f"spine-{k}", "spine", k, *imgs["spine"][k - 1], int(u["spine_asn"]),
                              str(_nth(u["loopback0"], k, "loopback0"))))
    for j in range(1, L + 1):
        devices.append(Device(f"leaf-{j}", "leaf", j, *imgs["leaf"][j - 1], int(u["leaf_asn"]) + j - 1,
                              str(_nth(u["loopback0"], S + j, "loopback0")), str(_nth(u["vtep"], j, "vtep"))))
    for k in range(1, (bgw or {}).get("count", 0) + 1):
        b = Device(f"bgw-{k}", "bgw", k, *imgs["bgw"][k - 1], int(u["leaf_asn"]) + 10 + k - 1,
                   str(_nth(u["loopback0"], 200 + k, "loopback0")), str(_nth(u["vtep"], 200 + k, "vtep")))
        b.vip = str(_nth(u["vtep"], 250, "vtep"))
        b.dci = Port(S + 1, b.platform.ifname(S + 1), "dci", "")
        devices.append(b)
    spines, leaves, bgws = devices[:S], devices[S:S + L], devices[S + L:]
    asns = [x.asn for x in leaves + bgws]
    if len(set(asns)) != len(asns) or int(u["spine_asn"]) in asns:
        raise ValueError("ASN 이 겹침 (spine_asn · leaf_asn 간격 확인)")

    for j, lf in enumerate(leaves, 1):
        for k, sp in enumerate(spines, 1):
            n = (j - 1) * S + (k - 1)
            a, b = _nth(u["p2p"], 2 * n, "p2p"), _nth(u["p2p"], 2 * n + 1, "p2p")
            sp_if, lf_if = sp.platform.ifname(j), lf.platform.ifname(k)
            sp.links.append(Port(j, sp_if, lf.name, lf_if, str(a), str(b), lf.asn))
            lf.links.append(Port(k, lf_if, sp.name, sp_if, str(b), str(a), sp.asn))
        lf.evpn_peers = [{"name": sp.name, "ip": sp.lo0, "asn": sp.asn} for sp in spines]
    for b in bgws:                          # BGW 는 스파인 포트 8+k 에 리프처럼
        for k, sp in enumerate(spines, 1):
            n = (8 + b.index - 1) * S + (k - 1)
            a, c = _nth(u["p2p"], 2 * n, "p2p"), _nth(u["p2p"], 2 * n + 1, "p2p")
            sp_if, b_if = sp.platform.ifname(8 + b.index), b.platform.ifname(k)
            sp.links.append(Port(8 + b.index, sp_if, b.name, b_if, str(a), str(c), b.asn))
            b.links.append(Port(k, b_if, sp.name, sp_if, str(c), str(a), sp.asn))
        b.evpn_peers = [{"name": sp.name, "ip": sp.lo0, "asn": sp.asn} for sp in spines]
    for sp in spines:
        sp.evpn_peers = [{"name": x.name, "ip": x.lo0, "asn": x.asn} for x in leaves + bgws]

    tenants = _tenants(d.get("tenants"))
    resources.check(d, tenants)              # 풀(pools:) 안인지
    vlans = [(t, v) for t in tenants for v in t["vlans"]]
    by_vid = {v["id"]: (t, v) for t, v in vlans}
    # 호스트 VLAN: hosts: [{name: h4, vlan: 10}] 로 고정한 것은 그대로, 나머지는 VLAN 을 돌아가며
    pin = {}
    for x in d.get("hosts") or []:
        vid = int(x.get("vlan") or 0)
        if vid not in by_vid:
            raise ValueError(f"hosts: {x.get('name')} 의 VLAN {vid} 이 테넌트에 없음")
        pin[str(x.get("name"))] = vid
    hosts, used = [], {}
    for j, lf in enumerate(leaves, 1):
        for m in range(hpl):
            hname = f"h{len(hosts) + 1}"
            t, v = by_vid[pin[hname]] if hname in pin else vlans[((j - 1) * hpl + m) % len(vlans)]
            nth = used.get(v["id"], 0)
            used[v["id"]] = nth + 1
            ip = v["net"].network_address + host_base + nth
            if ip not in v["net"] or ip == v["net"].broadcast_address:
                raise ValueError(f"VLAN {v['id']} 대역에 호스트 주소가 모자람")
            idx = S + m + 1
            h = Host(hname, lf.name, lf.platform.ifname(idx), t["name"], v["id"],
                     f"{ip}/{v['prefix']}", v["gw_ip"])
            hosts.append(h)
            lf.host_ports.append(Port(idx, lf.platform.ifname(idx), h.name, "eth0", vlan=v["id"]))

    mac = re.sub(r"[^0-9a-f]", "", str(d["overlay"]["anycast_mac"]).lower())
    if len(mac) != 12:
        raise ValueError("anycast_mac 형식: 0000.2222.3333")
    mgmt = _mgmt(d.get("mgmt"), devices)
    _interfaces(d.get("interfaces"), devices, tenants)
    _freeform(d.get("freeform"), devices)
    ms = _multisite(d.get("multisite"), bgws, bgw["site_id"] if bgw else 0)
    return Fabric(name, d, devices, hosts, tenants, str(adm.get("user", "admin")), pw, mac, int(u["mtu"]), mgmt,
                  bgw, ms)


def load(path, env=os.environ):
    with open(path) as f:
        return parse(yaml.safe_load(f) or {}, env)


def pnet_settings(fab, env=os.environ):
    p = fab.raw.get("pnet") or {}
    if not p.get("url"):
        raise ValueError("pnet.url 이 없음")
    pw = p.get("password") or env.get(p.get("password_env") or "LABKIT_PNET_PASS", "")
    if not pw:
        raise ValueError(f"PNET 암호가 비어 있음 ({p.get('password_env', 'LABKIT_PNET_PASS')} 환경 변수)")
    return {"url": str(p["url"]).rstrip("/"), "user": str(p.get("user", "admin")), "password": pw}


def summary(fab):
    """사람이 보는 계획 표"""
    lines = [f"패브릭 {fab.name}  (PNET 랩 {fab.lab}.unl)"]
    for d in fab.devices:
        lines.append(f"  {d.name:<8} {d.platform.label:<18} {d.image:<22} AS{d.asn:<6} lo0 {d.lo0:<12}"
                     + (f" vtep {d.vtep:<12}" if d.vtep else " " * 18)
                     + (f" mgmt {d.mgmt_ip}" if d.mgmt_ip else "")
                     + (f" vip {d.vip} (데모)" if d.vip else ""))
    lines.append("  링크")
    for d in fab.by_role("leaf") + fab.by_role("bgw"):
        for p in d.links:
            lines.append(f"    {d.name} {p.ifname} {p.ip}/31  ↔  {p.peer} {p.peer_if} {p.peer_ip}/31")
    lines.append("  테넌트")
    for t in fab.tenants:
        vl = ", ".join(f"VLAN {v['id']}→VNI {v['vni']} gw {v['gateway']}" for v in t["vlans"])
        lines.append(f"    {t['name']}  L3 VNI {t['l3vni']}  {vl}")
    lines.append("  호스트")
    for h in fab.hosts:
        lines.append(f"    {h.name:<4} {h.leaf} {h.leaf_if:<12} VLAN {h.vlan:<5} {h.ip}")
    return "\n".join(lines)

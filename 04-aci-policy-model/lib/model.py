"""lab8 정책 모델 — lab5 MFO 정책 위에 EPG · 계약을 덧씌워 읽고 검사한다.

lab5 의 lib/policy.py 를 그대로 가져다 쓴다 (VRF · 네트워크 · 배치 계산은 lab5 규칙 그대로).
"""
import copy
import ipaddress
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
ROOT = os.path.dirname(LAB8)
MFO_LIB = os.path.join(ROOT, "01-dc-mgmt-automation", "5_코드", "mfo", "lib")  # 공개본: lab5 = 01 폴더
if MFO_LIB not in sys.path:
    sys.path.insert(0, MFO_LIB)
import policy as P  # noqa: E402  (lab5 MFO)

EPG_RE = re.compile(r"^[a-z][a-z0-9-]{0,20}$")
PROTOS = ("tcp", "udp", "icmp", "ip")
ANY = "any"


def _load(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


class Model:
    """덧씌운 정책 하나. tenants = lab5 + add_tenants, pol = 테넌트별 lab8 정책"""

    def __init__(self, path):
        self.path = os.path.abspath(path)
        d = os.path.dirname(self.path)
        self.raw = _load(self.path) or {}
        self.base = _load(os.path.normpath(os.path.join(d, self.raw["base"])))
        self.inv = _load(os.path.normpath(os.path.join(d, self.raw["inventory"])))
        P.annotate(self.inv)
        merged = copy.deepcopy(self.base)
        merged["tenants"] = list(merged.get("tenants") or []) + copy.deepcopy(self.raw.get("add_tenants") or [])
        self.policy = merged
        self.pol = self.raw.get("policies") or {}
        self.tenants = {t["name"]: t for t in merged["tenants"]}

    # -----------------------------------------------------------------
    def nets(self, tenant):
        return {n["name"]: n for n in self.tenants[tenant].get("networks") or []}

    def net_prefixes(self, net):
        """네트워크 게이트웨이 → 서브넷 목록 (사이트별 게이트웨이면 여러 개)"""
        gw = net.get("gw")
        if not gw:
            return []
        gws = gw.values() if isinstance(gw, dict) else [gw]
        return sorted({str(ipaddress.ip_interface(g).network) for g in gws})

    def epg_of_net(self, tenant):
        out = {}
        for e, nets in (self.pol.get(tenant, {}).get("epgs") or {}).items():
            for n in nets:
                out[n] = e
        return out

    def epg_prefixes(self, tenant, epg):
        tp = self.pol[tenant]
        if epg in (tp.get("external_epgs") or {}):
            return list(tp["external_epgs"][epg]["prefixes"])
        nets = self.nets(tenant)
        out = []
        for n in tp["epgs"][epg]:
            out += self.net_prefixes(nets[n])
        return out

    def epgs(self, tenant, external=True):
        tp = self.pol.get(tenant, {})
        names = list((tp.get("epgs") or {}).keys())
        if external:
            names += list((tp.get("external_epgs") or {}).keys())
        return names

    def is_external(self, tenant, epg):
        return epg in (self.pol[tenant].get("external_epgs") or {})

    def internal_prefixes(self, tenant):
        """VRF 안 모든 EPG 서브넷 (외부 EPG 보다 먼저 분류 — ACI 의 최장 일치 분류 흉내)"""
        out = []
        for e in self.epgs(tenant, external=False):
            out += self.epg_prefixes(tenant, e)
        return out

    def devices(self):
        return self.inv.get("devices") or []

    def device(self, name):
        for d in self.devices():
            if d["name"] == name:
                return d
        return None

    def leaves_for(self, tenant, net_name):
        """이 네트워크의 게이트웨이(SVI)를 가진 장비 — lab5 배치 계산 그대로"""
        out = []
        for d in self.devices():
            if d.get("ztp") == "pending":
                continue
            _, nets = P.placement(self.policy, d)
            for n in nets:
                if n["tenant"] == tenant and n["name"] == net_name and n.get("gw"):
                    out.append((d, n))
        return out

    def endpoints(self, tenant):
        return {e["name"]: e for e in self.pol.get(tenant, {}).get("endpoints") or []}


# ---------------------------------------------------------------------
def _ports_ok(ports):
    bad = []
    for p in ports or []:
        if isinstance(p, int):
            ok = 1 <= p <= 65535
        else:
            m = re.match(r"^(\d+)-(\d+)$", str(p))
            ok = bool(m) and 1 <= int(m[1]) < int(m[2]) <= 65535
        if not ok:
            bad.append(p)
    return bad


def validate(m):
    """(errors, warnings). lab5 검사 + lab8 필드 검사"""
    E, W = P.validate(m.policy)
    E = [f"[lab5 규칙] {e}" for e in E]
    W = [f"[lab5 규칙] {w}" for w in W]
    if m.raw.get("version") != 1:
        E.append("lab8 정책 version 은 1")
    for t, tp in m.pol.items():
        if t not in m.tenants:
            E.append(f"{t}: 테넌트가 정책에 없음")
            continue
        tn = m.tenants[t]
        nets = m.nets(t)
        mode = tp.get("mode", "whitelist")
        if mode not in ("whitelist", "permit-all"):
            E.append(f"{t}: mode 는 whitelist 또는 permit-all")
        if not tn.get("l3vni") and mode == "whitelist":
            E.append(f"{t}: VRF(L3 VNI) 없는 테넌트에는 계약을 걸 수 없음")
        seen = {}
        epgs = tp.get("epgs") or {}
        exts = tp.get("external_epgs") or {}
        for e, ns in epgs.items():
            if not EPG_RE.match(e):
                E.append(f"{t}: EPG 이름 {e!r} 형식 (소문자·숫자·-)")
            if e == ANY:
                E.append(f"{t}: EPG 이름 any 는 예약어 (vzAny)")
            if len(ns) != 1:
                W.append(f"{t}/{e}: 네트워크 {len(ns)}개 — ACI 는 EPG 하나에 BD 하나 (APIC 변환 때 첫 번째만)")
            for n in ns:
                if n not in nets:
                    E.append(f"{t}/{e}: 네트워크 {n} 이 테넌트에 없음")
                    continue
                if n in seen:
                    E.append(f"{t}: 네트워크 {n} 이 EPG {seen[n]} 와 {e} 둘 다에 있음")
                seen[n] = e
                if not m.net_prefixes(nets[n]):
                    E.append(f"{t}/{e}: 네트워크 {n} 에 게이트웨이(서브넷)가 없어 계약을 계산할 수 없음")
        svc_nets = set()
        for sg in tp.get("service_graphs") or []:
            try:
                a = ipaddress.ip_address((sg.get("node") or {}).get("ip"))
                svc_nets |= {n["name"] for n in nets.values() for p in m.net_prefixes(n) if a in ipaddress.ip_network(p)}
            except (ValueError, TypeError):
                pass
        for n in nets:
            if n in svc_nets:
                continue          # 서비스 장비 BD (ACI 의 service BD) — EPG 없이 둠
            if n not in seen and mode == "whitelist":
                W.append(f"{t}: 네트워크 {n} 이 어느 EPG 에도 없음 → whitelist 에서 모든 통신 차단")
        for x, xd in exts.items():
            if x in epgs:
                E.append(f"{t}: {x} 가 EPG 와 외부 EPG 둘 다")
            if not tn.get("external") and t not in [a["name"] for a in m.raw.get("add_tenants") or []]:
                W.append(f"{t}/{x}: 테넌트 external: false — 보더 리프에 VRF 가 없을 수 있음")
            for pfx in xd.get("prefixes") or []:
                try:
                    ipaddress.ip_network(pfx)
                except ValueError:
                    E.append(f"{t}/{x}: 접두사 {pfx} 형식 오류")
            for dev, ifn in (xd.get("l3out") or {}).items():
                d = m.device(dev)
                if not d:
                    E.append(f"{t}/{x}: L3Out 장비 {dev} 가 인벤토리에 없음")
                elif d["role"] != "border":
                    E.append(f"{t}/{x}: L3Out 장비 {dev} 는 border 가 아님 ({d['role']})")
        filters = tp.get("filters") or {}
        for fn, ents in filters.items():
            for ent in ents:
                if ent.get("proto") not in PROTOS:
                    E.append(f"{t}/filter {fn}: proto {ent.get('proto')} (tcp·udp·icmp·ip)")
                if ent.get("ports") and ent["proto"] not in ("tcp", "udp"):
                    E.append(f"{t}/filter {fn}: 포트는 tcp·udp 에만")
                bad = _ports_ok(ent.get("ports"))
                if bad:
                    E.append(f"{t}/filter {fn}: 포트 형식 {bad}")
        names = set()
        allowed = set(epgs) | set(exts) | {ANY}
        for c in tp.get("contracts") or []:
            if c["name"] in names:
                E.append(f"{t}: 계약 이름 {c['name']} 중복")
            names.add(c["name"])
            for side in ("consumer", "provider"):
                if c.get(side) not in allowed:
                    E.append(f"{t}/{c['name']}: {side} {c.get(side)} 가 EPG 가 아님")
            if c.get("consumer") in exts and c.get("provider") in exts:
                E.append(f"{t}/{c['name']}: 외부 ↔ 외부 계약은 의미 없음 (통과 트래픽)")
            if c.get("consumer") == c.get("provider") and c.get("consumer") != ANY:
                W.append(f"{t}/{c['name']}: 같은 EPG 끼리는 계약 없이도 통신됨")
            for fn in c.get("filters") or []:
                if fn not in filters:
                    E.append(f"{t}/{c['name']}: 필터 {fn} 없음")
            if not c.get("filters"):
                E.append(f"{t}/{c['name']}: 필터가 비어 있음")
        for sg in tp.get("service_graphs") or []:
            if sg.get("contract") not in names:
                E.append(f"{t}/{sg.get('name')}: 계약 {sg.get('contract')} 없음")
            else:
                c = next(c for c in tp["contracts"] if c["name"] == sg["contract"])
                if ANY in (c["consumer"], c["provider"]) or c["consumer"] in exts or c["provider"] in exts:
                    E.append(f"{t}/{sg['name']}: 서비스 그래프는 내부 EPG ↔ 내부 EPG 계약에만 (이 구현)")
            ip = (sg.get("node") or {}).get("ip")
            try:
                a = ipaddress.ip_address(ip)
                inside = [n for n in nets.values() for p in m.net_prefixes(n) if a in ipaddress.ip_network(p)]
                if not inside:
                    E.append(f"{t}/{sg['name']}: 서비스 장비 {ip} 가 테넌트 서브넷 안에 없음")
                elif inside[0]["name"] in seen:
                    W.append(f"{t}/{sg['name']}: 서비스 장비가 EPG {seen[inside[0]['name']]} 서브넷 안 — 별도 서비스 BD 권장")
            except (ValueError, TypeError):
                E.append(f"{t}/{sg.get('name')}: 서비스 장비 IP {ip!r} 형식")
        eps = m.endpoints(t)
        for e in eps.values():
            if e["epg"] not in epgs:
                E.append(f"{t}/endpoint {e['name']}: EPG {e['epg']} 없음")
            elif not any(ipaddress.ip_address(e["ip"]) in ipaddress.ip_network(p) for p in m.epg_prefixes(t, e["epg"])):
                E.append(f"{t}/endpoint {e['name']}: {e['ip']} 가 EPG {e['epg']} 서브넷 밖")
        for pr in tp.get("probes") or []:
            for side in ("from", "to"):
                if pr.get(side) not in eps:
                    E.append(f"{t}/probe: {side} {pr.get(side)} 가 endpoints 에 없음")
    return E, W

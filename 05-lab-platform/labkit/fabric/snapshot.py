"""변경 전후 비교 (Nexus Dashboard Insights 의 Delta Analysis 처럼): 패브릭 상태를 스냅숏으로 찍고 두 개를 비교한다.

  take(run, fab, tag)      장비마다 BGP 이웃 · VRF 별 경로(프리픽스) · VNI · 원격 VTEP · 포트 상태 · 로컬 MAC 수 → 저장
  diff(a, b)               무엇이 생기고 없어지고 바뀌었는지 [{device, area, item, before, after, level}]
  snapshots(name) · load(name, id)

테넌트 적용 · 의도대로 맞추기는 장비를 바꾸기 전과 확인이 끝난 뒤에 자동으로 찍는다.
"""
import json
import re
import time

from . import endpoints, ports, policy, verify

CMD = {
    "nxos": {"bgp": "show bgp ipv4 unicast summary", "evpn": "show bgp l2vpn evpn summary", "routes": "show ip route vrf all",
             "vni": "show nve vni", "vtep": "show nve peers", "ifaces": "show interface status", "macs": "show mac address-table",
             "version": "show version"},
    "eos": {"bgp": "show ip bgp summary", "evpn": "show bgp evpn summary", "routes": "show ip route vrf all",
            "vni": "show vxlan vni", "vtep": "show vxlan vtep", "ifaces": "show interfaces status", "macs": "show mac address-table",
            "version": "show version"},
}
SKIP_VRF = re.compile(r"^(management|MGMT|egress-loadbalance.*)$")
ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[a-z-]+$")


def _rows(j, table, row):
    r = ((j or {}).get(table) or {}).get(row) or []
    return r if isinstance(r, list) else [r]


def parse_routes(platform, j):
    """{VRF: [프리픽스]} (관리 VRF 제외)"""
    out = {}
    if platform == "nxos":
        for v in _rows(j, "TABLE_vrf", "ROW_vrf"):
            name = str(v.get("vrf-name-out", ""))
            pf = []
            for a in _rows(v, "TABLE_addrf", "ROW_addrf"):
                pf += [str(x.get("ipprefix")) for x in _rows(a, "TABLE_prefix", "ROW_prefix")]
            out["default" if name == "default" else name] = pf
    else:
        for name, v in ((j or {}).get("vrfs") or {}).items():
            out[name] = list((v.get("routes") or {}).keys())
    return {k: sorted(v) for k, v in out.items() if not SKIP_VRF.match(k)}


def parse_version(platform, j):
    """장비 OS 버전 문자열 (모르면 "")"""
    j = j or {}
    return str(j.get("nxos_ver_str") or j.get("kickstart_ver_str") or "") if platform == "nxos" else str(j.get("version") or "")


def parse_vni(platform, j):
    """{VNI: "up" | 상태}"""
    if platform == "nxos":
        return {str(r.get("vni")): str(r.get("vni-state", "")).lower() for r in _rows(j, "TABLE_nve_vni", "ROW_nve_vni")}
    x = (((j or {}).get("vxlanIntfs") or {}).get("Vxlan1") or {})
    out = {k: "up" for k in (x.get("vniBindings") or {})}
    out.update({k: "up" for k in (x.get("vniBindingsToVrf") or {})})
    return out


def device_state(fab, dev, drv):
    c, p = CMD[dev.platform.name], dev.platform.name

    def get(fn, cmd, empty):
        try:
            return fn(cmd)
        except Exception:
            return empty
    s = {"version": parse_version(p, get(drv.show_json, c["version"], {})),
         "bgp": verify.peer_states(get(drv.show_json, c["bgp"], {})),
         "evpn": verify.peer_states(get(drv.show_json, c["evpn"], {})),
         "ifaces": {n: x["oper"] for n, x in ports.parse(p, get(drv.show_json, c["ifaces"], {})).items()}}
    if dev.role == "leaf":
        s["routes"] = parse_routes(p, get(drv.show_json, c["routes"], {}))
        s["vni"] = parse_vni(p, get(drv.show_json, c["vni"], {}))
        s["vteps"] = sorted(verify.vtep_peers(p, get(drv.show, c["vtep"], ""), dev.vtep))
        s["macs"] = len(endpoints.parse_macs(p, get(drv.show_json, c["macs"], {})))
    return s


def _dir(name):
    d = policy.state_dir(name) / "snapshots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def take(run, fab, tag="manual"):
    sid = time.strftime("%Y%m%d-%H%M%S") + "-" + re.sub(r"[^a-z-]", "", tag.lower())[:20]
    snap = {"id": sid, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "tag": tag, "devices": {}}

    def one(dev):
        snap["devices"][dev.name] = device_state(fab, dev, run.driver(dev.name, dev.platform.name))
    run.each(fab.devices, one)
    (_dir(fab.name) / f"{sid}.json").write_text(json.dumps(snap, ensure_ascii=False))
    return snap


def snapshots(name, limit=100):
    out = []
    for p in sorted(_dir(name).glob("*.json"), reverse=True)[:limit]:
        try:
            s = json.loads(p.read_text())
            out.append({"id": s["id"], "time": s["time"], "tag": s["tag"], "devices": sorted(s["devices"])})
        except (ValueError, KeyError):
            pass
    return out


def load(name, sid):
    if not ID.match(sid or ""):
        raise ValueError("스냅숏 id 형식이 아님")
    p = _dir(name) / f"{sid}.json"
    if not p.exists():
        raise ValueError(f"스냅숏 {sid} 없음")
    return json.loads(p.read_text())


def _up(st):
    return str(st).lower() == "established"


def diff(a, b):
    """level: bad(나빠짐) · warn(줄어듦 · 사라짐) · info(늘어남 · 생김)"""
    rows = []

    def add(dev, area, item, before, after, level):
        rows.append({"device": dev, "area": area, "item": item, "before": before, "after": after, "level": level})
    for dn in sorted(set(a["devices"]) | set(b["devices"])):
        x, y = a["devices"].get(dn), b["devices"].get(dn)
        if x is None or y is None:
            add(dn, "장비", dn, "있음" if x else "없음", "있음" if y else "없음", "warn" if y is None else "info")
            continue
        if x.get("version") and y.get("version") and x["version"] != y["version"]:
            add(dn, "OS 버전", "", x["version"], y["version"], "info")
        for afi, label in (("bgp", "BGP IPv4"), ("evpn", "BGP EVPN")):
            p, q = x.get(afi) or {}, y.get(afi) or {}
            for ip in sorted(set(p) | set(q)):
                s1, s2 = p.get(ip, "없음"), q.get(ip, "없음")
                if s1 != s2:
                    add(dn, label, ip, s1, s2, "bad" if _up(s1) and not _up(s2) else "info" if _up(s2) else "warn")
        p, q = x.get("routes") or {}, y.get("routes") or {}
        for vrf in sorted(set(p) | set(q)):
            r1, r2 = set(p.get(vrf, [])), set(q.get(vrf, []))
            if vrf not in q:
                add(dn, "VRF", vrf, f"경로 {len(r1)}", "없음", "warn")
            elif vrf not in p:
                add(dn, "VRF", vrf, "없음", f"경로 {len(r2)}", "info")
            for pf in sorted(r1 - r2):
                add(dn, f"경로 {vrf}", pf, "있음", "없음", "warn")
            for pf in sorted(r2 - r1):
                add(dn, f"경로 {vrf}", pf, "없음", "있음", "info")
        p, q = x.get("vni") or {}, y.get("vni") or {}
        for v in sorted(set(p) | set(q), key=lambda s: int(s) if s.isdigit() else 0):
            if p.get(v) != q.get(v):
                add(dn, "VNI", v, p.get(v, "없음"), q.get(v, "없음"),
                    "bad" if p.get(v) == "up" and v in q else "warn" if v not in q else "info")
        p, q = set(x.get("vteps") or []), set(y.get("vteps") or [])
        for v in sorted(p - q):
            add(dn, "원격 VTEP", v, "있음", "없음", "bad")
        for v in sorted(q - p):
            add(dn, "원격 VTEP", v, "없음", "있음", "info")
        p, q = x.get("ifaces") or {}, y.get("ifaces") or {}
        for n in sorted(set(p) & set(q)):
            if p[n] != q[n]:
                add(dn, "포트", n, p[n], q[n], "warn" if p[n] == "connected" else "info" if q[n] == "connected" else "warn")
        if "macs" in x and x.get("macs") != y.get("macs"):
            add(dn, "로컬 MAC 수", "", x["macs"], y.get("macs"), "warn" if (y.get("macs") or 0) < x["macs"] else "info")
    return rows


def summary(rows):
    c = {"bad": 0, "warn": 0, "info": 0}
    for r in rows:
        c[r["level"]] += 1
    return c

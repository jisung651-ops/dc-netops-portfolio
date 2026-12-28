"""엔드포인트 위치 찾기 (NDFC Endpoint Locator 처럼): 리프의 MAC 표 + ARP → MAC·IP·VRF·VLAN·리프·포트.

  collect(fab)                 리프마다 지금 보이는 로컬 엔드포인트 (원격 VTEP 쪽 항목은 버림)
  update(name, found, now)     저장된 표와 합침: 처음 본 시각 · 마지막 본 시각, 위치가 바뀌면 이동 기록
  table(name) · moves(name)    포털용

리프에서 직접 배운 MAC(이더넷 포트, dynamic)만 그 리프의 엔드포인트로 본다. IP 는 모든 리프의 ARP 에서 MAC 으로 찾는다
(대칭 IRB 라 원격 리프 ARP 에도 같은 MAC 이 보임). 조용한 호스트는 MAC 이 늙어 사라지므로 '안 보임' 으로 남긴다.
"""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import api, policy

CMDS = {"nxos": ("show mac address-table", "show ip arp vrf all"),
        "eos": ("show mac address-table", "show ip arp vrf all")}
STALE = 900            # 이만큼 안 보이면 '안 보임'
FORGET = 7 * 86400     # 이만큼 안 보이면 표에서 뺌


def mac(m):
    """0050.7966.6824 · 00:50:79:66:68:24 → 00:50:79:66:68:24"""
    h = re.sub(r"[^0-9a-f]", "", str(m).lower())
    return ":".join(h[i:i + 2] for i in range(0, 12, 2)) if len(h) == 12 else ""


def _rows(j, table, row):
    r = ((j or {}).get(table) or {}).get(row) or []
    return r if isinstance(r, list) else [r]


def _ifname(platform, n):
    """NX-OS MAC 표의 Eth1/2 → Ethernet1/2"""
    return re.sub(r"^Eth(?=\d)", "Ethernet", n) if platform == "nxos" else n


def parse_macs(platform, j):
    """[(mac, vlan, 포트)] — 이더넷 포트에서 배운 dynamic 만"""
    out = []
    if platform == "nxos":
        for r in _rows(j, "TABLE_mac_address", "ROW_mac_address"):
            port = _ifname(platform, str(r.get("disp_port", "")))
            if str(r.get("disp_type")) == "dynamic" and port.startswith("Ethernet") and str(r.get("disp_vlan", "")).isdigit():
                out.append((mac(r.get("disp_mac_addr")), int(r["disp_vlan"]), port))
    else:
        for r in ((j or {}).get("unicastTable") or {}).get("tableEntries") or []:
            port = str(r.get("interface", ""))
            if r.get("entryType") == "dynamic" and port.startswith("Ethernet"):
                out.append((mac(r.get("macAddress")), int(r.get("vlanId") or 0), port))
    return [x for x in out if x[0]]


def parse_arp(platform, j):
    """[(mac, ip, vlan)] — SVI(VlanN) 에서 배운 것만 (관리망 · 패브릭 링크 제외). 배우지 못한 항목은 뺌"""
    out = []
    if platform == "nxos":
        for v in _rows(j, "TABLE_vrf", "ROW_vrf"):
            for r in _rows(v, "TABLE_adj", "ROW_adj"):
                m = re.match(r"Vlan(\d+)$", str(r.get("intf-out", "")))
                if m and r.get("mac"):
                    out.append((mac(r["mac"]), str(r.get("ip-addr-out", "")), int(m.group(1))))
    else:
        for v in ((j or {}).get("vrfs") or {}).values():
            for r in v.get("ipV4Neighbors") or []:
                itf = str(r.get("interface", ""))
                m = re.match(r"Vlan(\d+),\s*(.+)$", itf)
                if m and "not learned" not in m.group(2):
                    out.append((mac(r.get("hwAddress")), str(r.get("address", "")), int(m.group(1))))
    return [x for x in out if x[0]]


def collect(fab, timeout=20):
    """{(mac, vlan): {mac, vlan, tenant, leaf, port, host, ips}} — 지금 보이는 것"""
    vlan_t = {v["id"]: t["name"] for t in fab.tenants for v in t["vlans"]}

    def one(dev):
        c = api.client(fab, dev)
        c.timeout = timeout
        cm, ca = CMDS[dev.platform.name]
        return dev, parse_macs(dev.platform.name, c.show_json(cm)), parse_arp(dev.platform.name, c.show_json(ca))
    leaves = fab.by_role("leaf")
    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(lambda d: _safe(one, d), leaves))
    ips = {}
    for r in res:
        if r:
            for m, ip, vl in r[2]:
                ips.setdefault((m, vl), set()).add(ip)
    found, errors = {}, {}
    for d, r in zip(leaves, res):
        if not r:
            errors[d.name] = True
            continue
        hosts = {p.ifname: p.peer for p in d.host_ports}
        for m, vl, port in r[1]:
            found[f"{m}|{vl}"] = {"mac": m, "vlan": vl, "tenant": vlan_t.get(vl, ""), "leaf": d.name, "port": port,
                                  "host": hosts.get(port, ""), "ips": sorted(ips.get((m, vl), ()))}
    return found, sorted(errors)


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return None


def _path(name):
    return policy.state_dir(name) / "endpoints.json"


def table(name):
    p = _path(name)
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}


def update(name, found, now=None, skipped=()):
    """found 를 저장된 표에 합친다. skipped = 읽지 못한 리프 (그 리프 항목은 '안 보임' 으로 바꾸지 않음).
    돌려주는 것: 새로 생긴 이동 기록"""
    now = now or time.time()
    cur, mv = table(name), []
    for k, e in found.items():
        old = cur.get(k)
        moved = bool(old) and (old["leaf"], old["port"]) != (e["leaf"], e["port"])
        if moved:
            mv.append({"time": now, "mac": e["mac"], "vlan": e["vlan"], "ips": e["ips"] or old.get("ips", []),
                       "from": f"{old['leaf']} {old['port']}", "to": f"{e['leaf']} {e['port']}"})
        cur[k] = {**e, "ips": e["ips"] or (old or {}).get("ips", []), "first": (old or {}).get("first", now),
                  "last": now, "moves": (old or {}).get("moves", 0) + moved}
    for k in list(cur):
        if now - cur[k]["last"] > FORGET:
            del cur[k]
    p = _path(name)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False))
    tmp.replace(p)
    if mv:
        with open(policy.state_dir(name) / "endpoint_moves.jsonl", "a") as f:
            for m in mv:
                f.write(json.dumps(m, ensure_ascii=False) + "\n")
    return mv


def view(name, now=None, q=""):
    """포털용 목록: 상태(활성/안 보임) 붙이고 검색(q: MAC · IP · 호스트 · 리프 · 포트 · 테넌트 · VLAN)"""
    now = now or time.time()
    q = q.strip().lower()
    qm = mac(q) if len(re.sub(r"[^0-9a-f]", "", q)) == 12 else ""
    out = []
    for e in table(name).values():
        e = {**e, "active": now - e["last"] <= STALE}
        hay = " ".join([e["mac"], *e["ips"], e["host"], e["leaf"], e["port"], e["tenant"], str(e["vlan"])]).lower()
        if not q or (qm and qm == e["mac"]) or q in hay:
            out.append(e)
    return sorted(out, key=lambda e: (not e["active"], e["leaf"], e["port"], e["vlan"]))


def moves(name, limit=100):
    p = policy.state_dir(name) / "endpoint_moves.jsonl"
    if not p.exists():
        return []
    rows = []
    for line in p.read_text().splitlines()[-limit:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return list(reversed(rows))

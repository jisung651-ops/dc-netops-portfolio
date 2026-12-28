"""인터페이스 관리: 장비마다 포트 목록 = 의도(종류·연결·포트 설정) + 장비에서 읽은 상태.

  status(fab)   {장비: [{name, kind, peer, intent, oper, desc, vlan, speed}]}
상태는 관리망 API 로 그때그때 읽는다 (NX-OS show interface status, EOS show interfaces status).
"""
from concurrent.futures import ThreadPoolExecutor

from . import api

CMD = {"nxos": "show interface status", "eos": "show interfaces status"}


def _rows(j, table, row):
    r = ((j or {}).get(table) or {}).get(row) or []
    return r if isinstance(r, list) else [r]


def parse(platform, j):
    """{포트: {"oper": connected|notconnect|disabled|…, "desc", "vlan", "speed"}}"""
    out = {}
    if platform == "nxos":
        for r in _rows(j, "TABLE_interface", "ROW_interface"):
            n = str(r.get("interface", ""))
            if n.startswith("Ethernet"):
                out[n] = {"oper": str(r.get("state", "")), "desc": str(r.get("name", "") or ""),
                          "vlan": str(r.get("vlan", "")), "speed": str(r.get("speed", ""))}
    else:
        for n, r in ((j or {}).get("interfaceStatuses") or {}).items():
            if n.startswith("Ethernet"):
                vi = r.get("vlanInformation") or {}
                vlan = vi.get("vlanId") or ("routed" if vi.get("interfaceMode") == "routed" else "")
                bw = r.get("bandwidth") or 0
                out[n] = {"oper": str(r.get("linkStatus", "")), "desc": str(r.get("description", "") or ""),
                          "vlan": str(vlan), "speed": f"{int(bw) // 1000000000}G" if bw >= 1e9 else str(bw)}
    return out


def ports_of(fab, dev, live=None):
    live = live or {}
    peer = {p.ifname: f"{p.peer} {p.peer_if}" for p in dev.links}
    host = {p.ifname: (p.peer, p.vlan) for p in dev.host_ports}
    out = []
    for n in dev.port_names():
        kind = dev.port_kind(n)
        row = {"name": n, "kind": kind, "intent": dev.port(n), **live.get(n, {})}
        if kind == "fabric":
            row["peer"] = peer[n]
        elif kind == "host":
            row["peer"], row["host_vlan"] = host[n]
        out.append(row)
    return out


def status(fab, timeout=20):
    def one(dev):
        try:
            c = api.client(fab, dev)
            c.timeout = timeout
            return dev.name, ports_of(fab, dev, parse(dev.platform.name, c.show_json(CMD[dev.platform.name]))), None
        except Exception as e:          # 장비 하나가 안 돼도 의도는 보여 줌
            return dev.name, ports_of(fab, dev), str(e)[:200]
    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(one, fab.devices))
    return {"devices": {n: p for n, p, _ in res}, "errors": {n: e for n, _, e in res if e}}

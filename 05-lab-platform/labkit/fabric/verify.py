"""단계별 검증. 수렴을 기다려야 하므로 정해진 시간 동안 다시 본다.

  underlay  링크 이웃 eBGP Established · 리프 VTEP 끼리 ping (출발지 VTEP)
  overlay   EVPN 이웃 Established
  tenant    리프마다 원격 VTEP 수 · 호스트 ping (같은 VLAN 은 L2 VNI, 다른 VLAN 은 L3 VNI)
  dci       BGW(데모): 다른 사이트 BGW 와 IPv4 · EVPN eBGP
"""
import re
import time

SHOW = {
    "nxos": {"bgp": "show bgp ipv4 unicast summary", "evpn": "show bgp l2vpn evpn summary", "vtep": "show nve peers",
             "ping": "ping {dst} source {src} count 3"},
    "eos": {"bgp": "show ip bgp summary", "evpn": "show bgp evpn summary", "vtep": "show vxlan vtep",
            "ping": "ping {dst} source {src} repeat 3"},
}
IP_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")


def peer_states(j):
    """NX-OS(ROW_neighbor) · EOS(peers) JSON 모두에서 {이웃: 상태}"""
    out = {}

    def walk(x):
        if isinstance(x, dict):
            if "neighborid" in x and "state" in x:
                out[x["neighborid"]] = x["state"]
            if isinstance(x.get("peers"), dict):
                for ip, v in x["peers"].items():
                    if isinstance(v, dict) and "peerState" in v:
                        out[ip] = v["peerState"]
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(j)
    return out


def ping_ok(text):
    m = re.search(r"(\d+) (?:packets )?received", text)
    return int(m.group(1)) if m else 0


def vtep_peers(platform, text, own):
    if platform == "nxos":
        return sorted({m.group(1) for m in re.finditer(r"^\S+\s+(\d+\.\d+\.\d+\.\d+)\s+Up\b", text, re.M)} - {own})
    return sorted(set(IP_RE.findall(text)) - {own})


def _until(fn, timeout, every=10):
    end = time.time() + timeout
    while True:
        ok, detail = fn()
        if ok or time.time() >= end:
            return ok, detail
        time.sleep(every)


def bgp(fab, drv, dev, kind, timeout=300):
    want = {p.peer_ip for p in dev.links} if kind == "bgp" else {p["ip"] for p in dev.evpn_peers}

    def check():
        st = peer_states(drv.show_json(SHOW[dev.platform.name][kind]))
        up = {ip for ip, s in st.items() if str(s).lower() == "established"}
        return want <= up, f"{len(want & up)}/{len(want)}"
    return _until(check, timeout)


def vtep_ping(fab, drv, dev, timeout=120):
    others = [d.vtep for d in fab.by_role("leaf") if d.name != dev.name]
    if not dev.vtep or not others:
        return True, "-"

    def check():
        good = sum(ping_ok(drv.show(SHOW[dev.platform.name]["ping"].format(dst=o, src=dev.vtep), 60)) > 0
                   for o in others)
        return good == len(others), f"{good}/{len(others)}"
    return _until(check, timeout)


def dci(fab, drv, dev, timeout=90):
    """BGW 의 DCI 이웃 (IPv4 는 DCI 주소, EVPN 은 상대 loopback0)"""
    def check():
        st = {**peer_states(drv.show_json(SHOW["nxos"]["bgp"])), **peer_states(drv.show_json(SHOW["nxos"]["evpn"]))}
        want = {p["ip"] for p in dev.dci_peers} | {p["lo0"] for p in dev.dci_peers}
        up = {ip for ip, s in st.items() if str(s).lower() == "established"}
        return want <= up, f"{len(want & up)}/{len(want)}"
    return _until(check, timeout)


def vteps(fab, drv, dev, timeout=180):
    want = len(fab.by_role("leaf")) - (1 if dev.role == "leaf" else 0)      # BGW 는 리프 전부

    def check():
        got = vtep_peers(dev.platform.name, drv.show(SHOW[dev.platform.name]["vtep"]), dev.vtep)
        return len(got) >= want, f"{len(got)}/{want} {' '.join(got)}"
    return _until(check, timeout)


def host_pairs(fab):
    """검증할 호스트 쌍 (다른 리프끼리): 같은 VLAN(L2) 하나, 같은 테넌트 다른 VLAN(L3) 하나,
    다른 테넌트(격리 — ping 이 안 돼야 정상) 하나"""
    pairs, seen = [], set()
    for a in fab.hosts:
        for b in fab.hosts:
            if a.leaf == b.leaf or a.name == b.name:
                continue
            kind = "격리" if a.tenant != b.tenant else "L2" if a.vlan == b.vlan else "L3"
            if kind in seen:
                continue
            seen.add(kind)
            pairs.append((kind, a, b))
    return pairs

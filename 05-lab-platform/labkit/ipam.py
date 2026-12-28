"""IP 배정: ESXi 주석에 적힌 것 + 패브릭 장비 관리 주소 + ARP 로 실제 응답하는 것을 빼고 풀에서 고른다."""
import ipaddress
import subprocess
import time


def mac_for(ip):
    """VMware 수동 MAC 범위(00:50:56:00-3F:..)에서 IP 끝 두 옥텟으로 정한다."""
    o = ipaddress.IPv4Address(ip).packed
    return f"00:50:56:3a:{o[2]:02x}:{o[3]:02x}"


def arp_alive(ips, wait=2.0):
    """같은 L2 에 있을 때만 의미 있음. ping 이 막혀도 ARP 응답은 남는다."""
    ips = list(ips)
    if not ips:
        return set()
    procs = [subprocess.Popen(["ping", "-c1", "-W1", ip], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
             for ip in ips]
    for p in procs:
        p.wait()
    time.sleep(wait)
    return parse_neigh(subprocess.run(["ip", "neigh"], capture_output=True, text=True).stdout, ips)


def parse_neigh(out, ips):
    """ip neigh 출력 → 응답하는 것으로 볼 IP.
    지운 labkit 노드는 MAC 이 mac_for(ip) 인 오래된 기록(STALE·DELAY·PROBE)이 몇 분 남는다 → 그건 빈 자리로 본다.
    (살아 있는 노드는 ESXi 주석으로 이미 빠진다.) 그 밖의 MAC 은 확인 중이어도 쓰는 중으로 본다."""
    alive = set()
    for line in out.splitlines():
        f = line.split()
        if not f or f[0] not in ips or "lladdr" not in f or any(s in f for s in ("FAILED", "INCOMPLETE")):
            continue
        mac = f[f.index("lladdr") + 1].lower()
        if mac == mac_for(f[0]) and f[-1] in ("STALE", "DELAY", "PROBE"):
            continue
        alive.add(f[0])
    return alive


def used_by_nodes(nodes):
    return {n["labkit"].get("ip") for n in nodes if n.get("labkit")} - {None}


def used_by_fabrics():
    """포털에 저장된 패브릭 장비의 관리 주소 (labkit 노드와 같은 풀을 쓴다)"""
    try:
        from .fabric import store
        return store.used_mgmt_ips()
    except Exception:          # 패브릭 저장소가 없는 환경(부트스트랩 CLI)
        return set()


def pick(pool, nodes, want=None, check_arp=True, net=None, taken=None):
    """net 을 주면 풀 밖이라도 그 대역 안의 want 를 허용 (컨트롤러 자리처럼). taken = 더 뺄 주소"""
    taken = used_by_nodes(nodes) | used_by_fabrics() | set(taken or ())
    if want:
        inside = net is not None and ipaddress.IPv4Address(want) in net
        if want not in pool and not inside:
            raise ValueError(f"{want} 은 풀 밖")
        if want in taken:
            raise ValueError(f"{want} 은 이미 labkit 노드가 씀")
        if check_arp and want in arp_alive([want]):
            raise ValueError(f"{want} 에 ARP 응답이 있음 (다른 장비가 쓰는 중)")
        return want
    free = [ip for ip in pool if ip not in taken]
    for i in range(0, len(free), 16):           # 16개씩 ARP 로 확인
        chunk = free[i:i + 16]
        alive = arp_alive(chunk) if check_arp else set()
        for ip in chunk:
            if ip not in alive:
                return ip
    raise ValueError("풀에 남은 IP 가 없음")

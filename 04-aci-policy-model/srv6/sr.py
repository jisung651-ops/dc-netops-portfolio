#!/usr/bin/env python
"""8-14 SRv6 L3VPN 미니 코어 — 서버 A(10.99.34.112) netns + FRR 10.7 + 커널 7.0.

          sr-p1 (fc00:0:11::/48)
   metric 10 /     \\ metric 10
  sr-pe1            sr-pe2        PE: VRF vrf-t (테넌트), BGP IPv4 VPN + SRv6 SID(End.DT4)
   metric 100\\     / metric 100   언더레이: IS-IS IPv6 + SRv6 locator 광고
          sr-p2 (fc00:0:12::/48)
   |                  |
  sr-ce1 10.20.1.10  sr-ce2 10.20.2.10

VXLAN EVPN 과 비교: 오버레이·언더레이가 IPv6 한 가지. UDP·VXLAN 헤더 없음. 세그먼트 목록으로 경로 지정(TE).
사용: python srv6/sr.py up | status | compare | te | down       (맥에서 실행)
결과: ../out/srv6.md
"""
import base64
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "evpn_mh"))
from mh import run  # noqa: E402  서버 A 에서 root 로 bash

NODES = {  # 이름: (lo IPv6, router-id, ISIS NET 끝, locator)
    "pe1": ("fd00::1", "10.255.20.1", "0001", "fc00:0:1::/48"),
    "pe2": ("fd00::2", "10.255.20.2", "0002", "fc00:0:2::/48"),
    "p1": ("fd00::11", "10.255.20.11", "0011", "fc00:0:11::/48"),
    "p2": ("fd00::12", "10.255.20.12", "0012", "fc00:0:12::/48"),
}
# (a, a쪽 이름, b, b쪽 이름, /64 접두, metric)
LINKS = [("pe1", "e1", "p1", "e1", "fd01:1", 10), ("p1", "e2", "pe2", "e1", "fd01:2", 10),
         ("pe1", "e2", "p2", "e1", "fd01:3", 100), ("p2", "e2", "pe2", "e2", "fd01:4", 100)]
CE = {"pe1": ("ce1", "10.20.1.1/24", "10.20.1.10"), "pe2": ("ce2", "10.20.2.1/24", "10.20.2.10")}
ALL = ["sr-pe1", "sr-pe2", "sr-p1", "sr-p2", "sr-ce1", "sr-ce2"]


def frr_conf(n):
    lo, rid, net, loc = NODES[n]
    ifs = [(ai if a == n else bi, m) for a, ai, b, bi, _, m in LINKS if n in (a, b)]
    s = [f"frr defaults datacenter", f"hostname sr-{n}", "service integrated-vtysh-config", "!"]
    if n.startswith("pe"):
        s += ["vrf vrf-t", "exit-vrf", "!"]
    s += ["interface lo", " ipv6 router isis CORE", " isis passive", "exit"]
    for ifn, m in ifs:
        s += [f"interface {ifn}", " ipv6 router isis CORE", " isis network point-to-point", f" isis metric {m}", "exit"]
    s += ["!", "router isis CORE", " is-type level-2-only", f" net 49.0001.0000.0000.{net}.00",
          " segment-routing srv6", "  locator MAIN", " exit", "exit", "!",
          "segment-routing", " srv6", "  locators", "   locator MAIN", f"    prefix {loc} block-len 32 node-len 16 func-bits 16",
          "   exit", "  exit", " exit", "exit", "!"]
    if n.startswith("pe"):
        peer = NODES["pe2" if n == "pe1" else "pe1"][0]
        s += ["router bgp 65100", f" bgp router-id {rid}", " no bgp default ipv4-unicast",
              f" neighbor {peer} remote-as 65100", f" neighbor {peer} update-source lo",
              f" neighbor {peer} capability extended-nexthop",
              " address-family ipv4 vpn", f"  neighbor {peer} activate", " exit-address-family",
              " segment-routing srv6", "  locator MAIN", " exit", "exit", "!",
              "router bgp 65100 vrf vrf-t", f" bgp router-id {rid}", " address-family ipv4 unicast",
              "  redistribute connected", "  sid vpn export auto", "  rd vpn export 65100:1", "  rt vpn both 65100:1",
              "  export vpn", "  import vpn", " exit-address-family", "exit"]
    return "\n".join(s) + "\n"


def start_frr(n):
    b = base64.b64encode(frr_conf(n).encode()).decode()
    d = f"sr{n}"
    return f"""
mkdir -p /etc/frr/{d} /var/run/frr/{d}; chown -R frr:frr /etc/frr/{d} /var/run/frr/{d}
echo {b} | base64 -d > /etc/frr/{d}/frr.conf
echo 'service integrated-vtysh-config' > /etc/frr/{d}/vtysh.conf; chown frr:frr /etc/frr/{d}/*
for x in mgmtd zebra isisd bgpd staticd; do ip netns exec sr-{n} /usr/lib/frr/$x -d -N {d} -A 127.0.0.1 $( [ $x = zebra ] && echo "-r" ) </dev/null >/dev/null 2>&1; sleep 0.3; done
sleep 1; timeout 40 ip netns exec sr-{n} vtysh -N {d} -b >/dev/null 2>&1 || echo "vtysh -b {n} 실패"
"""


def down_script():
    return """
for n in pe1 pe2 p1 p2; do pkill -f "/usr/lib/frr/.* -N sr$n " 2>/dev/null; done; sleep 1
for ns in """ + " ".join(ALL) + """; do ip netns del $ns 2>/dev/null; done
for n in pe1 pe2 p1 p2; do rm -rf /etc/frr/sr$n /var/run/frr/sr$n; done
ip netns list | grep -c '^sr-'; pgrep -fc "/usr/lib/frr/.* -N sr(pe|p)[12] " || true
"""


def up_script():
    s = [down_script(), "set -e", f"for ns in {' '.join(ALL)}; do ip netns add $ns; ip -n $ns link set lo up; done"]
    for i, (a, ai, b, bi, pfx, _) in enumerate(LINKS):
        s += [f"ip link add s8a{i} type veth peer name s8b{i}",
              f"ip link set s8a{i} netns sr-{a}; ip -n sr-{a} link set s8a{i} name {ai}",
              f"ip link set s8b{i} netns sr-{b}; ip -n sr-{b} link set s8b{i} name {bi}",
              f"ip -n sr-{a} -6 addr add {pfx}::1/64 dev {ai} nodad; ip -n sr-{a} link set {ai} up",
              f"ip -n sr-{b} -6 addr add {pfx}::2/64 dev {bi} nodad; ip -n sr-{b} link set {bi} up"]
    for n, (lo, *_r) in NODES.items():
        x = f"ip netns exec sr-{n} sysctl -qw"
        s += [f"ip -n sr-{n} -6 addr add {lo}/128 dev lo",
              f"{x} net.ipv6.conf.all.forwarding=1 net.ipv6.conf.all.seg6_enabled=1 net.ipv6.conf.default.seg6_enabled=1",
              f"ip netns exec sr-{n} sh -c 'for i in /proc/sys/net/ipv6/conf/*/seg6_enabled; do echo 1 > $i; done'"]
    for pe, (ce, gw, ip) in CE.items():
        s += [f"ip netns exec sr-{pe} sysctl -qw net.ipv4.ip_forward=1 net.vrf.strict_mode=1",
              f"ip -n sr-{pe} link add vrf-t type vrf table 1001; ip -n sr-{pe} link set vrf-t up",
              f"ip link add s8c{pe} type veth peer name s8d{pe}",
              f"ip link set s8c{pe} netns sr-{pe}; ip -n sr-{pe} link set s8c{pe} name {ce}",
              f"ip link set s8d{pe} netns sr-{ce}; ip -n sr-{ce} link set s8d{pe} name e0",
              f"ip -n sr-{pe} link set {ce} master vrf-t; ip -n sr-{pe} addr add {gw} dev {ce}; ip -n sr-{pe} link set {ce} up",
              f"ip -n sr-{ce} addr add {ip}/24 dev e0; ip -n sr-{ce} link set e0 up; ip -n sr-{ce} route add default via {gw.split('/')[0]}"]
    # End.DT4 로 풀린 IPv4 는 vrf-t 로 들어오는데 역경로(seg6 encap)의 출구는 VRF 밖 언더레이(e1) → rp_filter 가 버림 (실측)
    s += [f"ip netns exec sr-{pe} sh -c 'for i in /proc/sys/net/ipv4/conf/*/rp_filter; do echo 0 > $i; done'" for pe in CE]
    s.append("set +e")
    for n in NODES:
        s.append(start_frr(n))
    s.append("echo UP_DONE")
    return "\n".join(s)


def vty(n, c):
    return f"ip netns exec sr-{n} vtysh -N sr{n} -c '{c}'"


def status_script():
    return "\n".join([
        "echo '### pe1 IS-IS 이웃'", vty("pe1", "show isis neighbor"),
        "echo '### pe1 SRv6 locator'", vty("pe1", "show segment-routing srv6 locator"),
        "echo '### pe1 IPv6 경로 (locator)'", "ip -n sr-pe1 -6 route | grep fc00",
        "echo '### pe1 BGP VPN'", vty("pe1", "show bgp ipv4 vpn summary"),
        vty("pe1", "show bgp ipv4 vpn"),
        "echo '### pe1 VRF 커널 경로 (encap seg6)'", "ip -n sr-pe1 route show vrf vrf-t",
        "echo '### pe2 SID (End.DT4)'", "ip -n sr-pe2 -6 route | grep -i seg6local",
        "echo '### ce1 → ce2'", "ip netns exec sr-ce1 ping -c3 -W1 10.20.2.10 | tail -2",
    ])


def compare_script():
    """P 링크에서 실제 패킷 헤더: SRv6 은 IPv6(목적지 = 상대 PE 의 SID) + 안쪽 IPv4. UDP·VXLAN 없음"""
    return "\n".join([
        "ip netns exec sr-p1 timeout 4 tcpdump -lnvei e2 -c 2 ip6 > /tmp/sr_cap 2>&1 &",
        "sleep 1; ip netns exec sr-ce1 ping -c2 -s 100 -W1 10.20.2.10 >/dev/null; sleep 3",
        "echo '### p1→pe2 링크 패킷 (ce1→ce2 ping 100바이트)'; grep -v 'listening\\|verbose' /tmp/sr_cap | head -8",
        "echo '### p1 이 아는 것 (VPN 경로 없음, IPv6 locator 만)'", "ip -n sr-p1 route show table all 2>/dev/null | grep -c 10.20 || true",
        "ip -n sr-p1 -6 route | grep fc00",
    ])


def te_script(apply=True):
    """세그먼트 목록으로 경로 지정: ce1→ce2(호스트 /32) 를 IGP 최단(p1) 대신 p2 를 거치게.
    p2 에 End SID, pe1 VRF 에 encap seg6 segs <p2 End>,<pe2 DT4>"""
    s = ["P2END=fc00:0:12:e::",
         "ip -n sr-p2 -6 route replace $P2END/128 encap seg6local action End dev e1",
         "DT4=$(ip -n sr-pe2 -6 route | awk '/seg6local action End.DT4/{print $1; exit}'); echo \"pe2 End.DT4 SID = $DT4\"",
         "ip netns exec sr-p1 timeout 6 tcpdump -lni e2 -c 3 ip6 > /tmp/sr_p1 2>&1 &",
         "ip netns exec sr-p2 timeout 6 tcpdump -lnvi e2 -c 3 ip6 > /tmp/sr_p2 2>&1 &",
         "sleep 1"]
    if apply:
        s += ["ip -n sr-pe1 route replace 10.20.2.10/32 vrf vrf-t encap seg6 mode encap segs $P2END,${DT4%/*} dev e2",
              "echo '### pe1 TE 경로'; ip -n sr-pe1 route show vrf vrf-t 10.20.2.10"]
    s += ["ip netns exec sr-ce1 ping -c3 -W1 10.20.2.10 | grep -E 'transmitted|ttl' | tail -2", "sleep 4",
          "echo '### p1 (IGP 최단) 에서 본 패킷 수'; grep -c 'IP6' /tmp/sr_p1 || true",
          "echo '### p2 에서 본 패킷'; grep -v 'listening\\|verbose' /tmp/sr_p2 | head -6"]
    if apply:
        s += ["ip -n sr-pe1 route del 10.20.2.10/32 vrf vrf-t", "ip -n sr-p2 -6 route del $P2END/128"]
    return "\n".join(s)


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "status"
    if act == "up":
        run(up_script())
        time.sleep(30)
        run(status_script())
    elif act == "status":
        run(status_script())
    elif act == "compare":
        run(compare_script())
    elif act == "te":
        print("===== 기본 (IGP 최단 = p1) =====")
        run(te_script(False))
        print("===== TE: p2 경유 세그먼트 목록 =====")
        run(te_script(True))
    elif act == "down":
        run(down_script())


if __name__ == "__main__":
    main()

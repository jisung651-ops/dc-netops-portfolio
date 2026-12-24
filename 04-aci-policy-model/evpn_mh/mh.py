#!/usr/bin/env python
"""8-11 EVPN 멀티호밍(ESI) 리눅스 미니 패브릭 — 서버 A(10.99.34.112) netns + FRR 10.7 + 커널 6.8.

     mh-s1 (스파인, iBGP EVPN RR, OSPF)
     /    |     \\
  mh-l1 mh-l2  mh-l3      리프: VXLAN L2VNI 10100(web) · 10200(db), 대칭 IRB L3VNI 50900, Anycast GW
    \\    /        |
    mh-h1 (bond)  mh-h2   h1 = l1·l2 에 LACP 이중 연결 = ES 1 (ESI 타입 3, es-sys-mac 44:38:39:ff:00:01)

사용: python evpn_mh/mh.py up | status | shim | failover | acl | down       (맥에서 실행, ssh + sudo)
결과: ../out/evpn_mh.md
ACL 은 lab8 계산기(compile.leaf_rules)를 그대로 써서 리프 iptables mangle PREROUTING -i SVI(들어오는 방향, 상태 없음)로 넣는다.
(VRF 에 묶인 SVI 는 FORWARD 에서 -i 가 vrf-t 로 보여 안 걸림 — 실측)
"""
import base64
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))

HOST = "10.99.34.112"
PW = "CHANGE_ME"
LO = {"s1": "10.250.255.254", "l1": "10.250.255.1", "l2": "10.250.255.2", "l3": "10.250.255.3"}
UPLINK = {"l1": ("10.250.0.0", "10.250.0.1"), "l2": ("10.250.0.2", "10.250.0.3"), "l3": ("10.250.0.4", "10.250.0.5")}
ESMAC = "44:38:39:ff:00:01"
GWMAC = "00:00:22:22:33:33"
H1, H2 = "10.10.100.11", "10.10.200.12"
FW, FWMAC = "10.10.250.10", "02:00:00:fa:00:10"
# 8-24: 패치한 zebra 로 띄우기 (python evpn_mh/mh.py up --patched-zebra)
ZEBRA = "env LD_LIBRARY_PATH=/root/l8frr /root/l8frr/zebra" if "--patched-zebra" in sys.argv else "/usr/lib/frr/zebra"


def run(script, quiet=False):
    """서버 A 에서 root 로 bash 스크립트"""
    b = base64.b64encode(script.encode()).decode()
    cmd = ["sshpass", "-e", "ssh", "-o", "StrictHostKeyChecking=no", "-o", "LogLevel=ERROR", f"ubuntu@{HOST}",
           f"F=$(mktemp /tmp/l8mh.XXXXXX.sh) && echo {b} | base64 -d > $F && echo '{PW}' | sudo -S -p '' bash $F; rm -f $F"]   # 실행마다 다른 파일 (동시 실행 시 덮어쓰기 방지)
    r = subprocess.run(cmd, env=dict(os.environ, SSHPASS=PW), capture_output=True, text=True, timeout=900)
    out = r.stdout + r.stderr
    if not quiet:
        print(out.rstrip())
    return out


def frr_leaf(n):
    lo = LO[n]
    es = ""
    if n in ("l1", "l2"):
        es = f"""interface hb1
 evpn mh es-id 1
 evpn mh es-sys-mac {ESMAC}
exit
"""
    return f"""frr defaults datacenter
hostname mh-{n}
log syslog informational
service integrated-vtysh-config
!
vrf vrf-t
 vni 50900
exit-vrf
!
interface lo
 ip ospf area 0
exit
interface e1
 ip ospf network point-to-point
 ip ospf area 0
 evpn mh uplink
exit
{es}!
router ospf
 ospf router-id {lo}
exit
!
router bgp 65000
 bgp router-id {lo}
 no bgp default ipv4-unicast
 neighbor {LO['s1']} remote-as 65000
 neighbor {LO['s1']} update-source lo
 address-family l2vpn evpn
  neighbor {LO['s1']} activate
  advertise-all-vni
 exit-address-family
exit
!
router bgp 65000 vrf vrf-t
 bgp router-id {lo}
 address-family ipv4 unicast
  redistribute connected
 exit-address-family
 address-family l2vpn evpn
  advertise ipv4 unicast
 exit-address-family
exit
"""


def frr_spine():
    return f"""frr defaults datacenter
hostname mh-s1
service integrated-vtysh-config
!
interface lo
 ip ospf area 0
exit
interface e1
 ip ospf network point-to-point
 ip ospf area 0
exit
interface e2
 ip ospf network point-to-point
 ip ospf area 0
exit
interface e3
 ip ospf network point-to-point
 ip ospf area 0
exit
router ospf
 ospf router-id {LO['s1']}
exit
router bgp 65000
 bgp router-id {LO['s1']}
 bgp cluster-id {LO['s1']}
 no bgp default ipv4-unicast
 neighbor LEAF peer-group
 neighbor LEAF remote-as 65000
 neighbor LEAF update-source lo
 bgp listen range 10.250.255.0/24 peer-group LEAF
 address-family l2vpn evpn
  neighbor LEAF activate
  neighbor LEAF route-reflector-client
 exit-address-family
exit
"""


def _start_frr(n, conf):
    b = base64.b64encode(conf.encode()).decode()
    return f"""
mkdir -p /etc/frr/{n} /var/run/frr/{n}; chown -R frr:frr /etc/frr/{n} /var/run/frr/{n}
echo {b} | base64 -d > /etc/frr/{n}/frr.conf
echo 'service integrated-vtysh-config' > /etc/frr/{n}/vtysh.conf
chown frr:frr /etc/frr/{n}/*
for d in mgmtd zebra ospfd bgpd staticd; do B=/usr/lib/frr/$d; [ $d = zebra ] && B="{ZEBRA}"; [ -x /usr/lib/frr/$d ] && ip netns exec mh-{n} $B -d -N {n} -A 127.0.0.1 $( [ $d = zebra ] && echo "-r" ) </dev/null >/dev/null 2>&1; sleep 0.3; done
sleep 1
timeout 40 ip netns exec mh-{n} vtysh -N {n} -b >/dev/null 2>&1 || echo "vtysh -b {n} 실패"
"""


def down_script():
    return """
for n in s1 l1 l2 l3; do pkill -f "(/usr/lib/frr/|/root/l8frr/zebra).* -N $n " 2>/dev/null; pkill -f "vtysh -N $n " 2>/dev/null; done
sleep 1
for ns in mh-s1 mh-l1 mh-l2 mh-l3 mh-h1 mh-h2 mh-fw; do ip netns del $ns 2>/dev/null; done
rm -rf /etc/frr/s1 /etc/frr/l1 /etc/frr/l2 /etc/frr/l3 /var/run/frr/s1 /var/run/frr/l1 /var/run/frr/l2 /var/run/frr/l3
ip netns list | grep -c mh- ; pgrep -fc "(/usr/lib/frr/|/root/l8frr/zebra).* -N (s1|l1|l2|l3) " || true
"""


def up_script():
    s = [down_script(), "set -e", "for ns in mh-s1 mh-l1 mh-l2 mh-l3 mh-h1 mh-h2 mh-fw; do ip netns add $ns; ip -n $ns link set lo up; done"]
    # 링크: veth 만들고 각 netns 로 옮긴 뒤 이름 바꿈
    links = [("s1", "e1", "l1", "e1"), ("s1", "e2", "l2", "e1"), ("s1", "e3", "l3", "e1"),
             ("l1", "h1", "h1", "e0"), ("l2", "h1", "h1", "e1"), ("l3", "h2", "h2", "e0"), ("l3", "fw", "fw", "e0")]
    for i, (a, ai, b, bi) in enumerate(links):
        s += [f"ip link add l8a{i} type veth peer name l8b{i}",
              f"ip link set l8a{i} netns mh-{a}; ip -n mh-{a} link set l8a{i} name {ai}",
              f"ip link set l8b{i} netns mh-{b}; ip -n mh-{b} link set l8b{i} name {bi}"]
    # 스파인
    s += [f"ip -n mh-s1 addr add {LO['s1']}/32 dev lo"]
    for i, n in enumerate(("l1", "l2", "l3"), 1):
        sp, lf = UPLINK[n]
        s += [f"ip -n mh-s1 addr add {sp}/31 dev e{i}", f"ip -n mh-s1 link set e{i} up"]
    s.append("ip netns exec mh-s1 sysctl -qw net.ipv4.ip_forward=1")
    # 리프
    for n in ("l1", "l2", "l3"):
        ns = f"ip -n mh-{n}"
        lo = LO[n]
        s += [f"ip netns exec mh-{n} sysctl -qw net.ipv4.ip_forward=1",
              f"{ns} addr add {lo}/32 dev lo", f"{ns} addr add {UPLINK[n][1]}/31 dev e1", f"{ns} link set e1 up",
              f"{ns} link add vrf-t type vrf table 1001", f"{ns} link set vrf-t up"]
        for vni, br, gw in ((10100, "br100", "10.10.100.1/24"), (10200, "br200", "10.10.200.1/24"), (10250, "br250", "10.10.250.1/24"),
                           (50900, "br5000", None)):
            s += [f"{ns} link add {br} type bridge", f"{ns} link set {br} addrgenmode none",
                  f"{ns} link add vx{vni} type vxlan id {vni} local {lo} dstport 4789 nolearning",
                  f"{ns} link set vx{vni} master {br} addrgenmode none",
                  f"ip netns exec mh-{n} bridge link set dev vx{vni} neigh_suppress on learning off",
                  f"{ns} link set {br} master vrf-t"]
            if gw:
                s += [f"{ns} link set {br} address {GWMAC}", f"{ns} addr add {gw} dev {br}"]
            s += [f"{ns} link set vx{vni} up", f"{ns} link set {br} up"]
        if n in ("l1", "l2"):
            s += [f"{ns} link add hb1 type bond mode 802.3ad lacp_rate fast miimon 100 ad_actor_system {ESMAC}",
                  f"{ns} link set h1 down", f"{ns} link set h1 master hb1", f"{ns} link set hb1 master br100",
                  f"{ns} link set h1 up", f"{ns} link set hb1 up"]
        else:
            s += [f"{ns} link set h2 master br200", f"{ns} link set h2 up", f"{ns} link set fw master br250", f"{ns} link set fw up"]
    # 호스트
    s += ["ip -n mh-h1 link add bond0 type bond mode 802.3ad lacp_rate fast miimon 100",
          "ip -n mh-h1 link set e0 down; ip -n mh-h1 link set e0 master bond0",
          "ip -n mh-h1 link set e1 down; ip -n mh-h1 link set e1 master bond0",
          "ip -n mh-h1 link set e0 up; ip -n mh-h1 link set e1 up; ip -n mh-h1 link set bond0 up",
          f"ip -n mh-h1 addr add {H1}/24 dev bond0; ip -n mh-h1 route add default via 10.10.100.1",
          f"ip -n mh-h2 addr add {H2}/24 dev e0; ip -n mh-h2 link set e0 up; ip -n mh-h2 route add default via 10.10.200.1",
          f"ip -n mh-fw link set e0 address {FWMAC}; ip -n mh-fw addr add {FW}/24 dev e0; ip -n mh-fw link set e0 up",
          "ip -n mh-fw route add default via 10.10.250.1; ip netns exec mh-fw sysctl -qw net.ipv4.ip_forward=1"]
    s.append("set +e")
    s.append(_start_frr("s1", frr_spine()))
    for n in ("l1", "l2", "l3"):
        s.append(_start_frr(n, frr_leaf(n)))
    s.append("echo UP_DONE")
    return "\n".join(s)


def vty(n, cmd):
    return f"ip netns exec mh-{n} vtysh -N {n} -c '{cmd}'"


def status_script():
    return "\n".join([
        "echo '### s1 BGP EVPN'", vty("s1", "show bgp l2vpn evpn summary"),
        "echo '### l1 ES'", vty("l1", "show evpn es detail"),
        "echo '### l2 ES'", vty("l2", "show evpn es"),
        "echo '### l3 type-1/4'", vty("l3", "show bgp l2vpn evpn route type es"),
        vty("l3", "show bgp l2vpn evpn route type ead"),
        "echo '### h1 bond'", "ip netns exec mh-h1 cat /proc/net/bonding/bond0 | grep -E 'Aggregator ID|MII Status|Partner Mac|Slave Interface'",
        "echo '### h2 → h1 ping'", f"ip netns exec mh-h2 ping -c3 -W1 {H1} | tail -2",
        "echo '### l3 가 보는 h1 MAC'", vty("l3", "show evpn mac vni 10100"),
    ])


SHIM = r"""
for n in l1 l2; do
ip netns exec mh-$n vtysh -N $n -c 'show evpn arp-cache vni 10100 json' | python3 -c '
import json,sys,subprocess
n=sys.argv[1]; d=json.load(sys.stdin)
for ip,v in d.items():
    if not isinstance(v,dict) or v.get("type")!="local": continue
    mac=v["mac"]
    subprocess.run(["ip","-n","mh-"+n,"neigh","replace",ip,"lladdr",mac,"dev","br100","nud","noarp"])
    subprocess.run(["ip","netns","exec","mh-"+n,"bridge","fdb","replace",mac,"dev","hb1","master","static"])
    print("SHIM", n, ip, mac)
' $n
done
"""


def sync_shim_script():
    """커널 6.8 이 FRR 의 MH 동기 neigh(확장 플래그)를 'reserved bit set' 으로 거부 → 같은 내용을 일반 항목으로 대신 넣음.
    ES 쪽 리프 둘 다에 h1 의 ARP(noarp)와 vlan 0 FDB(hb1)를 맞춘다. 커널이 지원하면 필요 없는 보정."""
    return SHIM


def failover_script(lf="l1"):
    return f"""
echo '### 끊기 전 l3 MAC'; {vty('l3', 'show evpn mac vni 10100')} | grep -i 'remote' | head -3
ip netns exec mh-h2 ping -i 0.05 -c 300 -W1 {H1} > /tmp/l8mh_ping.txt 2>&1 &
P=$!; sleep 4
ip -n mh-{lf} link set h1 down; echo "{lf}→h1 링크 끊음 $(date +%T.%N | cut -c1-12)"
sleep 3
echo '### 끊은 뒤 {lf} ES'; {vty(lf, 'show evpn es')}
echo '### 끊은 뒤 l3 ead(type-1) 경로 수'; {vty('l3', 'show bgp l2vpn evpn route type ead')} | grep -c '^ \\*'
wait $P; tail -2 /tmp/l8mh_ping.txt
ip -n mh-{lf} link set h1 up; sleep 4; echo '### 복구 후'; {vty(lf, 'show evpn es')}
ip netns exec mh-h2 ping -c3 -W1 {H1} | tail -1
"""


def acl_script(apply=True):
    import model as M
    import compile as C
    import render_host as RH
    m = M.Model(os.path.join(HERE, "policy", "aci_mh.yml"))
    parts = []
    for n, net, br, epg in (("l1", "MH-WEB", "br100", "web"), ("l2", "MH-WEB", "br100", "web"), ("l3", "MH-DB", "br200", "db"),
                            ("l1", "MH-DB", "br200", "db"), ("l2", "MH-DB", "br200", "db"), ("l3", "MH-WEB", "br100", "web")):
        rules = C.leaf_rules(m, "TN-MH", epg, net)
        txt = RH.iptables_stateless(rules, f"EPG-{net}", br, table="mangle")
        b = base64.b64encode(txt.encode()).decode()
        parts.append(f"echo {b} | base64 -d | ip netns exec mh-{n} iptables-restore --noflush" if apply else "")
    head = "for n in l1 l2 l3; do ip netns exec mh-$n iptables -F FORWARD; ip netns exec mh-$n iptables -t mangle -F PREROUTING; for t in filter mangle; do for c in EPG-MH-WEB EPG-MH-DB; do ip netns exec mh-$n iptables -t $t -F $c 2>/dev/null; ip netns exec mh-$n iptables -t $t -X $c 2>/dev/null; done; done; done"
    return head + "\n" + "\n".join(parts)


PROBE = """
ip netns exec {dst} sh -c 'python3 -c "
import socket,threading
def s(p):
  x=socket.socket(); x.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); x.bind((\\"0.0.0.0\\",p)); x.listen(5)
  while True:
    c,_=x.accept(); c.close()
for p in (3306,8080,80): threading.Thread(target=s,args=(p,),daemon=True).start()
threading.Event().wait()" >/dev/null 2>&1 </dev/null &' ; sleep 1
"""


def probes():
    tests = [("mh-h1", H2, "tcp", 3306, True), ("mh-h1", H2, "tcp", 8080, False), ("mh-h1", H2, "icmp", None, True),
             ("mh-h2", H1, "tcp", 80, False), ("mh-h2", H1, "icmp", None, False)]
    s = [PROBE.format(dst="mh-h2"), PROBE.format(dst="mh-h1")]
    for src, dst, proto, port, exp in tests:
        if proto == "icmp":
            c = f"ip netns exec {src} ping -c2 -W1 {dst} >/dev/null 2>&1 && R=통함 || R=막힘"
        else:
            c = (f"ip netns exec {src} python3 -c \"import socket; socket.create_connection(('{dst}',{port}),timeout=2).close()\" "
                 f">/dev/null 2>&1 && R=통함 || R=막힘")
        s.append(f"{c}; echo \"PROBE|{src}|{dst}|{proto}{'/' + str(port) if port else ''}|{'허용' if exp else '차단'}|$R\"")
    s.append("pkill -f 'for p in (3306,8080,80)' || true")
    return "\n".join(s)


# ---------------------------------------------------------------------
# 8-12 서비스 그래프 PBR 실제 집행 (vEOS·N9Kv 는 PBR 을 설정만 받고 안 돌림 → 리눅스 리프로 실증)
# ---------------------------------------------------------------------
FW_RULES = """
ip netns exec mh-fw sh -c '
sysctl -qw net.ipv4.conf.all.send_redirects=0 net.ipv4.conf.e0.send_redirects=0 net.ipv4.conf.all.rp_filter=0 net.ipv4.conf.e0.rp_filter=0
iptables -F FORWARD; iptables -P FORWARD DROP
iptables -A FORWARD -m conntrack --ctstate ESTABLISHED,RELATED -m comment --comment "응답(상태)" -j ACCEPT
iptables -A FORWARD -s 10.10.100.0/24 -d 10.10.200.0/24 -p tcp --dport 3306 -m conntrack --ctstate NEW -m comment --comment "web→db 3306 새 연결" -j ACCEPT
iptables -A FORWARD -s 10.10.100.0/24 -d 10.10.200.0/24 -p icmp --icmp-type echo-request -m comment --comment "web→db ping" -j ACCEPT
iptables -A FORWARD -m comment --comment "그 밖 = 차단" -j DROP
conntrack -F 2>/dev/null; true'
"""


def pbr_script(apply=True):
    import model as M
    import render_switch as RS
    import render_host as RH
    m = M.Model(os.path.join(HERE, "policy", "aci_mh.yml"))
    sg = m.pol["TN-MH"]["service_graphs"][0]
    c, fwd, rev = RS.sg_rules(m, "TN-MH", sg)
    head = ("for n in l1 l2 l3; do for c in PBR-MH-WEB PBR-MH-DB; do "
            "ip netns exec mh-$n iptables -t mangle -D PREROUTING -i br100 -j $c 2>/dev/null; "
            "ip netns exec mh-$n iptables -t mangle -D PREROUTING -i br200 -j $c 2>/dev/null; "
            "ip netns exec mh-$n iptables -t mangle -F $c 2>/dev/null; ip netns exec mh-$n iptables -t mangle -X $c 2>/dev/null; done; "
            "while ip -n mh-$n rule del fwmark 0x64 2>/dev/null; do :; done; ip -n mh-$n route flush table 1100 2>/dev/null; "
            "ip netns exec mh-$n sysctl -qw net.ipv4.conf.all.rp_filter=0 net.ipv4.conf.br250.rp_filter=0; done")
    if not apply:
        return head
    parts = [head]
    for n in ("l1", "l2", "l3"):
        for chain, br, rules in (("PBR-MH-WEB", "br100", fwd), ("PBR-MH-DB", "br200", rev)):
            ipt, route = RH.pbr_linux(rules, chain, br, "0x64", 1100, sg["node"]["ip"], "br250")
            b = base64.b64encode(ipt.encode()).decode()
            parts.append(f"echo {b} | base64 -d | ip netns exec mh-{n} iptables-restore --noflush")
            parts += [x.replace("ip rule", f"ip -n mh-{n} rule").replace("ip route", f"ip -n mh-{n} route") for x in route]
    return "\n".join(parts)


def fw_counters(tag):
    return (f"echo '### 방화벽 카운터 ({tag})'; ip netns exec mh-fw iptables -L FORWARD -v -n -x | "
            "awk 'NR>2{c=\"\"; for(i=10;i<=NF;i++) c=c\" \"$i; print \"  \"$1\" pkts |\"c}'")


def pbr_test():
    tcp = lambda port: (f"ip netns exec mh-h1 python3 -c \"import socket; socket.create_connection(('{H2}',{port}),timeout=2).close()\" "
                        f">/dev/null 2>&1 && echo '  h1→h2 tcp/{port}: 통함' || echo '  h1→h2 tcp/{port}: 막힘'")
    ttl = f"ip netns exec mh-h1 ping -c3 -W1 {H2} | grep -o 'ttl=[0-9]*' | sort | uniq -c"
    return "\n".join([
        "ip netns exec mh-fw ping -c2 -W1 10.10.250.1 >/dev/null; ip netns exec mh-h2 ping -c1 -W1 10.10.200.1 >/dev/null; sleep 3",
        PROBE.format(dst="mh-h2"),
        pbr_script(False), FW_RULES,
        "echo '### PBR 없이: h1→h2 ping TTL'", ttl, tcp(3306), fw_counters("PBR 없이"),
        pbr_script(True),
        "echo '### 경로 확인 (l1, 계약 트래픽 표시 0x64)'",
        "ip -n mh-l1 rule show pref 900; ip -n mh-l1 route show table 1100",
        f"ip -n mh-l1 route get {LO['l3']} mark 0x64 2>&1 | head -1",
        f"ip -n mh-l1 route get {H2} from {H1} iif br100 mark 0x64 2>&1 | head -1",
        f"ip -n mh-l1 route get {H2} from {H1} iif br100 2>&1 | head -1",
        "echo '### PBR 적용: h1→h2 ping TTL'", ttl, tcp(3306), tcp(8080), fw_counters("PBR 적용"),
        "echo '### 방화벽 conntrack (3306)'; ip netns exec mh-fw conntrack -L -p tcp 2>/dev/null | grep 3306 | head -3",
        "echo '### 방화벽이 3306 을 막으면'",
        "ip netns exec mh-fw iptables -I FORWARD 1 -p tcp --dport 3306 -m comment --comment '시험: 3306 막음' -j DROP",
        tcp(3306), f"ip netns exec mh-h1 ping -c2 -W1 {H2} >/dev/null && echo '  h1→h2 ping: 통함' || echo '  h1→h2 ping: 막힘'",
        "ip netns exec mh-fw iptables -D FORWARD 1", tcp(3306),
        "echo '### 리프 PBR 카운터 (l1·l2 = web SVI 가는 길, l3 = db SVI 오는 길)'",
        "for n in l1 l2 l3; do for c in PBR-MH-WEB PBR-MH-DB; do ip netns exec mh-$n iptables -t mangle -L $c -v -n -x 2>/dev/null | "
        "awk -v n=$n -v c=$c 'NR>2{print \"  \"n\" \"c\" \"$1\" pkts \"$4\" \"$8\"→\"$9}'; done; done",
        "pkill -f 'for p in (3306,8080,80)' || true",
    ])


def sync_test_script(n=40):
    return "\n".join([
        acl_script(False), pbr_script(False),
        "ip netns exec mh-l3 sysctl -qw net.ipv4.fib_multipath_hash_policy=1",
        PROBE.format(dst="mh-h1"),
        "ip netns exec mh-h1 ping -c2 -W1 10.10.100.1 >/dev/null; sleep 2",
        "echo '### zebra 가 받은 커널 거부 (최근 10분)'; journalctl -t zebra --since '-10 min' --no-pager 2>/dev/null | grep -c 'reserved bit set'",
        "echo '### l1·l2 의 h1 neigh'; for x in l1 l2; do echo \"$x: $(ip -n mh-$x neigh show 10.10.100.11 dev br100)\"; done",
        "echo '### l2 의 h1 neigh 상세(확장 플래그)'; ip -n mh-l2 -d neigh show 10.10.100.11 dev br100",
        f"ip netns exec mh-h2 python3 -c \"\nimport socket\nok=0\nfor i in range({n}):\n  try:\n    s=socket.create_connection(('{H1}',80),timeout=1.5); s.close(); ok+=1\n  except Exception: pass\nprint('SYNC_TEST', ok, '/', {n})\n\"",
        "pkill -f 'for p in (3306,8080,80)' || true",
    ])


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "status"
    if act == "up":
        run(up_script())
        time.sleep(25)
        noshim = "--no-shim" in sys.argv          # 8-13: 커널 7.0 에서 보정 없이 되는지
        run("ip netns exec mh-h1 ping -c2 -W1 10.10.100.1 >/dev/null; sleep 3\n" + ("" if noshim else sync_shim_script()))
        run(status_script())
    elif act == "shim":
        run(sync_shim_script())
    elif act == "status":
        run(status_script())
    elif act == "failover":
        for lf in ("l1", "l2"):
            print(f"===== {lf} 쪽 링크 끊기 =====")
            run(failover_script(lf))
            run(sync_shim_script(), quiet=True)
    elif act == "acl":
        print(run("echo '### ACL 없이'\n" + acl_script(False) + "\n" + probes(), quiet=True))
        print(run("echo '### lab8 리프 ACL 적용'\n" + acl_script(True) + "\n" + probes() +
                  "\nfor n in l1 l3; do echo \"### $n PREROUTING 카운터\"; ip netns exec mh-$n iptables -t mangle -L PREROUTING -v -n -x | head -5; ip netns exec mh-$n iptables -t mangle -L EPG-MH-DB -v -n -x 2>/dev/null | head -12; done", quiet=True))
    elif act == "pbr":
        print(run(pbr_test(), quiet=True))
    elif act == "pbr-acl":
        print(run("echo '### lab8 리프 ACL + PBR 함께'\n" + acl_script(True) + "\n" + pbr_script(True) + "\n" + FW_RULES + "\n" + probes() +
                  "\n" + fw_counters("ACL+PBR"), quiet=True))
    elif act == "sync-test":          # 8-13·8-24: h2→h1 TCP 흐름 40개 (l3 L4 해시) — 보정 없이 동기 neigh 만으로 되나
        print(run(sync_test_script(), quiet=True))
    elif act == "down":
        run(down_script())


if __name__ == "__main__":
    main()

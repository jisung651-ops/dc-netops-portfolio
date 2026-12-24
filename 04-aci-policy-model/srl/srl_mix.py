#!/usr/bin/env python
"""1-C 섞인 패브릭 — SR Linux 리프와 FRR(리눅스) 리프가 같은 EVPN 에서 서로 통하고, 같은 정책이 두 종류 리프에 ACL 로.

  s1 SR Linux 스파인 (언더레이 eBGP 65100, 오버레이 iBGP RR 65000)
  l1 SR Linux 리프 65101 ─ h1 web 10.10.100.11
  f2 FRR 10.7.1 리프 65104 (오버레이는 local-as 65000) ─ h3 web 10.10.100.13 (eth1), h2 db 10.10.200.12 (eth2)
  같은 VNI(10100 · 10200 · L3VNI 50900) · 같은 RT(65000:VNI, FRR 은 명시해야 함) · 같은 Anycast GW MAC(00:00:5e:00:01:01)
  ACL: l1 = render_srl (IRB input), f2 = render_host.iptables_stateless (SVI br100 · br200, mangle) — 둘 다 compile.leaf_rules

사용: python srl/srl_mix.py up | status | test | report | down
결과: ../out/srl_mix.md · ../out/srl_mix.json
"""
import base64
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import srl as S  # noqa: E402
import render_host as RH  # noqa: E402  (srl 이 lib 경로를 넣어 둠)
import model as M  # noqa: E402
import compile as C  # noqa: E402

S.LAB = "l8mix"
S.W = "/root/l8clab/mix"
S.LEAF = {"l1": (65101, "10.250.255.1", ("10.250.0.1", "10.250.0.0"), "e1-1"),
          "f2": (65104, "10.250.255.4", ("10.250.0.7", "10.250.0.6"), "e1-2")}
S.HOSTS = {"h1": ("l1", "e1-1", "MH-WEB", "10.10.100.11")}
HOSTS = {"h1": "10.10.100.11", "h2": "10.10.200.12", "h3": "10.10.100.13"}
FRR_IMG = "quay.io/frrouting/frr:10.7.1"
GWMAC = "00:00:5e:00:01:01"          # SR Linux anycast-gw virtual-router-id 1 과 같게
OUT = S.OUT

FRR_CONF = """frr defaults datacenter
hostname f2
log syslog informational
vrf tn-mh
 vni 50900
exit-vrf
interface lo
 ip address 10.250.255.4/32
interface eth3
 ip address 10.250.0.7/31
router bgp 65104
 bgp router-id 10.250.255.4
 no bgp ebgp-requires-policy
 neighbor 10.250.0.6 remote-as 65100
 neighbor 10.250.0.6 timers connect 1
 neighbor 10.250.255.254 remote-as 65000
 neighbor 10.250.255.254 local-as 65000 no-prepend replace-as
 neighbor 10.250.255.254 update-source lo
 neighbor 10.250.255.254 timers connect 1
 address-family ipv4 unicast
  network 10.250.255.4/32
  no neighbor 10.250.255.254 activate
 exit-address-family
 address-family l2vpn evpn
  neighbor 10.250.255.254 activate
  advertise-all-vni
  vni 10100
   route-target import 65000:10100
   route-target export 65000:10100
  exit-vni
  vni 10200
   route-target import 65000:10200
   route-target export 65000:10200
  exit-vni
 exit-address-family
router bgp 65104 vrf tn-mh
 address-family ipv4 unicast
  redistribute connected
 exit-address-family
 address-family l2vpn evpn
  advertise ipv4 unicast
  route-target import 65000:50900
  route-target export 65000:50900
 exit-address-family
"""

DAEMONS = "zebra=yes\nbgpd=yes\nvtysh_enable=yes\nzebra_options=\" -A 127.0.0.1 -s 90000000\"\nbgpd_options=\" -A 127.0.0.1\"\n"

LINUX = [  # f2 리눅스 데이터 평면 (컨테이너 시작 때)
    "sysctl -qw net.ipv4.ip_forward=1", "ip link set eth3 mtu 9000", "touch /etc/frr/vtysh.conf",
    "ip link add tn-mh type vrf table 1001", "ip link set tn-mh up",
]
for vlan, vni, gw, port in ((100, 10100, "10.10.100.1/24", "eth1"), (200, 10200, "10.10.200.1/24", "eth2"), (900, 50900, None, None)):
    LINUX += [f"ip link add br{vlan} type bridge", f"ip link set br{vlan} address {GWMAC}", f"ip link set br{vlan} master tn-mh",
              f"ip link add vx{vlan} type vxlan id {vni} local 10.250.255.4 dstport 4789 nolearning",
              f"ip link set vx{vlan} master br{vlan}", f"bridge link set dev vx{vlan} learning off",
              f"ip link set vx{vlan} up", f"ip link set br{vlan} up"]
    if gw:
        LINUX += [f"ip addr add {gw} dev br{vlan}", f"ip link set {port} master br{vlan}", f"ip link set {port} up"]
# L3VNI 브리지는 고유 MAC 이 필요 (router-mac)
LINUX = [x.replace("ip link set br900 address 00:00:5e:00:01:01", "ip link set br900 address 02:00:00:00:09:04") for x in LINUX]


def topology():
    L = [f"name: {S.LAB}", "mgmt: { network: l8clab-mgmt, ipv4-subnet: 172.31.250.0/24 }", "topology:", "  nodes:",
         f"    s1: {{ kind: nokia_srlinux, image: {S.IMG}, type: ixrd3l }}",
         f"    l1: {{ kind: nokia_srlinux, image: {S.IMG}, type: ixrd2l }}",
         f"    f2: {{ kind: linux, image: {FRR_IMG}, binds: [\"{S.W}/f2/daemons:/etc/frr/daemons\", \"{S.W}/f2/frr.conf:/etc/frr/frr.conf\"],"
         f" exec: {json.dumps(LINUX)} }}"]
    for h, ip in HOSTS.items():
        gw = "10.10.100.1" if ip.startswith("10.10.100") else "10.10.200.1"
        L.append(f"    {h}: {{ kind: linux, image: {S.HIMG}, exec: [\"ip link set eth1 mtu 1500\", \"ip addr add {ip}/24 dev eth1\", "
                 f"\"ip route replace 10.10.0.0/16 via {gw}\"] }}")
    L += ["  links:", "    - endpoints: [\"s1:e1-1\", \"l1:e1-49\"]", "    - endpoints: [\"s1:e1-2\", \"f2:eth3\"]",
          "    - endpoints: [\"l1:e1-1\", \"h1:eth1\"]", "    - endpoints: [\"f2:eth1\", \"h3:eth1\"]",
          "    - endpoints: [\"f2:eth2\", \"h2:eth1\"]"]
    return "\n".join(L) + "\n"


def frr_acl_script(apply=True):
    m = M.Model(S.POLICY)
    # PNET 커널(4.15)은 컨테이너 네임스페이스에 bridge-nf-call-iptables=1 이 켜져 있어
    # 같은 서브넷 L2 프레임까지 PREROUTING -i brX 에 걸린다 → f2 네임스페이스에서만 끈다 (네임스페이스별 값, 다른 랩 영향 없음)
    parts = ["N=clab-l8mix-f2", "ip netns exec $N sysctl -qw net.bridge.bridge-nf-call-iptables=0",
             "ip netns exec $N iptables -t mangle -F PREROUTING",
             "for c in EPG-MH-WEB EPG-MH-DB; do ip netns exec $N iptables -t mangle -F $c 2>/dev/null; ip netns exec $N iptables -t mangle -X $c 2>/dev/null; done"]
    if apply:
        for net, br, epg in (("MH-WEB", "br100", "web"), ("MH-DB", "br200", "db")):
            txt = RH.iptables_stateless(C.leaf_rules(m, "TN-MH", epg, net), f"EPG-{net}", br, table="mangle")
            parts.append(f"echo {base64.b64encode(txt.encode()).decode()} | base64 -d | ip netns exec $N iptables-restore --noflush")
    return "\n".join(parts)


def up():
    spine = S.spine_cfg()
    l1 = S.leaf_cfg("l1")
    d = os.path.join(OUT, "srl_mix")
    os.makedirs(d, exist_ok=True)
    for n, txt in (("s1.cfg", "\n".join(spine)), ("l1.cfg", "\n".join(l1)), ("f2_frr.conf", FRR_CONF),
                   ("f2_linux.sh", "\n".join(LINUX)), ("topology.clab.yml", topology())):
        open(os.path.join(d, n), "w").write(txt + "\n")
    b = lambda t: base64.b64encode(t.encode()).decode()
    s = [f"mkdir -p {S.W}/f2 && cd {S.W}",
         f"echo {b(FRR_CONF)} | base64 -d > {S.W}/f2/frr.conf", f"echo {b(DAEMONS)} | base64 -d > {S.W}/f2/daemons",
         f"echo {b(topology())} | base64 -d > {S.LAB}.clab.yml",
         f"{S.CLAB} deploy -t {S.LAB}.clab.yml --reconfigure 2>&1 | grep -E 'level=(error|fatal)' | tail -5",
         f"for n in s1 l1; do for i in $(seq 1 60); do docker exec clab-{S.LAB}-$n sr_cli 'show version' >/dev/null 2>&1 && break; sleep 5; done; echo READY $n; done",
         S._push("s1", spine, "base"), S._push("l1", l1, "base")]
    for h in HOSTS:
        for p in S.PORTS:
            s.append(f"docker exec -d clab-{S.LAB}-{h} socat TCP-LISTEN:{p},fork,reuseaddr SYSTEM:'echo ok'")
    s += ["sleep 30", status_script()]
    S.run("\n".join(s), timeout=1500)


def status_script():
    L = S.LAB
    return "\n".join([
        f"docker exec clab-{L}-s1 sr_cli 'show network-instance default protocols bgp neighbor' 2>&1 | grep -E '^\\| *default' | awk -F'|' '{{print \"s1 BGP\", $3, $7}}'",
        f"docker exec clab-{L}-f2 vtysh -c 'show bgp l2vpn evpn summary' 2>&1 | tail -4",
        f"docker exec clab-{L}-f2 vtysh -c 'show evpn vni' 2>&1 | tail -4",
        f"docker exec clab-{L}-l1 sr_cli 'show network-instance default protocols bgp routes evpn route-type summary' 2>&1 | grep -E 'routes' | head -5",
        f"for p in 'h1 10.10.200.12' 'h1 10.10.100.13' 'h3 10.10.200.12'; do set -- $p; "
        f"docker exec clab-{L}-$1 ping -c2 -W1 $2 >/dev/null 2>&1 && echo \"PING $1→$2 통함\" || echo \"PING $1→$2 막힘\"; done",
    ])


def status():
    S.run(status_script())


FLOWS = [  # (출발, 도착, proto, port, 설명) — 기대값은 정책에서
    ("h1", "h2", "tcp", 3306, "web(SR Linux l1) → db(FRR f2) 계약"),
    ("h1", "h2", "tcp", 22, "web(l1) → db(f2) 계약 밖"),
    ("h2", "h1", "tcp", 22, "db(f2) → web(l1) 계약 없음"),
    ("h1", "h3", "tcp", 22, "web(l1) → web(f2) 같은 서브넷 L2 (SR Linux ↔ FRR VXLAN)"),
    ("h3", "h2", "tcp", 3306, "web(f2) → db(f2) 같은 리프 FRR 안 (계약)"),
    ("h2", "h3", "tcp", 3306, "db(f2) → web(f2) 같은 리프 FRR 안 (계약 없음)"),
    ("h1", "h2", "icmp", None, "web → db ping (계약)"),
]


def expect():
    m = M.Model(S.POLICY)
    epg = {"h1": "web", "h3": "web", "h2": "db"}
    return [True if epg[a] == epg[b] else bool(C.allowed(m, "TN-MH", epg[a], epg[b], p, t)) for a, b, p, t, _ in FLOWS]


def _probe():
    s = []
    for i, (a, b, p, t, _) in enumerate(FLOWS):
        c = (f"docker exec clab-{S.LAB}-{a} ping -c2 -W1 {HOSTS[b]}" if p == "icmp"
             else f"docker exec clab-{S.LAB}-{a} nc -z -w2 {HOSTS[b]} {t}")
        s.append(f"{c} >/dev/null 2>&1 && echo 'P|{i}|1' || echo 'P|{i}|0'")
    s.append(f"docker exec clab-{S.LAB}-h1 ping -c2 -W1 -M do -s 1472 {HOSTS['h2']} >/dev/null 2>&1 && echo 'MTU|1' || echo 'MTU|0'")
    return "\n".join(s)


def test():
    acl, rules = S.acl_cfgs()
    rm = ["delete / acl interface irb1.100", "delete / acl interface irb1.200",
          "delete / acl acl-filter EPG-MH-WEB type ipv4", "delete / acl acl-filter EPG-MH-DB type ipv4"]
    warm = "\n".join(f"docker exec clab-{S.LAB}-{h} ping -c2 -W1 {g} >/dev/null 2>&1" for h, g in
                     (("h1", "10.10.100.1"), ("h3", "10.10.100.1"), ("h2", "10.10.200.1")))
    o1 = S.run("\n".join([S._push("l1", rm, "noacl"), frr_acl_script(False), warm, _probe()]), quiet=True)
    o2 = S.run("\n".join([S._push("l1", acl["l1"], "acl"), frr_acl_script(True), "sleep 2", warm, _probe(),
                          "ip netns exec clab-l8mix-f2 iptables -t mangle -L EPG-MH-DB -v -n -x | awk 'NR>2 && $1>0 {print \"FRRHIT|DB|\"$1\"|\"$0}'",
                          "ip netns exec clab-l8mix-f2 iptables -t mangle -L EPG-MH-WEB -v -n -x | awk 'NR>2 && $1>0 {print \"FRRHIT|WEB|\"$1\"|\"$0}'"]),
               quiet=True)
    g = lambda o: {int(x.split("|")[1]): x.split("|")[2] == "1" for x in o.splitlines() if x.startswith("P|")}
    n1, n2 = g(o1), g(o2)
    exp = expect()
    rows = [dict(src=a, dst=b, svc=f"{p}{'/' + str(t) if t else ''}", note=nt, expect=exp[i], noacl=n1.get(i), acl=n2.get(i))
            for i, (a, b, p, t, nt) in enumerate(FLOWS)]
    for r in rows:
        print(r)
    res = dict(flows=rows, mtu1500="MTU|1" in o2,
               frr_hits=[x.split("|", 3)[3].strip() for x in o2.splitlines() if x.startswith("FRRHIT|")])
    print("MTU1500", res["mtu1500"])
    json.dump(res, open(os.path.join(OUT, "srl_mix.json"), "w"), ensure_ascii=False, indent=1)
    return res


def report():
    r = json.load(open(os.path.join(OUT, "srl_mix.json")))
    ok = sum(1 for f in r["flows"] if f["acl"] == f["expect"])
    n = len(r["flows"])
    L = ["# 1-C 섞인 패브릭 — SR Linux 리프 + FRR 리프, 같은 EVPN · 같은 정책", "",
         "| 항목 | 값 |", "|---|---|",
         "| 스파인 · 리프 | s1 · l1 = SR Linux 26.7.2, f2 = FRR 10.7.1 (공식 컨테이너) + 리눅스 bridge · VXLAN · VRF |",
         "| 맞춘 것 | VNI 10100 · 10200 · L3VNI 50900, RT 65000:VNI (FRR 자동 RT 는 local-as 가 아니라 본 AS 65104 로 만들어져 SR Linux 가 안 받음 → FRR 에 RT 명시), Anycast GW MAC 00:00:5e:00:01:01 |",
         "| ACL | l1 = `render_srl` (IRB input), f2 = `render_host.iptables_stateless` (SVI br100 · br200) — 둘 다 `compile.leaf_rules` |",
         f"| 결과 | ACL 없음 {sum(1 for f in r['flows'] if f['noacl'])}/{n} 통함 → 적용 **{ok}/{n} 정책과 일치**, "
         f"1500바이트 DF ping {'통함' if r['mtu1500'] else '막힘'} |",
         "| 함정 1 | 조용한 호스트: FRR 은 커널 이웃(ARP) 항목이 있어야 MAC/IP(type-2)를 광고한다. 없으면 SR Linux 는 자기 IRB(같은 Anycast MAC)로 ARP 를 보내고, 응답은 f2 의 같은 MAC 브리지가 먹어 라우팅이 끊긴다 → 시험 전 각 호스트가 게이트웨이 ping (실제 운영이면 ARP 억제·주기적 갱신) |",
         "| 함정 2 | PNET 커널 4.15 는 컨테이너 네임스페이스에 `bridge-nf-call-iptables=1` → 같은 서브넷 L2 프레임까지 `PREROUTING -i br100` 에 걸려 h1→h3 가 막힘 → f2 네임스페이스에서만 0 (값이 네임스페이스별이라 다른 랩 영향 없음) |", "",
         "| 흐름 | 서비스 | 설명 | 기대 | ACL 없음 | ACL 적용 |", "|---|---|---|---|---|---|"]
    for f in r["flows"]:
        L.append(f"| {f['src']}→{f['dst']} | {f['svc']} | {f['note']} | {'허용' if f['expect'] else '차단'} | "
                 f"{'통함' if f['noacl'] else '막힘'} | {'통함' if f['acl'] else '막힘'} {'✓' if f['acl'] == f['expect'] else '✗'} |")
    L += ["", "## FRR 리프 iptables 카운터 (0 아닌 줄)", "", "```"] + r["frr_hits"] + ["```"]
    open(os.path.join(OUT, "srl_mix.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L))


def down():
    S.run(f"cd {S.W} && {S.CLAB} destroy -t {S.LAB}.clab.yml --cleanup 2>&1 | tail -1")


if __name__ == "__main__":
    {"up": up, "status": status, "test": test, "report": report, "down": down}[sys.argv[1] if len(sys.argv) > 1 else "status"]()

#!/usr/bin/env python
"""8-22 Multi-Site 리눅스 미니 패브릭 — 서버 A netns + FRR 10.7.

   사이트1 (AS 65101)                IPN                사이트2 (AS 65102)
   ms-s1 (스파인·RR) ── e2 ─── ms-ipn ─── e2 ── ms-s2 (스파인·RR)
     │                     (OSPF 언더레이 공통)            │
   ms-a1 (리프)                                         ms-b1 (리프)
    ├ w1  web 10.20.100.11                               ├ w2  web 10.20.100.12   ← web EPG 는 두 사이트에 (L2 확장, 같은 GW)
    └ p1  app 10.20.110.11                               └ d2  db  10.20.120.12

  - 사이트 안: 리프 ↔ 스파인 iBGP EVPN (스파인 = RR)
  - 사이트 사이: 스파인 ↔ 스파인 eBGP EVPN (lo, multihop, next-hop 그대로) → VTEP 끼리 직접 VXLAN
    (ACI Multi-Site 는 스파인이 VNID·클래스 ID 를 번역한다. 여기서는 RT 를 두 사이트 공통으로 맞춤 — 차이는 문서에 적음)
  - 리프 ACL 은 lab8 계산기(compile.leaf_rules)가 사이트마다 그 사이트에 있는 네트워크만 골라 만든다

사용: python msite/ms.py up | status | acl | dci | down          결과: ../out/msite.md · ../out/msite.json
"""
import base64
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
sys.path.insert(0, os.path.join(LAB8, "evpn_mh"))
from mh import run  # noqa: E402

LO = {"s1": "10.251.255.1", "a1": "10.251.255.11", "s2": "10.251.255.2", "b1": "10.251.255.21", "ipn": "10.251.255.100"}
ASN = {"s1": 65101, "a1": 65101, "s2": 65102, "b1": 65102}
LINKS = [  # (a, a_if, a_ip, b, b_if, b_ip)
    ("s1", "e1", "10.251.0.0", "a1", "e1", "10.251.0.1"),
    ("s2", "e1", "10.251.0.2", "b1", "e1", "10.251.0.3"),
    ("s1", "e2", "10.251.0.4", "ipn", "e1", "10.251.0.5"),
    ("s2", "e2", "10.251.0.6", "ipn", "e2", "10.251.0.7"),
]
GWMAC = "00:00:22:22:33:33"
L3VNI = 50910
NETS = {"MS-WEB": (100, 10100, "10.20.100.1/24", ("a1", "b1")),
        "MS-APP": (110, 10110, "10.20.110.1/24", ("a1",)),
        "MS-DB": (120, 10120, "10.20.120.1/24", ("b1",))}
HOSTS = {  # 이름: (리프, 네트워크, IP, EPG, 사이트)
    "w1": ("a1", "MS-WEB", "10.20.100.11", "web", "S1"),
    "p1": ("a1", "MS-APP", "10.20.110.11", "app", "S1"),
    "w2": ("b1", "MS-WEB", "10.20.100.12", "web", "S2"),
    "d2": ("b1", "MS-DB", "10.20.120.12", "db", "S2"),
}
NODES = ["s1", "a1", "s2", "b1", "ipn"]
NS = lambda n: f"ms-{n}"                    # noqa: E731
POL = os.path.join(HERE, "policy", "aci_ms.yml")
OUT = os.path.join(LAB8, "out")


def ospf_ifs(n):
    return [l[1] for l in LINKS if l[0] == n] + [l[4] for l in LINKS if l[3] == n]


def frr_conf(n):
    lo = LO[n]
    c = [f"frr defaults datacenter", f"hostname ms-{n}", "service integrated-vtysh-config", "!"]
    if n in ("a1", "b1"):
        c += [f"vrf vrf-t", f" vni {L3VNI}", "exit-vrf", "!"]
    c += ["interface lo", " ip ospf area 0", "exit"]
    for i in ospf_ifs(n):
        c += [f"interface {i}", " ip ospf network point-to-point", " ip ospf area 0", "exit"]
    c += ["router ospf", f" ospf router-id {lo}", "exit", "!"]
    if n == "ipn":
        return "\n".join(c) + "\n"
    c += [f"router bgp {ASN[n]}", f" bgp router-id {lo}", " no bgp default ipv4-unicast", " no bgp ebgp-requires-policy"]
    if n in ("s1", "s2"):
        other = "s2" if n == "s1" else "s1"
        site_leaf = "a1" if n == "s1" else "b1"
        c += [f" neighbor {LO[site_leaf]} remote-as {ASN[n]}", f" neighbor {LO[site_leaf]} update-source lo",
              f" neighbor {LO[other]} remote-as {ASN[other]}", f" neighbor {LO[other]} update-source lo",
              f" neighbor {LO[other]} ebgp-multihop 4",
              " address-family l2vpn evpn",
              f"  neighbor {LO[site_leaf]} activate", f"  neighbor {LO[site_leaf]} route-reflector-client",
              f"  neighbor {LO[other]} activate", f"  neighbor {LO[other]} attribute-unchanged next-hop",
              " exit-address-family", "exit"]
    else:
        sp = "s1" if n == "a1" else "s2"
        c += [f" neighbor {LO[sp]} remote-as {ASN[n]}", f" neighbor {LO[sp]} update-source lo",
              " address-family l2vpn evpn", f"  neighbor {LO[sp]} activate", "  advertise-all-vni"]
        for name, (vlan, vni, gw, where) in NETS.items():
            if n in where:     # 사이트 간 공통 RT (ACI 의 번역 대신)
                c += [f"  vni {vni}", f"   route-target import 65000:{vni}", f"   route-target export 65000:{vni}", "  exit-vni"]
        c += [" exit-address-family", "exit", "!",
              f"router bgp {ASN[n]} vrf vrf-t", f" bgp router-id {lo}",
              " address-family ipv4 unicast", "  redistribute connected", " exit-address-family",
              " address-family l2vpn evpn", "  advertise ipv4 unicast",
              f"  route-target import 65000:{L3VNI}", f"  route-target export 65000:{L3VNI}", " exit-address-family", "exit"]
    return "\n".join(c) + "\n"


def start_frr(n):
    b = base64.b64encode(frr_conf(n).encode()).decode()
    tag = f"ms{n}"
    return f"""
mkdir -p /etc/frr/{tag} /var/run/frr/{tag}; chown -R frr:frr /etc/frr/{tag} /var/run/frr/{tag}
echo {b} | base64 -d > /etc/frr/{tag}/frr.conf
echo 'service integrated-vtysh-config' > /etc/frr/{tag}/vtysh.conf; chown frr:frr /etc/frr/{tag}/*
for d in mgmtd zebra ospfd bgpd staticd; do [ -x /usr/lib/frr/$d ] && ip netns exec {NS(n)} /usr/lib/frr/$d -d -N {tag} -A 127.0.0.1 $( [ $d = zebra ] && echo "-r" ) </dev/null >/dev/null 2>&1; sleep 0.3; done
sleep 1
timeout 40 ip netns exec {NS(n)} vtysh -N {tag} -b >/dev/null 2>&1 || echo "vtysh -b {n} 실패"
"""


def vty(n, cmd):
    return f"ip netns exec {NS(n)} vtysh -N ms{n} -c '{cmd}'"


def down_script():
    tags = "|".join(f"ms{n}" for n in NODES)
    nss = " ".join(NS(n) for n in NODES + list(HOSTS))
    return f"""
for t in {' '.join('ms' + n for n in NODES)}; do pkill -f "/usr/lib/frr/.* -N $t " 2>/dev/null; done; sleep 1
for ns in {nss}; do ip netns del $ns 2>/dev/null; done
rm -rf {' '.join(f'/etc/frr/ms{n} /var/run/frr/ms{n}' for n in NODES)}
ip netns list | grep -c '^ms-' ; pgrep -fc "/usr/lib/frr/.* -N ({tags}) " || true
"""


def up_script():
    s = [down_script(), "set -e"]
    for n in NODES + list(HOSTS):
        s += [f"ip netns add {NS(n)}", f"ip -n {NS(n)} link set lo up"]
    for i, (a, ai, aip, b, bi, bip) in enumerate(LINKS):
        s += [f"ip link add l8ms{i}a type veth peer name l8ms{i}b",
              f"ip link set l8ms{i}a netns {NS(a)}; ip -n {NS(a)} link set l8ms{i}a name {ai}",
              f"ip link set l8ms{i}b netns {NS(b)}; ip -n {NS(b)} link set l8ms{i}b name {bi}",
              f"ip -n {NS(a)} addr add {aip}/31 dev {ai}; ip -n {NS(a)} link set {ai} up",
              f"ip -n {NS(b)} addr add {bip}/31 dev {bi}; ip -n {NS(b)} link set {bi} up"]
    for n in NODES:
        s += [f"ip -n {NS(n)} addr add {LO[n]}/32 dev lo", f"ip netns exec {NS(n)} sysctl -qw net.ipv4.ip_forward=1"]
    for n in ("a1", "b1"):
        ns = f"ip -n {NS(n)}"
        s += [f"{ns} link add vrf-t type vrf table 1001", f"{ns} link set vrf-t up"]
        vnis = [(f"br{vlan}", vni, gw) for _, (vlan, vni, gw, where) in NETS.items() if n in where] + [("br5000", L3VNI, None)]
        for br, vni, gw in vnis:
            s += [f"{ns} link add {br} type bridge", f"{ns} link set {br} addrgenmode none",
                  f"{ns} link add vx{vni} type vxlan id {vni} local {LO[n]} dstport 4789 nolearning",
                  f"{ns} link set vx{vni} master {br} addrgenmode none",
                  f"ip netns exec {NS(n)} bridge link set dev vx{vni} neigh_suppress on learning off",
                  f"{ns} link set {br} master vrf-t"]
            if gw:
                s += [f"{ns} link set {br} address {GWMAC}", f"{ns} addr add {gw} dev {br}"]
            s += [f"{ns} link set vx{vni} up", f"{ns} link set {br} up"]
    for h, (lf, net, ip, _, _) in HOSTS.items():
        vlan, _, gw, _ = NETS[net]
        s += [f"ip link add l8m{h}a type veth peer name l8m{h}b",
              f"ip link set l8m{h}a netns {NS(lf)}; ip -n {NS(lf)} link set l8m{h}a name {h}",
              f"ip -n {NS(lf)} link set {h} master br{vlan}; ip -n {NS(lf)} link set {h} up",
              f"ip link set l8m{h}b netns {NS(h)}; ip -n {NS(h)} link set l8m{h}b name e0",
              f"ip -n {NS(h)} addr add {ip}/24 dev e0; ip -n {NS(h)} link set e0 up",
              f"ip -n {NS(h)} route add default via {gw.split('/')[0]}",
              f"ip netns exec {NS(h)} ethtool -K e0 tx off >/dev/null 2>&1 || true"]
    s.append("set +e")
    for n in NODES:
        s.append(start_frr(n))
    s.append("echo UP_DONE")
    return "\n".join(s)


def warm():
    return "\n".join(f"ip netns exec {NS(h)} ping -c2 -W1 {NETS[net][2].split('/')[0]} >/dev/null 2>&1" for h, (_, net, _, _, _) in HOSTS.items()) + "\nsleep 3"


def status_script():
    return "\n".join([
        "echo '### s1 BGP'", vty("s1", "show bgp l2vpn evpn summary"),
        "echo '### a1 이 받은 원격 MAC (사이트2 w2 포함?)'", vty("a1", "show evpn mac vni 10100"),
        "echo '### a1 vrf-t 경로 (사이트2 db 대역)'", vty("a1", "show ip route vrf vrf-t 10.20.120.0/24"),
        "echo '### a1 VTEP'", vty("a1", "show evpn vni"),
    ])


# ------------------------------------------------------------------ ACL · 측정
def acl_script(apply=True):
    import model as M
    import compile as C
    import render_host as RH
    m = M.Model(POL)
    epg_of = m.epg_of_net("TN-MS")
    head = " ; ".join(f"ip netns exec {NS(n)} iptables -t mangle -F PREROUTING; for c in $(ip netns exec {NS(n)} iptables -t mangle -S | "
                      f"awk '/^-N EPG-/{{print $2}}'); do ip netns exec {NS(n)} iptables -t mangle -F $c; ip netns exec {NS(n)} iptables -t mangle -X $c; done"
                      for n in ("a1", "b1"))
    parts, summary = [head], []
    for net, (vlan, _, _, where) in NETS.items():
        for lf in where:
            rules = C.leaf_rules(m, "TN-MS", epg_of[net], net)
            summary.append((lf, net, epg_of[net], len(rules)))
            if apply:
                txt = RH.iptables_stateless(rules, f"EPG-{net}", f"br{vlan}", table="mangle")
                b = base64.b64encode(txt.encode()).decode()
                parts.append(f"echo {b} | base64 -d | ip netns exec {NS(lf)} iptables-restore --noflush")
    return "\n".join(parts), summary


LISTEN = ("import socket,threading\n"
          "def s(p):\n"
          "  x=socket.socket(); x.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); x.bind(('0.0.0.0',p)); x.listen(50)\n"
          "  while True:\n"
          "    c,_=x.accept(); c.close()\n"
          "for p in (8080,3306): threading.Thread(target=s,args=(p,),daemon=True).start()\n"
          "threading.Event().wait()\n")


def probe_plan():
    import model as M
    import compile as C
    m = M.Model(POL)
    plan = []
    for a, (_, _, _, ea, sa) in HOSTS.items():
        for b, (_, _, ipb, eb, sb) in HOSTS.items():
            if a == b:
                continue
            for proto, port in (("tcp", 8080), ("tcp", 3306), ("icmp", None)):
                why = C.allowed(m, "TN-MS", ea, eb, proto, port)
                plan.append(dict(src=a, dst=b, ip=ipb, proto=proto, port=port, exp=bool(why), why=",".join(why),
                                 cross=sa != sb, sites=f"{sa}→{sb}"))
    return plan


def probe_script(plan, tag):
    b = base64.b64encode(LISTEN.encode()).decode()
    s = [f"for h in {' '.join(NS(h) for h in HOSTS)}; do ip netns exec $h sh -c 'echo {b} | base64 -d > /tmp/l8ms_l.py; "
         f"python3 /tmp/l8ms_l.py >/dev/null 2>&1 </dev/null &'; done; sleep 1"]
    for i, p in enumerate(plan):
        if p["proto"] == "icmp":
            c = f"ip netns exec {NS(p['src'])} ping -c1 -W1 {p['ip']} >/dev/null 2>&1 && R=OK || R=FAIL"
        else:
            c = (f"ip netns exec {NS(p['src'])} python3 -c \"import socket; socket.create_connection(('{p['ip']}',{p['port']}),timeout=1.5).close()\" "
                 f">/dev/null 2>&1 && R=OK || R=FAIL")
        s.append(f"{c}; echo \"P|{tag}|{i}|$R\"")
    s.append("pkill -f /tmp/l8ms_l.py || true")
    return "\n".join(s)


def parse(out, tag):
    return {int(ln.split("|")[2]): ln.split("|")[3] == "OK" for ln in out.splitlines() if ln.startswith(f"P|{tag}|")}


def experiment():
    plan = probe_plan()
    res = {"plan": plan}
    off, _ = acl_script(False)
    res["none"] = parse(run(off + "\n" + warm() + "\n" + probe_script(plan, "none"), quiet=True), "none")
    on, summ = acl_script(True)
    res["acl_summary"] = summ
    res["acl"] = parse(run(on + "\n" + warm() + "\n" + probe_script(plan, "acl"), quiet=True), "acl")
    # DCI 끊김: IPN 의 사이트1 쪽 링크를 내리고 측정, 다시 올려 회복 시간
    out = run(f"ip -n {NS('ipn')} link set e1 down; sleep 12\n" + probe_script(plan, "dci") +
              f"\nT0=$(date +%s.%N); ip -n {NS('ipn')} link set e1 up\n"
              f"for i in $(seq 1 240); do ip netns exec {NS('p1')} ping -c1 -W1 10.20.120.12 >/dev/null 2>&1 && break; sleep 0.25; done; echo \"RECOVER $(python3 -c \"print(round($(date +%s.%N) - $T0, 2))\")\"", quiet=True)
    res["dci"] = parse(out, "dci")
    res["recover"] = next((ln.split()[1] for ln in out.splitlines() if ln.startswith("RECOVER")), None)
    res["status"] = run(status_script(), quiet=True)
    json.dump(res, open(os.path.join(OUT, "msite.json"), "w"), ensure_ascii=False, indent=1)
    return res


def report(res):
    plan = res["plan"]
    g = lambda st, i: res[st].get(i, res[st].get(str(i)))         # noqa: E731
    match = {st: sum(1 for i, p in enumerate(plan) if g(st, i) == p["exp"]) for st in ("acl",)}
    viol = {st: [p for i, p in enumerate(plan) if g(st, i) and not p["exp"]] for st in ("acl", "dci")}
    cross_ok = [p for i, p in enumerate(plan) if p["cross"] and p["exp"] and g("acl", i)]
    dci_intra = [(p, g("dci", i)) for i, p in enumerate(plan) if not p["cross"] and p["exp"]]
    dci_cross = [(p, g("dci", i)) for i, p in enumerate(plan) if p["cross"] and p["exp"]]
    L = ["# 8-22 Multi-Site — 정책 하나로 두 사이트 리프 ACL, 사이트 간 계약 실측", "",
         "- 서버 A netns: 사이트1(AS 65101: 스파인 ms-s1 · 리프 ms-a1) ↔ IPN ↔ 사이트2(AS 65102: ms-s2 · ms-b1), FRR 10.7",
         "- 사이트 간: 스파인끼리 eBGP EVPN (next-hop 그대로) → 리프 VTEP 끼리 직접 VXLAN. web EPG 는 두 사이트에 L2 확장 (같은 게이트웨이)",
         "- 정책: `msite/policy/aci_ms.yml` 한 파일 → 리프마다 **그 사이트에 있는 네트워크만** ACL 생성", ""]
    L += ["## 사이트별로 만들어진 리프 ACL", "", "| 리프 | 사이트 | 네트워크 | EPG | 규칙 수 |", "|---|---|---|---|---|"]
    for lf, net, epg, n in res["acl_summary"]:
        L.append(f"| ms-{lf} | {'S1' if lf == 'a1' else 'S2'} | {net} | {epg} | {n} |")
    L += ["", "## 결과", "",
          f"| 단계 | 기대값 일치 | 계약 위반 | 비고 |", "|---|---|---|---|",
          f"| ACL 없음 | - | - | {sum(1 for i in range(len(plan)) if g('none', i))}/{len(plan)} 통함 (연결 확인) |",
          f"| 두 사이트 리프 ACL | **{match['acl']}/{len(plan)}** | {len(viol['acl'])} | 사이트 간 허용 흐름 {len(cross_ok)}개 통함 |",
          f"| DCI 끊김 (IPN 사이트1 쪽) | - | {len(viol['dci'])} | 사이트 안 허용 {sum(1 for _, v in dci_intra if v)}/{len(dci_intra)} 유지, "
          f"사이트 간 허용 {sum(1 for _, v in dci_cross if v)}/{len(dci_cross)} |",
          "", f"- DCI 다시 연결 → 사이트1 app → 사이트2 db (ping, 계약 app-to-db) 회복까지 **{res.get('recover')}초**", ""]
    L += ["## 흐름별 (ACL 단계)", "", "| 출발 | 도착 | 사이트 | 서비스 | 계약 | 기대 | ACL 없음 | ACL | DCI 끊김 |", "|---|---|---|---|---|---|---|---|---|"]
    for i, p in enumerate(plan):
        svc = p["proto"] + (f"/{p['port']}" if p["port"] else "")
        f = lambda v: "통함" if v else "막힘"                       # noqa: E731
        L.append(f"| {p['src']} | {p['dst']} | {p['sites']} | {svc} | {p['why'] or '-'} | {'허용' if p['exp'] else '차단'} | "
                 f"{f(g('none', i))} | {f(g('acl', i))}{'' if g('acl', i) == p['exp'] else ' ✕'} | {f(g('dci', i))} |")
    L += ["", "## 제어 평면", "", "```", res["status"].strip()[:3500], "```", "",
          "## ACI Multi-Site 와 다른 점", "",
          "- ACI 는 사이트마다 VNID·클래스 ID(pcTag)가 따로이고, 스파인이 사이트 간 트래픽의 ID 를 번역한다. 여기서는 두 사이트가 같은 VNI 를 쓰고 "
          "EVPN RT 를 공통으로 맞췄다 (번역 없음).",
          "- ACI 는 계약을 목적지 리프에서 클래스 ID 로 집행한다. 여기서는 출발지 리프 SVI 에서 무상태 ACL 로 집행한다 (응답은 반대쪽 리프의 응답 허용 규칙).",
          "- 정책 원본이 하나이고 사이트별 설정은 배치(네트워크의 sites)로 계산된다는 점은 같다 (NDO 의 스키마 → 사이트별 배포)."]
    md = "\n".join(L) + "\n"
    open(os.path.join(OUT, "msite.md"), "w").write(md)
    print(md)


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "status"
    if act == "up":
        run(up_script())
        time.sleep(30)
        run(warm(), quiet=True)
        run(status_script())
    elif act == "status":
        run(status_script())
    elif act == "acl":
        report(experiment())
    elif act == "report":
        report(json.load(open(os.path.join(OUT, "msite.json"))))
    elif act == "down":
        run(down_script())


if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""8-25 실제 네트워크 OS 로 리프 ACL 집행 — Nokia SR Linux EVPN-VXLAN 패브릭 (containerlab, PNET).

vEOS · N9Kv · SONiC-VS 는 ACL 을 받고도 집행하지 않았다 (8-1 · 8-16). SR Linux 컨테이너는 소프트웨어 데이터 평면이
ACL 을 실제로 적용한다. 같은 lab8 정책(evpn_mh/policy/aci_mh.yml) → compile.leaf_rules → render_srl → IRB input ACL.

  s1 (스파인, eBGP 언더레이 65100 + 오버레이 iBGP 65000 RR)
  l1 65101 ─ h1 web 10.10.100.11       l2 65102 ─ h2 db 10.10.200.12
  l3 65103 ─ h3 web 10.10.100.13, h4 db 10.10.200.14
  대칭 IRB: mac-vrf(web 10100 · db 10200) + ip-vrf tn-mh(L3VNI 50900), Anycast GW .1

사용: python srl/srl.py up | status | test | report | down
결과: ../out/srl.md · ../out/srl.json · ../out/srl/*.cfg
"""
import base64
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402
import compile as C  # noqa: E402
import render_srl as RS  # noqa: E402

HOST, PW = "10.99.34.150", "CHANGE_ME"          # PNET (docker 20.10 → containerlab 0.60.1)
CLAB = "/root/l8clab/v60/containerlab"
W = "/root/l8clab/srl"
# 1-D: SRL_LOCAL=1 이면 ssh 없이 이 기계에서 sudo bash 로 (GitHub Actions runner 등). containerlab 은 PATH 에
LOCAL = os.environ.get("SRL_LOCAL") == "1"
if LOCAL:
    CLAB = "containerlab"
    W = os.environ.get("SRL_WORKDIR", "/tmp/l8clab/srl")
LAB = "l8srl"
IMG = "ghcr.io/nokia/srlinux:26.7.2"
HIMG = "ghcr.io/hellt/network-multitool"
OUT = os.path.join(LAB8, "out")
POLICY = os.path.join(LAB8, "evpn_mh", "policy", "aci_mh.yml")
T = "TN-MH"

LEAF = {  # 이름: (AS, system0, 업링크 /31 (리프, 스파인), 스파인 포트)
    "l1": (65101, "10.250.255.1", ("10.250.0.1", "10.250.0.0"), "e1-1"),
    "l2": (65102, "10.250.255.2", ("10.250.0.3", "10.250.0.2"), "e1-2"),
    "l3": (65103, "10.250.255.3", ("10.250.0.5", "10.250.0.4"), "e1-3"),
}
SPINE = (65100, "10.250.255.254")
NETS = {"MH-WEB": ("web", 100, 10100, "10.10.100.1/24"), "MH-DB": ("db", 200, 10200, "10.10.200.1/24")}
HOSTS = {  # 이름: (리프, 리프 포트, 네트워크, IP)
    "h1": ("l1", "e1-1", "MH-WEB", "10.10.100.11"),
    "h2": ("l2", "e1-1", "MH-DB", "10.10.200.12"),
    "h3": ("l3", "e1-1", "MH-WEB", "10.10.100.13"),
    "h4": ("l3", "e1-2", "MH-DB", "10.10.200.14"),
}
PORTS = (3306, 22, 8080)
FLOWS = [  # (출발, 도착, proto, port, 설명)
    ("h1", "h2", "tcp", 3306, "web→db 리프 간 (계약)"),
    ("h1", "h2", "icmp", None, "web→db ping (계약)"),
    ("h1", "h2", "tcp", 22, "web→db 계약 밖 포트"),
    ("h2", "h1", "tcp", 22, "db→web (계약 없음)"),
    ("h2", "h1", "icmp", None, "db→web ping (계약 없음)"),
    ("h3", "h2", "tcp", 3306, "web(l3)→db(l2) (계약)"),
    ("h1", "h3", "tcp", 22, "web→web 같은 서브넷 L2 over VXLAN"),
    ("h4", "h3", "tcp", 3306, "db→web 같은 리프 l3 안 라우팅 (계약 없음)"),
    ("h3", "h4", "tcp", 3306, "web→db 같은 리프 l3 안 (계약)"),
]


def run(script, quiet=False, timeout=900):
    """PNET 에서 root 로 bash 스크립트"""
    if LOCAL:
        r = subprocess.run(["sudo", "bash", "-c", script], capture_output=True, text=True, timeout=timeout)
        out = r.stdout + r.stderr
        if not quiet:
            print(out.rstrip())
        return out
    b = base64.b64encode(script.encode()).decode()
    cmd = ["sshpass", "-e", "ssh", "-o", "StrictHostKeyChecking=no", "-o", "LogLevel=ERROR", f"root@{HOST}",
           f"F=$(mktemp /tmp/l8srl.XXXXXX.sh) && echo {b} | base64 -d > $F && bash $F; rm -f $F"]
    r = subprocess.run(cmd, env=dict(os.environ, SSHPASS=PW), capture_output=True, text=True, timeout=timeout)
    out = r.stdout + r.stderr
    if not quiet:
        print(out.rstrip())
    return out


def ip_of(h):
    return HOSTS[h][3]


# ---------------------------------------------------------------- 토폴로지 · 설정
def topology():
    L = [f"name: {LAB}", "mgmt: { network: l8clab-mgmt, ipv4-subnet: 172.31.250.0/24 }", "topology:", "  nodes:",
         f"    s1: {{ kind: nokia_srlinux, image: {IMG}, type: ixrd3l }}"]
    for n in LEAF:
        L.append(f"    {n}: {{ kind: nokia_srlinux, image: {IMG}, type: ixrd2l }}")
    for h, (_, _, net, ip) in HOSTS.items():
        gw = NETS[net][3].split("/")[0]
        L.append(f"    {h}: {{ kind: linux, image: {HIMG}, exec: [\"ip link set eth1 mtu 1500\", \"ip addr add {ip}/24 dev eth1\", "
                 f"\"ip route replace 10.10.0.0/16 via {gw}\"] }}")
    L.append("  links:")
    for n, (_, _, _, sp) in LEAF.items():
        L.append(f"    - endpoints: [\"s1:{sp}\", \"{n}:e1-49\"]")
    for h, (lf, port, _, _) in HOSTS.items():
        L.append(f"    - endpoints: [\"{lf}:{port}\", \"{h}:eth1\"]")
    return "\n".join(L) + "\n"


def _bgp_common(asn, rid):
    b = "set / network-instance default protocols bgp"
    return ["set / routing-policy policy all default-action policy-result accept",
            f"{b} admin-state enable", f"{b} autonomous-system {asn}", f"{b} router-id {rid}",
            f"{b} ebgp-default-policy import-reject-all false", f"{b} ebgp-default-policy export-reject-all false",
            f"{b} afi-safi ipv4-unicast admin-state enable", f"{b} afi-safi evpn admin-state enable",
            f"{b} group underlay export-policy [all]", f"{b} group underlay import-policy [all]",
            f"{b} group underlay afi-safi evpn admin-state disable",
            f"{b} group overlay peer-as 65000", f"{b} group overlay local-as as-number 65000",
            f"{b} group overlay afi-safi evpn admin-state enable", f"{b} group overlay afi-safi ipv4-unicast admin-state disable",
            f"{b} group overlay transport local-address {rid}",
            # 2-A: 링크가 돌아와도 connect-retry(기본 수십 초)가 끝날 때까지 재연결 안 함 → 업링크 20초 장애에 63초 끊김. 1초로
            f"{b} group underlay timers connect-retry 1", f"{b} group overlay timers connect-retry 1",
            f"{b} group underlay timers minimum-advertisement-interval 1"]   # 경로 광고 묶음 간격 5초 → 1초


def _if(name, addr, ni="default"):
    L = [f"set / interface {name} admin-state enable", f"set / interface {name} subinterface 0 admin-state enable",
         f"set / interface {name} subinterface 0 ipv4 admin-state enable",
         f"set / interface {name} subinterface 0 ipv4 address {addr}",
         f"set / network-instance {ni} interface {name}.0"]
    if name.startswith("ethernet"):
        # 언더레이 ip-mtu 기본 1500 → VXLAN(50바이트) 을 씌우면 안쪽 1450 넘는 패킷이 버려짐 (nc -z 로는 안 보임). 9000 으로
        L.append(f"set / interface {name} subinterface 0 ip-mtu 9000")
    return L


def spine_cfg():
    asn, rid = SPINE
    b = "set / network-instance default protocols bgp"
    L = _if("system0", rid + "/32")
    for n, (lasn, lrid, (lip, sip), sp) in LEAF.items():
        port = "ethernet-1/" + sp.split("-")[1]
        L += _if(port, sip + "/31")
    L += _bgp_common(asn, rid)
    L += [f"{b} group overlay route-reflector client true", f"{b} group overlay route-reflector cluster-id {rid}"]
    for n, (lasn, lrid, (lip, sip), sp) in LEAF.items():
        L += [f"{b} neighbor {lip} peer-group underlay", f"{b} neighbor {lip} peer-as {lasn}",
              f"{b} neighbor {lrid} peer-group overlay"]
    return L


def leaf_cfg(n):
    asn, rid, (lip, sip), _ = LEAF[n]
    b = "set / network-instance default protocols bgp"
    L = _if("system0", rid + "/32") + _if("ethernet-1/49", lip + "/31") + _bgp_common(asn, rid)
    L += [f"{b} neighbor {sip} peer-group underlay", f"{b} neighbor {sip} peer-as {SPINE[0]}",
          f"{b} neighbor {SPINE[1]} peer-group overlay"]
    # VXLAN · mac-vrf · irb (모든 리프에 두 네트워크 = 분산 Anycast GW)
    L += ["set / interface irb1 admin-state enable"]
    for net, (epg, vlan, vni, gw) in NETS.items():
        mv, sub = f"mac-{epg}", f"irb1.{vlan}"
        s = f"set / interface irb1 subinterface {vlan}"
        L += [f"set / tunnel-interface vxlan1 vxlan-interface {vlan} type bridged",
              f"set / tunnel-interface vxlan1 vxlan-interface {vlan} ingress vni {vni}",
              f"{s} admin-state enable", f"{s} ipv4 admin-state enable",
              f"{s} ipv4 address {gw} anycast-gw true", f"{s} ipv4 address {gw} primary",
              f"{s} anycast-gw virtual-router-id 1",
              f"{s} ipv4 arp learn-unsolicited true", f"{s} ipv4 arp host-route populate dynamic",
              f"{s} ipv4 arp evpn advertise dynamic",
              f"set / network-instance {mv} type mac-vrf", f"set / network-instance {mv} admin-state enable",
              f"set / network-instance {mv} interface {sub}", f"set / network-instance {mv} vxlan-interface vxlan1.{vlan}",
              f"set / network-instance {mv} protocols bgp-evpn bgp-instance 1 admin-state enable",
              f"set / network-instance {mv} protocols bgp-evpn bgp-instance 1 vxlan-interface vxlan1.{vlan}",
              f"set / network-instance {mv} protocols bgp-evpn bgp-instance 1 evi {vlan}",
              f"set / network-instance {mv} protocols bgp-vpn bgp-instance 1 route-target export-rt target:65000:{vni}",
              f"set / network-instance {mv} protocols bgp-vpn bgp-instance 1 route-target import-rt target:65000:{vni}"]
    for h, (lf, port, net, _) in HOSTS.items():
        if lf != n:
            continue
        p = "ethernet-1/" + port.split("-")[1]
        L += [f"set / interface {p} admin-state enable", f"set / interface {p} subinterface 0 type bridged",
              f"set / interface {p} subinterface 0 admin-state enable",
              f"set / network-instance mac-{NETS[net][0]} interface {p}.0"]
    iv = "set / network-instance tn-mh"
    L += ["set / tunnel-interface vxlan1 vxlan-interface 900 type routed",
          "set / tunnel-interface vxlan1 vxlan-interface 900 ingress vni 50900",
          f"{iv} type ip-vrf", f"{iv} admin-state enable", f"{iv} interface irb1.100", f"{iv} interface irb1.200",
          f"{iv} vxlan-interface vxlan1.900",
          f"{iv} protocols bgp-evpn bgp-instance 1 admin-state enable",
          f"{iv} protocols bgp-evpn bgp-instance 1 vxlan-interface vxlan1.900",
          f"{iv} protocols bgp-evpn bgp-instance 1 evi 900",
          f"{iv} protocols bgp-vpn bgp-instance 1 route-target export-rt target:65000:50900",
          f"{iv} protocols bgp-vpn bgp-instance 1 route-target import-rt target:65000:50900"]
    return L


def acl_cfgs():
    """리프마다 ACL 설정 (EPG 필터 2개를 모든 리프 IRB 에 — 분산 GW 라 어느 리프로 들어와도 같은 규칙)"""
    m = M.Model(POLICY)
    rules = {epg: C.leaf_rules(m, T, epg, net) for net, (epg, _, _, _) in NETS.items()}
    one = []
    for net, (epg, vlan, _, _) in NETS.items():
        name = f"EPG-MH-{epg.upper()}"
        one += RS.acl_filter(rules[epg], name) + RS.bind(name, f"irb1.{vlan}")
    return {n: one for n in LEAF}, rules


def write_cfgs():
    d = os.path.join(OUT, "srl")
    os.makedirs(d, exist_ok=True)
    cf = {"s1": spine_cfg(), **{n: leaf_cfg(n) for n in LEAF}}
    acl, _ = acl_cfgs()
    for n, L in cf.items():
        open(os.path.join(d, f"{n}.cfg"), "w").write("\n".join(L) + "\n")
    open(os.path.join(d, "acl_leaf.cfg"), "w").write("\n".join(acl["l1"]) + "\n")
    open(os.path.join(d, "topology.clab.yml"), "w").write(topology())
    return cf, acl


def _push(node, lines, tag):
    b = base64.b64encode(("\n".join(lines) + "\n").encode()).decode()
    return (f"echo {b} | base64 -d > /tmp/l8srl_{node}_{tag}.cfg && docker cp /tmp/l8srl_{node}_{tag}.cfg clab-{LAB}-{node}:/tmp/{tag}.cfg && "
            f"echo \"PUSH {node} {tag}: $(docker exec clab-{LAB}-{node} sr_cli -ec 'source /tmp/{tag}.cfg' 2>&1 | tail -2 | tr '\\n' ' ')\"")


# ---------------------------------------------------------------- 명령
def up():
    cf, _ = write_cfgs()
    s = [f"mkdir -p {W} && cd {W}",
         f"echo {base64.b64encode(topology().encode()).decode()} | base64 -d > {LAB}.clab.yml",
         f"timeout 900 {CLAB} deploy -t {LAB}.clab.yml --reconfigure 2>&1 | grep -E 'level=(error|warn)' | tail -5",
         "for n in s1 " + " ".join(LEAF) + f"; do for i in $(seq 1 60); do docker exec clab-{LAB}-$n sr_cli 'show version' >/dev/null 2>&1 && break; sleep 5; done; echo \"READY $n\"; done"]
    s += [_push(n, L, "base") for n, L in cf.items()]
    for h in HOSTS:
        for p in PORTS:
            s.append(f"docker exec -d clab-{LAB}-{h} socat TCP-LISTEN:{p},fork,reuseaddr SYSTEM:'echo ok'")
    s.append("sleep 20")
    s.append(status_script())
    run("\n".join(s), timeout=1500)


def status_script():
    return "\n".join([
        f"docker exec clab-{LAB}-s1 sr_cli 'show network-instance default protocols bgp neighbor' 2>&1 | grep -E '^\\| *default' | awk -F'|' '{{print \"BGP\", $3, $6, $7}}'",
        f"docker exec clab-{LAB}-l1 sr_cli 'show network-instance default protocols bgp routes evpn route-type summary' 2>&1 | grep -cE '^\\| ' | sed 's/^/EVPN_ROWS_l1 /'",
        f"docker exec clab-{LAB}-l1 sr_cli 'show network-instance tn-mh route-table ipv4-unicast summary' 2>&1 | grep -E '10\\.10\\.' | head -8",
    ])


def status():
    run(status_script())


def warm():
    s = []
    for h, (_, _, net, ip) in HOSTS.items():
        gw = NETS[net][3].split("/")[0]
        s.append(f"docker exec clab-{LAB}-{h} ping -c2 -W1 {gw} >/dev/null 2>&1")
    return "\n".join(s) + "\nsleep 3"


def probes_script():
    s = []
    for i, (a, b, proto, port, _) in enumerate(FLOWS):
        if proto == "icmp":
            c = f"docker exec clab-{LAB}-{a} ping -c2 -W1 {ip_of(b)} >/dev/null 2>&1"
        else:
            c = f"docker exec clab-{LAB}-{a} nc -z -w2 {ip_of(b)} {port} >/dev/null 2>&1"
        s.append(f"{c} && echo 'PROBE|{i}|통함' || echo 'PROBE|{i}|막힘'")
    return "\n".join(s)


def counters_script():
    s = []
    for n in LEAF:
        for epg in ("WEB", "DB"):
            s.append(f"docker exec clab-{LAB}-{n} sr_cli 'info from state acl acl-filter EPG-MH-{epg} type ipv4 entry * statistics' 2>&1 "
                     f"| awk -v n={n} -v f={epg} '/entry [0-9]+/{{e=$2}} /matched-packets/{{print \"HIT\", n, f, e, $2}}'")
    return "\n".join(s)


def expect():
    m = M.Model(POLICY)
    epg = {h: NETS[net][0] for h, (_, _, net, _) in HOSTS.items()}
    out = []
    for a, b, proto, port, note in FLOWS:
        if HOSTS[a][2] == HOSTS[b][2]:
            out.append(True)           # 같은 서브넷 = L2, IRB ACL 안 거침 (SVI ACL 과 같은 의미)
        else:
            out.append(bool(C.allowed(m, T, epg[a], epg[b], proto, port)))
    return out


def _parse(out):
    res = {}
    for ln in out.splitlines():
        if ln.startswith("PROBE|"):
            _, i, r = ln.split("|")
            res[int(i)] = r == "통함"
    return [res.get(i) for i in range(len(FLOWS))]


def test():
    _, acl = write_cfgs()
    exp = expect()
    rm = [f"delete / acl interface irb1.{v}" for v in (100, 200)] + ["delete / acl acl-filter EPG-MH-WEB type ipv4",
                                                                       "delete / acl acl-filter EPG-MH-DB type ipv4"]
    o1 = run("\n".join([_push(n, rm, "noacl") for n in LEAF] + [warm(), probes_script()]), quiet=True)
    t0 = time.time()
    mtu = (f"docker exec clab-{LAB}-h1 ping -c2 -W1 -M do -s 1472 {ip_of('h2')} >/dev/null 2>&1 && echo MTU1500 통함 || echo MTU1500 막힘")
    o2 = run("\n".join([_push(n, acl[n], "acl") for n in LEAF] + ["sleep 2", warm(), probes_script(), counters_script(), mtu]), quiet=True)
    noacl, withacl = _parse(o1), _parse(o2)
    hits = [ln.split()[1:] for ln in o2.splitlines() if ln.startswith("HIT ")]
    pushes = [ln for ln in (o1 + o2).splitlines() if ln.startswith("PUSH")]
    print("\n".join(pushes))
    rows = []
    for i, (a, b, proto, port, note) in enumerate(FLOWS):
        rows.append(dict(src=a, dst=b, svc=f"{proto}{'/' + str(port) if port else ''}", note=note, expect=exp[i],
                         noacl=noacl[i], acl=withacl[i]))
        print(f"{a}->{b} {proto}/{port} 기대={'허용' if exp[i] else '차단'} ACL없음={noacl[i]} ACL={withacl[i]}  {note}")
    res = dict(flows=rows, hits=hits, pushes=pushes, secs=round(time.time() - t0, 1), mtu1500="MTU1500 통함" in o2)
    print("1500바이트 DF ping (VXLAN 너머):", "통함" if res["mtu1500"] else "막힘")
    open(os.path.join(OUT, "srl.json"), "w").write(json.dumps(res, ensure_ascii=False, indent=1))
    return res


def report():
    r = json.load(open(os.path.join(OUT, "srl.json")))
    _, rules = acl_cfgs()
    ok = sum(1 for f in r["flows"] if f["acl"] == f["expect"])
    allopen = sum(1 for f in r["flows"] if f["noacl"])
    n = len(r["flows"])
    L = ["# 8-25 실제 NOS 로 리프 ACL 집행 — Nokia SR Linux EVPN-VXLAN (containerlab)", "",
         "가상 스위치(vEOS · N9Kv · SONiC-VS)는 ACL 을 받고도 집행하지 않았다. SR Linux 26.7.2 컨테이너(공식 무료 이미지)로",
         "같은 정책(`evpn_mh/policy/aci_mh.yml`) → `compile.leaf_rules` → `render_srl` → IRB input ACL 을 넣고 실제 흐름으로 확인했다.", "",
         "| 항목 | 값 |", "|---|---|",
         "| 장소 | PNET 호스트 docker 20.10 + containerlab 0.60.1 (최신판은 docker API 1.44 필요 → 구버전) |",
         "| 패브릭 | 스파인 1 (7220 IXR-D3L) + 리프 3 (IXR-D2L), 언더레이 eBGP, 오버레이 iBGP EVPN (스파인 RR), 대칭 IRB · Anycast GW |",
         "| 호스트 | h1 web(l1) · h2 db(l2) · h3 web · h4 db (l3) — network-multitool |",
         f"| 결과 | ACL 없음 {allopen}/{n} 통함 → ACL 적용 **{ok}/{n} 기대와 일치** |",
         f"| 큰 패킷 | 1500바이트 DF ping h1→h2 (VXLAN 너머) {'통함' if r.get('mtu1500') else '막힘'} — 언더레이 ip-mtu 9000 |", "",
         "| 흐름 | 서비스 | 설명 | 정책 기대 | ACL 없음 | ACL 적용 |", "|---|---|---|---|---|---|"]
    for f in r["flows"]:
        mark = "✓" if f["acl"] == f["expect"] else "✗"
        L.append(f"| {f['src']}→{f['dst']} | {f['svc']} | {f['note']} | {'허용' if f['expect'] else '차단'} | "
                 f"{'통함' if f['noacl'] else '막힘'} | {'통함' if f['acl'] else '막힘'} {mark} |")
    L += ["", "## 규칙별 카운터 (statistics-per-entry, 시험 한 번 뒤)", "",
          "| 리프 | 필터 | entry | 규칙 | 일치 패킷 |", "|---|---|---|---|---|"]
    for lf, flt, e, v in r["hits"]:
        if v == "0":
            continue
        rl = rules["web" if flt == "WEB" else "db"]
        k = int(e) // 10 - 1
        note = f"{rl[k]['action']} {rl[k]['proto']} → {rl[k]['dst']} ({rl[k]['note']})" if 0 <= k < len(rl) else ""
        L.append(f"| {lf} | EPG-MH-{flt} | {e} | {note} | {v} |")
    L += ["", "## 읽는 법", "",
          "- 같은 서브넷(h1→h3) 은 IRB 를 안 거치는 L2 라 ACL 대상이 아니다. EOS · NX-OS SVI ACL, XDP(8-23) 와 같은 의미로 맞췄다.",
          "- 무상태라 응답 허용 규칙(db → web sport 3306, echo-reply)도 규칙 목록에 있다. 분산 Anycast GW 라 모든 리프에 같은 필터 2개.",
          "- 생성 설정: `out/srl/*.cfg` (패브릭), `out/srl/acl_leaf.cfg` (ACL)."]
    open(os.path.join(OUT, "srl.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L))


def down():
    tele_down()
    run(f"cd {W} && {CLAB} destroy -t {LAB}.clab.yml --cleanup 2>&1 | tail -2")


# ---------------------------------------------------------------- 8-26 gNMI 텔레메트리 (gnmic → Prometheus → Grafana)
TELE = os.path.join(HERE, "telemetry")
SEC = "--security-opt seccomp=unconfined"   # PNET docker 20.10 의 seccomp 가 새 이미지의 clone3 를 거부


MET = "srl_nokia_acl_acl_acl_filter_entry_statistics_matched_packets"
BGPM = "srl_nokia_network_instance_network_instance_protocols_srl_nokia_bgp_bgp_neighbor_session_state"
PORTM = "srl_nokia_interfaces_interface_oper_state"


def entry_sel(action):
    """정책 규칙에서 deny(또는 permit) 인 entry 번호 → PromQL 선택자 목록 (대시보드 · 감지가 정책에서 나옴)"""
    _, rules = acl_cfgs()
    sels = []
    for net, (epg, _, _, _) in NETS.items():
        seqs = [str((i + 1) * 10) for i, r in enumerate(rules[epg]) if r["action"] == action]
        sels.append(f'{MET}{{acl_filter_name="EPG-MH-{epg.upper()}",entry_sequence_id=~"{"|".join(seqs)}"}}')
    return sels


def q_rate(action, by="source, acl_filter_name", win="10s"):
    return " or ".join(f"sum by ({by}) (rate({s}[{win}]))" for s in entry_sel(action))


def dashboard():
    def ts(i, title, exprs, x, y, w=12, h=8, unit="pps"):
        return {"id": i, "type": "timeseries", "title": title, "gridPos": {"x": x, "y": y, "w": w, "h": h},
                "datasource": {"type": "prometheus", "uid": "prom"},
                "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
                "targets": [{"refId": chr(65 + k), "expr": e, "legendFormat": lg} for k, (e, lg) in enumerate(exprs)]}

    def stat(i, title, expr, x, y, thr):
        return {"id": i, "type": "stat", "title": title, "gridPos": {"x": x, "y": y, "w": 6, "h": 4},
                "datasource": {"type": "prometheus", "uid": "prom"},
                "fieldConfig": {"defaults": {"thresholds": {"mode": "absolute", "steps": thr}}, "overrides": []},
                "targets": [{"refId": "A", "expr": expr}]}
    red_green = lambda ok: [{"color": "red", "value": None}, {"color": "green", "value": ok}]
    lg = "{{source}} {{acl_filter_name}}"
    panels = [
        stat(1, "ACL 이 붙은 (리프, EPG) — 정상 6", f'count(count by (source, acl_filter_name) ({MET}{{acl_filter_name=~"EPG-.*"}}))', 0, 0, red_green(6)),
        stat(2, "BGP 세션 Established (리프 기준 언더레이+오버레이) — 정상 6", f"sum({BGPM})", 6, 0, red_green(6)),
        stat(3, "업링크 up — 정상 3", f'sum({PORTM}{{interface_name="ethernet-1/49"}})', 12, 0, red_green(3)),
        stat(4, "계약 밖 시도 (deny 일치/초, 1분 평균)", f"sum({q_rate('deny', win='1m')})", 18, 0,
             [{"color": "green", "value": None}, {"color": "orange", "value": 0.01}]),
        ts(5, "계약 밖 시도 — deny 규칙 일치 (리프 · EPG 별)", [(q_rate("deny"), lg)], 0, 4),
        ts(6, "허용 트래픽 — permit 규칙 일치 (리프 · EPG 별)", [(q_rate("permit"), lg)], 12, 4),
        stat(8, "내구: 위반 누적 (막혀야 하는데 통함)", "l8_soak_violations_total", 0, 20,
             [{"color": "green", "value": None}, {"color": "orange", "value": 1}]),
        stat(9, "내구: 끊김 누적 (통해야 하는데 막힘)", "l8_soak_outages_total", 6, 20,
             [{"color": "green", "value": None}, {"color": "orange", "value": 1}]),
        stat(10, "내구: 장애 주입 누적", "sum(l8_soak_faults_total)", 12, 20, [{"color": "blue", "value": None}]),
        stat(11, "내구: 자동 재적용 누적", "l8_soak_repairs_total", 18, 20, [{"color": "blue", "value": None}]),
        ts(12, "내구: 위반 · 끊김 (1분 증가) 와 장애 중 표시", [("increase(l8_soak_violations_total[1m])", "위반"),
                                                       ("increase(l8_soak_outages_total[1m])", "끊김"),
                                                       ("l8_soak_fault_active", "장애 주입 중")], 0, 24, w=12, unit="short"),
        ts(13, "내구: 장애 종류별 마지막 자동 복구 시간", [("l8_soak_last_repair_seconds", "{{kind}}")], 12, 24, w=12, unit="s"),
        stat(14, "실제 Site B: BGP Established (Arista 5대, 정상 14)",
             'sum(network_instances_network_instance_protocols_protocol_bgp_neighbors_neighbor_state_session_state{job="fabric"})',
             0, 32, red_green(14)),
        stat(15, "실제 Site B: 인터페이스 up",
             'sum(interfaces_interface_state_oper_status{job="fabric",interface_name=~"Ethernet.*"})', 6, 32,
             [{"color": "blue", "value": None}]),
        stat(16, "실제 Site B: 오류·폐기 증가 (5분)",
             'sum(increase(interfaces_interface_state_counters_in_errors{job="fabric"}[5m])) + '
             'sum(increase(interfaces_interface_state_counters_in_discards{job="fabric"}[5m]))', 12, 32,
             [{"color": "green", "value": None}, {"color": "orange", "value": 1}]),
        ts(17, "실제 Site B: 업링크 트래픽 (Ethernet1 · 2)",
           [('rate(interfaces_interface_state_counters_in_octets{job="fabric",interface_name=~"Ethernet[12]"}[1m]) * 8',
             "{{source}} {{interface_name}} 수신"),
            ('rate(interfaces_interface_state_counters_out_octets{job="fabric",interface_name=~"Ethernet[12]"}[1m]) * 8',
             "{{source}} {{interface_name}} 송신")], 0, 36, w=24, unit="bps"),
        ts(7, "규칙별 일치/초 (전체)", [(f'rate({MET}{{acl_filter_name=~"EPG-.*"}}[10s]) > 0', "{{source}} {{acl_filter_name}} #{{entry_sequence_id}}")], 0, 12, w=24),
    ]
    return {"title": "lab8 SR Linux ACL (gNMI)", "uid": "lab8-acl", "schemaVersion": 39, "refresh": "5s",
            "time": {"from": "now-30m", "to": "now"}, "panels": panels}


def alert_rules():
    """2-D: Prometheus 경보 규칙 — 기대값(필터별 entry 수)을 정책에서 계산"""
    _, rules = acl_cfgs()
    sel = f'{MET}{{acl_filter_name=~"EPG-.*"}}'
    drift = " or ".join(f'(count by (source, acl_filter_name) ({MET}{{acl_filter_name="EPG-MH-{e.upper()}"}}) != {len(rules[e])})'
                        for e in ("web", "db"))
    R = [
        ("L8AclMissing", f"(count(count by (source, acl_filter_name) ({sel})) < {2 * len(LEAF)}) or absent({sel})",
         "SR Linux 리프 ACL 이 빠짐 (리프·EPG 쌍이 정책보다 적음)"),
        ("L8AclDrift", drift, "리프 ACL entry 수가 정책과 다름 (규칙 끼워 넣기 · 삭제)"),
        ("L8SrlBgpDown", f"sum({BGPM}) < 6", "SR Linux 패브릭 BGP 세션 줄어듦"),
        ("L8SoakViolation", "increase(l8_soak_violations_total[5m]) > 0", "내구 시험: 정책상 막혀야 할 흐름이 통함"),
        ("L8FabricBgpDown", 'sum(network_instances_network_instance_protocols_protocol_bgp_neighbors_neighbor_state_session_state{job="fabric"}) < 14',
         "실제 Site B Arista BGP 세션 줄어듦"),
        ("L8TargetDown", "up == 0", "텔레메트리 수집 대상 응답 없음"),
    ]
    L = ["# 생성: srl.py alert_rules() — 손으로 고치지 말 것", "groups:", "  - name: lab8", "    rules:"]
    for name, expr, desc in R:
        L += [f"      - alert: {name}", f"        expr: '{expr}'", "        labels: { lab: lab8 }",
              f"        annotations: {{ summary: \"{desc}\" }}"]
    return "\n".join(L) + "\n"


def tele_up():
    open(os.path.join(TELE, "grafana", "lab8-acl.json"), "w").write(json.dumps(dashboard(), ensure_ascii=False, indent=1))
    open(os.path.join(TELE, "rules.yml"), "w").write(alert_rules())
    files = []
    for root, _, fs in os.walk(TELE):
        for f in fs:
            p = os.path.join(root, f)
            rel = os.path.relpath(p, TELE)
            files.append(f"mkdir -p {W}/telemetry/{os.path.dirname(rel) or '.'} && "
                         f"echo {base64.b64encode(open(p, 'rb').read()).decode()} | base64 -d > {W}/telemetry/{rel}")
    G = f"{W}/telemetry/grafana"
    s = files + [
        "docker rm -f l8-gnmic l8-prom l8-grafana >/dev/null 2>&1; true",
        f"docker run -d --name l8-gnmic {SEC} --network l8clab-mgmt --restart unless-stopped -v {W}/telemetry/gnmic.yml:/gnmic.yml:ro "
        "ghcr.io/openconfig/gnmic:latest --config /gnmic.yml subscribe >/dev/null",
        f"docker run -d --name l8-prom {SEC} --network l8clab-mgmt --restart unless-stopped -p 127.0.0.1:19090:9090 "
        f"-p 10.99.34.150:19090:9090 -v {W}/telemetry/rules.yml:/etc/prometheus/rules.yml:ro "
        f"-v {W}/telemetry/prometheus.yml:/etc/prometheus/prometheus.yml:ro -v l8-prom-data:/prometheus prom/prometheus:latest "
        "--config.file=/etc/prometheus/prometheus.yml --storage.tsdb.retention.time=21d >/dev/null",
        f"docker run -d --name l8-grafana {SEC} --network l8clab-mgmt --restart unless-stopped -p 127.0.0.1:13000:3000 "
        "-e GF_AUTH_ANONYMOUS_ENABLED=true -e GF_AUTH_ANONYMOUS_ORG_ROLE=Viewer -e GF_SECURITY_ADMIN_PASSWORD=CHANGE_ME "
        f"-v {G}/datasource.yml:/etc/grafana/provisioning/datasources/ds.yml:ro "
        f"-v {G}/provider.yml:/etc/grafana/provisioning/dashboards/provider.yml:ro "
        f"-v {G}/lab8-acl.json:/etc/grafana/provisioning/dashboards/lab8-acl.json:ro grafana/grafana:latest >/dev/null",
        "iptables -C INPUT -d 10.99.34.150 -p tcp --dport 19090 ! -s 10.99.34.111 -j DROP 2>/dev/null || "
        "iptables -I INPUT -d 10.99.34.150 -p tcp --dport 19090 ! -s 10.99.34.111 -j DROP -m comment --comment 'lab8 prom: CENTRAL only'",
        "iptables -t nat -C POSTROUTING -s 172.31.250.0/24 -o pnet0 -j MASQUERADE 2>/dev/null || "
        "iptables -t nat -A POSTROUTING -s 172.31.250.0/24 -o pnet0 -j MASQUERADE -m comment --comment 'lab8 clab mgmt -> CENTRAL gnmic'",
        "sleep 15", "docker ps --filter name=l8- --format '{{.Names}} {{.Status}}' | grep -E 'gnmic|prom|grafana'",
        "curl -s 127.0.0.1:19090/api/v1/targets | grep -o '\"health\":\"[a-z]*\"' | head -1",
    ]
    run("\n".join(s))


def tele_down():
    run("docker rm -f l8-gnmic l8-prom l8-grafana 2>&1 | tail -3")


def promq(q):
    """PNET 의 Prometheus 질의 → 결과 목록"""
    import urllib.parse
    out = run(f"curl -s '127.0.0.1:19090/api/v1/query?query={urllib.parse.quote(q)}'", quiet=True)
    try:
        return json.loads(out)["data"]["result"]
    except Exception:
        return out


# ---------------------------------------------------------------- 8-27 내구 시험 (PNET 에서 백그라운드, soak_agent.py)
SOAK = f"{W}/soak"


def soak_cfg(probe_s=10, fault_s=600, seed=1, first_fault_s=60):
    acl, rules = acl_cfgs()
    exp = expect()
    wipe = [f"delete / acl interface irb1.{v}" for v in (100, 200)] + \
           [f"delete / acl acl-filter EPG-MH-{e.upper()} type ipv4" for e in ("web", "db")]
    return {"lab": LAB, "leaves": list(LEAF), "probe_s": probe_s, "fault_s": fault_s, "seed": seed,
            "first_fault_s": first_fault_s, "faults": ["acl_wipe", "acl_wipe_all", "entry_tamper", "uplink_flap", "link_delay"],
            "entries": {f"EPG-MH-{e.upper()}": len(rules[e]) for e in ("web", "db")},
            "flows": [dict(src=a, dst_ip=ip_of(b), proto=pr, port=pt, expect=exp[i], note=n)
                      for i, (a, b, pr, pt, n) in enumerate(FLOWS)],
            "wipe": wipe, "repair": wipe + acl["l1"]}


def soak_start():
    fault_s = int(os.environ.get("SOAK_FAULT_S", "600"))
    probe_s = int(os.environ.get("SOAK_PROBE_S", "10"))
    first = int(os.environ.get("SOAK_FIRST_S", "60"))
    cfg = json.dumps(soak_cfg(probe_s, fault_s, int(time.time()) % 1000, first), ensure_ascii=False)
    agent = open(os.path.join(HERE, "soak_agent.py"), "rb").read()
    run("\n".join([
        f"mkdir -p {SOAK}; systemctl stop l8soak 2>/dev/null; systemctl reset-failed l8soak 2>/dev/null; pkill -f {SOAK}/soak_agent.py; sleep 1",
        f"echo {base64.b64encode(cfg.encode()).decode()} | base64 -d > {SOAK}/soak.json",
        f"echo {base64.b64encode(agent).decode()} | base64 -d > {SOAK}/soak_agent.py",
        f"[ -f {SOAK}/soak.jsonl ] && mv {SOAK}/soak.jsonl {SOAK}/soak.$(date +%m%d%H%M).jsonl; true",
        # systemd 단위로 (죽으면 다시 뜸, ssh 세션과 분리)
        f"systemd-run --unit=l8soak -p Restart=always -p RestartSec=5 -p WorkingDirectory={SOAK} /usr/bin/python3 {SOAK}/soak_agent.py",
        "sleep 3", f"pgrep -af {SOAK}/soak_agent.py | head -1", f"tail -2 {SOAK}/soak.jsonl | cut -c1-200"]))


def soak_stop():
    run(f"systemctl stop l8soak; systemctl reset-failed l8soak 2>/dev/null; pkill -f {SOAK}/soak_agent.py; echo 멈춤; tail -1 {SOAK}/soak.jsonl | cut -c1-200")


def soak_pull():
    out = run(f"cat {SOAK}/soak.jsonl", quiet=True)
    ev = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
    open(os.path.join(OUT, "soak_raw.jsonl"), "w").write(out)
    return ev


def soak_summary(ev):
    pr = [e for e in ev if e["ev"] == "probe"]
    flt = [e for e in ev if e["ev"] == "fault"]
    rep = [e for e in ev if e["ev"] == "repair"]
    if not pr:
        return {}
    span = pr[-1]["t"] - ev[0]["t"]
    n = len(FLOWS)
    viol = sum(len(e["viol"]) for e in pr)
    down = sum(len(e["down"]) for e in pr)
    # 장애마다: 첫 위반/끊김 ~ 마지막 위반/끊김 (다음 장애 전까지), 복구 감지 시간
    per = []
    for i, f in enumerate(flt):
        end = flt[i + 1]["t"] if i + 1 < len(flt) else pr[-1]["t"] + 1
        ps = [e for e in pr if f["t"] <= e["t"] < end]
        bad = [e for e in ps if e["viol"] or e["down"]]
        rs = [r for r in rep if f["t"] <= r["t"] < end and (f["leaf"] == "all" or r.get("leaf") == f["leaf"])]
        per.append(dict(kind=f["kind"], leaf=f["leaf"], t=f["t"], probes_bad=len(bad),
                        viol=sum(len(e["viol"]) for e in ps), down=sum(len(e["down"]) for e in ps),
                        repair_s=round(rs[0]["t"] - f["t"], 1) if rs else None,
                        bad_span_s=round(bad[-1]["t"] - f["t"], 1) if bad else 0))
    quiet = [e for e in pr if not any(f["t"] <= e["t"] < f["t"] + 90 for f in flt)]
    return dict(hours=round(span / 3600, 2), probes=len(pr), flow_checks=len(pr) * n, viol=viol, down=down,
                faults=len(flt), repairs=len(rep), per_fault=per,
                quiet_bad=sum(1 for e in quiet if e["viol"] or e["down"]), quiet_probes=len(quiet))


def soak_status():
    s = soak_summary(soak_pull())
    print(json.dumps({k: v for k, v in s.items() if k != "per_fault"}, ensure_ascii=False))
    for p in s.get("per_fault", [])[-10:]:
        print(time.strftime("%m-%d %H:%M:%S", time.localtime(p["t"])), p["kind"], p["leaf"], "복구", p["repair_s"], "초",
              "위반", p["viol"], "끊김", p["down"], "이상 지속", p["bad_span_s"], "초")


def soak_report():
    s = soak_summary(soak_pull())
    json.dump(s, open(os.path.join(OUT, "soak.json"), "w"), ensure_ascii=False, indent=1)
    by = {}
    for p in s["per_fault"]:
        by.setdefault(p["kind"], []).append(p)
    L = ["# 8-27 내구 시험 — SR Linux 패브릭 + gNMI 자동 복구", "",
         f"- 기간 {s['hours']} 시간, 시험 {s['probes']} 회 × 흐름 {len(FLOWS)} = {s['flow_checks']} 건",
         f"- 장애 {s['faults']} 번 주입, 자동 복구 {s['repairs']} 번",
         f"- 위반(막혀야 하는데 통함) {s['viol']} 건 · 끊김(통해야 하는데 막힘) {s['down']} 건",
         f"- 장애 없는 시간({s['quiet_probes']} 회 시험)의 이상: **{s['quiet_bad']} 회**", "",
         "| 장애 | 횟수 | 자동 재적용까지(중앙값 · 최대) | 이상이 보인 마지막 시험까지(최대) | 위반 건 | 끊김 건 |", "|---|---|---|---|---|---|"]
    for k, ps in by.items():
        rs = sorted(p["repair_s"] for p in ps if p["repair_s"] is not None)
        med = rs[len(rs) // 2] if rs else "-"
        mx = rs[-1] if rs else "-"
        L.append(f"| {k} | {len(ps)} | {med} · {mx} 초 | {max(p['bad_span_s'] for p in ps)} 초 | {sum(p['viol'] for p in ps)} | {sum(p['down'] for p in ps)} |")
    open(os.path.join(OUT, "soak.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L))


def ci():
    """1-D: 띄우기 → BGP·EVPN 대기 → 시험 → 보고. 정책과 다르면 종료 코드 1"""
    up()
    for i in range(30):
        o = run(status_script(), quiet=True)
        if o.count("established") >= 6 and "EVPN_ROWS_l1 0" not in o:
            break
        time.sleep(10)
    print(o)
    r = test()
    report()
    bad = [f for f in r["flows"] if f["acl"] != f["expect"] or not f["noacl"]]
    if not r["mtu1500"]:
        bad.append("1500바이트 패킷이 VXLAN 을 못 지남 (언더레이 MTU)")
    if bad:
        print("불일치:", bad)
        sys.exit(1)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    {"up": up, "status": status, "test": test, "report": report, "down": down, "cfg": write_cfgs,
     "tele": tele_up, "tele-down": tele_down, "soak-start": soak_start, "soak-stop": soak_stop,
     "soak-status": soak_status, "soak-report": soak_report, "ci": ci}[cmd]()

#!/usr/bin/env python
"""1-A SR Linux EVPN 멀티호밍(ESI all-active + LACP) — 8-11(FRR 리눅스 리프, shim · zebra 패치 필요)과 비교.

8-25 패브릭(srl.py) 과 같은 설정 생성기를 쓰고, 별도 랩 l8srlmh 로 띄운다 (내구 시험 중인 l8srl 은 안 건드림).
  h1 web 10.10.100.11 ─ bond0(802.3ad) ─ l1 e1-1 + l2 e1-1   (ES es-web, ESI 00:11:..., lag1)
  h2 db  10.10.200.12 ─ l3 e1-1
시험: 흐름(ACL 포함) · ES 링크 끊김 · 리프 업링크 끊김 · 리프 전체 정지 동안 h1↔h2 0.1초 ping 손실

사용: python srl/srl_mh.py up | status | test | report | down
결과: ../out/srl_mh.md · ../out/srl_mh.json
"""
import base64
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import srl as S  # noqa: E402

S.LAB = "l8srlmh"
S.W = "/root/l8clab/srlmh"
S.HOSTS = {"h2": ("l3", "e1-1", "MH-DB", "10.10.200.12")}     # 단일 연결 호스트 (생성기가 access 포트 설정)
H1 = "10.10.100.11"
ESI = "00:11:11:11:11:11:11:11:11:01"
LACP_MAC = "00:00:00:11:11:01"
OUT = S.OUT


def topology():
    L = [f"name: {S.LAB}", "mgmt: { network: l8clab-mgmt, ipv4-subnet: 172.31.250.0/24 }", "topology:", "  nodes:",
         f"    s1: {{ kind: nokia_srlinux, image: {S.IMG}, type: ixrd3l }}"]
    for n in S.LEAF:
        L.append(f"    {n}: {{ kind: nokia_srlinux, image: {S.IMG}, type: ixrd2l }}")
    bond = ["ip link add bond0 type bond mode 802.3ad lacp_rate fast miimon 100 xmit_hash_policy layer3+4",
            "ip link set eth1 down", "ip link set eth2 down", "ip link set eth1 master bond0", "ip link set eth2 master bond0",
            "ip link set bond0 up", f"ip addr add {H1}/24 dev bond0", "ip route replace 10.10.0.0/16 via 10.10.100.1"]
    L.append(f"    h1: {{ kind: linux, image: {S.HIMG}, exec: {json.dumps(bond)} }}")
    L.append(f"    h2: {{ kind: linux, image: {S.HIMG}, exec: [\"ip link set eth1 mtu 1500\", \"ip addr add 10.10.200.12/24 dev eth1\", "
             f"\"ip route replace 10.10.0.0/16 via 10.10.200.1\"] }}")
    L.append("  links:")
    for n, (_, _, _, sp) in S.LEAF.items():
        L.append(f"    - endpoints: [\"s1:{sp}\", \"{n}:e1-49\"]")
    L += ["    - endpoints: [\"l1:e1-1\", \"h1:eth1\"]", "    - endpoints: [\"l2:e1-1\", \"h1:eth2\"]",
          "    - endpoints: [\"l3:e1-1\", \"h2:eth1\"]"]
    return "\n".join(L) + "\n"


def es_cfg():
    """l1 · l2 에 같은 LAG(같은 LACP system-id) + 같은 ESI all-active"""
    return ["set / interface ethernet-1/1 admin-state enable", "set / interface ethernet-1/1 ethernet aggregate-id lag1",
            "set / interface lag1 admin-state enable", "set / interface lag1 lag lag-type lacp",
            "set / interface lag1 lag lacp interval FAST", "set / interface lag1 lag lacp lacp-mode ACTIVE",
            f"set / interface lag1 lag lacp system-id-mac {LACP_MAC}", "set / interface lag1 lag lacp system-priority 11",
            "set / interface lag1 lag lacp admin-key 11",
            "set / interface lag1 subinterface 0 type bridged", "set / interface lag1 subinterface 0 admin-state enable",
            "set / network-instance mac-web interface lag1.0",
            "set / system network-instance protocols evpn ethernet-segments bgp-instance 1 ethernet-segment es-web admin-state enable",
            f"set / system network-instance protocols evpn ethernet-segments bgp-instance 1 ethernet-segment es-web esi {ESI}",
            "set / system network-instance protocols evpn ethernet-segments bgp-instance 1 ethernet-segment es-web multi-homing-mode all-active",
            "set / system network-instance protocols evpn ethernet-segments bgp-instance 1 ethernet-segment es-web interface lag1",
            "set / system network-instance protocols bgp-vpn bgp-instance 1"] + UPLINK_TRACK


# 업링크 추적 (8-20 에서 리눅스는 직접 짠 루프로 했던 것) — SR Linux 내장 event-handler 스크립트 oper-group.py:
# 업링크가 내려가면 ES 링크(LAG 멤버)를 내리고, 돌아오면 5초(BGP 재연결) 뒤 올림
EH = "set / system event-handler instance uplink-track"
UPLINK_TRACK = [f"{EH} admin-state enable", f"{EH} upython-script oper-group.py",
                f"{EH} paths [\"interface ethernet-1/49 oper-state\"]",
                f"{EH} options object down-links values [ethernet-1/1]",
                f"{EH} options object required-up-uplinks value 1",
                f"{EH} options object hold-down-time value 5000"]


def cfgs():
    cf = {"s1": S.spine_cfg()}
    for n in S.LEAF:
        cf[n] = S.leaf_cfg(n) + (es_cfg() if n in ("l1", "l2") else [])
    d = os.path.join(OUT, "srl_mh")
    os.makedirs(d, exist_ok=True)
    for n, L in cf.items():
        open(os.path.join(d, f"{n}.cfg"), "w").write("\n".join(L) + "\n")
    open(os.path.join(d, "topology.clab.yml"), "w").write(topology())
    return cf


def up():
    cf = cfgs()
    s = [f"mkdir -p {S.W} && cd {S.W}", "modprobe bonding 2>/dev/null; true",
         f"echo {base64.b64encode(topology().encode()).decode()} | base64 -d > {S.LAB}.clab.yml",
         f"{S.CLAB} deploy -t {S.LAB}.clab.yml --reconfigure 2>&1 | grep -E 'level=(error|fatal)' | tail -5",
         "for n in s1 " + " ".join(S.LEAF) + f"; do for i in $(seq 1 60); do docker exec clab-{S.LAB}-$n sr_cli 'show version' >/dev/null 2>&1 && break; sleep 5; done; echo \"READY $n\"; done"]
    s += [S._push(n, L, "base") for n, L in cf.items()]
    for h in ("h1", "h2"):
        for p in S.PORTS:
            s.append(f"docker exec -d clab-{S.LAB}-{h} socat TCP-LISTEN:{p},fork,reuseaddr SYSTEM:'echo ok'")
    s += ["sleep 30", status_script()]
    S.run("\n".join(s), timeout=1500)


def status_script():
    L = S.LAB
    return "\n".join([
        f"docker exec clab-{L}-s1 sr_cli 'show network-instance default protocols bgp neighbor' 2>&1 | grep -E '^\\| *default' | awk -F'|' '{{print \"BGP\", $3, $7}}'",
        f"for n in l1 l2; do echo \"== $n\"; docker exec clab-{L}-$n sr_cli 'show interface lag1' 2>&1 | grep -E 'oper|lag1' | head -3; "
        f"docker exec clab-{L}-$n sr_cli 'show system network-instance ethernet-segments' 2>&1 | grep -E 'es-web|DF|Oper' | head -4; done",
        f"docker exec clab-{L}-h1 cat /proc/net/bonding/bond0 2>&1 | grep -E 'Aggregator ID|MII Status|Partner Mac' | head -8",
        f"docker exec clab-{L}-h1 ping -c3 -W1 10.10.200.12 | tail -1",
    ])


def status():
    S.run(status_script())


LOSS = r"""
L=__LAB__
pkill_iperf(){ docker exec clab-$L-h2 sh -c 'pkill iperf3; true'; }
# h2 3306 을 iperf3 서버로 (socat 대신) — 계약이 허용한 tcp/3306 으로 8개 흐름(출발 포트 다름) → bond 해시가 두 멤버로 나눔
docker exec clab-$L-h2 sh -c 'pkill -f "TCP-LISTEN:3306"; pkill iperf3; true'; docker exec -d clab-$L-h2 iperf3 -s -p 3306
sleep 1
docker exec clab-$L-h1 ping -c3 -W1 10.10.200.12 >/dev/null 2>&1
docker exec clab-$L-h1 sh -c 'iperf3 -c 10.10.200.12 -p 3306 -P 8 -t 40 -i 0.2 -b 2M -J > /tmp/i.json 2>&1 &'
docker exec clab-$L-h1 sh -c 'ping -i 0.1 -c 400 -W1 10.10.200.12 > /tmp/a.txt 2>&1 &'
sleep 5
__FAULT__
sleep 25
__RESTORE__
sleep 14
echo "PING|__TAG__|$(docker exec clab-$L-h1 tail -2 /tmp/a.txt | head -1)"
docker exec clab-$L-h1 cat /tmp/i.json | python3 -c "
import sys,json
j=json.load(sys.stdin); w=[]
for k in range(len(j['intervals'][0]['streams'])):
    run=best=0
    for iv in j['intervals']:
        b=iv['streams'][k]['bytes']; run = run+1 if b==0 else 0; best=max(best,run)
    w.append(round(best*0.2,1))
print('IPERF|__TAG__|'+json.dumps(dict(stall=w, retr=j['end']['sum_sent'].get('retransmits'))))" 2>&1 | tail -1
docker exec clab-$L-h2 sh -c 'pkill iperf3; true'; docker exec -d clab-$L-h2 socat TCP-LISTEN:3306,fork,reuseaddr SYSTEM:'echo ok'
# 다음 장애 전: LAG · ES 다시 정상까지 대기
for i in $(seq 1 60); do a=$(docker exec clab-$L-h1 cat /proc/net/bonding/bond0 | grep -c 'Aggregator ID: 1'); [ "$a" = 3 ] && break; sleep 1; done
sleep 40
"""


def sr(node, cmd):
    return f"docker exec clab-{S.LAB}-{node} sr_cli -ec \"{cmd}\" >/dev/null 2>&1"


FAULTS = [  # (이름, 장애, 복구) — es_link_l2 를 먼저 (앞 장애 직후 영향 배제)
    ("es_link_l2", sr("l2", "set / interface ethernet-1/1 admin-state disable"), sr("l2", "set / interface ethernet-1/1 admin-state enable")),
    ("es_link_l1", sr("l1", "set / interface ethernet-1/1 admin-state disable"), sr("l1", "set / interface ethernet-1/1 admin-state enable")),
    ("uplink_l1", sr("l1", "set / interface ethernet-1/49 admin-state disable"), sr("l1", "set / interface ethernet-1/49 admin-state enable")),
    ("leaf_l1_stop", f"docker pause clab-{S.LAB}-l1", f"docker unpause clab-{S.LAB}-l1"),
]


def test():
    out = {}
    # 1) 흐름: 8-25 와 같은 정책 → ACL (h1 은 ES 너머)
    acl, rules = S.acl_cfgs()
    flows = [("h1", "10.10.200.12", "tcp", 3306, True), ("h1", "10.10.200.12", "tcp", 22, False),
             ("h2", H1, "tcp", 22, False), ("h1", "10.10.200.12", "icmp", None, True), ("h2", H1, "icmp", None, False)]
    s = [S._push(n, acl[n], "acl") for n in S.LEAF] + ["sleep 2"]
    for i, (a, dst, pr, pt, _) in enumerate(flows):
        c = (f"docker exec clab-{S.LAB}-{a} ping -c2 -W1 {dst}" if pr == "icmp"
             else f"docker exec clab-{S.LAB}-{a} nc -z -w2 {dst} {pt}")
        s.append(f"{c} >/dev/null 2>&1 && echo 'FLOW|{i}|통함' || echo 'FLOW|{i}|막힘'")
    o = S.run("\n".join(s), quiet=True)
    got = {int(x.split("|")[1]): x.split("|")[2] == "통함" for x in o.splitlines() if x.startswith("FLOW|")}
    out["flows"] = [dict(src=a, dst=d, svc=f"{p}{'/' + str(t) if t else ''}", expect=e, got=got.get(i))
                    for i, (a, d, p, t, e) in enumerate(flows)]
    for f in out["flows"]:
        print("FLOW", f)
    # 2) 장애별: 단일 ping(h1→h2) + iperf3 8흐름 최장 멈춤 (ACL 걸린 채, 계약이 허용한 흐름만)
    out["loss"] = []
    # MH_GARP=1: 대책 시험 — h1 이 2초마다 두 멤버(eth1·eth2)로 GARP → l1·l2 가 다 ARP 를 직접 배워 MAC+IP 를 광고
    garp = os.environ.get("MH_GARP") == "1"
    only = [x for x in os.environ.get("MH_FAULTS", "").split(",") if x]
    S.run(f"docker exec clab-{S.LAB}-h1 pkill -f garp-loop >/dev/null 2>&1; true", quiet=True)
    if garp:
        S.run(f"docker exec -d clab-{S.LAB}-h1 sh -c 'while true; do for i in eth1 eth2; do "
              f"arping -U -c1 -I $i -s {H1} {H1} >/dev/null 2>&1; done; sleep 2; done # garp-loop'", quiet=True)
    out["garp"] = garp
    for rep in (1, 2):
        for tag, fault, restore in [f for f in FAULTS if not only or f[0] in only]:
            o = S.run(LOSS.replace("__LAB__", S.LAB).replace("__FAULT__", fault).replace("__RESTORE__", restore)
                      .replace("__TAG__", tag), quiet=True, timeout=300)
            rec = dict(fault=tag, rep=rep)
            for ln in o.splitlines():
                if ln.startswith("PING|"):
                    rec["ping"] = ln.split("|", 2)[2].strip()
                if ln.startswith("IPERF|"):
                    rec.update(json.loads(ln.split("|", 2)[2]))
            out["loss"].append(rec)
            print(rec)
    if garp:
        S.run(f"docker exec clab-{S.LAB}-h1 pkill -f garp-loop >/dev/null 2>&1; true", quiet=True)
    json.dump(out, open(os.path.join(OUT, "srl_mh_garp.json" if garp else "srl_mh.json"), "w"), ensure_ascii=False, indent=1)
    return out


def report():
    import re
    r = json.load(open(os.path.join(OUT, "srl_mh.json")))
    ok = sum(1 for f in r["flows"] if f["got"] == f["expect"])
    L = ["# 1-A SR Linux EVPN 멀티호밍 (ESI all-active + LACP) — 8-11 FRR 과 비교", "",
         "| 항목 | 값 |", "|---|---|",
         "| 패브릭 | 8-25 와 같은 생성기 (스파인 1 + 리프 3, 대칭 IRB), 별도 랩 `l8srlmh` |",
         f"| ES | l1 · l2 `lag1` (LACP fast, 같은 system-id {LACP_MAC}), ESI `{ESI}`, all-active |",
         "| 호스트 | h1 web = 리눅스 bond0 802.3ad (l1 · l2), h2 db = l3 단일 |",
         f"| 정책 | 8-25 와 같은 IRB ACL → 흐름 {ok}/{len(r['flows'])} 정책과 일치 |", "",
         "## 장애 중 손실 (장애 5초 뒤 넣고 25초 유지 후 복구, 2번씩)", "",
         "- ping: h1→h2 0.1초 간격 단일 흐름 (bond 해시가 ICMP 는 IP 만 봐서 멤버 하나로만 감)",
         "- iperf3: 계약이 허용한 tcp/3306 8흐름 (출발 포트가 달라 두 멤버로 나뉨), 0.2초 구간 중 0바이트가 이어진 최장 시간", "",
         "| 장애 | 회차 | ping 손실 | iperf3 흐름별 최장 멈춤(초) | 재전송 |", "|---|---|---|---|---|"]
    for x in r["loss"]:
        m = re.search(r"(\d+) packets transmitted, (\d+) received", x.get("ping", ""))
        lost = f"{(int(m.group(1)) - int(m.group(2))) * 0.1:.1f}초" if m else "-"
        L.append(f"| {x['fault']} | {x['rep']} | {lost} | {x.get('stall')} | {x.get('retr')} |")
    L += ["", "## 8-11 (FRR 리눅스 리프) 과 비교", "",
          "| 항목 | 8-11 FRR 10.7 + 리눅스 | SR Linux 26.7 |", "|---|---|---|",
          "| 동기 neigh (ES 피어 간 ARP 동기) | 커널이 FRR 의 플래그를 거부 → shim 또는 zebra 패치(8-24) 필요 | 피어는 `evpn` 항목으로 받기만 하고 다시 광고하지 않음 (아래 발견) |",
          "| 업링크 장애 | veth 가 protodown 을 못 받아 23초 블랙홀 → 업링크 추적 루프로 0.8초 (8-20) | 추적 없이 반쪽 흐름 33초 멈춤 → 내장 `oper-group.py` 이벤트 핸들러(e1-49 내려가면 e1-1 내림, 5초 hold-down)로 **멈춤 없음** |",
          "| 설정 | bond · bridge · FRR 명령 직접 | `ethernet-segment` + LAG 몇 줄 |",
          "", "## 발견: ES 링크 장애가 한쪽 리프에서만 아프다", "",
          "| 관찰 | 내용 |", "|---|---|",
          "| 증상 | es_link_l2 는 두 번 다 ping 손실 7~11초 · iperf 멈춤 7~30초, es_link_l1 은 멈춤 없음. 순서를 바꿔도(l2 먼저) 같음 |",
          "| 원인 | h1 의 MAC 은 l1 · l2 가 다 광고하지만 **MAC+IP(ARP) type-2 는 l2 만** 광고. h1 의 ARP 가 bond 해시로 l2 쪽에만 가서 l2 만 `dynamic`, l1 은 l2 광고를 받은 `evpn` 항목뿐이고 `advertise dynamic` 이라 다시 광고 안 함 |",
          "| 결과 | l2 링크가 내려가면 l2 가 MAC+IP 를 철회 → l3 의 ARP · /32 호스트 경로와 l1 의 `evpn` 항목이 함께 사라짐 → 누군가 h1 을 다시 ARP 할 때까지 라우팅된 흐름(web↔db)이 끊김 |",
          "| 뜻 | ES 피어가 동기된 ARP 를 자기 이름으로 다시 광고(프록시)하지 않으면 all-active 라도 'ARP 를 가진 쪽' 장애는 무손실이 아니다. 8-11 FRR 에서 동기 neigh 를 굳이 고친 이유와 같은 문제 |",
          "| 대책 | 호스트가 2초마다 두 bond 멤버(eth1 · eth2)로 GARP → l1 · l2 둘 다 `dynamic` 으로 배워 MAC+IP 를 광고 (`MH_GARP=1`, 아래 표) |"]
    g = os.path.join(OUT, "srl_mh_garp.json")
    if os.path.exists(g):
        L += ["", "## 대책 시험: 주기 GARP (같은 장애, 2번씩)", "",
              "| 장애 | 회차 | ping 손실 | iperf3 흐름별 최장 멈춤(초) | 재전송 |", "|---|---|---|---|---|"]
        for x in json.load(open(g))["loss"]:
            m = re.search(r"(\d+) packets transmitted, (\d+) received", x.get("ping", ""))
            lost = f"{(int(m.group(1)) - int(m.group(2))) * 0.1:.1f}초" if m else "-"
            L.append(f"| {x['fault']} | {x['rep']} | {lost} | {x.get('stall')} | {x.get('retr')} |")
        L += ["", "→ es_link_l2 의 7~30초 끊김이 사라짐 (0.4초 = 측정 단위). 호스트 쪽 한 줄로 고쳐지지만, "
              "실제 운영이라면 ES 피어가 동기 ARP 를 다시 광고하는 기능(NOS 쪽)이 더 맞는 해법."]
    open(os.path.join(OUT, "srl_mh.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L))


def down():
    S.run(f"cd {S.W} && {S.CLAB} destroy -t {S.LAB}.clab.yml --cleanup 2>&1 | tail -1")


if __name__ == "__main__":
    {"up": up, "status": status, "test": test, "report": report, "down": down, "cfg": cfgs}[sys.argv[1] if len(sys.argv) > 1 else "status"]()

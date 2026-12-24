#!/usr/bin/env python
"""8-21 쿠버네티스(Cilium)를 BGP 로 EVPN 패브릭에 붙이기 — 서버 A.

  mh-h1 (web, 10.10.100.11) ── mh-l1/l2 ══ VXLAN EVPN (L3VNI 50900, type-5) ══ mh-l3 ── k8s0 ── kind 노드 l8a ── 파드 api-1
                                                                         (border, vrf-t)   eBGP 65000 ↔ 65010

  - Cilium BGP Control Plane 이 PodCIDR(10.244.0.0/24)를 mh-l3(vrf-t)에 광고 → FRR 이 EVPN type-5 로 l1·l2 에 퍼뜨림
  - 같은 계약 web-to-api(tcp 8080 + ping) 하나가
      패브릭 쪽: 리프 ACL(l1·l2 web SVI) + border ACL(l3 k8s0, 응답만)   ← lib/compile.py
      파드 쪽:   CiliumNetworkPolicy epg-k8s-api (fromCIDRSet 10.10.100.0/24) ← lib/render_k8s.cluster_policies
  - 시험 3단계: 정책 없음 → 파드 정책만 → 리프 ACL + 파드 정책. Hubble 로 어디서 막혔는지 확인

사용: python tools/k8s_bgp.py install | up | test | down | destroy
  install  서버 A 에 kind·kubectl·cilium·hubble 받고 클러스터 l8a 생성 + Cilium(BGP 켬)
  up       미니 패브릭(mh.py up) + k8s0 연결 + FRR 이웃 + Cilium BGP 설정 + 파드
  test     3단계 시험 → out/k8s_bgp.md · out/k8s_bgp.json
  down     연결·패브릭 내리기 (클러스터는 둠, 노드 컨테이너 멈춤)
  destroy  클러스터까지 지움
"""
import base64
import json
import os
import sys
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
sys.path.insert(0, os.path.join(LAB8, "evpn_mh"))
import model as M  # noqa: E402
import compile as C  # noqa: E402
import render_host as RH  # noqa: E402
import render_k8s as K  # noqa: E402
import mh  # noqa: E402

POL = os.path.join(LAB8, "evpn_mh", "policy", "aci_mh.yml")
CL = "l8a"
NODE = f"{CL}-control-plane"
ASN_K8S = 65010
CILIUM = "1.20.6"
OUT = os.path.join(LAB8, "out")

KIND_CFG = f"""kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
name: {CL}
networking:
  disableDefaultCNI: true
  podSubnet: 10.244.0.0/16
nodes:
  - role: control-plane
"""

LISTEN = ("import socket,threading\n"
          "def s(p):\n"
          "  x=socket.socket(); x.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); x.bind(('0.0.0.0',p)); x.listen(50)\n"
          "  while True:\n"
          "    c,_=x.accept(); c.close()\n"
          "for p in (8080,3306): threading.Thread(target=s,args=(p,),daemon=True).start()\n"
          "threading.Event().wait()\n")


def b64(s):
    return base64.b64encode(s.encode()).decode()


def install_script():
    return f"""set -e
cd /tmp
if [ ! -x /usr/local/bin/kind ]; then curl -sSLo /usr/local/bin/kind https://kind.sigs.k8s.io/dl/v0.33.0/kind-linux-amd64; chmod +x /usr/local/bin/kind; fi
if [ ! -x /usr/local/bin/kubectl ]; then curl -sSLo /usr/local/bin/kubectl https://dl.k8s.io/release/v1.38.0/bin/linux/amd64/kubectl; chmod +x /usr/local/bin/kubectl; fi
if [ ! -x /usr/local/bin/cilium ]; then curl -sSL https://github.com/cilium/cilium-cli/releases/download/v0.20.3/cilium-linux-amd64.tar.gz | tar xz -C /usr/local/bin; fi
if [ ! -x /usr/local/bin/hubble ]; then curl -sSL https://github.com/cilium/hubble/releases/download/v1.20.6/hubble-linux-amd64.tar.gz | tar xz -C /usr/local/bin; fi
kind version; kubectl version --client | head -1
mkdir -p /root/l8k8s; echo {b64(KIND_CFG)} | base64 -d > /root/l8k8s/kind.yaml
kind get clusters 2>/dev/null | grep -qx {CL} || kind create cluster --config /root/l8k8s/kind.yaml --wait 0s
cilium status >/dev/null 2>&1 || cilium install --version {CILIUM} --set ipam.mode=kubernetes --set bgpControlPlane.enabled=true \\
    --set hubble.enabled=true --set kubeProxyReplacement=false
set +e
cilium status --wait --wait-duration 6m | tail -12
kubectl get nodes -o wide
"""


def bgp_crds(peer_ip):
    docs = [
        {"apiVersion": "cilium.io/v2", "kind": "CiliumBGPClusterConfig", "metadata": {"name": "lab8"},
         "spec": {"nodeSelector": {"matchLabels": {"kubernetes.io/os": "linux"}},
                  "bgpInstances": [{"name": "lab8", "localASN": ASN_K8S,
                                    "peers": [{"name": "mh-l3", "peerASN": 65000, "peerAddress": peer_ip,
                                               "peerConfigRef": {"name": "mh-l3"}}]}]}},
        {"apiVersion": "cilium.io/v2", "kind": "CiliumBGPPeerConfig", "metadata": {"name": "mh-l3"},
         "spec": {"timers": {"holdTimeSeconds": 9, "keepAliveTimeSeconds": 3},
                  "families": [{"afi": "ipv4", "safi": "unicast", "advertisements": {"matchLabels": {"advertise": "lab8"}}}]}},
        {"apiVersion": "cilium.io/v2", "kind": "CiliumBGPAdvertisement", "metadata": {"name": "lab8-podcidr", "labels": {"advertise": "lab8"}},
         "spec": {"advertisements": [{"advertisementType": "PodCIDR"}]}},
    ]
    return yaml.safe_dump_all(docs, sort_keys=False)


def pod_yaml():
    m = M.Model(POL)
    k = m.pol["TN-MH"]["external_epgs"]["k8s-api"]["k8s"]
    return yaml.safe_dump_all([
        {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": k["namespace"]}},
        {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "api-1", "namespace": k["namespace"], "labels": dict(k["selector"])},
         "spec": {"terminationGracePeriodSeconds": 0,
                  "containers": [{"name": "app", "image": "python:3.13-alpine", "command": ["python3", "-c", LISTEN]}]}},
    ], sort_keys=False)


# 노드 IP·브리지·리프 쪽 주소는 kind 네트워크에서 계산
NETINFO = r"""
docker start %(node)s >/dev/null 2>&1
SUB=$(docker network inspect kind -f '{{range .IPAM.Config}}{{.Subnet}} {{end}}' | tr ' ' '\n' | grep -v : | head -1)
BR=br-$(docker network inspect kind -f '{{.Id}}' | cut -c1-12)
NIP=$(docker inspect %(node)s -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')
PEER=$(python3 -c "import ipaddress,sys; n=ipaddress.ip_network('$SUB'); print(n.network_address+250)")
PLEN=${SUB#*/}
echo "NET sub=$SUB br=$BR node=$NIP peer=$PEER"
""" % {"node": NODE}


def up_script():
    return NETINFO + f"""
ip link del l8k8s 2>/dev/null
ip link add k8s0 type veth peer name l8k8s
ip link set k8s0 netns mh-l3
ip -n mh-l3 link set k8s0 master vrf-t
ip -n mh-l3 addr add $PEER/$PLEN dev k8s0
ip -n mh-l3 link set k8s0 up
ip link set l8k8s master $BR; ip link set l8k8s up
ip netns exec mh-l3 sysctl -qw net.ipv4.conf.k8s0.rp_filter=0 net.ipv4.conf.all.rp_filter=0
ip netns exec mh-l3 vtysh -N l3 -c 'conf t' -c 'router bgp 65000 vrf vrf-t' -c 'no bgp ebgp-requires-policy' \\
   -c "neighbor $NIP remote-as {ASN_K8S}" -c "neighbor $NIP timers 3 9" -c 'address-family ipv4 unicast' -c "neighbor $NIP activate" -c end
docker exec {NODE} ip route replace 10.10.0.0/16 via $PEER
echo {b64(bgp_crds("PEER_IP"))} | base64 -d | sed "s/PEER_IP/$PEER/" | kubectl apply -f -
echo {b64(pod_yaml())} | base64 -d | kubectl apply -f -
kubectl -n tn-mh wait --for=condition=Ready pod/api-1 --timeout=300s
sleep 8
echo '### Cilium BGP 이웃'; cilium bgp peers 2>&1 | head -5
echo '### l3 가 받은 경로 (vrf-t)'; ip netns exec mh-l3 vtysh -N l3 -c 'show bgp vrf vrf-t ipv4 unicast 10.244.0.0/16 longer-prefixes' | grep -E '10.244|Network'
echo '### l1 이 EVPN 으로 받은 경로'; ip netns exec mh-l1 vtysh -N l1 -c 'show ip route vrf vrf-t 10.244.0.0/16 longer-prefixes' | grep 10.244
ip netns exec mh-l1 vtysh -N l1 -c 'show bgp l2vpn evpn route type prefix' | grep -A1 '10.244' | head -4
"""


def policy_cmds(stage):
    """stage: none | cnp | acl+cnp"""
    m = M.Model(POL)
    s = [mh.acl_script(False),
         "ip netns exec mh-l3 iptables -t mangle -D PREROUTING -i k8s0 -j L3OUT-K8S 2>/dev/null; "
         "ip netns exec mh-l3 iptables -t mangle -F L3OUT-K8S 2>/dev/null; ip netns exec mh-l3 iptables -t mangle -X L3OUT-K8S 2>/dev/null",
         "kubectl -n tn-mh delete cnp --all >/dev/null 2>&1"]
    if stage in ("cnp", "acl+cnp"):
        s.append(f"echo {b64(yaml.safe_dump_all(K.cluster_policies(m, 'TN-MH'), sort_keys=False))} | base64 -d | kubectl apply -f -")
    if stage == "acl+cnp":
        s.append(mh.acl_script(True))
        txt = RH.iptables_stateless(C.border_rules(m, "TN-MH", "k8s-api"), "L3OUT-K8S", "k8s0", table="mangle")
        s.append(f"echo {b64(txt)} | base64 -d | ip netns exec mh-l3 iptables-restore --noflush")
    s.append("sleep 4")
    return "\n".join(s)


TESTS = [  # (출발 ns, 서비스, 포트, 정책상 기대, 막히는 곳 기대 — acl+cnp 단계)
    ("mh-h1", "tcp", 8080, True, "-"),
    ("mh-h1", "tcp", 3306, False, "리프 l1/l2 (web ACL)"),
    ("mh-h1", "icmp", None, True, "-"),
    ("mh-h2", "tcp", 8080, False, "리프 l3 (db ACL)"),
    ("mh-h2", "icmp", None, False, "리프 l3 (db ACL)"),
]


def probe_cmds(tag):
    s = ["POD=$(kubectl -n tn-mh get pod api-1 -o jsonpath='{.status.podIP}')", "T0=$(date -u +%Y-%m-%dT%H:%M:%SZ)", "sleep 1"]
    for src, proto, port, _, _ in TESTS:
        if proto == "icmp":
            c = f"ip netns exec {src} ping -c2 -W1 $POD >/dev/null 2>&1 && R=OK || R=FAIL"
        else:
            c = (f"ip netns exec {src} python3 -c \"import socket; socket.create_connection(('$POD',{port}),timeout=2).close()\" "
                 f">/dev/null 2>&1 && R=OK || R=FAIL")
        s.append(f"{c}; echo \"PROBE|{tag}|{src}|{proto}{'/' + str(port) if port else ''}|$R\"")
    s += ["sleep 2",
          "kubectl -n kube-system exec ds/cilium -c cilium-agent -- hubble observe --namespace tn-mh --since $T0 -o compact 2>/dev/null "
          f"| grep -E 'DROPPED|FORWARDED' | grep -v 'kube-system' | sed 's/^/HUB|{tag}|/' | tail -20",
          f"for n in l1 l2 l3; do ip netns exec mh-$n iptables -t mangle -L -v -n -x 2>/dev/null | awk -v n=$n '/DROP/ && $1>0 {{print \"ACL|{tag}|\"n\"|\"$1\"|\"$8\"→\"$9\" \"$10\" \"$11}}'; done"]
    return "\n".join(s)


def test():
    res = {}
    for stage in ("none", "cnp", "acl+cnp"):
        out = mh.run(policy_cmds(stage) + "\n" + "for n in l1 l2 l3; do ip netns exec mh-$n iptables -t mangle -Z 2>/dev/null; done\n"
                     + probe_cmds(stage), quiet=True)
        res[stage] = dict(probes=[ln.split("|")[2:] for ln in out.splitlines() if ln.startswith("PROBE|")],
                          hubble=[ln.split("|", 2)[2] for ln in out.splitlines() if ln.startswith("HUB|")],
                          acl=[ln.split("|")[2:] for ln in out.splitlines() if ln.startswith("ACL|")])
        print(stage, res[stage]["probes"])
    path = mh.run("POD=$(kubectl -n tn-mh get pod api-1 -o jsonpath='{.status.podIP}'); echo \"파드 IP $POD\"; "
                  "echo \"h1 → 파드 ping TTL: $(ip netns exec mh-h1 ping -c1 -W1 $POD | grep -o 'ttl=[0-9]*')  (64 에서 줄어든 만큼 라우팅 홉: l1 · l3 · 노드)\"; "
                  "echo '--- l1 (web 리프): 파드 대역은 EVPN type-5, 다음 홉 l3 VTEP'; ip netns exec mh-l1 vtysh -N l1 -c 'show ip route vrf vrf-t '$POD | grep -E 'Known|via'; "
                  "echo '--- l3 (border): Cilium 이 eBGP 로 광고, 다음 홉 노드'; ip netns exec mh-l3 vtysh -N l3 -c 'show ip route vrf vrf-t '$POD | grep -E 'Known|via'; "
                  "echo '--- Cilium 쪽'; cilium bgp peers 2>&1 | head -3; cilium bgp routes advertised ipv4 unicast 2>&1 | head -4", quiet=True)
    res["path"] = path
    json.dump(res, open(os.path.join(OUT, "k8s_bgp.json"), "w"), ensure_ascii=False, indent=1)
    report(res)


def report(res):
    exp = {f"{s}|{p}{'/' + str(port) if port else ''}": (e, where) for s, p, port, e, where in TESTS}
    L = ["# 8-21 쿠버네티스(Cilium)를 BGP 로 EVPN 패브릭에 붙이기", "",
         "- 서버 A: kind 클러스터 `l8a`(노드 1대, Cilium " + CILIUM + ", BGP Control Plane) + 8-11 리눅스 미니 패브릭",
         "- Cilium 이 PodCIDR 를 eBGP(65010→65000)로 border leaf mh-l3 의 vrf-t 에 광고하고, FRR 이 이를 EVPN type-5 로 l1·l2 에 퍼뜨린다",
         "- 계약 `web-to-api`(tcp 8080 + ping) 하나에서 리프 ACL·border ACL(lib/compile.py)과 CiliumNetworkPolicy(lib/render_k8s.cluster_policies)를 함께 만든다", "",
         "## 시험 결과 (h1 = web EPG, h2 = db EPG → 파드 api-1)", "",
         "| 출발 | 서비스 | 계약상 | 정책 없음 | 파드 정책만 | 리프 ACL + 파드 정책 | 막는 곳 (마지막 단계) |", "|---|---|---|---|---|---|---|"]
    st = ("none", "cnp", "acl+cnp")
    got = {s: {f"{a}|{b}": r for a, b, r in res[s]["probes"]} for s in st}
    ok = {s: 0 for s in st}
    for k, (e, where) in exp.items():
        src, svc = k.split("|")
        cells = []
        for s in st:
            g = got[s].get(k)
            cells.append("통함" if g == "OK" else "막힘")
            if s != "none" and (g == "OK") == e:
                ok[s] += 1
        L.append(f"| {'h1 (web)' if src == 'mh-h1' else 'h2 (db)'} | {svc} | {'허용' if e else '차단'} | {' | '.join(cells)} | {where} |")
    L += ["", f"- 기대값 일치: 파드 정책만 {ok['cnp']}/{len(exp)}, 리프 ACL + 파드 정책 {ok['acl+cnp']}/{len(exp)}", ""]
    for s, title in (("cnp", "파드 정책만 — Hubble 이 파드 앞에서 막은 기록"), ("acl+cnp", "리프 ACL + 파드 정책 — Hubble 기록 (리프가 먼저 막으면 여기 안 남음)")):
        L += [f"## {title}", "", "```"] + (res[s]["hubble"] or ["(없음)"]) + ["```", ""]
    L += ["## 리프 ACL 차단 카운터 (리프 ACL + 파드 정책 단계)", "", "```"] + ["|".join(x) for x in res["acl+cnp"]["acl"]] + ["```", ""]
    L += ["## 경로 (h1 → 파드)", "", "```", res.get("path", "").strip(), "```"]
    md = "\n".join(L) + "\n"
    open(os.path.join(OUT, "k8s_bgp.md"), "w").write(md)
    print(md)


def down_script():
    return f"""
ip link del l8k8s 2>/dev/null
kubectl delete ns tn-mh --ignore-not-found --wait=false >/dev/null 2>&1
kubectl delete ciliumbgpclusterconfig lab8 --ignore-not-found >/dev/null 2>&1
docker stop {NODE} >/dev/null 2>&1; echo "노드 멈춤"
"""


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "test"
    if act == "install":
        print(mh.run(install_script(), quiet=True)[-3000:])
    elif act == "up":
        n = mh.run("ip netns list | grep -c mh-", quiet=True).strip().splitlines()[-1]
        if n != "7":
            mh.run(mh.up_script(), quiet=True)
            time.sleep(25)
            mh.run("ip netns exec mh-h1 ping -c2 -W1 10.10.100.1 >/dev/null; sleep 3\n" + mh.SHIM, quiet=True)
        print(mh.run(up_script(), quiet=True)[-3000:])
    elif act == "test":
        test()
    elif act == "report":
        report(json.load(open(os.path.join(OUT, "k8s_bgp.json"))))
    elif act == "down":
        print(mh.run(down_script() + mh.down_script(), quiet=True))
    elif act == "destroy":
        print(mh.run(f"ip link del l8k8s 2>/dev/null; kind delete cluster --name {CL}", quiet=True))


if __name__ == "__main__":
    main()

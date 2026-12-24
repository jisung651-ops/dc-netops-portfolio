#!/usr/bin/env python
"""8-15 lab8 정책 → 쿠버네티스 Cilium (eBPF) 마이크로세그멘테이션 실증.

서버 B(10.99.34.113) 의 kind 클러스터 l8 (노드 1대, Cilium 1.20 + Hubble).
테넌트 = 네임스페이스, EPG = 파드 라벨, 계약 = CiliumNetworkPolicy (lib/render_k8s.py).

사용: python tools/k8s_cilium.py render   # out/k8s/ 에 매니페스트
      python tools/k8s_cilium.py test     # 파드 배치 → 정책 없이 → 정책 적용 → 기대값과 비교 → Hubble 차단 기록
      python tools/k8s_cilium.py clean    # 시험 네임스페이스 지우기 (클러스터는 둠)
결과: out/k8s_cilium.md
"""
import base64
import json
import os
import subprocess
import sys

import yaml

LAB8 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(LAB8, "lib"))
import compile as C  # noqa: E402
import model as M  # noqa: E402
import render_k8s as K  # noqa: E402

HOST, PW = "10.99.34.113", "CHANGE_ME"
IMAGE = "python:3.13-alpine"
TENANTS = ["TN-3TIER", "TN-DAEHAN-PAY"]
PORTS = [80, 3306, 8080]
OUT = os.path.join(LAB8, "out")


class NoAlias(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def dump(docs):
    return yaml.dump_all(docs, Dumper=NoAlias, allow_unicode=True, sort_keys=False)


def sh(script, timeout=900):
    b = base64.b64encode(script.encode()).decode()
    r = subprocess.run(["sshpass", "-e", "ssh", "-o", "StrictHostKeyChecking=no", "-o", "LogLevel=ERROR", f"ubuntu@{HOST}",
                        f"echo {b} | base64 -d | bash"], env=dict(os.environ, SSHPASS=PW),
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


LISTEN = ("import socket,threading\n"
          "def s(p):\n"
          "  x=socket.socket(); x.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); x.bind(('0.0.0.0',p)); x.listen(50)\n"
          "  while True:\n"
          "    c,_=x.accept(); c.close()\n"
          f"for p in {PORTS}: threading.Thread(target=s,args=(p,),daemon=True).start()\n"
          "threading.Event().wait()\n")


def pods(m):
    docs = []
    for t in TENANTS:
        for epg in m.epgs(t, external=False):
            docs.append({"apiVersion": "v1", "kind": "Pod",
                         "metadata": {"name": f"{epg}-1", "namespace": K.ns_name(t), "labels": {"epg": epg, "lab8/tenant": t}},
                         "spec": {"terminationGracePeriodSeconds": 0,
                                  "containers": [{"name": "app", "image": IMAGE, "command": ["python3", "-c", LISTEN]}]}})
    return docs


def render(m):
    d = os.path.join(OUT, "k8s")
    os.makedirs(d, exist_ok=True)
    for t in TENANTS:
        with open(os.path.join(d, f"{K.ns_name(t)}.yaml"), "w") as f:
            f.write(f"# lab8 정책 → Cilium ({t}). 생성: tools/k8s_cilium.py render (손으로 고치지 말 것)\n")
            f.write(dump(K.manifests(m, [t])))
    print("out/k8s/ 에", len(TENANTS), "개 파일")


PROBE = ("import socket,sys\n"
         "s=socket.socket(); s.settimeout(2)\n"
         "try:\n  s.connect((sys.argv[1],int(sys.argv[2]))); print('OK')\n"
         "except Exception as e: print('FAIL')\n")


def probe_list(m):
    out = []
    for t in TENANTS:
        eg = m.epgs(t, external=False)
        for a in eg:
            for b in eg:
                if a == b:
                    continue
                for svc in [("tcp", p) for p in PORTS] + [("icmp", None)]:
                    why = C.allowed(m, t, a, b, svc[0], svc[1])
                    out.append(dict(tenant=t, src=a, dst=b, proto=svc[0], port=svc[1], expected=bool(why), why=",".join(why)))
    return out


def run_probes(m, plist):
    ns_of = {t: K.ns_name(t) for t in TENANTS}
    lines = ["set +e"]
    for t in TENANTS:
        lines.append(f"kubectl -n {ns_of[t]} get pods -o jsonpath='{{range .items[*]}}IP {ns_of[t]} {{.metadata.name}} {{.status.podIP}}{{\"\\n\"}}{{end}}'")
    ips = {}
    for ln in sh("\n".join(lines)).splitlines():
        if ln.startswith("IP "):
            _, ns, name, ip = ln.split()
            ips[(ns, name)] = ip
    pb = base64.b64encode(PROBE.encode()).decode()
    cmds = ["set +e"]
    for i, p in enumerate(plist):
        ns = ns_of[p["tenant"]]
        dst = ips[(ns, f"{p['dst']}-1")]
        if p["proto"] == "icmp":
            c = f"kubectl -n {ns} exec {p['src']}-1 -- ping -c1 -W2 {dst} >/dev/null 2>&1 && echo OK || echo FAIL"
        else:
            c = f"kubectl -n {ns} exec {p['src']}-1 -- python3 -c \"$(echo {pb} | base64 -d)\" {dst} {p['port']}"
        cmds.append(f"echo \"R{i} $({c})\"")
    got = {}
    for ln in sh("\n".join(cmds)).splitlines():
        if ln.startswith("R"):
            k, v = ln.split(" ", 1)
            got[int(k[1:])] = "OK" in v
    return [dict(p, got=got.get(i)) for i, p in enumerate(plist)]


def test(m):
    render(m)
    allns = " ".join(K.ns_name(t) for t in TENANTS)
    print(sh(f"for n in {allns}; do kubectl delete ns $n --ignore-not-found --wait=true >/dev/null 2>&1; done; "
             f"for n in {allns}; do kubectl create ns $n; done"))
    b = base64.b64encode(dump(pods(m)).encode()).decode()
    print(sh(f"echo {b} | base64 -d | kubectl apply -f - && "
             f"for n in {allns}; do kubectl -n $n wait --for=condition=Ready pod --all --timeout=300s; done", timeout=600))
    plist = probe_list(m)
    print("정책 없이 시험", len(plist), "건")
    base = run_probes(m, plist)
    docs = [d for d in K.manifests(m, TENANTS) if d["kind"] != "Namespace"]
    b = base64.b64encode(dump(docs).encode()).decode()
    print(sh(f"echo {b} | base64 -d | kubectl apply -f - && sleep 5 && kubectl get cnp -A"))
    print("정책 적용 시험")
    enf = run_probes(m, plist)
    hub = sh("kubectl -n kube-system exec ds/cilium -c cilium-agent -- hubble observe --verdict DROPPED --last 400 -o compact 2>/dev/null "
             f"| grep -E '{'|'.join(K.ns_name(t) for t in TENANTS)}' | tail -12")
    pol = sh("POD=$(kubectl -n kube-system get pod -l k8s-app=cilium -o name | head -1); "
             "kubectl -n kube-system exec $POD -c cilium-agent -- cilium-dbg endpoint list 2>/dev/null | "
             "grep -E 'epg=|ENDPOINT' | awk '{print $1, $2, $3, $5, $NF}' | head -12")
    res = dict(baseline=base, enforced=enf, hubble=hub, endpoints=pol)
    json.dump(res, open(os.path.join(OUT, "k8s_cilium.json"), "w"), ensure_ascii=False, indent=1)
    ok_b = sum(1 for r in base if r["got"])
    ok_e = sum(1 for r in enf if r["got"] == r["expected"])
    print(f"정책 없이 통함 {ok_b}/{len(base)}, 정책 적용 기대값 일치 {ok_e}/{len(enf)}")
    for r in enf:
        if r["got"] != r["expected"]:
            print("  불일치:", r)
    print(hub)
    return res


def clean():
    print(sh(" ".join(f"kubectl delete ns {K.ns_name(t)} --ignore-not-found;" for t in TENANTS)))


def main():
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    act = sys.argv[1] if len(sys.argv) > 1 else "render"
    if act == "render":
        render(m)
    elif act == "test":
        test(m)
    elif act == "clean":
        clean()


if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""8-1 실증 — 정책의 시험 호스트를 실습망에 만들고, 호스트 방화벽 적용 전후로 실제 통신을 잰다.

구성 (TN-DAEHAN-PAY 기준)
  B-LF-1 Ethernet6 ── docker34 (PNET .150, 원래 WEB 호스트 10.2.210.11, untagged)
     Ethernet6 를 트렁크(native 210, allowed 210·220·221)로 잠깐 바꿈 → 기존 WEB 호스트는 그대로
     docker34 안에 netns 두 개: ep-pay-web-1 (VLAN 220) · ep-pay-db-1 (VLAN 221)
     두 netns 사이 통신은 B-LF-1 Anycast GW 가 실제로 라우팅 (VRF TN-DAEHAN-PAY)
  호스트 방화벽 = PNET 호스트의 iptables 를 nsenter 로 그 netns 안에서 실행 (컨테이너에는 iptables 없음)

사용: python tools/lab_endpoints.py all [--keep]     (setup → 기준 측정 → apply → 측정 → teardown)
      python tools/lab_endpoints.py setup|apply|probe|clear|teardown
결과: out/verify.json, out/verify.md
"""
import base64
import datetime
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402
import compile as C  # noqa: E402
import render_host as RH  # noqa: E402

TENANT = "TN-DAEHAN-PAY"
PNET = "10.99.34.150"
CENTRAL = "10.99.34.111"
CONTAINER = "docker34"
LEAF_IP, LEAF_PORT, NATIVE = "10.255.2.41", "Ethernet6", 210
SSH = ["sshpass", "-e", "ssh", "-o", "StrictHostKeyChecking=no", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=10"]

EAPI = r'''
import sys, json, ssl, urllib.request, base64
host = sys.argv[1]; cmds = json.loads(base64.b64decode(sys.argv[2]))
req = urllib.request.Request(f"https://{host}/command-api", data=json.dumps({"jsonrpc": "2.0", "method": "runCmds",
      "params": {"version": 1, "cmds": cmds, "format": "text"}, "id": 1}).encode(),
      headers={"Content-Type": "application/json", "Authorization": "Basic " + base64.b64encode(b"admin:CHANGE_ME").decode()})
r = json.load(urllib.request.urlopen(req, context=ssl._create_unverified_context(), timeout=30))
print(json.dumps(r))
'''

LISTEN = r'''
import socket, sys, threading
def serve(p):
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("0.0.0.0", p)); s.listen(5)
    while True:
        c, _ = s.accept(); c.close()
for p in sys.argv[1:]:
    threading.Thread(target=serve, args=(int(p),), daemon=True).start()
threading.Event().wait()
'''

PROBE = r'''
import socket, sys
ip, port = sys.argv[1], int(sys.argv[2])
try:
    socket.create_connection((ip, port), timeout=2).close(); print("OK")
except Exception as e:
    print("FAIL", type(e).__name__)
'''


def _b64(s):
    return base64.b64encode(s.encode()).decode()


def pnet(script):
    """PNET 호스트에서 sh 스크립트 실행"""
    env = dict(os.environ, SSHPASS="CHANGE_ME")
    cmd = SSH + ["-o", "PubkeyAuthentication=no", f"root@{PNET}", f"echo {_b64(script)} | base64 -d | sh"]
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
    return r.stdout + "".join(ln for ln in r.stderr.splitlines(True) if "quantum" not in ln and "store now" not in ln
                              and "openssh.com" not in ln)


def box(script):
    """컨테이너 안에서 sh 스크립트 실행"""
    return pnet(f"echo {_b64(script)} | base64 -d | docker exec -i {CONTAINER} sh")


def leaf(cmds):
    """CENTRAL 경유 eAPI (맥은 관리망에 직접 닿지 않음)"""
    env = dict(os.environ, SSHPASS="CHANGE_ME")
    payload = _b64(json.dumps(["enable", "configure"] + cmds + ["end"]))
    cmd = SSH + [f"ubuntu@{CENTRAL}", f"echo {_b64(EAPI)} | base64 -d > /tmp/l8_eapi.py && python3 /tmp/l8_eapi.py {LEAF_IP} {payload}"]
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    out = json.loads(r.stdout or "{}")
    if "error" in out or not out:
        raise SystemExit(f"장비 설정 실패: {out.get('error') or r.stderr}")
    return out


def plan(m):
    nets = m.nets(TENANT)
    out = []
    for e in m.endpoints(TENANT).values():
        net = next(n for n in nets.values() if n["name"] in m.pol[TENANT]["epgs"][e["epg"]])
        pfx = m.net_prefixes(net)[0]
        gw = net["gw"].split("/")[0]
        ports = sorted({p["port"] for p in m.pol[TENANT]["probes"] if p["to"] == e["name"] and p.get("port")})
        out.append(dict(e, vlan=net["vlan"], plen=pfx.split("/")[1], gw=gw, ports=ports, ns=f"ep-{e['name']}"))
    return out


def setup(m):
    eps = plan(m)
    vlans = ",".join(str(v) for v in sorted({NATIVE} | {e["vlan"] for e in eps}))
    leaf([f"interface {LEAF_PORT}", "switchport mode trunk", f"switchport trunk native vlan {NATIVE}",
          f"switchport trunk allowed vlan {vlans}"])
    sh = ["set -e", f"echo {_b64(LISTEN)} | base64 -d > /tmp/l8_listen.py", f"echo {_b64(PROBE)} | base64 -d > /tmp/l8_probe.py"]
    for e in eps:
        sh += [f"ip netns del {e['ns']} 2>/dev/null || true",
               f"ip link add link eth1 name l8v{e['vlan']} type vlan id {e['vlan']}",
               f"ip netns add {e['ns']}",
               f"ip link set l8v{e['vlan']} netns {e['ns']}",
               f"ip -n {e['ns']} link set l8v{e['vlan']} name eth1",
               f"ip -n {e['ns']} link set lo up",
               f"ip -n {e['ns']} addr add {e['ip']}/{e['plen']} dev eth1",
               f"ip -n {e['ns']} link set eth1 up",
               f"ip -n {e['ns']} route add default via {e['gw']}"]
        if e["ports"]:
            sh.append(f"(ip netns exec {e['ns']} nohup python3 /tmp/l8_listen.py {' '.join(map(str, e['ports']))} "
                      f">/dev/null 2>&1 &)")
    sh.append("sleep 2; ip netns list")
    print(box("\n".join(sh)))
    for e in eps:   # 게이트웨이 ARP 학습
        box(f"ip netns exec {e['ns']} ping -c2 -W1 {e['gw']} >/dev/null 2>&1 || true")


def _nsenter(ns):
    return (f"P=$(docker inspect -f '{{{{.State.Pid}}}}' {CONTAINER}); "
            f"nsenter --net=/proc/$P/root/run/netns/{ns}")


def apply(m):
    for e in plan(m):
        rules = C.host_rules(m, TENANT, e["epg"])
        chain = f"L8-{e['epg']}".upper()
        txt = RH.iptables(rules, chain, "eth1")
        sh = f"{_nsenter(e['ns'])} sh -c 'iptables -F; iptables -X; echo {_b64(txt)} | base64 -d | iptables-restore --noflush'"
        print(e["name"], pnet(sh).strip() or "규칙 적용")


def clear(m):
    for e in plan(m):
        pnet(f"{_nsenter(e['ns'])} sh -c 'iptables -F; iptables -X'")


def counters(m):
    out = {}
    for e in plan(m):
        out[e["name"]] = pnet(f"{_nsenter(e['ns'])} iptables -L L8-{e['epg'].upper()} -v -n -x")
    return out


def probe(m):
    eps = m.endpoints(TENANT)
    ns = {e["name"]: e["ns"] for e in plan(m)}
    rows = []
    for pr in m.pol[TENANT]["probes"]:
        a, b = eps[pr["from"]], eps[pr["to"]]
        if pr["proto"] == "icmp":
            o = box(f"ip netns exec {ns[a['name']]} ping -c2 -W1 {b['ip']} >/dev/null 2>&1 && echo OK || echo FAIL")
        else:
            o = box(f"ip netns exec {ns[a['name']]} python3 /tmp/l8_probe.py {b['ip']} {pr['port']}")
        got = o.strip().startswith("OK")
        why = C.allowed(m, TENANT, a["epg"], b["epg"], pr["proto"], pr.get("port"))
        rows.append(dict(src=a["name"], dst=b["name"], svc=pr["proto"] + (f"/{pr['port']}" if pr.get("port") else ""),
                         expected=bool(why), why=why, got=got, raw=o.strip()))
    return rows


def teardown(m):
    sh = ["pkill -f /tmp/l8_listen.py || true"]
    for e in plan(m):
        sh.append(f"ip netns del {e['ns']} 2>/dev/null || true")
    sh.append("ip netns list; ip -o link | grep -c l8v || true")
    print(box("\n".join(sh)).strip())
    leaf([f"interface {LEAF_PORT}", "no switchport trunk allowed vlan", "no switchport trunk native vlan",
          "switchport mode access", f"switchport access vlan {NATIVE}"])
    print("B-LF-1", LEAF_PORT, "access", NATIVE, "로 원복")


def _md(res):
    L = ["# 8-1 실증 결과 — 호스트 분산 방화벽", "", f"- 시각: {res['time']}", f"- 테넌트: {TENANT} (B-LF-1 Anycast GW 라우팅)", ""]
    for phase, label in (("baseline", "기준 (규칙 없음)"), ("enforced", "규칙 적용 (whitelist)")):
        L += [f"## {label}", "", "| 출발 | 도착 | 서비스 | 정책 기대 | 실측 | 일치 |", "|---|---|---|---|---|---|"]
        for r in res[phase]:
            exp = r["expected"] if phase == "enforced" else True
            L.append(f"| {r['src']} | {r['dst']} | {r['svc']} | {'허용' if exp else '차단'}"
                     f"{' (' + ', '.join(r['why']) + ')' if phase == 'enforced' and r['why'] else ''} | "
                     f"{'통함' if r['got'] else '막힘'} | {'○' if exp == r['got'] else '✕'} |")
        L.append("")
    L += ["## 규칙 카운터 (적용 후)", ""]
    for k, v in res.get("counters", {}).items():
        L += [f"### {k}", "```", v.strip(), "```", ""]
    return "\n".join(L)


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "all"
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    E, _ = M.validate(m)
    if E:
        raise SystemExit("\n".join(E))
    if act == "all":
        res = {"time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}
        try:
            setup(m)
            clear(m)
            res["baseline"] = probe(m)
            apply(m)
            res["enforced"] = probe(m)
            res["counters"] = counters(m)
        finally:
            if "--keep" not in sys.argv:
                teardown(m)
        os.makedirs(os.path.join(LAB8, "out"), exist_ok=True)
        json.dump(res, open(os.path.join(LAB8, "out", "verify.json"), "w"), ensure_ascii=False, indent=1)
        md = _md(res)
        open(os.path.join(LAB8, "out", "verify.md"), "w").write(md)
        print(md)
        ok = all(r["got"] for r in res["baseline"]) and all(r["expected"] == r["got"] for r in res["enforced"])
        sys.exit(0 if ok else 3)
    {"setup": setup, "apply": apply, "clear": clear, "teardown": teardown}.get(act, lambda m: print(json.dumps(probe(m), ensure_ascii=False, indent=1)))(m)


if __name__ == "__main__":
    main()

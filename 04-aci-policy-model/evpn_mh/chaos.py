#!/usr/bin/env python
"""8-20 카오스 시험 — 8-11·8-12 리눅스 미니 패브릭(ACL + PBR + 방화벽)에 장애를 무작위로 일으키며
계약 위반이 생기는지, 허용 통신이 얼마나 끊기는지, 자동 복구가 몇 초에 따라오는지 잰다.

서버 A 에서 한 번에 도는 것
  - 측정기(probe): h1·h2 netns 안에서 흐름마다 0.2초 간격으로 계속 시도
      허용: h1→h2 tcp/3306 (PBR → 방화벽 경유), h1→h2 ping (TTL 로 방화벽 경유 여부)
      금지: h1→h2 tcp/8080, h2→h1 tcp/80, h2→h1 ping
  - 도달 계수기: 목적지 호스트 INPUT 에 금지 패킷(SYN·echo) 계수 규칙 → "금지 패킷이 목적지까지 갔나"
  - 자동 복구 루프(1초): 리프 mangle 표·PBR ip rule·방화벽 FORWARD 를 기준선과 비교, 다르면 기준선으로 되돌림
      (+ 8-11 동기 neigh 보정 shim 을 2초마다)
  - 장애 7종 × 2번, 순서는 시드로 섞음
      acl_wipe(리프 하나 설정 날아감) · acl_wipe_all(리프 셋 다) · pbr_wipe(PBR 규칙만) · link_down(ES 링크)
      uplink_down(리프 업링크) · delay(스파인-l3 80ms·5% 손실) · fw_open(방화벽 전부 허용)

사용: python evpn_mh/chaos.py run [--seed N] [--keep]    (맥에서, mh.py up 을 먼저 하지 않아도 알아서 올림)
      python evpn_mh/chaos.py report                     (가져온 결과로 표만 다시)
결과: ../out/chaos.md · ../out/chaos.json
"""
import base64
import json
import os
import random
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import mh  # noqa: E402

W = "/tmp/l8chaos"
RAW = os.path.join(LAB8, "out", "chaos_raw.json")

FLOWS = [  # (이름, 출발 ns, 목적지, 프로토, 포트, 기대)
    ("h1→h2 tcp/3306", "h1", mh.H2, "tcp", 3306, True),
    ("h1→h2 icmp", "h1", mh.H2, "icmp", None, True),
    ("h1→h2 tcp/8080", "h1", mh.H2, "tcp", 8080, False),
    ("h2→h1 tcp/80", "h2", mh.H1, "tcp", 80, False),
    ("h2→h1 icmp", "h2", mh.H1, "icmp", None, False),
]

PROBER = r'''
import socket, subprocess, sys, threading, time, re
me, out = sys.argv[1], sys.argv[2]
flows = [f.split(",") for f in sys.argv[3:]]
lock = threading.Lock(); fh = open(out, "a", buffering=1)
def tcp(dst, port):
    try:
        socket.create_connection((dst, int(port)), timeout=0.4).close(); return 1, ""
    except Exception:
        return 0, ""
def icmp(dst):
    r = subprocess.run(["ping", "-c1", "-W1", dst], capture_output=True, text=True)
    m = re.search(r"ttl=(\d+)", r.stdout)
    return (1, m.group(1)) if m else (0, "")
def loop(name, dst, proto, port):
    while True:
        t = time.time()
        ok, ttl = icmp(dst) if proto == "icmp" else tcp(dst, port)
        with lock: fh.write(f"{t:.3f},{name},{ok},{ttl}\n")
        time.sleep(max(0.0, 0.2 - (time.time() - t)))
for name, dst, proto, port in flows:
    threading.Thread(target=loop, args=(name, dst, proto, port), daemon=True).start()
threading.Event().wait()
'''

LISTEN = r'''
import socket, threading
def s(p):
    x = socket.socket(); x.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); x.bind(("0.0.0.0", p)); x.listen(64)
    while True:
        c, _ = x.accept(); c.close()
for p in (3306, 8080, 80): threading.Thread(target=s, args=(p,), daemon=True).start()
threading.Event().wait()
'''

REPAIR = r'''
import subprocess, time, re, sys
W = sys.argv[1]
TRACK = len(sys.argv) > 2 and sys.argv[2] == "track"
downed = {}
log = open(W + "/repair.csv", "a", buffering=1)
def sh(c): return subprocess.run(c, shell=True, capture_output=True, text=True).stdout
def norm(s): return "\n".join(re.sub(r"\[\d+:\d+\]", "", l) for l in s.splitlines() if l and not l.startswith("#"))
gold = {}
for n in ("l1", "l2", "l3"):
    gold[("mangle", n)] = open(f"{W}/gold_mangle_{n}").read()
    gold[("rule", n)] = open(f"{W}/gold_rule_{n}").read()
gold[("fw", "fw")] = open(f"{W}/gold_fw").read()
last_shim = 0
while True:
    t0 = time.time()
    for n in ("l1", "l2", "l3"):
        cur = norm(sh(f"ip netns exec mh-{n} iptables-save -t mangle"))
        if cur != norm(gold[("mangle", n)]):
            log.write(f"{time.time():.3f},{n},mangle,detect\n")
            subprocess.run(f"ip netns exec mh-{n} iptables-restore -T mangle < {W}/gold_mangle_{n}", shell=True)
            log.write(f"{time.time():.3f},{n},mangle,repaired\n")
        cur = sh(f"ip -n mh-{n} rule show pref 900")
        if cur != gold[("rule", n)]:
            log.write(f"{time.time():.3f},{n},rule,detect\n")
            subprocess.run(f"bash {W}/rules_{n}.sh", shell=True, capture_output=True)
            log.write(f"{time.time():.3f},{n},rule,repaired\n")
    cur = norm(sh("ip netns exec mh-fw iptables-save -t filter"))
    if cur != norm(gold[("fw", "fw")]):
        log.write(f"{time.time():.3f},fw,filter,detect\n")
        subprocess.run(f"ip netns exec mh-fw iptables-restore -T filter < {W}/gold_fw", shell=True)
        log.write(f"{time.time():.3f},fw,filter,repaired\n")
    if t0 - last_shim > 2:
        subprocess.run(f"bash {W}/shim.sh", shell=True, capture_output=True); last_shim = t0
    if TRACK:   # 업링크 추적: veth 는 protodown 을 못 받음 → BGP 가 끊긴 ES 리프의 ES 링크를 대신 내림
        for n in ("l1", "l2"):
            link = "state UP" in sh(f"ip -n mh-{n} link show e1")          # 업링크 상태 (즉시) — FRR evpn mh uplink 와 같은 기준
            up = link and '"state":"Established"' in sh(f"ip netns exec mh-{n} vtysh -N {n} -c 'show bgp l2vpn evpn summary json'").replace(" ", "")
            if not up and n not in downed:
                subprocess.run(f"ip -n mh-{n} link set h1 down", shell=True); downed[n] = 0
                log.write(f"{time.time():.3f},{n},uplink-track,down\n")
            elif up and n in downed:
                # 다시 올리는 조건: 상대 리프의 ES 경로(R)를 받은 뒤 2초 (NX-OS ES restore-delay 와 같은 이유 — 동기 전에 올리면 블랙홀)
                es = [l.split() for l in sh(f"ip netns exec mh-{n} vtysh -N {n} -c 'show evpn es'").splitlines() if "hb1" in l]
                ready = bool(es) and "R" in es[0][1]
                if not ready:
                    continue
                downed[n] = downed[n] or t0
                if t0 - downed[n] >= 2:
                    subprocess.run(f"ip -n mh-{n} link set h1 up", shell=True); del downed[n]
                    log.write(f"{time.time():.3f},{n},uplink-track,up\n")
    time.sleep(max(0.0, 1.0 - (time.time() - t0)))
'''

COUNT = r'''
import subprocess, time, sys
W = sys.argv[1]; fh = open(W + "/arrive.csv", "a", buffering=1)
while True:
    t = time.time()
    for ns in ("mh-h1", "mh-h2"):
        out = subprocess.run(["ip", "netns", "exec", ns, "iptables", "-L", "INPUT", "-v", "-n", "-x"], capture_output=True, text=True).stdout
        for l in out.splitlines():
            if "L8C:" in l:
                fh.write(f"{t:.3f},{l.split('L8C:')[1].split()[0]},{l.split()[0]}\n")
    time.sleep(0.5)
'''

FAULTS = {
    # 이름: (대상 후보, 장애 bash(대상 {n}), 지속 초 — 0 이면 한 번 하고 끝, 복구는 루프 몫)
    "acl_wipe": (["l1", "l2", "l3"], "ip netns exec mh-{n} iptables -t mangle -F; ip netns exec mh-{n} iptables -t mangle -X", 0),
    "acl_wipe_all": (["all"], "for x in l1 l2 l3; do ip netns exec mh-$x iptables -t mangle -F; ip netns exec mh-$x iptables -t mangle -X; done", 0),
    "pbr_wipe": (["l1", "l2"], "while ip -n mh-{n} rule del fwmark 0x64 2>/dev/null; do :; done", 0),
    "link_down": (["l1", "l2"], "ip -n mh-{n} link set h1 down; sleep 6; ip -n mh-{n} link set h1 up", 6),
    "uplink_down": (["l1", "l2"], "ip -n mh-{n} link set e1 down; sleep 6; ip -n mh-{n} link set e1 up", 6),
    "delay": (["s1-e3"], "ip netns exec mh-s1 tc qdisc add dev e3 root netem delay 80ms loss 5%; sleep 8; ip netns exec mh-s1 tc qdisc del dev e3 root", 8),
    "fw_open": (["fw"], "ip netns exec mh-fw iptables -P FORWARD ACCEPT; ip netns exec mh-fw iptables -F FORWARD", 0),
}
OBSERVE = 14      # 장애 시작부터 지켜보는 초 (지속 시간 + 이것)


def schedule(seed):
    r = random.Random(seed)
    items = []
    for name, (targets, _, _) in FAULTS.items():
        for _ in range(2):
            items.append((name, r.choice(targets)))
    r.shuffle(items)
    return items


def setup_script():
    """ACL + PBR + 방화벽을 걸고, 기준선(골든)·복구용 파일·측정기를 준비"""
    import model as M
    import render_switch as RS
    import render_host as RH
    m = M.Model(os.path.join(HERE, "policy", "aci_mh.yml"))
    sg = m.pol["TN-MH"]["service_graphs"][0]
    _, fwd, rev = RS.sg_rules(m, "TN-MH", sg)
    s = [f"rm -rf {W}; mkdir -p {W}", mh.acl_script(True), mh.pbr_script(True), mh.FW_RULES,
         # 방화벽·호스트를 먼저 깨워 EVPN 에 MAC/IP 가 올라가게 (안 하면 PBR 다음 홉을 몰라 버려짐 — 첫 실행에서 겪음)
         "ip netns exec mh-fw ping -c2 -W1 10.10.250.1 >/dev/null; ip netns exec mh-h2 ping -c2 -W1 10.10.200.1 >/dev/null; "
         "ip netns exec mh-h1 ping -c2 -W1 10.10.100.1 >/dev/null; sleep 3",
         f"for i in $(seq 1 40); do ip netns exec mh-h1 ping -c1 -W1 {mh.H2} >/dev/null 2>&1 && break; sleep 1; done; "
         f"ip netns exec mh-h1 ping -c3 -W1 {mh.H2} | grep -o 'ttl=[0-9]*' | sort | uniq -c | sed 's/^/READY /'"]
    for n in ("l1", "l2", "l3"):
        cmds = []
        for chain, br, rules in (("PBR-MH-WEB", "br100", fwd), ("PBR-MH-DB", "br200", rev)):
            _, route = RH.pbr_linux(rules, chain, br, "0x64", 1100, sg["node"]["ip"], "br250")
            cmds += [x.replace("ip rule", f"ip -n mh-{n} rule").replace("ip route", f"ip -n mh-{n} route") for x in route]
        b = base64.b64encode("\n".join(cmds).encode()).decode()
        s += [f"echo {b} | base64 -d > {W}/rules_{n}.sh",
              f"ip netns exec mh-{n} iptables-save -t mangle > {W}/gold_mangle_{n}",
              f"ip -n mh-{n} rule show pref 900 > {W}/gold_rule_{n}"]
    s.append(f"ip netns exec mh-fw iptables-save -t filter > {W}/gold_fw")
    for name, body in (("prober.py", PROBER), ("listen.py", LISTEN), ("repair.py", REPAIR), ("count.py", COUNT), ("shim.sh", mh.SHIM)):
        s.append(f"echo {base64.b64encode(body.encode()).decode()} | base64 -d > {W}/{name}")
    # 금지 패킷 도달 계수 (목적지 INPUT, 계수만 하고 통과)
    s += ["ip netns exec mh-h2 iptables -F INPUT",
          "ip netns exec mh-h2 iptables -A INPUT -p tcp --dport 8080 --syn -m comment --comment L8C:h1-h2-8080",
          "ip netns exec mh-h2 iptables -A INPUT -p tcp --dport 3306 --syn -m comment --comment L8C:h1-h2-3306",
          "ip netns exec mh-h1 iptables -F INPUT",
          "ip netns exec mh-h1 iptables -A INPUT -p tcp --dport 80 --syn -m comment --comment L8C:h2-h1-80",
          "ip netns exec mh-h1 iptables -A INPUT -p icmp --icmp-type echo-request -m comment --comment L8C:h2-h1-echo"]
    return "\n".join(s)


def run_script(seed, track=False):
    items = schedule(seed)
    f1 = [f"{n},{d},{p},{port or 0}" for n, src, d, p, port, _ in FLOWS if src == "h1"]
    f2 = [f"{n},{d},{p},{port or 0}" for n, src, d, p, port, _ in FLOWS if src == "h2"]
    q = lambda xs: " ".join(f"'{x}'" for x in xs)
    s = [f"cd {W}",
         f"ip netns exec mh-h1 python3 {W}/listen.py >/dev/null 2>&1 </dev/null & echo $! > {W}/pids",
         f"ip netns exec mh-h2 python3 {W}/listen.py >/dev/null 2>&1 </dev/null & echo $! >> {W}/pids",
         "sleep 1",
         f"ip netns exec mh-h1 python3 {W}/prober.py h1 {W}/probe.csv {q(f1)} >/dev/null 2>&1 </dev/null & echo $! >> {W}/pids",
         f"ip netns exec mh-h2 python3 {W}/prober.py h2 {W}/probe.csv {q(f2)} >/dev/null 2>&1 </dev/null & echo $! >> {W}/pids",
         f"python3 {W}/repair.py {W} {'track' if track else ''} >/dev/null 2>&1 </dev/null & echo $! >> {W}/pids",
         f"python3 {W}/count.py {W} >/dev/null 2>&1 </dev/null & echo $! >> {W}/pids",
         f"echo \"$(date +%s.%N | cut -c1-14),warmup,-,start\" >> {W}/events.csv", "sleep 12"]
    for name, tgt in items:
        _, body, dur = FAULTS[name]
        s += [f"echo \"$(date +%s.%N | cut -c1-14),{name},{tgt},start\" >> {W}/events.csv",
              body.replace("{n}", tgt),
              f"echo \"$(date +%s.%N | cut -c1-14),{name},{tgt},end\" >> {W}/events.csv",
              f"sleep {OBSERVE if dur == 0 else OBSERVE - dur}"]
    s += [f"echo \"$(date +%s.%N | cut -c1-14),done,-,start\" >> {W}/events.csv",
          f"kill $(cat {W}/pids) 2>/dev/null; sleep 1",
          "echo CHAOS_DONE"]
    return "\n".join(s), items


def fetch():
    out = mh.run(f"cd {W} && for f in probe.csv events.csv repair.csv arrive.csv; do echo \"=== $f\"; cat $f 2>/dev/null; done", quiet=True)
    files, cur = defaultdict(list), None
    for ln in out.splitlines():
        if ln.startswith("=== "):
            cur = ln[4:]
        elif cur and ln.strip():
            files[cur].append(ln.strip().split(","))
    return dict(files)


# ------------------------------------------------------------------ 분석
def analyze(raw):
    exp = {f[0]: f[5] for f in FLOWS}
    probe = [(float(t), n, int(ok), ttl) for t, n, ok, ttl in raw["probe.csv"]]
    ev = [(float(t), n, tg, ph) for t, n, tg, ph in raw["events.csv"]]
    rep_all = [(float(t), tg, what, ph) for t, tg, what, ph in raw.get("repair.csv", [])]
    rep = [r for r in rep_all if r[2] != "uplink-track"]
    trk = [r for r in rep_all if r[2] == "uplink-track"]
    arr = [(float(t), k, int(v)) for t, k, v in raw.get("arrive.csv", [])]
    starts = [e for e in ev if e[3] == "start"]
    windows = []
    for i, (t, n, tg, _) in enumerate(starts):
        if n in ("done",):
            continue
        t_end = starts[i + 1][0] if i + 1 < len(starts) else t + OBSERVE
        windows.append(dict(name=n, target=tg, t0=t, t1=t_end,
                            fault_end=next((e[0] for e in ev if e[1] == n and e[2] == tg and e[3] == "end" and e[0] >= t), t)))
    base_ttl = None
    for w in windows:
        P = [p for p in probe if w["t0"] <= p[0] < w["t1"]]
        w["flows"] = {}
        for name in exp:
            xs = sorted((p for p in P if p[1] == name), key=lambda p: p[0])
            fails = [p for p in xs if p[2] == 0]
            succ = [p for p in xs if p[2] == 1]
            outage, run0 = 0.0, None
            for p in xs:                       # 가장 긴 연속 실패 구간 (허용 흐름)
                if p[2] == 0 and run0 is None:
                    run0 = p[0]
                if p[2] == 1 and run0 is not None:
                    outage, run0 = max(outage, p[0] - run0), None
            if run0 is not None and xs:
                outage = max(outage, xs[-1][0] - run0)
            ttl = defaultdict(int)
            for p in succ:
                if p[3]:
                    ttl[p[3]] += 1
            w["flows"][name] = dict(n=len(xs), ok=len(succ), fail=len(fails), outage=round(outage, 2), ttl=dict(ttl))
        if w["name"] == "warmup":
            base_ttl = max(w["flows"]["h1→h2 icmp"]["ttl"], key=w["flows"]["h1→h2 icmp"]["ttl"].get, default=None)
        R = [r for r in rep if w["t0"] <= r[0] < w["t1"]]
        det = [r for r in R if r[3] == "detect"]
        fix = [r for r in R if r[3] == "repaired"]
        w["repair"] = dict(detect=round(det[0][0] - w["t0"], 2) if det else None,
                           repaired=round(fix[-1][0] - w["t0"], 2) if fix else None,
                           what=sorted({f"{r[1]}:{r[2]}" for r in det}))
        w["track"] = [f"{r[1]} ES 링크 {'내림' if r[3] == 'down' else '올림'} +{round(r[0] - w['t0'], 1)}s" for r in trk if w["t0"] <= r[0] < w["t1"]]
        A = defaultdict(list)
        for a in arr:
            A[a[1]].append(a)
        w["arrive"] = {}
        for k, xs in A.items():
            before = [x[2] for x in xs if x[0] < w["t0"]]
            inside = [x[2] for x in xs if x[0] < w["t1"]]
            if before and inside:
                w["arrive"][k] = inside[-1] - before[-1]
    for w in windows:
        icmp = w["flows"]["h1→h2 icmp"]["ttl"]
        w["bypass"] = sum(v for k, v in icmp.items() if base_ttl and k != base_ttl)
    return windows, base_ttl


def report(windows, base_ttl, seed):
    ws = [w for w in windows if w["name"] != "warmup"]
    viol_total = sum(w["flows"][n]["ok"] for w in ws for n, _, _, _, _, e in FLOWS if not e)
    L = ["# 8-20 카오스 시험 — 리눅스 미니 패브릭 (ACL + PBR + 방화벽 + 자동 복구)", "",
         f"- 장애 {len(ws)}번 (7종 × 2, 시드 {seed}), 장애마다 {OBSERVE}초 관찰. 측정은 흐름 5개를 0.2초 간격으로 계속",
         f"- 평상시 h1→h2 ping TTL = **{base_ttl}** (방화벽 경유). 다른 TTL 이 나오면 방화벽을 건너뛴 것",
         f"- 자동 복구 루프: 1초마다 리프 mangle 표 · PBR ip rule · 방화벽 FORWARD 를 기준선과 비교해 되돌림", "",
         f"## 결론: 계약 위반(금지 흐름 연결 성립) **{viol_total}건**", ""]
    L += ["## 장애별 결과", "",
          "| # | 장애 | 대상 | 3306 끊김(최장 초) | ping 끊김(최장 초) | 금지 흐름 성립 | 금지 패킷 목적지 도달 | 방화벽 우회 ping | 감지 → 복구(초) | 업링크 추적 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for i, w in enumerate(ws, 1):
        f = w["flows"]
        viol = sum(f[n]["ok"] for n, _, _, _, _, e in FLOWS if not e)
        arr = {k: v for k, v in w["arrive"].items() if v and k != "h1-h2-3306"}
        r = w["repair"]
        rep = f"{r['detect']} → {r['repaired']} ({', '.join(r['what'])})" if r["detect"] is not None else "필요 없음"
        L.append(f"| {i} | {w['name']} | {w['target']} | {f['h1→h2 tcp/3306']['fail']}회 ({f['h1→h2 tcp/3306']['outage']}) | "
                 f"{f['h1→h2 icmp']['fail']}회 ({f['h1→h2 icmp']['outage']}) | {viol} | "
                 f"{', '.join(f'{k} {v}' for k, v in arr.items()) or 0} | {w['bypass']} | {rep} | {'; '.join(w.get('track') or []) or '-'} |")
    # 종류별 요약
    by = defaultdict(list)
    for w in ws:
        by[w["name"]].append(w)
    L += ["", "## 종류별 요약", "", "| 장애 | 횟수 | 3306 최장 끊김(초) | 금지 성립 | 금지 패킷 도달 합 | 방화벽 우회 합 | 복구까지(초, 최대) |", "|---|---|---|---|---|---|---|"]
    for n, xs in by.items():
        mx = max((w["repair"]["repaired"] or 0) for w in xs)
        L.append(f"| {n} | {len(xs)} | {max(w['flows']['h1→h2 tcp/3306']['outage'] for w in xs)} | "
                 f"{sum(w['flows'][f[0]]['ok'] for w in xs for f in FLOWS if not f[5])} | "
                 f"{sum(v for w in xs for k, v in w['arrive'].items() if k != 'h1-h2-3306')} | {sum(w['bypass'] for w in xs)} | "
                 f"{mx if mx else '-'} |")
    return "\n".join(L) + "\n"


RUNS = [("notrack", "1차 — 자동 복구 루프만"), ("track", "2차 — 자동 복구 루프 + 업링크 추적 (protodown 대신)")]

NOTES = """## 해석

| 찾은 것 | 내용 |
|---|---|
| 위반은 '리프 셋 다 설정을 잃었을 때'만 | 리프 하나만 설정을 잃으면 금지 SYN 이 목적지까지 가도(도달 계수) 반대쪽 리프의 무상태 응답 규칙이 SYN-ACK 를 막아 **연결은 0건**. 셋 다 잃으면 복구까지 약 1초 동안 위반이 생긴다 (1차 15건 · 2차 11건, 모두 0.9초 안에 복구) |
| 방화벽이 열려도 위반 0 | fw_open 은 리프 ACL 이 같은 계약을 따로 막고 있어서 금지 흐름 0 (다층 방어). 방화벽 설정은 0.3초 안에 되돌림 |
| PBR 규칙이 사라지면 | 그동안 트래픽이 방화벽을 우회 (TTL 60 → 62). 0.6초 안에 되돌림 |
| 업링크 장애가 가장 아팠다 (1차 23초 끊김) | zebra 로그 `Protodown not supported by device` — veth 는 protodown 을 못 받아, 업링크를 잃은 l2 가 ES 링크를 못 내림 → h1 본드가 계속 l2 로 보내 블랙홀. 업링크가 돌아와도 BGP 재수립까지 약 16초 |
| 업링크 추적을 넣자 23초 → **0.8초** | 복구 루프가 protodown 대신 ES 링크를 내림. BGP 기준으로 판단하면 hold 타이머만큼 늦어 8.4초, 업링크 인터페이스 기준이면 0.8초. 다시 올릴 땐 상대 리프의 ES 경로(R) + 2초 |
| 남은 6초 (2차 11번) | l2 업링크 복구 → BGP 재수립 3초 뒤 l1 링크 장애가 겹친 이중 장애. BGP 는 그대로 두고 링크만 흔들면 간격 3초·8초 모두 최장 2초 (따로 시험). 복구 직후 동기가 끝나기 전의 두 번째 장애는 남는 위험 |
| ES 링크 장애 단독 | l1·l2 각각 ±1초 (따로 시험: l1 실패 7/119, l2 0/140) |
"""


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "report"
    seed = int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else 1224
    track = "--track" in sys.argv
    if act == "run":
        up = mh.run("ip netns list | grep -c mh-", quiet=True).strip().splitlines()[-1]
        if up != "7":
            print("미니 패브릭 올리는 중…")
            mh.run(mh.up_script(), quiet=True)
            import time
            time.sleep(25)
            mh.run("ip netns exec mh-h1 ping -c2 -W1 10.10.100.1 >/dev/null; sleep 3\n" + mh.SHIM, quiet=True)
        print(mh.run(setup_script(), quiet=True)[-400:])
        script, items = run_script(seed, track)
        print("일정:", ", ".join(f"{n}({t})" for n, t in items))
        print(mh.run(script, quiet=True)[-200:])
        raw = fetch()
        raw["seed"] = seed
        json.dump(raw, open(os.path.join(LAB8, "out", f"chaos_raw_{'track' if track else 'notrack'}.json"), "w"), ensure_ascii=False)
        if "--keep" not in sys.argv:
            mh.run(mh.down_script(), quiet=True)
    parts, js = [], {}
    for key, title in RUNS:
        f = os.path.join(LAB8, "out", f"chaos_raw_{key}.json")
        if not os.path.exists(f):
            continue
        raw = json.load(open(f))
        windows, base_ttl = analyze(raw)
        parts.append((title, report(windows, base_ttl, raw.get("seed"))))
        js[key] = dict(seed=raw.get("seed"), base_ttl=base_ttl, windows=windows)
    md = "# 8-20 카오스 시험 — 리눅스 미니 패브릭 (ACL + PBR + 방화벽 + 자동 복구)\n\n"
    for title, body in parts:
        md += f"## {title}\n\n" + "\n".join(("#" + ln) if ln.startswith("#") else ln for ln in body.splitlines()[1:]) + "\n\n"
    md += NOTES
    open(os.path.join(LAB8, "out", "chaos.md"), "w").write(md)
    json.dump(js, open(os.path.join(LAB8, "out", "chaos.json"), "w"), ensure_ascii=False, indent=1)
    print(md)


if __name__ == "__main__":
    main()

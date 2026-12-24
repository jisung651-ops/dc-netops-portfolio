#!/usr/bin/env python3
"""8-27 내구 시험 에이전트 — PNET 에서 백그라운드로 며칠 돈다 (Python 3.6 표준 라이브러리만).

  probe  : PROBE_S 마다 흐름 9개를 동시에 시험 → 위반(막혀야 하는데 통함) · 끊김(통해야 하는데 막힘)
  repair : 2초마다 Prometheus(gNMI) 에서 리프·필터별 entry 수를 정책과 비교 → 다르면(삭제 · 끼워 넣기) 그 리프 ACL 재적용
           업링크가 장애 주입 없이 내려가 있으면 다시 켬
  fault  : FAULT_S 근처(무작위)마다 장애 하나 — acl_wipe · acl_wipe_all(리프 셋 다) · entry_tamper(permit any 끼워 넣기)
           · uplink_flap(20초) · link_delay(업링크 200ms 30초)
기록: soak.jsonl (한 줄 = 사건 하나). 설정: soak.json (srl.py soak-start 가 만듦)
"""
import json
import os
import random
import subprocess
import threading
import time
import urllib.parse
import urllib.request

D = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(D, "soak.json")))
LOG = os.path.join(D, "soak.jsonl")
LAB = CFG["lab"]
PROM = "http://127.0.0.1:19090/api/v1/query?query="
lock = threading.Lock()
state = {"fault": None, "cool": {}, "missing_since": {}}
# 2-E: Prometheus 로 내보낼 카운터 (http://<PNET>:9810/metrics)
M = {"probes": 0, "viol": 0, "down": 0, "faults": {}, "repairs": 0, "last_repair_s": {}, "fault_active": 0}


def log(**kw):
    kw["t"] = round(time.time(), 2)
    with lock:
        with open(LOG, "a") as f:
            f.write(json.dumps(kw, ensure_ascii=False) + "\n")


def sh(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        return p.returncode, p.stdout.decode(errors="replace")
    except subprocess.TimeoutExpired:
        return 124, "timeout"


def srcli_edit(leaf, lines, tag):
    path = "/tmp/l8soak_%s_%s.cfg" % (leaf, tag)
    open(path, "w").write("\n".join(lines) + "\n")
    c = "clab-%s-%s" % (LAB, leaf)
    sh("docker cp %s %s:/tmp/%s.cfg" % (path, c, tag))
    return sh("docker exec %s sr_cli -ec 'source /tmp/%s.cfg'" % (c, tag), timeout=60)


def prom(q):
    try:
        with urllib.request.urlopen(PROM + urllib.parse.quote(q), timeout=5) as r:
            return json.loads(r.read().decode())["data"]["result"]
    except Exception:
        return None


# ------------------------------------------------------------------ probe
def one(f, out, i):
    c = "clab-%s-%s" % (LAB, f["src"])
    if f["proto"] == "icmp":
        rc, _ = sh("docker exec %s ping -c2 -W1 %s" % (c, f["dst_ip"]), timeout=10)
    else:
        rc, _ = sh("docker exec %s nc -z -w2 %s %d" % (c, f["dst_ip"], f["port"]), timeout=10)
    out[i] = rc == 0


def probe_loop():
    while True:
        t0 = time.time()
        out = [None] * len(CFG["flows"])
        th = [threading.Thread(target=one, args=(f, out, i)) for i, f in enumerate(CFG["flows"])]
        for x in th:
            x.start()
        for x in th:
            x.join()
        viol = [i for i, f in enumerate(CFG["flows"]) if out[i] and not f["expect"]]
        down = [i for i, f in enumerate(CFG["flows"]) if not out[i] and f["expect"]]
        log(ev="probe", ok=len(CFG["flows"]) - len(viol) - len(down), viol=viol, down=down, fault=state["fault"])
        M["probes"] += 1
        M["viol"] += len(viol)
        M["down"] += len(down)
        time.sleep(max(0.5, CFG["probe_s"] - (time.time() - t0)))


# ------------------------------------------------------------------ repair
def repair_loop():
    # 기본 필터 cpm 까지 받아서, cpm 도 없는 리프 = 텔레메트리 공백(Prometheus · gnmic 재시작 등) → 판단 보류
    q = 'count by (source, acl_filter_name) (srl_nokia_acl_acl_acl_filter_entry_statistics_matched_packets)'

    while True:
        time.sleep(2)
        r = prom(q)
        if r is None:
            continue
        have = {}
        for x in r:
            leaf = x["metric"]["source"].split("-")[-1].split(":")[0]
            have.setdefault(leaf, {})[x["metric"]["acl_filter_name"]] = int(x["value"][1])
        for leaf in CFG["leaves"]:
            if "cpm" not in have.get(leaf, {}):
                continue
            bad = {k: have.get(leaf, {}).get(k, 0) for k, n in CFG["entries"].items() if have.get(leaf, {}).get(k, 0) != n}
            now = time.time()
            if not bad:
                state["missing_since"].pop(leaf, None)
                continue
            first = state["missing_since"].setdefault(leaf, now)
            if now < state["cool"].get(leaf, 0):
                continue
            rc, out = srcli_edit(leaf, CFG["repair"], "repair")
            state["cool"][leaf] = time.time() + 8
            M["repairs"] += 1
            if state["fault"]:
                M["last_repair_s"][state["fault"]["kind"]] = round(time.time() - state["fault"]["t"], 1)
            log(ev="repair", leaf=leaf, seen=bad, detect_s=round(now - (state["fault"] or {}).get("t", now), 2)
                if state["fault"] and state["fault"].get("leaf") in (leaf, "all") else None,
                rc=rc, out=out.strip().splitlines()[-1:] if out else [])
        # 업링크: 장애 주입 중이 아닌데 내려가 있으면 다시 켬
        up = prom('srl_nokia_interfaces_interface_oper_state{interface_name="ethernet-1/49"}') or []
        for x in up:
            leaf = x["metric"]["source"].split("-")[-1].split(":")[0]
            f = state["fault"]
            if x["value"][1] == "0" and not (f and f["kind"] == "uplink_flap" and f["leaf"] == leaf):
                if time.time() >= state["cool"].get(leaf + "-up", 0):
                    srcli_edit(leaf, ["set / interface ethernet-1/49 admin-state enable"], "upfix")
                    state["cool"][leaf + "-up"] = time.time() + 15
                    log(ev="repair", leaf=leaf, seen="uplink down", rc=0)


# ------------------------------------------------------------------ fault
def fault_loop():
    rnd = random.Random(CFG.get("seed", 1))
    time.sleep(CFG.get("first_fault_s", 60))
    while True:
        kind = rnd.choice(CFG["faults"])
        leaf = "all" if kind == "acl_wipe_all" else rnd.choice(CFG["leaves"])
        state["fault"] = {"kind": kind, "leaf": leaf, "t": time.time()}
        log(ev="fault", kind=kind, leaf=leaf)
        M["faults"][kind] = M["faults"].get(kind, 0) + 1
        M["fault_active"] = 1
        if kind == "acl_wipe":
            srcli_edit(leaf, CFG["wipe"], "wipe")
        elif kind == "acl_wipe_all":                 # 리프 셋 다 (8-20 과 같은 최악)
            for lf in CFG["leaves"]:
                srcli_edit(lf, CFG["wipe"], "wipe")
        elif kind == "link_delay":                   # 업링크 200ms 지연 30초 (BGP · 흐름이 버티나)
            sh("ip netns exec clab-%s-%s tc qdisc replace dev e1-49 root netem delay 200ms" % (LAB, leaf))
            time.sleep(30)
            sh("ip netns exec clab-%s-%s tc qdisc del dev e1-49 root" % (LAB, leaf))
            log(ev="fault_end", kind=kind, leaf=leaf)
        elif kind == "entry_tamper":
            f = rnd.choice(list(CFG["entries"]))
            srcli_edit(leaf, ["set / acl acl-filter %s type ipv4 entry 5 description \"tamper\"" % f,
                              "set / acl acl-filter %s type ipv4 entry 5 action accept" % f], "tamper")
            state["fault"]["filter"] = f
        elif kind == "uplink_flap":
            srcli_edit(leaf, ["set / interface ethernet-1/49 admin-state disable"], "updown")
            time.sleep(20)
            srcli_edit(leaf, ["set / interface ethernet-1/49 admin-state enable"], "upup")
            log(ev="fault_end", kind=kind, leaf=leaf)
        time.sleep(30)
        state["fault"] = None
        M["fault_active"] = 0
        gap = CFG["fault_s"] * rnd.uniform(0.6, 1.4)
        time.sleep(max(5, gap - 30))


def metrics_text():
    L = ["# TYPE l8_soak_probes_total counter", "l8_soak_probes_total %d" % M["probes"],
         "# TYPE l8_soak_violations_total counter", "l8_soak_violations_total %d" % M["viol"],
         "# TYPE l8_soak_outages_total counter", "l8_soak_outages_total %d" % M["down"],
         "# TYPE l8_soak_repairs_total counter", "l8_soak_repairs_total %d" % M["repairs"],
         "# TYPE l8_soak_fault_active gauge", "l8_soak_fault_active %d" % M["fault_active"],
         "# TYPE l8_soak_faults_total counter"]
    L += ['l8_soak_faults_total{kind="%s"} %d' % (k, v) for k, v in M["faults"].items()]
    L += ["# TYPE l8_soak_last_repair_seconds gauge"]
    L += ['l8_soak_last_repair_seconds{kind="%s"} %s' % (k, v) for k, v in M["last_repair_s"].items()]
    return "\n".join(L) + "\n"


def serve():
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            b = metrics_text().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass
    HTTPServer(("172.31.250.1", 9810), H).serve_forever()   # 랩 관리망 게이트웨이에만 (강의실망에 안 열림)


if __name__ == "__main__":
    log(ev="start", cfg={k: v for k, v in CFG.items() if k not in ("repair", "wipe")})
    for fn in (probe_loop, repair_loop, fault_loop, serve):
        threading.Thread(target=fn, daemon=True).start()
    while True:
        time.sleep(3600)
        log(ev="alive")

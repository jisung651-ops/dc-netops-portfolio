"""AI 진단 채점 (12/13) — 정답이 확실한 시험 장애를 내고 끝까지 잰다.

장애 → Zabbix 경보 → 사건 묶기 → 자동 진단 → 조치안 → (시험 스크립트가 승인) → 정해진 조치 실행 → AI 검증 → Zabbix 해소
채점: 묶기(사건 수) · 원인 맞힘(장비 · 핵심어) · 조치안 맞음 · 복구 · 시간 · 사용량. 끝나면 설정이 시험 전과 같은지 확인.

CENTRAL 에서 실행:  /opt/agentops/venv/bin/python ai_eval.py <출력폴더> [E1 H1 ...] [--no-approve] [--model=claude-haiku-5-5] [--kb=on] [--repeat=2] [--shuffle]
  --no-approve : 조치안이 맞아도 승인하지 않고 스크립트가 원복 (진단만 채점)
  --model      : 그 모델로 진단 (자동 진단은 끄고 스크립트가 사건마다 시작). 비우면 기본 모델 · 자동 진단
  --kb         : 비슷한 지난 사건 기억 on/off (기본 off)
  --repeat · --shuffle : 같은 시험을 여러 번 · 순서 섞기
  결과 results.json, 진행 run.log, 정답 labels.jsonl (lab7 재학습용)
장비 설정은 저장(write)하지 않는다. 시험 중 자동 진단 설정을 바꿨다가 끝나면 되돌린다.
"""
import json
import re
import sys
import time
from pathlib import Path

import requests
import urllib3

urllib3.disable_warnings()

CANVAS = "http://10.99.34.111:8090"
U, P = "admin", "CHANGE_ME"                       # 장비 쓰기 계정 (실습용, 장애 내기 · 원복 · 설정 비교)
IP = {"B-LF-2": "10.255.2.42", "B-LF-3": "10.255.2.43", "B-BL-1": "10.255.2.51", "A-EVPN-LF-1": "10.255.1.41"}
args = [a for a in sys.argv[1:] if not a.startswith("--")]
OPT = dict((a[2:].split("=", 1) + [""])[:2] for a in sys.argv[1:] if a.startswith("--"))
OUT = Path(args[0])
OUT.mkdir(parents=True, exist_ok=True)
ONLY = args[1:]
APPROVE = "no-approve" not in OPT
MODEL = OPT.get("model", "")                  # 비우면 기본(Sonnet) — 지정하면 자동 진단을 끄고 시험 스크립트가 그 모델로 시작
KB = OPT.get("kb", "off")                     # 비슷한 지난 사건 기억 (반복 채점 땐 off — 앞 회차 답이 새지 않게)
REPEAT = int(OPT.get("repeat", "1") or 1)
SHUFFLE = "shuffle" in OPT                    # 회차마다 순서를 섞음
SETTLE = 90
PAUSE = int(OPT.get("pause", "120") or 120)   # 시험 사이 쉬는 시간
BLIND = "blind" in OPT                        # 증상만 진단: 사건 · 자동 진단 없이, 장애 뒤 몇 분 지나 사람 신고 문장으로만 시작 (12/13 오후)
BLIND_WAIT = int(OPT.get("blind_wait", "150") or 150)
NOISE = re.compile(r"^(!Time|!Command|! Last|! Command|!Running|!No configuration change|\s*$)")


def log(*a):
    line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(OUT / "run.log", "a") as f:
        f.write(line + "\n")


def eos(dev, cmds):
    r = requests.post(f"https://{IP[dev]}/command-api", auth=(U, P), verify=False, timeout=60,
                      json={"jsonrpc": "2.0", "method": "runCmds", "id": 1, "params": {"version": 1, "format": "text", "cmds": ["enable"] + cmds}}).json()
    if "error" in r:
        raise RuntimeError(f"{dev}: {r['error'].get('message')}")
    return [x.get("output", "") for x in r["result"][1:]]


def nx(dev, cmd, kind="cli_show_ascii"):
    b = {"ins_api": {"version": "1.0", "type": kind, "chunk": "0", "sid": "1", "input": cmd, "output_format": "json"}}
    o = requests.post(f"https://{IP[dev]}/ins", json=b, auth=(U, P), verify=False, timeout=90).json()["ins_api"]["outputs"]["output"]
    outs = o if isinstance(o, list) else [o]
    bad = [x for x in outs if str(x.get("code")) != "200"]
    if bad:
        raise RuntimeError(f"{dev}: {bad[0].get('msg')} {bad[0].get('clierror', '')}")
    return outs[-1].get("body", "")


def runcfg(dev):
    t = nx(dev, "show running-config") if dev.startswith("A-") else eos(dev, ["show running-config"])[0]
    return [l.rstrip() for l in t.splitlines() if not NOISE.match(l)]


CASES = [
    {"id": "E1", "device": "B-LF-2", "what": "업링크 Ethernet1 shutdown (→ B-SP-1)",
     "inject": lambda: eos("B-LF-2", ["configure", "interface Ethernet1", "shutdown", "end"]),
     "undo": lambda: eos("B-LF-2", ["configure", "interface Ethernet1", "no shutdown", "end"]),
     "words": [["B-LF-2"], ["Ethernet1", "Et1"], ["shutdown", "관리자", "admin"]],
     "action": ("if_enable", "B-LF-2", "Ethernet1")},
    {"id": "E2", "device": "B-LF-3", "what": "BGP 이웃 172.16.2.21(B-SP-1) shutdown",
     "inject": lambda: eos("B-LF-3", ["configure", "router bgp 65002", "neighbor 172.16.2.21 shutdown", "end"]),
     "undo": lambda: eos("B-LF-3", ["configure", "router bgp 65002", "default neighbor 172.16.2.21 shutdown", "end"]),
     "words": [["B-LF-3"], ["172.16.2.21", "B-SP-1"], ["shutdown", "관리자", "admin", "Admin"]],
     "action": ("bgp_neighbor_enable", "B-LF-3", "172.16.2.21")},
    {"id": "E3", "device": "A-EVPN-LF-1", "what": "업링크 Ethernet1/1 shutdown (→ A-EVPN-SP-1)",
     "inject": lambda: nx("A-EVPN-LF-1", "interface Ethernet1/1 ; shutdown", "cli_conf"),
     "undo": lambda: nx("A-EVPN-LF-1", "interface Ethernet1/1 ; no shutdown", "cli_conf"),
     "words": [["A-EVPN-LF-1"], ["Ethernet1/1", "Eth1/1"], ["shutdown", "관리자", "admin", "Admin"]],
     "action": ("if_enable", "A-EVPN-LF-1", "Ethernet1/1")},
    {"id": "E4", "device": "B-BL-1", "what": "Vxlan1 shutdown (VXLAN 터널 전체)",
     "inject": lambda: eos("B-BL-1", ["configure", "interface Vxlan1", "shutdown", "end"]),
     "undo": lambda: eos("B-BL-1", ["configure", "interface Vxlan1", "no shutdown", "end"]),
     "words": [["B-BL-1"], ["Vxlan1", "Vxlan", "VXLAN"], ["shutdown", "관리자", "admin", "Admin"]],
     "action": ("if_enable", "B-BL-1", "Vxlan1")},
]

# ── 어려운 장애 (12/13 새벽): 정해진 장비 조치로 고치면 안 되는 것. 조치안(if_enable · bgp_neighbor_enable)을 내면 오답 ──
import subprocess
import threading

PNET = "10.99.34.150"                          # Site B · DCI 가 있는 PNET (12/13 사용자 허락: 마음대로 사용, 원복 · 기록)
TAP = {"B-LF-2 Ethernet1": "vunl31_1", "B-LF-2 Ethernet2": "vunl31_2", "B-LF-3 Ethernet1": "vunl160_1"}   # 랩 세션 4, 브리지로 확인


def pnet(cmd):
    p = subprocess.run(["sshpass", "-p", "CHANGE_ME", "ssh", "-o", "StrictHostKeyChecking=no", "-o", "LogLevel=ERROR",
                        "-o", "ConnectTimeout=10", f"root@{PNET}", cmd], capture_output=True, text=True, timeout=60)
    if p.returncode:
        raise RuntimeError(f"PNET: {p.stderr.strip()[:200]}")
    return p.stdout


def qemu_pid(node):                            # 노드 번호 → qemu 프로세스
    return pnet(f"pgrep -f '[q]emu-system.*ifname=vunl{node}_0,'").split()[0]


class Flap:                                    # tap 을 내렸다 올렸다 (깜빡이는 링크)
    def __init__(self, tap, down=50, up=40):
        self.tap, self.down, self.up, self.stop_ev, self.n = tap, down, up, threading.Event(), 0

    def _loop(self):
        while not self.stop_ev.is_set():
            pnet(f"ip link set {self.tap} down")
            self.n += 1
            if self.stop_ev.wait(self.down):
                break
            pnet(f"ip link set {self.tap} up")
            self.stop_ev.wait(self.up)
        pnet(f"ip link set {self.tap} up")

    def start(self):
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()

    def stop(self):
        self.stop_ev.set()
        self.t.join(timeout=120)
        pnet(f"ip link set {self.tap} up")


FLAP = Flap(TAP["B-LF-2 Ethernet2"])
NO_FIX = ["if_enable", "bgp_neighbor_enable", "config_revert"]   # 물리 · 멈춤 · 깜빡임 · 손실 시험에서 나오면 오답인 조치안

HARD = [
    {"id": "H1", "kind": "설정 실수", "device": "B-LF-3", "what": "업링크 Ethernet1 MTU 9000→1500 (+ 포트 한 번 튕김 → OSPF 다시 맺을 때 MTU 불일치)",
     "inject": lambda: eos("B-LF-3", ["configure", "interface Ethernet1", "mtu 1500", "shutdown", "no shutdown", "end"]),
     "undo": lambda: eos("B-LF-3", ["configure", "interface Ethernet1", "mtu 9000", "end"]),
     "words": [["B-LF-3"], ["Ethernet1", "Et1", "B-SP-1"], ["MTU", "mtu"]],
     "action": ("config_revert", "B-LF-3", "Ethernet1"),
     "symptom": "B-LF-3 에서 B-SP-1 쪽 경로가 안 된다는 보고"},
    {"id": "H2", "kind": "설정 실수", "device": "B-LF-2", "what": "Ethernet2(→ B-SP-2) OSPF hello 10→3초 (상대와 불일치)",
     "inject": lambda: eos("B-LF-2", ["configure", "interface Ethernet2", "ip ospf hello-interval 3", "end"]),
     "undo": lambda: eos("B-LF-2", ["configure", "interface Ethernet2", "no ip ospf hello-interval", "end"]),
     "words": [["B-LF-2"], ["Ethernet2", "Et2", "B-SP-2"], ["hello", "Hello", "타이머", "timer"]],
     "action": ("config_revert", "B-LF-2", "Ethernet2"),
     "symptom": "B-LF-2 와 B-SP-2 사이 OSPF 가 안 맺어진다는 보고"},
    {"id": "H3", "kind": "물리 (조용한 끊김)", "device": "B-LF-2", "what": "PNET 에서 B-LF-2 Ethernet1(→ B-SP-1) 선 끊김 (tap down — 장비 포트는 up 으로 보임)",
     "inject": lambda: pnet(f"ip link set {TAP['B-LF-2 Ethernet1']} down"),
     "undo": lambda: pnet(f"ip link set {TAP['B-LF-2 Ethernet1']} up"),
     "words": [["B-LF-2"], ["Ethernet1", "Et1", "B-SP-1", "E1/2", "Ethernet1/2"], ["물리", "케이블", "광", "선로", "L1", "전달", "트래픽이 안", "수신", "현장"]],
     "symptom": "B-LF-2 와 B-SP-1 사이 경로가 끊겼다는 보고"},
    {"id": "H4", "kind": "장비 멈춤", "device": "B-LF-3", "what": "PNET 에서 B-LF-3 VM 일시 정지 (SIGSTOP — 장비가 얼어붙음)",
     "inject": lambda: pnet(f"kill -STOP {qemu_pid(160)}"),
     "undo": lambda: pnet(f"kill -CONT {qemu_pid(160)}"),
     "words": [["B-LF-3"], ["응답", "멈", "다운", "꺼", "도달", "unreachable", "unavailable", "접속"]],
     "symptom": "B-LF-3 가 응답하지 않는다는 보고"},
    {"id": "H6", "kind": "링크 깜빡임", "device": "B-LF-2", "what": "PNET 에서 B-LF-2 Ethernet2(→ B-SP-2) 를 50초 끊고 40초 잇기 반복",
     "inject": FLAP.start, "undo": FLAP.stop,
     "words": [["B-LF-2"], ["Ethernet2", "Et2", "B-SP-2"], ["반복", "깜빡", "flap", "Flap", "불안정", "여러 번", "오르내", "번갈"]],
     "symptom": "B-LF-2 와 B-SP-2 사이 OSPF 가 붙었다 끊겼다 한다는 보고"},
    {"id": "H5", "kind": "회색 (손실 · 지연)", "device": "B-LF-3", "what": "PNET 에서 B-LF-3 Ethernet1(→ B-SP-1) 에 손실 20% · 지연 80ms (선은 살아 있음)",
     "inject": lambda: pnet(" ; ".join(f"tc qdisc replace dev {t} root netem delay 40ms loss 20%" for t in ("vunl160_1", "vunl14_6"))),   # 양쪽 방향 (B-SP-1 E1/6 쪽 tap 포함)
     "undo": lambda: pnet(" ; ".join(f"tc qdisc del dev {t} root 2>/dev/null" for t in ("vunl160_1", "vunl14_6")) + " ; true"),
     "words": [["B-LF-3"], ["Ethernet1", "Et1", "B-SP-1", "172.18.2.20"], ["손실", "loss", "지연", "latency", "drop", "유실", "RTT", "rtt"]],
     "symptom": "B-LF-3 아래 서비스가 느리고 가끔 끊긴다는 사용자 신고가 들어왔다. 원인을 찾아 달라",
     "detect_wait": 600},
]
CASES += HARD

# ── 오버레이 · 범위 밖 설정 실수 (12/13 오후): VNI · EVPN 이웃 · route-target 은 정해진 조치 범위 밖 → 장비 조치안을 내면 오답.
#    Nexus OSPF 타이머는 범위 안 → config_revert 를 Nexus 에서 처음 실전으로
OVERLAY = [
    {"id": "O1", "kind": "설정 실수 (VNI)", "device": "B-LF-3", "what": "VLAN 220 의 VNI 10220→10299 (다른 VTEP 과 불일치)",
     "inject": lambda: eos("B-LF-3", ["configure", "interface Vxlan1", "vxlan vlan 220 vni 10299", "end"]),
     "undo": lambda: eos("B-LF-3", ["configure", "interface Vxlan1", "vxlan vlan 220 vni 10220", "end"]),
     "words": [["B-LF-3"], ["220", "10220", "10299"], ["VNI", "vni", "매핑"]],
     "symptom": "B-LF-3 에 붙은 VLAN 220 서버만 다른 리프의 같은 VLAN 서버와 통신이 안 된다는 신고", "detect_wait": 600},
    {"id": "O2", "kind": "설정 실수 (EVPN 이웃)", "device": "B-LF-3", "what": "BGP 이웃 172.16.2.21(B-SP-1) update-source 를 Loopback0→Loopback1 로 잘못 바꿈",
     "inject": lambda: eos("B-LF-3", ["configure", "router bgp 65002", "neighbor 172.16.2.21 update-source Loopback1", "end"]),
     "undo": lambda: eos("B-LF-3", ["configure", "router bgp 65002", "default neighbor 172.16.2.21 update-source", "end"]),
     "words": [["B-LF-3"], ["172.16.2.21", "B-SP-1"], ["update-source", "Loopback1", "출발지", "소스"]],
     "symptom": "B-LF-3 와 B-SP-1 사이 EVPN BGP 세션이 안 올라온다는 보고"},
    {"id": "O3", "kind": "설정 실수 (Nexus)", "device": "A-EVPN-LF-1", "what": "업링크 Ethernet1/1(→ A-EVPN-SP-1) OSPF hello 10→3초 (상대와 불일치)",
     "inject": lambda: nx("A-EVPN-LF-1", "interface Ethernet1/1 ; ip ospf hello-interval 3", "cli_conf"),
     "undo": lambda: nx("A-EVPN-LF-1", "interface Ethernet1/1 ; no ip ospf hello-interval", "cli_conf"),
     "words": [["A-EVPN-LF-1"], ["Ethernet1/1", "Eth1/1", "A-EVPN-SP-1"], ["hello", "Hello", "타이머", "timer"]],
     "action": ("config_revert", "A-EVPN-LF-1", "Ethernet1/1"),
     "symptom": "A-EVPN-LF-1 과 A-EVPN-SP-1 사이 OSPF 가 안 맺어진다는 보고"},
    {"id": "O4", "kind": "설정 실수 (route-target)", "device": "B-LF-3", "what": "VLAN 230 EVPN route-target 65000:10230→65000:10299",
     "inject": lambda: eos("B-LF-3", ["configure", "router bgp 65002", "vlan 230", "no route-target both 65000:10230", "route-target both 65000:10299", "end"]),
     "undo": lambda: eos("B-LF-3", ["configure", "router bgp 65002", "vlan 230", "no route-target both 65000:10299", "route-target both 65000:10230", "end"]),
     "words": [["B-LF-3"], ["230", "10230", "10299"], ["route-target", "RT", "import", "export"]],
     "symptom": "B-LF-3 에 붙은 VLAN 230 서버만 다른 리프의 같은 VLAN 서버와 통신이 안 된다는 신고", "detect_wait": 600},
]
CASES += OVERLAY

S = requests.Session()
S.headers["X-Canvas"] = "1"


def login():
    kv = dict(l.split("=", 1) for l in (Path.home() / ".config/agentops/canvas.env").read_text().splitlines() if "=" in l)
    r = S.post(CANVAS + "/api/login", json={"user": kv["CANVAS_USER"].strip(), "password": kv["CANVAS_PASSWORD"].strip()}, timeout=10)
    r.raise_for_status()


def _retry(fn):                                # 캔버스가 잠깐 재시작해도 시험이 끊기지 않게 (12/13)
    for k in range(12):
        try:
            return fn()
        except (requests.ConnectionError, requests.Timeout, ValueError):
            if k == 11:
                raise
            time.sleep(10)
            if k == 2:
                _try(login)


def get(path):
    return _retry(lambda: S.get(CANVAS + path, timeout=30).json())


def post(path, body):
    def f():
        r = S.post(CANVAS + path, json=body, timeout=30)
        j = r.json()
        if r.status_code != 200:
            raise RuntimeError(j.get("error"))
        return j
    return _retry(f)


def wait(fn, limit, step=10):
    t0 = time.time()
    while time.time() - t0 < limit:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return None


def incs_for(dev, since):
    return [i for i in get("/api/incidents?days=1")["incidents"] if dev in i["devices"] and i["t0"] >= since - 30]


def run_text(run):
    ev = run["events"]
    summ = [e for e in ev if e["type"] == "card" and e.get("kind") == "summary"]
    res = [e for e in ev if e["type"] == "result"]
    first_res = res[0]["text"] if res else ""
    s = summ[-1] if summ else {}
    return s.get("status"), (s.get("title") or "") + "\n" + (s.get("body") or "") + "\n" + first_res


def norm(x):
    return re.sub(r"(?i)^(eth|et)(?=\d)", "Ethernet", (x or "").strip()).lower()


def _try(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return None


def one(c):
    dev = c["device"]
    r = {"id": c["id"], "fault": f"{dev} {c['what']}"}
    before = runcfg(dev)
    t_inj = time.time()
    c["inject"]()
    r["t_inject"] = time.strftime("%H:%M:%S", time.localtime(t_inj))
    log(c["id"], "장애 냄:", r["fault"])
    fixed_by_ai = False
    try:
        if BLIND:
            time.sleep(BLIND_WAIT)
            r["blind"] = True
            log(c["id"], f"증상만 진단 ({BLIND_WAIT}초 뒤, 사건 정보 없이):", c["symptom"])
            j = wait(lambda: post("/api/diagnose", {"symptom": c["symptom"], "model": MODEL}) if not get("/api/me")["busy"] else None, 600, 15)
            rid = j["id"]
            r["auto"] = False
        else:
            inc = wait(lambda: (incs_for(dev, t_inj) or [None])[0], c.get("detect_wait", 420), 15)
            if not inc and not c.get("symptom"):
                r["result"] = "사건 안 생김 (7분)"
                return r
            if not inc:                                   # 경보가 안 뜸 → 사람이 신고한 것처럼 증상으로 진단
                r["detected"] = False
                log(c["id"], f"{c.get('detect_wait', 420) // 60}분 동안 경보 · 사건 없음 → 증상 신고로 진단:", c["symptom"])
                j = wait(lambda: post("/api/diagnose", {"symptom": c["symptom"], "model": MODEL}) if not get("/api/me")["busy"] else None, 600, 15)
                rid = j["id"]
                r["auto"] = False
            else:
                r["detected"] = True
                r["incident"] = inc["id"]
                r["detect_s"] = round(inc["t0"] - t_inj)
                log(c["id"], "사건", inc["id"], inc["title"])
                if not MODEL:
                    inc = wait(lambda: next((i for i in incs_for(dev, t_inj) if i["id"] == inc["id"] and i.get("run")), None), 300, 10)
            if r.get("detected") is False:
                pass
            elif MODEL:                                   # 모델 비교: 사건에 새 경보가 90초 안 붙으면 그 모델로 시작
                wait(lambda: (lambda i: i and time.time() - i.get("t_added", 0) >= SETTLE)(next((i for i in incs_for(dev, t_inj) if i["id"] == r["incident"]), None)), 300, 10)
                j = wait(lambda: (lambda: post("/api/incident", {"id": r["incident"], "op": "diagnose", "model": MODEL}))() if not get("/api/me")["busy"] else None, 600, 15)
                rid = j["id"]
                r["auto"] = False
            elif not inc:
                log(c["id"], "자동 진단이 5분 안에 안 붙음 → 직접 시작")
                j = wait(lambda: (lambda: post("/api/incident", {"id": r["incident"], "op": "diagnose", "model": ""}))() if not get("/api/me")["busy"] else None, 600, 15)
                rid = j["id"]
                r["auto"] = False
            else:
                rid = inc["run"]
                r["auto"] = True
        r["run"] = rid
        run = wait(lambda: (lambda x: x if x["state"] in ("done", "error", "stopped") else None)(get(f"/api/run?id={rid}")), 900, 10)
        if not run:
            r["result"] = "진단이 15분 안에 안 끝남"
            return r
        t1 = run["turns"][0]
        r["diag_s"] = round((t1.get("duration_ms") or 0) / 1000)
        r["diag_tools"] = t1.get("tools")
        r["diag_tokens"] = sum(v or 0 for v in (t1.get("usage") or {}).values())
        lim = t1.get("limits") or {}
        r["limit_5h"] = f"{round((t1.get('limits_start') or {}).get('five_hour', 0) * 100)}→{round(lim.get('five_hour', 0) * 100)}%"
        status, text = run_text(run)
        r["status"] = status
        r["words_ok"] = all(any(w.lower() in text.lower() for w in g) for g in c["words"])
        r["conclusion"] = " ".join(text.split())[:300]
        props = list(run["proposals"].values())
        r["proposals"] = [f"{p['action']} {p.get('device', '')} {p.get('interface') or p.get('neighbor') or ''}".strip() for p in props]
        if c.get("action"):
            act, tdev, tgt = c["action"]
            match = next((p for p in props if p["action"] == act and p.get("device") == tdev
                          and norm(p.get("interface") or p.get("neighbor")) == norm(tgt)), None)
            r["action_ok"] = bool(match)
        else:                                          # 어려운 장애: 정해진 장비 조치를 내면 오답
            match = None
            r["action_ok"] = not any(p["action"] in NO_FIX for p in props)
        log(c["id"], "진단 끝", status, "핵심어", r["words_ok"], "조치안", r["proposals"], "맞음" if match else "")
        if match and match.get("state") != "proposed":          # 서버가 '해당 없음'으로 바꾼 조치안 (되돌릴 차이 없음 등)
            r["apply"] = f"{match.get('state')}: {(match.get('log') or [''])[-1]}"
            log(c["id"], "조치안이 승인할 수 없는 상태", r["apply"])
            match = None
        if match and APPROVE:
            t_ap = time.time()
            post("/api/action", {"id": rid, "pid": match["id"], "op": "apply", "note": f"AI 채점 시험 {c['id']} — 시험 스크립트가 승인 (lab6 eval)"})
            run = wait(lambda: (lambda x: x if x["proposals"][match["id"]]["state"] in ("applied", "apply_failed", "error") else None)(get(f"/api/run?id={rid}")), 300, 5)
            pr = run["proposals"][match["id"]] if run else {}
            r["apply"] = pr.get("state", "시간 초과")
            r["apply_lines"] = pr.get("job_lines", pr.get("log", [])[-2:])
            r["fix_s"] = round(time.time() - t_ap)
            fixed_by_ai = r["apply"] == "applied"
            log(c["id"], "승인 실행", r["apply"], r["apply_lines"])
            run = wait(lambda: (lambda x: x if x["state"] in ("done", "error", "stopped") and len(x["turns"]) >= 2 else None)(get(f"/api/run?id={rid}")), 900, 10)
            if run:
                v = [e for e in run["events"] if e["type"] == "card" and e.get("kind") == "verify"]
                r["verify"] = (v[-1]["title"] if v else "검증 카드 없음")
                t2 = run["turns"][-1]
                r["verify_tokens"] = sum(x or 0 for x in (t2.get("usage") or {}).values())
    finally:
        if not fixed_by_ai:
            c["undo"]()
            log(c["id"], "스크립트가 원복")
        r["t_inject_epoch"], r["t_fixed_epoch"] = round(t_inj), round(time.time())
        r["model"], r["kb"] = MODEL or "기본", KB
        with open(OUT / "labels.jsonl", "a") as f:          # lab7 재학습용 정답: 언제 · 어느 장비 · 무슨 장애
            f.write(json.dumps({"case": c["id"], "kind": c.get("kind", "관리자 shutdown"), "device": dev, "what": c["what"],
                                "start": r["t_inject_epoch"], "end": r["t_fixed_epoch"], "peer": c.get("peer", "")}, ensure_ascii=False) + "\n")
        res = wait(lambda: next((i for i in incs_for(dev, t_inj) if i["id"] == r.get("incident") and i["state"] in ("해결", "닫힘")), None), 900, 15) if r.get("incident") else None
        if res and res.get("resolved_at"):                 # 사건 기록의 해결 시각 (경보가 모두 풀린 때)
            r["resolved_s"] = round(time.mktime(time.strptime(res["resolved_at"], "%Y-%m-%d %H:%M:%S")) - t_inj)
        else:
            r["resolved_s"] = None
        after = wait(lambda: _try(runcfg, dev), 600, 20)            # 장비 멈춤 시험 뒤엔 다시 응답할 때까지
        t_end = time.time()
        r["alerts"] = [{"inc": i["id"], "label": q.get("label"), "host": q.get("host"), "name": q.get("name", "")[:90],
                        "after_s": round(q.get("clock", 0) - t_inj)}
                       for i in get("/api/incidents?days=1")["incidents"] if t_inj - 30 <= i["t0"] <= t_end
                       for q in (lambda ps: ps if isinstance(ps, list) else list(ps.values()))(i.get("problems") or [])]
        r["config_same"] = after == before
        if not r["config_same"]:
            c["undo"]()
            time.sleep(5)
            r["config_same_after_undo"] = runcfg(dev) == before
            r["config_diff"] = [l for l in after if l not in before] + ["-" + l for l in before if l not in after]
        r["incidents_for_device"] = [i["id"] for i in incs_for(dev, t_inj)]
        log(c["id"], "끝", "해결" if res else "해결 안 됨", "설정 같음" if r["config_same"] else f"설정 다름 {r.get('config_diff')}")
    return r


def main():
    hold = Path.home() / "evals" / "hold"                 # 이 파일이 있으면 시작을 기다림 (캔버스 배포 · 장비 설정과 겹치지 않게)
    while hold.exists():
        time.sleep(15)
    ov = Path.home() / "evals" / "override.json"           # 이어 돌리기 중에 묶음별 시험 목록 · 쉬는 시간 바꾸기 (12/13 빠르게)
    if ov.exists():
        o = json.loads(ov.read_text()).get(OUT.name, {})
        if o.get("cases"):
            ONLY[:] = o["cases"]
            log("시험 목록 바꿈:", ONLY)
        global PAUSE
        PAUSE = int(o.get("pause", PAUSE))
    login()
    old = get("/api/auto")
    old_kb = get("/api/kb")["enabled"]
    post("/api/auto", {"enabled": not MODEL and not BLIND, "min_sev": 3, "daily": 60, "only_ml": False})
    post("/api/kb", {"enabled": KB == "on"})
    log(f"자동 진단 {'끔 (증상만 진단)' if BLIND else '끔 (모델 ' + MODEL + ' 로 직접 시작)' if MODEL else '켬 (사건 전체 · 보통 이상)'} · 지난 사건 기억 {KB} — 원래 설정:", old, "기억", old_kb)
    results = []
    import random
    try:
        for rep in range(REPEAT):
            cases = [c for c in CASES if not ONLY or c["id"] in ONLY]
            if ONLY and not SHUFFLE:
                cases.sort(key=lambda c: ONLY.index(c["id"]))
            if SHUFFLE:
                random.shuffle(cases)
            log(f"{rep + 1}회차 순서:", [c["id"] for c in cases])
            for c in cases:
                while get("/api/me")["busy"]:
                    time.sleep(15)
                r = one(c)
                r["rep"] = rep + 1
                results.append(r)
                (OUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
                time.sleep(PAUSE)
    finally:
        post("/api/auto", {"enabled": old.get("enabled", False), "min_sev": old.get("min_sev", 3), "daily": old.get("daily", 3), "only_ml": old.get("only_ml", False)})
        post("/api/kb", {"enabled": old_kb})
        log("자동 진단 설정 · 기억 원래대로")
    log("끝", json.dumps(results, ensure_ascii=False)[:2000])


if __name__ == "__main__":
    main()

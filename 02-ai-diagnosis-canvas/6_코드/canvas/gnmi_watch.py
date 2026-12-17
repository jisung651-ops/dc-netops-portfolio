"""gNMI 스트리밍 텔레메트리 감시 (12/13) — 장비가 밀어 주는 값으로 SNMP 5분 평균에 묻히는 변화를 잡는다.

수집기: gnmic (CENTRAL ~/.local/bin/gnmic, openconfig 공식 릴리스) 를 하위 프로세스로 돌린다. 읽기 전용 계정(zabbix).
대상: data/gnmi.yml 의 장비 (Arista vEOS 4.29, `management api gnmi` / `transport grpc default` / `vrf MGMT`)
구독
  - 업링크 카운터 10초마다 (sample): in/out-pkts · discards · errors → pps 계산
  - 포트 oper-status · BGP session-state 는 바뀌는 순간 (on-change) → runs/gnmi_events.jsonl (syslog 와 시간 비교용)
감지 → signals 에 넣는 신호
  - 트래픽 급증: 업링크 pps 가 평소(급증이 아닐 때 최근 30번 중앙값)의 10배 이상이고 200pps 이상인 상태가 30초(3번) 이어짐
  - 폐기 · 에러 증가: discards · errors 가 3번 연속 늘어남
vEOS 4.29 gNMI 에는 OSPF 이웃 상태가 없다 (OpenConfig ospfv2 미지원, eos_native 에도 이웃 표 없음) → OSPF 는 로그로 본다.
"""
import json
import os
import statistics
import subprocess
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

import netlib as nl

GNMIC = Path.home() / ".local/bin/gnmic"
CONF = nl.DATA / "gnmi.yml"
EVENTS = nl.BASE / "runs" / "gnmi_events.jsonl"
SURGE_X, SURGE_MIN, SURGE_N = 10, 200, 3
lock = threading.Lock()
st = {"rate": defaultdict(lambda: deque(maxlen=60)), "base": defaultdict(lambda: deque(maxlen=30)), "last": {}, "cr": {}, "badc": {}, "bad": defaultdict(int), "drops": defaultdict(lambda: deque(maxlen=60)),
      "found": {}, "lines": 0, "started": 0, "err": ""}


_tg = {"at": 0, "v": []}


def targets():
    if time.time() - _tg["at"] > 60:
        try:
            _tg["v"] = nl._yaml("gnmi.yml").get("targets", []) or []
        except Exception:
            _tg["v"] = []
        _tg["at"] = time.time()
    return _tg["v"]


def _config(tg):
    import yaml
    c = {"insecure": True, "encoding": "json_ietf", "timeout": "20s",
         "targets": {f"{d['ip']}:6030": {"name": d["name"]} for d in tg},
         "subscriptions": {
             "counters": {"paths": [f"/interfaces/interface[name={i}]/state/counters" for i in ("Ethernet1", "Ethernet2")],
                          "stream-mode": "sample", "sample-interval": "10s"},
             "state": {"paths": ["/interfaces/interface/state/oper-status",
                                 "/network-instances/network-instance/protocols/protocol/bgp/neighbors/neighbor/state/session-state"],
                       "stream-mode": "on-change"}},
         "outputs": {"out": {"type": "file", "filename": "/dev/stdout", "format": "event", "multiline": False}}}
    p = nl.BASE / "runs" / "gnmic.yml"
    p.write_text(yaml.safe_dump(c, allow_unicode=True))
    return p


def _on_event(ev):
    tags, vals = ev.get("tags", {}), ev.get("values", {})
    dev = tags.get("source", "").split(":")[0]
    dev = next((d["name"] for d in targets() if d["ip"] == dev), dev)
    t = ev.get("timestamp", time.time_ns()) / 1e9
    sub = tags.get("subscription-name", "")
    if sub == "counters":                                           # 카운터는 항목마다 따로 온다 → 항목별 속도
        ifn = tags.get("interface_name", "?")
        for k, v in vals.items():
            name = k.rsplit("/", 1)[-1].split(":")[-1]
            ck = (dev, ifn, name)
            prev = st["last"].get(ck)
            st["last"][ck] = (t, int(v))
            if not prev or t <= prev[0]:
                continue
            r = (int(v) - prev[1]) / (t - prev[0])
            if name in ("in-pkts", "out-pkts"):
                st["cr"][ck] = max(0.0, r)
                if name == "in-pkts":
                    pps = st["cr"][ck] + st["cr"].get((dev, ifn, "out-pkts"), 0.0)
                    st["rate"][(dev, ifn)].append((t, pps))
                    base = st["base"][(dev, ifn)]                 # 평소값은 급증이 아닐 때만 쌓는다 (길게 이어지는 급증이 기준을 올리지 않게)
                    b = statistics.median(base) if len(base) >= 6 else None
                    if b is None or pps < max(SURGE_MIN, SURGE_X * max(b, 1)):
                        base.append(pps)
            elif name in ("in-discards", "out-discards", "in-errors", "out-errors"):
                st["badc"][ck] = st["badc"].get(ck, 0) + 1 if r > 0 else 0
                st["bad"][(dev, ifn)] = max(st["badc"].get((dev, ifn, n), 0) for n in ("in-discards", "out-discards", "in-errors", "out-errors"))
        return
    with open(EVENTS, "a") as f:                                    # on-change: 상태가 바뀐 순간
        for k, v in vals.items():
            f.write(json.dumps({"t": round(t, 3), "dev": dev, "path": k, "value": v,
                                "key": {x: y for x, y in tags.items() if x not in ("source", "subscription-name")}}, ensure_ascii=False) + "\n")


def evaluate():
    found = {}
    now = time.time()
    for (dev, ifn), q in list(st["rate"].items()):
        rec = [p for t, p in q if now - t < 60]
        if len(rec) < SURGE_N:
            continue
        base = st["base"][(dev, ifn)]
        b = statistics.median(base) if len(base) >= 6 else None
        last3 = rec[-SURGE_N:]
        if b is not None and all(p >= max(SURGE_MIN, SURGE_X * max(b, 1)) for p in last3):
            sid = f"S-gnmi-surge-{dev}-{ifn}"
            found[sid] = {"host": dev, "kind": "트래픽 급증", "devs": [dev],
                          "name": f"[감지] 트래픽 급증 (gNMI 10초): {dev} {ifn} {max(last3):.0f}pps — 평소 {b:.0f}pps 의 {max(last3) / max(b, 1):.0f}배, 30초 넘게",
                          "clock": int(now)}
    for (dev, ifn), n in st["bad"].items():
        if n >= 3:
            found[f"S-gnmi-drop-{dev}-{ifn}"] = {"host": dev, "kind": "폐기 · 에러 증가", "devs": [dev], "clock": int(now),
                                                 "name": f"[감지] 폐기 · 에러 증가 (gNMI 10초): {dev} {ifn} — {n}번 연속 늘어남"}
    with lock:
        st["found"] = found
    return found


def _watch_targets(p, tg, log):
    """data/gnmi.yml 대상이 바뀌면 gnmic 만 다시 띄운다 (캔버스 재시작 없이)"""
    while p.poll() is None:
        time.sleep(60)
        if p.poll() is None and [d["ip"] for d in targets()] != [d["ip"] for d in tg]:
            st["reload"] = True
            p.terminate()
            return


def run(log):
    tg = targets()
    if not tg or not GNMIC.exists():
        log("gNMI 감시 안 함", "대상 없음" if not tg else "gnmic 없음")
        return
    env = dict(os.environ, GNMIC_USERNAME=os.environ.get("DEV_USER", "zabbix"), GNMIC_PASSWORD=os.environ["DEV_PASSWORD"])
    while True:
        tg = targets() or tg
        cfg = _config(tg)
        st["started"] = int(time.time())
        p = subprocess.Popen([str(GNMIC), "--config", str(cfg), "subscribe"], env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, bufsize=1)
        log("gNMI 구독 시작", [d["name"] for d in tg])
        threading.Thread(target=_watch_targets, args=(p, tg, log), daemon=True).start()
        for line in p.stdout:
            line = line.strip()
            if not line.startswith(("{", "[")):
                continue
            try:
                j = json.loads(line)
            except ValueError:
                continue
            for ev in j if isinstance(j, list) else [j]:
                st["lines"] += 1
                try:
                    _on_event(ev)
                except Exception as e:
                    st["err"] = str(e)[:200]
        st["err"] = (p.stderr.read() or "")[-300:]
        if st.pop("reload", None):
            log("gNMI 대상 바뀜 — 바로 다시 구독", "")
            continue
        log("gNMI 구독 끝남 — 30초 뒤 다시", st["err"])
        time.sleep(30)


def summary():
    out = []
    for (dev, ifn), q in st["rate"].items():
        if q:
            base = list(st["base"][(dev, ifn)])
            out.append({"dev": dev, "if": ifn, "pps": round(q[-1][1], 1), "base": round(statistics.median(base), 1) if base else None})
    return {"targets": [d["name"] for d in targets()], "events": st["lines"], "rates": out, "err": st["err"]}

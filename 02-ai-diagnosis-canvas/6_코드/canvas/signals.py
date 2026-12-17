"""규칙 밖 감지 (12/13) — Zabbix 규칙 · lab7 ML 이 놓친 장애를 lab6 쪽에서 따로 잡는다.

lab5 Zabbix 는 손대지 않는다. 여기서 만든 감지 결과(신호)는 Zabbix 장애와 같은 모양으로 사건 묶기에 들어간다 (eventid 'S-…').

1. 깜빡임     장비 로그(/var/log/remote)에서 같은 OSPF · BGP 이웃 또는 포트가 15분 안에 3번 이상 끊김
                (Zabbix OSPF 규칙은 3번 연속 낮아야 울려서 짧게 끊겼다 붙는 링크는 못 잡음 — 12/13 H6)
2. OSPF 협상 오류  hello · dead 타이머 · MTU 불일치 로그가 3분 안에 3번 이상 (이웃이 안 맺어지는 설정 실수 — H1 · H2)
4. (gnmi_watch.py) 트래픽 급증 · 폐기 증가 — gNMI 10초 카운터
3. 링크 손실 · 지연  패브릭 링크(underlay) 양 끝 IP 사이 ping 5개를 2분마다. 최근 3번 중 2번이
                손실 20% 이상이거나 평소 지연보다 크게 늦으면 (선은 살아 있는 회색 장애 — H5)

읽기 전용: 로그 파일 읽기와 읽기 전용 계정의 ping 만 쓴다.
"""
import json
import re
import statistics
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import netlib as nl

LOGDIR = Path("/var/log/remote")
FILE = nl.BASE / "runs" / "signals.json"
TAIL = 400_000                 # 장비 로그 파일마다 끝에서 읽는 바이트
FLAP_WIN, FLAP_N, FLAP_QUIET = 900, 3, 360       # 15분 안에 3번 이상 끊김 (2번은 장애 냄 + 고침으로도 생김), 마지막 끊김 뒤 6분 조용하면 풀림
NEG_WIN, NEG_N = 180, 3                           # 3분 안에 협상 오류 3번 이상
PROBE_EVERY, PROBE_COUNT = 120, 5
LOSS_PCT = 20
lock = threading.Lock()
state = {"active": {}, "probe": {}, "probe_at": 0, "log_at": 0, "errors": []}

# ---------------------------------------------------------------- 로그
DOWN = [  # (종류, 정규식) — 끊김 한 번. 그룹 1 = 이웃 IP 또는 포트
    ("OSPF", re.compile(r"OSPF_ADJACENCY_TEARDOWN: NGB (\S+?),")),                     # Arista
    ("OSPF", re.compile(r"%OSPF-5-ADJCHANGE:.*Nbr (\S+) on \S+ went DOWN")),             # Nexus
    ("BGP", re.compile(r"%BGP-5-ADJCHANGE: peer (\S+) .*old state Established")),        # Arista
    ("BGP", re.compile(r"%BGP-5-ADJCHANGE:.*neighbor (\S+) Down")),                      # Nexus
    ("포트", re.compile(r"%LINEPROTO-5-UPDOWN: Line protocol on Interface ((?:Ethernet|Port-Channel)\S+).*changed state to down")),
    ("포트", re.compile(r"%ETHPORT-5-IF_DOWN\w*: Interface ((?:Ethernet|port-channel)\S+) is down")),
]
UP = [  # 다시 맺어짐 — '끊긴 채' 판단용 (12/13 오후: Nexus 는 hello 불일치를 따로 로그로 안 남김)
    ("OSPF", re.compile(r"OSPF_ADJACENCY_ESTABLISHED: NGB (\S+?),")),
    ("OSPF", re.compile(r"%OSPF-5-ADJCHANGE:.*Nbr (\S+) on \S+ went FULL")),
    ("BGP", re.compile(r"%BGP-5-ADJCHANGE: peer (\S+) .*new state Established")),
    ("BGP", re.compile(r"%BGP-5-ADJCHANGE:.*neighbor (\S+) Up")),
]
STUCK = 120                                        # 이웃이 끊긴 뒤 2분 넘게 다시 안 맺어지면
NEG = re.compile(r"OSPF: invalid (HELLO|DD) packet from (\S+): ([^(\]]+)")
REPEAT = re.compile(r"message repeated (\d+) times")


def _ts(line):
    try:
        return datetime.fromisoformat(line.split(" ", 1)[0]).timestamp()
    except ValueError:
        return None


def _tail(p: Path):
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            n = f.tell()
            f.seek(max(0, n - TAIL))
            return f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return []


def _fabric():
    return [d for d in nl.devices() if d["platform"] in ("eos", "nxos")]


def scan_logs(now=None):
    """장비마다 최근 로그에서 깜빡임 · 협상 오류 신호를 찾는다."""
    now = now or time.time()
    found = {}
    for d in _fabric():
        downs, negs, ups = defaultdict(list), defaultdict(list), defaultdict(list)
        seen = set()
        for name in (f"{d['name']}.log", f"{d['mgmt_ip']}.log"):
            for line in _tail(LOGDIR / name):
                t = _ts(line)
                if t is None or not 0 <= now - t <= FLAP_WIN:
                    continue
                for kind, rx in DOWN:
                    m = rx.search(line)
                    if m:
                        key = (kind, m.group(1).rstrip(","))
                        if (key, int(t)) not in seen:            # Nexus 는 같은 끊김을 두 줄(ADJCHANGE · NBRSTATE)로 남길 때가 있음
                            seen.add((key, int(t)))
                            downs[key].append(t)
                        break
                for kind, rx in UP:
                    m = rx.search(line)
                    if m:
                        ups[(kind, m.group(1).rstrip(","))].append(t)
                        break
                m = NEG.search(line)
                if m and now - t <= NEG_WIN:
                    r = REPEAT.search(line)
                    negs[(m.group(2).rstrip(":"), m.group(3).strip())].append((t, int(r.group(1)) if r else 1))
        for (kind, who), ts in downs.items():
            if len(ts) >= FLAP_N and now - max(ts) <= FLAP_QUIET:
                peer = _peer_dev(who) if kind != "포트" else ""
                sid = f"S-flap-{d['name']}-{kind}-{who}"
                found[sid] = {"host": d["name"], "kind": "깜빡임", "devs": sorted({d["name"], peer} - {""}),
                              "name": f"[감지] 깜빡임: {kind} {'포트' if kind == '포트' else '이웃'} {who}{' (' + peer + ')' if peer else ''} "
                                      f"{len(ts)}번 끊김 / 15분",
                              "clock": int(min(ts)), "detail": [time.strftime("%H:%M:%S", time.localtime(x)) for x in sorted(ts)]}
        for (kind, who), ts in downs.items():
            if kind == "포트" or len(ts) >= FLAP_N:
                continue
            last = max(ts)
            if now - last >= STUCK and not any(u >= last for u in ups.get((kind, who), [])):
                peer = _peer_dev(who)
                sid = f"S-stuck-{d['name']}-{kind}-{who}"
                found[sid] = {"host": d["name"], "kind": "끊긴 채", "devs": sorted({d["name"], peer} - {""}),
                              "name": f"[감지] {kind} 이웃 끊긴 채: {who}{' (' + peer + ')' if peer else ''} — "
                                      f"{time.strftime('%H:%M:%S', time.localtime(last))} 끊긴 뒤 다시 안 맺어짐",
                              "clock": int(last), "detail": [time.strftime("%H:%M:%S", time.localtime(x)) for x in sorted(ts)]}
        for (src, why), evs in negs.items():
            n = sum(c for _, c in evs)
            if n >= NEG_N:
                peer = _peer_dev(src)
                sid = f"S-neg-{d['name']}-{src}"
                found[sid] = {"host": d["name"], "kind": "OSPF 협상 오류", "devs": sorted({d["name"], peer} - {""}),
                              "name": f"[감지] OSPF 협상 오류 반복: {src}{' (' + peer + ')' if peer else ''} — {why} ({n}번 / 3분)",
                              "clock": int(min(t for t, _ in evs)), "detail": [why]}
    return found


_ipdev = {}


def _peer_dev(ip):
    if not _ipdev or time.time() - _ipdev.get("_at", 0) > 3600:
        _ipdev.clear()
        try:
            for r in json.loads((nl.DATA / "ipmap.json").read_text())["rows"]:
                _ipdev[r["ip"]] = r["device"]
        except (OSError, ValueError, KeyError):
            pass
        _ipdev["_at"] = time.time()
    return _ipdev.get(ip, "")


# ---------------------------------------------------------------- 링크 ping
def links():
    """underlay 링크마다 (보내는 장비, 포트, 받는 장비, 포트, 받는 쪽 IP). 보내는 쪽은 Nexus · Arista 인 끝."""
    ipof = {}
    try:
        for r in json.loads((nl.DATA / "ipmap.json").read_text())["rows"]:
            ipof[(r["device"], r["intf"].lower())] = r["ip"]
    except (OSError, ValueError, KeyError):
        return []
    plat = {d["name"]: d["platform"] for d in nl.devices()}
    out = []
    for l in nl._yaml("topology.yml")["links"]:
        if l.get("kind") != "underlay":
            continue
        a, ap, b, bp = l["a"], l.get("a_port", ""), l["b"], l.get("b_port", "")
        for src, sp, dst, dp in ((b, bp, a, ap), (a, ap, b, bp)):        # 리프 쪽에서 스파인으로 먼저
            ip = ipof.get((dst, dp.lower()))
            if plat.get(src) in ("eos", "nxos") and ip:
                out.append((src, sp, dst, dp, ip))
                break
    return out


LOSS = re.compile(r"([\d.]+)% packet loss")
RTT = re.compile(r"= [\d.]+/([\d.]+)/")


def _ping(lk):
    src, sp, dst, dp, ip = lk
    try:
        out = nl.device_ping(src, ip, count=PROBE_COUNT)
    except Exception as e:
        return lk, None, None, str(e)[:120]
    m, r = LOSS.search(out), RTT.search(out)
    if not m:
        return lk, None, None, out.strip()[:120]
    return lk, float(m.group(1)), float(r.group(1)) if r else None, ""


def probe():
    now = time.time()
    found = {}
    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(_ping, links()))
    for lk, loss, rtt, err in res:
        src, sp, dst, dp, ip = lk
        key = f"{src} {sp}"
        h = state["probe"].setdefault(key, {"link": f"{src} {sp} ↔ {dst} {dp}", "to": ip, "hist": [], "base": []})
        h["hist"] = (h["hist"] + [{"t": int(now), "loss": loss, "rtt": rtt, "err": err}])[-3:]
        if loss is not None and loss < LOSS_PCT and rtt is not None:
            if not _slow(h, rtt):
                h["base"] = (h["base"] + [rtt])[-30:]
        bad = [x for x in h["hist"] if _bad(h, x)]
        if len(bad) >= 2:
            worst_loss = max(x["loss"] or 0 for x in bad)
            rtts = [x["rtt"] for x in bad if x["rtt"] is not None]
            base = statistics.median(h["base"]) if h["base"] else None
            sid = f"S-probe-{src}-{sp}"
            found[sid] = {"host": src, "kind": "링크 손실 · 지연", "devs": sorted({src, dst}),
                          "name": f"[감지] 링크 손실 · 지연: {src} {sp} ↔ {dst} {dp} — 손실 최대 {worst_loss:g}%"
                                  + (f", 지연 {max(rtts):.0f}ms (평소 {base:.1f}ms)" if rtts and base else "")
                                  + f" (ping {PROBE_COUNT}개 · 최근 3번 중 {len(bad)}번)",
                          "clock": bad[0]["t"], "detail": h["hist"]}
    state["probe_at"] = int(now)
    return found


def _slow(h, rtt):
    if len(h["base"]) < 5:
        return rtt > 30
    b = statistics.median(h["base"])
    return rtt > max(15.0, b * 3 + 5)


def _bad(h, x):
    if x["loss"] is None:
        return False                     # 장비가 답을 안 함 (ping 명령 실패) — 장비 응답 없음은 Zabbix 가 잡음
    return x["loss"] >= LOSS_PCT or (x["rtt"] is not None and _slow(h, x["rtt"]))


# ---------------------------------------------------------------- 묶기 쪽에 내놓는 모양
def _merge(found, kinds):
    with lock:
        act = state["active"]
        for sid in [s for s, v in act.items() if v["kind"] in kinds and s not in found]:
            del act[sid]
        for sid, v in found.items():
            old = act.get(sid)
            v["evidence_at"] = v["clock"]                          # 첫 근거(로그 · ping) 시각
            v["clock"] = old["clock"] if old else int(time.time())   # 경보 시각 = 감지기가 울린 때 (Zabbix 장애 시각과 같은 뜻)
            v["eventid"] = old["eventid"] if old else f"{sid}@{v['clock']}"   # 울릴 때마다 새 사건 id (같은 자리가 다시 울려도 새 경보)
            act[sid] = v
        _save()


def _save():
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"at": int(time.time()), "active": state["active"], "probe": state["probe"],
                               "probe_at": state["probe_at"], "log_at": state["log_at"]}, ensure_ascii=False, indent=1))
    tmp.replace(FILE)


def problems():
    """Zabbix 장애와 같은 모양 (incidents.poll 에 함께 넣음)."""
    with lock:
        return [{"eventid": v.get("eventid", sid), "host": v["host"], "name": v["name"][:200], "severity": "Average", "sev": 3,
                 "clock": v["clock"], "since": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v["clock"])),
                 "devs": v["devs"], "source": "lab6"} for sid, v in state["active"].items()]


def summary():
    with lock:
        return {"active": list(state["active"].values()), "probe_at": state["probe_at"], "log_at": state["log_at"],
                "links": len(state["probe"]),
                "probe": [{"link": h["link"], "last": h["hist"][-1] if h["hist"] else None,
                           "base_ms": round(statistics.median(h["base"]), 1) if h["base"] else None} for h in state["probe"].values()]}


def loop(log):
    try:
        old = json.loads(FILE.read_text())
        state["probe"] = old.get("probe", {})            # 평소 지연 기준은 재시작해도 이어 씀
    except (OSError, ValueError):
        pass
    last_probe = 0
    while True:
        try:
            _merge(scan_logs(), ("깜빡임", "OSPF 협상 오류", "끊긴 채"))
            state["log_at"] = int(time.time())
        except Exception as e:
            log("감지(로그) 오류", e)
        try:
            import gnmi_watch
            _merge(gnmi_watch.evaluate(), ("트래픽 급증", "폐기 · 에러 증가"))
        except Exception as e:
            log("감지(gNMI) 오류", e)
        if time.time() - last_probe >= PROBE_EVERY:
            last_probe = time.time()
            try:
                _merge(probe(), ("링크 손실 · 지연",))
            except Exception as e:
                log("감지(ping) 오류", e)
        time.sleep(30)

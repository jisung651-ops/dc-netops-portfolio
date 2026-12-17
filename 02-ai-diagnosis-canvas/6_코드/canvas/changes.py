"""사건 앞뒤의 '최근 변경' 모으기 (12/13).

실제 장애는 사람이 바꾼 설정에서 많이 생긴다. 사건이 열린 시각 전 30분 ~ 뒤 2분 사이에
관련 장비에 무슨 변경이 있었는지 세 곳에서 모은다 (읽기만):
  1) 장비 로그 (/var/log/remote): Arista %SYS-5-CONFIG_I, Nexus %VSHD-5-VSHD_SYSLOG_CONFIG_I — 누가 · 어디서
  2) 캔버스 변경 기록 (runs/audit.jsonl): 승인된 정해진 장비 조치 · MFO 조치
  3) MFO 작업 이력 (/api/history): 설정을 바꾸는 플레이북 (백업 · 읽기 제외)
기록이 없다고 사람 작업이 아니라는 증거는 아니다 (로그 누락 · 다른 경로). 진단 근거 중 하나로만 쓴다.
"""
import difflib
import gzip
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "netmcp"))
import netlib as nl  # noqa: E402

LOGDIR = Path("/var/log/remote")
AUDIT = nl.BASE / "runs" / "audit.jsonl"
CFG = re.compile(r"%SYS-5-CONFIG_I: Configured from (\S+) by (\S+) on (.+)$|%VSHD-5-VSHD_SYSLOG_CONFIG_I: Configured from (\S+) by (\S+) on (.+)$")
READ_ONLY = ("04_backup", "backup", "read", "00_read", "drift")


def _ts(s):
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def _log_lines(dev):
    ip = next((h.get("mgmt_ip") for h in nl.inventory() if h.get("name") == dev), None)
    for name in [dev] + ([ip] if ip else []):
        for f in (LOGDIR / f"{name}.log.1.gz", LOGDIR / f"{name}.log.1", LOGDIR / f"{name}.log"):
            if not f.exists():
                continue
            try:
                op = gzip.open if f.suffix == ".gz" else open
                with op(f, "rt", errors="replace") as fh:
                    yield from fh
            except OSError:
                continue


def _from_logs(devs, a, b):
    out = []
    for d in devs:
        last = None
        for line in _log_lines(d):
            if "CONFIG_I" not in line:
                continue
            t = _ts(line.split(" ", 1)[0])
            if t is None or not a <= t <= b:
                continue
            m = CFG.search(line.rstrip())
            g = [x for x in (m.groups() if m else []) if x]
            key = (d, int(t))
            if key == last:
                continue
            last = key
            who = f"{g[1]} ({g[0]}, {g[2]})" if len(g) == 3 else "?"
            out.append({"t": t, "src": "장비 로그", "device": d, "what": f"설정 변경 — {who}"})
    return out


def _from_audit(devs, a, b):
    out = []
    try:
        lines = AUDIT.read_text().splitlines()[-300:]
    except OSError:
        return out
    for l in lines:
        try:
            r = json.loads(l)
            t = time.mktime(time.strptime(r["at"], "%Y-%m-%d %H:%M:%S"))
        except (ValueError, KeyError):
            continue
        dev = r.get("device") or ""
        if a <= t <= b and (not dev or dev in devs):
            out.append({"t": t, "src": "캔버스 조치", "device": dev or "-",
                        "what": f"{r.get('title') or r.get('action')} — {r.get('user')} · {r.get('result', '')} · 사유: {(r.get('reason') or '')[:80]}"})
    return out


def _from_mfo(devs, a, b):
    out = []
    try:
        rows = nl.mfo().get("/api/history").get("rows", [])
    except Exception:
        return out
    for r in rows:
        if any(k in (r.get("playbook") or "") for k in READ_ONLY):
            continue
        try:
            t = time.mktime(time.strptime(r["time"], "%Y-%m-%d %H:%M:%S"))
        except (ValueError, KeyError):
            continue
        hit = [d for d in (r.get("changed") or "").split(",") if d in devs]
        if a <= t <= b and hit:
            out.append({"t": t, "src": "MFO", "device": ",".join(hit),
                        "what": f"{r.get('playbook')} {r.get('mode')} — {r.get('operator')} · 사유: {r.get('reason') or '-'}"})
    return out


def recent(devs, t0, before=1800, after=120):
    devs = set(devs)
    a, b = t0 - before, t0 + after
    items = _from_logs(devs, a, b) + _from_audit(devs, a, b) + _from_mfo(devs, a, b)
    items.sort(key=lambda x: x["t"])
    for x in items:
        x["at"] = time.strftime("%H:%M:%S", time.localtime(x["t"]))
        x["before_s"] = round(t0 - x["t"])
    return items


BACKUPS = "/srv/mfo/backups.git"               # MFO 가 1시간마다 쌓는 설정 백업 (사이트별 브랜치 site-A · site-B, 바뀐 때만 커밋)


def _git(*a):
    p = subprocess.run(["git", "-C", BACKUPS, *a], capture_output=True, text=True, timeout=20)
    return p.stdout if p.returncode == 0 else ""


def vs_backup(dev, before_t):
    """변경 직전 백업과 지금 running-config 비교 → {"backup": 시각, "lines": diff 줄}. 백업이 없으면 None."""
    import devwrite
    site = dev.split("-", 1)[0]
    if site not in ("A", "B"):
        return None
    commit = None
    for l in _git("log", f"site-{site}", "--format=%H %ct", "--", f"{dev}.cfg").splitlines():
        h, ct = l.split()
        if int(ct) <= before_t:
            commit = (h, int(ct))
            break
    if not commit:
        return None
    bk = [l.rstrip() for l in _git("show", f"{commit[0]}:{dev}.cfg").splitlines() if not devwrite.CFG_NOISE.match(l)]
    cur = devwrite.runcfg(nl.find_device(dev), devwrite._auth())
    diff = [l for l in difflib.unified_diff(bk, cur, "변경 전 백업", "지금", n=1, lineterm="") if not l.startswith(("---", "+++"))]
    diff = [("**** (비밀 줄 가림)" if nl.SECRET_LINE.search(l) else l) for l in diff]
    return {"backup": time.strftime("%m-%d %H:%M", time.localtime(commit[1])), "lines": diff[:30] + ([f"... ({len(diff) - 30}줄 더)"] if len(diff) > 30 else [])}


def compare(items, limit_devs=4):
    """최근 변경이 있었던 장비마다 '변경 전 백업 ↔ 지금' 비교. 지금도 남아 있는 변경만 diff 로 보인다."""
    first = {}
    for x in items:
        if x["src"] == "장비 로그" or x["src"] == "캔버스 조치":
            for d in x["device"].split(","):
                first[d] = min(first.get(d, x["t"]), x["t"])
    out = {}
    for d, t in sorted(first.items(), key=lambda kv: kv[1])[:limit_devs]:
        try:
            r = vs_backup(d, t - 1)
        except Exception as e:
            r = {"backup": "?", "lines": [f"(못 읽음: {str(e)[:80]})"]}
        if r:
            out[d] = r
    return out


def for_prompt(items, cmp=None):
    text = _for_prompt(items)
    for d, r in (cmp or {}).items():
        if not r["lines"]:
            text += f"\n{d}: 변경 전 백업({r['backup']})과 지금 설정이 똑같다 → 위 변경은 지금 장비에 남아 있지 않다 (원인 후보에서 빼도 됨)."
        else:
            text += (f"\n{d}: 변경 전 백업({r['backup']}) → 지금, 설정 차이 (캔버스 서버가 읽음, - 는 빠진 줄 · + 는 생긴 줄):\n"
                     + "\n".join("  " + l for l in r["lines"]))
    return text


def _for_prompt(items):
    if not items:
        return ("최근 변경 (사건 30분 전 ~ 2분 뒤, 장비 로그 · 캔버스 조치 · MFO): 기록 없음. "
                "사람 작업이 아닐 가능성(물리 · 외부 요인 · 장비 문제)도 따져라. 다만 기록이 없다는 것만으로 단정하지 말 것.")
    rows = [f"- {x['at']} ({x['before_s'] // 60}분 {x['before_s'] % 60}초 전) [{x['src']}] {x['device']}: {x['what']}"
            if x["before_s"] >= 0 else f"- {x['at']} (사건 뒤) [{x['src']}] {x['device']}: {x['what']}" for x in items[-12:]]
    return ("최근 변경 (사건 30분 전 ~ 2분 뒤, 장비 로그 · 캔버스 조치 · MFO) — 원인 후보로 먼저 확인하되, "
            "변경이 있었다고 그것이 원인이라고 단정하지 말 것. 무엇을 바꿨는지는 장비 설정 · 로그로 확인:\n" + "\n".join(rows))

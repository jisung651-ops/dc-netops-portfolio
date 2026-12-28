"""작업 큐: 긴 일(노드 만들기 · 패브릭 짓기 · 교체)을 스레드로 돌리고 로그를 모은다. 화면은 /api/jobs/<id> 로 따라간다.

작업 기록은 enable_store() 를 부르면 디스크(<플랫폼>/jobs/<id>.json)에도 남는다: 시작 · 30초마다 · 끝날 때.
포털이 다시 시작되거나 업그레이드돼도 목록 · 로그가 이어지고, 돌던 중에 끊긴 작업은 '중단됨(실패)'으로 보인다.
"""
import json
import threading
import time
import traceback
import uuid
from pathlib import Path

JOBS = {}
LOCK = threading.Lock()
KEEP = 300                  # 디스크에 남길 작업 수
STORE = {"dir": None}


class Saved:
    """디스크에서 읽은 지난 작업 (Job 과 같은 view 를 낸다)"""
    def __init__(self, d):
        self.d = d
        self.id, self.kind, self.target, self.state = d["id"], d["kind"], d["target"], d["state"]
        self.started, self.ended, self.result, self.log = d["started"], d.get("ended"), d.get("result"), d.get("log") or []

    def view(self, full=False):
        return {**{k: self.d.get(k) for k in ("id", "kind", "target", "started", "ended")}, "state": self.state,
                "result": self.result, "log": self.log if full else self.log[-1:]}


def enable_store(path):
    """작업 기록을 디스크에. 지난 기록을 읽어 JOBS 에 넣고, 끝나지 못한 작업은 중단됨으로 고친다"""
    d = Path(path)
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    STORE["dir"] = d
    files = sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime)
    for p in files[:-KEEP]:
        p.unlink(missing_ok=True)
    for p in files[-KEEP:]:
        try:
            x = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if x.get("state") == "running":
            x["state"], x["ended"] = "failed", x.get("ended") or p.stat().st_mtime
            x["log"] = (x.get("log") or []) + [f"{time.strftime('%H:%M:%S')}  포털이 다시 시작되어 중단됨"]
            x["result"] = {"ok": False, "error": "포털이 다시 시작되어 중단됨"}
            p.write_text(json.dumps(x, ensure_ascii=False))
        with LOCK:
            JOBS.setdefault(x["id"], Saved(x))


def _save(j):
    d = STORE["dir"]
    if not d:
        return
    try:
        tmp = d / f".{j.id}.tmp"
        tmp.write_text(json.dumps(j.view(full=True), ensure_ascii=False, default=str))
        tmp.replace(d / f"{j.id}.json")
    except (OSError, TypeError, ValueError):
        pass


class Job:
    def __init__(self, kind, target):
        self.id = uuid.uuid4().hex[:10]
        self.kind, self.target = kind, target
        self.state, self.log, self.result = "running", [], None
        self.started, self.ended = time.time(), None

    def say(self, line):
        self.log.append(f"{time.strftime('%H:%M:%S')}  {line}")

    def view(self, full=False):
        d = {"id": self.id, "kind": self.kind, "target": self.target, "state": self.state,
             "started": self.started, "ended": self.ended, "result": self.result}
        d["log"] = self.log if full else self.log[-1:]
        return d


MULTI = ("fabric.orch.", "fabric.multisite.")      # 여러 패브릭을 차례로 만지는 작업


def fabric_busy(name=None):
    """name 없이: 패브릭 작업이 하나라도 도는지 (업그레이드 · 복원 · 여러 패브릭 작업 전에).
    name 이 있으면: 그 패브릭을 만지는 작업이 도는지 — 다른 패브릭 작업은 동시에 돌 수 있다.
    PNETLab 은 계정 세션이 하나라, PNET 을 실제로 쓰는 순간만 deploy.PNET_LOCK 으로 한 줄로 세운다"""
    run = [j for j in list(JOBS.values()) if j.kind.startswith("fabric.") and j.state == "running"]
    if name is None:
        return bool(run)
    return any(j.target == name or j.kind.startswith(MULTI) for j in run)


def busy_targets():
    """도는 패브릭 작업의 대상 · 여러 패브릭 작업이 있는지 (화면이 패브릭마다 단추를 끄는 데 씀)"""
    run = [j for j in list(JOBS.values()) if j.kind.startswith("fabric.") and j.state == "running"]
    return sorted({j.target for j in run}), any(j.kind.startswith(MULTI) for j in run)


def run_job(kind, target, fn):
    j = Job(kind, target)
    with LOCK:
        JOBS[j.id] = j

    _save(j)
    stop = threading.Event()

    def tick():                         # 도는 동안에도 로그를 남겨, 갑자기 꺼져도 어디까지 했는지 보이게
        while not stop.wait(30):
            _save(j)

    def work():
        threading.Thread(target=tick, daemon=True).start()
        try:
            j.result = fn(j)
            j.state = "done" if (j.result or {}).get("ok", True) else "failed"
        except Exception as e:  # 화면에 원인을 보여 준다
            j.say(f"오류: {e}")
            j.result = {"ok": False, "error": str(e), "trace": traceback.format_exc()[-800:]}
            j.state = "failed"
        j.ended = time.time()
        j.say({"done": "끝", "failed": "실패"}[j.state])
        stop.set()
        _save(j)
        if j.state == "failed":
            try:
                from . import system
                if system.notify_get(masked=False).get("jobs", True):
                    err = (j.result or {}).get("error") or "\n".join(str(x) for x in j.log[-5:])
                    system.notify(f"작업 실패 {kind} {target}", str(err)[:1500], "warning")
            except Exception:
                pass

    threading.Thread(target=work, daemon=True).start()
    return j

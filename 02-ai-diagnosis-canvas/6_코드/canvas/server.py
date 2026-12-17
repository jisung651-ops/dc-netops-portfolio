#!/usr/bin/env python3
"""AI 진단 캔버스 웹 서버 (CENTRAL 10.99.34.111:8090, 표준 라이브러리 HTTP + SSE)

하는 일
  - Zabbix 장애 목록 → [진단] 버튼, 또는 증상 직접 입력 → claude -p 실행 (구독 토큰, 도구 = netmcp 뿐)
  - claude 의 stream-json 을 한 줄씩 읽어 화면 이벤트로 바꿈 (카드 · 도구 호출 · 답) → SSE 로 실시간 전달
  - 같은 진단에 이어서 대화 (--resume 세션) — 추가 질문 · 지시
  - (C안) 에이전트의 조치안 → 사람이 [장비 미리보기] · [승인·적용] → MFO 콘솔 API 실행 → 끝나면 에이전트가 검증
  - 진단마다 토큰 · 한도 사용률(5시간 · 7일) 기록 → 사용량 표
  - 자동 진단 (기본 꺼짐): 새 사건 중 심각도 기준 이상만, 하루 상한
  - (12/13) 경보 묶기 → 사건(티켓) 단위 진단, 데이터 품질 점검, 정해진 장비 조치(승인 · 사전/사후 확인), 변경 기록
  - 기록 = runs/<id>/events.jsonl → 12/23 이후 화면에서 재생
"""
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "netmcp"))
import netlib as nl  # noqa: E402  (비밀 env 도 여기서 읽힘)
import yaml  # noqa: E402
import devwrite  # noqa: E402  (정해진 장비 조치 · 변경 기록, 12/13)
import health  # noqa: E402    (데이터 품질 점검, 12/13)
import incidents as INC  # noqa: E402  (경보 묶기 · 사건, 12/13)
import changes  # noqa: E402  (사건 앞뒤 최근 변경, 12/13)
import revert  # noqa: E402  (정해진 조치 3: 변경 전 백업대로 인터페이스 설정 되돌리기, 12/13)
import kb  # noqa: E402  (비슷한 지난 사건, 12/13)
import signals  # noqa: E402
import gnmi_watch  # noqa: E402  (gNMI 스트리밍 텔레메트리, 12/13)  (규칙 밖 감지: 깜빡임 · 협상 오류 · 링크 손실/지연, 12/13)

nl._load_env(Path.home() / ".config/agentops/canvas.env")
H = nl.BASE
RUNS = H / "runs"
STATIC = HERE / "static"
LISTEN = os.environ.get("CANVAS_LISTEN", "10.99.34.111")
PORT = int(os.environ.get("CANVAS_PORT", "8090"))
CLAUDE = os.path.expanduser("~/.local/bin/claude")
DAILY_CAP = int(os.environ.get("CANVAS_DAILY_CAP", "40"))      # 하루 claude 실행 상한 (진단 + 질문 + 검증)
TURN_TIMEOUT = 900
SESSION_H = 12
MODELS = {"": "기본", "claude-sonnet-5-5": "Sonnet", "claude-opus-5-5": "Opus", "claude-haiku-5-5": "Haiku"}

SESS_FILE = Path.home() / ".config/agentops/canvas_sessions.json"   # 재시작해도 로그인 유지
try:
    sessions: dict = {k: v for k, v in json.loads(SESS_FILE.read_text()).items() if v["exp"] > time.time()}
except (OSError, ValueError):
    sessions = {}


def save_sessions():
    tmp = SESS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(sessions))
    os.chmod(tmp, 0o600)
    os.replace(tmp, SESS_FILE)
cond = threading.Condition()
runs: dict = {}                    # id → run (메모리 캐시)
busy = {"run": None, "proc": None}
busy_lock = threading.Lock()
AUTO_FILE = RUNS / "auto.json"


def now(fmt="%Y-%m-%d %H:%M:%S"):
    return time.strftime(fmt)


def log(*a):
    print(now(), *a, flush=True)


# =====================================================================
# 진단 기록 (runs/<id>/meta.json + events.jsonl)
# =====================================================================
def rdir(rid):
    return RUNS / rid


def save_meta(run):
    m = {k: v for k, v in run.items() if k != "events"}
    tmp = rdir(run["id"]) / "meta.json.tmp"
    tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1))
    os.replace(tmp, rdir(run["id"]) / "meta.json")


def load_run(rid):
    if rid in runs:
        return runs[rid]
    if not re.fullmatch(r"\d{8}-\d{6}", rid or "") or not (rdir(rid) / "meta.json").exists():
        return None
    run = json.loads((rdir(rid) / "meta.json").read_text())
    ev = rdir(rid) / "events.jsonl"
    run["events"] = [json.loads(l) for l in ev.read_text().splitlines()] if ev.exists() else []
    if run.get("state") == "running":         # 서버가 도중에 꺼졌던 기록
        run["state"] = "stopped"
    runs[rid] = run
    return run


def all_runs():
    out = []
    for p in sorted(RUNS.glob("*/meta.json"), reverse=True):
        r = load_run(p.parent.name)
        if r:
            out.append(r)
    return out


def emit(run, ev):
    with cond:
        ev = dict(ev, t=round(time.time(), 2), n=len(run["events"]))
        run["events"].append(ev)
        with open(rdir(run["id"]) / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        cond.notify_all()


def new_run(title, prompt_info, user, model="", eventid="", auto=False):
    rid = now("%Y%m%d-%H%M%S")
    while rdir(rid).exists():
        time.sleep(1)
        rid = now("%Y%m%d-%H%M%S")
    rdir(rid).mkdir(parents=True)
    run = {"id": rid, "title": title[:120], "created": now(), "user": user, "model": model, "eventid": eventid,
           "auto": auto, "state": "idle", "session_id": None, "turns": [], "proposals": {}, "info": prompt_info,
           "events": []}
    runs[rid] = run
    save_meta(run)
    return run


# =====================================================================
# claude 한 번 실행 (진단 · 추가 질문 · 검증)
# =====================================================================
def today_turns():
    d = now("%Y-%m-%d")
    return sum(1 for r in all_runs() for t in r["turns"] if t["started"].startswith(d))


def can_start():
    if busy["run"]:
        raise ValueError(f"다른 진단이 실행 중입니다: {busy['run']}")
    if today_turns() >= DAILY_CAP:
        raise ValueError(f"오늘 실행 상한 {DAILY_CAP}번에 닿았습니다")


def start_turn(run, prompt, kind, user, shown=None):
    """다른 실행이 없을 때만 시작 (구독 한도 보호 — 한 번에 하나)"""
    with busy_lock:
        can_start()
        busy["run"] = run["id"]
    run["state"] = "running"
    save_meta(run)
    threading.Thread(target=claude_turn, args=(run, prompt, kind, user, shown), daemon=True).start()


def tool_text(c):
    if isinstance(c, list):
        c = "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
    try:
        j = json.loads(c)
        if isinstance(j, dict) and "result" in j:
            c = j["result"]
    except (ValueError, TypeError):
        pass
    return c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)


def card_event(inp):
    ev = {"type": "card", **{k: inp.get(k) for k in ("kind", "title", "body", "status", "devices", "links")}}
    if inp.get("kind") == "chart" and inp.get("itemid"):     # 그래프 값은 지금 받아 기록에 넣음 (재생 때도 보이게)
        try:
            ev["item"] = nl.zabbix_item_name(str(inp["itemid"]))
            hist = nl.zabbix_history(str(inp["itemid"]), float(inp.get("hours") or 2), limit=300)
            ev["series"] = [[h["at"], h["value"]] for h in reversed(hist)]
        except Exception as e:
            ev["series_error"] = str(e)
    return ev


def claude_turn(run, prompt, kind, user, shown):
    turn = {"kind": kind, "started": now(), "user": user, "tools": 0}
    run["turns"].append(turn)
    emit(run, {"type": "user_msg", "kind": kind, "user": user, "text": shown or prompt,
               # AI 에 실제로 보낸 전체 입력 (최근 변경 · 백업 비교 · 데이터 품질 경고 등) — 채점관이 근거를 맞춰 보려고 (12/13)
               **({"prompt": prompt} if shown and shown != prompt else {})})
    args = [CLAUDE, "-p", prompt, "--system-prompt", (H / "agent/system_prompt.md").read_text(),
            "--tools", "", "--mcp-config", str(H / "agent/mcp.json"), "--strict-mcp-config",
            "--allowedTools", "mcp__netmcp", "--output-format", "stream-json", "--verbose"]
    if run.get("session_id"):
        args += ["--resume", run["session_id"]]
    if run.get("model"):
        args += ["--model", run["model"]]
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    for l in (Path.home() / ".config/agentops/claude.env").read_text().splitlines():   # 계정 바꿔도 재시작 없이
        if l.startswith("CLAUDE_CODE_OAUTH_TOKEN="):
            env["CLAUDE_CODE_OAUTH_TOKEN"] = l.split("=", 1)[1].strip()
    env.update(NETMCP_RUN_LOG=str(rdir(run["id"]) / "tools.jsonl"), AGENTOPS_HOME=str(H))
    names, got_result = {}, False
    try:
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(H), env=env,
                             start_new_session=True)
        busy["proc"] = p
        timer = threading.Timer(TURN_TIMEOUT, lambda: os.killpg(p.pid, signal.SIGTERM))
        timer.start()
        for line in p.stdout:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            ty = d.get("type")
            if ty == "system" and d.get("subtype") == "init":
                run["session_id"] = d.get("session_id") or run.get("session_id")
                turn["model"] = d.get("model")
            elif ty == "assistant":
                for b in d["message"].get("content", []):
                    if b.get("type") == "text" and b["text"].strip():
                        emit(run, {"type": "text", "text": b["text"]})
                    elif b.get("type") == "tool_use":
                        name = b["name"].replace("mcp__netmcp__", "")
                        names[b["id"]] = name
                        turn["tools"] += 1
                        emit(run, {"type": "tool", "id": b["id"], "name": name, "input": b.get("input", {})})
                        if name == "canvas_card":
                            emit(run, card_event(b.get("input", {})))
            elif ty == "user":
                c = d.get("message", {}).get("content")
                for b in c if isinstance(c, list) else []:
                    if b.get("type") != "tool_result":
                        continue
                    text = tool_text(b.get("content"))
                    name = names.get(b.get("tool_use_id"), "")
                    emit(run, {"type": "tool_result", "id": b.get("tool_use_id"), "name": name,
                               "text": text[:4000], "is_error": bool(b.get("is_error")) or text.startswith("[도구 오류]")})
                    if name == "propose_action" and not text.startswith("[도구 오류]"):
                        add_proposal(run, b.get("tool_use_id"), text)
            elif ty == "rate_limit_event":
                w = (d.get("rate_limit_info") or {}).get("unifiedWindows") or {}
                turn["limits"] = {k: v.get("utilization") for k, v in w.items()}
                turn.setdefault("limits_start", turn["limits"])     # 첫 값 ≈ 시작 시점 → 실행 한 번에 쓴 % 를 봄
            elif ty == "result":
                got_result = True
                run["session_id"] = d.get("session_id") or run.get("session_id")
                u = d.get("usage") or {}
                turn.update(duration_ms=d.get("duration_ms"), num_turns=d.get("num_turns"), cost=d.get("total_cost_usd"),
                            usage={k: u.get(k) for k in ("input_tokens", "cache_creation_input_tokens",
                                                         "cache_read_input_tokens", "output_tokens")},
                            is_error=d.get("is_error"))
                emit(run, {"type": "result", "text": d.get("result") or "", "is_error": d.get("is_error"),
                           "turn": {k: turn.get(k) for k in ("duration_ms", "num_turns", "usage", "limits", "limits_start", "tools", "model", "cost")}})
        p.wait()
        timer.cancel()
        if not got_result:
            err = p.stderr.read()[-1500:]
            emit(run, {"type": "error", "text": f"claude 가 결과 없이 끝남 (코드 {p.returncode}) {err}"})
            turn["is_error"] = True
    except Exception as e:
        emit(run, {"type": "error", "text": f"실행 오류: {e}"})
        turn["is_error"] = True
    finally:
        turn["finished"] = now()
        run["state"] = "error" if turn.get("is_error") else "done"
        save_meta(run)
        busy.update(run=None, proc=None)
        with cond:
            cond.notify_all()
        log("턴 끝", run["id"], kind, turn.get("usage"), turn.get("limits"))
        if run.get("eventid") and not turn.get("is_error"):
            threading.Thread(target=zbx_note, args=(run, kind), daemon=True).start()


# =====================================================================
# Zabbix 장애에 AI 결론 메모 남기기 (12/11). 에이전트 도구(netmcp)는 Zabbix 조회만 — 쓰기는 이 서버만, 메모(action 4)만.
# 확인(ack)·닫기는 사람 몫이라 하지 않는다.
# =====================================================================
ZBX_NOTE = os.environ.get("CANVAS_ZBX_NOTE", "1") == "1"


def zbx_msg(eventids, msg):
    eventids = [e for e in eventids if str(e).isdigit()]     # lab6 감지 신호(S-…)는 Zabbix 에 없는 사건
    if not eventids:
        return
    z = nl.zbx().login()
    r = nl.requests.post(z.url, json={"jsonrpc": "2.0", "method": "event.acknowledge", "id": 1,
                                      "params": {"eventids": eventids, "action": 4, "message": msg[:2000]}},
                         headers={"Content-Type": "application/json-rpc", "Authorization": f"Bearer {z.token}"}, timeout=20).json()
    if "error" in r:
        raise RuntimeError(r["error"])


def zbx_note(run, kind):
    if not ZBX_NOTE:
        return
    try:
        evs = load_run(run["id"])["events"]
        summ = next((e for e in reversed(evs) if e["type"] == "card" and e.get("kind") == "summary"), None)
        res = next((e for e in reversed(evs) if e["type"] == "result"), None)
        head = (res or {}).get("text", "").strip().split("\n")[0].replace("**", "")
        what = {"diagnose": "진단", "ask": "이어서 질문", "verify": "조치 뒤 검증"}.get(kind, kind)
        msg = (f"[AI 캔버스 {what}] " + (f"{summ.get('status')} — {summ.get('title')}. " if summ else "")
               + head)[:1500] + f" (http://{LISTEN}:{PORT}/#run={run['id']})"
        if run.get("incident"):
            msg = f"[{run['incident']}] " + msg
        zbx_msg([run["eventid"]], msg)
        log("Zabbix 메모", run["eventid"], "ok")
    except Exception as e:
        log("Zabbix 메모 실패", run.get("eventid"), e)


# =====================================================================
# 조치안 (C안) — 승인 뒤에만 MFO 실행
# =====================================================================
def add_proposal(run, pid, text):
    try:
        j = json.loads(text)
    except ValueError:
        return
    pr = dict(j["proposal"], id=pid, plan=j.get("plan", {}), state="proposed", log=[], created=now())
    if pr["action"] == "config_revert":                  # 명령은 서버가 쓰기 계정으로 변경 전 백업과 비교해 채운다
        try:
            pr["plan"] = dict(revert.plan(pr["device"], pr["interface"]), what=nl.TRUSTED["config_revert"])
            pr["log"].append(f"{now('%H:%M:%S')} 변경 전 백업({pr['plan']['backup']['at']})과 비교해 되돌릴 명령을 붙임")
        except Exception as e:
            pr["state"] = "invalid"
            pr["log"].append(f"{now('%H:%M:%S')} 해당 없음: {e}")
    run["proposals"][pid] = pr
    save_meta(run)
    emit(run, {"type": "action", "proposal": pr})


def act_update(run, pr, state, msg, **more):
    pr["state"] = state
    pr["log"].append(f"{now('%H:%M:%S')} {msg}")
    pr.update(more)
    save_meta(run)
    emit(run, {"type": "action_update", "id": pr["id"], "state": state, "msg": msg, **more})


def job_summary(job):
    out = []
    for st in job.get("steps", []):
        for s, v in (st.get("site") or {}).items():
            cmds = v.get("commands") or []
            if isinstance(cmds, dict):                 # 장비별 명령 {장비: [줄]} → 명령 있는 장비만 "장비: 줄 · 줄"
                n = "; ".join(f"{d}: {' · '.join(c)}" for d, c in cmds.items() if c)
            else:
                n = f"{len(cmds)}줄" if isinstance(cmds, list) and cmds else cmds
            ch = v.get("changed")
            if isinstance(ch, list):
                ch = f"{len(ch)}대" + (f" ({', '.join(ch)})" if len(ch) <= 4 else "")
            label = "읽은 장비" if st["playbook"].startswith("04") else "바뀐 장비"
            out.append(f"{st['playbook']} 사이트 {s}: {v.get('state')}"
                       + (f", {label} {ch}" if ch not in (None, "", "0대") else "")
                       + (f", 명령 {n}" if n else "") + (f", 오류 {v.get('error')}" if v.get("error") else ""))
    h = job.get("health") or {}
    if h.get("summary") or h.get("state"):
        out.append(f"배포 전후 상태 비교: {h.get('state')} {h.get('summary') or ''}".strip())
    if "drift" in job:
        out.append(f"점검 다시 계산: 어긋남 {job['drift']}건")
    return out


def wait_job(jid):
    t0 = time.time()
    while time.time() - t0 < 1800:
        time.sleep(4)
        j = nl.mfo().get("/api/job", id=jid).get("job")
        if j and j.get("state") != "running":
            return j
    raise RuntimeError("MFO 작업이 30분 안에 안 끝남")


def run_trusted(run, pr, user, note):
    """정해진 장비 조치 (if_enable · bgp_neighbor_enable) — 승인 뒤 실행 · 사후 확인 · 기록 → 에이전트 검증"""
    try:
        act_update(run, pr, "applying", f"{user} 승인 → 실행 직전 확인부터")
        ok, lines = devwrite.execute(pr, user, f"{note} (진단 {run['id']}{', ' + run['incident'] if run.get('incident') else ''})",
                                     lambda m: act_update(run, pr, "applying", m))
        act_update(run, pr, "applied" if ok else "apply_failed", "실행 끝 · 사후 확인 " + ("통과" if ok else "실패"), job_lines=lines)
        try:
            start_turn(run, "운영자가 승인한 정해진 조치가 실행됐다.\n조치: " + pr["title"] + "\n실행 결과:\n- " + "\n- ".join(lines)
                       + "\n처음 증상(사건의 모든 경보)을 같은 방법으로 다시 확인하고 verify 카드에 전·후를 표로 남겨라. Zabbix 경보가 풀렸는지도 확인하라.",
                       "verify", "system", shown="정해진 조치 실행 끝 → 검증 요청")
        except ValueError as e:
            act_update(run, pr, pr["state"], f"자동 검증 못 함 ({e}) — 아래 입력창에 '검증해' 라고 보내세요")
    except Exception as e:
        act_update(run, pr, "error", f"중단: {e}")


def run_action(run, pr, op, user, note):
    if pr["action"] in nl.TRUSTED:
        return run_trusted(run, pr, user, note)
    try:
        reason = f"AI 캔버스 승인 ({user}): {pr['title']} — 진단 {run['id']}" + (f" / {note}" if note else "")
        sites = pr.get("sites") or None
        if op == "check":
            act_update(run, pr, "checking", f"{user} 장비 미리보기 요청 (Ansible --check, 장비 변경 없음)")
            body = {"action": "deploy", "check": True}
            if sites:
                body["sites"] = sites
            jid = nl.mfo().post_apply("/api/jobs", body)["id"]
            job = wait_job(jid)
            act_update(run, pr, "checked" if job["state"] == "done" else "check_failed",
                       f"장비 미리보기 {job['state']} (MFO 작업 {jid})", job_lines=job_summary(job))
            return
        act_update(run, pr, "applying", f"{user} 승인 → 적용 시작")
        if pr["action"] == "restore":
            r = nl.mfo().post_apply("/api/restore", {"target": pr["target_commit"], "reason": reason})
            act_update(run, pr, "applying", f"정책 원복 커밋 {r['commit']} (이전 {r['old_commit']}) → 장비 회수·배포")
            body = {"action": "restore", "check": False, "old_commit": r["old_commit"], "reason": reason}
        elif pr["action"] == "read":
            body = {"action": "read"}
        else:
            body = {"action": "deploy", "check": False, "reason": reason}
        if sites and pr["action"] != "read":
            body["sites"] = sites
        jid = nl.mfo().post_apply("/api/jobs", body)["id"]
        act_update(run, pr, "applying", f"MFO 작업 {jid} 실행 중")
        job = wait_job(jid)
        ok = job["state"] == "done"
        lines = job_summary(job)
        act_update(run, pr, "applied" if ok else "apply_failed", f"적용 {job['state']} (MFO 작업 {jid})", job_lines=lines)
        if pr["action"] != "read":
            devwrite.audit({"kind": "MFO", "action": pr["action"], "title": pr["title"], "device": ",".join(pr.get("sites") or ["A", "B"]),
                            "user": user, "reason": reason, "result": job["state"], "lines": lines})
        try:                                  # 에이전트에게 검증 맡김
            start_turn(run, "운영자가 승인한 조치가 실행됐다.\n조치: " + pr["title"] + "\nMFO 작업 결과:\n- "
                       + "\n- ".join(lines) + "\n처음 증상을 같은 방법으로 다시 확인하고 verify 카드에 전·후를 표로 남겨라.",
                       "verify", "system", shown=f"조치 적용 끝 → 검증 요청 (MFO 작업 {jid})")
        except ValueError as e:
            act_update(run, pr, pr["state"], f"자동 검증 못 함 ({e}) — 아래 입력창에 '검증해' 라고 보내세요")
    except Exception as e:
        act_update(run, pr, "error", f"실패: {e}")


# =====================================================================
# 자동 진단 (기본 꺼짐)
# =====================================================================
def auto_cfg():
    try:
        return json.loads(AUTO_FILE.read_text())
    except (OSError, ValueError):
        return {"enabled": False, "min_sev": 4, "daily": 5, "since": 0}


SETTLE = 90          # 사건에 새 경보가 90초 동안 안 붙으면 진단 시작 (줄줄이 뜨는 경보를 기다림)


def incident_loop():
    """20초마다: Zabbix 장애 → 사건 갱신 · Zabbix 에 '사건 묶음' 메모 · 상태 맞추기 · 자동 진단"""
    while True:
        time.sleep(20)
        try:
            added = INC.poll(nl.zabbix_problems(2) + signals.problems())
            if added and ZBX_NOTE:
                threading.Thread(target=note_grouping, args=(added,), daemon=True).start()
            sync_states()
            auto_start()
        except Exception as e:
            log("사건 갱신 오류", e)


def note_grouping(added):
    by = {}
    for iid, e in added:
        by.setdefault(iid, []).append(e)
    for iid, evs in by.items():
        inc = INC.get(iid)
        try:
            zbx_msg(evs, f"[{iid}] 경보 묶음 — 대표: {inc['title']} ({inc['summary']}) http://{LISTEN}:{PORT}/#inc={iid}")
        except Exception as ex:
            log("사건 메모 실패", iid, ex)


def inc_state(inc):
    if inc["state"] in ("해결", "닫힘") or not inc.get("run"):
        return inc["state"]
    r = load_run(inc["run"])
    if not r:
        return inc["state"]
    ps = [p["state"] for p in r["proposals"].values()]
    if r["state"] == "running":
        return "조사 중"
    if any(s in ("starting", "checking", "applying") for s in ps):
        return "조치 중"
    if any(s in ("proposed", "checked", "check_failed") for s in ps):
        return "조치 대기"
    return "조사 끝"


def sync_states():
    for inc in INC.load():
        st = inc_state(inc)
        if st != inc["state"]:
            INC.update(inc["id"], lambda i, st=st: (i.update(state=st), i["log"].append(f"{now('%H:%M:%S')} → {st}")))


def auto_cfg():
    try:
        return json.loads(AUTO_FILE.read_text())
    except (OSError, ValueError):
        return {"enabled": False, "min_sev": 4, "daily": 5, "since": 0}


def auto_start():
    c = auto_cfg()
    if not c.get("enabled") or busy["run"]:
        return
    today = now("%Y-%m-%d")
    if sum(1 for r in all_runs() if r.get("auto") and r["created"].startswith(today)) >= c.get("daily", 5):
        return
    t = time.time()
    for inc in INC.load():
        if inc["state"] != "열림" or inc.get("run") or t - inc.get("t_added", 0) < SETTLE or inc["t0"] < c.get("since", 0):
            continue
        if inc["sev"] < c.get("min_sev", 4):
            continue
        if c.get("only_ml") and not any(q["label"] in ("ML", "감지") for q in inc["problems"].values()):   # 규칙 밖 감지(lab7 ML · lab6 감지)가 올린 사건만
            continue
        start_incident(inc, "auto", auto=True)
        log("자동 진단", inc["id"], inc["title"])
        return


def start_incident(inc, user, model="", auto=False):
    ps = sorted(inc["problems"].values(), key=lambda q: q["clock"])
    lines = [f"- {time.strftime('%H:%M:%S', time.localtime(q['clock']))} [{q['severity']}] {q['host']} \"{q['name']}\" (층: {q['label']}, eventid {q['eventid']})"
             + (" ← 대표 경보" if q["eventid"] == inc["root"] else "") for q in ps]
    warn = health.for_devices(set(inc["devices"]))
    try:
        chg = changes.recent(inc["devices"], inc["t0"])
        cmp = changes.compare(chg)
        INC.update(inc["id"], lambda i: i.update(changes=[{k: x[k] for k in ("at", "src", "device", "what", "before_s")} for x in chg], config_vs_backup=cmp))
        chg_text = changes.for_prompt(chg, cmp) + "\n"
    except Exception as e:
        log("최근 변경 모으기 실패", e)
        chg_text = ""
    kb_text = ""
    if kb.enabled():
        try:
            sim = kb.similar(inc, load_run)
            INC.update(inc["id"], lambda i: i.update(similar=sim))
            kb_text = kb.for_prompt(sim) + "\n" if sim else ""
        except Exception as e:
            log("지난 사건 찾기 실패", e)
    prompt = (f"Zabbix 경보 {len(ps)}건이 사건 {inc['id']} 로 묶였다 (같은 시간대 · 연결된 장비). 시간 순서:\n" + "\n".join(lines)
              + f"\n관련 장비: {', '.join(inc['devices'])}\n"
              + chg_text
              + kb_text
              + ("데이터 품질 경고 (이 장비들의 Zabbix 값 중 믿기 어려운 것 — 근거로 쓰지 말고 장비 출력으로 확인):\n- " + "\n- ".join(warn) + "\n" if warn else "")
              + "사건 전체의 원인을 진단하라. 경보들이 한 원인에서 이어진 것인지, 따로 생긴 것인지도 판단하라.")
    root = inc["problems"][inc["root"]]
    if any(q["label"] == "감지" for q in ps):
        prompt += ("\n[감지] 로 시작하는 경보는 Zabbix 규칙이 아니라 lab6 감지기가 올린 것이다 (장비 로그의 이웃 끊김 횟수 · OSPF 협상 오류 로그 · "
                   "패브릭 링크 양 끝 ping 손실/지연). 감지기 근거를 장비 출력 · 로그 · 직접 ping 으로 다시 확인하라.")
    if any(q["label"] == "ML" for q in ps):
        prompt += ("\nML: 로 시작하는 경보는 작은 이상 감지 모델(lab7)이 올린 것이다. 이유 문구만 주고 틀릴 수도 있으니 "
                   "장비 출력 · Zabbix 수치 · 로그로 실제 이상인지 먼저 확인하라.")
    can_start()
    title = f"[{inc['id']}] {inc['title']}" + (f" 외 {len(ps) - 1}건" if len(ps) > 1 else "")
    run = new_run(title, {"incident": inc["id"], "problems": ps}, user, model, root["eventid"], auto)
    run["incident"] = inc["id"]
    save_meta(run)
    INC.update(inc["id"], lambda i: (i.update(run=run["id"], state="조사 중"), i["log"].append(f"{now('%H:%M:%S')} 진단 시작 ({user}) {run['id']}")))
    start_turn(run, prompt, "diagnose", user, shown=title)
    return run


def health_loop():
    time.sleep(30)
    while True:
        try:
            h = health.refresh()
            log("데이터 품질", h["summary"]["by_kind"])
        except Exception as e:
            log("데이터 품질 오류", e)
        time.sleep(900)


def start_problem(p, user, model="", auto=False):
    title = f"[{p['severity']}] {p['host']} — {p['name']}"
    prompt = (f"Zabbix 장애가 떴다: 심각도 {p['severity']}, 장비 {p['host']}, 내용 \"{p['name']}\", "
              f"시작 {p['since']} (eventid {p['eventid']}). 원인을 진단하라.")
    if p["host"] == "ML-DETECT" and p["name"].startswith("ML:"):
        dev = p["name"].split()[1]
        prompt = (f"작은 이상 감지 모델(lab7: 지표 Isolation Forest · 로그 분류)이 장비 {dev} 에서 '평소와 다르다'고 경보를 올렸다: "
                  f"\"{p['name']}\" (시작 {p['since']}, eventid {p['eventid']}, Zabbix 호스트 ML-DETECT). "
                  f"모델은 이유 문구만 주고 틀릴 수도 있다. {dev} 의 장비 출력 · Zabbix 수치 · 로그로 실제 이상인지 먼저 확인하고, "
                  f"이상이면 원인을, 아니면 왜 모델이 그렇게 봤을지를 진단하라.")
    can_start()
    run = new_run(title, {"problem": p}, user, model, p["eventid"], auto)
    start_turn(run, prompt, "diagnose", user, shown=title)
    return run


# =====================================================================
# 토폴로지 그림 데이터 (lab5 topology.yml 배치 재사용)
# =====================================================================
def topo():
    t = nl._yaml("topology.yml")
    pos = {}
    for k, (x, y) in t["submaps"]["A"].get("positions", {}).items():
        if not k.startswith("MGMT"):
            pos[k] = [x, y]
    for k, (x, y) in t["submaps"]["B"].get("positions", {}).items():
        if not k.startswith(("MGMT", "EXT")):
            pos[k] = [x + 1100, y - 360]
    pos["DCI-R1"], pos["DCI-R2"] = [1000, 30], [1200, 30]
    links = [{"a": l["a"], "b": l["b"], "kind": l.get("kind"), "a_port": l.get("a_port", ""), "b_port": l.get("b_port", "")}
             for l in t["links"] if l["a"] in pos and l["b"] in pos]
    role = {d["name"]: d.get("role", "") for d in nl.devices()}
    return {"nodes": [{"name": k, "x": v[0], "y": v[1], "role": role.get(k, "")} for k, v in pos.items()], "links": links}


# =====================================================================
# 사용량
# =====================================================================
def usage():
    days, last = {}, None
    for r in all_runs():
        for t in r["turns"]:
            d = days.setdefault(t["started"][:10], {"turns": 0, "diagnose": 0, "tokens": 0, "output": 0, "seconds": 0, "cost": 0})
            u = t.get("usage") or {}
            d["turns"] += 1
            d["diagnose"] += t["kind"] == "diagnose"
            d["tokens"] += sum(v or 0 for v in u.values())
            d["output"] += u.get("output_tokens") or 0
            d["seconds"] += round((t.get("duration_ms") or 0) / 1000)
            d["cost"] = round(d["cost"] + (t.get("cost") or 0), 4)
            if t.get("limits") and (last is None or t["started"] > last["at"]):
                last = {"at": t["started"], **t["limits"]}
    return {"days": [dict(day=k, **v) for k, v in sorted(days.items(), reverse=True)][:14], "limits": last,
            "cap": DAILY_CAP, "today": today_turns()}


def run_brief(r):
    u = [t.get("usage") or {} for t in r["turns"]]
    return {"id": r["id"], "title": r["title"], "created": r["created"], "state": r["state"], "user": r["user"], "incident": r.get("incident"),
            "auto": r.get("auto"), "eventid": r.get("eventid"), "turns": len(r["turns"]),
            "tokens": sum(sum(v or 0 for v in x.values()) for x in u),
            "status": next((e.get("status") for e in reversed(r["events"]) if e.get("type") == "card" and e.get("kind") == "summary"), None),
            "proposals": [p["state"] for p in r["proposals"].values()]}


# =====================================================================
# HTTP
# =====================================================================
def api_get(path, q, user):
    g = lambda k, d="": (q.get(k) or [d])[0]  # noqa: E731
    if path == "/api/me":
        return {"user": user, "models": MODELS, "busy": busy["run"]}
    if path == "/api/problems":
        return {"problems": nl.zabbix_problems(int(g("min", "2") or 2)), "busy": busy["run"]}
    if path == "/api/runs":
        return {"runs": [run_brief(r) for r in all_runs()][:100], "busy": busy["run"]}
    if path == "/api/run":
        r = load_run(g("id"))
        if not r:
            raise ValueError("없는 진단")
        return r
    if path == "/api/topo":
        return topo()
    if path == "/api/usage":
        return usage()
    if path == "/api/auto":
        return auto_cfg()
    if path == "/api/incidents":
        cut = time.time() - 86400 * float(g("days", "1") or 1)
        out = []
        for i in reversed(INC.load()):
            if i["state"] in ("해결", "닫힘") and i["t_last"] < cut:
                continue
            i = dict(i, problems=sorted(i["problems"].values(), key=lambda q: q["clock"]))
            out.append(i)
        return {"incidents": out[:60], "busy": busy["run"]}
    if path == "/api/health":
        if not nl.HEALTH.exists():
            return {"at": None, "summary": {}, "issues": []}
        h = json.loads(nl.HEALTH.read_text())
        return dict(h, issues=h["issues"][:150])
    if path == "/api/audit":
        return {"audit": devwrite.audit_tail(40)}
    if path == "/api/signals":
        return dict(signals.summary(), gnmi=gnmi_watch.summary())
    if path == "/api/kb":
        return {"enabled": kb.enabled()}
    raise KeyError


def api_post(path, b, user):
    if path == "/api/diagnose":
        model = b.get("model", "")
        if model not in MODELS:
            raise ValueError("없는 모델")
        if b.get("eventid"):
            inc = INC.of_event(str(b["eventid"]))
            if inc:
                if inc.get("run"):
                    return {"id": inc["run"]}               # 이미 진단한 사건 → 그 기록을 연다 (이어서 질문 가능)
                return {"id": start_incident(inc, user, model)["id"]}
            p = next((x for x in nl.zabbix_problems(0) if x["eventid"] == str(b["eventid"])), None)
            if not p:
                raise ValueError("이미 해결됐거나 없는 장애")
            return {"id": start_problem(p, user, model)["id"]}
        text = " ".join(str(b.get("symptom", "")).split())[:1000]
        if not text:
            raise ValueError("증상이나 질문을 넣으세요")
        can_start()
        run = new_run(text, {"symptom": text}, user, model)
        start_turn(run, f"운영자 질문·신고: {text}", "diagnose", user, shown=text)
        return {"id": run["id"]}
    if path == "/api/ask":
        run = load_run(b.get("id", ""))
        text = str(b.get("text", "")).strip()[:2000]
        if not run or not text:
            raise ValueError("진단 · 내용을 확인하세요")
        if not run.get("session_id"):
            raise ValueError("이어 갈 세션이 없습니다 (첫 진단이 실패한 기록)")
        start_turn(run, text, "ask", user)
        return {"ok": True}
    if path == "/api/stop":
        if busy["proc"] and busy["run"] == b.get("id"):
            os.killpg(busy["proc"].pid, signal.SIGTERM)
            return {"ok": True}
        raise ValueError("실행 중이 아님")
    if path == "/api/action":
        run = load_run(b.get("id", ""))
        pr = run and run["proposals"].get(b.get("pid", ""))
        op = b.get("op")
        if not pr:
            raise ValueError("없는 조치안")
        note = " ".join(str(b.get("note", "")).split())[:100]
        if op == "reject":
            if pr["state"] not in ("proposed", "checked", "check_failed"):
                raise ValueError("이미 진행된 조치안")
            act_update(run, pr, "rejected", f"{user} 거절" + (f": {note}" if note else ""))
            return {"ok": True}
        if pr["action"] in nl.TRUSTED and op != "reject":
            if op != "apply" or pr["state"] != "proposed":
                raise ValueError("정해진 조치는 '승인 · 실행' 한 번만")
            if not note:
                raise ValueError("승인 사유를 넣어야 실행합니다")
        elif op == "check":
            if pr["action"] != "deploy" or pr["state"] not in ("proposed", "check_failed"):
                raise ValueError("장비 미리보기는 deploy 조치안에서 한 번만")
        elif op == "apply":
            if pr["state"] not in ("proposed", "checked", "check_failed"):
                raise ValueError("이미 진행된 조치안")
            if pr["action"] == "deploy" and pr["state"] != "checked":
                raise ValueError("deploy 는 장비 미리보기를 먼저 해야 합니다")
        else:
            raise ValueError("없는 동작")
        pr["state"] = "starting"
        threading.Thread(target=run_action, args=(run, pr, op, user, note), daemon=True).start()
        return {"ok": True}
    if path == "/api/incident":
        inc = INC.get(str(b.get("id", "")))
        if not inc:
            raise ValueError("없는 사건")
        op, note = b.get("op"), " ".join(str(b.get("note", "")).split())[:200]
        if op == "diagnose":
            if inc.get("run"):
                return {"id": inc["run"]}
            model = b.get("model", "")
            if model not in MODELS:
                raise ValueError("없는 모델")
            return {"id": start_incident(inc, user, model)["id"]}
        if op == "close":
            INC.update(inc["id"], lambda i: (i.update(state="닫힘", closed_by=user, close_note=note, closed_at=now()),
                                             i["log"].append(f"{now('%H:%M:%S')} {user} 닫음" + (f": {note}" if note else ""))))
            return {"ok": True}
        raise ValueError("없는 동작")
    if path == "/api/kb":
        kb.set_enabled(b.get("enabled"))
        return {"enabled": kb.enabled()}
    if path == "/api/health_refresh":
        h = health.refresh()
        return {"at": h["at"], "summary": h["summary"]}
    if path == "/api/auto":
        c = auto_cfg()
        en = bool(b.get("enabled"))
        if en and not c.get("enabled"):
            c["since"] = int(time.time())      # 켠 뒤에 새로 뜬 장애만
        c.update(enabled=en, min_sev=max(2, min(5, int(b.get("min_sev", c["min_sev"])))),
                 daily=max(1, min(60, int(b.get("daily", c["daily"])))),
                 only_ml=bool(b.get("only_ml", c.get("only_ml", False))))
        AUTO_FILE.write_text(json.dumps(c))
        log("자동 진단 설정", user, c)
        return c
    raise KeyError


class Handler(BaseHTTPRequestHandler):
    server_version = "agentops-canvas/1"

    def send(self, code, body, ctype="application/json", headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8" if ctype.startswith(("text", "application/j")) else ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def user(self):
        m = re.search(r"(?:^|;\s*)ac_s=([\w-]+)", self.headers.get("Cookie", ""))
        s = m and sessions.get(m.group(1))
        return s["user"] if s and s["exp"] > time.time() else None

    def do_GET(self):
        u = urlparse(self.path)
        if u.path.startswith("/api/"):
            user = self.user()
            if not user:
                return self.send(401, {"error": "로그인 필요"})
            if u.path == "/api/stream":
                return self.stream(parse_qs(u.query))
            try:
                return self.send(200, api_get(u.path, parse_qs(u.query), user))
            except KeyError:
                return self.send(404, {"error": "없는 주소"})
            except Exception as e:
                return self.send(400, {"error": str(e)})
        name = "index.html" if u.path in ("/", "/index.html") else u.path.lstrip("/")
        p = (STATIC / name).resolve()
        if not str(p).startswith(str(STATIC)) or not p.is_file():
            return self.send(404, {"error": "없는 주소"})
        ct = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}.get(p.suffix, "application/octet-stream")
        self.send(200, p.read_bytes(), ct)

    def stream(self, q):
        """SSE — 진단 하나의 이벤트를 n 번부터 보내고, 새 이벤트를 기다림"""
        run = load_run((q.get("id") or [""])[0])
        if not run:
            return self.send(404, {"error": "없는 진단"})
        n = int((q.get("from") or ["0"])[0] or 0)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            while True:
                with cond:
                    if n >= len(run["events"]):
                        cond.wait(15)
                    new = run["events"][n:]
                for ev in new:
                    self.wfile.write(b"data: " + json.dumps(ev, ensure_ascii=False).encode() + b"\n\n")
                n += len(new)
                self.wfile.write(b"event: state\ndata: " + json.dumps({"state": run["state"], "busy": busy["run"]}).encode() + b"\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_POST(self):
        u = urlparse(self.path)
        if self.headers.get("X-Canvas") != "1":              # 다른 사이트에서 보낸 요청 막기
            return self.send(403, {"error": "거부"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            b = json.loads(self.rfile.read(min(n, 200_000)) or b"{}")
        except ValueError:
            return self.send(400, {"error": "JSON 형식 아님"})
        if u.path == "/api/login":
            user, pw = str(b.get("user", ""))[:40], str(b.get("password", ""))
            ok = user == os.environ.get("CANVAS_USER", "admin") and secrets.compare_digest(pw, os.environ.get("CANVAS_PASSWORD", "\x00"))
            if not ok:
                time.sleep(1)
                log("로그인 실패", user, self.client_address[0])
                return self.send(401, {"error": "계정 또는 암호가 틀림"})
            tok = secrets.token_urlsafe(32)
            sessions[tok] = {"user": user, "exp": time.time() + SESSION_H * 3600}
            save_sessions()
            log("로그인", user, self.client_address[0])
            return self.send(200, {"user": user}, headers=[("Set-Cookie", f"ac_s={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_H * 3600}")])
        user = self.user()
        if not user:
            return self.send(401, {"error": "로그인 필요"})
        try:
            res = api_post(u.path, b, user)
            log(user, u.path, {k: v for k, v in b.items() if k in ("id", "eventid", "op", "pid", "model")})
            return self.send(200, res)
        except KeyError:
            return self.send(404, {"error": "없는 주소"})
        except Exception as e:
            return self.send(400, {"error": str(e)})

    def log_message(self, fmt, *a):
        pass


def main():
    RUNS.mkdir(exist_ok=True)
    threading.Thread(target=incident_loop, daemon=True).start()
    threading.Thread(target=health_loop, daemon=True).start()
    threading.Thread(target=signals.loop, args=(log,), daemon=True).start()
    threading.Thread(target=gnmi_watch.run, args=(log,), daemon=True).start()
    srv = ThreadingHTTPServer((LISTEN, PORT), Handler)
    srv.daemon_threads = True
    log(f"AI 진단 캔버스 http://{LISTEN}:{PORT}")
    srv.serve_forever()


if __name__ == "__main__":
    main()

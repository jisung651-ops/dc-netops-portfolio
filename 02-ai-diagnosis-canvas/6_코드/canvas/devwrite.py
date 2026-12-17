"""정해진 장비 조치 실행 (12/13) — 캔버스 서버가 사람의 승인 뒤에만 부른다.

안전장치
  - 쓰기 계정은 ~/.config/agentops/actions.env 에서 이 모듈만 읽는다 (os.environ 에 안 올림 → claude · netmcp 프로세스에 안 넘어감)
  - 실행 직전 다시 확인: 대상이 아직 '관리자가 내린 상태'이고 명령이 승인한 계획과 같을 때만
  - BGP 는 이웃 자체에 걸린 shutdown 줄이 있을 때만 (peer-group · template 쪽이면 중단)
  - 실행 전후 running-config 를 떠서 바뀐 줄을 기록, 사후 확인(인터페이스 up · BGP Established)
  - 모든 실행은 runs/audit.jsonl 에 (누가 · 언제 · 사유 · 명령 · 결과 · 바뀐 줄)
  - 설정 저장(write memory)은 하지 않는다
"""
import difflib
import json
import re
import time
from pathlib import Path

import requests

import netlib as nl

ENV = Path.home() / ".config/agentops/actions.env"
AUDIT = nl.BASE / "runs" / "audit.jsonl"
CFG_NOISE = re.compile(r"^(!Time|!Command|! Last|! Command|!Running|!No configuration change|\s*$)")


def audit(rec: dict):
    rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), **rec}
    with open(AUDIT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def audit_tail(n=30):
    if not AUDIT.exists():
        return []
    return [json.loads(l) for l in AUDIT.read_text().splitlines()[-n:]][::-1]


def _auth():
    kv = dict(l.split("=", 1) for l in ENV.read_text().splitlines() if "=" in l and not l.startswith("#"))
    return kv["DEVW_USER"].strip(), kv["DEVW_PASSWORD"].strip()


def _eos(ip, cmds, auth):
    r = requests.post(f"https://{ip}/command-api", auth=auth, verify=False, timeout=60,
                      json={"jsonrpc": "2.0", "method": "runCmds", "id": 1,
                            "params": {"version": 1, "format": "text", "cmds": ["enable"] + cmds}}).json()
    if "error" in r:
        raise RuntimeError(f"장비 오류: {r['error'].get('message')}")
    return [x.get("output", "") for x in r["result"][1:]]


def _nx(ip, cmd, auth, kind):
    b = {"ins_api": {"version": "1.0", "type": kind, "chunk": "0", "sid": "1", "input": cmd, "output_format": "json"}}
    o = requests.post(f"https://{ip}/ins", json=b, auth=auth, verify=False, timeout=90).json()["ins_api"]["outputs"]["output"]
    outs = o if isinstance(o, list) else [o]
    bad = [x for x in outs if str(x.get("code")) != "200"]
    if bad:
        raise RuntimeError(f"장비 오류: {bad[0].get('msg')} {bad[0].get('clierror', '')}".strip())
    return outs[-1].get("body", "")


def runcfg(d, auth):
    t = _nx(d["mgmt_ip"], "show running-config", auth, "cli_show_ascii") if d["platform"] == "nxos" else _eos(d["mgmt_ip"], ["show running-config"], auth)[0]
    return [l.rstrip() for l in t.splitlines() if not CFG_NOISE.match(l)]


def _nbr_shut_line(cfg, plat, ip):
    if plat == "eos":
        return any(re.fullmatch(rf"\s*neighbor {re.escape(ip)} shutdown", l) for l in cfg)
    inside = False                                   # Nexus: 'neighbor <ip>' 블록 안의 'shutdown'
    for l in cfg:
        if re.fullmatch(rf"\s+neighbor {re.escape(ip)}(\s.*)?", l):
            inside, ind = True, len(l) - len(l.lstrip())
            continue
        if inside:
            if l.strip() and len(l) - len(l.lstrip()) <= ind:
                inside = False
            elif l.strip() == "shutdown":
                return True
    return False


def _post_ok(pr, plan, auth=None):
    if pr["action"] == "config_revert":
        import revert
        return revert.post_ok(plan, auth or _auth())
    if pr["action"] == "if_enable":
        cmd = f"show interface {plan['interface']}" if plan["platform"] == "nxos" else f"show interfaces {plan['interface']}"
        head = "\n".join(nl.device_show(plan["device"], cmd).splitlines()[:2])
        return bool(re.search(r"^\S+ is up", head)) and not nl.ADMIN_DOWN.search(head), head.strip()
    out = nl._bgp_show(nl.find_device(plan["device"]), plan["neighbor"])
    st = re.search(r"BGP state (?:is|=) ([^\n]+)", out)
    s = st.group(1) if st else "?"
    return s.startswith("Established"), f"BGP state {s}"


def execute(pr, user, reason, progress):
    """승인된 정해진 조치 하나 실행. (성공 여부, 결과 줄) 을 돌려준다."""
    plan = pr["plan"]
    d = nl.find_device(plan["device"])
    auth = _auth()
    rec = {"kind": "정해진 조치", "action": pr["action"], "title": pr["title"], "device": plan["device"], "user": user, "reason": reason,
           "commands": plan["commands"]}
    try:
        if pr["action"] == "config_revert":
            import revert
            fresh = revert.plan(plan["device"], plan["interface"])     # 지금 설정 · 백업을 다시 비교
        else:
            fresh = nl.trusted_check(pr["action"], plan["device"], plan.get("interface", ""), plan.get("neighbor", ""))
        if fresh["commands"] != plan["commands"]:
            raise RuntimeError("승인한 계획과 지금 계산한 명령이 다름 → 중단")
        progress(f"실행 직전 다시 확인: {fresh['pre_state'].splitlines()[0][:200]}")
        before = runcfg(d, auth)
        if pr["action"] == "bgp_neighbor_enable" and not _nbr_shut_line(before, d["platform"], plan["neighbor"]):
            raise RuntimeError("이웃 자체에 걸린 shutdown 줄이 없음 (peer-group · template 쪽) → 정해진 조치 범위 밖, 중단")
        if d["platform"] == "eos":
            _eos(d["mgmt_ip"], plan["commands"], auth)
        else:
            _nx(d["mgmt_ip"], " ; ".join(plan["commands"]), auth, "cli_conf")
        progress("명령 적용: " + " / ".join(c for c in plan["commands"] if c not in ("configure", "end")))
        ok, state, t0 = False, "", time.time()
        limit = 90 if pr["action"] == "if_enable" else 120
        while time.time() - t0 < limit:
            time.sleep(10)
            ok, state = _post_ok(pr, plan, auth)
            if ok:
                break
        after = runcfg(d, auth)
        diff = [l for l in difflib.unified_diff(before, after, lineterm="", n=0) if not l.startswith(("---", "+++", "@@"))]
        lines = [f"실행 직전 상태: {fresh['pre_state'].splitlines()[0][:300]}",
                 f"적용한 명령: {' / '.join(c for c in plan['commands'] if c not in ('configure', 'end'))}",
                 f"사후 확인 {'통과' if ok else '실패'} ({round(time.time() - t0)}초): {state.splitlines()[0] if state else '-'}",
                 "설정에서 바뀐 줄: " + ("; ".join(diff) if diff else "없음"),
                 "되돌리기 명령 (필요할 때 사람이): " + " / ".join(c for c in plan["rollback"] if c not in ("configure", "end"))]
        audit(dict(rec, result="성공" if ok else "사후 확인 실패", lines=lines, diff=diff))
        return ok, lines
    except Exception as e:
        audit(dict(rec, result=f"중단: {e}"))
        raise

"""비슷한 지난 사건 찾기 (12/13) — 새 사건 진단 때 '지난번엔 이랬다'를 참고로 붙인다.

따로 저장소를 두지 않고 사건 기록(runs/incidents.json)과 진단 기록(runs/<id>/)에서 바로 찾는다.
닮음 = 경보 모양(층 + 이름에서 숫자 · IP 를 지운 것)이 겹치는 정도 × 3 + 장비가 겹치는 정도 × 2 (0~5점, 2점 이상만).
당시 결론이 틀렸을 수도 있으므로 '참고 — 이번에도 장비로 확인'으로만 준다. 사람이 닫으며 남긴 메모가 있으면 그것을 앞에 둔다.
켜고 끄기: runs/kb.json {"enabled": true} (반복 채점 때 앞 회차 답이 새지 않게 끔)
"""
import json
import re
import time

import incidents as INC
import netlib as nl

FILE = nl.BASE / "runs" / "kb.json"
MIN_SCORE = 2.0


def enabled():
    try:
        return bool(json.loads(FILE.read_text()).get("enabled", True))
    except (OSError, ValueError):
        return True


def set_enabled(on):
    FILE.write_text(json.dumps({"enabled": bool(on), "at": time.strftime("%Y-%m-%d %H:%M:%S")}))


def _shape(q):
    n = re.sub(r"\d+\.\d+\.\d+\.\d+", "<IP>", q.get("name", ""))
    n = re.sub(r"\d+(\.\d+)?", "#", n)
    return f"{q.get('label')}|{n[:80]}"


def _jac(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def _conclusion(run):
    ev = run.get("events", [])
    summ = [e for e in ev if e.get("type") == "card" and e.get("kind") == "summary"]
    s = summ[-1] if summ else {}
    text = " ".join(((s.get("title") or "") + " — " + (s.get("body") or "")).split())
    if not s:
        res = [e for e in ev if e.get("type") == "result"]
        text = " ".join((res[0]["text"] if res else "").split())
    return s.get("status") or "", text[:420]


def similar(inc, load_run, k=2):
    shape = {_shape(q) for q in inc["problems"].values()}
    devs = set(inc["devices"])
    out = []
    for i in INC.load():
        if i["id"] == inc["id"] or not i.get("run") or i["t0"] >= inc["t0"]:
            continue
        ps = i["problems"].values() if isinstance(i["problems"], dict) else i["problems"]
        sc = 3 * _jac(shape, {_shape(q) for q in ps}) + 2 * _jac(devs, set(i["devices"]))
        if sc >= MIN_SCORE:
            out.append((sc, i))
    out.sort(key=lambda x: (-x[0], -x[1]["t0"]))
    rows = []
    for sc, i in out[:k]:
        r = load_run(i["run"])
        if not r:
            continue
        status, concl = _conclusion(r)
        acts = [f"{p.get('title')} → {p.get('state')}" for p in r.get("proposals", {}).values()]
        took = ""
        if i.get("resolved_at"):
            took = f"{round((time.mktime(time.strptime(i['resolved_at'], '%Y-%m-%d %H:%M:%S')) - i['t0']) / 60)}분 만에 해결"
        rows.append({"id": i["id"], "score": round(sc, 2), "at": i["created"][5:16], "title": i["title"], "state": i["state"],
                     "status": status, "conclusion": concl, "actions": acts, "took": took, "note": i.get("close_note", "")})
    return rows


def for_prompt(rows):
    if not rows:
        return ""
    t = ["비슷한 지난 사건 (참고만 — 당시 결론이 틀렸을 수 있으니 이번에도 장비 출력으로 확인하라. 같다고 단정하지 말 것):"]
    for r in rows:
        t.append(f"- {r['id']} ({r['at']}, 닮음 {r['score']}/5) {r['title']} · 상태 {r['state']}" + (f" · {r['took']}" if r["took"] else ""))
        if r["note"]:
            t.append(f"  사람이 닫으며 남긴 메모: {r['note']}")
        t.append(f"  당시 AI 결론({r['status'] or '-'}): {r['conclusion']}")
        if r["actions"]:
            t.append("  당시 조치안: " + "; ".join(r["actions"]))
    return "\n".join(t)

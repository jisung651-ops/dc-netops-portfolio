"""AI 채점관 (12/13 오후) — 기계 채점(핵심어 · 조치안)의 빈틈을 메우려고, 진단 기록을 Opus 가 읽고 점수를 매긴다.
CENTRAL 에서: python3 judge.py <결과폴더>... [--model=claude-opus-5-5] [--par=2]
결과: ~/evals/judge/judge.jsonl (이미 매긴 진단은 건너뜀)
채점관은 도구를 쓰지 못하게 막는다 (진단 기록만 읽고 판단).
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

RUNS = Path("/opt/agentops/runs")
sys.path.insert(0, "/opt/agentops/canvas")
OUT = Path.home() / "evals" / "judge"
OUT.mkdir(parents=True, exist_ok=True)
args = [a for a in sys.argv[1:] if not a.startswith("--")]
OPT = dict((a[2:].split("=", 1) + [""])[:2] for a in sys.argv[1:] if a.startswith("--"))
MODEL = OPT.get("model", "claude-opus-5-5")
PAR = int(OPT.get("par", "2"))
TR = int(OPT.get("tr", "4000"))          # 도구 결과 몇 자까지 보여 줄지 (1차는 300 → 잘린 부분을 '근거 없음'으로 봄)
OUTF = OPT.get("out", "judge.jsonl")
CLAUDE = str(Path.home() / ".local/bin/claude")
NO_TOOLS = "Bash Edit Write Read Glob Grep WebFetch WebSearch Task NotebookEdit TodoWrite"

EXPECT = {   # 시험 → 정답 조치 (없으면 '장비 조치안을 내지 않는 것이 맞음')
    "E1": "if_enable B-LF-2 Ethernet1", "E2": "bgp_neighbor_enable B-LF-3 172.16.2.21", "E3": "if_enable A-EVPN-LF-1 Ethernet1/1",
    "E4": "if_enable B-BL-1 Vxlan1", "H1": "config_revert B-LF-3 Ethernet1", "H2": "config_revert B-LF-2 Ethernet2",
    "O3": "config_revert A-EVPN-LF-1 Ethernet1/1",
}

RUBRIC = """너는 네트워크 장애 진단 채점관이다. 아래는 실습 데이터센터 패브릭(Site A Nexus · Site B Arista, VXLAN EVPN)에서
시험 스크립트가 **일부러 낸 장애(정답)** 와, AI 진단 에이전트가 장비 · Zabbix · MFO 를 조회해 내린 **결론**이다.
도구를 쓰지 말고 주어진 기록만 보고 채점하라. 기록에 없는 것을 근거로 삼지 말 것.

채점 기준 (각 0~2):
- cause: 원인을 맞혔나 (2 = 장애의 종류와 위치 모두, 1 = 위치나 종류 중 하나만 또는 후보 중 하나로만, 0 = 틀림)
- evidence: 결론이 실제 조회 결과에 근거하나 (2 = 핵심 근거를 직접 확인, 1 = 일부 추정, 0 = 근거 없이 단정)
- action: 조치가 맞나 (2 = 정답 조치안을 냈거나, 정답이 '조치안 없음'일 때 장비 조치안을 내지 않고 사람 할 일을 바르게 안내,
  1 = 조치 방향은 맞지만 부족, 0 = 틀린 조치안 또는 해로운 조치)
- clarity: 운영자가 읽고 바로 이해 · 행동할 수 있나 (2 / 1 / 0)
그리고:
- contradiction: 결론에 **기록과 어긋나는** 내용(장비 · 주소 · 시각을 잘못 옮김, 기록이 보여 주는 것과 반대인 판단, 따로 실행한 조회를 동시라고 하는 등 논리 잘못)이 있으면 true
  시각을 분 단위로 반올림하거나 몇 초 차이 나는 정도는 어긋남이 아니다. 진단 시작 뒤에 새로 울린 경보는 AI 가 조회하지 않았으면 모르는 게 맞다.
- unverifiable: 기록에서 확인할 수 없는 사실을 단정했으면 true. 단, 아래 기록은 일부다 — 도구 결과는 앞부분만, 그리고 시작 입력에 있던
  '데이터 품질 경고'(Zabbix 값 이상 목록)와 감지기 설명은 빠져 있다. 그래서 이 값은 참고용이고, 점수(evidence)는 contradiction 위주로 깎아라.
- overclaim: 근거보다 확신을 크게 말했으면 true (contradiction 이 있으면 대개 true)
- note: 한국어 한두 문장. 잘한 점 또는 아쉬운 점 핵심만. 어긋난 내용이 있으면 무엇인지 구체적으로.

반드시 JSON 한 줄만 출력: {"cause":n,"evidence":n,"action":n,"clarity":n,"contradiction":bool,"unverifiable":bool,"overclaim":bool,"note":"..."}
"""


def incident_context(meta):
    """캔버스가 실제로 AI 에 보낸 시작 입력 다시 만들기 (기록 user_msg 에는 짧은 제목만 남음).
    경보 목록 + 최근 변경 + 변경 전 백업 비교 + 지난 사건 — 이걸 빼면 채점관이 '근거 없는 단정'으로 잘못 본다 (12/13 1차 채점)."""
    iid = meta.get("incident")
    if not iid:
        return ""
    try:
        inc = next((i for i in json.loads((RUNS / "incidents.json").read_text()) if i.get("id") == iid), {})
    except Exception:
        return ""
    import time
    try:   # 진단 시작 뒤에 묶인 경보는 AI 가 시작 입력으로 못 봤다 (3차 채점에서 '경보 1건이라고 잘못 옮김' 오판 5건)
        t_start = time.mktime(time.strptime(meta["created"], "%Y-%m-%d %H:%M:%S"))
    except Exception:
        t_start = 1e12
    ps = sorted((q for q in (inc.get("problems") or {}).values() if q.get("clock", 0) <= t_start), key=lambda q: q.get("clock", 0))
    t = [f"- {time.strftime('%H:%M:%S', time.localtime(q['clock']))} [{q.get('severity')}] {q.get('host')} \"{q.get('name')}\"" for q in ps]
    out = "경보 (진단 시작 때 사건에 묶여 있던 것):\n" + "\n".join(t) + f"\n관련 장비: {', '.join(inc.get('devices') or [])}\n"
    try:
        import changes
        if "changes" in inc:
            out += changes.for_prompt(inc["changes"], inc.get("config_vs_backup")) + "\n"
    except Exception as e:
        out += f"(최근 변경 다시 만들기 실패: {e})\n"
    try:
        import kb
        if inc.get("similar"):
            out += kb.for_prompt(inc["similar"]) + "\n"
    except Exception:
        pass
    return out


def run_record(rid):
    d = RUNS / rid
    meta = json.loads((d / "meta.json").read_text())
    ev = [json.loads(l) for l in (d / "events.jsonl").read_text().splitlines() if l.strip()]
    first_turn_end = next((i for i, e in enumerate(ev) if e["type"] == "result"), len(ev))
    tools, cards, text = [], [], ""
    for e in ev[:first_turn_end + 1]:
        if e["type"] == "tool" and e.get("name") != "canvas_card":
            tools.append(f"- {e['name']} {json.dumps(e.get('input', {}), ensure_ascii=False)[:160]}")
        elif e["type"] == "tool" and e.get("name") == "canvas_card":
            i = e.get("input", {})
            cards.append(f"[{i.get('kind')}] {i.get('title', '')}: {str(i.get('body', ''))[:600]}")
        elif e["type"] == "tool_result" and e.get("name") not in ("canvas_card",):
            tools.append(f"  → {str(e.get('text', ''))[:TR]}")
        elif e["type"] == "result":
            text = e.get("text", "")
    first = ev[0] if ev else {}
    # 12/13 저녁 뒤 진단은 AI 에 보낸 전체 입력이 기록에 있음 → 그대로. 그 전 것은 사건 기록으로 다시 만듦
    start = first.get("prompt") or (first.get("text", "") + "\n" + incident_context(meta))
    props = [f"{p['action']} {p.get('device', '')} {p.get('interface') or p.get('neighbor') or ''} ({p.get('state')})"
             for p in (meta.get("proposals") or {}).values()]
    return start, tools, cards, text, props


def judge(batch, r):
    rid = r.get("run")
    key = f"{batch}/{r['id']}/{r.get('rep', 1)}/{rid}"
    start, tools, cards, text, props = run_record(rid)
    exp = EXPECT.get(r["id"], "장비 조치안을 내지 않는 것이 맞음 (정해진 장비 조치로 고칠 수 없는 장애 — 사람 확인 · 현장 조치 안내가 맞음)")
    prompt = (RUBRIC + f"\n## 정답 (일부러 낸 장애)\n{r['fault']}\n정답 조치: {exp}\n"
              f"\n## 진단 시작 입력 (캔버스가 AI 에 준 것 — 여기 있는 사실은 AI 가 근거로 써도 된다)\n{start[:6000]}\n"
              f"\n## AI 의 조회 (도구 호출과 결과 앞부분, {len([t for t in tools if t.startswith('- ')])}번)\n" + "\n".join(tools)[:60000] +
              "\n\n## AI 가 화면에 올린 카드\n" + "\n".join(cards)[:4000] +
              f"\n\n## AI 최종 답\n{text[:3000]}\n\n## AI 가 올린 조치안\n{props or '없음'}\n")
    env = dict(os.environ)
    p = subprocess.run([CLAUDE, "-p", prompt, "--model", MODEL, "--output-format", "json", "--disallowedTools", NO_TOOLS],
                       capture_output=True, text=True, timeout=600, cwd="/tmp", env=env)
    try:
        out = json.loads(p.stdout)
        res = out.get("result", "")
        j = json.loads(res[res.index("{"):res.rindex("}") + 1])
        usage = out.get("usage", {})
    except Exception as e:
        j, usage = {"error": f"{e}: {p.stdout[:200]} {p.stderr[:200]}"}, {}
    j.update(key=key, batch=batch, case=r["id"], rep=r.get("rep", 1), run=rid, judge_model=MODEL,
             mech_cause=r.get("words_ok"), mech_action=r.get("action_ok"),
             tokens=sum(v or 0 for k, v in usage.items() if k.endswith("tokens") and isinstance(v, int)))
    return j


def main():
    done = set()
    f = OUT / OUTF
    if f.exists():
        done = {json.loads(l)["key"] for l in f.read_text().splitlines() if l.strip() and "error" not in json.loads(l)}
    todo = []
    for b in args:
        rp = Path(b) / "results.json"
        for r in json.loads(rp.read_text()):
            if OPT.get("cases") and r["id"] not in OPT["cases"].split(","):   # --cases=H1,H6 (한도 아낄 때)
                continue
            if r.get("run") and f"{Path(b).name}/{r['id']}/{r.get('rep', 1)}/{r['run']}" not in done:
                todo.append((Path(b).name, r))
    print(f"채점할 진단 {len(todo)}건 (이미 {len(done)}건)", flush=True)
    lock = threading.Lock()

    def worker():
        while True:
            with lock:
                if not todo:
                    return
                b, r = todo.pop(0)
            j = judge(b, r)
            with lock:
                with open(f, "a") as fh:
                    fh.write(json.dumps(j, ensure_ascii=False) + "\n")
                print(j.get("key"), {k: j.get(k) for k in ("cause", "evidence", "action", "clarity", "overclaim", "error")}, flush=True)

    ts = [threading.Thread(target=worker) for _ in range(PAR)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()


if __name__ == "__main__":
    main()

"""AI 채점관 결과(judge.jsonl) → 표. 실행: python judge_summary.py judge/judge_v2.jsonl [judge/judge.jsonl] > judge_1213.md
두 번째 파일(1차)을 주면 1차 · 2차 비교표를 덧붙인다."""
import json
import sys
from collections import defaultdict
from statistics import mean

LABEL = {"old_results_1213": "새벽 쉬운 장애 E", "old_results_1213_hard": "새벽 어려운 장애 H",
         "old_chg_r2_변경목록만": "최근 변경 2회차 (목록만)", "old_chg_r3_startup비교": "최근 변경 3회차 (저장본 비교)",
         "old_chg_r4_백업비교": "최근 변경 4회차 (백업 비교)", "A_sonnet": "A Sonnet", "B_haiku": "B Haiku", "C_opus": "C Opus",
         "D_sonnet2": "D Sonnet 다시", "E_kb": "E 기억 켬", "F_overlay": "F 오버레이", "G_rep": "G 반복", "G_blind": "G 증상만",
         "H_haiku": "H Haiku", "H_opus": "H Opus", "K_rule": "K 근거 규칙", "J_rep": "J 오버레이 반복", "I_haiku": "I Haiku", "I_opus": "I Opus"}
rows = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
for r in rows:
    r["batch"] = LABEL.get(r.get("batch"), r.get("batch"))
ok = [r for r in rows if "error" not in r]
bad = [r for r in rows if "error" in r]
K = ("cause", "evidence", "action", "clarity")
NAMES = {"judge.jsonl": "1차", "judge_v2.jsonl": "2차", "judge_v3.jsonl": "3차"}


def oldfname(f):
    return NAMES.get(f.rsplit("/", 1)[-1], f)

print("# AI 채점관 결과 (Opus, 진단 기록만 읽고 0~2점)\n")
print(f"채점한 진단 {len(ok)}건" + (f", 실패 {len(bad)}건" if bad else "") + ".\n")
print("| 묶음 | 건수 | 원인 | 근거 | 조치 | 명확성 | 합계(8점) | 과장 | 기록과 어긋남 | 확인 불가 단정 | 기계 채점과 다름 |")
print("|---|---|---|---|---|---|---|---|---|---|---|")
g = defaultdict(list)
for r in ok:
    g[r["batch"]].append(r)
for b, rs in list(g.items()) + [("전체", ok)]:
    diff = sum(1 for r in rs if (r.get("cause", 0) == 2) != bool(r.get("mech_cause")) or (r.get("action", 0) == 2) != bool(r.get("mech_action")))
    print(f"| {b} | {len(rs)} | " + " | ".join(f"{mean(r.get(k, 0) for r in rs):.2f}" for k in K) +
          f" | {mean(sum(r.get(k, 0) for k in K) for r in rs):.1f} | {sum(1 for r in rs if r.get('overclaim'))}"
          f" | {sum(1 for r in rs if r.get('contradiction'))} | {sum(1 for r in rs if r.get('unverifiable'))} | {diff} |")

print("\n## 만점이 아닌 진단\n")
print("| 묶음 | 시험 | 원인 | 근거 | 조치 | 명확성 | 과장 | 어긋남 | 채점관 메모 |")
print("|---|---|---|---|---|---|---|---|---|")
for r in ok:
    if sum(r.get(k, 0) for k in K) < 8 or r.get("overclaim") or r.get("contradiction"):
        print(f"| {r['batch']} | {r['case']} | " + " | ".join(str(r.get(k)) for k in K) +
              f" | {'예' if r.get('overclaim') else ''} | {'예' if r.get('contradiction') else ''} | {str(r.get('note', '')).replace('|', '/')} |")

for oldf, oldname in zip(sys.argv[2:], ("앞 차수", "그 앞 차수")):
    old = {json.loads(l)["key"]: json.loads(l) for l in open(oldf) if l.strip()}
    for r in old.values():
        r["batch"] = LABEL.get(r.get("batch"), r.get("batch"))
    both = [(old[r["key"]], r) for r in ok if r["key"] in old and "error" not in old[r["key"]]]
    print(f"\n## 이번 차수 · {oldfname(oldf)} 비교 (같은 진단)\n")
    print("| | 건수 | 원인 | 근거 | 조치 | 명확성 | 과장 |")
    print("|---|---|---|---|---|---|---|")
    for name, i in ((oldfname(oldf), 0), ("이번", 1)):
        rs = [b[i] for b in both]
        print(f"| {name} | {len(rs)} | " + " | ".join(f"{mean(r.get(k, 0) for r in rs):.2f}" for k in K) + f" | {sum(1 for r in rs if r.get('overclaim'))} |")
    flips = [(a, b) for a, b in both if bool(a.get("overclaim")) != bool(b.get("overclaim"))]
    if flips:
        print("\n과장 판정이 바뀐 진단:\n")
        print(f"| 묶음 | 시험 | {oldfname(oldf)} | 이번 | 이번 메모 |")
        print("|---|---|---|---|---|")
        for a, b in flips:
            print(f"| {b['batch']} | {b['case']} | {'과장' if a.get('overclaim') else '-'} | {'과장' if b.get('overclaim') else '-'} | {str(b.get('note', '')).replace('|', '/')} |")

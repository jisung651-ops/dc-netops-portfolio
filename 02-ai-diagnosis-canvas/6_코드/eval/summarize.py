"""채점 결과 모아 보기 — results_*/results.json 여러 묶음을 한 표로 (마크다운 출력).

  python summarize.py results_1213_A_sonnet results_1213_B_haiku ...
"""
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent


def first_detect(r):
    a = [x for x in r.get("alerts", []) if x.get("after_s") is not None and x["after_s"] >= -30]
    out = {}
    for lab in ("감지", "ML"):
        t = [x["after_s"] for x in a if x.get("label") == lab]
        out[lab] = min(t) if t else None
    t = [x["after_s"] for x in a if x.get("label") not in ("감지", "ML")]
    out["규칙"] = min(t) if t else None
    return out


def open_times(d):
    """run.log 에서 시험마다 '장애 냄' → '사건 …' 줄 사이 초 (경보가 실제로 사건이 된 때, 15초 단위). 순서대로 돌려준다."""
    import re
    import time as T
    out, start = [], None
    p = HERE / d / "run.log"
    for l in (p.read_text().splitlines() if p.exists() else []):
        m = re.match(r"(\d\d:\d\d:\d\d) (\w\d) (장애 냄|사건 INC\S+ (.*)|.*신고로 진단|끝)", l)
        if not m:
            continue
        t = T.mktime(T.strptime("2026-12-13 " + m.group(1), "%Y-%m-%d %H:%M:%S"))
        if m.group(3) == "장애 냄":
            start, first = t, None
        elif start is not None and m.group(3).startswith("사건"):
            first = (round(t - start), m.group(4)[:60])
        elif start is not None and m.group(3) == "끝":
            out.append(first if "first" in dir() and first else None)
            start = None
        elif start is not None:
            first = None
    return out


def ok(r):
    return bool(r.get("words_ok")) and bool(r.get("action_ok"))


def main(dirs):
    rows, agg = [], defaultdict(list)
    for d in dirs:
        p = HERE / d / "results.json"
        if not p.exists():
            continue
        opens = open_times(d)
        for k, r in enumerate(json.loads(p.read_text())):
            det = first_detect(r)
            op = opens[k] if k < len(opens) else None
            name = f"{d.replace('results_1213_', '')}"
            rows.append(f"| {name} | {r['id']}{'·' + str(r.get('rep')) if r.get('rep', 1) > 1 else ''} | "
                        f"{op[0] if op else '–'} | {op[1].split(' — ')[1][:28] if op and ' — ' in op[1] else '신고'} | "
                        f"{det['규칙'] if det['규칙'] is not None else '–'} | {det['감지'] if det['감지'] is not None else '–'} | "
                        f"{det['ML'] if det['ML'] is not None else '–'} | {'증상만' if r.get('blind') else '신고' if r.get('detected') is False else '경보'} | "
                        f"{'O' if r.get('words_ok') else 'X'} | {'O' if r.get('action_ok') else 'X'} | "
                        f"{', '.join(r.get('proposals') or []) or '없음'} | {r.get('apply', '–')[:20] if isinstance(r.get('apply'), str) else '–'} | "
                        f"{r.get('diag_s', '–')} | {r.get('diag_tools', '–')} | {round((r.get('diag_tokens') or 0) / 1000)}k | "
                        f"{r.get('resolved_s', '–')} | {'O' if r.get('config_same') else 'X'} |")
            agg[name].append(r)
    print("| 묶음 | 시험 | 사건 열림(초) | 대표 경보 | 규칙 근거(초) | 감지기 근거(초) | ML 근거(초) | 시작 | 원인 | 조치 | 조치안 | 실행 | 진단(초) | 도구 | 토큰 | 해결(초) | 설정 원래대로 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    print("\n".join(rows))
    print()
    print("| 묶음 | 건수 | 원인 · 조치 모두 맞음 | 원인 맞음 | 조치 맞음 | 진단 시간 중앙값(초) | 토큰 중앙값 | 경보로 시작 |")
    print("|---|---|---|---|---|---|---|---|")
    for k, rs in agg.items():
        med = lambda xs: round(statistics.median(xs)) if xs else "–"  # noqa: E731
        print(f"| {k} | {len(rs)} | {sum(ok(r) for r in rs)} | {sum(bool(r.get('words_ok')) for r in rs)} | {sum(bool(r.get('action_ok')) for r in rs)} | "
              f"{med([r['diag_s'] for r in rs if r.get('diag_s')])} | {med([round((r.get('diag_tokens') or 0) / 1000) for r in rs if r.get('diag_tokens')])}k | "
              f"{sum(r.get('detected') is not False and not r.get('blind') for r in rs)}/{len(rs)} |")


if __name__ == "__main__":
    main(sys.argv[1:])

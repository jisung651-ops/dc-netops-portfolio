"""일부러 낸 장애 목록 만들기 → data/injected.csv (12/13 재학습의 정답표)

12/12 lab7 시험(F1~F5) · 12/13 lab6 AI 채점(E · H, 회차 비교, 오늘 묶음)의 실행 기록에서
'언제 · 어느 장비(와 맞은편 장비)에 · 무슨 종류의 장애'를 모은다. Zabbix 경보가 아니라 실제로 낸 시각이 정답이다.
제외 구간(정답도 평소도 아님): 시연 · 손으로 한 시험처럼 장애는 아니지만 평소와 다른 때.
"""
import json
import re
import time
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
L6 = HERE.parent / "lab6_agentic_ops" / "eval"

# 시험 이름 → (종류, 맞은편 장비) — 장애 낸 장비 말고도 같은 링크 · 세션의 맞은편에서 로그가 남는다
KIND = {
    "F1": ("관리자 shutdown", "B-SP-1"), "F2": ("관리자 shutdown", "B-SP-1"), "F3": ("트래픽 급증", "B-SP-2"),
    "F4": ("관리자 shutdown", "A-EVPN-SP-1"), "F5": ("관리자 shutdown", ""),
    "E1": ("관리자 shutdown", "B-SP-1"), "E2": ("관리자 shutdown", "B-SP-1"), "E3": ("관리자 shutdown", "A-EVPN-SP-1"),
    "E4": ("관리자 shutdown", ""),
    "H1": ("설정 실수", "B-SP-1"), "H2": ("설정 실수", "B-SP-2"), "H3": ("물리 끊김", "B-SP-1"),
    "H4": ("장비 멈춤", "B-SP-1,B-SP-2"), "H5": ("손실 · 지연", "B-SP-1"), "H6": ("깜빡임", "B-SP-2"),
    "G1": ("트래픽 급증", "B-SP-1"), "G2": ("트래픽 급증", "B-SP-1"),
    "O1": ("설정 실수", ""), "O2": ("설정 실수", "B-SP-1"), "O3": ("설정 실수", "A-EVPN-SP-1"), "O4": ("설정 실수", ""),
}
DEV = {"F1": "B-LF-2", "F2": "B-LF-3", "F3": "B-BL-2", "F4": "A-EVPN-LF-1", "F5": "B-BL-1",
       "E1": "B-LF-2", "E2": "B-LF-3", "E3": "A-EVPN-LF-1", "E4": "B-BL-1",
       "H1": "B-LF-3", "H2": "B-LF-2", "H3": "B-LF-2", "H4": "B-LF-3", "H5": "B-LF-3", "H6": "B-LF-2",
       "G1": "B-LF-1", "G2": "B-LF-1",
       "O1": "B-LF-3", "O2": "B-LF-3", "O3": "A-EVPN-LF-1", "O4": "B-LF-3"}
# 스크립트 기록이 없는 시험 (gNMI 시험: B-LF-1 → 172.18.2.0 ping -f -s 1400)
EXTRA = [
    ("G1", 1797136975, 1797137215, "lab6 gNMI 시험 1차"),
    ("G2", 1797141483, 1797141723, "lab6 gNMI 시험 2차 (기준값 고친 뒤)"),
]
# 장애는 아니지만 평소와 다른 때 (학습 · 채점에서 뺌)
EXCLUDE = [
    ("2026-12-11 22:40", "2026-12-11 23:30", "*", "lab6 12/11 장애 재현 시험 (MLAG 재연결 · 링크 shutdown · BGP clear · DCI MTU · 테넌트 원복 — 정답 시각이 장비마다 정확하지 않음)"),
    ("2026-12-12 21:19", "2026-12-12 21:40", "B-LF-1,B-SP-1", "lab7 시연 M1 대량 ping"),
    ("2026-12-13 11:27", "2026-12-13 11:30", "B-LF-2,B-SP-2", "lab6 되돌리기 계산 시험 (hello 3초 9초)"),
    ("2026-12-13 13:30", "2026-12-13 13:39", "B-LF-1", "lab6 gNMI 설정 넣기 (provider 바꿀 때 gNMI 재시작)"),
    ("2026-12-13 14:58", "2026-12-13 15:01", "B-LF-2,B-LF-3", "lab6 gNMI 설정 넣기 (B-LF-2 · 3)"),
    ("2026-12-13 15:04", "2026-12-13 15:06", "B-LF-3,A-EVPN-LF-1", "lab6 새 시험 O1~O4 주입 · 원복 손 확인 (몇 초씩)"),
]
LINE = re.compile(r"^(\d\d:\d\d:\d\d) (\w\d) (장애 냄|스크립트가 원복|승인 실행)")


def _epoch(day, hms):
    return time.mktime(time.strptime(f"{day} {hms}", "%Y-%m-%d %H:%M:%S"))


def from_runlog(path, day, src):
    out, open_ = [], {}
    for l in Path(path).read_text().splitlines():
        m = LINE.match(l)
        if not m:
            continue
        t, cid, what = _epoch(day, m.group(1)), m.group(2), m.group(3)
        if what == "장애 냄":
            open_[cid] = t
        elif cid in open_:
            out.append({"case": cid, "start": open_.pop(cid), "end": t, "src": src})
    return out


def main():
    rows = []
    for c in json.loads((HERE / "campaign" / "campaign.json").read_text()):
        rows.append({"case": c["id"], "start": c["start"], "end": c["end"], "src": "lab7 12/12 시험"})
    for p in [L6 / "results_1213" / "run_E1.log", L6 / "results_1213" / "run.log", L6 / "results_1213_hard" / "run.log",
              *sorted((L6 / "results_1213_changes").glob("*/run.log"))]:
        day = "2026-12-12" if p.name == "run_E1.log" else "2026-12-13"     # E1 은 12/12 23:49 에 냄 (12/13 오후 바로잡음)
        rows += from_runlog(p, day, f"lab6 {p.parent.name}")
    for p in sorted(L6.glob("results_1213_*/labels.jsonl")):          # 오늘 묶음 (정확한 epoch)
        for l in p.read_text().splitlines():
            j = json.loads(l)
            rows.append({"case": j["case"], "start": j["start"], "end": j["end"], "src": f"lab6 {p.parent.name}"})
    rows += [{"case": c, "start": a, "end": b, "src": w} for c, a, b, w in EXTRA]
    d = pd.DataFrame(rows).drop_duplicates(["case", "start"]).sort_values("start")
    d["kind"] = d.case.map(lambda c: KIND[c][0])
    d["device"] = d.case.map(DEV)
    d["peers"] = d.case.map(lambda c: KIND[c][1])
    d["start"], d["end"] = d.start.round().astype(int), d.end.round().astype(int)
    d.to_csv(HERE / "data" / "injected.csv", index=False)
    ex = pd.DataFrame([{"start": time.mktime(time.strptime(a, "%Y-%m-%d %H:%M")), "end": time.mktime(time.strptime(b, "%Y-%m-%d %H:%M")),
                        "devices": dv, "why": w} for a, b, dv, w in EXCLUDE])
    ex.to_csv(HERE / "data" / "excluded.csv", index=False)
    print(d.groupby("kind").size().to_string())
    print(len(d), "건")


if __name__ == "__main__":
    main()

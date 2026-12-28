"""저장 자료 형식 옮기기. 포털이 뜰 때 한 번 돈다.

형식이 바뀌는 버전에서는 labkit.DATA_FORMAT 을 올리고 STEPS 에 "이전 형식 → 다음 형식" 함수를 더한다.
더 새 버전이 만든 자료(형식 번호가 더 큼)는 읽지 않고 멈춘다 — 업그레이드 묶음 검사도 같은 번호로 내리기를 막는다.
"""
import json
from pathlib import Path

from . import DATA_FORMAT

STEPS = {}          # {이전 형식: 함수(root)}  예) STEPS[1] = _v1_to_v2


def current(root):
    try:
        return int(json.loads((Path(root) / "format.json").read_text()).get("data_format", 1))
    except (OSError, ValueError):
        return 1


def run(root, log=print):
    root = Path(root)
    cur = current(root)
    if cur > DATA_FORMAT:
        raise SystemExit(f"저장 자료 형식 {cur} 은 이 labkit(형식 {DATA_FORMAT})보다 새것 — 더 새 버전으로 업그레이드하세요")
    while cur < DATA_FORMAT:
        log(f"labkit: 자료 형식 {cur} → {cur + 1}")
        STEPS[cur](root)
        cur += 1
    (root / "format.json").write_text(json.dumps({"data_format": cur}))
    return cur

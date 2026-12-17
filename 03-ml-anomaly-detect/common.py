"""공통: 경로, 장애 기록 읽기, 장애 종류 나누기."""
import re
from pathlib import Path
import pandas as pd

HERE = Path(__file__).parent
RAW = HERE / "data" / "raw"
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)
KST = pd.Timedelta(hours=9)

# Zabbix 장애 이름 → 종류
CATS = [
    ("변경기록", r"^변경:"),
    ("드리프트", r"drift|드리프트|저장 안 된|unsaved"),
    ("BGP", r"BGP"),
    ("NVE", r"NVE"),
    ("OSPF", r"OSPF"),
    ("링크다운", r"Link down"),
    ("응답없음", r"Unavailable by ICMP|ICMP ping"),
    ("SNMP끊김", r"No SNMP"),
    ("CPU", r"CPU"),
]
# 지표(트래픽·상태 수치)로 볼 수 있는 종류. 변경기록·드리프트는 설정 내용 문제라 수치에 안 나타남
METRIC_CATS = ["BGP", "NVE", "OSPF", "링크다운", "응답없음", "SNMP끊김", "CPU"]


def category(name: str) -> str:
    for c, pat in CATS:
        if re.search(pat, name):
            return c
    return "기타"


def load_events() -> pd.DataFrame:
    d = pd.read_csv(HERE / "data" / "events.csv")
    d["end"] = d["end"].fillna(d["start"] + 1800)  # 복구 기록이 없으면 30분으로 봄
    d["cat"] = d["name"].map(category)
    return d


def kst(ts):
    return pd.to_datetime(ts, unit="s") + KST

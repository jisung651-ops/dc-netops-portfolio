"""시험 장애(campaign.json)로 세 모델 채점: Isolation Forest(배포본) · 지도 학습 · 로그 모델.
data/raw/hist5m.tsv.gz 를 시험 뒤에 다시 받아 둔 상태에서 실행. 로그는 data/raw/camp_logs/*.log.
감지 = 장애 장비 또는 바로 맞은편 장비에서 장애 시작 ~ 15분(다음 시험 시작 전까지) 안에 경보.
잘못 울림 = 첫 시험 시작 ~ 마지막 원복 15분 뒤, 장애와 상관없는 장비에서 울린 경보.
비교용으로 같은 시간대 Zabbix 규칙 경보(data/raw/camp_events.tsv, 실시간 ML-DETECT 경보 포함)도 함께 본다.
"""
import json
import numpy as np
import pandas as pd
import joblib
from common import RAW, OUT, kst
from features import base_table, transform, B
from logtpl import split_line, template, IPNAME

camp = json.load(open(RAW / "campaign.json"))
NB = {"B-LF-2": {"B-SP-1"}, "B-LF-3": {"B-SP-1"}, "B-BL-2": {"B-SP-2"}, "A-EVPN-LF-1": {"A-EVPN-SP-1"},
      "B-BL-1": {"B-LF-1", "B-LF-2", "B-LF-3", "B-BL-2", "B-BGW-1"}}
t_from = min(c["start"] for c in camp) - 3600
t_to = max(c["end"] for c in camp) + 1200

items = pd.read_csv(RAW / "items.tsv", sep="\t"); items["k"] = items.key_.str.replace(r"\[.*", "", regex=True)
h = pd.read_csv(RAW / "hist5m.tsv.gz", sep="\t").merge(items[["itemid", "host", "k"]], on="itemid")
h = h[(h.t >= t_from - 3 * 3600) & (h.t <= t_to)]

# 비교 기준: Zabbix 규칙 경보 · 실시간 ML 경보 (실제 울린 것)
ev = pd.read_csv(RAW / "camp_events.tsv", sep="\t").query("severity >= 2")  # 설정 변경 알림(1)은 뺌
alarms = {"Zabbix규칙": ev[~ev.name.str.startswith("ML")][["host", "t", "name"]]}
ml = ev[ev.name.str.startswith("ML:")].copy()
ml["host"] = ml.name.str.extract(r"ML: (\S+)")[0]
alarms["실시간ML"] = ml[["host", "t", "name"]]
for name, path in (("IsolationForest", "metrics_model.joblib"), ("지도학습", "super_model.joblib")):
    M = joblib.load(OUT / path)
    f, _ = base_table(h, exp_links=M["exp_links"])
    f = transform(f, M["stats"])
    f = f[(f.t >= t_from) & (f.t <= t_to)].copy()
    X = f[M["features"]]
    f["score"] = M["model"].predict_proba(X)[:, 1] if M.get("kind") == "supervised" else -M["model"].score_samples(X)
    f["alarm"] = f.score > M["thr"]
    alarms[name] = f[f.alarm][["host", "t", "score"]].assign(t=lambda x: x.t + B)  # 칸이 끝나는 시각에 울린 것으로

# 로그 모델
L = joblib.load(OUT / "logs_model.joblib")
rows = []
for p in sorted((RAW / "camp_logs").glob("*.log")):
    host = IPNAME.get(p.stem, p.stem)
    for line in open(p, encoding="utf-8", errors="replace"):
        r = split_line(line)
        if r:
            t = pd.Timestamp(r[0]).timestamp()
            if t_from <= t <= t_to:
                rows.append((host, t, r[1]))
LG = pd.DataFrame(rows, columns=["host", "t", "msg"])
LG["score"] = L["model"].predict_proba(LG.msg.map(template))[:, 1]
alarms["로그"] = LG[LG.score > L["thr"]][["host", "t", "score", "msg"]]

starts = sorted(c["start"] for c in camp) + [t_to]
fa_from, fa_to = min(c["start"] for c in camp), max(c["end"] for c in camp) + 900
out = []
for c in camp:
    win_end = min(c["start"] + 900, min(s_ for s_ in starts if s_ > c["start"]))
    devs = {c["device"]} | NB.get(c["device"], set())
    row = {"장애": f'{c["id"]} {c["device"]} {c["what"]}', "시작": kst(c["start"]).strftime("%H:%M:%S")}
    for name, a in alarms.items():
        w = a[a.host.isin(devs) & (a.t >= c["start"]) & (a.t < win_end)]
        row[name] = f"감지 +{(w.t.min() - c['start']) / 60:.1f}분" if len(w) else "놓침"
    out.append(row)
R = pd.DataFrame(out)
# 잘못 울림: 시험 시간 동안, 어느 장애와도 관계없는 장비
inv = set().union(*[{c["device"]} | NB.get(c["device"], set()) for c in camp])
hours = (fa_to - fa_from) / 3600
fa = {name: int(a[~a.host.isin(inv) & (a.t >= fa_from) & (a.t <= fa_to)].assign(b=lambda x: x.t // B).groupby(["host", "b"]).ngroups) for name, a in alarms.items()}
print(R.to_string(index=False))
print(f"관계없는 장비에서 울린 경보 (시험 {hours:.1f}시간, 5분 칸 수):", fa)
R.to_csv(OUT / "campaign_result.csv", index=False)
(OUT / "campaign_false_alarms.json").write_text(json.dumps({"hours": round(hours, 1), **fa}, ensure_ascii=False))
first_log = alarms["로그"].sort_values("t").groupby("host").head(1)
first_log.assign(시각=kst(first_log.t).dt.strftime("%H:%M:%S"))[["시각", "host", "score", "msg"]].to_csv(OUT / "campaign_log_first.csv", index=False)

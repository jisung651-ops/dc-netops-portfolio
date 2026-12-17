"""두 모델 합치기: 둘 중 하나 / 둘 다 울릴 때의 감지율과 잘못 울림."""
import json
import pandas as pd
from common import OUT, load_events, kst, METRIC_CATS
import train_logs as TL  # 로그 표(L)를 다시 만든다 (몇 초)

M = pd.read_pickle(OUT / "metrics_scored.pkl")[["host", "t", "alarm"]].rename(columns={"alarm": "m"})
L = TL.L.assign(b=lambda x: (x.t // 300 * 300).astype(int)).groupby(["host", "b"]).alarm.max().rename("l").reset_index().rename(columns={"b": "t"})
X = M.merge(L, on=["host", "t"], how="left").fillna({"l": 0})
ev = load_events()
X["near"] = 0
for e in ev.itertuples():  # 어떤 장애든 앞뒤 10분이면 '평소'에서 뺌
    X.loc[(X.host == e.host) & (X.t + 300 > e.start - 600) & (X.t < e.end + 600), "near"] = 1
rows = []
for e in ev[ev.cat.isin(METRIC_CATS)].itertuples():
    w = X[(X.host == e.host) & (X.t + 300 > e.start - 900) & (X.t <= e.start + 900)]
    if len(w):
        rows.append({"cat": e.cat, "m": w.m.max() > 0, "l": w.l.max() > 0, "both_same_time": ((w.m > 0) & (w.l > 0)).any()})
R = pd.DataFrame(rows)
R["either"] = R.m | R.l
days = (X.t.max() - X.t.min()) / 86400
N = X[X.near == 0]
fa = lambda s: round(float(s.sum() / days / X.host.nunique()), 2)
tab = pd.DataFrame({
    "감지율%": [R.m.mean(), R.l.mean(), R.either.mean(), R.both_same_time.mean()],
    "잘못 울림(1대·하루)": [fa(N.m), fa(N.l), fa((N.m + N.l) > 0), fa((N.m > 0) & (N.l > 0))],
}, index=["지표 모델만", "로그 모델만", "둘 중 하나", "둘 다 같은 5분"])
tab["감지율%"] = (tab["감지율%"] * 100).round(1)
print(f"장애 {len(R)}건 기준"); print(tab.to_string())
tab.to_csv(OUT / "combined.csv")
print(R.groupby("cat")[["m", "l", "either"]].mean().mul(100).round(0).to_string())

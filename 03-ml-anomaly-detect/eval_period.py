"""기간별(구축 11/30~12/03 · 운영 12/04~) 잘못 울림과 두 모델 결합 비교."""
import sys
import pandas as pd
from common import OUT, load_events, kst, METRIC_CATS
import train_logs as TL

LB = TL.L.assign(t=lambda x: (x.t // 300 * 300).astype(int)).groupby(["host", "t"]).alarm.max().rename("l").reset_index()
ev = load_events()
STABLE = pd.Timestamp("2026-12-04").timestamp() - 9 * 3600
out = []
for q in sys.argv[1:]:
    M = pd.read_pickle(OUT / f"metrics_scored_{q}.pkl")[["host", "t", "alarm"]].rename(columns={"alarm": "m"})
    X = M.merge(LB, on=["host", "t"], how="left").fillna({"l": 0})
    X["near"] = 0
    for e in ev.itertuples():
        X.loc[(X.host == e.host) & (X.t + 300 > e.start - 600) & (X.t < e.end + 600), "near"] = 1
    det = []
    for e in ev[ev.cat.isin(METRIC_CATS)].itertuples():
        w = X[(X.host == e.host) & (X.t + 300 > e.start - 900) & (X.t <= e.start + 900)]
        if len(w):
            det.append({"m": w.m.max() > 0, "l": w.l.max() > 0, "both": ((w.m > 0) & (w.l > 0)).any()})
    D = pd.DataFrame(det)
    for per, cond in [("구축", X.t < STABLE), ("운영", X.t >= STABLE)]:
        N = X[cond & (X.near == 0)]
        hd = len(N) * 300 / 86400  # 장비·일
        out.append({"지표기준": q, "기간": per,
                    "지표 잘못울림": round(N.m.sum() / hd, 2), "로그 잘못울림": round(N.l.sum() / hd, 2),
                    "둘다 잘못울림": round(((N.m > 0) & (N.l > 0)).sum() / hd, 3)})
    out.append({"지표기준": q, "기간": "감지율%", "지표 잘못울림": round(D.m.mean() * 100, 1),
                "로그 잘못울림": round(D.l.mean() * 100, 1), "둘다 잘못울림": round(D.both.mean() * 100, 1)})
print(pd.DataFrame(out).to_string(index=False))

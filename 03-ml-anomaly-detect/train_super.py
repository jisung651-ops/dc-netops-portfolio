"""2번째 시도: 정답표(Zabbix 장애)를 직접 배우는 지도 학습 모델 (HistGradientBoosting).

같은 특징(features.py)에 '이 5분 칸이 장애 시작 무렵인가'를 정답으로 붙여 학습한다.
채점은 지표 모델과 같게: 홀수일 · 짝수일 교차, 장애 시작 15분 전~15분 뒤에 경보가 있으면 감지.
경보 기준은 학습 쪽 평소 칸의 0.3%만 넘도록 (지표 모델 v1 과 같은 조건).
"""
import json, os
import numpy as np
import pandas as pd
import joblib
from sklearn.ensemble import HistGradientBoostingClassifier
from common import RAW, OUT, load_events, kst, METRIC_CATS
from features import base_table, fit_stats, transform, FEAT_COLS, B

Q = float(os.environ.get("Q", "0.997"))
items = pd.read_csv(RAW / "items.tsv", sep="\t")
items["k"] = items.key_.str.replace(r"\[.*", "", regex=True)
h = pd.read_csv(RAW / "hist5m.tsv.gz", sep="\t").merge(items[["itemid", "host", "k"]], on="itemid")
f, exp_links = base_table(h)
stats = fit_stats(f)
f = transform(f, stats)

ev = load_events()
f["y"] = 0; f["any_event"] = 0
for e in ev.itertuples():
    f.loc[(f.host == e.host) & (f.t + B > e.start - 600) & (f.t < e.end + 600), "any_event"] = 1
    if e.cat in METRIC_CATS:  # 장애 시작 칸 ~ 10분 뒤까지를 '장애 신호'로
        f.loc[(f.host == e.host) & (f.t + B > e.start) & (f.t < e.start + 600), "y"] = 1
f["fold"] = kst(f.t).dt.day % 2


def model():
    return HistGradientBoostingClassifier(max_iter=300, learning_rate=0.08, max_leaf_nodes=31,
                                          class_weight="balanced", random_state=0)


f["score"] = np.nan; f["thr"] = np.nan
for k in (0, 1):
    tr, te = f.fold != k, f.fold == k
    m = model().fit(f.loc[tr, FEAT_COLS], f.loc[tr, "y"])
    neg = m.predict_proba(f.loc[tr & (f.any_event == 0), FEAT_COLS])[:, 1]
    f.loc[te, "score"] = m.predict_proba(f.loc[te, FEAT_COLS])[:, 1]
    f.loc[te, "thr"] = np.quantile(neg, Q)
f["alarm"] = (f.score > f.thr).astype(int)

final = model().fit(f[FEAT_COLS], f.y)
final_thr = float(np.quantile(final.predict_proba(f.loc[f.any_event == 0, FEAT_COLS])[:, 1], Q))
joblib.dump({"model": final, "thr": final_thr, "features": FEAT_COLS, "stats": stats, "exp_links": exp_links,
             "items": items[["itemid", "host", "k"]].values.tolist(), "kind": "supervised"}, OUT / "super_model.joblib")

res = []
for e in ev[ev.cat.isin(METRIC_CATS)].itertuples():
    w = f[(f.host == e.host) & (f.t + B > e.start - 900) & (f.t <= e.start + 900)]
    if len(w):
        res.append({"cat": e.cat, "start": e.start, "detected": bool(w.alarm.max())})
res = pd.DataFrame(res)
stable = pd.Timestamp("2026-12-04").timestamp() - 9 * 3600
N = f[f.any_event == 0]
fa = lambda x: round(float(x.alarm.sum() / (len(x) * B / 86400)), 2)
summary = {"감지율% (전체)": round(res.detected.mean() * 100, 1),
           "감지율% (운영 기간 12/04~)": round(res[res.start >= stable].detected.mean() * 100, 1),
           "운영 기간 장애 수": int((res.start >= stable).sum()),
           "잘못 울림 1대·하루 (구축)": fa(N[N.t < stable]), "잘못 울림 1대·하루 (운영)": fa(N[N.t >= stable]),
           "임계값(최종)": round(final_thr, 4)}
print(json.dumps(summary, ensure_ascii=False, indent=1))
by = res.groupby("cat").detected.agg(["size", "sum"]); by["감지율"] = (by["sum"] / by["size"] * 100).round(0)
print(by.to_string())
(OUT / "super_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
by.to_csv(OUT / "super_by_category.csv")
f[["host", "t", "score", "thr", "alarm"]].to_pickle(OUT / "super_scored.pkl")

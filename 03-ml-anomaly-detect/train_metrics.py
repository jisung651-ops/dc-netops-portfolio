"""1번 모델: 지표 이상 감지 (Isolation Forest).

장비마다 5분 단위로 '평소와 얼마나 다른가'를 숫자로 만들고, 장애가 없던 시간만으로 학습한다.
날짜를 홀수일·짝수일로 나눠, 한쪽으로 학습하고 다른 쪽을 채점한다 (학습에 안 쓴 날로만 성적을 냄).
"""
import json
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from sklearn.ensemble import IsolationForest
import joblib
from common import RAW, OUT, HERE, load_events, kst, METRIC_CATS

plt.rcParams["font.family"] = "AppleGothic"
plt.rcParams["axes.unicode_minus"] = False
B = 300  # 5분

# ------------------------------------------------------------------ 1. 특징 만들기 (features.py)
import os
from features import base_table, fit_stats, transform, FEAT_COLS, BASE
Q = float(os.environ.get("Q", "0.997"))
items = pd.read_csv(RAW / "items.tsv", sep="\t")
items["k"] = items.key_.str.replace(r"\[.*", "", regex=True)
h = pd.read_csv(RAW / "hist5m.tsv.gz", sep="\t")
h = h.merge(items[["itemid", "host", "k"]], on="itemid")
f, exp_links = base_table(h)
TRAIN_FROM = os.environ.get("TRAIN_FROM")  # 예: 2026-12-04 → 구축 기간을 빼고 운영 기간만으로 학습 · 채점
TAG = os.environ.get("TAG", "")
if TRAIN_FROM:
    f = f[f.t >= pd.Timestamp(TRAIN_FROM).timestamp() - 9 * 3600].reset_index(drop=True)
stats = fit_stats(f)
f = transform(f, stats)
feat_cols = FEAT_COLS

# ------------------------------------------------------------------ 2. 정답표(장애 중인지) 붙이기
ev = load_events()
f["incident"] = 0
f["any_event"] = 0
for e in ev.itertuples():
    m = (f.host == e.host) & (f.t + B > e.start - 600) & (f.t < e.end + 600)  # 앞뒤 10분은 학습에서 뺌
    f.loc[m, "any_event"] = 1
    if e.cat in METRIC_CATS:
        f.loc[(f.host == e.host) & (f.t + B > e.start) & (f.t < e.end), "incident"] = 1

f["day"] = kst(f.t).dt.day
f["fold"] = f.day % 2

# ------------------------------------------------------------------ 3. 학습 (홀짝 날짜 교차)
f["score"] = np.nan
f["thr"] = np.nan
for k in (0, 1):
    train = f[(f.fold != k) & (f.any_event == 0)]
    m = IsolationForest(n_estimators=300, max_samples=4096, random_state=0).fit(train[feat_cols])
    thr = np.quantile(-m.score_samples(train[feat_cols]), Q)  # 평소 시간의 0.5%만 넘도록
    idx = f.fold == k
    f.loc[idx, "score"] = -m.score_samples(f.loc[idx, feat_cols])
    f.loc[idx, "thr"] = thr
f["alarm"] = (f.score > f.thr).astype(int)

# 서버에 올릴 최종 모델: 장애 없던 모든 시간으로 다시 학습
final = IsolationForest(n_estimators=300, max_samples=4096, random_state=0).fit(f.loc[f.any_event == 0, feat_cols])
final_thr = float(np.quantile(-final.score_samples(f.loc[f.any_event == 0, feat_cols]), Q))
joblib.dump({"model": final, "thr": final_thr, "features": feat_cols, "base": BASE, "stats": stats, "exp_links": exp_links,
             "items": items[["itemid", "host", "k"]].values.tolist()}, OUT / f"metrics_model{TAG}.joblib")

# ------------------------------------------------------------------ 4. 채점
res = []
for e in ev[ev.cat.isin(METRIC_CATS)].itertuples():
    w = f[(f.host == e.host) & (f.t + B > e.start - 900) & (f.t <= e.start + 900)]  # 시작 15분 전 ~ 15분 뒤
    hit = w[w.alarm == 1]
    res.append({"eventid": e.eventid, "host": e.host, "cat": e.cat, "name": e.name, "start": e.start,
                "covered": len(w) > 0, "detected": len(hit) > 0,
                "lead_min": (e.start - hit.t.min() - B) / 60 if len(hit) else np.nan})
res = pd.DataFrame(res)
res = res[res.covered]
normal = f[f.any_event == 0]
fa_per_day = normal.alarm.sum() / (len(normal) * B / 86400)  # 평소 시간 전체(장비·일)당 경보 수

by = res.groupby("cat").agg(장애수=("detected", "size"), 감지=("detected", "sum"))
by["감지율"] = (by.감지 / by.장애수 * 100).round(0)
by["먼저잡음"] = res[res.detected].groupby("cat").lead_min.apply(lambda s: int((s > 0).sum()))
by = by.fillna(0).astype({"먼저잡음": int})
summary = {
    "학습 칸(5분)": int(len(f)), "장비": int(f.host.nunique()), "특징 수": len(feat_cols),
    "장애(지표로 볼 수 있는 종류)": int(len(res)), "감지": int(res.detected.sum()),
    "감지율%": round(res.detected.mean() * 100, 1),
    "평소 시간 잘못 울림(장비 1대·하루당 횟수)": round(float(fa_per_day), 2),
    "임계값(최종 모델)": round(final_thr, 4),
}
print(json.dumps(summary, ensure_ascii=False, indent=1))
print(by.to_string())
by.to_csv(OUT / f"metrics_by_category{TAG}.csv")
res.to_csv(OUT / f"metrics_events_scored{TAG}.csv", index=False)
(OUT / f"metrics_summary{TAG}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
f[["host", "t", "score", "thr", "alarm", "incident"] + BASE].to_pickle(OUT / f"metrics_scored{TAG}.pkl")

# ------------------------------------------------------------------ 5. 그림
fig, ax = plt.subplots(figsize=(7, 3.6))
ax.barh(by.index, by.장애수, color="#ddd", label="장애 수")
ax.barh(by.index, by.감지, color="#2f6fde", label="모델이 감지")
for i, (n, d) in enumerate(zip(by.장애수, by.감지)):
    ax.text(n + 0.5, i, f"{int(d)}/{int(n)}", va="center", fontsize=9)
ax.set_title("지표 이상 감지: 장애 종류별 감지 수 (학습에 안 쓴 날짜로 채점)")
ax.legend(loc="lower right", fontsize=8)
fig.tight_layout(); fig.savefig(OUT / f"metrics_by_category{TAG}.png", dpi=150)

# 예시 그림: 12/11 밤 시험 장애(MLAG 재연결 · 링크 다운)가 있던 B-LF-1
top, t0, t1 = "B-LF-1", pd.Timestamp("2026-12-11 20:00"), pd.Timestamp("2026-12-12 01:00")
g = f[(f.host == top) & (kst(f.t) >= t0) & (kst(f.t) <= t1)]
fig, ax = plt.subplots(2, 1, figsize=(10, 5), sharex=True)
tt = kst(g.t)
ax[0].plot(tt, g.traffic, lw=1, color="#555"); ax[0].set_ylabel("트래픽 log10(bps)")
ax[1].plot(tt, g.score, lw=1, color="#2f6fde", label="이상 점수"); ax[1].plot(tt, g.thr, "--", color="#d33", lw=1, label="경보 기준")
for a in ax:
    for e in ev[(ev.host == top) & ev.cat.isin(METRIC_CATS)].itertuples():
        s, en = kst(e.start), kst(e.end)
        if t0 <= s <= t1:
            a.axvspan(s, max(en, s + pd.Timedelta(minutes=2)), color="#fbb", alpha=0.5)
ax[1].legend(fontsize=8); ax[0].set_title(f"{top} · 12/11 밤 (빨간 구간 = Zabbix 장애, 점선 넘으면 모델 경보)")
fig.tight_layout(); fig.savefig(OUT / f"metrics_timeline{TAG}.png", dpi=150)
print("그림:", OUT / f"metrics_by_category{TAG}.png", OUT / f"metrics_timeline{TAG}.png")

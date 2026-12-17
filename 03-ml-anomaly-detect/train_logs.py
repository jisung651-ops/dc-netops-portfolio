"""3번 모델: 장비 로그 분류.

(가) 장애 신호 분류기: 로그 한 줄이 '장애 근처(시작 2분 전 ~ 5분 뒤)에 나오는 말투'인지 점수를 매긴다.
    TF-IDF(단어 빈도) + 로지스틱 회귀. 어떤 단어를 위험 신호로 배웠는지 그대로 보인다.
(나) 처음 보는 로그: 학습 기간에 한 번도 없던 문장 틀이 나오면 표시한다.
지표 모델과 같이 홀수일 · 짝수일로 나눠 학습에 안 쓴 날로만 채점한다.
"""
import gzip, json, re
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score, average_precision_score
from sklearn.pipeline import make_pipeline
import joblib, os
Q = float(os.environ.get("Q", "0.99"))
from common import RAW, OUT, load_events, kst, METRIC_CATS
from logtpl import template, IPNAME, SKIP, LINE, MNEM

plt.rcParams["font.family"] = "AppleGothic"
plt.rcParams["axes.unicode_minus"] = False
LOGDIR = RAW / "logs" / "var" / "log" / "remote"

# ------------------------------------------------------------------ 1. 읽기
rows = []
for p in sorted(LOGDIR.iterdir()):
    host = re.sub(r"\.log(\.\d+\.gz)?$", "", p.name)
    host = IPNAME.get(host, host)
    if host in SKIP:
        continue
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = LINE.match(line.rstrip("\n"))
            if not m:
                continue
            rest = m.group(3)
            mm = MNEM.search(rest)
            msg = rest[mm.start():] if mm else rest
            rows.append((pd.Timestamp(m.group(1)).timestamp(), host, mm.group(0) if mm else "", msg))
L = pd.DataFrame(rows, columns=["t", "host", "mnem", "msg"]).drop_duplicates()


L["tpl"] = L.msg.map(template)
L["day"] = kst(L.t).dt.day
L["fold"] = L.day % 2

# ------------------------------------------------------------------ 2. 정답표
ev = load_events()
ev = ev[ev.cat.isin(METRIC_CATS)]
L["label"] = 0
for e in ev.itertuples():
    L.loc[(L.host == e.host) & (L.t >= e.start - 120) & (L.t <= e.start + 300), "label"] = 1

# ------------------------------------------------------------------ 3. 학습 (홀짝 교차)
def new_model():
    return make_pipeline(
        TfidfVectorizer(token_pattern=r"[A-Za-z%][A-Za-z0-9_%\-]+", ngram_range=(1, 2), min_df=2, sublinear_tf=True),
        LogisticRegression(class_weight="balanced", C=0.5, max_iter=3000))

L["score"] = np.nan; L["thr"] = np.nan; L["novel"] = 0
for k in (0, 1):
    tr, te = L.fold != k, L.fold == k
    m = new_model().fit(L.loc[tr, "tpl"], L.loc[tr, "label"])
    L.loc[te, "score"] = m.predict_proba(L.loc[te, "tpl"])[:, 1]
    neg = m.predict_proba(L.loc[tr & (L.label == 0), "tpl"])[:, 1]
    L.loc[te, "thr"] = np.quantile(neg, Q)  # 평소 로그 중 (1-Q)만 넘도록
    seen = set(L.loc[tr, "tpl"])
    L.loc[te, "novel"] = (~L.loc[te, "tpl"].isin(seen)).astype(int)
L["alarm"] = (L.score > L.thr).astype(int)

final = new_model().fit(L.tpl, L.label)
final_thr = float(np.quantile(final.predict_proba(L.loc[L.label == 0, "tpl"])[:, 1], Q))
joblib.dump({"model": final, "thr": final_thr, "known_templates": sorted(set(L.tpl))}, OUT / "logs_model.joblib")

# ------------------------------------------------------------------ 4. 채점
auc = roc_auc_score(L.label, L.score); ap = average_precision_score(L.label, L.score)
res = []
for e in ev.itertuples():
    w = L[(L.host == e.host) & (L.t >= e.start - 120) & (L.t <= e.start + 300)]
    if len(w):
        hit = w[w.alarm == 1]
        res.append({"host": e.host, "cat": e.cat, "start": e.start, "lines": len(w), "detected": len(hit) > 0,
                    "first_line": hit.sort_values("t").msg.iloc[0][:120] if len(hit) else ""})
res = pd.DataFrame(res)
by = res.groupby("cat").agg(로그있는장애=("detected", "size"), 감지=("detected", "sum"))
by["감지율"] = (by.감지 / by.로그있는장애 * 100).round(0)
normal = L[L.label == 0]
days = (L.t.max() - L.t.min()) / 86400
novel = L[L.novel == 1]
summary = {
    "로그 줄": int(len(L)), "장비": int(L.host.nunique()), "문장 틀 종류": int(L.tpl.nunique()),
    "장애 근처 줄 비율%": round(L.label.mean() * 100, 1),
    "AUC(1=완벽, 0.5=찍기)": round(float(auc), 3), "평균정밀도(찍기면 위 비율)": round(float(ap), 3),
    "로그가 있던 장애": int(len(res)), "감지": int(res.detected.sum()), "감지율%": round(res.detected.mean() * 100, 1),
    "평소 로그 잘못 표시(하루당 줄)": round(float(normal.alarm.sum() / days), 1),
    "잘못 울림(장비 1대·하루당 5분 칸)": round(float(normal[normal.alarm == 1].assign(b=normal.t // 300).groupby(["host", "b"]).size().shape[0] / days / L.host.nunique()), 2),
    "처음 보는 문장 틀(줄)": int(len(novel)), "그중 장애 근처%": round(novel.label.mean() * 100, 1) if len(novel) else 0,
}
print(json.dumps(summary, ensure_ascii=False, indent=1)); print(by.to_string())
(OUT / "logs_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
by.to_csv(OUT / "logs_by_category.csv")
res.to_csv(OUT / "logs_events_scored.csv", index=False)

# 모델이 배운 단어
vec, clf = final.named_steps["tfidfvectorizer"], final.named_steps["logisticregression"]
coef = pd.Series(clf.coef_[0], index=vec.get_feature_names_out()).sort_values()
top = pd.concat([coef.head(10), coef.tail(15)])
top.to_csv(OUT / "logs_top_words.csv", header=["가중치"])
fig, ax = plt.subplots(figsize=(7, 7))
ax.barh(top.index, top.values, color=["#999" if v < 0 else "#d33" for v in top.values])
ax.set_title("로그 모델이 배운 단어 (빨강 = 장애 신호, 회색 = 평소 말투)")
fig.tight_layout(); fig.savefig(OUT / "logs_top_words.png", dpi=150)

# 예시: 12/11 밤 B-LF-1 로그에 점수 매긴 것
ex = L[(L.host == "B-LF-1") & (kst(L.t) >= pd.Timestamp("2026-12-11 22:40")) & (kst(L.t) <= pd.Timestamp("2026-12-11 23:20"))].copy()
ex["시각"] = kst(ex.t).dt.strftime("%H:%M:%S")
ex.sort_values("t")[["시각", "score", "alarm", "novel", "msg"]].to_csv(OUT / "logs_example_B-LF-1_1211.csv", index=False)
print("그림:", OUT / "logs_top_words.png")

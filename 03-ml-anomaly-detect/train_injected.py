"""로그 모델 다시 학습 (12/13) — 정답을 Zabbix 경보 대신 '일부러 낸 장애'로.

12/12 결론: 처음 모델은 Zabbix 경보를 정답으로 배워서 규칙이 못 잡는 장애(깜빡임 · 설정 불일치)를 똑같이 못 잡았다.
여기서는 시험 스크립트가 남긴 '실제로 장애를 낸 시각 · 장비'(data/injected.csv, injected.py)를 정답으로 쓴다.

데이터: CENTRAL /var/log/remote 의 패브릭 장비 로그 (data/raw/logs_1213), 12/05 00:00 ~ (정답 모르는 Zabbix 경보 근처는 뺌)
정답 줄: 장애 낸 장비 · 맞은편 장비에서 시작 30초 전 ~ 끝 3분 뒤.  로그인 · 설정 세션 줄은 뺌 (장애를 API 로 냈다는 흔적이라 반칙).
채점 (학습에 안 쓴 것으로만)
  - 종류 하나씩 빼고 학습 → 처음 보는 종류의 장애를 잡나 (가장 엄격)
  - 장애 하나씩 빼고 학습 → 같은 종류를 본 뒤 다음 것을 잡나
  - 잘못 울림: 평소 시간을 30분 칸으로 나눠 짝수 칸으로 학습, 홀수 칸에서 셈
  - 같은 자리에 지금 실시간 모델(out/logs_model.joblib, Zabbix 정답)도 채점
"""
import gzip
import json
import re
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline

from logtpl import LINE, MNEM, NOISE, template

HERE = Path(__file__).parent
OUT = HERE / "out"
LOGDIR = HERE / "data" / "raw" / "logs_1213"
FROM = time.mktime(time.strptime("2026-12-05 00:00", "%Y-%m-%d %H:%M"))   # 운영 기간 (구축 기간 11/30~12/04 뺌)
Q = 0.995
PRE, POST, DETECT = 30, 180, 600

INV = (HERE.parent / "lab5_final_project" / "mfo" / "inventory" / "devices.yml").read_text()
ipname = {m.group(3): m.group(1) for m in re.finditer(r"name: ([\w-]+),.*platform: (nxos|eos),\s*mgmt_ip: ([\d.]+)", INV)}
fabric = set(ipname.values())

# ------------------------------------------------------------------ 1. 읽기
rows = []
for p in sorted(LOGDIR.iterdir()):
    host = re.sub(r"\.log(\.\d+(\.gz)?)?$", "", p.name)
    host = ipname.get(host, host)
    if host not in fabric:
        continue
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = LINE.match(line.rstrip("\n"))
            if not m:
                continue
            t = pd.Timestamp(m.group(1)).timestamp()
            if t < FROM:
                continue
            rest = m.group(3)
            mm = MNEM.search(rest)
            msg = rest[mm.start():] if mm else rest
            if NOISE.search(msg):
                continue
            rows.append((t, host, msg))
L = pd.DataFrame(rows, columns=["t", "host", "msg"]).drop_duplicates().sort_values("t").reset_index(drop=True)
L["tpl"] = L.msg.map(template)

F = pd.read_csv(HERE / "data" / "injected.csv")
F["devs"] = [set([d] + [x for x in str(p).split(",") if x and x != "nan"]) for d, p in zip(F.device, F.peers)]
EX = pd.read_csv(HERE / "data" / "excluded.csv")

# ------------------------------------------------------------------ 2. 정답 · 제외
L["label"], L["fault"], L["drop"] = 0, "", False
for f in F.itertuples():
    w = L.host.isin(f.devs) & (L.t >= f.start - PRE) & (L.t <= f.end + POST)
    L.loc[w, "label"] = 1
    L.loc[w, "fault"] = f.case + "@" + str(f.start)
for e in EX.itertuples():
    on = (L.host == L.host) if e.devices == "*" else L.host.isin(e.devices.split(","))
    L.loc[on & (L.t >= e.start) & (L.t <= e.end), "drop"] = True
# 정답 모르는 Zabbix 경보 근처 (12/11 시험 · MLAG 재연결 등): 장애인지 평소인지 모르니 학습 · 채점 모두에서 뺌
ZE = pd.read_csv(HERE / "data" / "events.csv")
for e in ZE[ZE.start >= FROM].itertuples():
    L.loc[(L.label == 0) & (L.host == e.host) & (L.t >= e.start - 600) & (L.t <= (e.end if e.end == e.end else e.start + 1800) + 600), "drop"] = True
L = L[~L["drop"]].copy()
L["half"] = (L.t // 1800 % 2).astype(int)          # 평소 줄: 0 = 학습, 1 = 잘못 울림 채점
normal_test = L[(L.label == 0) & (L.half == 1)]
test_hours = normal_test.groupby(normal_test.t // 1800).size().shape[0] / 2   # 홀수 30분 칸 수 / 2 = 시간
dev_days = test_hours / 24 * len(fabric)


def new_model():
    return make_pipeline(
        TfidfVectorizer(token_pattern=r"[A-Za-z%][A-Za-z0-9_%\-]+", ngram_range=(1, 2), min_df=1, sublinear_tf=True),
        LogisticRegression(class_weight="balanced", C=0.5, max_iter=3000))


def detect(score_fn, thr, f):
    w = L[L.host.isin(f.devs) & (L.t >= f.start - PRE) & (L.t <= f.start + DETECT)]
    if not len(w):
        return False, None, "", 0
    s = score_fn(w.tpl)
    hit = w[s > thr]
    if not len(hit):
        return False, None, "", len(w)
    first = hit.iloc[0]
    return True, round(first.t - f.start), first.msg[:110], len(w)


def false_alarms(score_fn, thr):
    s = score_fn(normal_test.tpl)
    a = normal_test[s > thr]
    return round(a.groupby(["host", a.t // 300]).size().shape[0] / dev_days, 2)


def holdout(group_of):
    """group_of(f) 로 묶어 한 묶음씩 빼고 학습 → 그 묶음 장애 채점"""
    res = []
    for g in sorted(set(group_of(f) for f in F.itertuples())):
        held = [f for f in F.itertuples() if group_of(f) == g]
        hold_ids = {f.case + "@" + str(f.start) for f in held}
        tr = L[~L.fault.isin(hold_ids) & ((L.label == 1) | (L.half == 0))]
        if tr.label.sum() == 0:
            continue
        m = new_model().fit(tr.tpl, tr.label)
        fn = lambda x: m.predict_proba(x)[:, 1]  # noqa: E731
        thr = float(np.quantile(fn(tr[tr.label == 0].tpl), Q))
        fa = false_alarms(fn, thr)
        for f in held:
            ok, after, msg, n = detect(fn, thr, f)
            res.append({"묶음": g, "case": f.case, "kind": f.kind, "start": time.strftime("%m-%d %H:%M", time.localtime(f.start)),
                        "로그 줄": n, "감지": ok, "몇 초 뒤": after, "첫 줄": msg, "잘못 울림(1대·하루)": fa})
    return pd.DataFrame(res)


# ------------------------------------------------------------------ 3. 채점
kind_out = holdout(lambda f: f.kind)
fault_out = holdout(lambda f: f.case + "@" + str(f.start))
old = joblib.load(OUT / "logs_model.joblib")
old_fn = lambda x: old["model"].predict_proba(x)[:, 1]  # noqa: E731
old_rows = []
for f in F.itertuples():
    ok, after, msg, n = detect(old_fn, old["thr"], f)
    old_rows.append({"case": f.case, "kind": f.kind, "start": time.strftime("%m-%d %H:%M", time.localtime(f.start)),
                     "로그 줄": n, "감지": ok, "몇 초 뒤": after, "첫 줄": msg})
old_df = pd.DataFrame(old_rows)
old_fa = false_alarms(old_fn, old["thr"])

final = new_model().fit(L[(L.label == 1) | (L.half == 0)].tpl, L[(L.label == 1) | (L.half == 0)].label)
final_thr = float(np.quantile(final.predict_proba(L[(L.label == 0) & (L.half == 0)].tpl)[:, 1], Q))
joblib.dump({"model": final, "thr": final_thr, "labels": "injected", "faults": len(F)}, OUT / "logs_injected_model.joblib")
vec, clf = final.named_steps["tfidfvectorizer"], final.named_steps["logisticregression"]
coef = pd.Series(clf.coef_[0], index=vec.get_feature_names_out()).sort_values()


def rate(d):
    return f"{int(d['감지'].sum())}/{len(d)}"


by_kind = pd.DataFrame({
    "장애 수": F.groupby("kind").size(),
    "지금 모델(Zabbix 정답)": old_df.groupby("kind").apply(rate),
    "새 모델 · 같은 종류 본 뒤": fault_out.groupby("kind").apply(rate),
    "새 모델 · 처음 보는 종류": kind_out.groupby("kind").apply(rate),
})
summary = {
    "로그 줄 (12/05~, 로그인 · 설정 세션 뺌)": int(len(L)), "장애": int(len(F)), "정답 줄": int(L.label.sum()),
    "잘못 울림 채점 시간(시간)": round(test_hours, 1),
    "지금 모델 감지": rate(old_df), "지금 모델 잘못 울림(1대·하루)": old_fa,
    "새 모델 · 장애 하나씩 빼고": rate(fault_out), "그때 잘못 울림(중앙값)": float(fault_out["잘못 울림(1대·하루)"].median()),
    "새 모델 · 종류 하나씩 빼고": rate(kind_out), "그때 잘못 울림(중앙값)_": float(kind_out["잘못 울림(1대·하루)"].median()),
    "최종 모델 기준": round(final_thr, 3),
    "장애 신호로 배운 말 (위 10)": list(coef.tail(10).index[::-1]),
}
print(json.dumps(summary, ensure_ascii=False, indent=1))
print(by_kind.to_string())
(OUT / "injected_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
by_kind.to_csv(OUT / "injected_by_kind.csv")
pd.concat([old_df.assign(모델="지금(Zabbix 정답)"), fault_out.assign(모델="새 · 장애 하나씩 빼고"),
           kind_out.assign(모델="새 · 종류 하나씩 빼고")]).to_csv(OUT / "injected_by_fault.csv", index=False)

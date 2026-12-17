"""지표 모델 특징 계산 — 학습(맥)과 실시간 감지(CENTRAL)가 같이 쓴다.

입력 h: itemid · t(5분 칸 시작) · avg_v · max_v · min_v 에 host · k(키 앞부분)를 붙인 표.
"""
import numpy as np
import pandas as pd

B = 300
BASE = ["traffic", "errors", "links_down", "bgp_down", "rtt_ms", "loss", "cpu", "ospf", "nve", "evpn", "vni_down", "nodata"]
GOOD = {"ospf", "nve", "evpn"}                                          # 많을수록 좋은 값: 줄어든 쪽만 본다
COUNTS = {"links_down", "bgp_down", "ospf", "nve", "evpn", "vni_down"}  # 개수 값: '몇 개 달라졌나' 그대로
NOISY = ("traffic", "rtt_ms", "cpu", "errors")                          # 평소에도 흔들리는 값: 급변만 쓴다
FEAT_COLS = [f"{c}_{s}" for c in BASE for s in ("lvl", "chg") if not (s == "lvl" and c in NOISY)]
KOR = {"traffic": "트래픽", "errors": "에러·폐기", "links_down": "링크 다운", "bgp_down": "BGP 끊김", "rtt_ms": "응답 시간",
       "loss": "ping 손실", "cpu": "CPU", "ospf": "OSPF 이웃", "nve": "NVE 피어", "evpn": "EVPN 세션", "vni_down": "VNI 다운",
       "nodata": "수집 끊김"}


def base_table(h: pd.DataFrame, t_from=None, t_to=None, exp_links=None) -> pd.DataFrame:
    """5분 칸마다 장비별 기본 값 12가지. 빈 칸은 '데이터 없음'으로 채운다."""
    def agg(k, col, how):
        return h[h.k == k].groupby(["host", "t"])[col].agg(how)
    st = h[h.k == "net.if.status"].assign(down=lambda x: (x.max_v > 1).astype(int))   # 1=up, 2 이상=다운 계열
    bg = h[h.k == "mfo.bgp.peer.state"].assign(down=lambda x: (x.min_v != 6).astype(int))  # 6=Established
    err = pd.concat([agg(k, "avg_v", "sum") for k in ["net.if.in.errors", "net.if.out.errors", "net.if.in.discards", "net.if.out.discards"]], axis=1).sum(axis=1)
    f = pd.concat({
        "traffic": np.log10(1 + agg("net.if.in", "avg_v", "sum").add(agg("net.if.out", "avg_v", "sum"), fill_value=0)),
        "errors": np.log1p(err),
        "links_down": st.groupby(["host", "t"]).down.sum(),
        "links_seen": st.groupby(["host", "t"]).down.count(),
        "bgp_down": bg.groupby(["host", "t"]).down.sum(),
        "rtt_ms": agg("icmppingsec", "avg_v", "mean") * 1000,
        "loss": agg("icmppingloss", "max_v", "max"),
        "cpu": agg("system.cpu.util", "max_v", "max"),
        "ospf": agg("mfo.underlay.ospf.full", "min_v", "min"),
        "nve": agg("mfo.overlay.nve.peers", "min_v", "min"),
        "evpn": agg("mfo.overlay.evpn.up", "min_v", "min"),
        "vni_down": agg("mfo.overlay.vni.down", "max_v", "max"),
    }, axis=1).reset_index()
    rows = []
    hosts = sorted(set(f.host) | set(exp_links or {}))
    for host in hosts:
        g = f[f.host == host]
        a = t_from if t_from is not None else g.t.min()
        b = t_to if t_to is not None else g.t.max()
        g = pd.DataFrame({"t": np.arange(a, b + B, B)}).merge(g.drop(columns="host"), on="t", how="left")
        g["host"] = host
        exp = (exp_links or {}).get(host)
        if exp is None:
            exp = g["links_seen"].median() if g["links_seen"].notna().any() else 0
        g["nodata"] = 1 - (g["links_seen"].fillna(0) / exp).clip(0, 1) if exp else g["rtt_ms"].isna().astype(float)
        g["loss"] = g["loss"].fillna(100)  # ping 값도 없으면 응답 없음으로 봄
        g = g.ffill(limit=3)
        rows.append((host, exp, g))
    out = pd.concat([g for _, _, g in rows], ignore_index=True)
    return out, {h_: float(e) for h_, e, _ in rows}


def fit_stats(f: pd.DataFrame) -> dict:
    """장비별 기준값: 값마다 (중앙값, 폭)."""
    stats = {}
    for host, g in f.groupby("host"):
        s = {}
        for c in BASE:
            x = g[c].astype(float)
            med = x.median()
            iqr = x.quantile(0.75) - x.quantile(0.25)
            if c in COUNTS:
                scale = 0.5
            else:
                scale = iqr if iqr and iqr > 0 else (abs(med) * 0.1 + 1e-3 if med == med else 1)
            s[c] = (float(med) if med == med else 0.0, float(scale))
        stats[host] = s
    return stats


def transform(f: pd.DataFrame, stats: dict) -> pd.DataFrame:
    """기준값 대비 차이(수준 _lvl)와 직전 1시간 대비 변화(급변 _chg)."""
    out = []
    for host, g in f.groupby("host"):
        if host not in stats:
            continue
        g = g.sort_values("t").copy()
        for c in BASE:
            x = g[c].astype(float)
            med, scale = stats[host][c]
            roll = x.shift(1).rolling(12, min_periods=3).median()
            lvl = ((x - med) / scale).fillna(0).clip(-50, 50)
            chg = ((x - roll) / scale).fillna(0).clip(-50, 50)
            if c in GOOD:
                lvl, chg = lvl.clip(upper=0), chg.clip(upper=0)
            elif c in COUNTS:
                lvl, chg = lvl.clip(lower=0), chg.clip(lower=0)
            g[f"{c}_lvl"], g[f"{c}_chg"] = lvl, chg
        out.append(g)
    return pd.concat(out, ignore_index=True)


def explain(row: pd.Series, k: int = 3) -> str:
    """점수가 높은 이유: 가장 크게 벗어난 특징 k개를 쉬운 말로."""
    vals = {c: row[c] for c in FEAT_COLS if abs(row[c]) >= 2}
    top = sorted(vals.items(), key=lambda kv: -abs(kv[1]))[:k]
    parts = []
    for c, v in top:
        base, kind = c.rsplit("_", 1)
        word = "급변" if kind == "chg" else "평소와 다름"
        if base in COUNTS:
            n = abs(v) * 0.5
            parts.append(f"{KOR[base]} {'+' if v > 0 else '-'}{n:g}개 ({word})")
        else:
            parts.append(f"{KOR[base]} {word} ({v:+.0f})")
    return ", ".join(parts) or "여러 값이 조금씩 벗어남"

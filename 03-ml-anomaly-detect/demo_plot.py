"""시연 구간 그림: ML 점수 · 트래픽 · ping 손실을 한 시간축에. 사용: ZBX_TOKEN=... python demo_plot.py <시작 HH:MM> <끝 HH:MM> [날짜 2026-12-12]"""
import os, sys, time
import pandas as pd, requests
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import joblib
from pathlib import Path

plt.rcParams["font.family"] = "AppleGothic"; plt.rcParams["axes.unicode_minus"] = False
HERE = Path(__file__).parent
URL = "http://10.99.34.111/zabbix/api_jsonrpc.php"; TOK = os.environ["ZBX_TOKEN"]
day = sys.argv[3] if len(sys.argv) > 3 else "2026-12-12"
t0 = int(pd.Timestamp(f"{day} {sys.argv[1]}").timestamp() - 9 * 3600)
t1 = int(pd.Timestamp(f"{day} {sys.argv[2]}").timestamp() - 9 * 3600)


def api(m, p):
    return requests.post(URL, json={"jsonrpc": "2.0", "method": m, "params": p, "id": 1},
                         headers={"Authorization": f"Bearer {TOK}"}, timeout=60).json()["result"]


def series(host, key=None, name_like=None):
    f = {"host": host, "output": ["itemid", "value_type", "name"]}
    if key: f["filter"] = {"key_": key}
    if name_like: f["search"] = {"name": name_like}
    it = api("item.get", f)[0]
    h = api("history.get", {"itemids": it["itemid"], "history": int(it["value_type"]), "time_from": t0, "time_till": t1, "sortfield": "clock"})
    return pd.Series([float(x["value"]) for x in h], index=pd.to_datetime([int(x["clock"]) for x in h], unit="s") + pd.Timedelta(hours=9))


thr = joblib.load(HERE / "out" / "metrics_model.joblib")["thr"]
fig, ax = plt.subplots(3, 1, figsize=(11, 7.5), sharex=True)
for d, c in (("B-LF-1", "#2f6fde"), ("B-SP-1", "#e8590c")):
    s = series("ML-DETECT", f"ml.m.score[{d}]"); ax[0].plot(s.index, s.values, color=c, lw=1.4, label=d)
ax[0].axhline(thr, ls="--", color="#d33", lw=1, label="경보 기준"); ax[0].set_ylabel("ML 지표 이상 점수"); ax[0].legend(fontsize=8, loc="upper left")
a = series("B-LF-1", name_like="Ethernet1(TO-B-SP-1): Bits sent"); ax[1].plot(a.index, a.values / 1e6, color="#2f6fde", label="B-LF-1 Ethernet1 송신")
b = series("B-SP-1", name_like="(TO-B-LF-1): Bits received"); ax[1].plot(b.index, b.values / 1e6, color="#e8590c", label="B-SP-1 → B-LF-1 포트 수신")
ax[1].set_ylabel("트래픽 (Mbps)"); ax[1].legend(fontsize=8, loc="upper left")
l = series("B-SP-1", key="icmppingloss"); ax[2].step(l.index, l.values, where="post", color="#555"); ax[2].set_ylabel("B-SP-1 ping 손실 %")
ev = [("21:20:58", "대량 ping 시작"), ("21:28:28", "ML 경보 (Zabbix)"), ("21:29:04", "캔버스 자동 진단"), ("21:30:52", "ping 멈춤"), ("21:34:29", "ML 경보 해소")]
lo, hi = ax[0].get_ylim()
for i, (t, txt) in enumerate(ev):
    x = pd.Timestamp(f"{day} {t}")
    for k in ax: k.axvline(x, color="#999", lw=0.8, ls=":")
    ax[0].text(x, lo + (hi - lo) * (0.92 - 0.11 * i), " " + txt, fontsize=8, va="top", ha="left", color="#333",
               bbox=dict(facecolor="white", edgecolor="none", alpha=0.8, pad=1))
ax[0].set_title("작은 모델 시연 (12/12) — 규칙 없는 트래픽 급증을 ML 점수가 잡고, 캔버스가 자동 진단", pad=8)
fig.tight_layout(); out = HERE / "demo" / "M1_점수_그래프.png"; fig.savefig(out, dpi=150); print("그림", out)

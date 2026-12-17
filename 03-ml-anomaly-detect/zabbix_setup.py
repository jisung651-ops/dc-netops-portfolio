"""Zabbix 에 ML-DETECT 호스트 · 항목 · 트리거 만들기 (있으면 건너뜀). 사용: ZBX_TOKEN=... python zabbix_setup.py

장비 31대마다
  ml.m.score[장비] (지표 이상 점수) · ml.m.why[장비] (이유)
  ml.l.score[장비] (로그 점수)     · ml.l.why[장비] (그 로그 문장)
트리거: 점수 > 기준 이면 'ML: <장비> 지표 이상' / 'ML: <장비> 이상 로그' (보통, 5번 연속 기준 아래면 해소)
"""
import os, sys
import joblib, requests
from pathlib import Path

HERE = Path(__file__).parent
URL = os.environ.get("ZBX_URL", "http://10.99.34.111/zabbix/api_jsonrpc.php")
TOKEN = os.environ["ZBX_TOKEN"]
H = "ML-DETECT"


def api(method, params):
    r = requests.post(URL, json={"jsonrpc": "2.0", "method": method, "params": params, "id": 1},
                      headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60).json()
    if "error" in r:
        raise RuntimeError(f"{method}: {r['error']}")
    return r["result"]


M = joblib.load(HERE / "out" / "metrics_model.joblib")
L = joblib.load(HERE / "out" / "logs_model.joblib")
devices = sorted({h for _, h, _ in M["items"]})

g = api("hostgroup.get", {"filter": {"name": ["ML 감지"]}})
gid = g[0]["groupid"] if g else api("hostgroup.create", {"name": "ML 감지"})["groupids"][0]
macros = [{"macro": "{$ML.M.THR}", "value": f"{M['thr']:.4f}", "description": "지표 모델 경보 기준 (lab7 학습값)"},
          {"macro": "{$ML.L.THR}", "value": f"{L['thr']:.4f}", "description": "로그 모델 경보 기준 (lab7 학습값)"}]
h = api("host.get", {"filter": {"host": [H]}})
if h:
    hid = h[0]["hostid"]
    api("host.update", {"hostid": hid, "macros": macros})
else:
    hid = api("host.create", {"host": H, "name": H, "groups": [{"groupid": gid}], "macros": macros,
                              "description": "lab7 작은 모델(지표 Isolation Forest · 로그 분류)이 1분마다 보내는 이상 점수. 보내는 곳: CENTRAL /opt/mldetect"})["hostids"][0]
have = {i["key_"] for i in api("item.get", {"hostids": hid, "output": ["key_"]})}

items = [("ml.alive", "ML 감지기 살아 있음", 3)]
for d in devices:
    items += [(f"ml.m.score[{d}]", f"{d}: 지표 이상 점수", 0), (f"ml.m.why[{d}]", f"{d}: 지표 이상 이유", 4),
              (f"ml.l.score[{d}]", f"{d}: 로그 이상 점수", 0), (f"ml.l.why[{d}]", f"{d}: 이상 로그 문장", 4)]
new = [{"hostid": hid, "key_": k, "name": n, "type": 2, "value_type": vt, "history": "7d",
        "trends": "365d" if vt == 0 else "0"} for k, n, vt in items if k not in have]
for i in range(0, len(new), 50):
    api("item.create", new[i:i + 50])
print("항목 새로 만듦", len(new), "/ 전체", len(items))

have_t = {t["description"] for t in api("trigger.get", {"hostids": hid, "output": ["description"]})}
trig = [{"description": "ML 감지기 멈춤 (3분 동안 값 없음)", "expression": f"nodata(/{H}/ml.alive,180)=1", "priority": 2}]
for d in devices:
    for kind, word, thr in (("m", "지표 이상", "{$ML.M.THR}"), ("l", "이상 로그", "{$ML.L.THR}")):
        s, w = f"/{H}/ml.{kind}.score[{d}]", f"/{H}/ml.{kind}.why[{d}]"
        trig.append({
            "description": f"ML: {d} {word} — {{ITEM.LASTVALUE2}}",
            "expression": f"last({s})>{thr} and length(last({w}))>0",
            "recovery_mode": 1, "recovery_expression": f"max({s},#5)<={thr}",
            "priority": 3, "manual_close": 1,
            "opdata": "점수 {ITEM.LASTVALUE1}",
            "comments": "lab7 작은 모델이 '평소와 다르다'고 본 것. 틀릴 수 있으니 장비 · Zabbix 근거로 확인할 것.",
        })
new_t = [t for t in trig if t["description"] not in have_t]
for i in range(0, len(new_t), 30):
    api("trigger.create", new_t[i:i + 30])
print("트리거 새로 만듦", len(new_t), "/ 전체", len(trig))

"""실시간 감지기 (CENTRAL /opt/mldetect 에서 systemd 로 돎).

1분마다:
  1) 지표: Zabbix DB 에서 최근 75분 값을 읽어 5분 칸 15개로 묶고, 가장 최근 칸의 이상 점수를 매긴다.
  2) 로그: /var/log/remote/*.log 에 새로 들어온 줄에 점수를 매기고, 장비별 최근 5분 최고 점수를 낸다.
  3) 점수와 이유를 Zabbix 호스트 ML-DETECT 의 trapper 항목으로 보낸다 (Zabbix sender 규약 직접 구현).
Zabbix · 장비 설정은 바꾸지 않는다. DB 는 읽기만 한다.
"""
import json, os, socket, struct, sys, time, traceback
from collections import defaultdict, deque
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pymysql

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from features import base_table, transform, explain, B  # noqa: E402
from logtpl import split_line, template, IPNAME, SKIP, NOISE   # noqa: E402

DB = dict(host="127.0.0.1", user=os.environ.get("ZBX_DB_USER", "zabbix"), password=os.environ.get("ZBX_DB_PASS", "CHANGE_ME"), database="zabbix")
ZBX = ("127.0.0.1", 10051)
ZHOST = "ML-DETECT"
LOGDIR = Path("/var/log/remote")
STATE = HERE / "state.json"
STATUS = HERE / "status.json"

M = joblib.load(HERE / "metrics_model.joblib")
LM = joblib.load(HERE / "logs_model.joblib")
# 그림자 모드 (12/13): 일부러 낸 장애를 정답으로 다시 배운 로그 모델. Zabbix 에는 안 보내고 shadow.jsonl 에만 남긴다
SM = joblib.load(HERE / "logs_injected_model.joblib") if (HERE / "logs_injected_model.joblib").exists() else None
SHADOW = HERE / "shadow.jsonl"
ITEMS = pd.DataFrame(M["items"], columns=["itemid", "host", "k"])
HOSTS = sorted(set(ITEMS.host))
IDS = ",".join(str(int(i)) for i in ITEMS.itemid)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ------------------------------------------------------------------ Zabbix sender
def send(values):
    """values: [(key, value)] → ML-DETECT 항목. 응답의 processed/failed 를 돌려준다."""
    now = int(time.time())
    body = json.dumps({"request": "sender data", "data": [
        {"host": ZHOST, "key": k, "value": str(v), "clock": now} for k, v in values]}).encode()
    pkt = b"ZBXD\x01" + struct.pack("<II", len(body), 0) + body
    with socket.create_connection(ZBX, timeout=10) as s:
        s.sendall(pkt)
        head = s.recv(13)
        n = struct.unpack("<I", head[5:9])[0]
        data = b""
        while len(data) < n:
            data += s.recv(n - len(data))
    return json.loads(data).get("info", "")


# ------------------------------------------------------------------ 지표
def metric_scores(now):
    t_to = (now - B) // 1  # 가장 최근 칸 시작 (지금부터 5분 전)
    since = now - 15 * B
    sql = (f"SELECT itemid, clock, value FROM history_uint WHERE itemid IN ({IDS}) AND clock >= {since} "
           f"UNION ALL SELECT itemid, clock, value FROM history WHERE itemid IN ({IDS}) AND clock >= {since}")
    con = pymysql.connect(**DB)
    try:
        raw = pd.read_sql(sql, con)
    finally:
        con.close()
    raw["t"] = now - ((now - raw.clock) // B + 1) * B  # 지금 기준으로 5분씩 거꾸로 칸 나눔
    h = raw.groupby(["itemid", "t"]).value.agg(avg_v="mean", max_v="max", min_v="min").reset_index()
    h = h.merge(ITEMS, on="itemid")
    f, _ = base_table(h, t_from=now - 15 * B, t_to=t_to, exp_links=M["exp_links"])
    f = transform(f, M["stats"])
    last = f[f.t == t_to].set_index("host")
    sc = -M["model"].score_samples(last[M["features"]])
    out = {}
    for host, s in zip(last.index, sc):
        out[host] = (float(s), explain(last.loc[host]) if s > M["thr"] else "")
    return out


# ------------------------------------------------------------------ 로그
class LogTail:
    def __init__(self):
        st = json.loads(STATE.read_text()) if STATE.exists() else {}
        self.pos = st.get("pos", {})
        self.recent = defaultdict(deque)  # host → (시각, 점수, 메시지)
        self.first = not self.pos  # 처음엔 끝에서 시작 (지난 로그는 안 읽음)

    def poll(self, now):
        lines = []
        for p in LOGDIR.glob("*.log"):
            host = IPNAME.get(p.stem, p.stem)
            if host in SKIP or host.startswith("MGMT-SRV") or host not in HOSTS:
                continue
            ino_size = p.stat()
            key = str(p)
            ino, off = self.pos.get(key, [ino_size.st_ino, ino_size.st_size if self.first else 0])
            if ino != ino_size.st_ino or ino_size.st_size < off:  # 로그 회전
                ino, off = ino_size.st_ino, 0
            with open(p, "rb") as fh:
                fh.seek(off)
                chunk = fh.read(2_000_000)
                cut = chunk.rfind(b"\n") + 1
                off += cut
            self.pos[key] = [ino, off]
            for line in chunk[:cut].decode("utf-8", "replace").splitlines():
                r = split_line(line)
                if r:
                    lines.append((host, r[1]))
        self.first = False
        STATE.write_text(json.dumps({"pos": self.pos}))
        if lines:
            tpls = [template(m) for _, m in lines]
            pr = LM["model"].predict_proba(tpls)[:, 1]
            for (host, msg), s in zip(lines, pr):
                self.recent[host].append((now, float(s), msg))
            if SM:
                try:
                    ps = SM["model"].predict_proba(tpls)[:, 1]
                    with open(SHADOW, "a") as f:
                        for (host, msg), s, s2 in zip(lines, pr, ps):
                            s2 = 0.0 if NOISE.search(msg) else float(s2)
                            if s > LM["thr"] or s2 > SM["thr"]:
                                f.write(json.dumps({"t": now, "host": host, "old": round(float(s), 3), "new": round(s2, 3),
                                                    "old_alarm": bool(s > LM["thr"]), "new_alarm": bool(s2 > SM["thr"]), "msg": msg[:160]},
                                                   ensure_ascii=False) + "\n")
                except Exception:
                    log("그림자 오류", traceback.format_exc(limit=1))
        out = {}
        for host in HOSTS:
            q = self.recent[host]
            while q and q[0][0] < now - B:
                q.popleft()
            if q:
                t, s, msg = max(q, key=lambda x: x[1])
                out[host] = (s, msg[:200] if s > LM["thr"] else "")
            else:
                out[host] = (0.0, "")
        return out, len(lines)


def main():
    tail = LogTail()
    log("시작", len(HOSTS), "대, 지표 기준", round(M["thr"], 3), "로그 기준", round(LM["thr"], 3))
    while True:
        t0 = time.time()
        now = int(t0)
        vals, status = [("ml.alive", 1)], {"time": now}
        try:
            ms = metric_scores(now)
            for host, (s, why) in ms.items():
                vals += [(f"ml.m.score[{host}]", round(s, 4)), (f"ml.m.why[{host}]", why)]
            status["metric_alarm"] = {h: w for h, (s, w) in ms.items() if w}
        except Exception:
            log("지표 오류", traceback.format_exc(limit=2))
        try:
            ls, n = tail.poll(now)
            for host, (s, why) in ls.items():
                vals += [(f"ml.l.score[{host}]", round(s, 4)), (f"ml.l.why[{host}]", why)]
            status["log_lines"] = n
            status["log_alarm"] = {h: w for h, (s, w) in ls.items() if w}
        except Exception:
            log("로그 오류", traceback.format_exc(limit=2))
        try:
            info = send(vals)
            status["sender"] = info
        except Exception as e:
            log("전송 오류", e)
        status["took"] = round(time.time() - t0, 2)
        STATUS.write_text(json.dumps(status, ensure_ascii=False, indent=1))
        if status.get("metric_alarm") or status.get("log_alarm"):
            log("경보", json.dumps({k: status.get(k) for k in ("metric_alarm", "log_alarm")}, ensure_ascii=False)[:500])
        time.sleep(max(5, 60 - (time.time() - t0)))


if __name__ == "__main__":
    main()

"""정기 리포트 — 하루 · 한 주 동안 패브릭과 컨트롤러에 무슨 일이 있었는지 HTML 한 장으로.

  패브릭마다  장비 가용률 · 최고 CPU (Prometheus), 울린 경보, 지금 준수 상태, 변경 · 요청 · 초기화 · 자동 백업,
              엔드포인트 수와 이동
  컨트롤러    작업(실패 목록), 로그인(성공 · 실패), 바깥 보관 결과, 디스크

<플랫폼>/reports/<id>.html (+ .json 요약) 으로 남기고 keep 개만 둔다. 감시 서비스가 정한 시각에 만들고,
알림 설정(웹훅 · 메일)으로 요약을 보낸다 — 메일에는 HTML 리포트를 본문으로 넣는다. 인쇄하면 PDF 로 저장된다.
"""
import html
import json
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import __version__, system

DEFAULT = {"daily": True, "weekly": True, "hour": 7, "weekday": 0, "send": True, "keep": 60}
PERIODS = {"daily": ("일간", 86400), "weekly": ("주간", 7 * 86400)}
ID_RE = re.compile(r"^\d{8}-\d{6}-(daily|weekly)$")
PROM = "http://127.0.0.1:9090"
QUIET = ("check", "backup.auto")               # 변경 목록에는 넣지 않고 따로 셈
_TH = threading.Lock()


def _dir():
    d = system.root() / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get():
    return {**DEFAULT, **system._jread(system.root() / "report.json", {})}


def put(b):
    c = {"daily": bool(b.get("daily")), "weekly": bool(b.get("weekly")), "send": bool(b.get("send", True)),
         "hour": int(b.get("hour") if b.get("hour") not in (None, "") else 7),
         "weekday": int(b.get("weekday") if b.get("weekday") not in (None, "") else 0), "keep": int(b.get("keep") or 60)}
    if not (0 <= c["hour"] <= 23 and 0 <= c["weekday"] <= 6 and 1 <= c["keep"] <= 365):
        raise ValueError("시각 0~23 · 요일 0(월)~6(일) · 남길 개수 1~365")
    system._jwrite(system.root() / "report.json", c)
    return c


# ---- 자료 모으기
def _prom(q, prom=PROM):
    try:
        with urllib.request.urlopen(f"{prom}/api/v1/query?query=" + urllib.parse.quote(q), timeout=10) as r:
            return (json.loads(r.read()).get("data") or {}).get("result") or []
    except Exception:
        return None


def _in(ts, t0, t1):
    """'%Y-%m-%d %H:%M:%S' 문자열 또는 epoch 가 [t0, t1) 안인지"""
    if isinstance(ts, (int, float)):
        return t0 <= ts < t1
    try:
        v = time.mktime(time.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return False
    return t0 <= v < t1


def _jsonl(p, limit=20000):
    p = Path(p)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(errors="replace").splitlines()[-limit:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _fabric(name, fab, t0, t1, prom):
    from .fabric import endpoints, policy
    span = f"{max(60, int(t1 - t0))}s"
    f = {"name": name, "devices": len(fab.devices), "prom": True}
    up = _prom(f'avg_over_time(labkit_device_up{{fabric="{name}"}}[{span}])', prom)
    cpu = _prom(f'max_over_time(labkit_cpu_used_percent{{fabric="{name}"}}[{span}])', prom)
    al = _prom(f'max_over_time(ALERTS{{alertstate="firing",fabric="{name}"}}[{span}])', prom)
    if up is None:
        f["prom"] = False
    devs = {d.name: {"up": None, "cpu": None} for d in fab.devices}
    for r in up or []:
        dn = r["metric"].get("device")
        if dn in devs:
            devs[dn]["up"] = round(float(r["value"][1]) * 100, 2)
    for r in cpu or []:
        dn = r["metric"].get("device")
        if dn in devs:
            devs[dn]["cpu"] = round(float(r["value"][1]))
    f["device_rows"] = devs
    f["alerts"] = sorted({(r["metric"].get("alertname", "?"), r["metric"].get("severity", ""),
                           " ".join(r["metric"].get(k, "") for k in ("device", "ifname", "peer") if r["metric"].get(k)))
                          for r in al or []})
    hist = [h for h in policy.history(name, 5000) if _in(h.get("time"), t0, t1)]
    f["changes"] = [{"time": h.get("time"), "action": h.get("action"), "who": h.get("who", ""), "result": h.get("result", ""),
                     "note": h.get("label") or h.get("mode") or h.get("request") or ""}
                    for h in hist if h.get("action") not in QUIET][:40]
    f["auto_backups"] = sum(1 for h in hist if h.get("action") == "backup.auto")
    f["resets"] = sum(1 for h in hist if h.get("action") == "baseline.reset")
    lc = policy.last_check(name)
    f["compliance"] = {"time": lc.get("time"), "ok": lc.get("result") == "ok",
                       "drift": [k for k, v in (lc.get("devices") or {}).items() if not v.get("ok")]} if lc else None
    reqs = [r for r in policy.requests(name, 500) if _in(r.get("time"), t0, t1)]
    f["requests"] = {}
    for r in reqs:
        f["requests"][r.get("status", "?")] = f["requests"].get(r.get("status", "?"), 0) + 1
    try:
        tb = endpoints.table(name)
    except Exception:
        tb = {}
    f["endpoints"] = {"total": len(tb), "active": sum(1 for e in tb.values() if t1 - e.get("last", 0) < 900),
                      "moves": sum(1 for m in _jsonl(policy.state_dir(name) / "endpoint_moves.jsonl") if _in(m.get("time"), t0, t1))}
    bad = bool(f["alerts"]) or (f["compliance"] and not f["compliance"]["ok"]) or \
        any(v["up"] is not None and v["up"] < 99 for v in devs.values())
    f["grade"] = "warn" if bad else "ok"
    return f


def _platform(t0, t1):
    from . import offsite
    root = system.root()
    jobs = []
    for p in (root / "jobs").glob("*.json") if (root / "jobs").is_dir() else []:
        try:
            j = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if _in(j.get("started") or 0, t0, t1):
            jobs.append(j)
    failed = [{"kind": j.get("kind"), "target": j.get("target"), "error": str((j.get("result") or {}).get("error") or "")[:160],
               "time": time.strftime("%m-%d %H:%M", time.localtime(j.get("started") or 0))}
              for j in sorted(jobs, key=lambda x: x.get("started") or 0) if j.get("state") == "failed"]
    logins = {}
    for e in _jsonl(root / "audit.jsonl"):
        if e.get("path") == "/api/login" and _in(e.get("time"), t0, t1):
            k = "ok" if e.get("status") == 200 else "fail"
            logins[k] = logins.get(k, 0) + 1
    du = shutil.disk_usage(str(system.VAR if system.VAR.exists() else root))
    st = offsite.state()
    off = {k: {"ok": v.get("ok"), "last_ok": v.get("last_ok"), "error": v.get("error", "")} for k, v in st.items()}
    return {"jobs": len(jobs), "failed": failed, "logins": logins, "offsite": off,
            "disk": round(du.used * 100 / du.total), "grade": "warn" if failed or any(v["ok"] is False for v in off.values()) else "ok"}


def build(period="daily", now=None, prom=PROM):
    from .fabric import policy, store
    if period not in PERIODS:
        raise ValueError("daily · weekly 중 하나")
    t1 = now or time.time()
    t0 = t1 - PERIODS[period][1]
    fabs = []
    for name in store.names():
        try:
            fab, _ = store.load(name)
        except Exception:
            continue
        if policy.built(name):
            fabs.append(_fabric(name, fab, t0, t1, prom))
    plat = _platform(t0, t1)
    return {"id": time.strftime("%Y%m%d-%H%M%S", time.localtime(t1)) + f"-{period}", "period": period,
            "from": time.strftime("%Y-%m-%d %H:%M", time.localtime(t0)), "to": time.strftime("%Y-%m-%d %H:%M", time.localtime(t1)),
            "version": __version__, "fabrics": fabs, "platform": plat,
            "grade": "warn" if plat["grade"] == "warn" or any(f["grade"] == "warn" for f in fabs) else "ok"}


# ---- HTML
CSS = """
body{font:13px/1.5 -apple-system,"Segoe UI","Noto Sans KR","Apple SD Gothic Neo",sans-serif;color:#1d2433;margin:0;background:#f4f6fa;word-break:keep-all}
main{max-width:900px;margin:0 auto;padding:28px 32px;background:#fff}
h1{font-size:20px;margin:0 0 2px}h2{font-size:15px;margin:26px 0 8px;padding-bottom:4px;border-bottom:2px solid #e3e8f0;display:flex;gap:8px;align-items:center}
h3{font-size:13px;margin:14px 0 6px;color:#4a5568}.muted{color:#6b7385}.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px}
table{border-collapse:collapse;width:100%;margin:4px 0 8px}th,td{text-align:left;padding:5px 8px;border-bottom:1px solid #e9edf3;vertical-align:top}
th{font-size:11px;color:#6b7385;font-weight:600;background:#f7f9fc}td.r,th.r{text-align:right}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:14px 0}.tile{border:1px solid #e3e8f0;border-radius:8px;padding:10px 12px}
.tile b{display:block;font-size:20px}.tile span{font-size:11px;color:#6b7385}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;font-weight:600}.ok{background:#e3f6ec;color:#0f7a4b}.warn{background:#fff3dc;color:#9a6200}.bad{background:#fde7e7;color:#b42323}
.none{color:#8a93a5;font-style:italic}footer{margin-top:28px;color:#8a93a5;font-size:11px}
@media print{body{background:#fff}main{padding:0;max-width:none}h2{break-after:avoid}table{break-inside:auto}tr{break-inside:avoid}}
"""


def _e(x):
    return html.escape(str(x if x is not None else ""))


def _pct(v):
    return "-" if v is None else f"{v:g}%"


def _pill(ok, yes="정상", no="확인 필요"):
    return f'<span class="pill {"ok" if ok else "warn"}">{_e(yes if ok else no)}</span>'


ACT = {"tenant.apply": "테넌트 적용", "remediate": "의도대로 맞추기", "baseline.save": "기준점 저장", "baseline.reset": "랩 초기화",
       "baseline.delete": "기준점 지우기", "image": "이미지 교체", "rma": "장비 교체", "up": "짓기", "import": "가져오기",
       "reapply": "설정 다시 적용", "backup": "백업", "request.reject": "요청 거절"}


REQ = {"pending": "대기", "applying": "적용 중", "applied": "적용됨", "rejected": "거절", "stale": "만료", "failed": "실패"}


def render(r):
    label = PERIODS[r["period"]][0]
    fabs, pl = r["fabrics"], r["platform"]
    n_alert = sum(len(f["alerts"]) for f in fabs)
    n_chg = sum(len(f["changes"]) for f in fabs)
    tiles = [(len(fabs), "패브릭"), (n_alert, "울린 경보"), (n_chg, "변경"), (len(pl["failed"]), "실패한 작업")]
    o = [f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>labkit {label} 리포트 {_e(r["to"][:10])}</title>'
         f'<style>{CSS}</style></head><body><main>',
         f'<h1>labkit {label} 운영 리포트 {_pill(r["grade"] == "ok", "문제 없음", "확인할 것 있음")}</h1>',
         f'<div class="muted">{_e(r["from"])} ~ {_e(r["to"])} · labkit {_e(r["version"])}</div>',
         '<div class="tiles">' + "".join(f'<div class="tile"><b>{v}</b><span>{_e(t)}</span></div>' for v, t in tiles) + "</div>"]
    if not fabs:
        o.append('<p class="none">지어 본 패브릭이 없습니다.</p>')
    for f in fabs:
        c = f["compliance"]
        o.append(f'<h2>{_e(f["name"])} {_pill(f["grade"] == "ok")}</h2>')
        comp = (_pill(c["ok"], "준수", "어긋남") + f' <span class="muted mono">{_e(c["time"])}</span>'
                + (f' · {_e(", ".join(c["drift"]))}' if c["drift"] else "")) if c else '<span class="none">점검 기록 없음</span>'
        rq = " · ".join(f"{REQ.get(k, k)} {v}" for k, v in sorted(f["requests"].items())) or "없음"
        ep = f["endpoints"]
        o.append(f'<table><tr><th>준수</th><td>{comp}</td><th>변경 요청</th><td>{_e(rq)}</td></tr>'
                 f'<tr><th>자동 백업</th><td>{f["auto_backups"]}번 (설정이 바뀐 때만)</td><th>랩 초기화</th><td>{f["resets"]}번</td></tr>'
                 f'<tr><th>엔드포인트</th><td>{ep["active"]} 활성 / {ep["total"]}</td><th>이동</th><td>{ep["moves"]}번</td></tr></table>')
        o.append("<h3>장비</h3>")
        if not f["prom"]:
            o.append('<p class="none">관제(Prometheus)에 닿지 않아 가용률 · CPU 를 뺐습니다.</p>')
        o.append('<table><tr><th>장비</th><th class="r">가용률</th><th class="r">최고 CPU</th></tr>' + "".join(
            f'<tr><td class="mono">{_e(dn)}</td><td class="r">{_pct(v["up"])}</td><td class="r">{_pct(v["cpu"])}</td></tr>' for dn, v in f["device_rows"].items()) + "</table>")
        o.append("<h3>울린 경보</h3>")
        o.append('<table><tr><th>경보</th><th>등급</th><th>어디</th></tr>' + "".join(
            f'<tr><td>{_e(a)}</td><td>{_e(s)}</td><td class="mono">{_e(w)}</td></tr>' for a, s, w in f["alerts"]) + "</table>"
                 if f["alerts"] else '<p class="none">없음</p>')
        o.append("<h3>변경</h3>")
        o.append('<table><tr><th>시각</th><th>무엇</th><th>누가</th><th>결과</th></tr>' + "".join(
            f'<tr><td class="mono">{_e(str(h["time"])[5:16])}</td><td>{_e(ACT.get(h["action"], h["action"]))}'
            f'{" · " + _e(h["note"]) if h["note"] else ""}</td><td>{_e(h["who"])}</td><td>{_e(h["result"])}</td></tr>'
            for h in f["changes"]) + "</table>" if f["changes"] else '<p class="none">없음</p>')
    o.append(f'<h2>컨트롤러 {_pill(pl["grade"] == "ok")}</h2>')
    lg = pl["logins"]
    off = " · ".join(f'{k.upper()} {"성공 " + _e(v["last_ok"] or "") if v["ok"] else "실패: " + _e(v["error"][:80])}'
                     for k, v in pl["offsite"].items()) or "설정 안 함"
    o.append(f'<table><tr><th>작업</th><td>{pl["jobs"]}개 · 실패 {len(pl["failed"])}</td><th>로그인</th>'
             f'<td>성공 {lg.get("ok", 0)} · 실패 {lg.get("fail", 0)}</td></tr>'
             f'<tr><th>바깥 보관</th><td>{off}</td><th>디스크</th><td>{pl["disk"]}%</td></tr></table>')
    if pl["failed"]:
        o.append('<h3>실패한 작업</h3><table><tr><th>시각</th><th>작업</th><th>대상</th><th>까닭</th></tr>' + "".join(
            f'<tr><td class="mono">{_e(j["time"])}</td><td class="mono">{_e(j["kind"])}</td><td>{_e(j["target"])}</td><td>{_e(j["error"])}</td></tr>'
            for j in pl["failed"]) + "</table>")
    o.append(f'<footer>labkit 이 {_e(r["to"])} 에 만든 리포트입니다. 브라우저에서 인쇄하면 PDF 로 저장할 수 있습니다.</footer></main></body></html>')
    return "\n".join(o)


def summary_text(r):
    label = PERIODS[r["period"]][0]
    lines = [f"labkit {label} 리포트 {r['from']} ~ {r['to']} — {'문제 없음' if r['grade'] == 'ok' else '확인할 것 있음'}"]
    for f in r["fabrics"]:
        c = f["compliance"]
        lines.append(f"· {f['name']}: 경보 {len(f['alerts'])} · 변경 {len(f['changes'])} · "
                     f"{'준수' if c and c['ok'] else '어긋남' if c else '점검 없음'}")
    pl = r["platform"]
    lines.append(f"· 컨트롤러: 작업 {pl['jobs']} (실패 {len(pl['failed'])}) · 디스크 {pl['disk']}%")
    lines.append("전체 내용은 포털 관제 → 리포트에서 봅니다.")
    return "\n".join(lines)


# ---- 남기기 · 목록
def make(period="daily", send=False, now=None, prom=PROM):
    r = build(period, now, prom)
    d = _dir()
    (d / f"{r['id']}.html").write_text(render(r))
    meta = {k: r[k] for k in ("id", "period", "from", "to", "grade")}
    meta.update(fabrics=len(r["fabrics"]), alerts=sum(len(f["alerts"]) for f in r["fabrics"]),
                changes=sum(len(f["changes"]) for f in r["fabrics"]), failed=len(r["platform"]["failed"]))
    system._jwrite(d / f"{r['id']}.json", meta, mode=0o640)
    keep = get()["keep"]
    for p in sorted(d.glob("*.json"))[:-keep]:
        p.unlink(missing_ok=True)
        p.with_suffix(".html").unlink(missing_ok=True)
    if send:
        system.notify(f"{PERIODS[period][0]} 리포트 {r['to'][:10]}", summary_text(r), "info", force=True,
                      html=(d / f"{r['id']}.html").read_text())
    return meta


def listing():
    out = []
    for p in sorted(_dir().glob("*.json"), reverse=True):
        try:
            out.append(json.loads(p.read_text()))
        except ValueError:
            pass
    return out


def page(rid):
    if not ID_RE.match(rid or ""):
        raise ValueError("리포트 id 형식이 아님")
    p = _dir() / f"{rid}.html"
    if not p.exists():
        raise ValueError("리포트 없음")
    return p.read_text()


def delete(rid):
    if not ID_RE.match(rid or ""):
        raise ValueError("리포트 id 형식이 아님")
    for ext in (".html", ".json"):
        (_dir() / f"{rid}{ext}").unlink(missing_ok=True)


def due(now=None):
    """만들 때가 된 주기 목록"""
    now = now or time.time()
    c, lt = get(), time.localtime(now)
    if lt.tm_hour < c["hour"]:
        return []
    today = time.strftime("%Y%m%d", lt)
    have = {(m["id"][:8], m["period"]) for m in listing()}
    out = []
    if c["daily"] and (today, "daily") not in have:
        out.append("daily")
    if c["weekly"] and lt.tm_wday == c["weekday"] and (today, "weekly") not in have:
        out.append("weekly")
    return out


def tick():
    """감시 서비스 주기마다: 정한 시각이 지났고 오늘 것이 없으면 만들어 보냄 (뒤에서)"""
    kinds = due()
    if not kinds or not _TH.acquire(blocking=False):
        return

    def go():
        try:
            for k in kinds:
                m = make(k, send=get()["send"])
                print(f"labkit-monitor: {PERIODS[k][0]} 리포트 {m['id']}", flush=True)
        except Exception as e:
            print(f"labkit-monitor: 리포트 {e}", flush=True)
        finally:
            _TH.release()
    threading.Thread(target=go, daemon=True).start()

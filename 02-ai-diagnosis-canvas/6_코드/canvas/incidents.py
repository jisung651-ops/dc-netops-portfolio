"""경보 묶기 · 사건(티켓) 관리 (12/13)

Zabbix 장애 하나하나가 아니라 '사건' 단위로 본다. 한 장애에서 여러 경보가 터지면(링크 다운 → OSPF 감소 → BGP …) 하나로 묶고,
대표 경보(가장 아래 층에서 가장 먼저 뜬 것)를 고른다. 진단 · 조치 · 해결 상태를 사건에 붙여 티켓처럼 관리한다.

묶는 규칙 (마지막 경보로부터 15분 안에 뜬 새 경보가)
  - 같은 장비 · 토폴로지로 바로 연결된 장비 (underlay · peer · dci)
  - BGP 경보면 상대 IP 의 장비도 같은 사건 장비로 본다 (ip_owner)
  - 같은 사이트의 오버레이(NVE · VNI) 경보끼리, 같은 사이트의 '응답 없음' 끼리
"""
import json
import re
import threading
import time

import netlib as nl

FILE = nl.BASE / "runs" / "incidents.json"
WINDOW = 900
KEEP = 300
lock = threading.Lock()

LAYERS = [(4, "ML", r"^ML"),
          (1, "감지", r"^\[감지\]"),                     # lab6 규칙 밖 감지 (signals.py) — 깜빡임 · 협상 오류 · 손실/지연
          (0, "장비", r"Unavailable by ICMP|No SNMP data|SNMP.*unavailable|응답 없음"),
          (1, "링크", r"Link down"),
          (1, "설정", r"drift|^변경|배포 뒤|보호 동작"),
          (2, "라우팅", r"OSPF|BGP|PIM"),
          (3, "오버레이", r"NVE|VNI|Overlay|EVPN|VXLAN")]
OPEN = ("열림", "조사 중", "조사 끝", "조치 대기", "조치 중")


def layer(name):
    for rank, label, rx in LAYERS:
        if re.search(rx, name, re.I):
            return rank, label
    return 5, "기타"


_static = {}


def _topo():
    if not _static:
        adj, site = {}, {}
        for l in nl._yaml("topology.yml")["links"]:
            if l.get("kind") in ("underlay", "peer", "dci"):
                adj.setdefault(l["a"], set()).add(l["b"])
                adj.setdefault(l["b"], set()).add(l["a"])
        for d in nl.devices():
            site[d["name"]] = d.get("site", "")
        _static.update(adj=adj, site=site)
    return _static["adj"], _static["site"]


def devs_of(p):
    host, name = p["host"], p["name"]
    if p.get("devs"):                                      # lab6 감지 신호는 양 끝 장비를 직접 준다
        return set(p["devs"])
    out = set()
    m = re.match(r"ML: (\S+)", name)
    out.add(m.group(1) if host == "ML-DETECT" and m else host)
    m = re.search(r"BGP peer (\d+\.\d+\.\d+\.\d+)", name)
    if m:
        try:
            out |= {o["device"] for o in nl.ip_owner(m.group(1)) if o.get("device") and not o["device"].startswith("(")}
        except Exception:
            pass
    return out


def load():
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return []


def save(incs):
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(incs[-KEEP:], ensure_ascii=False, indent=1))
    tmp.replace(FILE)


def _related(p, inc, adj, site):
    pd, idv = set(p["devs"]), set(inc["devices"])
    if pd & idv or any(adj.get(x, set()) & idv for x in pd):
        return True
    p_site = {site.get(x) for x in pd} - {"", None}
    i_site = {site.get(x) for x in idv} - {"", None}
    if not (p_site & i_site):
        return False
    labels = {q["label"] for q in inc["problems"].values()}
    vx = any(re.search(r"Vxlan|nve", q["name"], re.I) for q in inc["problems"].values())
    if p["label"] == "오버레이" and ("오버레이" in labels or vx):
        return True
    return p["label"] == "장비" and "장비" in labels


def _retitle(inc):
    ps = list(inc["problems"].values())
    root = min(ps, key=lambda q: (q["rank"], q["clock"]))
    inc["root"] = root["eventid"]
    n_dev = len(inc["devices"])
    inc["title"] = f"{root['host'] if root['host'] != 'ML-DETECT' else root['devs'][0]} — {root['name']}"[:110]
    inc["summary"] = f"경보 {len(ps)}건 · 장비 {n_dev}대 · " + " → ".join(dict.fromkeys(q["label"] for q in sorted(ps, key=lambda q: q["clock"])))
    inc["sev"] = max(q["sev"] for q in ps)


def poll(problems):
    """현재 Zabbix 장애로 사건을 갱신한다. 새로 묶인 (사건, 장애) 목록을 돌려준다 (Zabbix 메모용)."""
    adj, site = _topo()
    now = time.time()
    open_ids = {p["eventid"] for p in problems}
    added = []
    with lock:
        incs = load()
        known = {e for i in incs for e in i["problems"]}
        changed = False
        for inc in incs:                                   # 해결 표시
            if inc["state"] not in OPEN:
                continue
            for e, q in inc["problems"].items():
                if not q.get("resolved") and e not in open_ids:
                    q["resolved"] = int(now)
                    changed = True
            # ML 경보는 참고 근거: 규칙 경보가 있으면 그것만으로 해결을 판정한다 (ML 로그 경보는 10분쯤 남음)
            ps = list(inc["problems"].values())
            rule = [q for q in ps if q.get("label") != "ML"] or ps
            if all(q.get("resolved") for q in rule):
                ml_open = sum(1 for q in ps if not q.get("resolved"))
                inc["state"] = "해결"
                inc["resolved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                inc["log"].append(f"{time.strftime('%H:%M:%S')} 경보 모두 해소 → 해결" + (f" (ML 참고 경보 {ml_open}건은 아직 열림)" if ml_open else ""))
                changed = True
        for p in sorted((p for p in problems if p["eventid"] not in known), key=lambda p: (p["clock"], p["eventid"])):
            rank, label = layer(p["name"])
            q = {k: p[k] for k in ("eventid", "host", "name", "severity", "sev", "clock", "since")}
            if p.get("source"):
                q["source"] = p["source"]
            q.update(rank=rank, label=label, devs=sorted(devs_of(p)))
            cands = [i for i in incs if i["state"] in OPEN and 0 <= p["clock"] - i["t_last"] <= WINDOW and _related(q, i, adj, site)]
            if cands:
                inc = max(cands, key=lambda i: i["t_last"])
                inc["log"].append(f"{time.strftime('%H:%M:%S')} 경보 묶음: {q['host']} {q['name'][:60]}")
            else:
                day = time.strftime("%m%d")
                n = sum(1 for i in incs if i["id"].startswith(f"INC-{day}-")) + 1
                inc = {"id": f"INC-{day}-{n:03d}", "created": time.strftime("%Y-%m-%d %H:%M:%S"), "t0": p["clock"], "t_last": p["clock"],
                       "state": "열림", "devices": [], "problems": {}, "run": None, "log": [f"{time.strftime('%H:%M:%S')} 사건 열림"]}
                incs.append(inc)
            inc["problems"][p["eventid"]] = q
            inc["devices"] = sorted(set(inc["devices"]) | set(q["devs"]))
            inc["t_last"] = max(inc["t_last"], p["clock"])
            inc["t_added"] = int(now)
            _retitle(inc)
            added.append((inc["id"], p["eventid"]))
            changed = True
        if changed:
            save(incs)
    return added


def get(iid):
    return next((i for i in load() if i["id"] == iid), None)


def update(iid, fn):
    with lock:
        incs = load()
        inc = next((i for i in incs if i["id"] == iid), None)
        if inc is None:
            raise ValueError("없는 사건")
        fn(inc)
        save(incs)
        return inc


def of_event(eventid):
    return next((i for i in reversed(load()) if eventid in i["problems"]), None)

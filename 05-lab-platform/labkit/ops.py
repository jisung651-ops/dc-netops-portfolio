"""운영 보조 (AI 없이 규칙으로): 경보 → 사건 묶기, 수집 데이터 상태.

  incidents(경보, 로그)   같은 원인에서 나온 경보를 사건 하나로 묶고, 원인 후보 · 관련 로그 · 확인 순서를 붙인다
  quality(상태, 대상, …)  수집이 늦거나 실패한 장비, Prometheus 수집 대상, syslog · 백업 · 점검이 언제였는지

묶는 규칙 (위가 먼저):
  1. 장비 응답 없음          → 그 장비 + 그 장비를 이웃으로 둔 BGP · 링크 경보 + 같은 패브릭 VTEP 모자람
  2. 패브릭 링크 다운         → 같은 두 장비 사이 BGP 끊김 · 반대쪽 링크 다운 · 같은 패브릭 VTEP 모자람
  3. 링크는 살아 있는 BGP 끊김 → 두 장비 사이 언더레이 · EVPN 을 한 사건으로
  4. 설정이 의도와 다름       → 패브릭마다 하나 (같은 장비의 호스트 포트 다운도 같이)
  5. 나머지                  → 경보 하나가 사건 하나 (이상 감지 규칙은 kind=anomaly 로 따로 표시)
"""
import hashlib
import re
import time
from datetime import datetime, timezone

SEV_RANK = {"critical": 0, "warning": 1, "info": 2}
# 수집기 · 컨트롤러 자신의 NX-API 호출마다 찍히는 줄 (show 만 해도 나옴). 사건의 관련 로그에서는 뺀다.
NOISE = re.compile(r"VSHD_SYSLOG_CONFIG_I: Configured from vty by \S+ on nginx")

CHECKS = {
    "device": ["관리망 ping · API(443) 응답", "PNETLab 에서 노드가 켜져 있는지, 콘솔에 부팅 메시지가 있는지",
               "CPU · 메모리가 높았는지 (관제 대시보드)", "최근 변경 이력 · 백업 비교"],
    "link": ["양쪽 포트 상태 (show interface)", "PNETLab 링크 연결", "양쪽 장비 로그에서 링크 다운 시각",
             "BGP 가 같은 시각에 끊겼는지"],
    "bgp": ["두 장비의 언더레이 주소 ping", "BGP 이웃 설정 · AS 번호 (준수 점검)", "장비 로그의 BGP 알림 (hold timer · notification)"],
    "drift": ["준수 탭에서 빠진 줄 · 의도에 없는 것", "변경 이력 · 장비 로그의 'Configured from' 줄로 누가 바꿨는지",
              "의도대로 맞추기(미리 보기 → 승인)"],
    "anomaly": ["관제 대시보드에서 1시간 추이 (언제부터 벗어났는지)", "같은 시각 변경 이력 · 전후 비교",
                "엔드포인트 이동 기록 · 장비 로그", "경로 분석으로 영향 받는 호스트 사이 확인"],
    "other": ["경보 내용의 장비 상태", "관제 대시보드 추이"],
}


def _ts(s):
    """Prometheus activeAt(RFC3339) → epoch"""
    if not s:
        return time.time()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")[:26] + ("+00:00" if s.endswith("Z") else "")).timestamp()
    except ValueError:
        try:
            return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            return time.time()


def _iid(*parts):
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:10]


def incidents(alerts, logs=(), now=None):
    """alerts: Prometheus /api/v1/alerts 의 data.alerts. logs: 수집기 로그 [{time, fabric, device, sev, msg}]"""
    now = now or time.time()
    al = [a for a in alerts if a.get("state") == "firing"]
    for a in al:
        a["_t"] = _ts(a.get("activeAt"))
    used, out = set(), []

    def L(a, k):
        return (a.get("labels") or {}).get(k, "")

    def make(kind, fabric, title, root, members, devices):
        for m in members:
            used.add(id(m))
        sev = min((L(m, "severity") for m in members), key=lambda s: SEV_RANK.get(s, 9))
        start = min(m["_t"] for m in members)
        devs = sorted(set(devices))
        rel = [l for l in logs if l.get("fabric") == fabric and l.get("device") in devs
               and start - 300 <= l.get("time", 0) <= now and not NOISE.search(l.get("msg", ""))][:30]
        out.append({"id": _iid(kind, fabric, *devs), "kind": kind, "fabric": fabric, "title": title,
                    "severity": sev, "root": root, "devices": devs, "started": start,
                    "alerts": [{"name": L(m, "alertname"), "device": L(m, "device"), "severity": L(m, "severity"),
                                "summary": (m.get("annotations") or {}).get("summary", ""), "since": m["_t"]}
                               for m in sorted(members, key=lambda m: m["_t"])],
                    "logs": rel, "checks": CHECKS[kind]})

    def free(pred):
        return [a for a in al if id(a) not in used and pred(a)]

    # 1. 장비 응답 없음
    for a in free(lambda a: L(a, "alertname") == "DeviceUnreachable"):
        if id(a) in used:
            continue
        f, d = L(a, "fabric"), L(a, "device")
        mem = [a] + free(lambda b: b is not a and L(b, "fabric") == f and (
            L(b, "device") == d or L(b, "peer_name") == d or L(b, "peer") == d or L(b, "alertname") == "VtepPeerMissing"))
        make("device", f, f"{d} 응답 없음", f"{d} 장비 (API 무응답)", mem, [d])

    # 2. 패브릭 링크 다운
    for a in free(lambda a: L(a, "alertname") == "FabricLinkDown"):
        if id(a) in used:
            continue
        f, d, p = L(a, "fabric"), L(a, "device"), L(a, "peer")
        pair = {d, p}
        mem = [a] + free(lambda b: b is not a and L(b, "fabric") == f and (
            (L(b, "alertname") in ("FabricLinkDown", "BgpSessionDown") and {L(b, "device"), L(b, "peer_name") or L(b, "peer")} == pair)
            or L(b, "alertname") == "VtepPeerMissing"))
        make("link", f, f"링크 다운 {d} {L(a, 'interface')} ↔ {p}", f"{d} {L(a, 'interface')} ↔ {p} 링크", mem, sorted(pair))

    # 3. 링크는 살아 있는 BGP 끊김 (두 장비 사이 하나로)
    for a in free(lambda a: L(a, "alertname") == "BgpSessionDown"):
        if id(a) in used:
            continue
        f, pair = L(a, "fabric"), {L(a, "device"), L(a, "peer_name")}
        mem = [a] + free(lambda b: b is not a and L(b, "fabric") == f and L(b, "alertname") == "BgpSessionDown"
                         and {L(b, "device"), L(b, "peer_name")} == pair)
        afis = sorted({L(m, "afi") for m in mem})
        make("bgp", f, f"BGP 끊김 {' ↔ '.join(sorted(pair))} ({', '.join(afis)})", "BGP 세션 (링크는 살아 있음)",
             mem, sorted(pair))

    # 4. 설정 드리프트 (패브릭마다)
    for f in sorted({L(a, "fabric") for a in free(lambda a: L(a, "alertname") == "ConfigDrift")}):
        mem = free(lambda b: L(b, "alertname") == "ConfigDrift" and L(b, "fabric") == f)
        devs = [L(m, "device") for m in mem]
        # 같은 장비의 호스트 포트 다운은 손으로 바꾼 설정(shutdown 등) 탓일 가능성이 큼 → 같은 사건
        ports = free(lambda b: L(b, "alertname") == "HostPortDown" and L(b, "fabric") == f and L(b, "device") in devs)
        title = f"설정이 의도와 다름 ({', '.join(sorted(devs))})" + (f" · 포트 다운 {len(ports)}" if ports else "")
        make("drift", f, title, "손으로 바꾼 설정 또는 적용 실패" + (" — 포트가 같이 내려감" if ports else ""), mem + ports, devs)

    # 5. 나머지
    for a in free(lambda a: True):
        if id(a) in used:
            continue
        an = L(a, "kind") == "anomaly"
        make("anomaly" if an else "other", L(a, "fabric"), (a.get("annotations") or {}).get("summary") or L(a, "alertname"),
             ("기준선에서 벗어남: " if an else "") + L(a, "alertname"), [a], [L(a, "device")] if L(a, "device") else [])

    out.sort(key=lambda i: (SEV_RANK.get(i["severity"], 9), -i["started"]))
    return out


def quality(state, targets=(), history=None, logs=(), now=None, interval=30, gnmi=None):
    """수집 데이터 상태. state: 수집기 /state, targets: Prometheus activeTargets, history: {패브릭: 변경 이력},
    logs: 최근 syslog (장비마다 마지막 수신 시각), gnmi: gNMI 값이 들어오는 (패브릭, 장비) 집합 (None = 모름)"""
    now = now or time.time()
    last_log = {}
    for l in logs:
        k = (l.get("fabric"), l.get("device"))
        last_log[k] = max(last_log.get(k, 0), l.get("time", 0))
    rows, fabs = [], {}
    for fname, f in state.items():
        if fname.startswith("_"):
            continue
        hist = (history or {}).get(fname) or []
        last = lambda act: next((h.get("time") for h in hist if h.get("action") == act), None)
        fabs[fname] = {"snapshot_age": round(now - f.get("time", now)), "last_check": last("check"),
                       "last_backup": next((h.get("time") for h in hist if h.get("action", "").startswith("backup")), None)}
        for dn, d in sorted((f.get("devices") or {}).items()):
            age = round(now - d.get("time", now))
            st = "ok"
            if not d.get("up"):
                st = "bad"
            elif age > 3 * interval or d.get("seconds", 0) > interval:
                st = "warn"
            rows.append({"fabric": fname, "device": dn, "status": st, "age": age, "seconds": d.get("seconds"),
                         "error": d.get("error", ""), "mgmt": d.get("mgmt"),
                         "syslog_age": round(now - last_log[(fname, dn)]) if (fname, dn) in last_log else None,
                         "gnmi": None if gnmi is None else (fname, dn) in gnmi})
    tg = [{"job": (t.get("labels") or {}).get("job", ""), "url": t.get("scrapeUrl", ""), "health": t.get("health", ""),
           "last": t.get("lastScrape", ""), "error": t.get("lastError", ""),
           "duration": round(float(t.get("lastScrapeDuration") or 0), 3)} for t in targets]
    return {"devices": rows, "fabrics": fabs, "targets": tg,
            "ok": all(r["status"] == "ok" for r in rows) and all(t["health"] == "up" for t in tg)}

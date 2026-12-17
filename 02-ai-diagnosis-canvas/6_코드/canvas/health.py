"""데이터 품질 점검 (12/13) — Zabbix 값 중 믿기 어려운 것을 찾는다. Zabbix 는 조회(.get)만.

찾는 것
  - 미지원: 항목이 '지원 안 함' 상태 (SNMP OID 없음 · 스크립트 오류 등)
  - 수집 끊김: 숫자 항목의 마지막 값이 주기의 3배(최소 15분)보다 오래됨
  - 말이 안 되는 값: 포트 트래픽이 링크 속도의 1.2배보다 큼 (재기동 뒤 카운터가 깨진 경우 등)
  - 카운터 0 고정: 포트가 up 이고 반대 방향은 흐르는데, 한쪽이 최근 2시간 내내 0
결과는 data/health.json → netmcp data_health 도구 · 캔버스 화면 · 진단 프롬프트가 읽는다.
"""
import json
import re
import time

import netlib as nl

KIND = {"unsupported": "미지원", "stale": "수집 끊김", "absurd": "말이 안 되는 값", "stuck": "카운터 0 고정"}
SKIP_HOSTS = {"ML-DETECT"}
NUMERIC = {"0", "3"}
NO_STALE_TYPES = {"2", "17"}          # trapper · SNMP trap 은 값이 올 때만 들어옴


def _sec(delay: str) -> int:
    m = re.fullmatch(r"(\d+)([smhdw]?)", (delay or "").strip())
    if not m or m.group(1) == "0":
        return 600
    return int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[m.group(2)]


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def check() -> dict:
    z = nl.zbx()
    hosts = {h["hostid"]: h["host"] for h in z.call("host.get", {"output": ["hostid", "host"], "monitored_hosts": True})
             if h["host"] not in SKIP_HOSTS}
    items = z.call("item.get", {"output": ["itemid", "hostid", "name", "key_", "lastclock", "lastvalue", "prevvalue", "delay",
                                           "state", "error", "type", "value_type", "units"],
                                "hostids": list(hosts), "monitored": True, "filter": {"status": "0"},
                                "selectPreprocessing": ["type", "params"]})
    now = time.time()
    issues = []

    def add(it, kind, detail):
        issues.append({"host": hosts[it["hostid"]], "item": it["name"][:90], "itemid": it["itemid"], "kind": KIND[kind], "detail": " ".join(str(detail).split())})

    ports = {}                                      # (hostid, 'Interface Ethernet1/1(...)') → {역할: 항목}
    for it in items:
        if it["state"] == "1":
            add(it, "unsupported", (it.get("error") or "")[:120])
            continue
        if it["value_type"] in NUMERIC and it["type"] not in NO_STALE_TYPES and int(it["lastclock"] or 0) > 0:
            pp = {p["type"]: p["params"] for p in it.get("preprocessing", [])}
            if "19" not in pp:                       # '바뀔 때만 저장' 은 오래돼도 정상
                lim = max(3 * _sec(it["delay"]), 900)
                if "20" in pp:                       # 바뀔 때만 + 주기적 저장(heartbeat)
                    lim = max(lim, int(_sec(pp["20"]) * 1.5))
                age = now - int(it["lastclock"])
                if age > lim:
                    add(it, "stale", f"마지막 값 {time.strftime('%m-%d %H:%M', time.localtime(int(it['lastclock'])))} ({int(age // 60)}분 전)")
        if it["name"].startswith("Interface ") and ":" in it["name"]:
            port, what = it["name"].split(":", 1)
            what = what.lower()
            role = ("in" if "bits received" in what else "out" if "bits sent" in what else
                    "speed" if what.strip() == "speed" else "status" if "operational status" in what else None)
            if role:
                ports.setdefault((it["hostid"], port), {})[role] = it

    linked = {}                                     # 토폴로지에 상대 장비가 있는 포트만 '0 고정' 을 본다 (빈 포트 수신 0 · 루프백 송신 0 은 정상)
    for l in nl._yaml("topology.yml")["links"]:
        if l.get("kind") != "mgmt":
            linked[(l["a"], l.get("a_port", "").lower())] = l["b"]
            linked[(l["b"], l.get("b_port", "").lower())] = l["a"]
    for (hid, port), p in ports.items():
        ifname = re.sub(r"^Interface\s+", "", port).split("(")[0].strip().lower()
        speed = _num(p.get("speed", {}).get("lastvalue"))
        for role in ("in", "out"):
            v = _num(p.get(role, {}).get("lastvalue"))
            if v is None:
                continue
            lim = speed * 1.2 if speed else 1e11
            if v > lim:
                add(p[role], "absurd", f"{v / 1e9:,.1f} Gbps (링크 속도 {speed / 1e9 if speed else '?'} Gbps) — 카운터가 깨졌을 수 있음")
        if p.get("status", {}).get("lastvalue") != "1" or (hosts[hid], ifname) not in linked:
            continue
        for a, b in (("out", "in"), ("in", "out")):
            ia, ib = p.get(a), p.get(b)
            if not ia or not ib:
                continue
            if _num(ia["lastvalue"]) == 0 and _num(ia["prevvalue"]) == 0 and (_num(ib["lastvalue"]) or 0) > 0:
                ha = z.call("history.get", {"itemids": [ia["itemid"]], "history": int(ia["value_type"]), "time_from": int(now - 7200), "output": ["value"]})
                hb = z.call("history.get", {"itemids": [ib["itemid"]], "history": int(ib["value_type"]), "time_from": int(now - 7200), "output": ["value"]})
                if len(ha) >= 4 and max(float(x["value"]) for x in ha) == 0 and hb and max(float(x["value"]) for x in hb) > 0:
                    add(ia, "stuck", f"상대 {linked[(hosts[hid], ifname)]} 와 연결된 포트가 up · 반대 방향은 흐르는데 2시간 내내 0 ({len(ha)}개 값)")

    by_kind, by_host = {}, {}
    for i in issues:
        by_kind[i["kind"]] = by_kind.get(i["kind"], 0) + 1
        by_host[i["host"]] = by_host.get(i["host"], 0) + 1
    order = {"말이 안 되는 값": 0, "카운터 0 고정": 1, "수집 끊김": 2, "미지원": 3}
    issues.sort(key=lambda i: (order[i["kind"]], i["host"]))
    return {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "items": len(items), "hosts": len(hosts),
            "summary": {"by_kind": by_kind, "by_host": dict(sorted(by_host.items(), key=lambda x: -x[1]))}, "issues": issues}


def refresh() -> dict:
    h = check()
    tmp = nl.HEALTH.with_suffix(".tmp")
    tmp.write_text(json.dumps(h, ensure_ascii=False, indent=1))
    tmp.replace(nl.HEALTH)
    return h


def for_devices(devs) -> list[str]:
    """진단 프롬프트에 넣을 짧은 경고 (해당 장비만, 수집 끊김·미지원은 개수만)."""
    if not nl.HEALTH.exists():
        return []
    h = json.loads(nl.HEALTH.read_text())
    out, n = [], {}
    for i in h["issues"]:
        if i["host"] not in devs:
            continue
        if i["kind"] in ("말이 안 되는 값", "카운터 0 고정"):
            out.append(f"{i['host']} {i['item']}: {i['kind']} — {i['detail']}")
        else:
            n[(i["host"], i["kind"])] = n.get((i["host"], i["kind"]), 0) + 1
    out += [f"{h_} {k} 항목 {c}개" for (h_, k), c in n.items()]
    return out[:12]


if __name__ == "__main__":
    r = refresh()
    print(json.dumps({k: r[k] for k in ("at", "items", "hosts", "summary")}, ensure_ascii=False, indent=1))
    for i in r["issues"][:40]:
        print(i["kind"], i["host"], i["item"], "|", i["detail"])

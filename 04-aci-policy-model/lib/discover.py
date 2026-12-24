"""8-8 트래픽으로 계약 추천 (Policy Discovery — Secure Workload · Illumio · ACI 'permit-all 로 두고 배우기').

입력: 흐름 기록 목록 dict(src, dst, proto, dport, count)
      — 새 연결만 (TCP SYN · UDP 첫 패킷 · ICMP echo). 출처는 tcpdump · sFlow · NetFlow 무엇이든.
출력:
  - EPG 쌍별 관찰 서비스 (최장 일치로 분류, 어느 EPG 에도 안 맞으면 외부)
  - 지금 정책과 비교: 계약 있음·통신 있음 / 통신 있는데 계약 없음(whitelist 면 끊김) / 계약 있는데 통신 없음(안 쓰는 계약)
  - 적게 본 흐름(min_count 미만)은 '검토 필요'로 따로 — 자동으로 열지 않음
  - 추천 계약을 넣은 정책 초안 (impact.py 로 바로 비교 가능)
"""
import copy
import ipaddress

import compile as C


def classify(m, t, ip):
    a = ipaddress.ip_address(ip)
    best, plen = None, -1
    for e in m.epgs(t):
        for p in m.epg_prefixes(t, e):
            n = ipaddress.ip_network(p)
            if a in n and n.prefixlen > plen:
                best, plen = e, n.prefixlen
    return best


def aggregate(m, t, flows):
    """{(src_epg, dst_epg, proto, port): {count, sources}} — 같은 EPG 안은 뺌"""
    out = {}
    for f in flows:
        s, d = classify(m, t, f["src"]), classify(m, t, f["dst"])
        if s is None or d is None or s == d:
            continue
        port = f.get("dport") if f["proto"] in ("tcp", "udp") else None
        k = (s, d, f["proto"], port)
        v = out.setdefault(k, {"count": 0, "sources": set()})
        v["count"] += f.get("count", 1)
        v["sources"].add(f["src"])
    return out


def compare(m, t, agg, min_count=3):
    rows = []
    for (s, d, proto, port), v in sorted(agg.items(), key=lambda x: (x[0][0], x[0][1], x[0][2], x[0][3] or 0)):
        why = C.allowed(m, t, s, d, proto, port)
        state = "허용됨" if why else ("검토 필요 (적게 봄)" if v["count"] < min_count else "계약 없음 → 끊김")
        rows.append(dict(src=s, dst=d, svc=proto + (f"/{port}" if port else ""), count=v["count"],
                         sources=len(v["sources"]), contracts=why, state=state))
    seen = {(s, d) for (s, d, _, _) in agg}
    unused = []
    for c in m.pol[t].get("contracts") or []:
        cons, prov = C._side(m, t, c["consumer"]), C._side(m, t, c["provider"])
        used = any((a, b) in seen for a in cons for b in prov if a != b)
        if not used:
            unused.append(c["name"])
    return rows, unused


def suggest(m, t, agg, min_count=3):
    """관찰된 흐름(충분히 본 것)으로 필터 · 계약 초안"""
    pairs = {}
    for (s, d, proto, port), v in agg.items():
        if v["count"] < min_count:
            continue
        pairs.setdefault((s, d), set()).add((proto, port))
    filters, contracts = {}, []
    for (s, d), svcs in sorted(pairs.items()):
        ents = []
        for proto in ("tcp", "udp"):
            ports = sorted(p for pr, p in svcs if pr == proto)
            if ports:
                ents.append({"proto": proto, "ports": ports})
        if any(pr == "icmp" for pr, _ in svcs):
            ents.append({"proto": "icmp"})
        fn = f"obs-{s}-{d}"
        filters[fn] = ents
        contracts.append({"name": f"{s}-to-{d}", "consumer": s, "provider": d, "filters": [fn]})
    return filters, contracts


def proposed_policy(m, t, filters, contracts):
    """지금 정책 원문에서 이 테넌트의 filters·contracts 만 추천으로 바꾼 dict (서비스 그래프 등은 유지)"""
    raw = copy.deepcopy(m.raw)
    tp = raw["policies"][t]
    tp["filters"] = filters
    keep_sg = {sg["contract"] for sg in tp.get("service_graphs") or []}
    old = [c for c in tp.get("contracts") or [] if c["name"] in keep_sg]
    tp["contracts"] = contracts + [c for c in old if c["name"] not in {x["name"] for x in contracts}]
    return raw

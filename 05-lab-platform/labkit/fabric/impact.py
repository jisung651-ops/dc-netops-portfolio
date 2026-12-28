"""변경 전 영향 분석 — 미리 보기 결과에 "이 변경으로 누가 · 무엇이 영향을 받는가" 를 붙인다.

장비에 보낼 줄(pv)만으로는 위험을 알기 어렵다. 의도의 차이(diff)와 지금 보이는 엔드포인트 표,
토폴로지(업링크 수 · 호스트 포트)를 함께 보고 항목마다 등급을 매긴다.

  낮음  추가만 (새 테넌트 · VLAN · 포트 설명 · 켜기)
  보통  회수했지만 지금 보이는 엔드포인트가 없음, 게이트웨이 · VNI 변경, 호스트 포트 끄기 · VLAN 바꾸기,
        업링크 하나 끔(이중화 줄어듦), 자유 설정, 의도대로 맞추기에서 지우는 줄
  높음  지금 통신 중인 엔드포인트가 있는 VLAN · 테넌트 회수, 그 포트에 엔드포인트가 있는데 끄기,
        리프의 마지막 업링크 끄기(패브릭에서 떨어짐), 사이트 연결 끊기 · 주소 바꾸기

전체 등급은 가장 높은 항목. 높음은 승인할 때 패브릭 이름을 한 번 더 넣어야 한다.
"""
import time

LEVELS = {"low": 0, "mid": 1, "high": 2}
NAMES = {"low": "낮음", "mid": "보통", "high": "높음"}
ACTIVE = 900                 # 이 시간(초) 안에 본 엔드포인트를 '지금 통신 중' 으로 봄
SHOW = 8                     # 항목마다 보여 줄 엔드포인트 수


def _ep_text(e):
    ip = ", ".join(e.get("ips") or []) or "IP 모름"
    return f"{e.get('host') or e['mac']} ({ip}) · {e['leaf']} {e['port']}"


def _active(table, now):
    return [e for e in (table or {}).values() if now - e.get("last", 0) < ACTIVE]


def _add(items, level, what, detail="", endpoints=(), before="", after=""):
    it = {"level": level, "what": what}
    if detail:
        it["detail"] = detail
    eps = list(endpoints)
    if eps:
        it["endpoints"] = [_ep_text(e) for e in eps[:SHOW]]
        it["endpoint_count"] = len(eps)
    if before or after:
        it["path"] = {"before": before, "after": after}
    items.append(it)


def analyze(old, new, d, pv, table=None, now=None):
    """old/new: 바꾸기 전 · 후 Fabric, d: policy.diff 결과, pv: 미리 보기, table: 엔드포인트 표 → 영향 dict"""
    now = now or time.time()
    act = _active(table, now)
    items = []
    new_keys = {(t["name"], v["id"]): v for t, v in d["new_vlans"]}
    hosts = {h.name: h for h in old.hosts}

    for t in d["new_tenants"]:
        _add(items, "low", f"테넌트 {t['name']} 추가", f"VLAN {', '.join(str(v['id']) for v in t['vlans'])} · L3 VNI {t['l3vni']}")
    for t, v in d["new_vlans"]:
        if not any(t["name"] == g["name"] and v["id"] == gv["id"] for g, gv in d["gone_vlans"]):
            _add(items, "low", f"{t['name']} VLAN {v['id']} 추가", f"VNI {v['vni']} · 게이트웨이 {v['gateway']}")

    gone_t = {t["name"] for t in d["gone_tenants"]}
    gone = [(t, v) for t, v in d["gone_vlans"]] + [(t, v) for t in d["gone_tenants"] for v in t["vlans"]]
    for t, v in gone:
        eps = [e for e in act if e.get("vlan") == v["id"]]
        hs = [h.name for h in old.hosts if h.vlan == v["id"]]
        nv = new_keys.get((t["name"], v["id"]))
        if nv:                                                   # 같은 VLAN 이 다른 값으로 다시 들어옴 = 변경
            what = []
            if nv["gateway"] != v["gateway"]:
                what.append(f"게이트웨이 {v['gateway']} → {nv['gateway']}")
            if nv["vni"] != v["vni"]:
                what.append(f"VNI {v['vni']} → {nv['vni']}")
            _add(items, "mid", f"{t['name']} VLAN {v['id']} 변경 ({' · '.join(what)})",
                 "VLAN 을 지웠다가 다시 만들므로 잠깐 끊깁니다." + (" 호스트의 게이트웨이 설정도 바꿔야 합니다." if nv["gateway"] != v["gateway"] else ""),
                 eps, before=f"VLAN {v['id']} · gw {v['gateway']}", after=f"VLAN {v['id']} · gw {nv['gateway']}")
            continue
        scope = f"테넌트 {t['name']} 회수" if t["name"] in gone_t else f"{t['name']} VLAN {v['id']} 회수"
        if t["name"] in gone_t and any(i.get("what") == scope for i in items):
            scope = f"{scope} · VLAN {v['id']}"
        detail = f"호스트 {', '.join(hs)} 가 이 VLAN 에 있습니다." if hs else ""
        if eps:
            _add(items, "high", f"{scope} — 지금 통신 중인 엔드포인트 {len(eps)}개", detail, eps,
                 before=f"VLAN {v['id']} (VNI {v['vni']}) · gw {v['gateway']}", after="VLAN 없음 → 통신 끊김")
        else:
            _add(items, "mid", f"{scope} — 지금 보이는 엔드포인트 없음", detail,
                 before=f"VLAN {v['id']} (VNI {v['vni']})", after="VLAN 없음")

    for dn, n, kind, a, b in d["ports"]:
        dev = new.device(dn) if hasattr(new, "device") else None
        eps = [e for e in act if e.get("leaf") == dn and e.get("port") == n]
        off = b.get("shutdown") and not a.get("shutdown")
        if kind == "fabric" and off:
            up = [p.ifname for p in (dev.links if dev else []) if not (dev.ports.get(p.ifname) or {}).get("shutdown")]
            if not up:
                _add(items, "high", f"{dn} {n} 끔 — 마지막 업링크", f"{dn} 가 패브릭에서 떨어집니다. 이 리프의 호스트는 다른 리프와 통신하지 못합니다.",
                     [e for e in act if e.get("leaf") == dn], before=f"{dn} 업링크 {len(dev.links) if dev else '?'}개", after="업링크 0개")
            else:
                _add(items, "mid", f"{dn} {n} 끔 — 이중화 줄어듦", f"남은 업링크 {len(up)}개: {', '.join(up)}",
                     before=f"업링크 {len(up) + 1}개", after=f"업링크 {len(up)}개")
        elif kind == "dci" and off:
            _add(items, "high", f"{dn} {n} 끔 — DCI 포트", "다른 사이트로 가는 경로가 끊깁니다.")
        elif off:
            _add(items, "high" if eps else "mid", f"{dn} {n} 끔" + (f" — 엔드포인트 {len(eps)}개" if eps else ""), "", eps)
        elif (a.get("vlan") or 0) != (b.get("vlan") or 0) and a.get("vlan"):
            _add(items, "high" if eps else "mid", f"{dn} {n} VLAN {a.get('vlan')} → {b.get('vlan') or '없음'}",
                 "포트에 붙은 장비가 다른 VLAN 으로 옮겨 갑니다.", eps, before=f"VLAN {a.get('vlan')}", after=f"VLAN {b.get('vlan') or '없음'}")
        elif kind == "free" and not b:
            _add(items, "mid", f"{dn} {n} 기본값으로 (default interface)", "포트의 설정이 모두 지워집니다.", eps)
        else:
            _add(items, "low", f"{dn} {n} 설정", "설명 · 켜기 같은 바꿈")

    for hn, va, vb in d["hosts"]:
        h = hosts.get(hn)
        eps = [e for e in act if h and e.get("leaf") == h.leaf and e.get("port") == h.leaf_if]
        _add(items, "mid", f"호스트 {hn} VLAN {va} → {vb}", "호스트 쪽 IP · 게이트웨이도 새 VLAN 에 맞춰야 합니다.", eps,
             before=f"VLAN {va}", after=f"VLAN {vb}")

    for dn, a, b in d["freeform"]:
        _add(items, "mid", f"{dn} 자유 설정 바꿈", "템플릿 밖 설정이라 영향은 줄을 직접 확인하세요.")

    x = d.get("dci")
    if x:
        if x["all"] or x["gone"]:
            _add(items, "high", "사이트 연결 끊김" if x["all"] else f"사이트 연결 상대 {len(x['gone'])}개 빠짐",
                 "다른 사이트로 늘인 테넌트가 그쪽과 통신하지 못합니다.")
        elif x.get("readdr"):
            _add(items, "high", "사이트 연결 주소 · MTU 바꿈", "BGW 사이 연결을 다시 맺는 동안 사이트 간 통신이 끊깁니다.")
        else:
            _add(items, "low", f"사이트 연결 상대 {x['before']} → {x['after']}대")

    if getattr(old, "multisite", None) and (d["gone_tenants"] or d["gone_vlans"]):
        _add(items, "mid", "멀티 사이트 패브릭", "다른 사이트로 늘인 테넌트라면 그 사이트에도 같은 변경이 필요할 수 있습니다 (오케스트레이터 템플릿 확인).")
    return _wrap(items, pv)


def remediate(fab, pv, table=None, now=None):
    """의도대로 맞추기: 지우는 줄이 있으면 보통, 지우는 VRF 의 VLAN 에 엔드포인트가 있으면 높음"""
    now = now or time.time()
    items = []
    known = {v["id"] for t in fab.tenants for v in t["vlans"]}
    for dn, x in sorted(pv["devices"].items()):
        if x["delete"]:
            _add(items, "mid", f"{dn} 의도에 없는 설정 {len(x['delete'])}줄 지움", "손으로 넣은 VRF · VNI 를 걷어 냅니다. 지울 줄을 직접 확인하세요.")
        if x["add"]:
            _add(items, "low", f"{dn} 빠진 줄 {len(x['add'])}개 넣음")
    stray = [e for e in _active(table, now) if e.get("vlan") not in known]
    if stray and any(x["delete"] for x in pv["devices"].values()):
        _add(items, "high", f"의도에 없는 VLAN 에서 통신 중인 엔드포인트 {len(stray)}개", "지우는 설정에 이 VLAN 이 들어 있으면 끊깁니다.", stray)
    return _wrap(items, pv)


def _wrap(items, pv):
    lv = max((LEVELS[i["level"]] for i in items), default=0)
    level = next(k for k, v in LEVELS.items() if v == lv)
    devs = {dn: len(x["delete"]) + len(x["add"]) for dn, x in (pv or {}).get("devices", {}).items() if x["delete"] or x["add"]}
    items.sort(key=lambda i: -LEVELS[i["level"]])
    return {"level": level, "label": NAMES[level], "items": items, "devices": devs,
            "endpoints": sum(i.get("endpoint_count", 0) for i in items if i["level"] == "high")}


def needs_confirm(req):
    return ((req or {}).get("impact") or {}).get("level") == "high"

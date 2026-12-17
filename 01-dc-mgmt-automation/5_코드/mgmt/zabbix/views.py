"""관제 화면 자동 생성 — 네트워크 맵(2단)과 대시보드(3장).

register.py --apply 가 호스트 등록 뒤에 부름. 정의 파일:
  topology.yml   맵 (위 단 overview + 하위 맵 A·B·MGMT, 링크는 세부설계 3-3 링크 표)
  dashboard.yml  대시보드 3장 위젯 배치
다시 실행하면 같은 이름의 맵·대시보드를 파일 기준으로 덮어씀 (웹에서 옮긴 위치도 파일 기준으로 돌아감).
"""
import base64
import glob
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))

# 아이콘 — 앞에서부터 있는 것을 씀. 12/03: 역할 · 벤더별 직접 만든 아이콘(icons/MFO_*.png, make_icons.py) 먼저, 없으면 Zabbix 기본
ICONS = {
    "spine": ["MFO_spine_cisco", "Switch_(64)"],
    "leaf_cisco": ["MFO_leaf_cisco", "Switch_(64)"],
    "leaf_arista": ["MFO_leaf_arista", "Switch_(64)"],
    "border_arista": ["MFO_border_arista", "Switch_(64)"],
    "bgw": ["MFO_bgw_cisco", "Switch_(64)"],
    "router": ["MFO_router_cisco", "Router_(64)", "Router_symbol_(64)", "Router_(48)"],
    "switch": ["MFO_switch_cisco", "Switch_(64)", "Switch_(48)"],
    "firewall": ["MFO_fw_cisco", "Firewall_(64)", "Router_symbol_(64)", "Router_(64)"],
    "server": ["MFO_server", "Server_(64)", "Server_(48)"],
    "cloud": ["MFO_cloud", "Cloud_(64)", "Cloud_(48)"],
}


def icon_kind(name):
    """역할 · 벤더 — Site B 리프 · 보더 리프만 Arista, 나머지 패브릭은 Nexus (12/03)"""
    if name.startswith(("MGMT-SRV", "MFO")):
        return "server"
    if name.startswith(("MGMT-R", "DCI-")) or "-RT-" in name:
        return "router"
    if "-FW-" in name:
        return "firewall"
    if "BGW" in name:
        return "bgw"
    if name.startswith("B-BL-"):
        return "border_arista"
    if name.startswith("B-LF-"):
        return "leaf_arista"
    if re.search(r"-S?SP-\d", name):
        return "spine"
    if "-LF-" in name:
        return "leaf_cisco"
    return "switch"


# ---------------------------------------------------------------------
# 1) 맵 계획 (Zabbix 없이 계산·시험 가능)
# ---------------------------------------------------------------------
def build_maps(topo, known_hosts):
    """반환: ({맵키: {name, elements, links}}, 경고 목록). 맵키 = A·B·MGMT·overview"""
    warn, maps, home = [], {}, {}
    for key, sm in topo["submaps"].items():
        size = sm.get("size") or topo["size"]          # 맵마다 크기 (12/01: 대시보드 위젯 크기에 맞춰 글씨가 안 줄게)
        W, H = size["width"], size["height"]
        rows, pos = sm["rows"], sm.get("positions") or {}
        step = (H - 180) / max(1, len(rows) - 1)
        els = []
        for i, row in enumerate(rows):
            for k, name in enumerate(row):
                if name not in known_hosts:
                    warn.append(f"맵 {key}: 등록되지 않은 장비 {name} → 뺌")
                    continue
                x, y = pos.get(name) or (int(W * (k + 1) / (len(row) + 1)) - 32, int(90 + i * step) - 32)
                el = {"host": name, "label": (sm.get("labels") or {}).get(name, name), "x": x, "y": y}
                if (sm.get("label_locations") or {}).get(name) is not None:   # 12/04 0 아래 · 1 왼쪽 · 2 오른쪽 · 3 위
                    el["label_location"] = sm["label_locations"][name]
                if (sm.get("icons") or {}).get(name):          # 12/04: 목표 설계 그림 — 실제 장비를 다른 역할 아이콘 · 이름으로 보임
                    el["icon"] = sm["icons"][name]
                els.append(el)
                if key == "MGMT":                          # 사이트 맵을 우선 소속으로
                    home.setdefault(name, key)
                else:
                    home[name] = key
        names = {e["host"] for e in els}
        links = [l for l in topo["links"] if l["a"] in names and l["b"] in names]
        for n, im in enumerate(sm.get("images") or [], 1):      # 12/03: 장비 아닌 그림 (인터넷 구름)
            iid = im.get("id") or f"@{im['image']}#{n}"       # 12/04: id 를 주면 계획 장비(없는 장비)끼리도 선을 이을 수 있음
            els.append({"image": im["image"], "id": iid, "label": im.get("label", ""), "x": im["x"], "y": im["y"],
                        "label_location": im.get("label_location", -1)})
            for h in im.get("links", []):
                if h not in names:
                    continue
                lk = {"a": iid, "b": h, "kind": im.get("kind", "ext")}
                if lk["kind"] == "dci":       # DCI 구름 ↔ BGW: BGW 의 DCI 포트 중 하나라도 끊기면 빨간 선 (12/03)
                    lk["triggers"] = [(l["a"], l["a_port"]) if l["a"] == h else (l["b"], l["b_port"])
                                      for l in topo["links"] if l["kind"] == "dci" and h in (l["a"], l["b"])]
                links.append(lk)
        hide = {frozenset(p) for p in sm.get("hide_links") or []}      # 12/04: 계획 장비가 사이에 들어가면 직결 선은 감춤
        links = [l for l in links if frozenset((l["a"], l["b"])) not in hide]
        ko = {frozenset((o["a"], o["b"])): o["kind"] for o in sm.get("kind_override") or []}   # 12/04 실제 링크를 다른 모양으로 (장애 표시는 그대로)
        links = [dict(l, kind=ko[frozenset((l["a"], l["b"]))]) if frozenset((l["a"], l["b"])) in ko else l for l in links]
        ids = names | {e["id"] for e in els if e.get("id")}
        for pl in sm.get("plan_links") or []:                           # 12/04: 계획 링크 (장비·그림 id 어느 쪽이든)
            if pl["a"] in ids and pl["b"] in ids:
                links.append({"a": pl["a"], "b": pl["b"], "kind": pl.get("kind", "plan")})
            else:
                warn.append(f"맵 {key}: 계획 링크 {pl['a']}–{pl['b']} 끝 요소 없음 → 뺌")
        maps[key] = {"name": sm["name"], "elements": els, "links": links, "size": size}
    # 위 단: 사이트 ↔ DCI (BGW–DCI 링크), 관리망 ↔ 사이트 (NOC 관리 링크)
    ov = topo["overview"]
    els = [dict(e) for e in ov["elements"] if e.get("submap") or e.get("host") in known_hosts]
    for e in els:
        e.setdefault("label", e.get("host") or e["submap"])
    ids = {e.get("host") or e["submap"]: e for e in els}
    links = []
    for l in topo["links"]:
        if l["kind"] == "dci":
            site, dci = (l["a"], l["b"]) if l["b"].startswith("DCI") else (l["b"], l["a"])
            port = l["a_port"] if l["a"] == site else l["b_port"]
            if home.get(site) in ids and dci in ids:
                same = next((x for x in links if (x["a"], x["b"]) == (home[site], dci)), None)
                if same:     # 같은 사이트에 BGW 가 여럿 (A-BGW-1·2) → 선 하나에 장애 조건만 추가
                    same["triggers"].append((site, port))
                else:
                    links.append({"a": home[site], "b": dci, "kind": "dci", "triggers": [(site, port)]})
        elif l["kind"] == "mgmt" and "MGMT-R-NOC" in (l["a"], l["b"]):
            other = l["b"] if l["a"] == "MGMT-R-NOC" else l["a"]
            port = l["a_port"] if l["a"] == "MGMT-R-NOC" else l["b_port"]
            if home.get(other) in ids and "MGMT" in ids:
                links.append({"a": "MGMT", "b": home[other], "kind": "mgmt", "triggers": [("MGMT-R-NOC", port)]})
    maps["overview"] = {"name": ov["name"], "elements": els, "links": links, "size": ov.get("size") or topo["size"]}
    return maps, warn


# ---------------------------------------------------------------------
# 2) Zabbix 에 맵 만들기
# ---------------------------------------------------------------------
def _upload_icons(api):
    """icons/*.png 를 Zabbix 아이콘 이미지로 (이름 = 파일 이름, 있으면 내용만 바꿈). 기본 이미지는 안 건드림 (12/03)"""
    by = {i["name"]: i["imageid"] for i in api.call("image.get", {"output": ["imageid", "name"], "filter": {"imagetype": 1}})}
    for f in sorted(glob.glob(os.path.join(HERE, "icons", "MFO_*.png"))):
        name = os.path.splitext(os.path.basename(f))[0]
        data = base64.b64encode(open(f, "rb").read()).decode()
        if name in by:
            api.call("image.update", {"imageid": by[name], "image": data})
        else:
            api.call("image.create", {"name": name, "imagetype": 1, "image": data})


def _images(api):
    _upload_icons(api)
    imgs = api.call("image.get", {"output": ["imageid", "name"], "filter": {"imagetype": 1}})
    by = {i["name"]: i["imageid"] for i in imgs}
    first = imgs[0]["imageid"] if imgs else None
    out = {k: next((by[n] for n in names if n in by), first) for k, names in ICONS.items()}
    out["by_name"] = by
    return out


def _link_trigger(api, hostid, port, cache):
    """그 포트의 Link down 트리거 (인터페이스 자동 발견 뒤에만 있음)"""
    if not port:
        return None
    if hostid not in cache:
        cache[hostid] = api.call("trigger.get", {"hostids": hostid, "search": {"description": "Link down"},
                                                 "expandDescription": True, "output": ["triggerid", "description"]})
    pat = re.compile(r"(^|[\s(]){}[\s(:]".format(re.escape(port)))
    for t in cache[hostid]:
        if pat.search(t["description"]):
            return t["triggerid"]
    return None


def apply_maps(api, topo, maps, hostids, warn):
    img, tcache, mapids = _images(api), {}, {}
    styles, prob = topo["styles"], topo["problem"]
    for key in [k for k in maps if k != "overview"] + ["overview"]:      # 하위 맵 먼저
        m = maps[key]
        sel, idx = [], {}
        for i, e in enumerate(m["elements"], 1):
            sid = str(i)
            if e.get("image"):                        # 그림 요소 (12/03 인터넷 구름)
                if e["image"] not in img["by_name"]:
                    warn.add(f"맵 '{m['name']}': 이미지 {e['image']} 없음 → 뺌")
                    continue
                s = {"elementtype": 4, "iconid_off": img["by_name"][e["image"]], "label_location": e.get("label_location", -1)}
                idx[e["id"]] = sid
            elif e.get("submap"):
                if e["submap"] not in mapids:
                    continue
                s = {"elementtype": 1, "elements": [{"sysmapid": mapids[e["submap"]]}], "iconid_off": img["cloud"]}
                idx[e["submap"]] = sid
            else:
                s = {"elementtype": 0, "elements": [{"hostid": hostids[e["host"]]}], "iconid_off": img[e.get("icon") or icon_kind(e["host"])],
                     "label_location": e.get("label_location", -1)}
                idx[e["host"]] = sid
            sel.append(dict(s, selementid=sid, x=e["x"], y=e["y"], label=e["label"]))
        lks, hooked = [], 0
        for l in m["links"]:
            if l["a"] not in idx or l["b"] not in idx:
                continue
            st = styles[l["kind"]]
            body = {"selementid1": idx[l["a"]], "selementid2": idx[l["b"]], "color": st["color"], "drawtype": st["drawtype"]}
            tids = []
            if "triggers" in l:                       # 위 단: 아래 장비 포트들 중 하나라도 끊기면 빨간 선
                for th, tp in l["triggers"]:
                    tid = _link_trigger(api, hostids.get(th), tp, tcache) if th in hostids else None
                    if tid:
                        tids.append(tid)
            elif "a_port" in l:
                tid = _link_trigger(api, hostids.get(l["a"]), l["a_port"], tcache) if l["a"] in hostids else None
                if not tid:                           # 아래쪽 장비 포트로도 시도
                    tid = _link_trigger(api, hostids.get(l["b"]), l["b_port"], tcache) if l["b"] in hostids else None
                if tid:
                    tids.append(tid)
            if tids:
                body["linktriggers"] = [{"triggerid": t, "color": prob["color"], "drawtype": prob["drawtype"]} for t in tids]
                hooked += 1
            lks.append(body)
        size = m.get("size") or topo["size"]
        body = {"name": m["name"], "width": size["width"], "height": size["height"],
                "selements": sel, "links": lks,
                "expandproblem": 0,                   # 장애 이름 대신 "장애 n건"
                "label_type": 0}                      # 12/03: topology.yml 의 label 을 표시 (전에는 2 = 요소 이름이라 label 이 안 보였음)                   # 장애 이름 대신 "장애 n건" — 긴 이름이 옆 장비 글씨와 겹침 (12/01)
        cur = api.call("map.get", {"filter": {"name": [m["name"]]}, "output": ["sysmapid"]})
        if cur:
            mapids[key] = cur[0]["sysmapid"]
            api.call("map.update", dict(body, sysmapid=mapids[key]))
        else:
            mapids[key] = api.call("map.create", body)["sysmapids"][0]
        real = sum(1 for l in m["links"] if "a_port" in l and l["a"] in idx and l["b"] in idx)   # 그림 링크(구름)는 장애 표시 대상 아님
        if real and hooked < real and key != "overview":
            warn.add(f"맵 '{m['name']}': 링크 {real}개 중 {hooked}개만 장애 표시 연결 "
                     "(topology.yml 포트 칸 채우고, 인터페이스 자동 발견 뒤 다시 실행)")
    return mapids


# ---------------------------------------------------------------------
# 3) 사이트 간 지연 등 값을 받을 trapper 항목
# ---------------------------------------------------------------------
def ensure_trapper_items(api, cfg, hostids, warn):
    for t in cfg.get("trapper_items", []):
        for h in t["hosts"]:
            if h not in hostids:
                warn.add(f"trapper 항목 {t['key']}: 호스트 {h} 없음"); continue
            if not api.call("item.get", {"hostids": hostids[h], "filter": {"key_": t["key"]}, "output": ["itemid"]}):
                api.call("item.create", {"hostid": hostids[h], "name": t["name"], "key_": t["key"],
                                         "type": 2, "value_type": t.get("value_type", 0)})


# ---------------------------------------------------------------------
# 4) 대시보드
# ---------------------------------------------------------------------
def widget_body(w, ctx, warn):
    """dashboard.yml 위젯 하나 → Zabbix 위젯. 참조할 맵·항목·그룹이 없으면 None"""
    F = []
    for k, v in (w.get("fields") or {}).items():
        F.append({"type": 0 if isinstance(v, int) else 1, "name": k, "value": v})
    if "map" in w:
        if w["map"] not in ctx["mapids"]:
            warn.add(f"위젯 '{w['name']}': 맵 {w['map']} 없음 → 뺌"); return None
        F.append({"type": 8, "name": "sysmapid", "value": ctx["mapids"][w["map"]]})
    if "sla" in w:                                              # SLA 보고 위젯 (12/02, mfo_checks.py 가 만든 SLA)
        sid = ctx.get("sla", lambda n: None)(w["sla"])
        if not sid:
            warn.add(f"위젯 '{w['name']}': SLA {w['sla']} 없음 → 뺌 (mfo_checks.py --apply 먼저)"); return None
        F.append({"type": 10, "name": "slaid.0", "value": sid})
    for i, t in enumerate(w.get("tags", [])):                  # 장애 위젯 태그 거르기 (12/02) — 태그가 있기만 하면(4)
        F += [{"type": 1, "name": f"tags.{i}.tag", "value": t},
              {"type": 0, "name": f"tags.{i}.operator", "value": 4},
              {"type": 1, "name": f"tags.{i}.value", "value": ""}]
    if "item" in w:
        iid = ctx["item"](w["item"]["host"], w["item"]["key"])
        if not iid:
            warn.add(f"위젯 '{w['name']}': 항목 {w['item']['host']}/{w['item']['key']} 없음 → 뺌"); return None
        F.append({"type": 4, "name": "itemid.0", "value": iid})
    for i, g in enumerate(w.get("groups", [])):
        gid = ctx["group"](g)
        if gid:
            F.append({"type": 2, "name": f"groupids.{i}", "value": gid})
        else:
            warn.add(f"위젯 '{w['name']}': 그룹 {g} 없음")
    for i, ds in enumerate(w.get("datasets", [])):
        hs = ds["hosts"] if isinstance(ds["hosts"], list) else [ds["hosts"]]   # 패턴 여러 개 가능 (12/03)
        F += [{"type": 0, "name": f"ds.{i}.dataset_type", "value": 1}]
        F += [{"type": 1, "name": f"ds.{i}.hosts.{j}", "value": h} for j, h in enumerate(hs)]
        F += [
              {"type": 1, "name": f"ds.{i}.items.0", "value": ds["items"]},
              {"type": 1, "name": f"ds.{i}.color", "value": ds.get("color", "4A90D9")}]
    return {"type": w["type"], "name": w["name"], "x": w["x"], "y": w["y"],
            "width": w["w"], "height": w["h"], "view_mode": 0, "fields": F}


def build_dashboard(dash, ctx, warn):
    pages = []
    for p in dash["pages"]:
        ws = [b for b in (widget_body(w, ctx, warn) for w in p["widgets"]) if b]
        pages.append({"name": p["name"], "widgets": ws})
    return {"name": dash["name"], "display_period": dash.get("display_period", 30), "auto_start": 0, "pages": pages}


def put_dashboard(api, body, warn):
    """통째로 만들기 → Zabbix 가 거부하면 위젯을 하나씩 넣어 보며 거부되는 위젯만 뺌"""
    cur = api.call("dashboard.get", {"filter": {"name": [body["name"]]}, "output": ["dashboardid"]})
    did = cur[0]["dashboardid"] if cur else None

    def put(b):
        nonlocal did
        if did:
            api.call("dashboard.update", dict(b, dashboardid=did))
        else:
            did = api.call("dashboard.create", b)["dashboardids"][0]

    try:
        put(body)
        return did, 0
    except RuntimeError as e:
        warn.add(f"대시보드 한 번에 만들기 실패 → 위젯을 하나씩 확인 ({str(e)[:120]})")
    ok = [{"name": p["name"], "widgets": []} for p in body["pages"]]
    put(dict(body, pages=ok))
    dropped = 0
    for pi, p in enumerate(body["pages"]):
        for w in p["widgets"]:
            ok[pi]["widgets"].append(w)
            try:
                put(dict(body, pages=ok))
            except RuntimeError as e:
                ok[pi]["widgets"].pop()
                dropped += 1
                warn.add(f"위젯 '{w['name']}'({w['type']}) 를 Zabbix 가 거부 → 뺌: {str(e)[:120]}")
    if dropped:
        put(dict(body, pages=ok))
    return did, dropped


# ---------------------------------------------------------------------
# 5) register.py 에서 부르는 입구
# ---------------------------------------------------------------------
def apply_views(api, cfg, topo, dash, warn):
    hs = api.call("host.get", {"output": ["hostid", "host"]})
    hostids = {h["host"]: h["hostid"] for h in hs}
    ensure_trapper_items(api, cfg, hostids, warn)
    maps, w = build_maps(topo, set(hostids))
    for x in w:
        warn.add(x)
    mapids = apply_maps(api, topo, maps, hostids, warn)
    gcache = {}

    def group(name):
        if name not in gcache:
            g = api.call("hostgroup.get", {"filter": {"name": [name]}, "output": ["groupid"]})
            gcache[name] = g[0]["groupid"] if g else None
        return gcache[name]

    def item(host, key):
        if host not in hostids:
            return None
        it = api.call("item.get", {"hostids": hostids[host], "filter": {"key_": key}, "output": ["itemid"]})
        return it[0]["itemid"] if it else None

    def sla(name):
        r = api.call("sla.get", {"filter": {"name": [name]}, "output": ["slaid"]})
        return r[0]["slaid"] if r else None

    body = build_dashboard(dash, {"mapids": mapids, "group": group, "item": item, "sla": sla}, warn)
    did, dropped = put_dashboard(api, body, warn)
    return {"maps": len(mapids), "dashboard": did, "widgets": sum(len(p["widgets"]) for p in body["pages"]) - dropped}

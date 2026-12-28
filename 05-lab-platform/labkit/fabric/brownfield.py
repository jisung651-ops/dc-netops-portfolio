"""브라운필드 가져오기 (NDFC 의 Brownfield import · 기존 네트워크/VRF 가져오기처럼).

장비에 손으로(또는 다른 도구로) 넣어 둔 테넌트 설정을 읽어 의도로 바꾼다. 장비는 건드리지 않는다.

  parse(platform, running)   리프 하나: VRF(L3 VNI · L3 VLAN) · VLAN(VNI · 이름 · VRF · 게이트웨이)
  discover(fab, configs)     리프들을 합쳐 테넌트 목록 → 의도와 비교 (새로 찾음 · 의도와 다름 · 장비에 없음 · 리프끼리 다름)

가져온 테넌트는 보통의 변경 요청(미리 보기 → 승인)으로 의도에 들어간다. 장비가 이미 그 설정을 갖고 있으므로
미리 보기에서 장비에 넣을 줄은 거의 없고 (빠진 리프가 있으면 그 리프에만), 승인하면 준수 점검이 그 테넌트를 '의도에 없는 것' 으로
보지 않게 된다.
"""
import re

SKIP_VRF = re.compile(r"^(default|management|MGMT|egress-loadbalance.*)$")


def _blocks(rc):
    """running-config → [(머리 줄, [자식 줄])] (들여쓰기 0 기준)"""
    out, cur = [], None
    for line in rc.splitlines():
        if not line.strip() or line.lstrip().startswith("!"):
            continue
        if not line[0].isspace():
            cur = (line.strip(), [])
            out.append(cur)
        elif cur:
            cur[1].append(line.strip())
    return out


def parse(platform, rc):
    vrfs, vlans, svi = {}, {}, {}
    l3vlan_of = {}          # VRF → L3 VLAN
    vni_of_vlan = {}
    for head, kids in _blocks(rc):
        m = re.match(r"^vlan (\d+)$", head)
        if m:
            vid = int(m.group(1))
            v = vlans.setdefault(vid, {})
            for k in kids:
                if k.startswith("name "):
                    v["name"] = k[5:].strip()
                elif k.startswith("vn-segment "):
                    vni_of_vlan[vid] = int(k.split()[1])
            continue
        m = re.match(r"^vrf (?:context|instance) (\S+)$", head)
        if m and not SKIP_VRF.match(m.group(1)):
            v = vrfs.setdefault(m.group(1), {})
            for k in kids:
                if re.match(r"^vni \d+$", k):
                    v["l3vni"] = int(k.split()[1])
            continue
        m = re.match(r"^interface Vlan(\d+)$", head, re.I)
        if m:
            vid, s = int(m.group(1)), {}
            for k in kids:
                x = re.match(r"^(?:vrf member|vrf) (\S+)$", k)
                if x:
                    s["vrf"] = x.group(1)
                x = re.match(r"^ip address (?:virtual )?(\d+\.\d+\.\d+\.\d+/\d+)", k)
                if x:
                    s["gateway"] = x.group(1)
                if k == "ip forward":
                    s["l3"] = True
            svi[vid] = s
            continue
        if head.lower() == "interface vxlan1":
            for k in kids:
                x = re.match(r"^vxlan vlan (\d+) vni (\d+)$", k)
                if x:
                    vni_of_vlan[int(x.group(1))] = int(x.group(2))
                x = re.match(r"^vxlan vrf (\S+) vni (\d+)$", k)
                if x and not SKIP_VRF.match(x.group(1)):
                    vrfs.setdefault(x.group(1), {})["l3vni"] = int(x.group(2))
            continue
        m = re.match(r"^router bgp \d+$", head)
        if m and platform == "eos":
            cur = None
            for k in kids:
                x = re.match(r"^vrf (\S+)$", k)
                if x:
                    cur = x.group(1)
                    continue
                if re.match(r"^vlan \d+$", k):
                    cur = None
                x = re.match(r"^rd \S+:(\d+)$", k)
                if x and cur and cur in vrfs:
                    l3vlan_of.setdefault(cur, int(x.group(1)))      # labkit 의 EOS RD 는 lo0:L3VLAN
    # NX-OS: L3 VNI 용 VLAN = vn-segment 가 VRF 의 vni 와 같은 VLAN (SVI 에 ip forward)
    by_vni = {vni: vid for vid, vni in vni_of_vlan.items()}
    for name, v in vrfs.items():
        if "l3vni" in v and v["l3vni"] in by_vni:
            v["l3vlan"] = by_vni[v["l3vni"]]
        elif name in l3vlan_of:
            v["l3vlan"] = l3vlan_of[name]
    l3vlans = {v.get("l3vlan") for v in vrfs.values()}
    out = {}
    for vid, vni in vni_of_vlan.items():
        if vid in l3vlans:
            continue
        s = svi.get(vid, {})
        out[vid] = {"vni": vni, "name": (vlans.get(vid) or {}).get("name"), "vrf": s.get("vrf"), "gateway": s.get("gateway")}
    return {"vrfs": vrfs, "vlans": out}


def _norm_vlan(vid, x):
    v = {"id": vid, "vni": x["vni"]}
    if x.get("gateway"):
        v["gateway"] = x["gateway"]
    if x.get("name") and not re.match(r"^.+-V\d+$", x["name"]):
        v["name"] = x["name"]
    return v


def discover(fab, configs):
    """configs: {리프: running-config}. → {"tenants": [...], "rows": [...], "conflicts": [...], "per_leaf": {...}}
    rows: {tenant, vlan, what(new·same·diff·missing), detail}"""
    per = {}
    for d in fab.by_role("leaf"):
        if d.name in configs:
            per[d.name] = parse(d.platform.name, configs[d.name])
    found, conflicts = {}, []
    for leaf, p in per.items():
        for name, v in p["vrfs"].items():
            t = found.setdefault(name, {"name": name, "vlans": {}, "leaves": set()})
            t["leaves"].add(leaf)
            for k in ("l3vni", "l3vlan"):
                if k in v:
                    if k in t and t[k] != v[k]:
                        conflicts.append(f"{name} {k}: {t[k]} ({'·'.join(sorted(t['leaves'] - {leaf}))}) ↔ {v[k]} ({leaf})")
                    else:
                        t[k] = v[k]
        for vid, x in p["vlans"].items():
            if not x.get("vrf"):
                continue            # VRF 에 안 묶인 VLAN (L2 전용) 은 labkit 테넌트 모델 밖
            t = found.setdefault(x["vrf"], {"name": x["vrf"], "vlans": {}, "leaves": set()})
            old = t["vlans"].get(vid)
            if old and (old["vni"], old.get("gateway")) != (x["vni"], x.get("gateway")):
                conflicts.append(f"{x['vrf']} VLAN {vid}: VNI {old['vni']} {old.get('gateway')} ↔ {x['vni']} {x.get('gateway')} ({leaf})")
            elif not old:
                t["vlans"][vid] = x
    tenants = []
    for name, t in sorted(found.items()):
        if "l3vni" not in t:
            conflicts.append(f"{name}: L3 VNI 를 못 찾음 — 가져오지 않음")
            continue
        vl = [_norm_vlan(vid, x) for vid, x in sorted(t["vlans"].items())]
        if any("gateway" not in v for v in vl):
            conflicts.append(f"{name}: 게이트웨이 없는 VLAN {', '.join(str(v['id']) for v in vl if 'gateway' not in v)} — 가져오지 않음")
            vl = [v for v in vl if "gateway" in v]
        tenants.append({"name": name, "l3vni": t["l3vni"], "l3vlan": t.get("l3vlan") or (3900 + len(tenants) + 1),
                        "vlans": vl, "_leaves": sorted(t["leaves"])})
    cur = {t["name"]: t for t in fab.tenants}
    rows = []
    for t in tenants:
        c = cur.get(t["name"])
        miss = [lf for lf in per if lf not in t["_leaves"]]
        where = f"리프 {', '.join(t['_leaves'])}" + (f" (없음: {', '.join(miss)})" if miss else "")
        if not c:
            rows.append({"tenant": t["name"], "vlan": "", "what": "new", "detail": f"L3 VNI {t['l3vni']} · VLAN {len(t['vlans'])}개 · {where}"})
        elif c["l3vni"] != t["l3vni"]:
            rows.append({"tenant": t["name"], "vlan": "", "what": "diff", "detail": f"L3 VNI 의도 {c['l3vni']} ↔ 장비 {t['l3vni']}"})
        cv = {v["id"]: v for v in (c or {}).get("vlans", [])}
        for v in t["vlans"]:
            o = cv.get(v["id"])
            if c and not o:
                rows.append({"tenant": t["name"], "vlan": v["id"], "what": "new", "detail": f"VNI {v['vni']} · {v.get('gateway')}"})
            elif o and (o["vni"] != v["vni"] or str(o.get("gateway")) != v.get("gateway")):
                rows.append({"tenant": t["name"], "vlan": v["id"], "what": "diff",
                             "detail": f"의도 VNI {o['vni']} {o.get('gateway')} ↔ 장비 VNI {v['vni']} {v.get('gateway')}"})
    found_names = {t["name"] for t in tenants}
    for name in cur:
        if name not in found_names:
            rows.append({"tenant": name, "vlan": "", "what": "missing", "detail": "의도에는 있는데 어느 리프에도 없음"})
    return {"tenants": tenants, "rows": rows, "conflicts": conflicts, "leaves": sorted(per)}


def merged(fab, found):
    """의도(지금 테넌트) + 장비에서 찾은 테넌트 → 새 tenants (의도 형식). 같은 이름은 VLAN 을 합치고, 다르면 장비 값"""
    cur = {t["name"]: t for t in fab.tenants}
    out = []

    def v_of(v):
        x = {"id": int(v["id"]), "vni": int(v["vni"]), "gateway": str(v["gateway"])}
        if v.get("name") and not re.match(r"^.+-V\d+$", str(v["name"])):
            x["name"] = v["name"]
        return x
    names = list(cur) + [t["name"] for t in found if t["name"] not in cur]
    fmap = {t["name"]: t for t in found}
    for n in names:
        c, f = cur.get(n), fmap.get(n)
        base = {"name": n, "l3vni": int((f or c)["l3vni"]), "l3vlan": int((c or f)["l3vlan"])}
        vl = {int(v["id"]): v_of({**v, "gateway": str(v.get("gateway"))}) for v in (c or {}).get("vlans", [])}
        for v in (f or {}).get("vlans", []):
            vl[int(v["id"])] = v_of(v)
        base["vlans"] = [vl[k] for k in sorted(vl)]
        out.append(base)
    return out

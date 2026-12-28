"""사이트 연결 (데모): EVPN Multi-Site. BGW 가 있는 패브릭들을 DCI 로 잇는다 (Nexus Dashboard Orchestrator 의
사이트 연결 · NDFC 의 MSD 처럼). lab5 에서 손으로 했던 규칙을 그대로 옮겼다:

  DCI        모든 BGW 가 PNET 클라우드 하나(브리지, 기본 pnet9)에 붙은 한 구간. MTU 9000 (PNET 탭이 9000)
  언더레이    BGW 끼리 DCI 주소로 eBGP, 자기 루프백(lo0 · PIP · VIP)만 내보냄
  오버레이    BGW 루프백끼리 eBGP EVPN, peer-type fabric-external. dci-advertise-pip 는 넣지 않음
  늘인 VLAN   사이트 사이는 multisite ingress-replication, RT 는 사이트 공통 rt_asn:VNI

  설정   orchestrator/multisite.json {"sites": [패브릭], "dci": {"subnet", "mtu"}}
  점검   ready(): 사이트 번호 · ASN · 루프백 · 호스트 주소 · RT 기준 · 늘인 테넌트 값 · DCI 클라우드 · PNET
  블록   blocks(): 사이트마다 의도 multisite 절 (DCI 주소 · 상대 BGW) → 패브릭마다 보통 변경 요청으로 배포

실제 장비 검증 전이라 화면 · 문서에 (데모)로 표시한다 (사이트 둘이면 NX-OSv 가 6대 이상 필요).
"""
import ipaddress
import json

from . import policy, store

DEFAULT = {"sites": [], "dci": {"subnet": "10.250.0.0/24", "mtu": 9000}}


def _path():
    d = policy.state_root() / "orchestrator"
    d.mkdir(parents=True, exist_ok=True)
    return d / "multisite.json"


def settings():
    p = _path()
    try:
        x = json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        x = {}
    return {"sites": list(x.get("sites") or []), "dci": {**DEFAULT["dci"], **(x.get("dci") or {})}}


def save(sites, subnet=None, mtu=None):
    cur = settings()
    names = set(store.names())
    sites = [str(s) for s in sites or []]
    bad = [s for s in sites if s not in names]
    if bad:
        raise ValueError(f"없는 패브릭: {', '.join(bad)}")
    if len(set(sites)) != len(sites):
        raise ValueError("같은 패브릭이 두 번")
    dci = dict(cur["dci"])
    if subnet:
        net = ipaddress.ip_network(str(subnet), strict=False)
        if not 16 <= net.prefixlen <= 26:
            raise ValueError("DCI 대역은 /16~/26")
        dci["subnet"] = str(net)
    if mtu:
        mtu = int(mtu)
        if not 1500 <= mtu <= 9216:
            raise ValueError("DCI MTU 는 1500~9216")
        dci["mtu"] = mtu
    out = {"sites": sites, "dci": dci}
    p = _path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    tmp.replace(p)
    return out


def _load(sites):
    """[(이름, Fabric, PNET 설정)] — 읽지 못하는 패브릭은 오류 문자열"""
    out = []
    for s in sites:
        try:
            fab, pcfg = store.load(s)
            out.append((s, fab, pcfg))
        except Exception as e:           # 의도 오류 · PNET 설정 없음
            out.append((s, None, str(e)))
    return out


def _dci_ip(net, order, k):
    """사이트 순서(사이트 번호 순, 1부터) · BGW k → DCI 대역의 10*order + k 번째 (.11 .12 .21 .22 …)"""
    n = 10 * order + k
    if n >= net.num_addresses - 1:
        raise ValueError(f"DCI 대역 {net} 이 작음")
    return str(net.network_address + n)


def plan(cfg=None):
    """설정 → 사이트 표 + 점검 결과 + 사이트마다 넣을 multisite 블록. 장비에 붙지 않는다"""
    cfg = cfg or settings()
    net = ipaddress.ip_network(cfg["dci"]["subnet"], strict=False)
    rows, checks, blocks = [], [], {}
    add = lambda level, what, detail: checks.append({"level": level, "what": what, "detail": detail})
    loaded = _load(cfg["sites"])
    good = []
    for s, fab, extra in loaded:
        if fab is None:
            add("bad", f"{s} 읽기", extra[:200])
            continue
        if not fab.bgw:
            add("bad", f"{s} BGW", "BGW 가 없음 — BGW 를 넣어 패브릭을 새로 지어야 함 (패브릭 설정 → BGW)")
            rows.append({"fabric": s, "site_id": None, "bgws": []})
            continue
        good.append((s, fab, extra))
    if len(cfg["sites"]) < 2:
        add("bad", "사이트 수", "사이트가 2개 이상이어야 함")
    good.sort(key=lambda x: x[1].bgw["site_id"])
    ids = [f.bgw["site_id"] for _, f, _ in good]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        add("bad", "사이트 번호", f"사이트 번호 {', '.join(map(str, dup))} 가 겹침 — 패브릭마다 달라야 함")
    nets = {f.bgw["dci_network"] for _, f, _ in good}
    if len(nets) > 1:
        add("bad", "DCI 클라우드", f"BGW 의 DCI 클라우드가 다름 ({', '.join(sorted(nets))}) — 같은 PNET 브리지여야 이어짐")
    urls = {p["url"] for _, _, p in good if isinstance(p, dict)}
    if len(urls) > 1:
        add("bad", "PNET", "사이트가 서로 다른 PNET 에 있음 — DCI 클라우드는 한 PNET 안에서만 이어짐")

    # 사이트마다 BGW 표 + DCI 주소
    bgw_rows = {}
    for order, (s, fab, _) in enumerate(good, 1):
        bs = []
        for b in fab.by_role("bgw"):
            bs.append({"name": b.name, "asn": b.asn, "lo0": b.lo0, "pip": b.vtep, "vip": b.vip,
                       "dci_if": b.dci.ifname, "dci_ip": _dci_ip(net, order, b.index), "image": b.image})
        bgw_rows[s] = bs
        rows.append({"fabric": s, "site_id": fab.bgw["site_id"], "dci_network": fab.bgw["dci_network"], "bgws": bs,
                     "asns": sorted({d.asn for d in fab.devices}), "leaves": len(fab.by_role("leaf")),
                     "connected": fab.multisite is not None})

    # 사이트 사이에 겹치면 안 되는 것
    for i, (s1, f1, _) in enumerate(good):
        for s2, f2, _ in good[i + 1:]:
            a1, a2 = {d.asn for d in f1.devices}, {d.asn for d in f2.devices}
            if a1 & a2:
                add("bad", f"ASN {s1} ↔ {s2}", f"AS {', '.join(map(str, sorted(a1 & a2)))} 가 겹침 — eBGP 경로가 AS 경로 검사에 걸림. "
                    "사이트 번호를 다르게 두고 언더레이를 비우면 자동으로 나뉨")
            l1 = {x for d in f1.devices for x in (d.lo0, d.vtep, d.vip) if x}
            l2 = {x for d in f2.devices for x in (d.lo0, d.vtep, d.vip) if x}
            if l1 & l2:
                add("bad", f"루프백 {s1} ↔ {s2}", f"{', '.join(sorted(l1 & l2)[:4])} 가 겹침 — 언더레이 대역을 사이트마다 다르게")
            if f1.raw["overlay"]["rt_asn"] != f2.raw["overlay"]["rt_asn"]:
                add("bad", f"RT 기준 {s1} ↔ {s2}", "overlay.rt_asn 이 다름 — 늘인 VLAN 의 RT 가 안 맞음")
            if f1.anycast_mac != f2.anycast_mac:
                add("warn", f"게이트웨이 MAC {s1} ↔ {s2}", "anycast_mac 이 다름 — 사이트를 옮긴 호스트가 ARP 를 다시 해야 함")
            t1, t2 = {t["name"]: t for t in f1.tenants}, {t["name"]: t for t in f2.tenants}
            for n in sorted(t1.keys() & t2.keys()):
                a, b = t1[n], t2[n]
                va = {(v["id"], v["vni"], v["gateway"]) for v in a["vlans"]}
                vb = {(v["id"], v["vni"], v["gateway"]) for v in b["vlans"]}
                if a["l3vni"] != b["l3vni"]:
                    add("bad", f"테넌트 {n}", f"L3 VNI 가 다름 ({s1} {a['l3vni']} · {s2} {b['l3vni']}) — 오케스트레이터 템플릿으로 맞추세요")
                elif va != vb:
                    add("warn", f"테넌트 {n}", "VLAN · VNI · 게이트웨이가 사이트마다 다름 — 같은 VLAN 만 늘어남")
                h1 = {h.ip.split("/")[0]: h.name for h in f1.hosts if h.tenant == n}
                h2 = {h.ip.split("/")[0]: h.name for h in f2.hosts if h.tenant == n}
                both = sorted(h1.keys() & h2.keys())
                if both:
                    add("bad", f"호스트 주소 {n}", f"{', '.join(both[:3])} 가 두 사이트에 다 있음 — host_base 를 다르게 (사이트 번호로 자동)")
            vni1 = {v["vni"]: t["name"] for t in f1.tenants for v in t["vlans"]} | {t["l3vni"]: t["name"] for t in f1.tenants}
            vni2 = {v["vni"]: t["name"] for t in f2.tenants for v in t["vlans"]} | {t["l3vni"]: t["name"] for t in f2.tenants}
            for v in sorted(vni1.keys() & vni2.keys()):
                if vni1[v] != vni2[v]:
                    add("warn", f"VNI {v}", f"{s1} {vni1[v]} · {s2} {vni2[v]} — 이름이 다른 테넌트가 같은 VNI 를 씀 (사이트 사이로 섞임)")

    stretched = sorted(set.intersection(*[{t["name"] for t in f.tenants} for _, f, _ in good])) if len(good) > 1 else []
    if good and not stretched and len(good) > 1:
        add("warn", "늘인 테넌트", "모든 사이트에 같은 이름으로 있는 테넌트가 없음 — 이어도 오갈 것이 없음")
    add("info", "검증 상태", "BGW · DCI 는 실제 장비로 끝까지 돌려 보기 전 (데모). 사이트 둘이면 NX-OSv 6대 이상")

    ok = not any(c["level"] == "bad" for c in checks)
    if ok:
        for s, fab, _ in good:
            mine = bgw_rows[s]
            peers = [{"site": f.bgw["site_id"], "name": f"{o}-{b['name']}", "ip": b["dci_ip"], "lo0": b["lo0"], "asn": b["asn"]}
                     for o, f, _ in good if o != s for b in bgw_rows[o]]
            blocks[s] = {"prefix": net.prefixlen, "mtu": int(cfg["dci"]["mtu"]),
                         "ips": {b["name"]: b["dci_ip"] for b in mine}, "peers": peers}
    return {"settings": cfg, "sites": rows, "checks": checks, "ok": ok, "stretched": stretched, "blocks": blocks}


def todo(p=None):
    """[(패브릭, 넣을 블록 또는 {}(빼기), 설명)] — 지금 의도와 다른 사이트만. 목록에서 빠졌는데 이어져 있는 패브릭은 빼기"""
    p = p or plan()
    out = []
    for s, blk in p["blocks"].items():
        cur = store.raw(s).get("multisite")
        if cur != blk:
            out.append((s, blk, "사이트 연결 바꿈" if cur else "사이트 연결"))
    for s in store.names():
        if s not in p["settings"]["sites"] and store.raw(s).get("multisite"):
            out.append((s, {}, "사이트 연결 빼기"))
    return out


def _verify_path():
    return _path().with_name("multisite_verify.json")


def last_verify():
    p = _verify_path()
    try:
        return json.loads(p.read_text()) if p.exists() else None
    except ValueError:
        return None


def pairs(fabs):
    """사이트 사이 호스트 쌍 [(종류, 사이트a, 호스트a, 사이트b, 호스트b)]: 늘인 VLAN 하나(L2), 같은 테넌트 다른 VLAN 하나(L3).
    첫 사이트에서 나머지 사이트로"""
    out = []
    (s1, f1), rest = fabs[0], fabs[1:]
    for s2, f2 in rest:
        seen = set()
        for a in f1.hosts:
            for b in f2.hosts:
                if a.tenant != b.tenant:
                    continue
                kind = "L2" if a.vlan == b.vlan else "L3"
                if kind in seen:
                    continue
                seen.add(kind)
                out.append((kind, s1, a, s2, b))
    return out


def verify(sites, run_for, ping_tries=6):
    """BGW 마다 DCI 이웃 수 · 사이트 사이 ping. run_for(이름, PNET 설정, Fabric) → deploy.Run"""
    import time

    from . import verify as vf
    res = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "sites": {}, "pings": [], "ok": True}
    fabs = []
    for s in sites:
        fab, pcfg = store.load(s)
        fabs.append((s, fab, pcfg))
    first = None
    for s, fab, pcfg in fabs:
        r = run_for(s, pcfg, fab)
        r.say(f"── 사이트 {s} (사이트 번호 {fab.bgw['site_id']})")
        site = {}
        try:
            r.connect()
            for b in fab.by_role("bgw"):
                drv = r.driver(b.name, b.platform.name)
                drv.ready(first_boot=False)
                ok, det = vf.dci(fab, drv, b, timeout=60)
                links = drv.show("show nve multisite dci-links") + "\n" + drv.show("show nve multisite fabric-links")
                site[b.name] = {"dci": det, "ok": ok, "links": links.strip()[:1500]}
                r.say(f"{b.name}: DCI 이웃 {det} {'✓' if ok else '✗'}")
                res["ok"] &= ok
            if first is None:                    # 첫 사이트 호스트에서 다른 사이트로 ping
                first = s
                for kind, sa, a, sb, b in pairs([(x, f) for x, f, _ in fabs]):
                    drv = r.driver(a.name, "vpcs", console=True)
                    drv.ready()
                    drv.set_ip(a.ip, a.gateway)
                    dst = b.ip.split("/")[0]
                    ok = 0
                    for _ in range(ping_tries):
                        ok, _out = drv.ping(dst, 3)
                        if ok:
                            break
                        time.sleep(5)
                    r.say(f"{sa} {a.name}(VLAN {a.vlan}) → {sb} {b.name}(VLAN {b.vlan} {dst})  {kind}  {ok}/3 {'✓' if ok else '✗'}")
                    res["pings"].append({"kind": kind, "from": f"{sa}/{a.name}", "to": f"{sb}/{b.name}", "dst": dst, "ok": ok})
                    res["ok"] &= bool(ok)
        except Exception as e:
            site["error"] = str(e)[:300]
            res["ok"] = False
            r.say(f"{s}: {e}")
        finally:
            r.close()
        res["sites"][s] = site
    p = _verify_path()
    p.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return res

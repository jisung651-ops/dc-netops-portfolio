"""오케스트레이터 템플릿 카탈로그 (NDO 의 템플릿 라이브러리처럼): 자주 쓰는 테넌트 모양을 골라
값(VLAN · VNI · L3 VNI · 게이트웨이)을 고른 사이트들에서 모두 비어 있는 것으로 채워 준다.

  PRESETS   모양: 용도 · VLAN 역할 이름 · 대역 크기 · 늘인 사이트에서 쓰는 법
  suggest   (모양, 사이트들, 이름) → 바로 저장할 수 있는 테넌트. 사이트마다의 풀(pools:) 안, 다른 테넌트 ·
            다른 템플릿과 겹치지 않는 값. 게이트웨이는 10.100.0.0/16 에서 쓰지 않은 /24 (또는 정한 크기)
"""
import ipaddress
import re

from . import model, resources, store

PRESETS = [
    {"key": "three-tier", "title": "3티어 서비스", "icon": "layers", "name": "SVC",
     "summary": "WEB · APP · DB 세 대역",
     "detail": "한 VRF 안에 WEB · APP · DB VLAN 을 둡니다. 대역끼리는 L3 VNI 로 라우팅되고, 다른 테넌트와는 격리됩니다.",
     "vlans": [("WEB", 24), ("APP", 24), ("DB", 25)]},
    {"key": "shared", "title": "공유 서비스", "icon": "server", "name": "SHARED",
     "summary": "DNS · NTP · 저장소 같은 공용 대역",
     "detail": "여러 사이트가 같이 쓰는 서버 대역입니다. 사이트 연결(데모)이 되어 있으면 사이트를 넘어 같은 VLAN 으로 늘어납니다.",
     "vlans": [("SVC", 24)]},
    {"key": "dr", "title": "DR 복제", "icon": "copy", "name": "DR-REPL",
     "summary": "사이트 사이 복제용 대역 하나",
     "detail": "DB · 스토리지 복제용 VLAN 하나입니다. lab5 의 DR-REPL(VLAN 320)과 같은 쓰임으로, 두 사이트에 같은 값으로 둡니다.",
     "vlans": [("REPL", 26)]},
    {"key": "dev-test", "title": "개발 · 시험", "icon": "code-xml", "name": "DEVTEST",
     "summary": "DEV · TEST 두 대역",
     "detail": "운영과 VRF 가 달라 운영 대역과 통신하지 않습니다. 시험이 끝나면 템플릿에서 사이트를 빼서 한 번에 회수합니다.",
     "vlans": [("DEV", 24), ("TEST", 24)]},
    {"key": "mgmt", "title": "관리 대역", "icon": "shield", "name": "OOB",
     "summary": "서버 관리 포트(BMC · iLO)용",
     "detail": "서버 관리 포트를 모으는 VLAN 하나입니다. 게이트웨이만 두고, 접근 제어는 경계 방화벽에서 합니다.",
     "vlans": [("MGMT", 24)]},
]
GW_POOL = ipaddress.ip_network("10.100.0.0/16")
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")


def catalog():
    return [{k: p[k] for k in ("key", "title", "icon", "name", "summary", "detail")} |
            {"vlans": [{"role": r, "prefix": n} for r, n in p["vlans"]]} for p in PRESETS]


def _used(sites):
    """사이트들 + 저장된 템플릿에서 쓰는 값"""
    from . import orch
    vlan, vni, l3vlan, nets, names = set(), set(), set(), [], set()
    tens = []
    for s in sites:
        tens += store.raw(s).get("tenants") or []
    tens += [t["tenant"] for t in orch.templates()]
    for t in tens:
        names.add(str(t["name"]))
        vni.add(int(t["l3vni"]))
        if t.get("l3vlan"):
            l3vlan.add(int(t["l3vlan"]))
        for v in t.get("vlans") or []:
            vlan.add(int(v["id"]))
            vni.add(int(v["vni"]))
            nets.append(ipaddress.ip_interface(str(v["gateway"])).network)
    return vlan, vni, l3vlan, nets, names


def _pools(sites):
    """사이트마다 풀이 다르면 모두 안인 값만: 각 풀의 범위를 겹친 것"""
    ps = [resources.pools(store.raw(s)) for s in sites] or [resources.pools({})]
    out = {}
    for k in resources.POOLS:
        ok = None
        for p in ps:
            vals = {n for a, b in p[k] for n in range(a, b + 1)}
            ok = vals if ok is None else ok & vals
        out[k] = sorted(ok)
    return out


def _free(vals, used, n=1, prefer=None):
    got = []
    if prefer:
        got = [x for x in prefer if x in vals and x not in used][:n]
    for x in vals:
        if len(got) == n:
            break
        if x not in used and x not in got:
            got.append(x)
    if len(got) < n:
        raise ValueError("풀에 빈 값이 모자람")
    return got


def suggest(key, sites, name=None):
    p = next((x for x in PRESETS if x["key"] == key), None)
    if not p:
        raise ValueError(f"없는 모양: {key}")
    have = set(store.names())
    sites = [s for s in sites if s in have]
    vlan, vni, l3vlan, nets, names = _used(sites)
    pools = _pools(sites)
    base = name or p["name"]
    if not NAME_RE.match(base):
        raise ValueError("테넌트 이름: 영문으로 시작, 영문·숫자·_- 32자")
    tname, i = base, 2
    while tname in names:                       # 이미 있으면 -2, -3 …
        tname, i = f"{base}-{i}", i + 1
    n = len(p["vlans"])
    # VLAN 은 100 단위 묶음의 첫 빈 자리부터 (사람이 읽기 쉬운 값), VNI 는 10000 + VLAN 을 먼저
    start = next((b for b in range(100, 3900, 100) if all(b + k not in vlan and b + k in set(pools["vlan"]) for k in range(n))), None)
    vids = list(range(start, start + n)) if start else _free(pools["vlan"], vlan, n)
    vnis = []
    for v in vids:
        vnis += _free(pools["l2vni"], vni | set(vnis), 1, prefer=[10000 + v])
    l3 = _free(pools["l3vni"], vni | set(vnis), 1, prefer=[50000 + vids[0]])[0]
    l3v = _free(pools["l3vlan"], l3vlan, 1)[0]
    gws, taken = [], list(nets)
    for (role, plen), vid in zip(p["vlans"], vids):
        net = next(c for c in GW_POOL.subnets(new_prefix=plen) if not any(c.overlaps(x) for x in taken))
        taken.append(net)
        gws.append(f"{net.network_address + 1}/{plen}")
    ten = {"name": tname, "l3vni": l3, "l3vlan": l3v,
           "vlans": [{"id": vid, "vni": vn, "gateway": gw, "name": f"{tname}-{role}"}
                     for (role, _), vid, vn, gw in zip(p["vlans"], vids, vnis, gws)]}
    model._tenants([ten])                       # 형식 확인
    return {"preset": p["key"], "tenant": ten, "sites": sites}

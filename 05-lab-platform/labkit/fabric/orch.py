"""멀티 패브릭 오케스트레이터 (Nexus Dashboard Orchestrator 처럼): 같은 테넌트를 여러 패브릭에 같은 값으로.

  템플릿    테넌트 하나 (이름 · L3 VNI · L3 VLAN · VLAN/VNI/게이트웨이) + 배포할 패브릭(사이트) 목록
  상태      템플릿 × 패브릭: 배포됨 · 다름(어느 값) · 없음 — 패브릭 의도와 비교 + 그 패브릭의 마지막 준수 점검
  배포      패브릭마다 '그 테넌트를 넣은/바꾼 의도' 로 보통의 변경 요청을 만든다 (who=orchestrator).
            apply 면 이어서 차례로 적용 (패브릭 작업은 PNET 세션이 하나라 한 번에 하나)
  빼기      사이트 목록에서 뺀 패브릭에는 그 테넌트를 지우는 변경 요청

패브릭 사이를 잇는 DCI(EVPN Multi-Site BGW)는 아직 없다. 값(VNI · RT 기준 · 게이트웨이)을 맞춰 두는 것까지 — 나중에 DCI 를
붙이면 그대로 늘어난다 (lab5 의 Multi-Site 와 같은 VNI 규칙).
"""
import json
import re
import time

from . import model, policy, store

NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")


def _path():
    d = policy.state_root() / "orchestrator"
    d.mkdir(parents=True, exist_ok=True)
    return d / "templates.json"


def templates():
    p = _path()
    try:
        return json.loads(p.read_text()) if p.exists() else []
    except ValueError:
        return []


def _save(ts):
    p = _path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(ts, ensure_ascii=False, indent=1))
    tmp.replace(p)


def get(name):
    t = next((x for x in templates() if x["name"] == name), None)
    if not t:
        raise ValueError(f"템플릿 {name} 없음")
    return t


def _tenant(t):
    """템플릿의 테넌트 → 의도 형식 (검증 겸)"""
    x = {"name": str(t["name"]), "l3vni": int(t["l3vni"]), "l3vlan": int(t["l3vlan"]),
         "vlans": [{"id": int(v["id"]), "vni": int(v["vni"]), "gateway": str(v["gateway"]),
                    **({"name": str(v["name"])} if v.get("name") else {})} for v in t.get("vlans") or []]}
    model._tenants([x])
    return x


def put(t, sites):
    """템플릿 저장 (새로 · 바꾸기). sites 는 지금 있는 패브릭만"""
    if not NAME.match(str(t.get("name", ""))):
        raise ValueError("템플릿(테넌트) 이름: 영문으로 시작, 영문·숫자·_- 32자")
    ten = _tenant(t)
    have = set(store.names())
    bad = [s for s in sites if s not in have]
    if bad:
        raise ValueError(f"없는 패브릭: {', '.join(bad)}")
    for s in sites:                                  # 패브릭마다 다른 테넌트와 VLAN · VNI 가 겹치지 않는지
        fab, _ = store.load(s)
        others = [x for x in (fab.raw.get("tenants") or []) if x["name"] != ten["name"]]
        try:
            model._tenants(others + [ten])
        except ValueError as e:
            raise ValueError(f"{s}: {e}") from None
    ts = [x for x in templates() if x["name"] != ten["name"]]
    old = next((x for x in templates() if x["name"] == ten["name"]), None)
    ts.append({"name": ten["name"], "tenant": ten, "sites": list(dict.fromkeys(sites)),
               "removed": sorted(set((old or {}).get("sites", [])) - set(sites) | set((old or {}).get("removed", [])) - set(sites)),
               "updated": time.strftime("%Y-%m-%d %H:%M:%S")})
    _save(sorted(ts, key=lambda x: x["name"]))
    return get(ten["name"])


def delete(name):
    t = get(name)
    if t["sites"]:
        raise ValueError("배포된 사이트가 있음 — 먼저 사이트를 모두 빼고 배포(지우기)하세요")
    _save([x for x in templates() if x["name"] != name])


def from_site(fabric, tenant):
    """패브릭의 테넌트 하나로 템플릿을 만든다 (사이트에서 가져오기)"""
    fab, _ = store.load(fabric)
    t = next((x for x in (fab.raw.get("tenants") or []) if x["name"] == tenant), None)
    if not t:
        raise ValueError(f"{fabric} 에 테넌트 {tenant} 없음")
    return put(t, [fabric])


def _same(a, b):
    """의도의 테넌트 a 와 템플릿 b 비교 → 다른 항목 목록"""
    out = []
    for k in ("l3vni", "l3vlan"):
        if int(a.get(k, 0)) != int(b[k]):
            out.append(f"{k} {a.get(k)} → {b[k]}")
    av = {int(v["id"]): v for v in a.get("vlans") or []}
    bv = {int(v["id"]): v for v in b["vlans"]}
    for vid in sorted(set(av) | set(bv)):
        x, y = av.get(vid), bv.get(vid)
        if not x:
            out.append(f"VLAN {vid} 없음")
        elif not y:
            out.append(f"VLAN {vid} 더 있음")
        elif int(x["vni"]) != int(y["vni"]) or str(x["gateway"]) != str(y["gateway"]):
            out.append(f"VLAN {vid} {x['vni']} {x['gateway']} → {y['vni']} {y['gateway']}")
    return out


def status():
    """템플릿마다 사이트별 상태"""
    fabs = {}
    for n in store.names():
        try:
            fabs[n] = store.raw(n)
        except Exception:
            pass
    out = []
    for t in templates():
        rows = []
        for s in sorted(set(t["sites"]) | set(t.get("removed", []))):
            if s not in fabs:
                rows.append({"fabric": s, "state": "gone", "detail": "패브릭이 없음"})
                continue
            cur = next((x for x in fabs[s].get("tenants") or [] if x["name"] == t["name"]), None)
            want = s in t["sites"]
            lc = policy.last_check(s) or {}
            base = {"fabric": s, "compliant": lc.get("result") == "ok" if lc else None, "checked": lc.get("time")}
            if want and not cur:
                rows.append({**base, "state": "missing", "detail": "패브릭 의도에 없음 — 배포 필요"})
            elif want:
                d = _same(cur, t["tenant"])
                rows.append({**base, "state": "diff" if d else "synced", "detail": " · ".join(d) or "같음"})
            elif cur:
                rows.append({**base, "state": "remove", "detail": "사이트에서 뺐음 — 배포하면 지움"})
        out.append({**t, "rows": rows, "pending": sum(r["state"] in ("missing", "diff", "remove") for r in rows)})
    return out


def plan(name):
    """배포할 일: [(패브릭, 새 tenants 목록, 바꿀 내용 한 줄)] — 이미 같은 사이트는 뺀다"""
    t = get(name)
    st = next(x for x in status() if x["name"] == name)
    out = []
    for r in st["rows"]:
        if r["state"] not in ("missing", "diff", "remove"):
            continue
        cur = store.raw(r["fabric"]).get("tenants") or []
        if r["state"] == "remove":
            new = [x for x in cur if x["name"] != name]
            if not new:
                raise ValueError(f"{r['fabric']}: 테넌트가 하나는 남아야 함 — {name} 을 뺄 수 없음")
            what = f"{name} 지우기"
        else:
            new = [x for x in cur if x["name"] != name] + [t["tenant"]]
            what = f"{name} {'넣기' if r['state'] == 'missing' else '맞추기 (' + r['detail'] + ')'}"
        out.append((r["fabric"], new, what))
    return out


def forget_removed(name, fabric):
    """지우기를 적용한 사이트는 removed 목록에서 뺀다"""
    ts = templates()
    for t in ts:
        if t["name"] == name and fabric in t.get("removed", []):
            t["removed"] = [x for x in t["removed"] if x != fabric]
    _save(ts)

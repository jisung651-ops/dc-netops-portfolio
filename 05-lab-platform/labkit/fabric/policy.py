"""테넌트 정책: 의도 파일의 tenants 를 바꾸고 → 미리 보기 → 적용 → 점검. 백업 · 변경 기록을 남긴다.

  diff(old, new)            빠진 테넌트 · VLAN, 새 테넌트 · VLAN
  preview(old, new)         리프마다 지울 줄(장비에 있는 것만) · 넣을 줄(장비에 없는 것만)
  apply(old, new)           백업 → 지우기 → 넣기 → 저장 → 원격 VTEP · 호스트 확인 → 기록
  check(fab)                준수 점검: 단계별 의도 줄이 장비에 다 있는지 + 의도에 없는 VRF · VNI
  backup(fab)               running-config 를 시각 폴더에 (적용 직전에도 자동)

장비 접속은 관리망 API (deploy.Run.driver). 상태 파일: <STATE>/<패브릭>/backups · changes.jsonl
"""
import json
import os
import re
import time
from pathlib import Path

from . import confdiff, impact, render

STAGES = ("mgmt", "underlay", "overlay", "tenant", "dci")


def state_root():
    env = os.environ.get("LABKIT_STATE")
    if env:
        return Path(env)
    sys_dir = Path("/var/lib/labkit")
    if sys_dir.is_dir() and os.access(sys_dir, os.W_OK):
        return sys_dir / "fabrics"
    return Path.home() / ".local/share/labkit/fabrics"


def state_dir(name):
    d = state_root() / name
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---- 작업 중 표시: 포털 작업이 장비를 바꾸는 동안 수집기의 준수 점검 · 엔드포인트 수집이 엉뚱한 차이를 남기지 않게
BUSY_MAX = 3600


class busy:
    def __init__(self, name):
        self.p = state_dir(name) / ".busy"

    def __enter__(self):
        self.p.write_text(str(time.time()))
        return self

    def __exit__(self, *a):
        try:
            self.p.unlink()
        except FileNotFoundError:
            pass


def is_busy(name):
    p = state_root() / name / ".busy"
    try:
        return time.time() - float(p.read_text() or 0) < BUSY_MAX
    except (FileNotFoundError, ValueError):
        return False


# ---- 바뀐 것 계산 (장비 없이)
def diff(old, new):
    o = {t["name"]: t for t in old.tenants}
    n = {t["name"]: t for t in new.tenants}
    gone_t = [o[k] for k in o if k not in n]
    new_t = [n[k] for k in n if k not in o]
    gone_v, new_v, changed = [], [], []
    for k in o.keys() & n.keys():
        ov = {v["id"]: v for v in o[k]["vlans"]}
        nv = {v["id"]: v for v in n[k]["vlans"]}
        gone_v += [(o[k], ov[i]) for i in ov if i not in nv]
        new_v += [(n[k], nv[i]) for i in nv if i not in ov]
        for i in ov.keys() & nv.keys():
            if (ov[i]["vni"], ov[i]["gateway"]) != (nv[i]["vni"], nv[i]["gateway"]):
                gone_v.append((o[k], ov[i]))           # VNI · 게이트웨이가 바뀐 VLAN 은 지우고 다시
                new_v.append((n[k], nv[i]))
        if o[k]["l3vni"] != n[k]["l3vni"] or o[k]["l3vlan"] != n[k]["l3vlan"]:
            changed.append(k)
    if changed:
        raise ValueError(f"테넌트 {', '.join(changed)} 의 L3 VNI/VLAN 은 바꿀 수 없음 — 테넌트를 지우고 새로 만드세요")
    oh = {h.name: h for h in old.hosts}
    moved = [(h.name, oh[h.name].vlan, h.vlan) for h in new.hosts if h.name in oh and oh[h.name].vlan != h.vlan]
    ff = []
    for dv in new.devices:
        od = next((x for x in old.devices if x.name == dv.name), None)
        a, b = (od.freeform if od else []), dv.freeform
        if a != b:
            ff.append((dv.name, a, b))
    return {"gone_tenants": gone_t, "new_tenants": new_t, "gone_vlans": gone_v, "new_vlans": new_v,
            "ports": port_diff(old, new), "hosts": moved, "freeform": ff, "dci": dci_diff(old, new)}


def dci_diff(old, new):
    """사이트 연결(데모)이 바뀌었으면 {"gone": 빠진 상대, "all": 연결을 통째로 뺌, "before","after": 상대 수}"""
    a, b = old.multisite, new.multisite
    if a == b:
        return None
    ap, bp = (a or {}).get("peers") or [], (b or {}).get("peers") or []
    return {"gone": [p for p in ap if p not in bp], "all": bool(a) and not b, "before": len(ap), "after": len(bp),
            "readdr": bool(a and b) and (a["prefix"] != b["prefix"] or a["mtu"] != b["mtu"])}


PHYS = re.compile(r"^interface (Ethernet|Eth)\S*\d$")


def _gone_ff(a, b):
    """자유 설정에서 빠진 경로. 블록 머리가 통째로 빠지면 머리 하나만 지우면 됨 (no ip access-list X).
    물리 포트 블록은 지울 수 없으므로 안쪽 줄을 하나씩"""
    keep = set(confdiff.paths(b))
    gone = [x for x in confdiff.paths(a) if x not in keep]
    gs = set(gone)
    out = []
    for x in gone:
        if any(x[:i] in gs and not PHYS.match(x[i - 1]) for i in range(1, len(x))):
            continue                       # 부모 블록을 통째로 지움
        if len(x) == 1 and PHYS.match(x[0]):
            continue                       # 물리 포트 머리는 지우지 않음 (안쪽 줄만)
        out.append(x)
    return out


def negate_paths(ps):
    """자유 설정에서 뺀 줄(경로) → 지울 경로. 마지막 줄 앞에 'no ', 부모 줄은 그대로.
    'no X' 를 뺀 것은 되돌릴 수 없으므로(원래 값을 모름) 건너뜀"""
    return [p[:-1] + ("no " + p[-1],) for p in ps if not p[-1].startswith("no ")]


def _unpaths(ps):
    """경로 목록 → 들여쓴 줄 (부모 줄은 한 번만)"""
    out, sent = [], set()
    for p in ps:
        for i in range(1, len(p) + 1):
            if p[:i] not in sent:
                out.append("  " * (i - 1) + p[i - 1])
                sent.add(p[:i])
    return out


def port_diff(old, new):
    """포트 설정(의도 interfaces:)이 바뀐 곳 [(장비, 포트, 종류, 전, 후)]"""
    out = []
    for d in new.devices:
        od = next((x for x in old.devices if x.name == d.name), None)
        before = od.ports if od else {}
        for n in sorted(set(before) | set(d.ports)):
            if before.get(n, {}) != d.ports.get(n, {}):
                out.append((d.name, n, d.port_kind(n), before.get(n, {}), d.ports.get(n, {})))
    return out


KIND = {"fabric": "패브릭 링크", "host": "호스트 포트", "free": "빈 포트", "dci": "DCI 포트"}


def port_text(c):
    if not c:
        return "기본값"
    out = []
    if c.get("description"):
        out.append(f"설명 '{c['description']}'")
    if c.get("vlan"):
        out.append(f"VLAN {c['vlan']}")
    out.append("끔" if c.get("shutdown") else "켬")
    return " · ".join(out)


def summary(d):
    out = []
    out += [f"+ 테넌트 {t['name']} (L3 VNI {t['l3vni']}, VLAN {', '.join(str(v['id']) for v in t['vlans'])})"
            for t in d["new_tenants"]]
    out += [f"+ {t['name']} VLAN {v['id']} → VNI {v['vni']} gw {v['gateway']}" for t, v in d["new_vlans"]]
    out += [f"- 테넌트 {t['name']}" for t in d["gone_tenants"]]
    out += [f"- {t['name']} VLAN {v['id']} (VNI {v['vni']})" for t, v in d["gone_vlans"]]
    out += [f"~ {dn} {n} ({KIND[k]}): {port_text(a)} → {port_text(b)}" for dn, n, k, a, b in d.get("ports", [])]
    out += [f"~ 호스트 {n}: VLAN {a} → {b}" for n, a, b in d.get("hosts", [])]
    for dn, a, b in d.get("freeform", []):
        pa, pb = set(confdiff.paths(a)), set(confdiff.paths(b))
        out.append(f"~ {dn} 자유 설정: +{len(pb - pa)} −{len(pa - pb)} 줄")
    x = d.get("dci")
    if x:
        if x["all"]:
            out.append("- 사이트 연결 (데모)")
        elif not x["before"]:
            out.append(f"+ 사이트 연결 (데모): 상대 BGW {x['after']}대")
        else:
            out.append(f"~ 사이트 연결 (데모): 상대 BGW {x['before']} → {x['after']}대")
    return out


def _block(lines, head):
    """렌더된 줄에서 'interface X' 블록 전체"""
    out, on = [], False
    for l in lines:
        if not l.startswith(" "):
            on = l == head
        if on:
            out.append(l)
    return out


def delete_lines(old, dev, d):
    gone = {"tenants": d["gone_tenants"], "vlans": d["gone_vlans"]}
    if not gone["tenants"] and not gone["vlans"]:
        return []
    return render.lines(old, dev, "tenant_delete", gone=gone)


# ---- 장비와 함께
def preview(run, old, new):
    """장비마다 {"delete": [...], "add": [...]} — 장비 running-config 와 비교해 꼭 필요한 줄만.
    테넌트는 리프에, 포트 설정은 그 포트가 있는 장비에. 설정을 걷어 낸 빈 포트는 'default interface' 뒤 새 블록 전체."""
    d = diff(old, new)
    out = {"changes": summary(d), "devices": {}}
    touched = {dn for dn, *_ in d["ports"]} | {dn for dn, *_ in d["freeform"]}
    gone_ff = {dn: _gone_ff(a, b) for dn, a, b in d["freeform"]}
    fabric_ports = {dn for dn, n, k, *_ in d["ports"] if k == "fabric"}
    devs = [x for x in new.devices if x.vtep_role or x.name in touched]
    olddev = {x.name: x for x in old.devices}

    def one(dev):
        drv = run.driver(dev.name, dev.platform.name)
        rc = drv.running()
        dl = confdiff.removable(delete_lines(old, dev, d), rc) if dev.vtep_role else []
        if d["dci"] and dev.role == "bgw" and dev.name in olddev:          # 사이트 연결(데모)에서 빠진 상대 · 통째로 빼기
            x = d["dci"]
            dl += confdiff.removable(render.lines(old, olddev[dev.name], "dci_delete", gone=x["gone"], all=x["all"]), rc)
            if x["all"] and any(p[0] == f"interface {dev.dci.ifname}" and len(p) > 1 for p in confdiff.tree(rc)):
                dl.append(f"default interface {dev.dci.ifname}")
        if gone_ff.get(dev.name):
            dl += confdiff.removable(_unpaths(negate_paths(gone_ff[dev.name])), rc)
        reset = [n for dn, n, k, a, b in d["ports"] if dn == dev.name and k == "free" and a]
        dl += [f"default interface {n}" for n in reset]
        want = render.lines(new, dev, "tenant")
        al = confdiff.missing(want, rc, dev.platform.name)
        if dev.name in fabric_ports:
            al += confdiff.missing(render.lines(new, dev, "underlay"), rc, dev.platform.name)
        if d["dci"] and dev.role == "bgw":
            al += confdiff.missing(render.lines(new, dev, "dci"), rc, dev.platform.name)
        for n in reset:              # 기본값으로 돌린 뒤 다시 넣을 블록 (장비에 있던 줄도 지워지므로 전부)
            blk = _block(want, f"interface {n}")
            al = [l for l in al if l not in blk] + blk if blk else al
        out["devices"][dev.name] = {"delete": dl, "add": al, "via": _via(drv)}
    run.each(devs, one)
    out["impact"] = _impact(lambda tb: impact.analyze(old, new, d, out, tb), old.name)
    return out


def _impact(fn, name):
    """영향 분석 (엔드포인트 표와 함께). 분석이 실패해도 미리 보기는 막지 않음"""
    from . import endpoints
    try:
        return fn(endpoints.table(name))
    except Exception as e:
        return {"level": "mid", "label": "보통", "items": [{"level": "mid", "what": "영향 분석 실패", "detail": str(e)[:200]}],
                "devices": {}, "endpoints": 0}


def _via(drv):
    return "api" if hasattr(drv, "PATH") else "console"


def backup(run, fab, tag="manual"):
    ts = time.strftime("%Y%m%d-%H%M%S")
    d = state_dir(fab.name) / "backups" / f"{ts}-{tag}"
    d.mkdir(parents=True, exist_ok=True)

    def one(dev):
        drv = run.driver(dev.name, dev.platform.name)
        (d / f"{dev.name}.cfg").write_text(drv.running())
    run.each(fab.devices, one)
    _kick()
    return d.name


def _kick():
    """새 백업이 생김 → 바깥 보관(Git) 이 다음 주기에 보냄"""
    try:
        from .. import offsite
        offsite.kick()
    except Exception:
        pass


def built(name):
    """PNET 에 지어 본 패브릭인지: 짓기 · 가져오기가 끝난 표시, 없으면(옛 패브릭) 변경 이력이나 백업이 있는지.
    저장만 하고 짓지 않은 패브릭은 관제하지 않는다 (응답 없음 경보가 쌓이지 않게)"""
    d = state_dir(name)
    return (d / "built").exists() or (d / "changes.jsonl").exists() or (d / "backups").exists()


def mark_built(name):
    (state_dir(name) / "built").write_text(time.strftime("%Y-%m-%d %H:%M:%S"))


def backups(name):
    b = state_dir(name) / "backups"
    if not b.exists():
        return []
    return [{"id": p.name, "devices": sorted(x.stem for x in p.glob("*.cfg"))}
            for p in sorted(b.iterdir(), reverse=True) if p.is_dir()]


def backup_file(name, bid, dev):
    p = state_dir(name) / "backups" / bid / f"{dev}.cfg"
    if "/" in bid or "/" in dev or not p.exists():
        raise ValueError("백업 없음")
    return p.read_text()


# 시각 · 저장 시각처럼 설정과 상관없이 바뀌는 줄 (자동 백업에서 '바뀜' 으로 보지 않음)
VOLATILE = re.compile(r"^(?:!Time:|!Running configuration last done at|! ?Command:|! Startup-config last modified|"
                      r"! device: |ntp clock-period).*$", re.M)


def _stable(text):
    return VOLATILE.sub("", text).strip()


def latest(name, dev):
    """장비의 가장 최근 백업 (id, 본문) 또는 (None, None)"""
    for b in backups(name):
        if dev in b["devices"]:
            return b["id"], backup_file(name, b["id"], dev)
    return None, None


def auto_backup(name, configs):
    """{장비: running} 중 최근 백업과 다른 것만 새 버전으로 (oxidized 방식). 바뀐 장비 목록"""
    changed = [dn for dn, rc in configs.items() if rc and _stable(rc) != _stable(latest(name, dn)[1] or "")]
    if not changed:
        return [], None
    bid = time.strftime("%Y%m%d-%H%M%S") + "-auto"
    d = state_dir(name) / "backups" / bid
    d.mkdir(parents=True, exist_ok=True)
    for dn in changed:
        (d / f"{dn}.cfg").write_text(configs[dn])
    log_change(name, {"action": "backup.auto", "result": "done", "backup": bid, "who": "monitor",
                      "devices": {dn: {"changed": True} for dn in changed}})
    _kick()
    return changed, bid


def previous(name, bid, dev):
    """그 백업 바로 전의 같은 장비 백업 id"""
    ids = [b["id"] for b in backups(name) if dev in b["devices"]]
    i = ids.index(bid) if bid in ids else -1
    return ids[i + 1] if 0 <= i < len(ids) - 1 else None


def config_diff(name, dev, a, b):
    """같은 장비의 백업 a → b unified diff (시각 줄 제외)"""
    import difflib
    ta, tb = backup_file(name, a, dev), backup_file(name, b, dev)
    return "".join(difflib.unified_diff(_stable(ta).splitlines(True), _stable(tb).splitlines(True),
                                        fromfile=f"{dev} {a}", tofile=f"{dev} {b}", n=3))


def log_change(name, entry):
    entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}
    with open(state_dir(name) / "changes.jsonl", "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def history(name, limit=100):
    p = state_dir(name) / "changes.jsonl"
    if not p.exists():
        return []
    rows = []
    for line in p.read_text().splitlines()[-limit:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return list(reversed(rows))


class StaleRequest(ValueError):
    """승인 때 다시 계산한 줄이 요청(미리 보기) 때와 다름: 그 사이 장비나 의도가 바뀜"""


def _same(pv_devices, expect):
    strip = lambda d: {k: {"delete": v.get("delete") or [], "add": v.get("add") or []} for k, v in (d or {}).items()}
    return strip(pv_devices) == strip(expect)


def _push(run, devs, pv, entry):
    """리프(또는 장비)마다 지울 줄 → 넣을 줄 → 저장. 바꿀 게 없으면 손대지 않음."""
    def one(dev):
        x = pv["devices"].get(dev.name) or {}
        dl, al = x.get("delete") or [], x.get("add") or []
        if dl or al:
            drv = run.driver(dev.name, dev.platform.name)
            if dl:
                drv.configure(dl)
            if al:
                drv.configure(al)
            drv.save()
        entry["devices"][dev.name] = {"deleted": len(dl), "added": len(al)}
        run.say(f"{dev.name}: " + (f"지움 {len(dl)}줄 · 넣음 {len(al)}줄 · 저장" if dl or al else "바꿀 것 없음"))
    run.each(devs, one)


def _snap(run, fab, tag):
    """전후 비교용 스냅숏. 실패해도 변경은 계속 (기록만)"""
    from . import snapshot
    try:
        return snapshot.take(run, fab, tag)["id"]
    except Exception as e:
        run.say(f"스냅숏 실패 ({tag}): {str(e)[:120]}")
        return None


def _delta(run, name, entry, before, after):
    from . import snapshot
    if not (before and after):
        return
    rows = snapshot.diff(snapshot.load(name, before), snapshot.load(name, after))
    entry["delta"] = {"before": before, "after": after, **snapshot.summary(rows)}
    d = entry["delta"]
    run.say(f"전후 비교: 나빠짐 {d['bad']} · 줄어듦 {d['warn']} · 늘어남 {d['info']}")


def apply(run, old, new, who="", hosts=True, on_pushed=None, expect=None, note=None, guard=None):
    """미리 보기와 같은 계산으로 지우고 넣는다. 실패해도 기록은 남긴다.
    on_pushed: 리프 적용·저장이 끝나면 부른다 (의도 파일 저장). 그 뒤 확인이 실패해도 장비는 이미 새 설정이므로
    의도도 새것이어야 준수 점검이 엉뚱한 차이를 안 낸다 (12/26).
    expect: 승인한 요청의 줄. 다시 계산한 줄과 다르면 아무것도 안 하고 StaleRequest."""
    t0 = time.time()
    pv = preview(run, old, new)
    if expect is not None and not _same(pv["devices"], expect):
        raise StaleRequest("미리 보기 뒤 장비나 의도가 바뀌었습니다 — 다시 미리 보기 하세요")
    if guard is False and pv["impact"]["level"] == "high":           # 바로 적용(API): 영향 높음은 confirm 없이 안 함
        raise ValueError("영향 높음: " + " / ".join(i["what"] for i in pv["impact"]["items"] if i["level"] == "high")
                         + f" — 확인했으면 confirm 에 패브릭 이름({old.name})을 넣어 다시 보내세요")
    entry = {"action": "tenant.apply", "who": who, "changes": pv["changes"], "devices": {}, "result": "failed",
             "stage": "push",
             # 되돌리기용: 바꾸기 전 · 후 테넌트 (의도 파일 형식 그대로)
             "tenants_before": old.raw.get("tenants") or [], "tenants_after": new.raw.get("tenants") or [],
             "interfaces_before": old.raw.get("interfaces") or [], "interfaces_after": new.raw.get("interfaces") or [],
             "hosts_before": old.raw.get("hosts") or [], "hosts_after": new.raw.get("hosts") or [],
             "freeform_before": old.raw.get("freeform") or {}, "freeform_after": new.raw.get("freeform") or {}}
    if note:
        entry["note"] = note
    try:
        before = _snap(run, old, "before")
        entry["backup"] = backup(run, new, "before-tenant")
        run.say(f"[p1] 백업 {entry['backup']} · 스냅숏 {before}")
        run.say("[p2] 장비에 적용")
        _push(run, [x for x in new.devices if x.name in pv["devices"]], pv, entry)
        entry["stage"] = "verify"
        if on_pushed:
            on_pushed()
        run.fab = new                       # 확인 · 호스트는 새 의도로 (호스트 VLAN · 주소가 바뀔 수 있음)
        run.say("[p3] 원격 VTEP 확인")
        run.check("tenant")
        if new.multisite and dci_diff(old, new):
            run.check("dci")
        if hosts and new.hosts:
            run.connect()
            run.hosts()
        run.say("[p4] 준수 점검")
        entry["compliant"] = check(run, new, who=who)["ok"]
        run.say("준수" if entry["compliant"] else "의도와 다른 곳이 남음 — 준수 탭 확인")
        _delta(run, new.name, entry, before, _snap(run, new, "after"))
        entry["result"] = "done"
    except Exception as e:
        entry["error"] = str(e)[:500]
        raise
    finally:
        entry["seconds"] = round(time.time() - t0)
        log_change(new.name, entry)
    return entry


# ---- 드리프트 바로잡기: 의도 전체(관리망~테넌트)를 기준으로 빠진 줄은 넣고, 의도에 없는 VRF · VNI 는 지운다
def remediate_preview(run, fab):
    out = {"changes": [], "devices": {}}

    def one(dev):
        drv = run.driver(dev.name, dev.platform.name)
        rc = drv.running()
        al = []
        for st in STAGES:
            al += confdiff.missing(render.lines(fab, dev, st), rc, dev.platform.name)
        dl = confdiff.extra_delete(dev.platform.name, rc, fab) if dev.vtep_role else []
        out["devices"][dev.name] = {"delete": dl, "add": al, "via": _via(drv)}
    run.each(fab.devices, one)
    for dn, x in sorted(out["devices"].items()):
        if x["delete"] or x["add"]:
            out["changes"].append(f"~ {dn}: 지울 줄 {len(x['delete'])} · 넣을 줄 {len(x['add'])}")
    out["impact"] = _impact(lambda tb: impact.remediate(fab, out, tb), fab.name)
    return out


def remediate(run, fab, who="", expect=None):
    t0 = time.time()
    pv = remediate_preview(run, fab)
    if expect is not None and not _same(pv["devices"], expect):
        raise StaleRequest("미리 보기 뒤 장비가 바뀌었습니다 — 다시 미리 보기 하세요")
    entry = {"action": "remediate", "who": who, "changes": pv["changes"], "devices": {}, "result": "failed"}
    try:
        before = _snap(run, fab, "before")
        entry["backup"] = backup(run, fab, "before-remediate")
        run.say(f"[r1] 백업 {entry['backup']} · 스냅숏 {before}")
        run.say("[r2] 의도대로 맞춤")
        _push(run, fab.devices, pv, entry)
        run.say("[r3] 준수 점검")
        entry["compliant"] = check(run, fab, who=who)["ok"]
        run.say("준수" if entry["compliant"] else "아직 다른 곳이 남음 — 준수 탭 확인")
        _delta(run, fab.name, entry, before, _snap(run, fab, "after"))
        entry["result"] = "done"
    except Exception as e:
        entry["error"] = str(e)[:500]
        raise
    finally:
        entry["seconds"] = round(time.time() - t0)
        log_change(fab.name, entry)
    return entry


# ---- 변경 요청: 미리 보기 결과를 요청으로 남기고, 승인하면 같은 줄일 때만 적용
REQ_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[a-z]+$")


def _req_dir(name):
    d = state_dir(name) / "requests"
    d.mkdir(parents=True, exist_ok=True)
    return d


def request_new(name, kind, pv, who="", tenants=None, note=None, interfaces=None, hosts=None, freeform=None, multisite=None):
    rid = time.strftime("%Y%m%d-%H%M%S") + "-" + {"tenant": "tenant", "remediate": "remediate"}[kind]
    r = {"id": rid, "kind": kind, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "who": who, "status": "pending",
         "changes": pv["changes"], "devices": {k: {"delete": v["delete"], "add": v["add"]} for k, v in pv["devices"].items()}}
    if pv.get("impact"):
        r["impact"] = pv["impact"]
    if tenants is not None:
        r["tenants"] = tenants
    if interfaces is not None:
        r["interfaces"] = interfaces
    if hosts is not None:
        r["hosts"] = hosts
    if freeform is not None:
        r["freeform"] = freeform
    if multisite is not None:
        r["multisite"] = multisite
    if note:
        r["note"] = note
    (_req_dir(name) / f"{rid}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1))
    return r


def request_get(name, rid):
    if not REQ_ID.match(rid or ""):
        raise ValueError("요청 id 형식이 아님")
    p = _req_dir(name) / f"{rid}.json"
    if not p.exists():
        raise ValueError(f"요청 {rid} 없음")
    return json.loads(p.read_text())


def request_set(name, rid, **kv):
    r = request_get(name, rid)
    r.update(kv)
    (_req_dir(name) / f"{rid}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1))
    return r


def requests(name, limit=50):
    d = state_dir(name) / "requests"
    if not d.exists():
        return []
    out = []
    for p in sorted(d.glob("*.json"), reverse=True)[:limit]:
        try:
            out.append(json.loads(p.read_text()))
        except ValueError:
            pass
    return out


def rollback_target(name, when):
    """변경 이력의 그 적용 기록 → 바꾸기 전 의도 {"tenants", "interfaces"} (interfaces 는 기록에 있을 때만)"""
    for h in history(name, 1000):
        if h.get("time") == when and h.get("action") == "tenant.apply":
            if "tenants_before" not in h:
                raise ValueError("이 기록에는 되돌릴 정보가 없음 (예전 버전 기록)")
            return {"tenants": h["tenants_before"], "interfaces": h.get("interfaces_before"), "hosts": h.get("hosts_before"),
                    "freeform": h.get("freeform_before")}
    raise ValueError("그 시각의 테넌트 적용 기록이 없음")


def last_check(name):
    for h in history(name, 500):
        if h.get("action") == "check":
            return h
    return None


def check(run, fab, log="always", who=""):
    """준수 점검: 장비마다 단계별 빠진 줄 수 · 줄 · 의도에 없는 VRF/VNI.
    log='change' 는 결과(장비별 준수 · 줄 수)가 마지막 기록과 다를 때만 변경 이력에 남긴다 (관제 주기 점검)."""
    out = {}

    def one(dev):
        drv = run.driver(dev.name, dev.platform.name)
        rc = drv.running()
        r = {"via": _via(drv), "stages": {}, "extra": []}
        for st in STAGES:
            miss = confdiff.missing(render.lines(fab, dev, st), rc, dev.platform.name)
            r["stages"][st] = miss
        if dev.vtep_role:
            r["extra"] = confdiff.extra(dev.platform.name, rc, fab)
        r["ok"] = not any(r["stages"].values()) and not r["extra"]
        out[dev.name] = r
    run.each(fab.devices, one)
    ok = all(v["ok"] for v in out.values())
    devs = {k: {"ok": v["ok"], "missing": sum(len(x) for x in v["stages"].values()), "extra": len(v["extra"])}
            for k, v in sorted(out.items())}
    prev = last_check(fab.name) if log == "change" else None
    if log == "always" or (log == "change" and (not prev or prev.get("devices") != devs)):
        log_change(fab.name, {"action": "check", "result": "ok" if ok else "drift", "devices": devs, "who": who})
    return {"ok": ok, "devices": out, "summary": devs}

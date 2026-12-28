"""장비 교체(RMA)와 이미지 바꾸기 (Nexus Dashboard 의 Device Replace · Image Management 처럼).

둘 다 노드 하나를 처음부터 다시 세운다. 다른 점은 이미지를 바꾸느냐뿐이다.

  사전 점검   precheck()  이미지가 PNET 에 있는지 · 같은 제조사인지 · 호환 표 · 지금 BGP 상태 · 영향 받는 호스트
  교체        replace()   스냅숏(전)·백업 → 끄기 → (이미지 바꾸기 · 의도에 저장) → 디스크 지우기 → 켜기
                          → Day-0 → 의도 적용(그 장비만, 검증은 전체) → 호스트 ping → 스냅숏(후)·전후 비교 → 준수 점검

이미지를 되돌릴 때(다운그레이드)도 같은 길로 간다. 설정은 늘 의도에서 다시 만들므로 버전마다 따로 옮길 것이 없다.
"""
import time

from . import platforms, policy, snapshot
from .deploy import STAGES

# 노드 하나를 다시 세우는 데 걸린 시간 (PNET .149, 12/26 실측: vEOS 14~18분 — ZTP·multi-agent 재부팅 두 번). 사전 점검 화면의 '예상' 에 쓴다
MINUTES = {"nxos": 20, "eos": 16}


def _check(out, item, level, detail):
    out.append({"item": item, "level": level, "detail": detail})


def precheck(fab, name, image=None, avail=None, state=None, peers=None):
    """→ {"ok", "kind", "checks": [{item, level(ok·warn·bad·info), detail}], "minutes"}
    avail: PNET 에 있는 이미지 목록 · state: 대상 장비 snapshot.device_state (닿지 않으면 None)
    peers: {장비: device_state} 다른 장비 (이웃 BGP 가 그 장비를 보고 있는지)"""
    d = fab.device(name)
    out = []
    if not d:
        return {"ok": False, "kind": None, "checks": [{"item": "장비", "level": "bad", "detail": f"{name} 없음"}]}
    kind = "image" if image and image != d.image else "rma"
    target = image or d.image
    _check(out, "작업", "info", (f"이미지 바꾸기 {d.image} → {target}" if kind == "image" else f"장비 교체 (같은 이미지 {d.image})"))
    try:
        pf = platforms.of_image(target)
    except ValueError as e:
        pf = None
        _check(out, "이미지", "bad", str(e))
    if pf and pf.name != d.platform.name:
        _check(out, "제조사", "bad", f"{d.platform.label} 장비에 {pf.label} 이미지는 못 넣음 (포트 이름·설정 문법이 다름)")
    elif pf:
        _check(out, "제조사", "ok", d.platform.label)
    if avail is not None:
        _check(out, "PNET 이미지", "ok" if target in avail else "bad",
               "있음" if target in avail else f"{target} 가 PNET 에 없음 (/opt/unetlab/addons/qemu)")
    st = platforms.status(target, d.role)
    _check(out, "호환 표", {"verified": "ok", "untested": "warn"}.get(st, "bad"),
           {"verified": f"{d.role} 역할 검증됨", "untested": f"{d.role} 역할은 아직 끝까지 돌려 보지 않은 조합"}.get(st, "지원 안 함"))
    if state is None:
        _check(out, "현재 상태", "info" if kind == "rma" else "warn",
               "장비에 닿지 않음" + (" — 고장 난 장비 교체라면 정상" if kind == "rma" else " — 백업·전 스냅숏에서 빠짐"))
    else:
        cur = state.get("version") or "?"
        _check(out, "현재 버전", "info", cur)
        bad = [ip for afi in ("bgp", "evpn") for ip, s in (state.get(afi) or {}).items() if str(s).lower() != "established"]
        _check(out, "BGP 이웃", "warn" if bad else "ok", f"안 붙은 이웃 {', '.join(bad)}" if bad else "모두 Established")
    if d.role == "spine":
        others = [x.name for x in fab.by_role("spine") if x.name != name]
        _check(out, "영향", "warn" if not others else "info",
               "스파인이 하나뿐 — 작업 중 리프끼리 통신이 끊김" if not others else
               f"작업 중 트래픽은 {', '.join(others)} 로 (ECMP 한 갈래가 빠짐)")
    else:
        hs = [h.name for h in fab.hosts if h.leaf == name]
        _check(out, "영향", "warn" if hs else "info",
               f"이 리프의 호스트 {', '.join(hs)} 는 작업 중 끊김 (단일 연결)" if hs else "붙은 호스트 없음")
    if peers is not None and state is not None:
        lo = d.lo0.split("/")[0]
        seen = [p for p, s in peers.items() if lo in (s.get("bgp") or {}) or lo in (s.get("evpn") or {})]
        if seen:
            _check(out, "이웃이 보는 세션", "info", f"{', '.join(sorted(seen))} 의 BGP 가 작업 중 잠시 내려감")
    rs = node_resources(fab, name) if not pf or pf.name == d.platform.name else None
    if rs:
        _check(out, "자원", "info", f"vCPU {rs['cpu']} · 램 {rs['ram']} MB 로 켬 (의도의 역할별 값, 없으면 플랫폼 기본) — PNET 노드와 다르면 끈 김에 맞춤")
    _check(out, "설정", "ok", "의도에서 다시 만듦 (테넌트·인터페이스·자유 설정 포함) — 옮길 설정 없음")
    mins = MINUTES.get(d.platform.name, 15)
    return {"ok": not any(c["level"] == "bad" for c in out), "kind": kind, "device": name, "image": target,
            "current": d.image, "minutes": mins, "checks": out}


def node_resources(fab, name):
    """장비에 줄 vCPU · 램: 의도 파일의 역할별 값, 없으면 플랫폼 기본"""
    d = fab.device(name)
    r = fab.raw.get(d.role) or {}
    return {"cpu": int(r.get("cpu", d.platform.cpu)), "ram": int(r.get("ram", d.platform.ram))}


def replace(run, fab, name, image=None, who="", reload_fab=None, save_image=None):
    """노드 하나를 다시 세운다. reload_fab(): 이미지를 의도에 저장한 뒤 새 Fabric 을 돌려준다.
    save_image(image): 의도 파일에 이미지 저장 (PNET 노드를 바꾼 직후 — 그 뒤 실패해도 의도가 PNET 과 같도록)."""
    d = fab.device(name)
    if not d:
        raise ValueError(f"없는 장비: {name}")
    kind = "image" if image and image != d.image else "rma"
    entry = {"action": kind, "who": who, "device": name, "image_before": d.image, "image_after": image or d.image,
             "result": "failed", "stage": "pre"}
    t0 = time.time()
    try:
        run.connect()
        run.say(f"[r0] {'이미지 바꾸기' if kind == 'image' else '장비 교체'}: {name} ({d.image}"
                + (f" → {image})" if kind == "image" else ")"))
        before = policy._snap(run, fab, f"{kind}-before")
        try:
            entry["backup"] = policy.backup(run, fab, kind)
            run.say(f"백업 {entry['backup']}")
        except Exception as e:                 # 고장 난 장비는 백업이 안 된다 — 교체는 계속
            run.say(f"백업 일부 실패 ({str(e)[:120]}) — 계속")
        entry["stage"] = "node"
        node = run.pn.node_by_name(name)
        if not node:
            raise RuntimeError(f"PNET 랩에 {name} 노드가 없음")
        nid = int(node["id"])
        run.pn.stop(nid)
        run.say(f"[r1] {name} 끔")
        if kind == "image":
            run.pn._req("POST", "/api/labs/session/nodes/edit", {"id": nid, "image": image})
            got = (run.pn.node_by_name(name) or {}).get("image")
            if got != image:
                raise RuntimeError(f"PNET 노드 이미지가 안 바뀜 ({got})")
            if save_image:
                save_image(image)
            if reload_fab:
                fab = reload_fab()
                run.fab = fab
            run.say(f"[r2] 노드 이미지 {d.image} → {image} · 의도에 저장")
        want = node_resources(fab, name)
        have = {k: int(float(node.get(k) or 0)) for k in want}
        if have != want:                       # 끈 김에 CPU · 램을 의도 값으로 (플랫폼 기본이 바뀌었거나 의도에서 늘렸을 때)
            run.pn._req("POST", "/api/labs/session/nodes/edit", {"id": nid, **want})
            got = run.pn.node_by_name(name) or {}
            if any(int(float(got.get(k) or 0)) != v for k, v in want.items()):
                raise RuntimeError(f"PNET 노드 자원이 안 바뀜 (vCPU {got.get('cpu')}, 램 {got.get('ram')})")
            entry["resources"] = {"before": have, "after": want}
            run.say(f"[r2] 자원 vCPU {have['cpu']} → {want['cpu']} · 램 {have['ram']} → {want['ram']} MB")
        run.pn._req("POST", "/api/labs/session/nodes/wipe", {"id": nid})
        run.pn.start(nid)
        run.say(f"[r3] 디스크 지우고 다시 켬 — 첫 부팅 기다림 (예상 {MINUTES.get(d.platform.name, 15)}분)")
        drv = run.drv.pop(name, None)
        if drv:
            drv.close()
        run.apis.pop(name, None)
        run.no_api.discard(name)
        entry["stage"] = "day0"
        run.day0([name])
        entry["stage"] = "intent"
        for st in STAGES:
            run.stage(st, only=[name])
        entry["stage"] = "hosts"
        run.hosts()
        after = policy._snap(run, fab, f"{kind}-after")
        policy._delta(run, fab.name, entry, before, after)
        if after:
            entry["version"] = (snapshot.load(fab.name, after)["devices"].get(name) or {}).get("version")
        entry["stage"] = "check"
        res = policy.check(run, fab, log="never", who=who)
        entry["compliant"] = res["ok"]
        run.say("준수 점검: " + ("모두 준수" if res["ok"] else ", ".join(k for k, v in res["summary"].items() if not v["ok"]) + " 다름"))
        entry["result"] = "done"
        entry["stage"] = "done"
        run.say(f"끝 — {name} {entry.get('version') or ''} ({time.time() - t0:.0f}초)")
        return entry
    except Exception as e:
        entry["error"] = str(e)[:300]
        raise
    finally:
        entry["seconds"] = int(time.time() - t0)
        policy.log_change(fab.name, entry)

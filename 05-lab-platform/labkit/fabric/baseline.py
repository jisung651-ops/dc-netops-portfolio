"""랩 초기화: 기준점(이름 붙인 처음 상태)을 저장해 두고 한 번에 되돌린다.

  기준점 = 패브릭 의도(정의 파일) + 장비마다 running-config.
    · 장비에는 체크포인트 파일로 (NX-OS: checkpoint file bootflash:lk-base-<id>.cfg)
    · 컨트롤러에도 같은 설정 사본 (<상태>/<패브릭>/baselines/<id>/)
  빠른 초기화 = 장비마다 그 파일로 rollback (NX-OS 가 차이만 계산해 되돌림, 1~2분) + 의도 되돌림 + 저장 + 준수 점검
  완전 초기화 = 의도를 기준점으로 되돌리고 PNET 랩을 지워 다시 짓기 (장비가 망가져 접속이 안 될 때) → 체크포인트 다시 만듦

NX-API 로 checkpoint file · rollback running-config file · show diff rollback-patch 가 됨 (NX-OSv 10.2.4 에서 확인).
"""
import json
import re
import shutil
import time

from . import policy

ID_RE = re.compile(r"^\d{8}-\d{6}$")

# 플랫폼마다: 파일 자리 · 저장 · 되돌리기 · 미리 보기 · 있는지 · 지우기
CMDS = {
    "nxos": {"fs": "bootflash:", "save": "checkpoint file {f}", "restore": "rollback running-config file {f}",
             "diff": "show diff rollback-patch running-config file {f}", "dir": "dir {f}", "delete": "delete {f} no-prompt"},
    # Arista 는 시험 못 함 (이미지 없음): configure replace 는 EOS 표준 명령
    "eos": {"fs": "flash:", "save": "copy running-config {f}", "restore": "configure replace {f}",
            "diff": "diff running-config {f}", "dir": "dir {f}", "delete": "delete {f}"},
}


def _cmds(dev):
    c = CMDS.get(dev.platform.name)
    if not c:
        raise ValueError(f"{dev.name}: 기준점을 지원하지 않는 플랫폼 ({dev.platform.name})")
    return c


def _file(dev, bid):
    return f"{_cmds(dev)['fs']}lk-base-{bid}.cfg"


def _root(name):
    d = policy.state_dir(name) / "baselines"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _dir(name, bid):
    if not ID_RE.match(str(bid)):
        raise ValueError("기준점 이름이 아님")
    d = _root(name) / bid
    if not d.is_dir():
        raise ValueError(f"기준점 없음: {bid}")
    return d


def listing(name):
    out = []
    for p in sorted(_root(name).iterdir(), reverse=True):
        try:
            m = json.loads((p / "meta.json").read_text())
        except (OSError, ValueError):
            continue
        out.append({k: m.get(k) for k in ("id", "label", "time", "who", "devices", "resets", "last_reset", "rebuilt")})
    return out


def get(name, bid):
    d = _dir(name, bid)
    m = json.loads((d / "meta.json").read_text())
    return m


def _write_meta(name, m):
    (_root(name) / m["id"] / "meta.json").write_text(json.dumps(m, ensure_ascii=False, indent=1))


def _checkpoint(run, fab, bid):
    """장비마다 체크포인트 파일 + 컨트롤러 사본. → {장비: 줄 수}"""
    d = _root(fab.name) / bid
    d.mkdir(parents=True, exist_ok=True)
    out = {}

    def one(dev):
        drv = run.driver(dev.name, dev.platform.name)
        f = _file(dev, bid)
        drv.show(_cmds(dev)["save"].format(f=f), 120)
        rc = drv.running()
        (d / f"{dev.name}.cfg").write_text(rc)
        out[dev.name] = len(rc.splitlines())
        run.say(f"{dev.name}: 기준점 파일 {f} ({out[dev.name]}줄)")
    run.each(fab.devices, one)
    return out


def save(run, fab, raw_intent, label="", who=""):
    """지금 상태를 기준점으로. raw_intent = 저장된 정의(store.raw)"""
    bid = time.strftime("%Y%m%d-%H%M%S")
    label = (str(label or "").strip() or "기준점")[:40]
    devs = _checkpoint(run, fab, bid)
    m = {"id": bid, "label": label, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "who": who,
         "devices": sorted(devs), "lines": devs, "intent": raw_intent, "resets": 0}
    _write_meta(fab.name, m)
    policy.log_change(fab.name, {"action": "baseline.save", "result": "done", "baseline": bid, "label": label, "who": who})
    return m


def preview(run, fab, bid):
    """초기화하면 장비마다 무엇이 바뀌는지 (장비가 계산한 되돌림 패치). → {장비: {lines, text, ok}}"""
    get(fab.name, bid)
    out = {}

    def one(dev):
        drv = run.driver(dev.name, dev.platform.name)
        f = _file(dev, bid)
        try:
            txt = drv.show(_cmds(dev)["diff"].format(f=f), 120)
        except Exception as e:                       # 파일이 없거나(장비를 갈았음) 명령이 안 됨
            out[dev.name] = {"ok": False, "lines": 0, "text": str(e)[:300]}
            return
        body = [l for l in txt.splitlines() if l.strip() and not re.match(r"^(Generating|Collecting|Rollback Patch|#|`)", l.strip())]
        empty = "Rollback Patch is Empty" in txt
        out[dev.name] = {"ok": True, "lines": 0 if empty else len(body), "text": "" if empty else "\n".join(body)[:20000]}
    run.each(fab.devices, one)
    return out


def _missing_files(run, fab, bid):
    miss = []

    def one(dev):
        drv = run.driver(dev.name, dev.platform.name)
        f = _file(dev, bid)
        try:
            out = drv.show(_cmds(dev)["dir"].format(f=f), 60)
        except Exception:
            out = ""
        if f.split(":", 1)[1] not in out:
            miss.append(dev.name)
    run.each(fab.devices, one)
    return sorted(miss)


def reset_quick(run, fab, bid, save_intent, who=""):
    """빠른 초기화. save_intent(raw) 는 의도 파일을 기준점 것으로 되돌리는 함수"""
    m = get(fab.name, bid)
    miss = _missing_files(run, fab, bid)
    if miss:
        raise RuntimeError(f"장비에 기준점 파일이 없음: {', '.join(miss)} (장비를 갈았거나 지움) — '완전 초기화'로 다시 지으세요")
    run.say("[r1] 지금 상태를 백업 (되돌리기 전)")
    before = policy.backup(run, fab, "before-reset")
    run.say(f"[r2] 장비마다 기준점 {m['label']} ({bid}) 으로 rollback")

    def one(dev):
        drv = run.driver(dev.name, dev.platform.name)
        out = drv.show(_cmds(dev)["restore"].format(f=_file(dev, bid)), 600)
        if dev.platform.name == "nxos" and "completed successfully" not in out:
            tail = " / ".join(l.strip() for l in out.splitlines() if l.strip())[-300:]
            raise RuntimeError(f"rollback 실패: {tail}")
        drv.save()
        run.say(f"{dev.name}: 되돌림 · 저장")
    run.each(fab.devices, one)
    run.say("[r3] 의도 파일을 기준점 것으로")
    save_intent(m["intent"])
    m["resets"] = int(m.get("resets") or 0) + 1
    m["last_reset"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _write_meta(fab.name, m)
    policy.log_change(fab.name, {"action": "baseline.reset", "result": "done", "baseline": bid, "label": m["label"],
                                 "mode": "quick", "backup": before, "who": who})
    return {"baseline": bid, "backup": before}


def reset_full(run_factory, fab, bid, save_intent, who=""):
    """완전 초기화: 의도를 기준점으로 → PNET 랩을 지워 다시 짓기 → 체크포인트 다시.
    run_factory() 는 되돌린 의도로 만든 새 Run (의도가 바뀌므로)"""
    m = get(fab.name, bid)
    save_intent(m["intent"])
    r = run_factory()
    try:
        r.say(f"[f1] 의도를 기준점 {m['label']} ({bid}) 으로 되돌림 → 랩을 지우고 다시 짓기")
        r.up(replace=True)
        policy.mark_built(r.fab.name)
        r.say("[f2] 새 장비에 기준점 파일 다시 만들기 (다음부터 빠른 초기화)")
        m["lines"] = _checkpoint(r, r.fab, bid)
    finally:
        r.close()
    m["resets"] = int(m.get("resets") or 0) + 1
    m["last_reset"] = m["rebuilt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _write_meta(fab.name, m)
    policy.log_change(fab.name, {"action": "baseline.reset", "result": "done", "baseline": bid, "label": m["label"],
                                 "mode": "full", "who": who})
    return {"baseline": bid}


def delete(run, fab, bid, who=""):
    """기준점 지우기: 장비 파일(닿는 장비만) + 컨트롤러 사본"""
    m = get(fab.name, bid)

    def one(dev):
        try:
            run.driver(dev.name, dev.platform.name).show(_cmds(dev)["delete"].format(f=_file(dev, bid)), 60)
        except Exception as e:
            run.say(f"{dev.name}: 장비 파일은 못 지움 ({str(e)[:80]})")
    if run is not None:
        run.each(fab.devices, one)
    shutil.rmtree(_root(fab.name) / bid, ignore_errors=True)
    policy.log_change(fab.name, {"action": "baseline.delete", "result": "done", "baseline": bid, "label": m["label"], "who": who})

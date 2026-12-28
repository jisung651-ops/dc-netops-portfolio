"""여러 장비에 읽기 명령 실행 · 설정 검색 (장비를 바꾸지 않음).

  run(fab, 장비들, 명령들)  → 장비 API 로 동시에, 장비 × 명령 결과. 읽기 명령만 받는다 (show · ping · traceroute · dir)
  search(fab, 찾을 말)      → 마지막 백업(1시간마다 자동)에서 줄 찾기, live=True 면 지금 running-config 에서
설정 변경은 여기서 하지 않는다 — 변경 요청(미리 보기 → 승인)으로만.
"""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import api, policy

READ_ONLY = re.compile(r"^(show|ping|traceroute|dir)\b", re.I)
# 읽기 명령 뒤에 붙어 파일을 쓰거나 다른 명령을 잇는 것
BAD = re.compile(r"(;|\|\s*(redirect|tee|append|bash|python|vsh)\b|>|\bterminal\b|\bconfig(ure)?\s+(t|terminal|replace|session)\b)", re.I)
MAX_CMDS, MAX_OUT, KEEP = 10, 200_000, 30

PRESETS = [   # NX-OS 기준 (Arista 는 받을 수 있는 이미지가 없어 시험 못 함)
    {"key": "bgp", "name": "BGP 요약", "cmds": ["show bgp ipv4 unicast summary", "show bgp l2vpn evpn summary"]},
    {"key": "evpn", "name": "EVPN · VTEP", "cmds": ["show nve peers", "show nve vni", "show bgp l2vpn evpn route-type 3"]},
    {"key": "mac", "name": "MAC · ARP", "cmds": ["show mac address-table dynamic", "show ip arp vrf all"]},
    {"key": "int", "name": "인터페이스", "cmds": ["show interface brief", "show interface counters errors non-zero"]},
    {"key": "route", "name": "라우팅", "cmds": ["show ip route summary vrf all", "show vrf"]},
    {"key": "lldp", "name": "이웃", "cmds": ["show lldp neighbors", "show cdp neighbors"]},
    {"key": "sys", "name": "버전 · 자원", "cmds": ["show version", "show system resources", "show module"]},
]


def check_cmds(cmds):
    cmds = [c.strip() for c in (cmds or []) if str(c or "").strip()]
    if not cmds:
        raise ValueError("명령을 하나 이상 넣으세요")
    if len(cmds) > MAX_CMDS:
        raise ValueError(f"명령은 한 번에 {MAX_CMDS}개까지")
    for c in cmds:
        if not READ_ONLY.match(c) or BAD.search(c):
            raise ValueError(f"읽기 명령만 됩니다 (show · ping · traceroute · dir, 파일 쓰기 · 명령 잇기 없이): {c}")
    return cmds


def _pick(fab, devices):
    names = set(devices or [])
    devs = [d for d in fab.devices if not names or d.name in names]
    unknown = names - {d.name for d in fab.devices}
    if unknown:
        raise ValueError(f"없는 장비: {', '.join(sorted(unknown))}")
    if not fab.mgmt:
        raise ValueError("관리망(mgmt)이 없는 패브릭은 장비 API 를 쓸 수 없습니다")
    return devs


def run(fab, devices, cmds, who="", timeout=40):
    """→ {"id", "time", "who", "cmds", "devices": {장비: [{cmd, ok, out, ms}]}}  (패브릭 상태 폴더에 30개까지 남김)"""
    cmds = check_cmds(cmds)
    devs = _pick(fab, devices)

    def one(dev):
        c = api.client(fab, dev)
        rows = []
        for cmd in cmds:
            t0 = time.time()
            try:
                out, ok = c.show(cmd, timeout), True
            except Exception as e:                 # 장비가 거절한 명령 · 접속 실패도 결과로 보여 줌
                out, ok = str(e), False
            rows.append({"cmd": cmd, "ok": ok, "out": out[:MAX_OUT], "ms": int((time.time() - t0) * 1000)})
        return dev.name, rows
    with ThreadPoolExecutor(max_workers=min(16, len(devs) or 1)) as ex:
        res = dict(ex.map(one, devs))
    rid = time.strftime("%Y%m%d-%H%M%S")
    rec = {"id": rid, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "who": who, "cmds": cmds,
           "devices": {k: res[k] for k in sorted(res)}}
    d = policy.state_dir(fab.name) / "runs"
    d.mkdir(exist_ok=True)
    (d / f"{rid}.json").write_text(json.dumps(rec, ensure_ascii=False))
    for old in sorted(d.glob("*.json"))[:-KEEP]:
        old.unlink()
    return rec


def runs(name):
    d = policy.state_dir(name) / "runs"
    out = []
    for p in sorted(d.glob("*.json"), reverse=True) if d.exists() else []:
        try:
            r = json.loads(p.read_text())
        except ValueError:
            continue
        out.append({"id": r["id"], "time": r["time"], "who": r.get("who"), "cmds": r["cmds"], "devices": sorted(r["devices"])})
    return out


def run_get(name, rid):
    p = policy.state_dir(name) / "runs" / f"{rid}.json"
    if not re.match(r"^\d{8}-\d{6}$", rid) or not p.exists():
        raise ValueError("결과 없음")
    return json.loads(p.read_text())


def as_text(rec):
    """내려받기용: 장비마다 명령과 출력"""
    out = [f"# labkit 명령 실행 {rec['time']} · {rec.get('who') or ''}"]
    for dn, rows in rec["devices"].items():
        for r in rows:
            out += ["", f"===== {dn} : {r['cmd']}" + ("" if r["ok"] else "  (실패)"), r["out"].rstrip()]
    return "\n".join(out) + "\n"


# ---- 설정 검색
def _section(lines, i):
    """그 줄이 속한 블록 머리 (들여쓰기 없는 가장 가까운 앞줄)"""
    if not lines[i][:1].isspace():
        return ""
    for j in range(i - 1, -1, -1):
        if lines[j].strip() and not lines[j][:1].isspace():
            return lines[j].strip()
    return ""


def grep(text, pattern, regex=False, ctx=1, limit=200):
    try:
        rx = re.compile(pattern if regex else re.escape(pattern), re.I)
    except re.error as e:
        raise ValueError(f"정규식 오류: {e}")
    lines = policy._stable(text).splitlines()
    hits = []
    for i, l in enumerate(lines):
        if rx.search(l):
            hits.append({"line": i + 1, "text": l, "section": _section(lines, i),
                         "before": lines[max(0, i - ctx):i], "after": lines[i + 1:i + 1 + ctx]})
            if len(hits) >= limit:
                break
    return hits


def search(fab, pattern, regex=False, live=False):
    """→ {"source": "backup"|"live", "devices": [{device, when, hits}]}  찾은 장비만"""
    pattern = str(pattern or "").strip()
    if len(pattern) < 2:
        raise ValueError("두 글자 이상 넣으세요")
    out = []
    if live:
        devs = _pick(fab, None)

        def one(dev):
            try:
                return dev.name, time.strftime("%Y-%m-%d %H:%M:%S"), api.client(fab, dev).running(), None
            except Exception as e:
                return dev.name, None, "", str(e)[:200]
        with ThreadPoolExecutor(max_workers=min(16, len(devs) or 1)) as ex:
            got = list(ex.map(one, devs))
    else:
        got = []
        for dev in fab.devices:
            bid, txt = policy.latest(fab.name, dev.name)
            got.append((dev.name, bid, txt or "", None if bid else "백업 없음"))
    for dn, when, txt, err in got:
        hits = grep(txt, pattern, regex) if txt else []
        if hits or err:
            out.append({"device": dn, "when": when, "hits": hits, "error": err})
    return {"source": "live" if live else "backup", "pattern": pattern, "devices": out,
            "total": sum(len(x["hits"]) for x in out)}

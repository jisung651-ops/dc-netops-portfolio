"""정해진 장비 조치 3: 최근 바뀐 인터페이스 설정을 '변경 전 백업' 대로 되돌리기 (config_revert, 12/13)

언제: 사건 직전에 누가 패브릭 링크 인터페이스 설정을 바꿨고(MTU · OSPF 타이머 등), 그 변경이 지금도 남아 있어서 장애를 낸 경우.
어떻게
  - 기준: 그 장비의 '첫 설정 변경 로그(최근 2시간)' 직전 MFO 백업 (/srv/mfo/backups.git). 변경 로그가 없으면 최신 백업.
  - 범위: 인터페이스 블록 하나, 그 안의 허용된 줄(MTU · OSPF · PIM · description · load-interval · speed)만.
          그 밖의 줄이 바뀌었거나 블록이 없거나 차이가 없으면 조치 안 함 (사람이 판단).
  - 명령: 백업에 있던 값은 다시 넣고, 새로 생긴 줄은 no 로 지운다. 같은 항목(예: mtu)이 바뀐 것이면 백업 값만 넣는다.
  - 사후 확인: 블록이 백업과 같아졌는지 + 인터페이스 up + (underlay 면) 그 인터페이스의 OSPF 이웃 FULL.
쓰기 계정 · running-config 읽기는 devwrite 를 통해서만 (캔버스 서버 안).
"""
import re
import time

import changes
import devwrite
import netlib as nl

ALLOW = re.compile(r"^(no )?(mtu|ip mtu|ip ospf|ospf|ip router ospf|ip pim|description|load-interval|speed)\b")
LOOKBACK = 7200


def _block(cfg, ifn):
    out, inside = [], False
    for l in cfg:
        if re.fullmatch(rf"interface {re.escape(ifn)}", l.strip(), re.I) and not l.startswith(" "):
            inside = True
            continue
        if inside:
            if l and not l.startswith(" "):
                break
            if l.strip() and l.strip() != "!":
                out.append(l.strip())
    return out if inside else None


def _key(line):
    t = line.split()
    if t[0] == "no":
        t = t[1:]
    n = 3 if t[:2] in (["ip", "ospf"], ["ip", "pim"], ["ip", "router"]) else (2 if t[:2] == ["ip", "mtu"] else 1)
    return " ".join(t[:n])


def _backup(dev, before_t):
    site = dev.split("-", 1)[0]
    for l in changes._git("log", f"site-{site}", "--format=%H %ct", "--", f"{dev}.cfg").splitlines():
        h, ct = l.split()
        if before_t is None or int(ct) <= before_t:
            cfg = [x.rstrip() for x in changes._git("show", f"{h}:{dev}.cfg").splitlines() if not devwrite.CFG_NOISE.match(x)]
            return h[:8], int(ct), cfg
    return None


def plan(device, interface):
    """지금 설정과 변경 전 백업을 비교해 되돌리기 명령을 만든다. 범위 밖이면 ValueError."""
    d = nl.find_device(device)
    dev, plat = d["name"], d["platform"]
    ifn = nl._norm_if(interface)
    now = time.time()
    chg = [x for x in changes._from_logs({dev}, now - LOOKBACK, now) if x["device"] == dev]
    before_t = int(min(x["t"] for x in chg)) - 1 if chg else None
    bk = _backup(dev, before_t)
    if not bk:
        raise ValueError(f"{dev} 의 변경 전 백업이 없음")
    commit, bk_t, bk_cfg = bk
    cur = devwrite.runcfg(d, devwrite._auth())
    b_blk, c_blk = _block(bk_cfg, ifn), _block(cur, ifn)
    if b_blk is None or c_blk is None:
        raise ValueError(f"{dev} {ifn} 인터페이스 블록을 백업 · 지금 설정에서 못 찾음")
    gone = [l for l in b_blk if l not in c_blk]          # 백업엔 있고 지금 없는 줄
    new = [l for l in c_blk if l not in b_blk]           # 지금 새로 생긴 줄
    if not gone and not new:
        raise ValueError(f"{dev} {ifn} 설정이 변경 전 백업({time.strftime('%m-%d %H:%M', time.localtime(bk_t))})과 같음 → 되돌릴 것 없음")
    out_of_scope = [l for l in gone + new if not ALLOW.match(l)]
    if out_of_scope:
        raise ValueError(f"허용 범위(MTU · OSPF · PIM · description 등) 밖의 줄이 바뀜 → 사람이 판단: {'; '.join(out_of_scope[:4])}")
    gone_keys = {_key(l) for l in gone}
    new_keys = {_key(l) for l in new}
    fix = [("no " + l if not l.startswith("no ") else l[3:]) for l in new if _key(l) not in gone_keys] + gone
    undo = [("no " + l if not l.startswith("no ") else l[3:]) for l in gone if _key(l) not in new_keys] + new
    wrap = (lambda c: ["configure", f"interface {ifn}", *c, "end"]) if plat == "eos" else (lambda c: [f"interface {ifn}", *c])
    links = [l for l in nl._yaml("topology.yml")["links"] if l.get("kind") in ("underlay", "peer", "dci")
             and ((l["a"] == dev and l.get("a_port", "").lower() == ifn.lower()) or (l["b"] == dev and l.get("b_port", "").lower() == ifn.lower()))]
    when = time.strftime("%m-%d %H:%M", time.localtime(bk_t))
    return {"device": dev, "platform": plat, "interface": ifn,
            "pre_state": f"변경 전 백업({when}, {commit}) 대비 지금: " + " · ".join([f"- {l}" for l in gone] + [f"+ {l}" for l in new]),
            "commands": wrap(fix), "rollback": wrap(undo), "backup": {"commit": commit, "at": when, "block": b_blk},
            "changed_since": time.strftime("%H:%M:%S", time.localtime(before_t + 1)) if before_t else "",
            "underlay": any(l.get("kind") == "underlay" for l in links),
            "blast_radius": [f"{dev} {ifn} 한 포트 (" + ", ".join(f"↔ {l['b'] if l['a'] == dev else l['a']}" for l in links) + ") — 적용 순간 OSPF 이웃이 다시 맺어질 수 있음"],
            "post_check": "인터페이스 설정이 백업과 같아지는지 + 포트 up" + (" + 그 포트의 OSPF 이웃 FULL (최대 120초)" if links else "")}


def post_ok(plan_, auth):
    d = nl.find_device(plan_["device"])
    ifn = plan_["interface"]
    blk = _block(devwrite.runcfg(d, auth), ifn)
    same = blk == plan_["backup"]["block"]
    head = "\n".join(nl.device_show(d["name"], (f"show interface {ifn}" if d["platform"] == "nxos" else f"show interfaces {ifn}")).splitlines()[:2])
    up = bool(re.search(r"^\S+ is up", head))
    full = True
    if plan_.get("underlay"):
        out = nl.device_show(d["name"], "show ip ospf neighbors" if d["platform"] == "nxos" else "show ip ospf neighbor")
        short = re.sub(r"^Ethernet", "Eth", ifn)
        full = any("FULL" in l.upper() and (re.search(rf"\b{re.escape(ifn)}\b", l) or re.search(rf"\b{re.escape(short)}\b", l)) for l in out.splitlines())
    return same and up and full, f"설정 백업과 {'같음' if same else '다름'} · 포트 {'up' if up else 'up 아님'}" + (f" · OSPF {'FULL' if full else 'FULL 아님'}" if plan_.get("underlay") else "")

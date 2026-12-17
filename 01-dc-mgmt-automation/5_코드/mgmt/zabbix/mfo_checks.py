#!/usr/bin/env python3
"""MFO 차별화 관제 만들기 (12/02) — checks.yml 대로 Zabbix 에 템플릿·항목·트리거·서비스·SLA

  A 서비스 경로   (12/02 뺌 — checks.yml paths: []. 시험 호스트는 범위 밖. 코드는 남겨 둠: 감시용 루프백을 두면 다시 씀)
  B 구성 준수     boot 변수·이미지 / 저장 안 한 변경 / 관리 기본 설정 누락 / 마지막 설정 변경(누가·어디서·무엇)
  C 오버레이      NVE 피어 수(기준선 대비) · VNI 상태 · Multi-Site DCI·패브릭 링크 (BGW)
  D 서비스 트리   장애 태그로 "퍼블릭 DC / 범용 서비스(1세대) / 구성 준수" 상태 계산 + 사이트 간 연결 SLA (Multi-Site DCI·패브릭 링크)
수집: 장비 API 를 Zabbix Script 항목(js/*.js)이 직접 부름 → 사이트 프록시가 실행. DCI 는 중앙 서버 SSH 항목

사용 (맥 또는 중앙 서버, ZBX_URL·ZBX_USER·ZBX_PASSWORD 없으면 중앙 기본값)
  python mfo_checks.py --plan          만들 것만 출력 (Zabbix 접속 안 함)
  python mfo_checks.py --apply         만들기 (다시 실행해도 같은 결과)
  python mfo_checks.py --baseline      지금 NVE 피어·OSPF FULL·PIM 이웃 수를 장비별 기준선 매크로로 저장
순서: --apply → register.py --apply (템플릿을 호스트에 붙임·호스트 태그) → 몇 분 뒤 --baseline
"""
import argparse
import json
import os
import sys
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from register import Api, load   # noqa: E402

GROUP = "Templates/Network devices"
# MFO 자동화가 한 변경 — "변경:" 트리거에서 뺌 (mfo 계정 = eAPI·NX-API, admin@<사이트 컨트롤러 .1.10·.2.10>@ = Ansible SSH. 중앙(.0.10)은 사람 SSH 일 수 있어 안 뺌, 12/02)
AUTOMATION_RE = r"^\\S+ \\d+ [0-9:]+ (mfo@|\\S+@10\\.255\\.[12]\\.10@)"

# 종속 항목: (키, 이름, JSONPath, 값 종류 0 실수·3 정수·4 글자)
OVERLAY_ITEMS = [
    ("mfo.api.ok",               "장비 API 응답 (1 정상 · 0 로그인 실패)", "$.api_ok", 3),
    ("mfo.overlay.evpn.up",      "EVPN 세션 Established 수",               "$.evpn_up", 0),
    ("mfo.overlay.evpn.cfg",     "EVPN 세션 설정 수",                      "$.evpn_cfg", 0),
    ("mfo.overlay.evpn.down",    "EVPN 안 붙은 이웃",                      "$.evpn_down", 4),
    ("mfo.overlay.nve.peers",    "NVE(VTEP) 피어 수",                      "$.nve_peers", 0),
    ("mfo.overlay.nve.list",     "NVE(VTEP) 피어 목록",                    "$.nve_list", 4),
    ("mfo.overlay.vni.total",    "VNI 수",                                 "$.vni_total", 0),
    ("mfo.overlay.vni.down",     "VNI down 수",                            "$.vni_down", 0),
    ("mfo.overlay.vni.downlist", "VNI down 목록",                          "$.vni_down_list", 4),
    ("mfo.overlay.ms.dci.total", "Multi-Site DCI 링크 수",                 "$.ms_dci_total", 0),
    ("mfo.overlay.ms.dci.down",  "Multi-Site DCI 링크 down 수",            "$.ms_dci_down", 0),
    ("mfo.overlay.ms.fab.total", "Multi-Site 패브릭 링크 수",              "$.ms_fab_total", 0),
    ("mfo.overlay.ms.fab.down",  "Multi-Site 패브릭 링크 down 수",         "$.ms_fab_down", 0),
    # 12/02 언더레이 — 제안서 RFP-05 "OSPF/PIM 상태" 감시 (값 -1 = 그 장비에 해당 없음)
    ("mfo.underlay.ospf.seen",   "OSPF 이웃 수 (보이는 것)",               "$.ospf_seen", 0),
    ("mfo.underlay.ospf.full",   "OSPF 이웃 FULL 수",                      "$.ospf_full", 0),
    ("mfo.underlay.ospf.down",   "OSPF FULL 아닌 이웃",                    "$.ospf_down", 4),
    ("mfo.underlay.pim.nbr",     "PIM 이웃 수",                            "$.pim_nbr", 0),
]
COMPLIANCE_ITEMS = [
    ("mfo.cfg.boot.ok",          "다음 부팅 준비 (1 정상 · 0 위험)",       "$.boot_ok", 3),
    ("mfo.cfg.boot.detail",      "다음 부팅 이미지",                       "$.boot_detail", 4),
    ("mfo.cfg.unsaved",          "저장 안 한 설정 줄 수",                  "$.unsaved", 3),
    ("mfo.cfg.unsaved.detail",   "저장 안 한 설정 (앞 15줄)",              "$.unsaved_detail", 4),
    ("mfo.cfg.baseline.missing", "관리 기본 설정 누락 수",                 "$.missing", 3),
    ("mfo.cfg.baseline.list",    "관리 기본 설정 누락 항목",               "$.missing_list", 4),
    ("mfo.cfg.change.last",      "마지막 설정 변경 (시각 사용자@접속: 명령)", "$.last_change", 4),
    ("mfo.cfg.change.recent",    "최근 설정 변경 10건",                    "$.recent", 4),
    ("mfo.cfg.dupmac",           "EVPN 중복 MAC 감지 (1 켜짐 · 0 꺼짐 · -1 확인 안 함)", "$.dup_mac", 0),   # 12/02 정책 protect 절
]


def template_triggers(t):
    """템플릿 트리거 (이름, 식, 심각도, 태그, 설명). t = 템플릿 기술 이름
    NVE·OSPF·PIM 수 트리거는 최근 값 3개(1분 주기 = 약 2분)가 모두 기준 아래일 때만 울림 —
    12/02 Site A 1세대 9000v(메모리 97%)가 20~40초씩 OSPF hello 를 놓쳐 메일이 쏟아져서 바꿈"""
    k = lambda key: f"/{t}/{key}"   # noqa: E731
    return [
        ("Overlay: NVE 피어 {ITEM.LASTVALUE1}개 (기준 {$MFO.NVE.PEERS.MIN}개보다 적음)",
         f"min({k('mfo.overlay.nve.peers')},#3)>=0 and max({k('mfo.overlay.nve.peers')},#3)<{{$MFO.NVE.PEERS.MIN}}", 3,
         {"mfo.layer": "overlay"}, "VXLAN 터널 상대(VTEP)가 기준선보다 줄었음. 상대 리프·BGW·언더레이 경로 확인. 기준선 = mfo_checks.py --baseline"),
        ("Underlay: OSPF FULL 이웃 {ITEM.LASTVALUE1}개 (기준 {$MFO.OSPF.NBR.MIN}개보다 적음)",
         f"min({k('mfo.underlay.ospf.full')},#3)>=0 and max({k('mfo.underlay.ospf.full')},#3)<{{$MFO.OSPF.NBR.MIN}}", 3,
         {"mfo.layer": "underlay"}, "언더레이 OSPF 이웃이 기준선보다 줄었음 (링크·상대 장비·MTU 확인). FULL 아닌 이웃은 항목 'OSPF FULL 아닌 이웃'. 기준선 = mfo_checks.py --baseline"),
        ("Underlay: PIM 이웃 {ITEM.LASTVALUE1}개 (기준 {$MFO.PIM.NBR.MIN}개보다 적음)",
         f"min({k('mfo.underlay.pim.nbr')},#3)>=0 and max({k('mfo.underlay.pim.nbr')},#3)<{{$MFO.PIM.NBR.MIN}}", 3,
         {"mfo.layer": "underlay"}, "1세대 F&L 의 BUM 멀티캐스트(PIM) 이웃이 줄었음 → 같은 VLAN 안 브로드캐스트·ARP 가 끊길 수 있음. 기준선 = mfo_checks.py --baseline"),
        ("Overlay: VNI down {ITEM.LASTVALUE1}개 ({ITEM.LASTVALUE2})",
         f"last({k('mfo.overlay.vni.down')})>0 and length(last({k('mfo.overlay.vni.downlist')}))>=0", 3,
         {"mfo.layer": "overlay"}, "NVE 에 등록된 VNI 가 Up 이 아님 (VLAN·VRF·nve member 설정 확인)"),
        ("Multi-Site: DCI 링크 down {ITEM.LASTVALUE1}개",
         f"last({k('mfo.overlay.ms.dci.down')})>0", 4,
         {"mfo.layer": "multisite"}, "BGW 의 evpn multisite dci-tracking 링크가 down. 다 내려가면 사이트 간 단절"),
        ("Multi-Site: 패브릭 링크 down {ITEM.LASTVALUE1}개",
         f"last({k('mfo.overlay.ms.fab.down')})>0", 4,
         {"mfo.layer": "multisite"}, "BGW 의 fabric-tracking 링크가 down. 다 내려가면 BGW 가 VIP 를 내림"),
        ("준수: 다음 재부팅 때 부팅 실패 위험 ({ITEM.LASTVALUE2})",
         f"last({k('mfo.cfg.boot.ok')})=0 and length(last({k('mfo.cfg.boot.detail')}))>=0", 4,
         {"mfo.check": "compliance"}, "12/02 B-BGW-1 실제 사례: boot 변수 없이 재부팅 → loader> 에서 멈춤. boot nxos bootflash:<이미지> 후 저장"),
        ("준수: 저장 안 한 설정 {ITEM.LASTVALUE1}줄 (30분 넘음)",
         f"min({k('mfo.cfg.unsaved')},30m)>0", 2,
         {"mfo.check": "compliance"}, "running 과 startup 이 다름 → 재부팅하면 사라짐. 항목 '저장 안 한 설정'에서 줄 확인 후 저장하거나 되돌림"),
        ("준수: 관리 기본 설정 누락 ({ITEM.LASTVALUE2})",
         f"last({k('mfo.cfg.baseline.missing')})>0 and length(last({k('mfo.cfg.baseline.list')}))>=0", 3,
         {"mfo.check": "compliance"}, "MFO 01_mgmt_baseline 다시 적용 (12/02 A-BGW-1 콘솔 재구성 때 실제로 빠짐)"),
        ("준수: EVPN 중복 MAC 감지 꺼짐",
         f"last({k('mfo.cfg.dupmac')})=0", 2,
         {"mfo.check": "compliance"}, "EVPN host-flap(중복 MAC) 감지가 꺼짐 → 사이트 간 L2 확장(VLAN 320)에서 같은 MAC 이 양쪽을 오가도 모름. "
                                      "Arista: router bgp → address-family evpn → host-flap detection window 180 threshold 5 (기본값)"),
        ("준수: 장비 API 로그인 실패 (mfo 계정)",
         f"last({k('mfo.api.ok')})=0", 3,
         {"mfo.check": "compliance"}, "mfo 계정이 없거나 암호가 다름 → MFO 백업·배포도 안 됨. 01_mgmt_baseline 다시 적용"),
        ("변경: {ITEM.LASTVALUE1}",
         f"change({k('mfo.cfg.change.last')})=1 and length(last({k('mfo.cfg.change.last')}))>0"
         f" and length(last({k('mfo.cfg.change.last')},#2))>0"       # 12/04: 직전 값이 빈 값(장비 API 일시 실패)이면 "바뀐 것"으로 안 침 — 같은 값이 돌아와도 오경보였음
         f" and find({k('mfo.cfg.change.last')},,\"regexp\",\"{AUTOMATION_RE}\")=0", 1,
         {"mfo.check": "change"}, "사람이 장비 설정을 바꿈 (5분마다 확인, MFO 자동화 변경은 뺌). 항목 '최근 설정 변경 10건'에서 누가·어디서·무엇을. "
                                  "정책과 다르면 MFO 드리프트로도 잡힘"),
    ]


def path_key(p, what):
    return f"mfo.path.{what}[{p['vrf']},{p['target']}]"


def plan(chk):
    """만들 것 요약 (Zabbix 없이). 시험·--plan 에서 씀"""
    out = {"templates": [], "paths": [], "dci": list(chk["dci_unsaved"]["hosts"]), "services": [], "sla": chk["sla"]["name"]}
    for plat, t in chk["templates"].items():
        tech = tech_name(t["name"])
        out["templates"].append({"platform": plat, "name": t["name"], "host": tech,
                                 "items": 2 + len(OVERLAY_ITEMS) + len(COMPLIANCE_ITEMS),
                                 "triggers": [x[0] for x in template_triggers(tech)]})
        for f in (t["overlay_js"], t["compliance_js"]):
            if not os.path.exists(os.path.join(HERE, f)):
                raise FileNotFoundError(f)
    keys = set()
    for p in chk["paths"]:
        k = (p["host"], path_key(p, "raw"))
        if k in keys:
            raise ValueError(f"경로 중복: {k}")
        keys.add(k)
        out["paths"].append(f"{p['host']} → {p['target']} ({p['vrf']}, {p['scope']})")

    def walk(nodes, depth):
        for n in nodes:
            out["services"].append("  " * depth + n["name"])
            walk(n.get("children") or [], depth + 1)
    walk(chk["services"], 0)
    return out


def tech_name(visible):
    """템플릿 기술 이름 (Zabbix 는 영문·숫자·공백·.-_ 만) — 보이는 이름은 한글 그대로"""
    return {"MFO Nexus 오버레이·준수 (NX-API)": "MFO Nexus overlay compliance NXAPI",
            "MFO Arista 오버레이·준수 (eAPI)": "MFO Arista overlay compliance eAPI"}[visible]


# ---------------------------------------------------------------------
# Zabbix 에 넣기 (있으면 맞추고, 없으면 만듦)
# ---------------------------------------------------------------------
def upsert_item(api, hostid, key, body):
    cur = api.call("item.get", {"hostids": hostid, "filter": {"key_": key}, "output": ["itemid"]})
    if cur:
        api.call("item.update", dict(body, itemid=cur[0]["itemid"]))
        return cur[0]["itemid"]
    return api.call("item.create", dict(body, hostid=hostid, key_=key))["itemids"][0]


def upsert_trigger(api, hostid, desc, expr, pri, tags, comments, extra=None):
    body = {"expression": expr, "priority": pri, "comments": comments,
            "tags": [{"tag": a, "value": b} for a, b in tags.items()]}
    body.update(extra or {})
    cur = api.call("trigger.get", {"hostids": hostid, "filter": {"description": desc}, "output": ["triggerid"]})
    if cur:
        api.call("trigger.update", dict(body, triggerid=cur[0]["triggerid"]))
    else:
        api.call("trigger.create", dict(body, description=desc))


def ensure_global_macros(api, macros, secret=()):
    for m, v in macros.items():
        cur = api.call("usermacro.get", {"globalmacro": True, "filter": {"macro": m}, "output": ["globalmacroid"]})
        body = {"value": str(v), "type": 1 if m in secret else 0}
        if cur:
            api.call("usermacro.updateglobal", dict(body, globalmacroid=cur[0]["globalmacroid"]))
        else:
            api.call("usermacro.createglobal", dict(body, macro=m))


def script_item(name, js, delay, params, comp):
    return {"name": name, "type": 21, "value_type": 4, "delay": delay, "timeout": "45s", "history": "1d", "trends": "0",
            "params": js, "parameters": [{"name": a, "value": b} for a, b in params.items()],
            "tags": [{"tag": "component", "value": comp}]}


def dep_item(master, name, path, vt, comp):
    b = {"name": name, "type": 18, "master_itemid": master, "value_type": vt, "history": "7d",
         "preprocessing": [{"type": 12, "params": path, "error_handler": 0, "error_handler_params": ""}],
         "tags": [{"tag": "component", "value": comp}]}
    if vt in (1, 2, 4):
        b["trends"] = "0"
    return b


def build_template(api, chk, plat, t, required):
    tech = tech_name(t["name"])
    g = api.call("templategroup.get", {"filter": {"name": [GROUP]}, "output": ["groupid"]})
    gid = g[0]["groupid"] if g else api.call("templategroup.create", {"name": GROUP})["groupids"][0]
    cur = api.call("template.get", {"filter": {"host": [tech]}, "output": ["templateid"]})
    macros = [{"macro": "{$MFO.NVE.PEERS.MIN}", "value": "0", "description": "NVE 피어 기준선 (장비별 값은 mfo_checks.py --baseline 이 호스트 매크로로)"},
              {"macro": "{$MFO.OSPF.NBR.MIN}", "value": "0", "description": "OSPF FULL 이웃 기준선 (장비별 값은 --baseline)"},
              {"macro": "{$MFO.PIM.NBR.MIN}", "value": "0", "description": "PIM 이웃 기준선 (장비별 값은 --baseline)"},
              {"macro": "{$MFO.BASELINE.REQUIRED}", "value": required, "description": "관리 기본 설정 필수 줄 (checks.yml baseline_required)"}]
    body = {"name": t["name"], "groups": [{"groupid": gid}], "macros": macros,
            "description": "MFO 차별화 관제 (12/02): 오버레이 상태·구성 준수·변경 추적. mfo_checks.py 가 만듦 (checks.yml)",
            "tags": [{"tag": "class", "value": "network"}]}
    if cur:
        tid = cur[0]["templateid"]
        api.call("template.update", dict(body, templateid=tid))
    else:
        tid = api.call("template.create", dict(body, host=tech))["templateids"][0]
    iv = chk["intervals"]
    cred = {"ip": "{HOST.CONN}", "user": "{$MFO.API.USER}", "password": "{$MFO.API.PASSWORD}"}
    with open(os.path.join(HERE, t["overlay_js"]), encoding="utf-8") as f:
        ojs = f.read()
    with open(os.path.join(HERE, t["compliance_js"]), encoding="utf-8") as f:
        cjs = f.read()
    om = upsert_item(api, tid, "mfo.overlay.raw", script_item("MFO 오버레이 수집 (원본 JSON)", ojs, iv["overlay"], cred, "overlay"))
    cm = upsert_item(api, tid, "mfo.cfg.raw", script_item("MFO 구성 준수 수집 (원본 JSON)", cjs, iv["compliance"],
                                                          dict(cred, required="{$MFO.BASELINE.REQUIRED}"), "compliance"))
    for key, name, path, vt in OVERLAY_ITEMS:
        upsert_item(api, tid, key, dep_item(om, name, path, vt, "overlay"))
    for key, name, path, vt in COMPLIANCE_ITEMS:
        upsert_item(api, tid, key, dep_item(cm, name, path, vt, "compliance"))
    for desc, expr, pri, tags, cmt in template_triggers(tech):
        upsert_trigger(api, tid, desc, expr, pri, tags, cmt)
    return tid


def build_paths(api, chk, hostids, warn):
    with open(os.path.join(HERE, "js", "path_ping.js"), encoding="utf-8") as f:
        js = f.read()
    for p in chk["paths"]:
        hid = hostids.get(p["host"])
        if not hid:
            warn.append(f"경로 {p['name']}: 호스트 {p['host']} 없음"); continue
        params = {"ip": "{HOST.CONN}", "user": "{$MFO.API.USER}", "password": "{$MFO.API.PASSWORD}", "platform": p["platform"],
                  "vrf": p["vrf"], "target": p["target"], "source": p.get("source", ""), "count": "3"}
        raw = upsert_item(api, hid, path_key(p, "raw"),
                          script_item(f"서비스 경로 {p['name']} (원본)", js, chk["intervals"]["path"], params, "path"))
        tags = [{"tag": "component", "value": "path"}, {"tag": "mfo.path", "value": p["service"]}]
        for what, label, unit in (("loss", "손실", "%"), ("rtt", "지연", "ms")):
            b = dep_item(raw, f"서비스 경로 {p['name']}: {label} ({p['target']})", f"$.{what}", 0, "path")
            b.update(units=unit, tags=tags)
            upsert_item(api, hid, path_key(p, what), b)
        upsert_trigger(api, hid, f"서비스 경로 끊김: {p['name']} ({p['target']})",
                       f"min(/{p['host']}/{path_key(p, 'loss')},#3)>=100", 4,
                       {"mfo.path": p["service"], "mfo.layer": "path", "scope": p["scope"]},
                       "테넌트 VRF 안 실제 호스트로 3분 연속 응답 없음. 컨트롤 플레인(BGP·Multi-Site)이 Up 이어도 데이터 경로가 끊길 수 있음 "
                       "(12/02 실제 사례). 같은 사이트 안 경로(scope=intra)와 비교해 사이트 간 문제인지 가름",
                       {"recovery_mode": 1, "recovery_expression": f"last(/{p['host']}/{path_key(p, 'loss')})<100"})


DCI_PP = r"""var n = [], ok = ACCEPT, inAcl = false;
function accepted(l) {                       // 팀이 두기로 한 ACL (checks.yml accepted_acls) — 본문·access-group 줄은 안 셈
    for (var i = 0; i < ok.length; i++) if (l.indexOf(' ' + ok[i]) >= 0 && /(access-list|access-group)/.test(l)) return ok[i];
    return null;
}
value.split('\n').forEach(function (l) {
    if (!/^\s/.test(l)) inAcl = false;           // 들여쓰기 없는 줄 = 새 블록
    var a = accepted(l);
    if (a && /access-list/.test(l)) { inAcl = true; return; }
    if (a || (inAcl && /^\s/.test(l))) return;
    if (/^\s*[+\-]/.test(l) && !/^\s*[+\-]\s*([0-9A-F]{8}(\s|$)|certificate self-signed|quit)/.test(l)) n.push(l.trim());
});
return MODE;"""


def build_dci(api, chk, hostids, warn):
    d = chk["dci_unsaved"]
    for h in d["hosts"]:
        hid = hostids.get(h)
        if not hid:
            warn.append(f"DCI {h}: 호스트 없음"); continue
        ifs = api.call("hostinterface.get", {"hostids": hid, "output": ["interfaceid"]})
        raw = upsert_item(api, hid, f'ssh.run[mfo.unsaved,,22,,"{d["ssh_options"]}"]', {
            "name": "저장본과 실행 설정 차이 (원본)", "type": 13, "value_type": 4, "delay": "5m", "timeout": "45s",
            "history": "1d", "trends": "0", "authtype": 0, "username": "{$MFO.IOS.USER}", "password": "{$MFO.IOS.PASSWORD}",
            "params": "show archive config differences nvram:startup-config system:running-config",
            "interfaceid": ifs[0]["interfaceid"], "tags": [{"tag": "component", "value": "compliance"}]})
        for key, name, vt, mode in (("mfo.cfg.unsaved", "저장 안 한 설정 줄 수", 3, "n.length"),
                                    ("mfo.cfg.unsaved.detail", "저장 안 한 설정 (앞 15줄)", 4, "n.slice(0, 15).join('\\n')")):
            b = dep_item(raw, name, "", vt, "compliance")
            b["preprocessing"] = [{"type": 21, "params": DCI_PP.replace("MODE", mode).replace("ACCEPT", json.dumps(d.get("accepted_acls") or [])), "error_handler": 0, "error_handler_params": ""}]
            upsert_item(api, hid, key, b)
        upsert_trigger(api, hid, "준수: 저장 안 한 설정 {ITEM.LASTVALUE1}줄 (30분 넘음)",
                       f"min(/{h}/mfo.cfg.unsaved,30m)>0", 2, {"mfo.check": "compliance"},
                       f"IOS-XE running 과 startup 차이 (자체 서명 인증서 줄, 팀이 두기로 한 ACL {', '.join(d.get('accepted_acls') or []) or '없음'} 은 뺌). 12/02 DCI 진단 ACL 이 저장 안 된 채 남아 있던 사례")


def build_services(api, chk):
    made = {}

    def put(node, parent):
        body = {"name": node["name"], "algorithm": 2, "sortorder": 0,
                "problem_tags": [{"tag": a, "operator": 0, "value": b} for a, b in (node.get("problem_tags") or {}).items()],
                "tags": [{"tag": a, "value": b} for a, b in (node.get("tags") or {}).items()]}
        if parent:
            body["parents"] = [{"serviceid": parent}]
        cur = api.call("service.get", {"filter": {"name": [node["name"]]}, "output": ["serviceid"]})
        if cur:
            sid = cur[0]["serviceid"]
            api.call("service.update", dict(body, serviceid=sid))
        else:
            sid = api.call("service.create", body)["serviceids"][0]
        made[node["name"]] = sid
        for c in node.get("children") or []:
            put(c, sid)

    for n in chk["services"]:
        put(n, None)
    for old in ("사이트 간 서비스 경로", "본사 인트라 (TN-INTRA)"):  # 12/02 · 12/03 이름 바뀜 → 옛 서비스 삭제 (12/03 은 API 로 이름만 바꿔 이력 유지)
        cur = api.call("service.get", {"filter": {"name": [old]}, "output": ["serviceid"]})
        if cur and old not in made:
            api.call("service.delete", [cur[0]["serviceid"]])
    s = chk["sla"]
    body = {"name": s["name"], "period": s["period"], "slo": s["slo"], "timezone": s["timezone"], "status": 1,
            "service_tags": [{"tag": a, "operator": 0, "value": b} for a, b in s["service_tags"].items()],
            "description": "BGW 의 Multi-Site DCI·패브릭 링크(사이트 간 연결)만 셈. 장비 경고(CPU·미저장 등)는 서비스 트리에서만 보임 (12/02)"}
    cur = api.call("sla.get", {"filter": {"name": [s["name"]]}, "output": ["slaid"]})
    if cur:
        api.call("sla.update", dict(body, slaid=cur[0]["slaid"]))
    else:
        api.call("sla.create", dict(body, effective_date=int(time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d")))))
    return made


def cleanup(api, hostids, chk):
    """옛 자리 항목 정리: zabbix.yml trapper_items(mfo.dci.rtt/loss) — 값을 보내는 곳이 없었음 (12/02)
    + checks.yml paths 에서 빠진 서비스 경로 항목(트리거는 항목과 같이 지워짐)"""
    n = 0
    keep = {(p["host"], path_key(p, w)) for p in chk["paths"] for w in ("raw", "loss", "rtt")}
    for it in api.call("item.get", {"search": {"key_": "mfo.path."}, "templated": False, "output": ["itemid", "key_"], "selectHosts": ["host"]}):
        if (it["hosts"][0]["host"], it["key_"]) not in keep and it["key_"].startswith("mfo.path.raw["):
            api.call("item.delete", [it["itemid"]])          # 원본을 지우면 종속 항목(손실·지연)도 같이 지워짐
            n += 1
    for h in ("A-BGW-1", "B-BGW-1"):
        if h in hostids:
            for it in api.call("item.get", {"hostids": hostids[h], "filter": {"key_": ["mfo.dci.rtt", "mfo.dci.loss"]}, "output": ["itemid"]}):
                api.call("item.delete", [it["itemid"]])
                n += 1
    return n


BASELINES = [("mfo.overlay.nve.peers", "{$MFO.NVE.PEERS.MIN}", "NVE 피어"),
             ("mfo.underlay.ospf.full", "{$MFO.OSPF.NBR.MIN}", "OSPF FULL 이웃"),   # 12/02
             ("mfo.underlay.pim.nbr", "{$MFO.PIM.NBR.MIN}", "PIM 이웃")]


def baseline(api, key="mfo.overlay.nve.peers", macro="{$MFO.NVE.PEERS.MIN}"):
    """지금 값 → 호스트 매크로 (값이 1 이상인 호스트만, 다른 호스트 매크로는 안 건드림)"""
    rows = []
    for it in api.call("item.get", {"filter": {"key_": key}, "templated": False,
                                    "output": ["hostid", "lastvalue", "lastclock"], "selectHosts": ["host"]}):
        v = float(it["lastvalue"] or -1) if it["lastclock"] != "0" else -1
        if v <= 0:
            continue
        hid = it["hostid"]
        cur = api.call("usermacro.get", {"hostids": hid, "filter": {"macro": macro}, "output": ["hostmacroid"]})
        if cur:
            api.call("usermacro.update", {"hostmacroid": cur[0]["hostmacroid"], "value": str(int(v))})
        else:
            api.call("usermacro.create", {"hostid": hid, "macro": macro, "value": str(int(v))})
        rows.append((it["hosts"][0]["host"], int(v)))
    return sorted(rows)


def main():
    ap = argparse.ArgumentParser(description="MFO 차별화 관제 (B 구성 준수 · C 오버레이 · D 서비스 트리+SLA, A 서비스 경로는 12/02 뺌)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--baseline", action="store_true", help="지금 NVE 피어 수를 기준선으로")
    a = ap.parse_args()
    chk = load(os.path.join(HERE, "checks.yml"))
    p = plan(chk)
    if a.plan:
        for t in p["templates"]:
            print(f"템플릿 {t['name']} ({t['platform']}): 항목 {t['items']}, 트리거 {len(t['triggers'])}")
        print("서비스 경로:", *p["paths"], sep="\n  ")
        print("DCI 저장 안 한 변경:", ", ".join(p["dci"]))
        print("서비스 트리:", *p["services"], sep="\n  ")
        print("SLA:", p["sla"])
        return 0
    e = os.environ
    api = Api(e.get("ZBX_URL", "http://10.99.34.111/zabbix"), e.get("ZBX_USER", "Admin"), e.get("ZBX_PASSWORD", "CHANGE_ME"))
    if a.baseline:
        for key, macro, label in BASELINES:
            rows = baseline(api, key, macro)
            print(f"{label} 기준선:", ", ".join(f"{h} {v}" for h, v in rows) or "없음 (수집 전)")
        return 0
    warn = []
    ensure_global_macros(api, chk["api_macros"], secret={"{$MFO.API.PASSWORD}"})
    ensure_global_macros(api, chk["ios_macros"], secret={"{$MFO.IOS.PASSWORD}"})
    required = ";;".join(f"{k}=>{v}" for k, v in chk["baseline_required"].items())
    for plat, t in chk["templates"].items():
        build_template(api, chk, plat, t, required)
        print(f"템플릿: {t['name']}")
    hostids = {h["host"]: h["hostid"] for h in api.call("host.get", {"output": ["hostid", "host"]})}
    build_paths(api, chk, hostids, warn)
    build_dci(api, chk, hostids, warn)
    svc = build_services(api, chk)
    n = cleanup(api, hostids, chk)
    print(f"서비스 경로 {len(chk['paths'])}개, DCI {len(chk['dci_unsaved']['hosts'])}대, 서비스 {len(svc)}개, SLA 1개, 옛 항목 정리 {n}개")
    for w in warn:
        print("  [확인]", w)
    print("다음: register.py --apply (템플릿 붙이기·호스트 태그) → 몇 분 뒤 mfo_checks.py --baseline")
    return 0


if __name__ == "__main__":
    sys.exit(main())

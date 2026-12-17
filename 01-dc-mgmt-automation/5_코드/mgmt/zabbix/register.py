#!/usr/bin/env python3
"""Zabbix 호스트 자동 등록 — 패브릭 22대 + 관리 라우터·DCI·외부망 + 관리 서버를 한 번에.

사용 (중앙 서버에서, 표준 라이브러리 + PyYAML만 사용):
  ./register.py --plan                       # 등록할 내용만 보여 줌 (Zabbix 접속 안 함)
  ZBX_URL=http://127.0.0.1/zabbix ZBX_USER=Admin ZBX_PASSWORD=... \
  ZBX_SMTP_PASSWORD='Gmail 앱 비밀번호' ./register.py --apply
  ./register.py --apply --only MGMT-R-NOC,MGMT-R-A   # 올라온 장비만 먼저 (맵·대시보드 건너뜀)
  (커뮤니티 기본 CHANGE_ME_SNMP, 메일 주소는 zabbix.yml mail. ZBX_SMTP_PASSWORD 가 없으면 메일 설정만 건너뜀)

하는 일 (다시 실행해도 같은 결과 — 있으면 갱신, 없으면 생성):
  1. 호스트 그룹, 프록시(MGMT-SRV-A/B, active) 만들기
  2. 전역 매크로 {$SNMP_COMMUNITY}
  3. 호스트 등록: 종류별 템플릿, SNMP v2c 또는 agent, 존별 프록시
  4. MFO 호스트 + 드리프트 항목(trapper) + 트리거 "MFO drift detected"
  5. 메일 알림 동작: 트리거 이름 5종(응답 없음·Link down·BGP·MFO drift·ASA 대기 장비 없음)만 메일
  6. 메일 보내기(Gmail SMTP) 설정 + Admin 사용자에 받는 주소 등록
  7. 관제 화면: 네트워크 맵 2단(topology.yml) + 대시보드 3장(dashboard.yml) — views.py
     맵 링크의 장애 표시는 인터페이스 자동 발견 뒤에 붙으므로, 장비 수집이 시작되고 한 번 더 실행
"""
import argparse
import json
import os
import sys
import urllib.request

import yaml

import views

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))   # lab5_final_project


def load(p):
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f)


def fabric_of(d, sites):
    """서비스 트리(mfo_checks.py)가 장애를 모으는 호스트 태그 mfo.fabric — A-2세대 / A-1세대 / B (12/02)"""
    if d["site"] != "A":
        return d["site"]
    ov = d.get("overlay") or (sites.get("A") or {}).get("overlay", "evpn")
    return "A-2세대" if ov == "evpn" else "A-1세대"


# ---------------------------------------------------------------------
# 1) 등록 계획 만들기 (Zabbix 없이도 계산·시험 가능)
# ---------------------------------------------------------------------
def build_plan(cfg, devices, extra, servers):
    hosts = []

    def add(name, zone, kind, ip, groups, tags=None):
        k = cfg["kinds"][kind]
        hosts.append({
            "name": name, "zone": zone, "kind": kind, "ip": ip, "iface": k["iface"],
            "proxy": cfg["proxies"].get(zone),
            "groups": [cfg["site_groups"][zone]] + groups,
            "templates": k["templates"],
            "tags": tags or {},
        })

    sites = devices.get("sites") or {}
    for d in devices["devices"]:
        if d.get("ztp") == "pending":      # ZTP 증설 후보는 합류할 때 MFO 콘솔이 등록 (같은 역할 장비 복제, 12/01)
            continue
        add(d["name"], d["site"], d["platform"], d["mgmt_ip"], [cfg["role_groups"][d["role"]]],
            {"mfo.fabric": fabric_of(d, sites), "mfo.role": d["role"]})
    for h in extra["hosts"]:
        add(h["name"], h["zone"], h["kind"], h["ip"], [h["group"]], {"mfo.fabric": "DCI"} if h["group"] == "DCI" else None)
    for s in servers["servers"]:
        zone = s["zone"]
        # 서버 자신은 로컬 agent 로 수집 (중앙 = Zabbix 서버, 사이트 = 자기 proxy)
        add(s["name"], zone, "server", "127.0.0.1", [cfg["role_groups"]["server"]])
    names = [h["name"] for h in hosts]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        raise ValueError(f"호스트 이름 중복: {sorted(dup)}")
    return hosts


# ---------------------------------------------------------------------
# 2) Zabbix API (JSON-RPC, 7.0)
# ---------------------------------------------------------------------
class Api:
    def __init__(self, url, user, password):
        self.url = url.rstrip("/") + "/api_jsonrpc.php"
        self.token, self.n = None, 0
        self.token = self.call("user.login", {"username": user, "password": password})

    def call(self, method, params):
        self.n += 1
        body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": self.n}).encode()
        h = {"Content-Type": "application/json-rpc"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        r = json.load(urllib.request.urlopen(urllib.request.Request(self.url, data=body, headers=h), timeout=30))
        if "error" in r:
            raise RuntimeError(f"{method}: {r['error'].get('data') or r['error']}")
        return r["result"]


def ensure_group(api, name, cache):
    if name not in cache:
        g = api.call("hostgroup.get", {"filter": {"name": [name]}, "output": ["groupid"]})
        cache[name] = g[0]["groupid"] if g else api.call("hostgroup.create", {"name": name})["groupids"][0]
    return cache[name]


def ensure_proxy(api, name, cache):
    if name not in cache:
        p = api.call("proxy.get", {"filter": {"name": [name]}, "output": ["proxyid"]})
        cache[name] = p[0]["proxyid"] if p else api.call("proxy.create", {"name": name, "operating_mode": 0})["proxyids"][0]
    return cache[name]


def pick_templates(api, choices, cache, warn):
    ids = []
    for options in choices:
        for name in options:
            if name not in cache:
                t = api.call("template.get", {"filter": {"name": [name]}, "output": ["templateid"]})
                cache[name] = t[0]["templateid"] if t else None
            if cache[name]:
                ids.append({"templateid": cache[name]})
                break
        else:
            warn.add(f"템플릿 없음: {options}")
    return ids


def interface(h, macro):
    if h["iface"] == "agent":
        return {"type": 1, "main": 1, "useip": 1, "ip": h["ip"], "dns": "", "port": "10050"}
    return {"type": 2, "main": 1, "useip": 1, "ip": h["ip"], "dns": "", "port": "161",
            "details": {"version": 2, "bulk": 1, "community": macro}}


def asa_failover(api, cfg, names):
    """ASA 페일오버 상태 항목 4개 + 트리거 2개 (11/30). 공식 ASAv 템플릿에 없어서 호스트에 직접"""
    fo = cfg.get("asa_failover")
    if not fo:
        return
    for host in fo["hosts"]:
        if host not in names:
            continue
        cur = api.call("host.get", {"filter": {"host": [host]}, "output": ["hostid"], "selectInterfaces": ["interfaceid", "type"]})
        if not cur:
            continue
        hid = cur[0]["hostid"]
        ifid = next((i["interfaceid"] for i in cur[0].get("interfaces") or [] if str(i.get("type")) == "2"), None)
        if not ifid:                                   # SNMP 인터페이스 없음
            continue
        for unit, idx in fo["units"].items():
            for col, vt, suffix, label in ((3, 3, "", "상태 (9 활성 · 10 대기)"), (4, 4, ".detail", "설명")):
                key = f"asa.failover.{unit}{suffix}"
                body = {"name": f"ASA 페일오버 {unit.capitalize()} {label}", "key_": key, "type": 20, "value_type": vt,
                        "snmp_oid": f"get[{fo['oid']}.{col}.{idx}]", "delay": "1m", "interfaceid": ifid,
                        "tags": [{"tag": "component", "value": "failover"}]}
                it = api.call("item.get", {"hostids": hid, "filter": {"key_": key}, "output": ["itemid"]})
                if it:
                    api.call("item.update", {"itemid": it[0]["itemid"], **{k: v for k, v in body.items() if k != "key_"}})
                else:
                    api.call("item.create", dict(body, hostid=hid))
        p, s2 = f"/{host}/asa.failover.primary", f"/{host}/asa.failover.secondary"
        trig = [
            ("ASA failover: active unit changed",
             f"last({p},#1)<>last({p},#2) and last({p},#2)>0", 4,
             "활성 장비가 바뀜 (Primary 상태 값이 변함). 원인 확인: show failover history"),
            ("ASA failover: no standby unit",
             f"last({p})<>10 and last({s2})<>10", 4,
             "대기(standby) 장비가 없음 — 한 대 고장·페일오버 링크 끊김·Failover Off. 이 상태에서 활성 장비가 죽으면 외부망 단절"),
        ]
        for desc, expr, pri, cmt in trig:
            t = api.call("trigger.get", {"hostids": hid, "filter": {"description": desc}, "output": ["triggerid"]})
            if t:
                api.call("trigger.update", {"triggerid": t[0]["triggerid"], "expression": expr, "priority": pri, "comments": cmt})
            else:
                api.call("trigger.create", {"description": desc, "expression": expr, "priority": pri, "comments": cmt})


def quiet_triggers(api, cfg):
    """실습에서 의미 없는 트리거를 장비·서버 쪽에서 끔 (zabbix.yml quiet_triggers, 12/01). 다시 실행해도 됨"""
    n = 0
    for q in cfg.get("quiet_triggers") or []:
        q = q if isinstance(q, dict) else {"trigger": q}          # 글자만 = 트리거 이름, {trigger, item|key} = 그 항목에 걸린 것만
        for t in api.call("trigger.get", {"search": {"description": q["trigger"]}, "filter": {"status": 0}, "templated": False,
                                          "output": ["triggerid"], "selectItems": ["name", "key_"]}):
            if q.get("item") and not any(q["item"] in i["name"] for i in t["items"]):
                continue
            if q.get("key") and not any(i["key_"] == q["key"] for i in t["items"]):
                continue
            api.call("trigger.update", {"triggerid": t["triggerid"], "status": 1})
            n += 1
    # 끈 트리거에 열려 있던 장애도 닫음 (12/02) — 트리거를 꺼도 열린 장애는 서비스 트리 계산에 남음
    #   자동 발견 트리거는 수동 닫기를 직접 못 바꿈 → 템플릿 원형(prototype)에서 허용하고 발견 규칙을 바로 다시 돌림
    allow_close_quieted(api)
    off = [t["triggerid"] for t in api.call("trigger.get", {"filter": {"status": 1, "value": 1, "manual_close": 1}, "templated": False,
                                                            "output": ["triggerid"]})]
    if off:
        ev = [p["eventid"] for p in api.call("problem.get", {"objectids": off, "output": ["eventid"]})]
        if ev:
            api.call("event.acknowledge", {"eventids": ev, "action": 1 | 4, "message": "억제 대상 (zabbix.yml quiet_triggers)"})
    return n


def allow_close_quieted(api):
    """꺼진(억제한) 자동 발견 트리거 중 수동 닫기가 안 되는 것 → 템플릿 원형에서 허용 + 발견 규칙 즉시 실행 (12/02)"""
    stuck = api.call("trigger.get", {"filter": {"status": 1, "value": 1, "manual_close": 0, "flags": 4}, "templated": False,
                                     "output": ["triggerid"], "selectTriggerDiscovery": ["parent_triggerid"], "selectHosts": ["hostid"]})
    if not stuck:
        return 0
    protos = {t["triggerDiscovery"]["parent_triggerid"] for t in stuck}
    done, rules = set(), set()
    for p in api.call("triggerprototype.get", {"triggerids": list(protos), "output": ["triggerid", "templateid"],
                                               "selectDiscoveryRule": ["itemid"]}):
        rules.add(p["discoveryRule"]["itemid"])
        tid = p["templateid"]                                    # 호스트 원형은 템플릿 원형을 물려받음 → 맨 위 템플릿 원형을 고침
        while tid and tid != "0":
            up = api.call("triggerprototype.get", {"triggerids": [tid], "output": ["triggerid", "templateid"]})
            if not up or up[0]["templateid"] in ("0", None):
                break
            tid = up[0]["templateid"]
        if tid and tid != "0" and tid not in done:
            api.call("triggerprototype.update", {"triggerid": tid, "manual_close": 1})
            done.add(tid)
    for r in rules:                                             # 발견 규칙 "지금 확인" → 원형 변경이 발견 트리거에 반영
        api.call("task.create", [{"type": 6, "request": {"itemid": r}}])
    return len(done)


def apply(api, cfg, hosts, community, smtp_password=None):
    gcache, pcache, tcache, warn = {}, {}, {}, set()
    # 전역 매크로
    m = api.call("usermacro.get", {"globalmacro": True, "filter": {"macro": cfg["snmp_macro"]}})
    if m:
        api.call("usermacro.updateglobal", {"globalmacroid": m[0]["globalmacroid"], "value": community})
    else:
        api.call("usermacro.createglobal", {"macro": cfg["snmp_macro"], "value": community})
    # 호스트
    made = updated = 0
    for h in hosts:
        body = {
            "host": h["name"],
            "groups": [{"groupid": ensure_group(api, g, gcache)} for g in h["groups"]],
            "templates": pick_templates(api, h["templates"], tcache, warn),
            "monitored_by": 1 if h["proxy"] else 0,
            "tags": [{"tag": "site", "value": h["zone"]}, {"tag": "kind", "value": h["kind"]}]
                    + [{"tag": k, "value": v} for k, v in (h.get("tags") or {}).items()],
        }
        # 템플릿 매크로는 전역 매크로보다 우선 → 호스트 매크로로 덮어씀 (SNMP 공통 + 장비 종류별)
        macros = dict(cfg.get("host_macros") or {}) if h["iface"] == "snmp" else {}
        macros.update(cfg["kinds"][h["kind"]].get("host_macros") or {})
        if macros:
            body["macros"] = [{"macro": k, "value": v} for k, v in macros.items()]
        if h["proxy"]:
            body["proxyid"] = ensure_proxy(api, h["proxy"], pcache)
        cur = api.call("host.get", {"filter": {"host": [h["name"]]}, "output": ["hostid"], "selectInterfaces": ["interfaceid"],
                                    "selectParentTemplates": ["templateid"], "selectMacros": ["macro", "value"]})
        if cur:
            body["hostid"] = cur[0]["hostid"]
            # mfo_checks.py --baseline 이 넣은 장비별 매크로({$MFO.*})는 지우지 않음 (host.update 의 macros 는 통째 교체, 12/02)
            if "macros" in body:
                have = {m["macro"] for m in body["macros"]}
                body["macros"] += [{"macro": m["macro"], "value": m["value"]} for m in cur[0].get("macros") or []
                                   if m["macro"].startswith("{$MFO.") and m["macro"] not in have]
            # 빠지는 템플릿은 항목까지 정리 (안 하면 옛 항목이 남아 새 템플릿과 키가 겹침, 예: Nexus 공식 → 9000v 보정본)
            want = {t["templateid"] for t in body["templates"]}
            drop = [{"templateid": t["templateid"]} for t in cur[0].get("parentTemplates", []) if t["templateid"] not in want]
            if drop:
                body["templates_clear"] = drop
            api.call("host.update", body)
            updated += 1
        else:
            body["interfaces"] = [interface(h, cfg["snmp_macro"])]
            api.call("host.create", body)
            made += 1
    # 인터페이스 발견: 내려간 포트(lost)를 비활성하지 않음 → oper up 만 수집해도 Link down 알림이 유지됨
    if cfg.get("if_discovery_keep_lost"):
        tids = [t for t in tcache.values() if t]
        for r in api.call("discoveryrule.get", {"templateids": tids, "filter": {"key_": "net.if.discovery"},
                                                "output": ["itemid", "enabled_lifetime_type"]}) if tids else []:
            if r["enabled_lifetime_type"] != "1":                     # 1 = 비활성 안 함 (2 = 즉시, 템플릿 기본)
                api.call("discoveryrule.update", {"itemid": r["itemid"], "enabled_lifetime_type": 1})
    # ASA 페일오버 (활성 주소 호스트에만)
    asa_failover(api, cfg, {h["name"] for h in hosts})
    quiet_triggers(api, cfg)
    # MFO 드리프트
    mfo = api.call("host.get", {"filter": {"host": [cfg["mfo_host"]]}, "output": ["hostid"]})
    hid = mfo[0]["hostid"] if mfo else api.call("host.create", {
        "host": cfg["mfo_host"], "groups": [{"groupid": ensure_group(api, cfg["role_groups"]["server"], gcache)}]})["hostids"][0]
    if not api.call("item.get", {"hostids": hid, "filter": {"key_": cfg["drift_item_key"]}, "output": ["itemid"]}):
        api.call("item.create", {"hostid": hid, "name": "MFO 드리프트 건수 (정책과 다른 장비 설정 수)",
                                 "key_": cfg["drift_item_key"], "type": 2, "value_type": 3})
    expr = f"last(/{cfg['mfo_host']}/{cfg['drift_item_key']})>0"
    if not api.call("trigger.get", {"hostids": hid, "filter": {"description": "MFO drift detected"}, "output": ["triggerid"]}):
        api.call("trigger.create", {"description": "MFO drift detected", "expression": expr, "priority": 4,
                                    "comments": "MFO 점검에서 정책과 다른 장비 설정 발견 — MFO 콘솔에서 확인 후 복구 또는 정책 반영"})
    backup_failed_items(api, cfg, hid)
    syslog_alert_items(api, cfg, warn)
    postcheck_items(api, cfg, hid)
    # 메일 알림 동작 (있으면 조건만 맞춤 — 메일 대상이 늘어날 때, 11/30 ASA 페일오버 추가)
    conds = [{"conditiontype": 3, "operator": 2, "value": v} for v in cfg["mail_trigger_name_contains"]]
    act = api.call("action.get", {"filter": {"name": cfg["mail_action_name"]}, "output": ["actionid"]})
    if act:
        api.call("action.update", {"actionid": act[0]["actionid"], "filter": {"evaltype": 2, "conditions": conds}})
    else:
        grp = api.call("usergroup.get", {"filter": {"name": "Zabbix administrators"}, "output": ["usrgrpid"]})
        api.call("action.create", {
            "name": cfg["mail_action_name"], "eventsource": 0, "status": 0, "esc_period": "1h",
            "filter": {"evaltype": 2, "conditions": conds},              # 2 = OR
            "operations": [{"operationtype": 0, "opmessage": {"default_msg": 1},
                            "opmessage_grp": [{"usrgrpid": grp[0]["usrgrpid"]}]}],
            "recovery_operations": [{"operationtype": 11, "opmessage": {"default_msg": 1}}],
        })
    setup_mail(api, cfg["mail"], smtp_password, warn)
    return made, updated, sorted(warn)


def setup_mail(api, mail, smtp_password, warn):
    """중앙 서버의 Email 미디어 타입을 Gmail SMTP 로 맞추고, Admin 에 받는 주소를 등록"""
    if not smtp_password:
        warn.add("ZBX_SMTP_PASSWORD 없음 → 메일 설정 건너뜀 (Gmail 앱 비밀번호를 주고 다시 실행)")
        return
    mt = api.call("mediatype.get", {"filter": {"name": [mail["media_type"]]}, "output": ["mediatypeid"]})
    body = {"smtp_server": mail["smtp_server"], "smtp_port": str(mail["smtp_port"]), "smtp_helo": "gmail.com",
            "smtp_email": mail["from"], "smtp_security": 1, "smtp_verify_peer": 0, "smtp_verify_host": 0,
            "smtp_authentication": 1, "username": mail["from"], "passwd": smtp_password, "status": 0}
    if mt:
        mtid = mt[0]["mediatypeid"]
        api.call("mediatype.update", dict(body, mediatypeid=mtid))
    else:
        mtid = api.call("mediatype.create", dict(body, name=mail["media_type"], type=0))["mediatypeids"][0]
    u = api.call("user.get", {"filter": {"username": [mail["user"]]}, "output": ["userid"]})
    if not u:
        warn.add(f"Zabbix 사용자 {mail['user']} 없음 → 받는 주소 등록 못 함"); return
    api.call("user.update", {"userid": u[0]["userid"], "medias": [{
        "mediatypeid": mtid, "sendto": [mail["to"]], "active": 0, "severity": 63, "period": "1-7,00:00-24:00"}]})


def mail_only():
    """Gmail 앱 비밀번호만 받아 메일 설정 (12/01). 터미널에서 직접 입력 → Gmail 로그인·시험 메일 → Zabbix 반영"""
    import getpass, smtplib
    from email.mime.text import MIMEText
    cfg = load(os.path.join(HERE, "zabbix.yml"))
    mail = cfg["mail"]
    pw = (os.environ.get("ZBX_SMTP_PASSWORD") or getpass.getpass(f"{mail['from']} 앱 비밀번호 16자리 (화면에 안 보임): ")).replace(" ", "")
    if len(pw) != 16:
        print(f"[중단] 앱 비밀번호는 16자리여야 함 (지금 {len(pw)}자리, 띄어쓰기는 빼고 셈)")
        return 1
    print(f"1) Gmail 로그인 시험 ({mail['smtp_server']}:{mail['smtp_port']})")
    msg = MIMEText("MFO Zabbix 메일 알림 설정 시험입니다. 이 메일이 오면 앱 비밀번호가 맞습니다.", "plain", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = "[MFO] 메일 알림 설정 시험", mail["from"], mail["to"]
    try:
        with smtplib.SMTP(mail["smtp_server"], mail["smtp_port"], timeout=20) as s:
            s.starttls()
            s.login(mail["from"], pw)
            s.sendmail(mail["from"], [mail["to"]], msg.as_string())
    except smtplib.SMTPAuthenticationError:
        print("[중단] Gmail 로그인 실패 — 앱 비밀번호를 다시 확인 (구글 계정 2단계 인증이 켜져 있어야 함)")
        return 1
    except Exception as e:
        print(f"[중단] 메일 보내기 실패: {e}")
        return 1
    print(f"   성공 — {mail['to']} 로 시험 메일 보냄")
    env = os.environ
    api = Api(env.get("ZBX_URL", "http://10.99.34.111/zabbix"), env.get("ZBX_USER", "Admin"), env.get("ZBX_PASSWORD", "CHANGE_ME"))
    warn = set()
    setup_mail(api, mail, pw, warn)
    for w in warn:
        print("  [확인]", w)
    mt = api.call("mediatype.get", {"filter": {"name": [mail["media_type"]]}, "output": ["name", "status", "smtp_server"]})
    print(f"2) Zabbix 미디어 '{mail['media_type']}': {mt[0]['smtp_server']}, {'사용' if mt and mt[0]['status'] == '0' else '꺼짐'} · 받는 사람 {mail['user']} → {mail['to']}")
    return 0


def views_only(a):
    topo, dash = load(os.path.join(HERE, "topology.yml")), load(os.path.join(HERE, "dashboard.yml"))
    cfg = load(os.path.join(HERE, "zabbix.yml"))
    if a.plan:
        print("맵·대시보드만 그림 (등록된 장비 기준) — --apply 로 실행")
        return 0
    env = os.environ
    missing = [k for k in ("ZBX_URL", "ZBX_USER", "ZBX_PASSWORD") if not env.get(k)]
    if missing:
        print("[중단] 환경 변수 없음:", ", ".join(missing))
        return 1
    api = Api(env["ZBX_URL"], env["ZBX_USER"], env["ZBX_PASSWORD"])
    warn = set()
    v = views.apply_views(api, cfg, topo, dash, warn)
    print(f"완료: 맵 {v['maps']}개, 대시보드 위젯 {v['widgets']}개")
    for w in sorted(warn):
        print("  [확인]", w)
    return 0



BACKUP_FAILED_TRIGGER = "MFO 백업 실패 장비 {ITEM.LASTVALUE1}대 (10분 뒤 재시도도 실패)"


def backup_failed_items(api, cfg, hid):
    """MFO 자동 점검에서 설정을 못 읽은 장비 수·목록 (12/02). 정시 점검 + 10분 뒤 재시도 2번 연속 실패면 경고 (메일 없음)"""
    k, kl = cfg["backup_failed_key"], cfg["backup_failed_list_key"]
    for key, name, vt in ((k, "MFO 백업 실패 장비 수 (자동 점검에서 설정을 못 읽음)", 3),
                          (kl, "MFO 백업 실패 장비 목록", 4)):
        if not api.call("item.get", {"hostids": hid, "filter": {"key_": key}, "output": ["itemid"]}):
            api.call("item.create", {"hostid": hid, "name": name, "key_": key, "type": 2, "value_type": vt})
    expr = f"min(/{cfg['mfo_host']}/{k},#2)>0 and length(last(/{cfg['mfo_host']}/{kl}))>=0"
    body = {"expression": expr, "priority": 2,
            "comments": "정시 자동 점검과 10분 뒤 재시도 모두 이 장비들의 설정을 못 읽음 → 드리프트는 그 장비의 예전 백업으로 계산되는 중. "
                        "장비 응답·관리망·mfo 계정(API 로그인) 확인. 항목 'MFO 백업 실패 장비 목록'"}
    cur = api.call("trigger.get", {"hostids": hid, "filter": {"description": BACKUP_FAILED_TRIGGER}, "output": ["triggerid"]})
    if cur:
        api.call("trigger.update", dict(body, triggerid=cur[0]["triggerid"]))
    else:
        api.call("trigger.create", dict(body, description=BACKUP_FAILED_TRIGGER))

POSTCHECK_TRIGGER = "배포 뒤 확인: 상태가 줄어듦 {ITEM.LASTVALUE1}건 ({ITEM.LASTVALUE2})"


def postcheck_items(api, cfg, hid):
    """MFO 배포 뒤 상태 감소 (12/02) — 콘솔이 작업마다 보냄(0 이면 해제). 높음 · 메일"""
    k, kl = cfg["postcheck_key"], cfg["postcheck_list_key"]
    for key, name, vt in ((k, "MFO 배포 뒤 줄어든 상태 수 (OSPF FULL · EVPN 세션 · VTEP)", 3), (kl, "MFO 배포 뒤 줄어든 상태 내용", 4)):
        if not api.call("item.get", {"hostids": hid, "filter": {"key_": key}, "output": ["itemid"]}):
            api.call("item.create", {"hostid": hid, "name": name, "key_": key, "type": 2, "value_type": vt})
    body = {"expression": f"last(/{cfg['mfo_host']}/{k})>0 and length(last(/{cfg['mfo_host']}/{kl}))>=0", "priority": 4,
            "manual_close": 1,
            "comments": "MFO 콘솔이 장비를 바꾼 뒤 OSPF FULL · EVPN 세션 · VTEP 수가 배포 전보다 줄었고 20초 간격 3번 다시 재도 그대로임. "
                        "방금 배포가 원인인지 확인하고 필요하면 원복 (백업 · 원복 화면). 다음 배포에서 0 이 오면 해제"}
    cur = api.call("trigger.get", {"hostids": hid, "filter": {"description": POSTCHECK_TRIGGER}, "output": ["triggerid"]})
    if cur:
        api.call("trigger.update", dict(body, triggerid=cur[0]["triggerid"]))
    else:
        api.call("trigger.create", dict(body, description=POSTCHECK_TRIGGER))


def syslog_key(sa, rule):
    return f'logrt["{sa["path"]}","{rule["regex"]}",,,skip]'


def syslog_alert_items(api, cfg, warn):
    """보호 기능 동작 알림 (12/02) — 중앙 syslog 파일을 중앙 agent2(능동)가 읽어 문구가 나오면 경고 · 메일, 10분 조용하면 해제"""
    sa = cfg.get("syslog_alerts")
    if not sa:
        return
    h = api.call("host.get", {"filter": {"host": [sa["host"]]}, "output": ["hostid"]})
    if not h:
        warn.add(f"syslog 알림: 호스트 {sa['host']} 없음")
        return
    hid = h[0]["hostid"]
    for r in sa["rules"]:
        key = syslog_key(sa, r)
        body = {"name": f"장비 로그: {r['name'][7:]}", "key_": key, "type": 7, "value_type": 2, "delay": "30s",
                "history": "7d", "tags": [{"tag": "mfo.check", "value": "protect"}]}
        cur = api.call("item.get", {"hostids": hid, "filter": {"key_": key}, "output": ["itemid"]})
        if cur:
            api.call("item.update", dict({k: v for k, v in body.items() if k != "key_"}, itemid=cur[0]["itemid"]))
        else:
            api.call("item.create", dict(body, hostid=hid))
        # count() 만 쓰면 새 로그가 와야 다시 계산돼 해제되지 않음(12/03 발견) → 시간으로 계산되는 nodata() 를 같이 둔다
        tb = {"expression": f"count(/{sa['host']}/{key},{sa['window']})>0 and nodata(/{sa['host']}/{key},{sa['window']})=0",
              "priority": r["priority"],
              "comments": r["hint"] + " — 마지막 로그는 항목 값", "tags": [{"tag": "mfo.check", "value": "protect"}],
              "manual_close": 1}
        desc = r["name"] + " ({ITEM.LASTVALUE1})"
        cur = api.call("trigger.get", {"hostids": hid, "filter": {"description": desc}, "output": ["triggerid"]})
        if cur:
            api.call("trigger.update", dict(tb, triggerid=cur[0]["triggerid"]))
        else:
            api.call("trigger.create", dict(tb, description=desc))


def main():
    ap = argparse.ArgumentParser(description="Zabbix 호스트 자동 등록")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true", help="등록할 내용만 출력")
    g.add_argument("--apply", action="store_true", help="Zabbix API로 실제 등록")
    g.add_argument("--mail-only", action="store_true", help="Gmail 앱 비밀번호만 입력받아 메일 설정 (시험 메일 보낸 뒤 Zabbix 반영)")
    ap.add_argument("--servers-only", action="store_true", help="관리 서버 3대만 등록 (맵·대시보드 건너뜀, 장비 올라오기 전 테스트용)")
    ap.add_argument("--only", metavar="이름,이름", help="계획에서 이 호스트만 등록 (맵·대시보드 건너뜀, 장비가 올라오는 대로 조금씩 등록)")
    ap.add_argument("--views-only", action="store_true",
                    help="호스트 등록 없이 맵·대시보드만 (이미 등록된 장비로 그림 — 아직 없는 장비를 등록해 경고가 쏟아지는 것 방지)")
    a = ap.parse_args()
    if a.mail_only:
        return mail_only()
    if a.views_only:
        return views_only(a)
    cfg = load(os.path.join(HERE, "zabbix.yml"))
    if a.servers_only:
        plan = []
        srv = load(os.path.join(ROOT, "mgmt", "servers", "servers.yml"))
        for s in srv["servers"]:
            plan.append({"name": s["name"], "zone": s["zone"], "kind": "server", "ip": "127.0.0.1",
                         "iface": cfg["kinds"]["server"]["iface"],
                         "proxy": cfg["proxies"].get(s["zone"]),
                         "groups": [cfg["site_groups"][s["zone"]], cfg["role_groups"]["server"]],
                         "templates": cfg["kinds"]["server"]["templates"]})
        names = [h["name"] for h in plan]
        assert len(names) == len(set(names)), "중복"
    else:
        plan = build_plan(cfg, load(os.path.join(ROOT, "mfo", "inventory", "devices.yml")),
                          load(os.path.join(HERE, "hosts_extra.yml")), load(os.path.join(ROOT, "mgmt", "servers", "servers.yml")))
    partial = a.servers_only or bool(a.only)
    if a.only:
        want = [x.strip() for x in a.only.split(",") if x.strip()]
        unknown = sorted(set(want) - {h["name"] for h in plan})
        if unknown:
            print("[중단] 계획에 없는 이름:", ", ".join(unknown))
            return 1
        plan = [h for h in plan if h["name"] in want]
    by = {}
    for h in plan:
        by.setdefault(h["proxy"] or "중앙 서버 직접", []).append(h)
    print(f"등록 대상 {len(plan)}대")
    for who, hs in by.items():
        print(f"  [{who}] {len(hs)}대: " + ", ".join(f"{h['name']}({h['kind']})" for h in hs))
    topo, dash = load(os.path.join(HERE, "topology.yml")), load(os.path.join(HERE, "dashboard.yml"))
    if partial:
        maps, mwarn = {}, []
    else:
        maps, mwarn = views.build_maps(topo, {h["name"] for h in plan})
    print("관제 맵: " + ", ".join(f"{m['name']}(장비 {len(m['elements'])}, 링크 {len(m['links'])})" for m in maps.values()))
    print(f"대시보드 '{dash['name']}': " + ", ".join(f"{p['name']}(위젯 {len(p['widgets'])})" for p in dash["pages"]))
    for w in mwarn:
        print("  [확인]", w)
    if a.plan:
        return 0
    env = os.environ
    missing = [k for k in ("ZBX_URL", "ZBX_USER", "ZBX_PASSWORD") if not env.get(k)]
    if missing:
        print("[중단] 환경 변수 없음:", ", ".join(missing))
        return 1
    api = Api(env["ZBX_URL"], env["ZBX_USER"], env["ZBX_PASSWORD"])
    made, updated, warn = apply(api, cfg, plan, env.get("MFO_SNMP_COMMUNITY") or "CHANGE_ME_SNMP", env.get("ZBX_SMTP_PASSWORD"))
    view_warn = set()
    if partial:
        print("  (일부만 등록 — 맵·대시보드 건너뜀)")
        v = {"maps": 0, "widgets": 0}
    else:
        v = views.apply_views(api, cfg, topo, dash, view_warn)
    warn = sorted(set(warn) | view_warn)
    print(f"완료: 새로 등록 {made}, 갱신 {updated} / 맵 {v['maps']}개, 대시보드 위젯 {v['widgets']}개")
    for w in warn:
        print("  [확인]", w)
    return 0


if __name__ == "__main__":
    sys.exit(main())

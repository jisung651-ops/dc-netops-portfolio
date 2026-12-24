#!/usr/bin/env python
"""2-D gNMI 텔레메트리 경보(Prometheus) → 기존 Zabbix (CENTRAL). 있으면 건너뜀.

  호스트 LAB8-TELEMETRY (그룹 "lab8 텔레메트리")
    l8.prom.alerts          HTTP agent 30초: PNET Prometheus ALERTS{alertstate="firing",lab="lab8"} (JSON)
    l8.alert[<경보 이름>]    종속 항목: 그 경보가 울리는 계열 수 (없으면 0)
  트리거: 경보마다 'lab8: <설명>' + Prometheus 응답 없음

Prometheus 는 PNET 10.99.34.150:19090 (CENTRAL 만 허용, srl.py tele 가 iptables 로 막음).
사용: python tools/zabbix_telemetry.py            (ZBX_URL · ZBX_USER · ZBX_PASS 로 바꿀 수 있음)
"""
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "srl"))
import srl  # noqa: E402

URL = os.environ.get("ZBX_URL", "http://10.99.34.111/zabbix/api_jsonrpc.php")
USER, PASS = os.environ.get("ZBX_USER", "Admin"), os.environ.get("ZBX_PASS", "CHANGE_ME")
H, G = "LAB8-TELEMETRY", "lab8 텔레메트리"
PROM = "http://10.99.34.150:19090/api/v1/query"
PRIO = {"L8AclMissing": 3, "L8AclDrift": 3, "L8SrlBgpDown": 2, "L8SoakViolation": 2, "L8FabricBgpDown": 4, "L8TargetDown": 2}
_tok = None


def api(method, params):
    hdr = {"Content-Type": "application/json-rpc"}
    if _tok:
        hdr["Authorization"] = f"Bearer {_tok}"
    req = urllib.request.Request(URL, json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode(), hdr)
    r = json.loads(urllib.request.urlopen(req, timeout=30).read())
    if "error" in r:
        raise RuntimeError(f"{method}: {r['error']}")
    return r["result"]


def alerts():
    """srl.alert_rules() 에서 (이름, 설명)"""
    out, name = [], None
    for ln in srl.alert_rules().splitlines():
        m = re.match(r"\s*- alert: (\S+)", ln)
        if m:
            name = m.group(1)
        m = re.search(r'summary: "([^"]+)"', ln)
        if m and name:
            out.append((name, m.group(1)))
    return out


def main():
    global _tok
    _tok = api("user.login", {"username": USER, "password": PASS})
    g = api("hostgroup.get", {"filter": {"name": [G]}})
    gid = g[0]["groupid"] if g else api("hostgroup.create", {"name": G})["groupids"][0]
    h = api("host.get", {"filter": {"host": [H]}})
    hid = h[0]["hostid"] if h else api("host.create", {"host": H, "name": "lab8 텔레메트리 (gNMI → Prometheus)",
                                                       "groups": [{"groupid": gid}]})["hostids"][0]
    have = {i["key_"]: i["itemid"] for i in api("item.get", {"hostids": hid, "output": ["key_"]})}
    if "l8.prom.alerts" not in have:
        have["l8.prom.alerts"] = api("item.create", {
            "hostid": hid, "name": "Prometheus 울리는 경보 (lab8)", "key_": "l8.prom.alerts", "type": 19, "value_type": 4,
            "delay": "30s", "history": "1d", "trends": "0", "url": PROM, "timeout": "10s",
            "query_fields": [{"name": "query", "value": 'ALERTS{alertstate="firing",lab="lab8"}'}]})["itemids"][0]
    new_i = []
    for name, desc in alerts():
        key = f"l8.alert[{name}]"
        if key in have:
            continue
        new_i.append({"hostid": hid, "name": f"경보 {name}: {desc}", "key_": key, "type": 18, "value_type": 3,
                      "master_itemid": have["l8.prom.alerts"], "history": "7d",
                      "preprocessing": [{"type": 12, "params": f"$.data.result[?(@.metric.alertname=='{name}')].length()",
                                         "error_handler": 2, "error_handler_params": "0"}]})
    if new_i:
        api("item.create", new_i)
    have_t = {t["description"] for t in api("trigger.get", {"hostids": hid, "output": ["description"]})}
    trig = [{"description": "lab8: Prometheus 응답 없음 (3분)", "expression": f"nodata(/{H}/l8.prom.alerts,180)=1", "priority": 2}]
    trig += [{"description": f"lab8: {desc}", "expression": f"last(/{H}/l8.alert[{name}])>0", "priority": PRIO.get(name, 2)}
             for name, desc in alerts()]
    new_t = [t for t in trig if t["description"] not in have_t]
    if new_t:
        api("trigger.create", new_t)
    print(f"호스트 {H} (id {hid}) · 항목 새로 {len(new_i)} · 트리거 새로 {len(new_t)} / 전체 {len(trig)}")


if __name__ == "__main__":
    main()

"""Zabbix 등록 스크립트 시험 — 실제 Zabbix 없이 가짜 API로 호출 내용을 확인
"""
import os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import register as R

ROOT = R.ROOT
CFG = R.load(os.path.join(HERE, "..", "zabbix.yml"))
PLAN = R.build_plan(CFG, R.load(os.path.join(ROOT, "mfo", "inventory", "devices.yml")),
                    R.load(os.path.join(HERE, "..", "hosts_extra.yml")),
                    R.load(os.path.join(ROOT, "mgmt", "servers", "servers.yml")))
BY = {h["name"]: h for h in PLAN}


class FakeApi:
    """처음엔 아무것도 없는 Zabbix. create 한 것은 기억해서 두 번째 실행 때 update 가 되게"""
    def __init__(self, templates=("ICMP Ping", "Network Generic Device by SNMP", "Linux by Zabbix agent", "Arista by SNMP",
                                         "MFO BGP peers by SNMP", "MFO Nexus 오버레이·준수 (NX-API)", "MFO Arista 오버레이·준수 (eAPI)")):
        self.calls, self.n, self.store = [], 0, {"host": {}, "templates": set(templates)}
    def call(self, m, p):
        self.calls.append((m, p)); self.n += 1
        if m == "template.get":
            return [{"templateid": str(self.n)}] if p["filter"]["name"][0] in self.store["templates"] else []
        if m == "host.get":
            n = p["filter"]["host"][0]
            return [{"hostid": self.store["host"][n], "interfaces": []}] if n in self.store["host"] else []
        if m == "host.create":
            self.store["host"][p["host"]] = str(self.n); return {"hostids": [str(self.n)]}
        if m.endswith(".get"):
            if m == "usergroup.get": return [{"usrgrpid": "7"}]
            if m == "user.get": return [{"userid": "1"}]
            if m == "mediatype.get": return [{"mediatypeid": "1"}]
            return []
        if m == "hostgroup.create": return {"groupids": [str(self.n)]}
        if m == "proxy.create": return {"proxyids": [str(self.n)]}
        return {}


class Plan(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(len(PLAN), 19 + 13 + 3)     # 패브릭(A 12·B 7) + (관리 라우터 3·DCI 2·외부망 8) + 서버 = 35 (11/30 오후)
    def test_proxy_by_zone(self):
        self.assertEqual(BY["A-EVPN-LF-1"]["proxy"], "MGMT-SRV-A")
        self.assertEqual(BY["EXT-B-FW-2"]["proxy"], "MGMT-SRV-B")
        self.assertIsNone(BY["DCI-R1"]["proxy"])      # NOC → 중앙 서버 직접
        self.assertIsNone(BY["MGMT-SRV-CENTRAL"]["proxy"])
    def test_kinds(self):
        self.assertEqual(BY["B-LF-1"]["kind"], "eos")
        self.assertEqual(BY["A-NEW-LF-1"]["kind"], "nxos")
        self.assertEqual(BY["MGMT-SRV-A"]["iface"], "agent")
        self.assertEqual(BY["EXT-B-RT-1"]["groups"], ["Site B (부산)", "외부망"])


class Apply(unittest.TestCase):
    def test_apply_and_rerun(self):
        api = FakeApi()
        made, upd, warn = R.apply(api, CFG, PLAN, "comm", None)
        self.assertEqual((made, upd), (len(PLAN), 0))
        # Nexus·IOS 템플릿이 없는 Zabbix 라도 Generic 으로 대체되어 경고 없음
        self.assertEqual([w for w in warn if "템플릿" in w], [])
        hc = [p for m, p in api.calls if m == "host.create" and p["host"] == "B-LF-1"][0]
        self.assertEqual(hc["interfaces"][0]["details"]["community"], "{$SNMP_COMMUNITY}")
        self.assertEqual(hc["monitored_by"], 1)
        self.assertIn("action.create", [m for m, _ in api.calls])
        self.assertIn("trigger.create", [m for m, _ in api.calls])
        # 두 번째 실행 → 전부 갱신
        made2, upd2, _ = R.apply(api, CFG, PLAN, "comm", None)
        self.assertEqual((made2, upd2), (0, len(PLAN)))

    def test_mail_conditions(self):
        api = FakeApi()
        R.apply(api, CFG, PLAN, "comm", None)
        act = [p for m, p in api.calls if m == "action.create"][0]
        self.assertEqual(act["filter"]["evaltype"], 2)
        self.assertEqual({c["value"] for c in act["filter"]["conditions"]},
                         {"Unavailable by ICMP ping", "Link down", "BGP", "MFO drift", "ASA failover: no standby", "부팅 실패 위험",
                      "Underlay: OSPF", "Underlay: PIM",    # 12/02 언더레이 추가
                  "보호 동작", "배포 뒤 확인"})           # 12/02 보호 기능 동작 · 배포 뒤 상태 감소

    def test_mail_setup(self):
        api = FakeApi()
        _, _, warn = R.apply(api, CFG, PLAN, "comm", None)
        self.assertTrue(any("ZBX_SMTP_PASSWORD" in w for w in warn))      # 암호 없으면 건너뜀
        api = FakeApi()
        R.apply(api, CFG, PLAN, "comm", "app-pw")
        mt = [p for m, p in api.calls if m == "mediatype.update"][0]
        self.assertEqual((mt["smtp_server"], mt["smtp_port"], mt["smtp_security"]), ("smtp.gmail.com", "587", 1))
        u = [p for m, p in api.calls if m == "user.update"][0]
        self.assertEqual(u["medias"][0]["sendto"], ["alert@example.com"])


if __name__ == "__main__":
    unittest.main()

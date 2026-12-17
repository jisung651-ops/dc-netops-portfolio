"""콘솔용 모듈 시험 — 장비 설정 읽기(devconf)·정책 글자 수정(policy_edit) — mfo/run test
설정 예시는 11/30 B-LF-1(Arista)·Nexus 템플릿 출력 모양을 줄여서 씀
"""
import copy
import os
import sys
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
MFO = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(MFO, "lib"))
import policy as P        # noqa: E402
import devconf as D       # noqa: E402
import policy_edit as E   # noqa: E402

TEXT = open(os.path.join(MFO, "tests", "fixtures", "tenants_1202_l3.yml"), encoding="utf-8").read()   # 12/02 평소 정책 사본(L2 확장 줄 꺼짐) — 운영 정책이 바뀌어도 시험은 그대로
POL = yaml.safe_load(TEXT)
INV = P.load_yaml(os.path.join(MFO, "inventory", "devices.yml"))
DEV = {d["name"]: d for d in INV["devices"]}

EOS_LEAF = """vlan 210
   name WEB-SVC
!
vlan 4094
   trunk group MLAGPEER
!
vrf instance MGMT
!
vrf instance TN-WEB
!
interface Vlan210
   vrf TN-WEB
   ip address virtual 10.2.210.1/24
!
interface Vlan4094
   ip address 172.21.2.0/31
!
interface Vxlan1
   vxlan source-interface Loopback1
   vxlan vlan 210 vni 10210
   vxlan vrf TN-WEB vni 50201
!
ip virtual-router mac-address 00:00:22:22:33:33
ip routing vrf TN-WEB
!
router bgp 65002
   vlan 210
      rd auto
      route-target both 65000:10210
      redistribute learned
   vrf TN-WEB
      rd 172.16.2.41:50201
      route-target import evpn 65000:50201
      route-target export evpn 65000:50201
      redistribute connected
   vrf MGMT
"""

NX_BGW = """vlan 1,310,3301
vlan 310
  name INTERLINK-SVC
  vn-segment 10310
vlan 3301
  name TN-INTERLINK-L3VNI
  vn-segment 50301
vrf context TN-INTERLINK
  vni 50301
  rd 172.16.2.61:50301
  address-family ipv4 unicast
    route-target import 65000:50301
    route-target import 65000:50301 evpn
    route-target export 65000:50301
    route-target export 65000:50301 evpn
vrf context management
interface nve1
  member vni 10310
    multisite ingress-replication
  member vni 50301 associate-vrf
evpn
  vni 10310 l2
    rd auto
    route-target import 65000:10310
    route-target export 65000:10310
"""


class Facts(unittest.TestCase):
    def test_eos_leaf(self):
        f = D.facts("eos", EOS_LEAF)
        self.assertEqual(set(f["vrfs"]), {"TN-WEB"})               # MGMT 제외
        self.assertEqual(f["vrfs"]["TN-WEB"]["l3vni"], 50201)
        self.assertEqual(set(f["nets"]), {210})                      # MLAG 피어 VLAN 제외
        n = f["nets"][210]
        self.assertEqual((n["vni"], n["vrf"], n["gw"], n["nve"], n["evpn"]), (10210, "TN-WEB", "10.2.210.1/24", True, True))
        self.assertEqual(f["anycast_mac"], "0000.2222.3333")

    def test_nxos_bgw(self):
        f = D.facts("nxos", NX_BGW)
        self.assertEqual(f["vrfs"]["TN-INTERLINK"]["l3vni"], 50301)
        self.assertIn("import:65000:50301", f["vrfs"]["TN-INTERLINK"]["rt"])
        self.assertEqual(set(f["nets"]), {310})                      # L3 VNI VLAN 3301 은 네트워크 아님
        self.assertTrue(f["nets"][310]["nve"] and f["nets"][310]["evpn"])


class Compare(unittest.TestCase):
    def test_leaf_ok_rd_note_when_rule_differs(self):
        d = copy.deepcopy(DEV["B-LF-1"])
        pol = copy.deepcopy(POL)
        pol["tenants"] = [t for t in pol["tenants"] if t["name"] == "TN-WEB"]
        pol["defaults"]["rd"] = "auto"                                # 규칙이 auto 라면 장비 수동 RD 는 참고 표시
        items = D.compare(D.expected(pol, d, INV), D.facts("eos", EOS_LEAF))
        st = {i["key"]: i["state"] for i in items}
        self.assertEqual(st, {"vrf:TN-WEB": "ok", "net:WEB-SVC": "ok"})
        self.assertIn("RD", next(i for i in items if i["key"] == "vrf:TN-WEB")["note"])

    def test_rd_manual_matches_device(self):
        # 11/30 결정: RD 수동 = <Lo0>:<L3 VNI>, 장비 값(172.16.2.41:50201) 그대로 → 참고 표시 없음
        self.assertEqual(POL["defaults"]["rd"], "manual")
        d = DEV["B-LF-1"]
        self.assertEqual(P.lo0(INV, d), "172.16.2.41")
        e = D.expected(POL, d, INV)
        self.assertEqual(e["vrfs"]["TN-WEB"]["rd"], "172.16.2.41:50201")
        items = D.compare(e, D.facts("eos", EOS_LEAF))
        self.assertIsNone(next(i for i in items if i["key"] == "vrf:TN-WEB").get("note"))
        sys.path.insert(0, os.path.join(MFO, "tools"))
        import render as R
        web = dict(POL, tenants=[t for t in POL["tenants"] if t["name"] == "TN-WEB"])   # 예시 설정에 있는 테넌트만
        v, n = P.placement(web, d)
        cfg = R.env().get_template("eos.j2").render(**R.tenant_ctx(INV, d, POL["defaults"], v, n))
        self.assertIn("   vrf TN-WEB\n      rd 172.16.2.41:50201", cfg)
        self.assertIn("   vlan 210\n      rd auto", cfg)
        self.assertNotIn("rd", "".join(l for _, l in D.missing_lines(cfg, EOS_LEAF)))   # 배포해도 RD 안 바뀜

    def test_rd_manual_nexus_lo0(self):
        # 12/01 Site B 재구축: B-BGW-1 VRF RD = <Lo0>:<L3 VNI> (Arista 와 같은 규칙)
        self.assertEqual(D.expected(POL, DEV["B-BGW-1"], INV)["vrfs"]["TN-INTERLINK"]["rd"], "172.16.2.61:50301")
        items = D.compare(D.expected(POL, DEV["B-BGW-1"], INV), D.facts("nxos", NX_BGW))
        self.assertFalse([i for i in items if i.get("note")])

    def test_missing_and_extra(self):
        items = D.compare(D.expected(POL, DEV["B-BGW-1"]), D.facts("nxos", "vrf context TN-OTHER\n  vni 50299\n"))
        st = {i["key"]: i["state"] for i in items}
        self.assertEqual(st["vrf:TN-INTERLINK"], "missing")
        self.assertEqual(st["net:INTERLINK-SVC"], "missing")         # bgw_l2: true → BGW 에도 L2 VNI (12/02 9000v PIP 피어)
        self.assertEqual(st["vrf:TN-OTHER"], "extra")

    def test_bgw_matches(self):
        """12/02 규칙: BGW 에는 L2 확장 네트워크 + bgw_l2 네트워크 → B-BGW-1 의 VLAN 310 은 정책과 같음 (11:50 지웠다가 통신 끊겨 되돌림)"""
        st = {i["key"]: i["state"] for i in D.compare(D.expected(POL, DEV["B-BGW-1"]), D.facts("nxos", NX_BGW))}
        self.assertEqual(st, {"vrf:TN-INTERLINK": "ok", "net:INTERLINK-SVC": "ok"})

    def test_missing_lines(self):
        want = "router bgp 65002\n   vrf TN-WEB\n      rd auto\n      redistribute connected\n"
        out = D.missing_lines(want, EOS_LEAF)
        self.assertEqual([m for m, _ in out], [" ", " ", "+"])       # 부모 2줄 문맥 + rd auto 만
        self.assertIn("rd auto", out[-1][1])


class Propose(unittest.TestCase):
    def test_gw_and_new_tenant(self):
        extra = EOS_LEAF + "vrf instance TN-NEW\ninterface Vlan250\n   vrf TN-NEW\n   ip address virtual 10.2.50.1/24\n" \
            "interface Vxlan1\n   vxlan vlan 250 vni 10250\n   vxlan vrf TN-NEW vni 50202\nvlan 250\n   name NEW-SVC\n"
        import copy
        pol = copy.deepcopy(POL)                       # 게이트웨이가 아직 빈 정책 기준 (12/01 실제 정책은 가져오기로 채움)
        for t in pol["tenants"]:
            for n in t["networks"]:
                n["gw"] = None
        p = D.propose(pol, INV, {"B-LF-1": D.facts("eos", extra)})
        self.assertEqual([(g["network"], g["gw"]) for g in p["gw"]], [("WEB-SVC", "10.2.210.1/24")])
        t = p["tenants"][0]
        self.assertEqual((t["name"], t["l3vni"], t["l3vni_vlan"]), ("TN-NEW", 50202, 3202))
        self.assertEqual(t["networks"][0]["name"], "NEW-SVC")
        self.assertEqual(t["networks"][0]["sites"], ["B"])


class Edit(unittest.TestCase):
    def test_numbers(self):
        n = E.next_numbers(POL, "AB")
        self.assertEqual((n["l3vni"], n["l3vni_vlan"], n["networks"][0]["vlan"]), (50302, 3302, 320))
        self.assertEqual(n["networks"][0]["gw"], {"A": "10.3.21.1/24", "B": "10.3.22.1/24"})   # A+B 는 사이트별 서브넷 (12/01)
        self.assertEqual(E.next_numbers(POL, "B")["networks"][0]["gw"], "10.2.220.1/24")

    def test_form_overrides(self):
        """번호 직접 입력 — L3 VNI·VLAN·사이트별 게이트웨이 (12/01)"""
        t = E.tenant_from_form(POL, {"name": "tn-x", "scope": "AB", "l3vni": "50309",
                                     "networks": [{"name": "x-svc", "vlan": "390", "gw_A": "10.3.95.1/24"}, {"name": "y-svc"}]})
        self.assertEqual((t["l3vni"], t["l3vni_vlan"]), (50309, 3309))
        self.assertEqual(t["networks"][0]["vlan"], 390)
        self.assertEqual(t["networks"][0]["gw"], {"A": "10.3.95.1/24", "B": "10.3.92.1/24"})
        self.assertEqual(t["networks"][1]["vlan"], 320)
        text = E.add_tenant(TEXT, t, "시험")
        pol = yaml.safe_load(text)
        self.assertEqual(P.validate(pol)[0], [])
        n = [x for x in pol["tenants"] if x["name"] == "TN-X"][0]["networks"][0]
        self.assertEqual(n["gw"], {"A": "10.3.95.1/24", "B": "10.3.92.1/24"})
        self.assertFalse(P.l2_stretched(n))                       # → BGW 에 multisite 줄 없음
        self.assertEqual(E.next_numbers(POL, "B")["networks"][0]["vlan"], 220)

    def test_add_remove_roundtrip(self):
        t = E.tenant_from_form(POL, {"name": "tn-demo", "scope": "AB", "networks": [{"name": "demo-svc"}]})
        text = E.add_tenant(TEXT, t, "시험")
        pol = yaml.safe_load(text)
        self.assertEqual(P.validate(pol)[0], [])
        self.assertEqual(pol["tenants"][-1]["networks"][0]["vni"], 10320)
        self.assertIn("MFO 정책 파일 (tenants.yml)", text)                     # 주석 유지
        self.assertEqual(E.remove_tenant(text, "TN-DEMO"), TEXT)
        with self.assertRaises(ValueError):
            E.add_tenant(text, t)

    def test_set_gw_and_add_network(self):
        text = E.set_gw(TEXT, "WEB-SVC", "10.2.210.1/24")
        text = E.add_network(text, "TN-WEB", {"name": "WEB-DB", "vlan": 220, "vni": 10220, "gw": "10.2.220.1/24", "sites": ["B"]})
        pol = yaml.safe_load(text)
        web = next(t for t in pol["tenants"] if t["name"] == "TN-WEB")
        self.assertEqual([n["gw"] for n in web["networks"]], ["10.2.210.1/24", "10.2.220.1/24"])
        self.assertEqual(P.validate(pol)[0], [])


class PerSiteGw(unittest.TestCase):
    """사이트별 게이트웨이 (12/01): L2 는 사이트 안, 사이트 간은 BGW·DCI L3"""
    def pol(self, gw):
        p = copy.deepcopy(POL)
        for t in p["tenants"]:
            for n in t["networks"]:
                if n["name"] == "INTERLINK-SVC":
                    n["gw"] = gw
        return p

    def test_validate_and_placement(self):
        p = self.pol({"A": "10.3.1.1/24", "B": "10.3.2.1/24"})
        self.assertEqual(P.validate(p)[0], [])
        _, nets = P.placement(p, DEV["B-LF-1"])
        n = [x for x in nets if x["name"] == "INTERLINK-SVC"][0]
        self.assertEqual((n["gw"], n["stretched"]), ("10.3.2.1/24", False))
        _, nets = P.placement(p, DEV["B-BGW-1"])
        n = [x for x in nets if x["name"] == "INTERLINK-SVC"][0]                   # bgw_l2 → BGW 에 L2 VNI 는 있되
        self.assertFalse(n["stretched"])                                           # 사이트 간 확장(multisite 복제)은 아님
        bad = self.pol({"C": "10.3.9.1/24"})
        self.assertTrue(any("sites 에 없음" in e for e in P.validate(bad)[0]))

    def test_bgw_no_multisite_when_l3(self):
        sys.path.insert(0, os.path.join(MFO, "tools"))
        import render as R
        d = DEV["B-BGW-1"]
        for gw, want in (({"A": "10.3.1.1/24", "B": "10.3.2.1/24"}, False), ("10.3.2.1/24", True)):
            p = self.pol(gw)
            v, n = P.placement(p, d)
            cfg = R.env().get_template("nxos.j2").render(**R.tenant_ctx(INV, d, p["defaults"], v, n))
            self.assertEqual("multisite ingress-replication" in cfg, want)

    def test_propose_and_set_gw_per_site(self):
        p = self.pol({"A": "10.3.1.1/24", "B": None})
        f = D.facts("eos", EOS_LEAF)
        got = D.propose(p, INV, {"B-LF-1": f})
        g = [x for x in got["gw"] if x["network"] == "INTERLINK-SVC"]
        if g:                                          # 예시 설정에 VLAN 310 게이트웨이가 있을 때만
            self.assertEqual(g[0]["site"], "B")
        line = "      - { name: INTERLINK-SVC, vlan: 310, vni: 10310, gw: {A: 10.3.1.1/24}, sites: [A, B] }\n"
        out = E.set_gw(line, "INTERLINK-SVC", "10.3.2.1/24", "B")
        self.assertIn("gw: {A: 10.3.1.1/24, B: 10.3.2.1/24}, sites: [A, B]", out)
        self.assertEqual(yaml.safe_load(out)[0]["gw"], {"A": "10.3.1.1/24", "B": "10.3.2.1/24"})


if __name__ == "__main__":
    unittest.main()

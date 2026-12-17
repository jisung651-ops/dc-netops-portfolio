"""Site A (1세대 F&L) 범위 확장 시험 (12/01) — mfo/run test
기준 = 실제 장비 running-config 의 해당 부분 (A-BVTEP-2·A-NEW-LF-1, 12/01 수집)
"""
import copy
import os
import re
import sys
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
MFO = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(MFO, "lib"))
sys.path.insert(0, os.path.join(MFO, "tools"))
import policy as P   # noqa: E402
import devconf as D  # noqa: E402
import render as R   # noqa: E402

POL = P.load_yaml(os.path.join(MFO, "tests", "fixtures", "tenants_1201_gen1.yml"))
INV = P.annotate(P.load_yaml(os.path.join(MFO, "tests", "fixtures", "devices_1201_gen1.yml")))
DEV = {d["name"]: d for d in INV["devices"]}

LEAF = """vlan 1,110,310,3901
vlan 110
  name INTRA-SVC
  vn-segment 10110
vlan 310
  name INTERLINK-SVC
  vn-segment 10310
vlan 3901
  name VPC-BACKUP-UNDERLAY
spanning-tree vlan 110,310,3901 priority 8192
interface port-channel500
  description vPC peer-link to A-NEW-LF-2
  switchport mode trunk
  switchport trunk allowed vlan 110,310,3901
  spanning-tree port type network
  vpc peer-link
interface nve1
  no shutdown
  source-interface loopback1
  member vni 10110
    mcast-group 239.1.1.10
  member vni 10310
    mcast-group 239.1.3.10
"""

BVTEP2 = """vlan 1,110,310,3901-3902
vlan 110
  name INTRA-SVC
  vn-segment 10110
vlan 310
  name INTERLINK-SVC
  vn-segment 10310
vlan 3901
  name VPC-BACKUP-UNDERLAY
vlan 3902
  name BVTEP-VRF-PEER
spanning-tree vlan 110,310,3901-3902 priority 8192
vrf context TN-INTERLINK
  description inter-site L3 VRF (handoff to A-BGW-1/2)
vrf context TN-INTRA
  description Site A local (never leaves Site A)
interface Vlan110
  description INTRA-SVC gateway
  no shutdown
  vrf member TN-INTRA
  no ip redirects
  ip address 10.1.110.3/24
  no ipv6 redirects
  hsrp version 2
  hsrp 110
    preempt
    ip 10.1.110.1
interface Vlan310
  description INTERLINK-SVC gateway
  no shutdown
  vrf member TN-INTERLINK
  no ip redirects
  ip address 10.3.1.3/24
  no ipv6 redirects
  hsrp version 2
  hsrp 310
    preempt
    ip 10.3.1.1
interface port-channel500
  description vPC peer-link to A-BVTEP-1
  switchport mode trunk
  switchport trunk allowed vlan 110,310,3901-3902
  spanning-tree port type network
  vpc peer-link
interface nve1
  no shutdown
  source-interface loopback1
  member vni 10110
    mcast-group 239.1.1.10
  member vni 10310
    mcast-group 239.1.3.10
"""


def render(pol, name, delete_from=None):
    d = DEV[name]
    if delete_from is not None:
        v, n = P.removed(delete_from, pol, d)
        tpl = P.template_name(d, delete=True)
    else:
        v, n = P.placement(pol, d)
        tpl = P.template_name(d)
    return R.env().get_template(tpl).render(**R.tenant_ctx(INV, d, pol["defaults"], v, n, all_networks=P.placement(pol, d)[1]))


def plain(text):
    return "\n".join(l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("!")) + "\n"


def with_demo(pol=POL):
    """A+B 연동 새 테넌트 TN-DEMO (콘솔 양식과 같은 번호 규칙)"""
    import policy_edit as E
    t = E.tenant_from_form(pol, {"name": "tn-demo", "scope": "AB", "networks": [{"name": "demo-svc"}]})
    t.pop("overlay", None)     # 12/02 양식은 A+B 를 2세대 전용(overlay: evpn)으로 만듦 — 이 파일은 F&L 템플릿 시험이라 표시를 뺌
    p = copy.deepcopy(pol)
    p["tenants"].append(t)
    return p


class Placement(unittest.TestCase):
    def test_roles(self):
        self.assertEqual(P.template_name(DEV["A-NEW-LF-1"]), "nxos_fl.j2")
        self.assertEqual(P.template_name(DEV["B-BGW-1"]), "nxos.j2")
        v, n = P.placement(POL, DEV["A-NEW-LF-1"])
        self.assertEqual((v, sorted(x["vlan"] for x in n)), ([], [110, 310]))      # 리프 = L2 만
        self.assertTrue(all(x["gw"] is None for x in n))
        v, n = P.placement(POL, DEV["A-BVTEP-1"])
        self.assertEqual(sorted(t["name"] for t in v), ["TN-INTERLINK", "TN-INTRA"])
        self.assertEqual({x["name"]: x["gw"] for x in n}, {"INTRA-SVC": "10.1.110.1/24", "INTERLINK-SVC": "10.3.1.1/24"})
        v, n = P.placement(POL, DEV["A-BGW-1"])
        self.assertEqual(([t["name"] for t in v], n), (["TN-INTERLINK"], []))       # BGW = 연동 VRF 만, L2 없음
        self.assertEqual(P.mcast_group(310), "239.1.3.10")

    def test_playbook_hosts_cover_tenant_roles(self):
        for pb in ("02_tenants_deploy.yml", "03_tenants_reclaim.yml"):
            text = open(os.path.join(MFO, "ansible", "playbooks", pb), encoding="utf-8").read()
            hosts = re.search(r"hosts: (leaf\S*)", text).group(1).split(":")
            self.assertEqual(set(hosts), set(P.TENANT_ROLES), pb)


class MatchesDevice(unittest.TestCase):
    """지금 정책으로 만든 설정 = 실제 장비 → 바뀔 줄 0, 드리프트 0"""
    def check(self, name, running):
        out = D.missing_lines(plain(render(POL, name)), running)
        self.assertEqual([l for m, l in out if m == "+"], [], name)
        bad = [i for i in D.compare(D.expected(POL, DEV[name], INV), D.facts("nxos", running)) if i["state"] != "ok"]
        self.assertEqual(bad, [], name)

    def test_leaf(self):
        self.check("A-NEW-LF-1", LEAF)

    def test_bvtep(self):
        self.check("A-BVTEP-2", BVTEP2)

    def test_hsrp_vip_is_gateway(self):
        self.assertEqual(D.facts("nxos", BVTEP2)["nets"][310]["gw"], "10.3.1.1/24")

    def test_no_lines_already_present(self):
        out = D.missing_lines("interface Vlan110\n  no shutdown\n  no vlan 999\n", BVTEP2)
        self.assertEqual([l.strip() for m, l in out if m == "+"], ["no vlan 999"])


class NewTenant(unittest.TestCase):
    def test_demo_lines(self):
        pol = with_demo()
        self.assertEqual(P.validate(pol)[0], [])
        leaf = render(pol, "A-NEW-LF-1")
        self.assertIn("member vni 10320\n    mcast-group 239.1.3.20", leaf)
        self.assertIn("switchport trunk allowed vlan 110,310,320,3901", leaf)        # 기존 VLAN 유지 + 새 VLAN
        self.assertNotIn("interface Vlan320", leaf)
        b1 = render(pol, "A-BVTEP-1")
        self.assertIn("ip address 10.3.21.2/24", b1)
        self.assertIn("    priority 110\n    ip 10.3.21.1", b1)
        # 핸드오프: 블록 8 (50302), 태그 3302, BVTEP-1 ↔ A-BGW-1 = .8/.9
        self.assertIn("interface Ethernet1/5.3302\n  description TN-DEMO to A-BGW-1\n  mtu 9000\n  encapsulation dot1q 3302\n"
                      "  vrf member TN-DEMO\n  ip address 172.20.1.9/31", b1)
        self.assertIn("router bgp 65010\n  vrf TN-DEMO", b1)
        self.assertIn("ip prefix-list PL-TN-DEMO-TO-BGW seq 10 permit 10.3.21.0/24", b1)
        self.assertIn("ip prefix-list PL-TN-DEMO-FROM-BGW seq 10 permit 10.3.22.0/24", b1)
        self.assertNotIn("vrf TN-INTERLINK\n    router-id", b1)                     # manual 핸드오프는 안 만듦
        g2 = render(pol, "A-BGW-2")
        self.assertIn("interface Ethernet1/2.3302", g2)
        self.assertIn("ip address 172.20.1.14/31", g2)                               # BGW-2 ↔ BVTEP-2 = base 6 → .14
        self.assertIn("neighbor 172.20.1.15\n      remote-as 65010", g2)
        self.assertIn("      advertise l2vpn evpn", g2)
        self.assertNotIn("vlan 320", g2)                                             # BGW 에 L2 없음
        bb = render(pol, "B-BGW-1")
        self.assertNotIn("multisite ingress-replication", bb)
        self.assertIn("vrf TN-DEMO\n    address-family ipv4 unicast\n      advertise l2vpn evpn", bb)

    def test_existing_lines_unchanged(self):
        """새 테넌트를 넣어도 기존 장비에서 바뀌는 줄 = 새 VLAN 이 들어간 피어링크·STP 목록 2줄 + 새 테넌트 줄 뿐"""
        pol = with_demo()
        out = D.missing_lines(plain(render(pol, "A-BVTEP-2")), BVTEP2)
        changed_existing = [l.strip() for m, l in out if m == "+" and "320" not in l and "3302" not in l
                            and "TN-DEMO" not in l and "10.3.2" not in l and "172.20.1." not in l]
        self.assertTrue(all(not l.startswith(("vlan 110", "vlan 310", "hsrp 110", "hsrp 310")) for l in changed_existing), changed_existing)

    def test_delete(self):
        pol = with_demo()
        d = render(POL, "A-BVTEP-1", delete_from=pol)
        for line in ("no vrf TN-DEMO", "no interface Ethernet1/5.3302", "no route-map RM-TN-DEMO-TO-BGW",
                     "  no member vni 10320", "no interface Vlan320", "no vlan 320", "no vrf context TN-DEMO"):
            self.assertIn(line, d)
        g = render(POL, "A-BGW-1", delete_from=pol)
        self.assertIn("  no member vni 50302 associate-vrf", g)
        self.assertIn("no vlan 3302", g)


class Gen1Services1203(unittest.TestCase):
    """12/03: 1세대 TN-INTRA → NTP-SVC(VLAN 110 이름만 변경) · SYSLOG-SVC(VLAN 120 신규)"""
    POL = P.load_yaml(os.path.join(MFO, "policy", "tenants.yml"))
    INV = P.annotate(P.load_yaml(os.path.join(MFO, "inventory", "devices.yml")))

    def dev(self, name):
        return next(d for d in self.INV["devices"] if d["name"] == name)

    def test_rename_is_not_reclaim(self):
        """이름만 바꾼 VLAN 110 은 회수(no vlan 110) 대상이 아님 — 회수는 VLAN 번호로 비교"""
        old = copy.deepcopy(self.POL)
        old["tenants"] = [t for t in old["tenants"] if t["name"] not in ("NTP-SVC", "SYSLOG-SVC")]
        old["tenants"].insert(0, {"name": "TN-INTRA", "overlay": "flood-learn", "l3_multisite": False, "external": False,
                                  "networks": [{"name": "INTRA-SVC", "vlan": 110, "vni": 10110, "gw": None, "sites": ["A"]}]})
        for n in ("A-OLD-LF-1", "A-NEW-LF-2"):
            v, nets = P.removed(old, self.POL, self.dev(n))
            self.assertEqual((v, nets), ([], []), n)
            v, nets = P.removed(self.POL, old, self.dev(n))      # 거꾸로(원복)면 120 만 회수
            self.assertEqual([x["vlan"] for x in nets], [120], n)

    def test_leaf_lines_match_builder(self):
        """구축 담당이 준 줄과 같음 (Eth1/3-4 는 port-channel500 멤버라 따라감)"""
        d = self.dev("A-OLD-LF-1")
        v, n = P.placement(self.POL, d)
        g = plain(R.env().get_template(P.template_name(d)).render(**R.tenant_ctx(self.INV, d, self.POL["defaults"], v, n, all_networks=n)))
        for l in ["vlan 110\n  name NTP-SVC\n  vn-segment 10110", "vlan 120\n  name SYSLOG-SVC\n  vn-segment 10120",
                  "spanning-tree vlan 110,120,3901 priority 8192", "interface port-channel500\n  switchport trunk allowed vlan 110,120,3901",
                  "  member vni 10120\n    mcast-group 239.1.1.20"]:
            self.assertIn(l, g)
        self.assertNotIn("vrf", g)
        for e in ("A-EVPN-LF-1", "A-BGW-1", "B-LF-1"):                # 2세대 · B 에는 안 들어감
            self.assertFalse([x for x in P.placement(self.POL, self.dev(e))[1] if x["vlan"] in (110, 120)], e)


    def test_console_a1_one_name(self):
        """콘솔 A 1세대: 테넌트 이름 = 네트워크 이름, 한 줄만 (네트워크 칸에 다른 이름 · 여러 줄을 넣어도 무시)"""
        import policy_edit as E
        t = E.tenant_from_form(self.POL, {"name": "dns-svc", "scope": "A1",
                                          "networks": [{"name": "OTHER", "vlan": "130"}, {"name": "X2"}]})
        self.assertEqual(t["name"], "DNS-SVC")
        self.assertEqual([(n["name"], n["vlan"], n["vni"], n["gw"]) for n in t["networks"]], [("DNS-SVC", 130, 10130, None)])
        self.assertEqual((t["overlay"], t["l3vni"]), ("flood-learn", None))
        t = E.tenant_from_form(self.POL, {"name": "dns-svc", "scope": "A1", "networks": [{"name": ""}]})
        self.assertEqual(t["networks"][0]["vlan"], 140)      # 비우면 1xx 다음 빈 번호 (110 · 120 · 130(TN-DEV, 12/07) 사용 중)


if __name__ == "__main__":
    unittest.main()

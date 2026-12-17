"""MFO 정책 검사·배치·설정 생성 시험 — mfo/run test
테넌트 3개 (Site A 로컬 TN-INTRA, Site B 로컬 TN-WEB, A+B 확장 TN-INTERLINK), 2차 토폴로지 장비 22대 기준
"""
import copy
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MFO = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(MFO, "lib"))
sys.path.insert(0, os.path.join(MFO, "tools"))
import policy as P  # noqa: E402
import render as R  # noqa: E402

BASE = P.load_yaml(os.path.join(MFO, "tests", "fixtures", "tenants_1201_gen1.yml"))
INV = P.load_yaml(os.path.join(MFO, "tests", "fixtures", "devices_1201_gen1.yml"))
DEV = {d["name"]: d for d in INV["devices"]}

# 게이트웨이를 채운 시험용 정책 (실제 값은 구축 후 장비에서 읽어 옴)
GW = {"INTRA-SVC": "10.1.110.1/24", "WEB-SVC": "10.2.210.1/24", "INTERLINK-SVC": "10.3.10.1/24"}

# MFO 시연용으로 나중에 추가할 테넌트 예시
DEMO = {"name": "TN-DEMO", "description": "MFO 추가 시연", "l3vni": 50302, "l3vni_vlan": 3302,
        "l3_multisite": True, "external": False,
        "networks": [{"name": "DEMO-SVC", "vlan": 320, "vni": 10320, "gw": "10.3.20.1/24", "sites": ["A", "B"]}]}


def filled():
    p = copy.deepcopy(BASE)
    for t in p["tenants"]:
        for n in t["networks"]:
            n["gw"] = GW[n["name"]]
    return p


def net(p, name):
    return next(n for t in p["tenants"] for n in t["networks"] if n["name"] == name)


def tenant(p, name):
    return next(t for t in p["tenants"] if t["name"] == name)


def names(p, dev):
    v, n = P.placement(p, DEV[dev])
    return {t["name"] for t in v}, {x["name"] for x in n}


def render(p, dev, old=None):
    d = DEV[dev]
    if old is None:
        v, n = P.placement(p, d)
        tpl = d["platform"] + ".j2"
    else:
        v, n = P.removed(old, p, d)
        tpl = d["platform"] + "_delete.j2"
    return R.env().get_template(tpl).render(**R.tenant_ctx(INV, d, p["defaults"], v, n))


class Validate(unittest.TestCase):
    def errs(self, p):
        return P.validate(p)[0]

    def test_current_file_passes(self):
        e, w = P.validate(BASE)
        self.assertEqual(e, [])
        self.assertTrue(all("gw 비어 있음" in x or "게이트웨이 비어 있음" in x for x in w))  # 경고가 있다면 게이트웨이 빈 것뿐 (12/01 가져오기로 모두 채움)

    def test_filled_has_no_warnings(self):
        self.assertEqual(P.validate(filled()), ([], []))

    def test_vni_rule(self):
        p = filled(); net(p, "INTRA-SVC")["vni"] = 10111
        self.assertTrue(any("10000 + VLAN" in e for e in self.errs(p)))

    def test_l3vlan_rule(self):
        p = filled(); tenant(p, "TN-WEB")["l3vni_vlan"] = 3299
        self.assertTrue(any("3000 + L3 VNI" in e for e in self.errs(p)))

    def test_duplicate_vlan(self):
        p = filled(); n = net(p, "INTERLINK-SVC"); n["vlan"], n["vni"] = 210, 10210
        self.assertTrue(any("중복" in e for e in self.errs(p)))

    def test_duplicate_l3vni(self):
        p = filled(); t = tenant(p, "TN-INTERLINK"); t["l3vni"], t["l3vni_vlan"] = 50201, 3201
        self.assertTrue(any("l3vni 50201" in e for e in self.errs(p)))

    def test_unknown_site(self):
        p = filled(); net(p, "WEB-SVC")["sites"] = ["C"]
        self.assertTrue(any("정의되지 않은 사이트" in e for e in self.errs(p)))

    def test_vlan_in_l3_range(self):
        p = filled(); n = net(p, "WEB-SVC"); n["vlan"], n["vni"] = 3101, 13101
        self.assertTrue(any("2~2999" in e for e in self.errs(p)))

    def test_bad_gw(self):
        for bad in ("10.2.210.0/24", "10.2.210.1/32", "abc"):
            p = filled(); net(p, "WEB-SVC")["gw"] = bad
            self.assertTrue(any("gw 형식" in e for e in self.errs(p)), bad)

    def test_subnet_overlap_same_tenant(self):
        p = filled()
        tenant(p, "TN-WEB")["networks"].append(
            {"name": "WEB-BAK", "vlan": 211, "vni": 10211, "gw": "10.2.210.129/25", "sites": ["B"]})
        self.assertTrue(any("서브넷 겹침" in e for e in self.errs(p)))

    def test_bad_mac(self):
        p = filled(); p["defaults"]["anycast_gw_mac"] = "00:00:22:22:33:33"
        self.assertTrue(any("anycast_gw_mac" in e for e in self.errs(p)))

    def test_bad_external(self):
        p = filled(); tenant(p, "TN-WEB")["external"] = "yes"
        self.assertTrue(any("external" in e for e in self.errs(p)))

    def test_acl_unknown_network(self):
        p = filled()
        p["acls"] = [{"name": "ACL-X", "tenant": "TN-INTRA", "apply_to": "WEB-SVC", "direction": "out",
                      "rules": [{"action": "permit"}]}]
        self.assertTrue(any("apply_to" in e for e in self.errs(p)))

    def test_stretch_without_multisite_warns(self):
        p = filled(); tenant(p, "TN-INTERLINK")["l3_multisite"] = False
        self.assertTrue(any("Type-5" in w for w in P.validate(p)[1]))


class Placement(unittest.TestCase):
    def test_local_tenants_only_on_their_site(self):
        _, a = names(filled(), "A-NEW-LF-1")
        _, b = names(filled(), "B-LF-1")
        self.assertEqual(a, {"INTRA-SVC", "INTERLINK-SVC"})
        self.assertEqual(b, {"WEB-SVC", "INTERLINK-SVC"})

    def test_old_and_new_fabric_leaves_same(self):
        self.assertEqual(names(filled(), "A-OLD-LF-1"), names(filled(), "A-NEW-LF-2"))

    def test_bgw_only_stretched(self):
        for bgw in ("A-BGW-1", "B-BGW-1"):
            self.assertEqual(names(filled(), bgw), ({"TN-INTERLINK"}, {"INTERLINK-SVC"}))

    def test_border_gets_external_vrf_only(self):
        # 축소 토폴로지(11/30): 보더 리프는 Site B(Arista)만
        self.assertEqual(names(filled(), "B-BL-1"), ({"TN-WEB"}, set()))
        self.assertEqual(names(filled(), "B-BL-2"), ({"TN-WEB"}, set()))
        self.assertFalse([d for d in DEV.values() if d["site"] == "A" and d["role"] == "border"])

    def test_stretch_external_later(self):
        """확장 테넌트도 외부 접속이 필요해지면 external 만 true 로"""
        p = filled(); tenant(p, "TN-INTERLINK")["external"] = True
        self.assertEqual(names(p, "B-BL-1")[0], {"TN-WEB", "TN-INTERLINK"})

    def test_spine_nothing(self):
        for sp in ("A-SSP-1", "A-OLD-SP-1", "B-SP-2"):
            self.assertEqual(P.placement(filled(), DEV[sp]), ([], []))


class Render(unittest.TestCase):
    def test_nxos_leaf(self):
        c = render(filled(), "A-NEW-LF-1")
        self.assertIn("fabric forwarding anycast-gateway-mac 0000.2222.3333", c)
        self.assertIn("ip address 10.1.110.1/24\n  fabric forwarding mode anycast-gateway", c)
        self.assertIn("member vni 50101 associate-vrf", c)
        self.assertIn("route-target import 65000:50101 evpn\n    route-target export 65000:50101", c)
        self.assertIn("redistribute direct route-map RM-CONNECTED", c)
        self.assertNotIn("multisite ingress-replication", c)
        self.assertIn("router bgp 65001", c)

    def test_nxos_bgw_no_gateway(self):
        c = render(filled(), "A-BGW-1")
        self.assertIn("member vni 10310\n    multisite ingress-replication", c)
        self.assertIn("member vni 50301 associate-vrf", c)
        self.assertNotIn("ip address", c)
        self.assertNotIn("anycast-gateway", c)
        self.assertNotIn("50101", c)  # 로컬 테넌트는 BGW에 없음

    def test_nxos_border_vrf_only(self):
        # 축소 토폴로지에는 Nexus 보더가 없음 → 템플릿 검증용 가상 장비 (Site B 자리, Nexus)
        DEV["T-NX-BL"] = {"name": "T-NX-BL", "site": "B", "role": "border", "platform": "nxos", "mgmt_ip": "10.255.2.59"}
        try:
            c = render(filled(), "T-NX-BL")
        finally:
            DEV.pop("T-NX-BL")
        self.assertIn("vrf context TN-WEB", c)
        self.assertIn("member vni 50201 associate-vrf", c)
        self.assertIn("redistribute direct route-map RM-CONNECTED", c)
        for bad in ("anycast-gateway", "vlan 110\n", "ingress-replication", "\nevpn\n", "TN-INTERLINK"):
            self.assertNotIn(bad, c)

    def test_eos_leaf(self):
        c = render(filled(), "B-LF-1")
        self.assertIn("ip virtual-router mac-address 00:00:22:22:33:33", c)
        self.assertIn("ip address virtual 10.2.210.1/24", c)
        self.assertIn("vxlan vrf TN-WEB vni 50201", c)
        self.assertIn("vxlan vlan 310 vni 10310", c)
        self.assertIn("route-target import evpn 65000:50201", c)
        self.assertNotIn("vlan 3201", c)  # Arista는 L3 VNI용 VLAN 없음
        self.assertIn("router bgp 65002", c)

    def test_eos_border_vrf_only(self):
        c = render(filled(), "B-BL-1")
        self.assertIn("vxlan vrf TN-WEB vni 50201", c)
        self.assertNotIn("redistribute connected", c)   # 보더는 외부 경로를 eBGP 로 받음 → 연결 경로 재분배 안 함 (12/01 Site B 구축 값)
        for bad in ("virtual-router", "ip address virtual", "vxlan vlan", "TN-INTERLINK"):
            self.assertNotIn(bad, c)

    def test_gw_null_means_no_svi(self):
        base = copy.deepcopy(BASE)
        for t in base["tenants"]:
            for n in t["networks"]:
                n["gw"] = None
        c = render(base, "A-NEW-LF-1")
        self.assertNotIn("interface Vlan110", c)
        self.assertIn("vlan 110\n  name INTRA-SVC\n  vn-segment 10110", c)

    def test_no_non_ascii_in_device_lines(self):
        for dev in DEV:
            for line in render(filled(), dev).splitlines():
                if not line.startswith("!"):
                    self.assertTrue(line.isascii(), f"{dev}: {line}")


class MfoAddTenant(unittest.TestCase):
    """시연: 구축 담당이 만든 3개는 그대로 두고, MFO가 테넌트 1개를 추가"""

    def with_demo(self):
        p = filled(); p["tenants"].append(copy.deepcopy(DEMO))
        return p

    def test_demo_policy_valid(self):
        self.assertEqual(P.validate(self.with_demo()), ([], []))

    def test_adding_removes_nothing(self):
        for d in DEV.values():
            self.assertEqual(P.removed(filled(), self.with_demo(), d), ([], []), d["name"])

    def test_demo_goes_to_both_sites_and_vendors(self):
        p = self.with_demo()
        self.assertIn("vrf context TN-DEMO", render(p, "A-OLD-LF-1"))     # Nexus
        self.assertIn("vxlan vrf TN-DEMO vni 50302", render(p, "B-LF-2"))  # Arista
        self.assertIn("member vni 10320\n    multisite ingress-replication", render(p, "B-BGW-1"))
        self.assertNotIn("TN-DEMO", render(p, "B-BL-2"))                  # external 아님

    def test_removing_demo_reclaims_only_demo(self):
        p_before, p_after = self.with_demo(), filled()
        leaf = render(p_after, "A-NEW-LF-2", old=p_before)
        for s in ("no member vni 10320", "no member vni 50302 associate-vrf", "no vni 10320 l2",
                  "no interface Vlan320", "no vlan 320", "no vrf TN-DEMO", "no vrf context TN-DEMO"):
            self.assertIn(s, leaf)
        for keep in ("TN-INTRA", "TN-INTERLINK", "10110", "10310"):
            self.assertNotIn(keep, leaf)
        self.assertLess(leaf.index("no member vni 10320"), leaf.index("no vlan 320"))  # 참조 먼저 삭제
        eos = render(p_after, "B-LF-1", old=p_before)
        self.assertIn("no vxlan vrf TN-DEMO vni 50302", eos)
        self.assertIn("no vrf instance TN-DEMO", eos)


class Inventory(unittest.TestCase):
    def test_current_inventory_ok(self):
        self.assertEqual(P.validate_inventory(INV), [])

    def test_topology_counts(self):
        roles = [(d["site"], d["role"], d["platform"]) for d in INV["devices"]]
        self.assertEqual(sum(1 for s, *_ in roles if s == "A"), 12)          # PNET 실습 노드 기준 (11/30 오후)
        self.assertEqual(sum(1 for s, *_ in roles if s == "B"), 8)          # 7대 + ZTP 증설 후보 B-LF-3 (12/01)
        self.assertEqual([d["name"] for d in INV["devices"] if d.get("ztp") == "pending"], ["B-LF-3"])
        self.assertTrue(all(p == "nxos" for s, _, p in roles if s == "A"))  # Site A 전부 Nexus
        self.assertTrue(all(p == "eos" for s, r, p in roles if s == "B" and r in ("leaf", "border")))

    def test_bad_inventory(self):
        inv = copy.deepcopy(INV)
        inv["devices"][1]["mgmt_ip"] = inv["devices"][0]["mgmt_ip"]           # 관리 IP 중복
        inv["devices"][2]["mgmt_ip"] = "10.255.2.99"                          # Site A 장비에 B 존 주소
        inv["devices"][3]["mgmt_ip"] = "10.255.1.10"                          # 사이트 서버 주소
        e = " / ".join(P.validate_inventory(inv))
        for s in ("중복", "존 10.255.1.0/24 밖", "사이트 서버"):
            self.assertIn(s, e)


def render_mgmt(dev, pw="pw", comm="comm"):
    d = DEV[dev]
    return R.env().get_template(f"mgmt_{d['platform']}.j2").render(
        device=d, m=P.mgmt_context(INV, d, pw, comm))


class Mgmt(unittest.TestCase):
    def test_context_by_site(self):
        a = P.mgmt_context(INV, DEV["A-OLD-LF-1"], "p", "c")
        b = P.mgmt_context(INV, DEV["B-LF-1"], "p", "c")
        self.assertEqual((a["site_server"], a["ntp"]), ("10.255.1.10", "10.255.1.1"))
        self.assertEqual((b["site_server"], b["ntp"]), ("10.255.2.10", "10.255.2.1"))
        self.assertEqual(a["central"], "10.255.0.10")

    def test_nxos_mgmt(self):
        c = render_mgmt("A-SSP-1")
        for s in ("feature nxapi", "nxapi use-vrf management",
                  "username mfo password pw role network-admin",
                  "username zabbix password pw role network-operator",
                  "10 permit udp 10.255.1.10/32 any eq snmp", "20 permit udp 10.255.0.10/32 any eq snmp",
                  "snmp-server host 10.255.1.10 traps version 2c comm",
                  "logging server 10.255.1.10 6 use-vrf management",
                  "logging server 10.255.0.10 6 use-vrf management",
                  "ntp server 10.255.1.1 use-vrf management"):
            self.assertIn(s, c)

    def test_eos_mgmt(self):
        c = render_mgmt("B-BL-1")
        for s in ("username mfo privilege 15 role network-admin secret pw",
                  "username zabbix privilege 1 role network-operator secret pw",
                  "management api http-commands\n   no shutdown\n   vrf MGMT\n      no shutdown",
                  "10 permit host 10.255.2.10", "snmp-server community comm ro ACL-SNMP",
                  "snmp-server host 10.255.2.10 vrf MGMT version 2c comm",
                  "logging vrf MGMT host 10.255.0.10", "ntp server vrf MGMT 10.255.2.1"):
            self.assertIn(s, c)

    def test_never_touches_access_path(self):
        """접속 경로(관리 인터페이스·기본 경로·admin·SSH)는 Day-0 영역 — 템플릿에 있으면 안 됨"""
        for dev in DEV:
            c = render_mgmt(dev).lower()
            for bad in ("interface management1", "ip route", "username admin",
                        "vrf context management", "vrf instance mgmt", "hostname"):
                self.assertNotIn(bad, c, dev)
            # mgmt0 은 API(443) 접근 ACL 한 줄만 (12/03) — 주소 · VRF · shutdown 은 Day-0 영역
            m = re.search(r"^interface mgmt0\n((?:  .*\n)*)", c, re.M)
            if m:
                self.assertEqual(m.group(1).strip(), "ip access-group acl-mgmt-api in", dev)
            # SSH 는 접근 ACL 한 줄만 (12/01) — 켜기·끄기·VRF 는 Day-0 영역
            m = re.search(r"^management ssh\n((?:   .*\n)*)", c, re.M)
            if m:
                self.assertEqual(m.group(1).strip(), "ip access-group acl-mgmt-ssh vrf mgmt in", dev)

    def test_ssh_acl_never_locks_out_mfo(self):
        """SSH 접근 ACL 에 사이트 서버(MFO·ZTP 확인)와 중앙 서버가 꼭 들어 있어야 함 (12/01)"""
        for dev, srv in (("B-LF-1", "10.255.2.10"), ("B-SP-1", "10.255.2.10"), ("A-SSP-1", "10.255.1.10")):
            c = render_mgmt(dev)
            self.assertIn("ACL-MGMT-SSH", c)
            for ip in (srv, "10.255.0.10"):
                self.assertTrue(f"permit host {ip}" in c or f"permit tcp {ip}/32 any eq 22" in c, (dev, ip))
        self.assertIn("line vty\n  access-class ACL-MGMT-SSH in", render_mgmt("B-SP-1"))

    def test_api_acl_site_and_central_only(self):
        """NX-API · eAPI(443) 도 사이트 서버 · 중앙 서버만 (12/03)"""
        n = render_mgmt("B-SP-1")
        self.assertIn("ip access-list ACL-MGMT-API\n  10 permit tcp 10.255.2.10/32 any eq 443\n  20 permit tcp 10.255.0.10/32 any eq 443\n  30 deny tcp any any eq 443\n  100 permit ip any any", n)
        self.assertIn("interface mgmt0\n  ip access-group ACL-MGMT-API in", n)
        self.assertNotIn("ip address", n)          # mgmt0 주소는 Day-0 몫 — 건드리지 않음
        e = render_mgmt("B-LF-1")
        self.assertIn("ip access-list ACL-MGMT-API\n   10 permit tcp host 10.255.2.10 any eq https\n   20 permit tcp host 10.255.0.10 any eq https\n   30 deny tcp any any eq https\n   100 permit ip any any", e)
        self.assertIn("system control-plane\n   ip access-group ACL-MGMT-API vrf MGMT in", e)

    def test_same_settings_both_sites_except_addresses(self):
        a = render_mgmt("A-SSP-1").replace("10.255.1.", "X.").replace("A-SSP-1 (Site A", "D (Site")
        b = render_mgmt("B-SP-1").replace("10.255.2.", "X.").replace("B-SP-1 (Site B", "D (Site")
        self.assertEqual(a, b)

    def test_every_device_gets_mgmt(self):
        for dev in DEV:
            self.assertIn("ACL-SNMP", render_mgmt(dev))


if __name__ == "__main__":
    unittest.main()


class AnsibleInventory(unittest.TestCase):
    def test_groups(self):
        import gen_inventory as G
        ch = G.build(INV)["all"]["children"]
        self.assertEqual(set(ch), {"nxos", "eos", "site_a", "site_b", "spine", "leaf", "border", "bgw", "vtep", "ztp_b"})
        self.assertEqual(set(ch["eos"]["hosts"]), {"B-LF-1", "B-LF-2", "B-BL-1", "B-BL-2", "B-LF-3"})
        self.assertEqual(set(ch["ztp_b"]["hosts"]), {"B-LF-3"})            # ZTP 후보는 사이트 그룹에 안 들어감
        self.assertNotIn("B-LF-3", ch["site_b"]["hosts"])
        self.assertEqual(ch["nxos"]["hosts"]["A-BVTEP-1"]["ansible_host"], "10.255.1.53")
        self.assertEqual(len(ch["site_a"]["hosts"]) + len(ch["site_b"]["hosts"]), 19)
        # 테넌트 배포 대상(leaf·border·bgw·vtep) = render 가 파일을 만드는 장비 = 플레이북 hosts
        targets = set(ch["leaf"]["hosts"]) | set(ch["border"]["hosts"]) | set(ch["bgw"]["hosts"]) | set(ch["vtep"]["hosts"])   # 12/01 vtep 포함
        self.assertEqual(targets, {d["name"] for d in INV["devices"] if d["role"] in P.TENANT_ROLES})

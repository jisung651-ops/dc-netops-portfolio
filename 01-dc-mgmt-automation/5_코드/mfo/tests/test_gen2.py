"""Site A 2세대 패브릭 공존 시험 (12/01 밤) — mfo/run test
실제 inventory/devices.yml · 정책 사본 tests/fixtures/tenants_1202_l3.yml 기준 (12/01 밤 전환 후, 12/02 사본으로 고정)
결정: Site A 1세대 F&L = 인트라(TN-INTRA), 2세대 EVPN + Site B = 퍼블릭 DC, 1·2세대 사이 통신 없음
"""
import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MFO = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(MFO, "lib"))
sys.path.insert(0, os.path.join(MFO, "tools"))
import policy as P   # noqa: E402
import devconf as D  # noqa: E402
import render as R   # noqa: E402

POL = P.load_yaml(os.path.join(MFO, "tests", "fixtures", "tenants_1202_l3.yml"))   # 12/02 평소 정책 사본(L2 확장 줄 꺼짐)
INV = P.annotate(P.load_yaml(os.path.join(MFO, "inventory", "devices.yml")))
DEV = {d["name"]: d for d in INV["devices"]}


def names(items):
    return sorted(x["name"] for x in items)


def render(name):
    d = DEV[name]
    v, n = P.placement(POL, d)
    ctx = R.tenant_ctx(INV, d, POL["defaults"], v, n, all_networks=n)
    return R.env().get_template(P.template_name(d)).render(**ctx)


class Drafts(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(P.validate(POL)[0], [])
        self.assertEqual(P.validate_inventory(INV), [])

    def test_overlay_per_device(self):
        """장비에 적은 overlay 가 사이트 기본값보다 우선"""
        self.assertEqual(DEV["A-EVPN-LF-1"]["overlay"], "evpn")
        self.assertEqual(DEV["A-BGW-1"]["overlay"], "evpn")
        self.assertEqual(DEV["A-OLD-LF-1"]["overlay"], "flood-learn")
        self.assertEqual(P.template_name(DEV["A-EVPN-LF-1"]), "nxos.j2")
        self.assertEqual(P.template_name(DEV["A-NEW-LF-1"]), "nxos_fl.j2")

    def test_bad_overlay(self):
        inv = copy.deepcopy(INV)
        inv["devices"][0]["overlay"] = "vxlan"
        self.assertTrue(any("overlay" in e for e in P.validate_inventory(inv)))
        pol = copy.deepcopy(POL)
        pol["tenants"][0]["overlay"] = "fl"
        self.assertTrue(any("overlay" in e for e in P.validate(pol)[0]))


class Separation(unittest.TestCase):
    """같은 Site A 라도 1세대는 인트라만, 2세대는 퍼블릭만"""

    def test_gen1_leaf_intra_only(self):
        v, n = P.placement(POL, DEV["A-OLD-LF-1"])
        self.assertEqual(names(n), ["INTRA-SVC"])
        self.assertNotIn("vlan 310", render("A-OLD-LF-1"))

    def test_gen2_leaf_public_only(self):
        v, n = P.placement(POL, DEV["A-EVPN-LF-1"])
        self.assertEqual(names(v), ["TN-INTERLINK"])
        self.assertEqual(names(n), ["INTERLINK-SVC"])
        self.assertEqual(n[0]["gw"], "10.3.1.1/24")
        cfg = render("A-EVPN-LF-1")
        self.assertIn("fabric forwarding mode anycast-gateway", cfg)
        self.assertNotIn("vlan 110", cfg)
        self.assertIn("rd 172.16.1.41:50301", cfg)
        self.assertIn("  member vni 10310\n    suppress-arp\n    ingress-replication protocol bgp\n", cfg)   # 12/03 ARP 억제

    def test_gen2_bgw_multisite_l3(self):
        v, n = P.placement(POL, DEV["A-BGW-1"])
        self.assertEqual(names(v), ["TN-INTERLINK"])
        cfg = render("A-BGW-1")
        self.assertIn("advertise l2vpn evpn", cfg)
        self.assertIn("member vni 50301 associate-vrf", cfg)
        self.assertNotIn("multisite ingress-replication", cfg)   # 사이트별 서브넷 = L2 안 늘림
        self.assertNotIn("anycast-gateway", cfg)                 # BGW 에는 게이트웨이 없음
        self.assertIn("router bgp 65001", cfg)

    def test_bgw_l2_keeps_vni_without_multisite(self):
        """12/02: bgw_l2 네트워크는 BGW 에 L2 VNI 만 (사이트 간 복제 없음) — 실제 두 BGW 설정과 같은 줄"""
        for b in ("A-BGW-1", "B-BGW-1"):
            v, n = P.placement(POL, DEV[b])
            self.assertEqual([x["vlan"] for x in n], [310], b)
            cfg = render(b)
            for line in ("vlan 310", "  vn-segment 10310", "  member vni 10310", "    ingress-replication protocol bgp",
                         "  vni 10310 l2", "    route-target import 65000:10310"):
                self.assertIn(line + "\n", cfg, (b, line))
            self.assertNotIn("multisite ingress-replication", cfg)
            self.assertNotIn("interface Vlan310", cfg)
            self.assertNotIn("suppress-arp", cfg)                    # BGW 에는 ARP 억제 안 넣음
        pol = copy.deepcopy(POL)
        for t in pol["tenants"]:
            for x in t.get("networks") or []:
                x.pop("bgw_l2", None)
        self.assertEqual(P.placement(pol, DEV["A-BGW-1"])[1], [])    # 표시가 없으면 전처럼 L2 없음
        bad = copy.deepcopy(POL)
        bad["tenants"][-1]["networks"][0]["bgw_l2"] = "yes"
        self.assertTrue(any("bgw_l2" in e for e in P.validate(bad)[0]))

    def test_form_ab_is_gen2_only(self):
        """12/02 콘솔 새 테넌트 양식: A+B 연동은 overlay: evpn → 1세대 F&L 리프에 안 들어감, 정책 글에 overlay·bgw_l2 줄이 남음"""
        import policy_edit as E
        t = E.tenant_from_form(POL, {"name": "tn-demo", "scope": "AB", "networks": [{"name": "demo-svc"}]})
        self.assertEqual(t["overlay"], "evpn")
        pol = copy.deepcopy(POL)
        pol["tenants"].append(t)
        self.assertEqual(P.validate(pol)[0], [])
        self.assertNotIn("TN-DEMO", [x["tenant"] for x in P.placement(pol, DEV["A-NEW-LF-1"])[1]])
        self.assertIn("TN-DEMO", [x["tenant"] for x in P.placement(pol, DEV["A-EVPN-LF-1"])[1]])
        self.assertIn("    overlay: evpn", E.tenant_block(t))
        self.assertTrue(E.net_line(dict(t["networks"][0], bgw_l2=True)).endswith("bgw_l2: true }"))
        with self.assertRaises(ValueError):               # 12/03: 'A'(1·2세대 모두) 범위는 없앰 → A1 / A2
            E.tenant_from_form(POL, {"name": "tn-a", "scope": "A", "networks": [{"name": "a-svc"}]})

    def test_form_a1_a2_split(self):
        """12/03 콘솔 범위: A 1세대 로컬(L2 전용, 1세대 리프만) / A 2세대 로컬(2세대 리프만) — 서로 섞이지 않음, 번호 안 겹침"""
        import policy_edit as E
        pol = copy.deepcopy(POL)
        t1 = E.tenant_from_form(pol, {"name": "tn-a1", "scope": "A1", "external": True, "networks": [{"name": "a1-svc", "gw": "10.9.9.1/24"}]})
        self.assertEqual((t1["overlay"], t1["networks"][0]["gw"], t1["external"], t1["l3_multisite"]), ("flood-learn", None, False, False))
        pol["tenants"].append(t1)
        t2 = E.tenant_from_form(pol, {"name": "tn-a2", "scope": "A2", "networks": [{"name": "a2-svc"}]})
        self.assertEqual(t2["overlay"], "evpn")
        self.assertNotEqual(t1["networks"][0]["vlan"], t2["networks"][0]["vlan"])
        self.assertIsNone(t1["l3vni"])                    # 1세대 = L2 전용, L3 VNI 없음 (12/03)
        self.assertNotIn("    l3vni:", "\n".join(E.tenant_block(t1)))
        self.assertIsInstance(t2["l3vni"], int)
        self.assertEqual(t2["networks"][0]["gw"], f"10.1.{t2['networks'][0]['vlan']}.1/24")
        pol["tenants"].append(t2)
        self.assertEqual(P.validate(pol)[0], [])
        nets = lambda d: {x["tenant"] for x in P.placement(pol, DEV[d])[1]}
        for d in ("A-NEW-LF-1", "A-OLD-LF-2"):
            self.assertIn("TN-A1", nets(d)); self.assertNotIn("TN-A2", nets(d))
        for d in ("A-EVPN-LF-1", "A-EVPN-LF-2"):
            self.assertIn("TN-A2", nets(d)); self.assertNotIn("TN-A1", nets(d))
        for d in ("A-BGW-1", "B-BGW-1", "B-LF-1"):
            self.assertFalse(nets(d) & {"TN-A1", "TN-A2"})
        self.assertEqual(E.tenant_from_form(POL, {"name": "tn-b", "scope": "B", "networks": [{"name": "b-svc"}]})["overlay"], "evpn")
        self.assertIsNone(E.next_numbers(POL, "A1")["networks"][0]["gw"])
        self.assertIsNone(E.next_numbers(POL, "A1")["l3vni"])
        bad = copy.deepcopy(POL); bad["tenants"].append(dict(t2, name="TN-X", l3vni=None, l3vni_vlan=None))
        self.assertTrue(any("l3vni" in e for e in P.validate(bad)[0]))   # 2세대는 L3 VNI 꼭 필요

    def test_spine_no_tenant(self):
        self.assertEqual(P.placement(POL, DEV["A-EVPN-SP-1"]), ([], []))

    def test_site_b_unchanged(self):
        """Site B 는 테넌트 overlay 를 붙여도 지금 정책과 배치가 같음"""
        cur = P.load_yaml(os.path.join(MFO, "tests", "fixtures", "tenants_1201_gen1.yml"))
        for n in ("B-BGW-1", "B-LF-1", "B-BL-1"):
            a, b = P.placement(cur, DEV[n]), P.placement(POL, DEV[n])
            extra = ["INTERLINK-SVC"] if n == "B-BGW-1" else []      # 12/02 bgw_l2 로 BGW 에 연동 L2 VNI 추가 (그 밖은 같음)
            self.assertEqual((names(a[0]), sorted(names(a[1]) + extra)), (names(b[0]), names(b[1])), n)

    def test_expected_gen2_leaf(self):
        """점검(드리프트) 기준도 장비 overlay 를 따름 — 2세대 리프 VRF 는 L3 VNI·RT 가 있어야 함"""
        e = D.expected(POL, DEV["A-EVPN-LF-1"], INV)
        self.assertEqual(e["vrfs"]["TN-INTERLINK"]["l3vni"], 50301)
        self.assertEqual(e["nets"][310]["gw"], "10.3.1.1/24")

    def test_no_overlay_key_means_all(self):
        """테넌트에 overlay 가 없으면 전처럼 그 사이트 모든 패브릭에 (지금 정책과 호환)"""
        pol = copy.deepcopy(POL)
        for t in pol["tenants"]:
            t.pop("overlay", None)
        self.assertIn("INTERLINK-SVC", names(P.placement(pol, DEV["A-OLD-LF-1"])[1]))


class L2Ext(unittest.TestCase):
    """12/02 시연: TN-INTERLINK 에 선택적 L2 확장 네트워크 한 줄 추가"""
    NET = {"name": "INTERLINK-L2EXT", "vlan": 320, "vni": 10320, "gw": "10.3.20.1/24", "sites": ["A", "B"]}

    def pol(self):
        p = copy.deepcopy(POL)
        next(t for t in p["tenants"] if t["name"] == "TN-INTERLINK")["networks"].append(dict(self.NET))
        return p

    def cfg(self, p, name):
        d = DEV[name]
        v, n = P.placement(p, d)
        return R.env().get_template(P.template_name(d)).render(**R.tenant_ctx(INV, d, p["defaults"], v, n, all_networks=n))

    def test_valid(self):
        self.assertEqual(P.validate(self.pol()), ([], []))

    def test_bgw_both_sites_multisite_ir(self):
        for b in ("A-BGW-1", "B-BGW-1"):
            c = self.cfg(self.pol(), b)
            self.assertIn("member vni 10320\n    multisite ingress-replication", c, b)
            self.assertIn("member vni 10310\n    ingress-replication", c, b)   # bgw_l2: L2 VNI 는 있되 multisite 복제 없음

    def test_same_gateway_both_vendors(self):
        p = self.pol()
        self.assertIn("ip address 10.3.20.1/24\n  fabric forwarding mode anycast-gateway", self.cfg(p, "A-EVPN-LF-1"))
        self.assertIn("ip address virtual 10.3.20.1/24", self.cfg(p, "B-LF-1"))

    def test_vpc_peer_link_vlan(self):
        self.assertIn("interface port-channel500\n  switchport trunk allowed vlan 310,3901", render("A-EVPN-LF-1"))   # 지금 = 장비 값
        self.assertIn("switchport trunk allowed vlan 310,320,3901", self.cfg(self.pol(), "A-EVPN-LF-2"))
        self.assertNotIn("port-channel", render("A-BGW-1"))

    def test_gen1_untouched(self):
        for n in ("A-NEW-LF-1", "A-OLD-LF-1"):
            self.assertNotIn("320", self.cfg(self.pol(), n))

    def test_reclaim_only_ext(self):
        for n in ("A-EVPN-LF-1", "B-BGW-1"):
            v, nets = P.removed(self.pol(), POL, DEV[n])
            self.assertEqual((v, [x["name"] for x in nets]), ([], ["INTERLINK-L2EXT"]))


if __name__ == "__main__":
    unittest.main()

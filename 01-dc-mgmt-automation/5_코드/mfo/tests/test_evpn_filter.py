"""BGW 사이트 간 경로 필터의 테넌트 대역 줄 시험 (12/03) — mfo/run test
결정: route-map 틀(RM-EVPN-IN/OUT 10~40)·기본 경로(0.0.0.0/0)는 BGW/DCI 담당,
      L3 확장 네트워크(사이트별 gw) 대역 줄 ip prefix-list <사이트 목록> seq <L2 VNI> 는 MFO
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

BASE = P.load_yaml(os.path.join(MFO, "tests", "fixtures", "tenants_1202_l3.yml"))
INV = P.annotate(P.load_yaml(os.path.join(MFO, "inventory", "devices.yml")))
DEV = {d["name"]: d for d in INV["devices"]}
LINES = ["ip prefix-list EVPN-SITE-A seq 10310 permit 10.3.1.0/24",
         "ip prefix-list EVPN-SITE-B seq 10310 permit 10.3.2.0/24"]


def pol(extra_tenant=False, drop_interlink=False):
    p = copy.deepcopy(BASE)
    ms = p.setdefault("multisite", {"mode": "watch", "bgws": {}})
    ms.setdefault("bgws", {}).setdefault("B-BGW-1", {})["evpn_filter"] = {"A": "EVPN-SITE-A", "B": "EVPN-SITE-B"}
    if drop_interlink:
        p["tenants"] = [t for t in p["tenants"] if t["name"] != "TN-INTERLINK"]
    if extra_tenant:   # L2 확장 + L3 확장 하나씩 더
        p["tenants"].append({"name": "TN-NEWL3", "overlay": "evpn", "l3vni": 50309, "l3vni_vlan": 3309,
                             "l3_multisite": True, "external": False, "networks": [
                                 {"name": "NEWL3-SVC", "vlan": 390, "vni": 10390,
                                  "gw": {"A": "10.3.9.1/24", "B": "10.3.10.1/24"}, "sites": ["A", "B"]},
                                 {"name": "NEWL2-SVC", "vlan": 391, "vni": 10391, "gw": "10.3.91.1/24", "sites": ["A", "B"]}]})
    return p


def render(p, name, old=None):
    d = DEV[name]
    if old is not None:
        v, n = P.removed(old, p, d)
        tpl, flt = P.template_name(d, delete=True), P.removed_filters(old, p, d)
    else:
        v, n = P.placement(p, d)
        tpl, flt = P.template_name(d), P.evpn_filters(p, d)
    return R.env().get_template(tpl).render(**R.tenant_ctx(INV, d, p["defaults"], v, n, all_networks=n, filters=flt))


class EvpnFilter(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(P.validate(pol(extra_tenant=True))[0], [])
        bad = pol()
        bad["multisite"]["bgws"]["B-BGW-1"]["evpn_filter"] = ["EVPN-SITE-A"]
        self.assertTrue(any("evpn_filter" in e for e in P.validate(bad)[0]))

    def test_only_l3_extension_on_filtered_bgw(self):
        f = P.evpn_filters(pol(), DEV["B-BGW-1"])
        self.assertEqual([(x["list"], x["seq"], x["prefix"], x["tenant"]) for x in f],
                         [("EVPN-SITE-A", 10310, "10.3.1.0/24", "TN-INTERLINK"),
                          ("EVPN-SITE-B", 10310, "10.3.2.0/24", "TN-INTERLINK")])
        for n in ("A-BGW-1", "B-LF-1", "A-EVPN-LF-1"):          # 필터 없는 BGW · 리프 = 없음
            self.assertEqual(P.evpn_filters(pol(), DEV[n]), [])
        self.assertEqual(P.evpn_filters(BASE, DEV["B-BGW-1"]), [])   # evpn_filter 칸이 없으면 아무것도 안 함

    def test_render_new_tenant(self):
        cfg = render(pol(extra_tenant=True), "B-BGW-1")
        for l in LINES + ["ip prefix-list EVPN-SITE-A seq 10390 permit 10.3.9.0/24",
                          "ip prefix-list EVPN-SITE-B seq 10390 permit 10.3.10.0/24"]:
            self.assertIn(l + "\n", cfg)
        self.assertNotIn("seq 10391", cfg)                    # L2 확장은 호스트 경로로 넘어가니 대역 줄 없음
        self.assertNotIn("prefix-list", render(pol(extra_tenant=True), "A-BGW-1"))

    def test_reclaim(self):
        cfg = render(pol(drop_interlink=True), "B-BGW-1", old=pol())
        for l in LINES:
            self.assertIn("no " + l + "\n", cfg)
        self.assertEqual(P.removed_filters(pol(), pol(), DEV["B-BGW-1"]), [])

    def test_drift(self):
        p, d = pol(), DEV["B-BGW-1"]
        with open(os.path.join(MFO, "tests", "fixtures", "backups_1202", "B-BGW-1.cfg"), encoding="utf-8") as f:
            run = f.read()
        st = lambda txt: {i["key"]: i for i in D.compare(D.expected(p, d, INV), D.facts("nxos", txt))}
        miss = st(run)["vrf:TN-INTERLINK"]
        self.assertEqual(miss["state"], "diff")
        self.assertTrue(any("seq 10310 permit 10.3.1.0/24" in x for x in miss["detail"]))
        self.assertEqual(st(run + "\n" + "\n".join(l + " " for l in LINES) + "\n")["vrf:TN-INTERLINK"]["state"], "ok")


if __name__ == "__main__":
    unittest.main()

"""정책 기준선 시험 (12/02) — 관리 · 사이트 간 · 언더레이를 정책에 적고 백업과 비교 — mfo/run test
자료: tests/fixtures/backups_1202/ (12/02 저녁 백업 6대 + 사고 시점 백업 3개), tenants_1202_baseline.yml
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MFO = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(MFO, "lib"))
sys.path.insert(0, os.path.join(MFO, "tools"))
import baseline as B   # noqa: E402
import policy as P     # noqa: E402
import render as R     # noqa: E402

FX = os.path.join(HERE, "fixtures", "backups_1202")
INV = P.annotate(P.load_yaml(os.path.join(HERE, "..", "inventory", "devices.yml")))
DEV = {d["name"]: d for d in INV["devices"]}
POL = P.load_yaml(os.path.join(HERE, "fixtures", "tenants_1202_baseline.yml"))


def cfg(name):
    with open(os.path.join(FX, name + ".cfg"), encoding="utf-8") as f:
        return f.read()


def mgmt(d):
    pw, comm = R.secrets()
    t = R.env().get_template(f"mgmt_{d['platform']}.j2").render(device=d, m=P.mgmt_context(INV, d, pw, comm, POL))
    return before_1203("\n".join(l for l in t.splitlines() if l.strip() and not l.lstrip().startswith("!")) + "\n")


def before_1203(text):
    """12/02 백업 기준 시험 — 12/03 에 더한 API(443) ACL 줄은 그때 없었으므로 뺀다"""
    out, skip = [], False
    for l in text.splitlines():
        if l.startswith(("ip access-list ACL-MGMT-API", "interface mgmt0", "system control-plane")):
            skip = True
            continue
        if skip and l.startswith(" "):
            continue
        skip = False
        if "ip access-group ACL-MGMT-API" not in l:
            out.append(l)
    return "\n".join(out) + "\n"


def states(name, text):
    d = DEV[name]
    return {it["key"][5:]: it for it in B.check(POL, INV, d, text, mgmt(d))}


class Baseline(unittest.TestCase):
    def test_policy_valid(self):
        self.assertEqual(P.validate(POL)[0], [])

    def test_today_all_match(self):
        for n in ("A-BGW-1", "B-BGW-1", "A-OLD-LF-1", "B-LF-1", "B-SP-1", "A-SSP-1"):
            for area, it in states(n, cfg(n)).items():
                self.assertEqual(it["state"], "ok", f"{n} {area} {it['detail']}")

    def test_areas_per_role(self):
        self.assertEqual(set(states("A-BGW-1", cfg("A-BGW-1"))), {"mgmt", "multisite", "underlay"})
        self.assertEqual(set(states("B-SP-1", cfg("B-SP-1"))), {"mgmt", "underlay"})   # 스파인의 남은 BGW 줄은 기준선 아님

    def test_incident_0838_mgmt_lost(self):
        s = states("A-BGW-1", cfg("A-BGW-1@0838"))
        self.assertEqual(s["mgmt"]["state"], "missing")
        self.assertTrue(any("logging server 10.255.0.10" in x for x in s["mgmt"]["detail"]) or s["mgmt"]["detail"][0].startswith("20줄"))
        self.assertEqual(s["multisite"]["detail"][1], "dci-advertise-pip")

    def test_incident_dci_advertise_pip(self):
        for n, f in (("A-BGW-1", "A-BGW-1@1027"), ("B-BGW-1", "B-BGW-1@1030")):
            s = states(n, cfg(f))
            self.assertEqual((s["multisite"]["state"], s["multisite"]["detail"]), ("missing", ["1줄 없음", "dci-advertise-pip"]))
            self.assertEqual(s["mgmt"]["state"], "ok")
            self.assertEqual(s["underlay"]["state"], "ok")

    def test_link_ip_change_eos(self):
        s = states("B-LF-1", cfg("B-LF-1").replace("ip address 172.18.2.11/31", "ip address 172.18.2.13/31"))
        self.assertEqual(s["underlay"]["state"], "missing")
        self.assertIn("ip address 172.18.2.11/31", s["underlay"]["detail"])

    def test_extra_bgp_neighbor(self):
        t = cfg("B-SP-1").replace("  neighbor 172.16.2.61\n", "  neighbor 172.16.2.99\n    inherit peer RR-CLIENT\n  neighbor 172.16.2.61\n")
        s = states("B-SP-1", t)
        self.assertEqual((s["underlay"]["state"], s["underlay"]["detail"]), ("extra", ["정책에 없는 BGP 이웃 172.16.2.99"]))

    def test_fl_ospf_area_and_anycast_rp(self):
        t = cfg("A-OLD-LF-1").replace("ip address 172.18.1.33/31\n  ip ospf network point-to-point\n  ip router ospf UNDERLAY area 0.0.0.1",
                                      "ip address 172.18.1.33/31\n  ip ospf network point-to-point\n  ip router ospf UNDERLAY area 0.0.0.0")
        self.assertEqual(states("A-OLD-LF-1", t)["underlay"]["state"], "missing")
        t = cfg("A-SSP-1").replace("ip pim anycast-rp 172.16.1.250 172.16.1.12\n", "")
        self.assertIn("ip pim anycast-rp 172.16.1.250 172.16.1.12", states("A-SSP-1", t)["underlay"]["detail"])

    def test_import_roundtrip(self):
        texts = {n: cfg(n) for n in ("A-BGW-1", "B-BGW-1", "B-SP-1")}
        ms, ul = B.import_sections(INV, texts)
        self.assertEqual(set(ms["bgws"]), {"A-BGW-1", "B-BGW-1"})
        self.assertEqual(ms["bgws"]["A-BGW-1"], {k: v for k, v in POL["multisite"]["bgws"]["A-BGW-1"].items()})
        got, exp = dict(ul["devices"]["B-SP-1"]), dict(POL["underlay"]["devices"]["B-SP-1"])
        ips = lambda x: [p.split()[0] for p in x.pop("evpn_peers")]   # 이웃 장비 이름은 백업을 다 줘야 채워짐
        self.assertEqual(ips(got), ips(exp))
        self.assertEqual(got, exp)

    def test_mgmt_context_from_policy(self):
        a = P.mgmt_context(INV, DEV["A-BGW-1"], "p", "c", POL)
        b = P.mgmt_context(INV, DEV["A-BGW-1"], "p", "c")             # 정책 없을 때 장비 목록 규칙 — 값이 같아야 Day-1 0줄
        self.assertEqual(a, b)
        pol = dict(POL, mgmt=dict(POL["mgmt"], sites={"A": {"server": "10.255.1.20", "ntp": "10.255.1.1"}}))
        self.assertEqual(P.mgmt_context(INV, DEV["A-BGW-1"], "p", "c", pol)["site_server"], "10.255.1.20")

    def test_watch_only_modes(self):
        bad = dict(POL, underlay=dict(POL["underlay"], mode="manage"))
        self.assertTrue(any("underlay.mode" in e for e in P.validate(bad)[0]))


EDGE = {"mode": "manage", "bpduguard": "default", "errdisable_recovery": 300, "storm": {"broadcast": 1, "multicast": 1},
        "storm_on": ["nxos", "eos"],
        "ports": {"B-LF-1": ["Ethernet6", "Ethernet7", "Ethernet8"], "A-OLD-LF-1": ["Ethernet1/5"]}}


class Edge(unittest.TestCase):
    """호스트 포트 보호 (12/02)"""
    def test_render_eos_and_nxos(self):
        pol = dict(POL, edge=EDGE)
        t = B.want_edge(pol, INV, DEV["B-LF-1"])
        self.assertIn("spanning-tree edge-port bpduguard default", t)
        self.assertIn("interface Ethernet8\n   storm-control broadcast level 1\n   storm-control multicast level 1", t)
        n = B.want_edge(pol, INV, DEV["A-OLD-LF-1"])
        self.assertIn("spanning-tree port type edge bpduguard default", n)
        self.assertIn("  storm-control broadcast level 1.00", n)
        self.assertIn("  storm-control action trap", n)
        self.assertEqual(B.want_edge(pol, INV, DEV["B-SP-1"]), "")             # 포트 목록 없는 장비는 없음

    def test_missing_before_apply_then_ok(self):
        pol = dict(POL, edge=EDGE)
        run = cfg("B-LF-1")
        it = next(i for i in B.check(pol, INV, DEV["B-LF-1"], run, mgmt(DEV["B-LF-1"])) if i["key"] == "base:edge")
        self.assertEqual(it["state"], "missing")                                # 12/02 저녁엔 아직 없음
        run2 = run + "\n" + B.want_edge(pol, INV, DEV["B-LF-1"])
        it = next(i for i in B.check(pol, INV, DEV["B-LF-1"], run2, mgmt(DEV["B-LF-1"])) if i["key"] == "base:edge")
        self.assertEqual(it["state"], "ok")

    def test_storm_on_nxos_only(self):
        pol = dict(POL, edge=dict(EDGE, storm_on=["nxos"]))
        t = B.want_edge(pol, INV, DEV["B-LF-1"])
        self.assertNotIn("storm-control", t)
        self.assertIn("spanning-tree edge-port bpduguard default", t)
        self.assertIn("storm-control broadcast level 1.00", B.want_edge(pol, INV, DEV["A-OLD-LF-1"]))

    def test_validate(self):
        bad = dict(POL, edge=dict(EDGE, storm={"broadcast": 0}, ports={"B-LF-1": ["Eth 6"]}))
        e = P.validate(bad)[0]
        self.assertTrue(any("edge.storm.broadcast" in x for x in e) and any("edge.ports.B-LF-1" in x for x in e))
        self.assertEqual(P.validate(dict(POL, edge=EDGE))[0], [])


PROTECT = {"mode": "manage", "sites": ["B"], "session_timeout": 10, "copp": "strict",
           "bgw_max_prefix": {"dci": 100, "bgw": 1000, "threshold": 80, "restart": 5}}


class Protect(unittest.TestCase):
    """보조 보호 (12/02)"""
    def test_render(self):
        pol = dict(POL, protect=PROTECT)
        t = B.want_protect(pol, INV, DEV["B-BGW-1"])
        self.assertIn("line vty\n  exec-timeout 10\ncopp profile strict", t)
        self.assertIn("  neighbor 172.16.1.61\n    address-family l2vpn evpn\n      maximum-prefix 1000 80 restart 5", t)
        self.assertIn("  neighbor 172.19.0.5\n    address-family ipv4 unicast\n      maximum-prefix 100 80 restart 5", t)
        self.assertEqual(B.want_protect(pol, INV, DEV["B-LF-1"]), "management ssh\n   idle-timeout 10\n")
        self.assertNotIn("maximum-prefix", B.want_protect(pol, INV, DEV["B-SP-1"]))
        self.assertEqual(B.want_protect(pol, INV, DEV["A-BGW-1"]), "")          # sites 에 없는 사이트

    def test_check_missing_then_ok(self):
        pol = dict(POL, protect=PROTECT)
        run = cfg("B-SP-1")
        it = next(i for i in B.check(pol, INV, DEV["B-SP-1"], run, mgmt(DEV["B-SP-1"])) if i["key"] == "base:protect")
        self.assertEqual((it["state"], it["detail"][:2]), ("missing", ["1줄 없음", "exec-timeout 10"]))   # copp strict 는 이미 있음
        run2 = run.replace("line vty\n", "line vty\n  exec-timeout 10\n", 1)
        it = next(i for i in B.check(pol, INV, DEV["B-SP-1"], run2, mgmt(DEV["B-SP-1"])) if i["key"] == "base:protect")
        self.assertEqual(it["state"], "ok")

    def test_validate(self):
        bad = dict(POL, protect=dict(PROTECT, session_timeout=0, copp="x", sites=["Z"], bgw_max_prefix={"dci": 5, "bgw": 1000}))
        e = P.validate(bad)[0]
        for w in ("session_timeout", "protect.copp", "protect.sites", "bgw_max_prefix.dci"):
            self.assertTrue(any(w in x for x in e), w)


if __name__ == "__main__":
    unittest.main()


class UnusedPorts1203(unittest.TestCase):
    """12/03 Site A 맞은편 없는 포트 12개 — 정책 'unused' = 꺼져 있어야 함. 켜지면 언더레이 extra"""

    def setUp(self):
        self.pol = P.load_yaml(os.path.join(MFO, "policy", "tenants.yml"))
        self.inv = P.annotate(P.load_yaml(os.path.join(MFO, "inventory", "devices.yml")))
        self.dev = next(d for d in self.inv["devices"] if d["name"] == "A-SSP-1")

    def _item(self, running):
        return next(i for i in B.check(self.pol, self.inv, self.dev, running) if i["key"] == "base:underlay")

    def test_policy_has_12_unused(self):
        n = sum(str(v).split().count("unused") for e in self.pol["underlay"]["devices"].values() for v in (e.get("links") or {}).values())
        self.assertEqual(n, 12)
        self.assertEqual(P.validate(self.pol)[0], [])

    def test_shut_ok_up_is_extra(self):
        w = B.want_underlay(self.pol, self.inv, self.dev)
        up = w.replace("interface Ethernet1/1\n", "interface Ethernet1/1\n  no shutdown\n")   # 쓰는 포트는 켜져 있어도 됨
        self.assertEqual(self._item(up)["state"], "ok")
        bad = up.replace("interface Ethernet1/2\n", "interface Ethernet1/2\n  no shutdown\n")
        it = self._item(bad)
        self.assertEqual(it["state"], "extra")
        self.assertTrue(any("미사용 포트가 켜짐 Ethernet1/2" in d for d in it["detail"]))

    def test_validate_flag(self):
        pol = P.load_yaml(os.path.join(MFO, "policy", "tenants.yml"))
        pol["underlay"]["devices"]["A-SSP-1"]["links"]["Ethernet1/2"] = "172.18.1.2/31 unsued"
        errs = P.validate(pol)[0]
        self.assertTrue(any("unused" in e for e in errs))


class ZtpUnderlayFromPolicy1203(unittest.TestCase):
    """12/03 ZTP 언더레이를 정책 underlay 절에서 생성 — 12/01 손으로 쓴 파일과 같고, 합류 직후 점검이 ok"""

    def setUp(self):
        import jinja2
        self.pol = P.load_yaml(os.path.join(MFO, "policy", "tenants.yml"))
        self.inv = P.annotate(P.load_yaml(os.path.join(MFO, "inventory", "devices.yml")))
        self.dev = next(d for d in self.inv["devices"] if d["name"] == "B-LF-3")
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(os.path.join(MFO, "templates")),
                                 keep_trailing_newline=True, trim_blocks=True, lstrip_blocks=True)
        self.out = env.get_template("ztp_underlay_eos.j2").render(d=self.dev, u=B.ztp_underlay_vars(self.pol, self.inv, self.dev))

    def test_same_as_hand_file(self):
        strip = lambda t: [l for l in t.splitlines() if l.strip() and not l.startswith("! ")]
        with open(os.path.join(HERE, "fixtures", "ztp_underlay_B-LF-3_1201.cfg"), encoding="utf-8") as f:
            self.assertEqual(strip(self.out), strip(f.read()))

    def test_baseline_ok_after_join(self):
        it = next(i for i in B.check(self.pol, self.inv, self.dev, self.out) if i["key"] == "base:underlay")
        self.assertEqual(it["state"], "ok")

    def test_peer_description_from_policy(self):
        self.assertIn("description TO-B-SP-1", self.out)
        self.assertIn("description TO-B-SP-2", self.out)

    def test_not_in_policy(self):
        self.assertIsNone(B.ztp_underlay_vars(self.pol, self.inv, {"name": "X-LF-9", "site": "B", "platform": "eos", "role": "leaf"}))

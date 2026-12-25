"""lab8 단위 시험 — 장비 없이 맥에서. 실행: python -m unittest discover -s tests -v"""
import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402
import compile as C  # noqa: E402
import render_switch as RS  # noqa: E402
import render_host as RH  # noqa: E402
import render_apic as RA  # noqa: E402
import analysis as AN  # noqa: E402

POLICY = os.path.join(LAB8, "policy", "aci.yml")


def model():
    return M.Model(POLICY)


class Validate(unittest.TestCase):
    def test_policy_ok(self):
        E, W = M.validate(model())
        self.assertEqual(E, [])
        self.assertEqual(W, [])

    def test_lab5_untouched(self):
        m = model()
        self.assertNotIn("TN-3TIER", [t["name"] for t in m.base["tenants"]])
        self.assertIn("TN-3TIER", m.tenants)

    def test_errors(self):
        m = model()
        tp = m.pol["TN-DAEHAN-PAY"]
        tp["epgs"]["db"].append("PAY-WEB")                       # 네트워크 두 EPG
        tp["contracts"].append({"name": "x", "consumer": "web", "provider": "nope", "filters": ["zzz"]})
        tp["filters"]["bad"] = [{"proto": "icmp", "ports": [1]}]
        E, _ = M.validate(m)
        text = "\n".join(E)
        for must in ("둘 다에 있음", "provider nope", "필터 zzz", "포트는 tcp"):
            self.assertIn(must, text)

    def test_l3out_must_be_border(self):
        m = model()
        m.pol["TN-WEB"]["external_epgs"]["internet"]["l3out"] = {"B-LF-1": "Ethernet9"}
        E, _ = M.validate(m)
        self.assertTrue(any("border 가 아님" in e for e in E))


class Semantics(unittest.TestCase):
    """ACI 동작과 같은지"""

    def test_contract_direction(self):
        m = model()
        self.assertEqual(C.allowed(m, "TN-DAEHAN-PAY", "web", "db", "tcp", 3306), ["web-to-db"])
        self.assertEqual(C.allowed(m, "TN-DAEHAN-PAY", "web", "db", "tcp", 8080), [])
        self.assertEqual(C.allowed(m, "TN-DAEHAN-PAY", "db", "web", "tcp", 3306), [])   # 반대 방향 시작 불가

    def test_intra_epg(self):
        self.assertEqual(C.allowed(model(), "TN-3TIER", "web", "web", "tcp", 22), ["같은 EPG"])

    def test_vzany(self):
        m = model()
        self.assertEqual(C.allowed(m, "TN-3TIER", "db", "web", "icmp"), ["any-icmp"])
        self.assertEqual(C.allowed(m, "TN-3TIER", "web", "db", "tcp", 3306), [])      # 3계층: web 은 db 직접 불가

    def test_permit_all(self):
        m = model()
        m.pol["TN-3TIER"]["mode"] = "permit-all"
        self.assertTrue(C.allowed(m, "TN-3TIER", "web", "db", "tcp", 3306))
        self.assertEqual(C.leaf_rules(m, "TN-3TIER", "web", "T3-WEB"), [])


class LeafAclSimulation(unittest.TestCase):
    """만든 ACL 을 모의 장비로 따라가서 계약과 같은 결과인지 (리프는 상태 없음 → 응답도 확인)"""

    def acl(self, m, t, epg, net):
        return C.leaf_rules(m, t, epg, net)

    def test_pay(self):
        m = model()
        web = self.acl(m, "TN-DAEHAN-PAY", "web", "PAY-WEB")
        db = self.acl(m, "TN-DAEHAN-PAY", "db", "PAY-DB")
        ok = lambda rules, *a, **k: C.evaluate(rules, *a, **k)[0] == "permit"   # noqa: E731
        self.assertTrue(ok(web, "10.2.220.11", "10.2.221.11", "tcp", sport=40000, dport=3306))
        self.assertTrue(ok(db, "10.2.221.11", "10.2.220.11", "tcp", sport=3306, dport=40000))    # 응답
        self.assertFalse(ok(web, "10.2.220.11", "10.2.221.11", "tcp", sport=40000, dport=8080))
        self.assertFalse(ok(db, "10.2.221.11", "10.2.220.11", "tcp", sport=40000, dport=80))      # db 가 먼저 시작
        self.assertTrue(ok(web, "10.2.220.11", "10.2.220.1", "icmp"))                            # 게이트웨이
        self.assertTrue(ok(web, "10.2.220.11", "10.2.221.11", "icmp"))                           # web → db ping
        self.assertTrue(ok(db, "10.2.221.11", "10.2.220.11", "icmp", icmp="echo-reply"))         # 그 응답
        self.assertFalse(ok(db, "10.2.221.11", "10.2.220.11", "icmp"))                           # db 가 먼저 ping (상태 없는 ACL 함정)

    def test_external_does_not_leak_internal(self):
        """web 이 인터넷 DNS(any:53) 를 쓰더라도 내부 다른 EPG 의 53 으로는 못 감 (최장 일치 분류)"""
        m = model()
        m.pol["TN-WEB"]["epgs"]["other"] = []
        rules = self.acl(m, "TN-WEB", "web", "WEB-SVC")
        self.assertEqual(C.evaluate(rules, "10.2.210.11", "8.8.8.8", "udp", 40000, 53)[0], "permit")
        m2 = model()
        rules3 = self.acl(m2, "TN-3TIER", "web", "T3-WEB")
        self.assertEqual(C.evaluate(rules3, "10.2.240.5", "10.2.242.5", "tcp", 40000, 3306)[0], "deny")

    def test_border(self):
        m = model()
        b = C.border_rules(m, "TN-WEB", "internet")
        self.assertEqual(C.evaluate(b, "1.2.3.4", "10.2.210.11", "tcp", 50000, 443)[0], "permit")
        self.assertEqual(C.evaluate(b, "1.2.3.4", "10.2.210.11", "tcp", 50000, 22)[0], "deny")
        self.assertEqual(C.evaluate(b, "8.8.8.8", "10.2.210.11", "udp", 53, 40000)[0], "permit")   # DNS 응답
        self.assertEqual(C.evaluate(b, "172.20.2.1", "172.20.2.2", "tcp", 179, 40000)[0], "permit")  # BGP


class Render(unittest.TestCase):
    def test_eos_nxos(self):
        m = model()
        for name in ("B-LF-1", "B-BL-1"):
            cfg, summ = RS.device_config(m, m.device(name))
            self.assertTrue(cfg and summ)
        cfg, _ = RS.device_config(m, m.device("B-LF-1"))
        text = "\n".join(cfg)
        self.assertIn("interface Vlan220\n   ip access-group EPG-TN-DAEHAN-PAY-PAY-WEB in", text)
        self.assertIn("permit tcp 10.2.220.0/24 10.2.221.0/24 eq 3306", text)
        self.assertIn("policy-map type pbr PBR-TN-3TIER-T3-WEB", text)
        nx = dict(m.device("B-LF-1"), platform="nxos")
        nxt = "\n".join(RS.device_config(m, nx)[0])
        self.assertIn("feature pbr", nxt)
        self.assertIn("  ip policy route-map PBR-TN-3TIER-T3-APP", nxt)
        self.assertIn("  statistics per-entry", nxt)

    def test_no_config_on_spine(self):
        m = model()
        self.assertEqual(RS.device_config(m, m.device("B-SP-1"))[0], [])

    def test_pbr_symmetric(self):
        m = model()
        sg = m.pol["TN-3TIER"]["service_graphs"][0]
        _, fwd, rev = RS.sg_rules(m, "TN-3TIER", sg)
        self.assertEqual(len(fwd), len(rev))
        self.assertEqual((fwd[0]["src"], fwd[0]["dst"]), (rev[0]["dst"], rev[0]["src"]))
        self.assertEqual(fwd[0]["dport"], rev[0]["sport"])

    def test_host(self):
        m = model()
        txt = RH.iptables(C.host_rules(m, "TN-DAEHAN-PAY", "db"), "L8-PAY-DB", "eth1")
        self.assertIn("-s 10.2.220.0/24 -p tcp --dport 3306", txt)
        self.assertTrue(txt.rstrip().endswith("COMMIT"))
        self.assertIn("ct state established,related accept", RH.nftables(C.host_rules(m, "TN-DAEHAN-PAY", "db"), "t", "eth1"))

    def test_apic(self):
        m = model()
        pl = RA.payload(m)
        cnt = RA.count(pl)
        self.assertEqual(cnt["fvTenant"], 3)
        self.assertEqual(cnt["fvAEPg"], 6)
        self.assertEqual(cnt["vzRsAnyToCons"], 1)
        tn = [c for c in pl["polUni"]["children"] if c["fvTenant"]["attributes"]["name"] == "LAB8-TN-DAEHAN-PAY"][0]
        subj = [c for c in tn["fvTenant"]["children"] if "vzBrCP" in c][0]["vzBrCP"]["children"][0]["vzSubj"]
        self.assertEqual(subj["attributes"]["revFltPorts"], "yes")
        # icmp 는 방향별 주제: 소비 → 제공 echo (vzInTerm), 제공 → 소비 echo-rep (vzOutTerm). vzAny 계약은 그대로
        brc = {c["vzBrCP"]["attributes"]["name"]: c["vzBrCP"]["children"] for c in tn["fvTenant"]["children"] if "vzBrCP" in c}
        icmp = [s["vzSubj"] for s in brc["web-to-db"] if s["vzSubj"]["attributes"]["name"] == "icmp"][0]
        terms = {list(k)[0]: k[list(k)[0]]["children"][0]["vzRsFiltAtt"]["attributes"]["tnVzFilterName"] for k in icmp["children"]}
        self.assertEqual(terms, {"vzInTerm": "icmp-echo", "vzOutTerm": "icmp-reply"})
        t3 = [c for c in pl["polUni"]["children"] if c["fvTenant"]["attributes"]["name"] == "LAB8-TN-3TIER"][0]
        anyc = [c["vzBrCP"] for c in t3["fvTenant"]["children"] if "vzBrCP" in c and c["vzBrCP"]["attributes"]["name"] == "any-icmp"][0]
        self.assertEqual(anyc["children"][0]["vzSubj"]["children"][0]["vzRsSubjFiltAtt"]["attributes"]["tnVzFilterName"], "icmp")
        dl = RA.payload(m, ["TN-WEB"], delete=True)
        self.assertEqual(dl["polUni"]["children"][0]["fvTenant"]["attributes"]["status"], "deleted")


class Impact(unittest.TestCase):
    def test_diff(self):
        old = model()
        new = model()
        new.pol["TN-DAEHAN-PAY"]["contracts"].append(
            {"name": "db-to-web", "consumer": "db", "provider": "web", "filters": ["icmp"]})
        new.pol["TN-WEB"]["contracts"] = [c for c in new.pol["TN-WEB"]["contracts"] if c["name"] != "web-to-dns"]
        d = AN.diff(old, new)
        self.assertIn(("TN-DAEHAN-PAY", "db", "web", "icmp"), d["opened"])
        self.assertIn(("TN-WEB", "web", "internet", "udp/53"), d["closed"])
        self.assertIn((("TN-DAEHAN-PAY", "pay-db-1", "pay-web-1", "icmp"), False, True, ["db-to-web"]), d["probes"])
        self.assertTrue(any(dv == "B-LF-1" for dv, _, _ in d["devices"]))
        self.assertTrue(any(dv == "B-BL-1" for dv, _, _ in d["devices"]))

    def test_risk_vzany(self):
        old = model()
        new = model()
        new.pol["TN-WEB"]["contracts"].append({"name": "open", "consumer": "any", "provider": "web", "filters": ["http"]})
        risks = AN.diff(old, new)["risks"]
        self.assertTrue(any("vzAny" in r for r in risks))


# ---------------------------------------------------------------------
# 8-12 ~ 8-18
MH = os.path.join(LAB8, "evpn_mh", "policy", "aci_mh.yml")


class PbrLinux(unittest.TestCase):
    def test_iif_and_first(self):
        m = M.Model(MH)
        sg = m.pol["TN-MH"]["service_graphs"][0]
        _, fwd, rev = RS.sg_rules(m, "TN-MH", sg)
        ipt, route = RH.pbr_linux(fwd, "PBR-MH-WEB", "br100", "0x64", 1100, "10.10.250.10", "br250")
        self.assertIn("-I PREROUTING 1 -i br100 -j PBR-MH-WEB", ipt)        # ACL 보다 앞
        self.assertIn("--dport 3306", ipt)
        self.assertIn("iif br100 fwmark 0x64 lookup 1100 pref 900", route[0])  # VXLAN 재캡슐화 고리 방지
        self.assertIn("default via 10.10.250.10 dev br250 table 1100", route[1])
        self.assertTrue(any("--sport 3306" in ln for ln in RH.pbr_linux(rev, "X", "br200", "0x64", 1100, "a", "b")[0].split("\n")))


class K8s(unittest.TestCase):
    def test_cnp(self):
        import render_k8s as K
        pols = {p["metadata"]["name"]: p for p in K.policies(model(), "TN-3TIER")}
        self.assertEqual(set(pols), {"epg-web", "epg-app", "epg-db"})       # EPG 마다 하나 = 기본 차단
        app = pols["epg-app"]["spec"]["ingress"]
        self.assertIn({"fromEndpoints": [{"matchLabels": {"epg": "app"}}]}, app)   # 같은 EPG
        self.assertTrue(any(r.get("toPorts") == [{"ports": [{"port": "8080", "protocol": "TCP"}]}]
                            and r["fromEndpoints"][0]["matchLabels"]["epg"] == "web" for r in app))
        self.assertTrue(any("icmps" in r for r in app))                     # vzAny icmp
        web = pols["epg-web"]["spec"]["ingress"]
        self.assertFalse(any("toPorts" in r for r in web))                  # web 은 provider 인 tcp 계약 없음

    def test_world(self):
        import render_k8s as K
        web = K.policies(model(), "TN-WEB")[0]["spec"]["ingress"]
        self.assertTrue(any(r.get("fromEntities") == ["world"] for r in web))


class Sonic(unittest.TestCase):
    def test_acl(self):
        import render_sonic as RSo
        m = M.Model(MH)
        db = RSo.acl(C.leaf_rules(m, "TN-MH", "web", "MH-WEB"), "T", ["Ethernet0"])
        rules = list(db["ACL_RULE"].values())
        self.assertEqual(db["ACL_TABLE"]["T"]["type"], "L3")
        self.assertEqual(rules[1]["L4_DST_PORT"], "3306")
        self.assertEqual(rules[1]["IP_PROTOCOL"], "6")
        self.assertEqual(rules[2]["ICMP_TYPE"], "8")
        self.assertEqual(rules[-1]["PACKET_ACTION"], "DROP")
        pr = [int(r["PRIORITY"]) for r in rules]
        self.assertEqual(pr, sorted(pr, reverse=True))


class NlPolicy(unittest.TestCase):
    PLAN = {"tenant": "TN-3TIER", "summary_ko": "x", "changes": [
        {"op": "add_filter", "name": "redis", "entries": [{"proto": "tcp", "ports": [6379]}]},
        {"op": "add_contract", "name": "app-to-db-redis", "consumer": "app", "provider": "db", "filters": ["redis"]}]}

    def test_edit_keeps_comments_and_matches(self):
        import yaml
        sys.path.insert(0, os.path.join(LAB8, "tools"))
        import nl_policy as NL
        old = open(POLICY).read()
        new = NL.edit_text(old, self.PLAN)
        self.assertEqual(yaml.safe_load(new), NL.expected_dict(yaml.safe_load(old), self.PLAN))
        self.assertEqual(len([ln for ln in new.split("\n") if ln.lstrip().startswith("#")]),
                         len([ln for ln in old.split("\n") if ln.lstrip().startswith("#")]))
        self.assertEqual(NL.check(model(), self.PLAN), [])

    def test_check_rejects_made_up(self):
        sys.path.insert(0, os.path.join(LAB8, "tools"))
        import nl_policy as NL
        bad = copy.deepcopy(self.PLAN)
        bad["changes"][1]["provider"] = "cache"
        bad["changes"].append({"op": "set_mode", "mode": "permit-all"})
        E = NL.check(model(), bad)
        self.assertTrue(any("cache" in e for e in E))
        self.assertTrue(any("set_mode" in e for e in E))


class SotRisks(unittest.TestCase):
    def test_membership_change_is_risky(self):
        import yaml
        import tempfile
        sys.path.insert(0, os.path.join(LAB8, "tools"))
        import netbox_hook as NH
        raw = yaml.safe_load(open(POLICY))
        raw["policies"]["TN-DAEHAN-PAY"]["epgs"] = {"web": ["PAY-WEB", "PAY-DB"], "db": []}
        raw["base"] = os.path.normpath(os.path.join(LAB8, "policy", raw["base"]))
        raw["inventory"] = os.path.normpath(os.path.join(LAB8, "policy", raw["inventory"]))
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as f:
            yaml.safe_dump(raw, f, allow_unicode=True)
        try:
            risky, _ = NH.sot_risks(model(), M.Model(f.name))
        finally:
            os.remove(f.name)
        self.assertTrue(any("PAY-DB" in r and "db → web" in r for r in risky))


class BatfishDiff(unittest.TestCase):
    """8-19 — pybatfish 없이 되는 부분 (분류·비교)"""
    def setUp(self):
        sys.path.insert(0, os.path.join(LAB8, "tools"))
        import batfish_diff as BD
        self.BD = BD

    def test_classify_longest(self):
        m = model()
        self.assertEqual(self.BD.classify(m, "TN-WEB", "10.2.210.5"), "web")
        self.assertEqual(self.BD.classify(m, "TN-WEB", "8.8.8.8"), "internet")

    def test_svc_covers(self):
        f = self.BD.svc_covers
        self.assertTrue(f("tcp/1000-2000", "tcp/1500"))
        self.assertFalse(f("tcp/22", "udp/22"))
        self.assertTrue(f("ip", "udp/53"))

    def test_own_subnet_denied_before_external(self):
        """외부(any) 허용 줄보다 자기 서브넷 차단이 먼저 (Batfish 가 찾은 넓은 ACL)"""
        m = model()
        rules = C.leaf_rules(m, "TN-WEB", "web", m.epg_of_net("TN-WEB") and list(m.epg_of_net("TN-WEB"))[0])
        deny = next(i for i, r in enumerate(rules) if r["action"] == "deny" and r["dst"] == "10.2.210.0/24")
        ext = next(i for i, r in enumerate(rules) if r["dst"] == "any" and r["action"] == "permit")
        self.assertLess(deny, ext)


class Xdp(unittest.TestCase):
    """8-23 규칙 → XDP C"""
    def test_c_matches_rules(self):
        import render_xdp as RX
        m = M.Model(os.path.join(LAB8, "evpn_mh", "policy", "aci_mh.yml"))
        rules = C.leaf_rules(m, "TN-MH", "db", "MH-DB")
        src = RX.xdp_c(rules, "EPG-MH-DB", "00:00:22:22:33:33")
        self.assertEqual(src.count("hit("), len(rules) + 2)          # 규칙마다 + 끝 + 함수 정의
        self.assertIn("sp == 3306", src)                             # 응답 허용 (무상태)
        self.assertIn("0x00, 0x00, 0x22, 0x22, 0x33, 0x33", src)    # 게이트웨이 MAC 으로 가는 프레임만

    def test_icmp_type(self):
        import render_xdp as RX
        self.assertIn("it == 0", RX._cond(dict(src="10.0.0.0/24", dst="any", proto="icmp", icmp="echo-reply")))


class SrLinux(unittest.TestCase):
    """8-25 규칙 → SR Linux acl-filter"""
    def test_filter_matches_rules(self):
        import render_srl as RS
        m = M.Model(os.path.join(LAB8, "evpn_mh", "policy", "aci_mh.yml"))
        rules = C.leaf_rules(m, "TN-MH", "db", "MH-DB")
        L = RS.acl_filter(rules, "EPG-MH-DB")
        self.assertEqual(sum(1 for x in L if x.endswith((" action accept", " action drop"))), len(rules))
        self.assertIn("set / acl acl-filter EPG-MH-DB type ipv4 entry 20 match transport source-port value 3306", L)   # 응답 허용 (무상태)
        self.assertIn("set / acl acl-filter EPG-MH-DB type ipv4 entry 30 match ipv4 icmp type echo-reply", L)
        self.assertTrue(L[-1].endswith("action drop"))                        # 기본 차단
        self.assertFalse(any("prefix any" in x for x in L))                   # any 는 조건 없음

    def test_port_range(self):
        import render_srl as RS
        L = RS._ports("destination-port", (49152, 65535))
        self.assertEqual(L, ["match transport destination-port range start 49152",
                             "match transport destination-port range end 65535"])


class SrlFabric(unittest.TestCase):
    """8-25 ~ 8-29 생성기 (장비 없이)"""
    def setUp(self):
        sys.path.insert(0, os.path.join(LAB8, "srl"))

    def test_alert_rules_from_policy(self):
        import srl
        r = srl.alert_rules()
        self.assertIn('acl_filter_name="EPG-MH-WEB"}) != 8', r)        # web 필터 entry 수 = 정책 규칙 수
        self.assertIn('acl_filter_name="EPG-MH-DB"}) != 6', r)
        self.assertIn("L8FabricBgpDown", r)

    def test_underlay_mtu_and_timers(self):
        import srl
        s1, l1 = srl.spine_cfg(), srl.leaf_cfg("l1")
        self.assertIn("set / interface ethernet-1/49 subinterface 0 ip-mtu 9000", l1)   # 8-29
        self.assertFalse(any("system0 subinterface 0 ip-mtu" in x for x in l1))
        self.assertTrue(any("group underlay timers connect-retry 1" in x for x in s1))   # 2-A

    def test_dashboard_deny_selector(self):
        import srl
        web = [x for x in srl.entry_sel("deny") if "EPG-MH-WEB" in x][0]
        self.assertIn('entry_sequence_id=~"40|50|80"', web)              # deny 규칙 번호를 정책에서

    def test_mix_expect(self):
        import importlib
        import srl
        saved = (srl.LAB, srl.W, dict(srl.LEAF), dict(srl.HOSTS))
        try:
            mix = importlib.import_module("srl_mix")
            self.assertEqual(mix.expect(), [True, False, False, True, True, False, True])
        finally:
            srl.LAB, srl.W, srl.LEAF, srl.HOSTS = saved[0], saved[1], saved[2], saved[3]


class ClusterEpg(unittest.TestCase):
    """8-21 외부 EPG(k8s) → 파드 쪽 CNP"""
    def test_cnp_from_fabric_subnet(self):
        import render_k8s as K
        m = M.Model(os.path.join(LAB8, "evpn_mh", "policy", "aci_mh.yml"))
        [cnp] = K.cluster_policies(m, "TN-MH")
        self.assertEqual(cnp["spec"]["endpointSelector"]["matchLabels"], {"epg": "api"})
        cidrs = {c["cidr"] for r in cnp["spec"]["ingress"] for c in r.get("fromCIDRSet", [])}
        self.assertEqual(cidrs, {"10.10.100.0/24"})                   # web 만, db 는 없음
        ports = [p["port"] for r in cnp["spec"]["ingress"] for tp in r.get("toPorts", []) for p in tp["ports"]]
        self.assertEqual(ports, ["8080"])


class MultiSite(unittest.TestCase):
    """8-22 정책 하나 → 사이트별 리프 ACL"""
    def test_per_site(self):
        sys.path.insert(0, os.path.join(LAB8, "msite"))
        import ms
        _, summ = ms.acl_script(True)
        self.assertEqual({(lf, net) for lf, net, _, _ in summ},
                         {("a1", "MS-WEB"), ("b1", "MS-WEB"), ("a1", "MS-APP"), ("b1", "MS-DB")})
        plan = ms.probe_plan()
        cross_allowed = [p for p in plan if p["cross"] and p["exp"]]
        self.assertTrue(any(p["src"] == "p1" and p["dst"] == "d2" and p["port"] == 3306 for p in cross_allowed))


class ApicImport(unittest.TestCase):
    """8-34 가져오기 (APIC 없이): 계약 범위 풀기 · 포트 이름"""
    def setUp(self):
        sys.path.insert(0, os.path.join(LAB8, "tools"))

    def test_norm_https(self):
        import apic_impact as AI
        self.assertEqual(AI.norm("tcp/https"), "tcp/443")
        self.assertEqual(AI.norm("tcp (출발 https)"), "tcp (출발 443)")
        self.assertEqual(AI.norm("tcp/http"), "tcp/80")

    def test_scope_pairs(self):
        import apic_import as IM
        epg = lambda ap, n, c, p: dict(ap=ap, name=n, bd="bd", vrf="v", cons=c, prov=p)  # noqa: E731
        R = dict(name="X", ext={}, vzany={"cons": [], "prov": []},
                 epgs={f"{ap}-{n}": epg(ap, n, ["db"] if n == "Web" else [], ["db"] if n == "Db" else [])
                       for ap in ("a1", "a2") for n in ("Web", "Db")},
                 filters={"sql": [("tcp", (1433, 1433))]},
                 contracts={"db": dict(scope="application-profile", subjects=[dict(name="s", rev=True, filters=["sql"])])})
        self.assertEqual({(a, b) for a, b, *_ in IM.pairs(R, [])}, {("a1-Web", "a1-Db"), ("a2-Web", "a2-Db")})
        R["contracts"]["db"]["scope"] = "context"
        self.assertEqual(len({(a, b) for a, b, *_ in IM.pairs(R, [])}), 4)

    def test_ansible_vars(self):
        import apic_ansible as AN2
        V = AN2.to_vars(model())
        n = RA.count(RA.payload(model()))
        for k, cls in (("epgs", "fvAEPg"), ("entries", "vzEntry"), ("contracts", "vzBrCP"), ("subnets", "fvSubnet"),
                       ("epg_contracts", ("fvRsCons", "fvRsProv")), ("vzany", ("vzRsAnyToCons", "vzRsAnyToProv"))):
            want = n.get(cls, 0) if isinstance(cls, str) else sum(n.get(c, 0) for c in cls)
            if k == "epg_contracts":
                want -= len(V["extepg_contracts"])  # 외부 EPG 의 fvRsCons/Prov 도 같은 클래스
            self.assertEqual(len(V[k]), want, k)
        self.assertEqual(len(V["subject_filters"]), n.get("vzRsSubjFiltAtt", 0) + n.get("vzRsFiltAtt", 0))
        self.assertTrue(any(x["direction"] == "consumer_to_provider" and x["filter"] == "icmp-echo" for x in V["subject_filters"]))


if __name__ == "__main__":
    unittest.main()

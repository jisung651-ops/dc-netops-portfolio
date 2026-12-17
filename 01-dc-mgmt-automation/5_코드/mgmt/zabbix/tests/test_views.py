"""관제 화면(맵·대시보드) 자동 생성 시험 — 가짜 Zabbix API
"""
import os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import register as R
import views as V

CFG = R.load(os.path.join(HERE, "..", "zabbix.yml"))
TOPO = R.load(os.path.join(HERE, "..", "topology.yml"))
DASH = R.load(os.path.join(HERE, "..", "dashboard.yml"))
PLAN = R.build_plan(CFG, R.load(os.path.join(R.ROOT, "mfo", "inventory", "devices.yml")),
                    R.load(os.path.join(HERE, "..", "hosts_extra.yml")),
                    R.load(os.path.join(R.ROOT, "mgmt", "servers", "servers.yml")))
NAMES = {h["name"] for h in PLAN}


class Fake:
    """호스트·그룹·항목·맵·대시보드를 기억하는 가짜 Zabbix. reject 에 든 위젯 종류는 거부"""
    def __init__(self, reject=(), triggers=None):
        self.n, self.calls, self.reject = 100, [], set(reject)
        self.hosts = {n: str(i) for i, n in enumerate(sorted(NAMES | {"MFO"}), 1)}
        self.groups = {g: str(i) for i, g in enumerate(["Site A (서울)", "Site B (부산)", "NOC", "관리망", "DCI", "관리 서버",
                                                         "패브릭-스파인", "패브릭-리프", "패브릭-보더리프", "패브릭-BGW"], 500)}
        self.items = {(self.hosts["MFO"], "mfo.drift.count"): "900"}
        self.maps, self.dash, self.triggers = {}, {}, triggers or {}
    def call(self, m, p):
        self.calls.append((m, p)); self.n += 1
        if m == "host.get":
            return [{"hostid": i, "host": n} for n, i in self.hosts.items()]
        if m == "hostgroup.get":
            g = p["filter"]["name"][0]; return [{"groupid": self.groups[g]}] if g in self.groups else []
        if m == "item.get":
            k = (p["hostids"], p["filter"]["key_"]); return [{"itemid": self.items[k]}] if k in self.items else []
        if m == "item.create":
            self.items[(p["hostid"], p["key_"])] = str(self.n); return {"itemids": [str(self.n)]}
        if m == "image.get":
            return [{"imageid": "1", "name": "Cloud_(64)"}, {"imageid": "2", "name": "Switch_(64)"},
                    {"imageid": "3", "name": "Router_(64)"}, {"imageid": "4", "name": "Server_(64)"}]
        if m == "trigger.get":
            return self.triggers.get(p["hostids"], [])
        if m == "map.get":
            n = p["filter"]["name"][0]; return [{"sysmapid": self.maps[n]["id"]}] if n in self.maps else []
        if m in ("map.create", "map.update"):
            mid = p.get("sysmapid") or str(self.n); self.maps[p["name"]] = dict(p, id=mid); return {"sysmapids": [mid]}
        if m == "dashboard.get":
            n = p["filter"]["name"][0]; return [{"dashboardid": "77"}] if n in self.dash else []
        if m in ("dashboard.create", "dashboard.update"):
            bad = [w for pg in p["pages"] for w in pg["widgets"] if w["type"] in self.reject]
            if bad:
                raise RuntimeError(f"{m}: Invalid widget type {bad[0]['type']}")
            self.dash[p["name"]] = p; return {"dashboardids": ["77"]}
        return {}


class Maps(unittest.TestCase):
    def test_plan_counts(self):
        maps, warn = V.build_maps(TOPO, NAMES)
        self.assertEqual(warn, ["맵 B: 등록되지 않은 장비 B-LF-3 → 뺌"])          # ZTP 후보는 합류 뒤 등록 (12/01)
        maps, warn = V.build_maps(TOPO, NAMES | {"B-LF-3"})                   # 합류 뒤
        self.assertEqual(warn, [])
        self.assertEqual((len(maps["A"]["elements"]), len(maps["A"]["links"])), (15, 16))   # A 12대 + 관리 라우터·서버 (12/01 밤 2세대 전환: BVTEP·옛 BGW 링크 빠짐), DCI 구름 1 · 선 1 (12/03)
        self.assertEqual((len(maps["B"]["elements"]), len(maps["B"]["links"])), (20, 28))   # B-LF-3·링크 2, 외부망 안쪽 6 + 이중화 3 (12/01), 인터넷 구름 1 · 링크 2 + DCI 구름 1 · 링크 1 (12/03)
        self.assertEqual(maps["B"]["size"], {"width": 960, "height": 770})               # 12/03 외부망을 보더 위로 쌓아 세로를 늘림 (위젯이 맞춰 줄임)
        # 12/06 최종(사이트마다 라우터 1 + 방화벽 1): 실제 호스트 8 + 그림 요소 5(부산 방화벽 · 스위치 2 · 콘솔 서버 2). 링크 = 실제 8 - 감춘 6 + 새로 11
        self.assertEqual((len(maps["MGMT"]["elements"]), len(maps["MGMT"]["links"])), (13, 13))
        ov = maps["overview"]["links"]
        self.assertEqual(sorted((l["a"], l["b"]) for l in ov),
                         sorted([("A", "DCI-R1"), ("A", "DCI-R2"), ("B", "DCI-R1"), ("B", "DCI-R2"), ("MGMT", "A"), ("MGMT", "B")]))

    def test_every_doc_link_drawn(self):
        """세부설계 링크 표의 모든 링크가 어느 맵엔가 그려짐 (DCI 는 위 단)"""
        maps, _ = V.build_maps(TOPO, NAMES | {"B-LF-3"})
        drawn = {(l["a"], l["b"]) for m in maps.values() for l in m["links"]}
        hidden = {frozenset(p) for p in TOPO["submaps"]["MGMT"]["hide_links"]}      # 12/04 계획 장비가 사이에 들어가 감춘 직결선
        for l in TOPO["links"]:
            if l["kind"] == "dci" or frozenset((l["a"], l["b"])) in hidden:
                continue
            self.assertIn((l["a"], l["b"]), drawn, l)

    def test_planned_devices_marked(self):
        """12/04 없는 장비는 그림 요소(호스트 아님), 라벨에 괄호 없음. 12/06 실제 A = 서울 라우터 · NOC = 서울 방화벽, 전용선 = 실제 A–B 링크"""
        maps, warn = V.build_maps(TOPO, NAMES | {"B-LF-3"})
        els = maps["MGMT"]["elements"]
        planned = [e for e in els if e.get("image")]
        self.assertEqual(len(planned), 5)
        for e in els:
            self.assertNotIn("(", e["label"], e["label"])           # 괄호 설명 없이
        for e in planned:
            self.assertNotIn(e["id"], NAMES)
        real = {e["host"]: e for e in els if e.get("host") in ("MGMT-R-NOC", "MGMT-R-A", "MGMT-R-B")}
        self.assertEqual({k: v["label"] for k, v in real.items()},
                         {"MGMT-R-NOC": "MGMT-FW-SEOUL", "MGMT-R-A": "MGMT-R-SEOUL", "MGMT-R-B": "MGMT-R-B"})
        self.assertEqual(real["MGMT-R-NOC"].get("icon"), "firewall")
        self.assertIsNone(real["MGMT-R-A"].get("icon"))            # 라우터는 기본 아이콘
        by = {frozenset((l["a"], l["b"])): l for l in maps["MGMT"]["links"]}
        leased = by[frozenset(("MGMT-R-A", "MGMT-R-B"))]
        self.assertEqual(leased["kind"], "leased")                 # 서울–부산 전용선 = 실제 A–B 링크 (장애 표시 포트 칸 유지)
        self.assertEqual(leased["a_port"], "Et0/2")
        self.assertEqual(by[frozenset(("MGMT-R-NOC", "MGMT-R-A"))]["kind"], "inner")   # 서울 라우터–방화벽 = 실제 NOC–A 링크
        self.assertNotIn(frozenset(("MGMT-R-NOC", "MGMT-R-B")), by)   # NOC–B 직결(관리 링크 2)은 이 맵에서 감춤
        self.assertEqual({l["kind"] for l in by.values()}, {"leased", "vpn", "inner"})
        self.assertEqual(sum(1 for l in by.values() if l["kind"] == "vpn"), 1)         # 서울 방화벽 ↔ 부산 방화벽
        self.assertEqual(TOPO["styles"]["vpn"]["drawtype"], 4)                          # 백업 VPN 은 파선
        self.assertEqual(warn, [])

    def test_icon_kind(self):
        """12/03 역할 · 벤더별 아이콘: Site B 리프 · 보더 리프만 Arista"""
        want = {"A-SSP-1": "spine", "A-OLD-SP-1": "spine", "B-SP-2": "spine", "A-EVPN-LF-1": "leaf_cisco",
                "B-LF-3": "leaf_arista", "B-BL-1": "border_arista", "A-BGW-1": "bgw", "B-BGW-1": "bgw",
                "EXT-B-SW-3": "switch", "EXT-B-FW-1": "firewall", "EXT-B-RT-1": "router", "DCI-R2": "router",
                "MGMT-R-NOC": "router", "MGMT-SRV-CENTRAL": "server"}
        self.assertEqual({n: V.icon_kind(n) for n in want}, want)

    def test_cloud_image(self):
        """Site B 맨 위 인터넷 구름 = 그림 요소, 바깥 스위치 2대와 이어짐 (12/03)"""
        maps, _ = V.build_maps(TOPO, NAMES | {"B-LF-3"})
        cl = [e for e in maps["B"]["elements"] if e.get("image") == "MFO_cloud_internet"]
        self.assertEqual([e["image"] for e in cl], ["MFO_cloud_internet"])
        self.assertEqual(sorted(l["b"] for l in maps["B"]["links"] if l["a"] == cl[0]["id"]), ["EXT-B-SW-1", "EXT-B-SW-2"])

    def test_dci_cloud(self):
        """사이트 맵 BGW 위 DCI 구름 — 선에 BGW DCI 포트 2개 장애 조건 (12/03)"""
        maps, _ = V.build_maps(TOPO, NAMES | {"B-LF-3"})
        for site, bgw in (("A", "A-BGW-1"), ("B", "B-BGW-1")):
            d = [l for l in maps[site]["links"] if l["kind"] == "dci"]
            self.assertEqual([(l["b"], sorted(l["triggers"])) for l in d], [(bgw, [(bgw, "Ethernet1/3"), (bgw, "Ethernet1/4")])])

    def test_unknown_host_skipped(self):
        maps, warn = V.build_maps(TOPO, NAMES - {"A-NEW-LF-2"})
        self.assertEqual(len(maps["A"]["elements"]), 14)   # 장비 1대 빠짐 (DCI 구름 포함 15 → 14)
        self.assertTrue(any("A-NEW-LF-2" in w for w in warn))

    def test_link_trigger(self):
        topo = dict(TOPO, links=[dict(l) for l in TOPO["links"]])
        for l in topo["links"]:
            if (l["a"], l["b"]) == ("A-SSP-1", "A-OLD-SP-1"):
                l["a_port"] = "Ethernet1/1"
        api = Fake(triggers={})
        api.triggers[api.hosts["A-SSP-1"]] = [
            {"triggerid": "t10", "description": "Interface Ethernet1/10(): Link down"},
            {"triggerid": "t1", "description": "Interface Ethernet1/1(): Link down"}]
        warn = set()
        V.apply_views(api, CFG, topo, DASH, warn)
        a = api.maps["Site A (서울) 패브릭"]
        hooked = [l for l in a["links"] if l.get("linktriggers")]
        self.assertEqual([l["linktriggers"][0]["triggerid"] for l in hooked], ["t1"])   # 1/10 과 헷갈리지 않음
        self.assertTrue(any("장애 표시 연결" in w for w in warn))


class Dashboard(unittest.TestCase):
    def test_full(self):
        api, warn = Fake(), set()
        v = V.apply_views(api, CFG, TOPO, DASH, warn)
        self.assertEqual(v["maps"], 4)
        d = api.dash["MFO 통합 관제"]
        self.assertEqual([len(p["widgets"]) for p in d["pages"]], [8, 5, 5, 5])   # 1쪽: 숫자 4 + 맵 A·B + 장애 + 벌집 (12/01), 4쪽: SLA 없는 가짜 API 라 SLA 위젯 빠져 5 (12/02)
        # 사이트 간 지연 항목이 BGW 에 만들어져 1쪽 숫자 위젯이 연결됨
        rtt = [w for w in d["pages"][0]["widgets"] if w["name"].startswith("MFO 드리프트")][0]
        self.assertEqual([f["name"] for f in rtt["fields"]], ["itemid.0"])
        ov = [w for w in d["pages"][2]["widgets"] if w["type"] == "map"][0]          # 전체 토폴로지는 3쪽 (12/01)
        self.assertEqual(ov["fields"][0]["value"], api.maps["MFO 전체 토폴로지"]["id"])
        # 위 단 맵에 하위 맵 3개 아이콘
        self.assertEqual(sum(1 for s in api.maps["MFO 전체 토폴로지"]["selements"] if s["elementtype"] == 1), 3)

    def test_rejected_widget_dropped(self):
        api, warn = Fake(reject={"honeycomb"}), set()
        v = V.apply_views(api, CFG, TOPO, DASH, warn)
        d = api.dash["MFO 통합 관제"]
        self.assertEqual([len(p["widgets"]) for p in d["pages"]], [7, 5, 5, 5])
        self.assertEqual(v["widgets"], 22)
        self.assertTrue(any("honeycomb" in w for w in warn))

    def test_rerun_updates(self):
        api = Fake()
        V.apply_views(api, CFG, TOPO, DASH, set())
        V.apply_views(api, CFG, TOPO, DASH, set())
        self.assertEqual(sum(1 for m, _ in api.calls if m == "map.create"), 4)
        self.assertEqual(sum(1 for m, _ in api.calls if m == "map.update"), 4)
        self.assertEqual(sum(1 for m, _ in api.calls if m == "dashboard.create"), 1)


if __name__ == "__main__":
    unittest.main()

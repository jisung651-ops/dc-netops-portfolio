"""배포 전 · 후 상태 확인 시험 (12/02) — 출력 세기 · 감소 판단 · 재측정 — mfo/run test
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "lib")))
import health as H   # noqa: E402

NX_BGP = """Neighbor        V    AS    MsgRcvd    MsgSent   TblVer  InQ OutQ Up/Down  State/PfxRcd
172.16.1.61     4 65001        697        619      329    0    0 09:59:55 8
172.16.2.21     4 65002        765        604      317    0    0 09:55:20 12
172.16.2.22     4 65002        765        604      317    0    0 00:00:20 Idle
"""
NX_NVE = """Interface Peer-IP          State LearnType Uptime   Router-Mac
--------- ---------------  ----- --------- -------- -----------------
nve1      172.17.1.61      Up    CP        08:03:31 5000.0400.1b08
nve1      172.17.2.43      Down  CP        06:43:29 50bf.885b.f7b0
"""
EOS_BGP = """  B-SP-1   172.16.2.21 4 65002  2125  2394  0  0  1d08h Estab   26     26
  B-SP-2   172.16.2.22 4 65002  2123  2375  0  0  1d08h Active
"""


class Count(unittest.TestCase):
    def test_nxos(self):
        self.assertEqual(H.count("nxos", "evpn", NX_BGP), 2)
        self.assertEqual(H.count("nxos", "nve", NX_NVE), 1)
        self.assertEqual(H.count("nxos", "ospf", " 172.16.2.41  0 FULL/ -  1d05h 172.18.2.11 Eth1/1\n 172.16.2.42 0 INIT/ -"), 1)
        self.assertIsNone(H.count("nxos", "nve", None))

    def test_eos(self):
        self.assertEqual(H.count("eos", "evpn", EOS_BGP), 1)
        self.assertEqual(H.count("eos", "nve", "Total number of remote VTEPS:  5\n"), 5)


class Drops(unittest.TestCase):
    def test_drop_and_error(self):
        pre = {"A": {"ospf": 2, "evpn": 1, "nve": None}, "B": {"ospf": 3, "evpn": 2, "nve": 4}}
        post = {"A": {"ospf": 2, "evpn": 1, "nve": None}, "B": {"ospf": 3, "evpn": 1, "nve": "error"}}
        self.assertEqual(H.drops(pre, post), [("B", "evpn", 2, 1), ("B", "nve", 4, "error")])
        self.assertIn("B EVPN 세션 2→1", H.summary(H.drops(pre, post)))

    def test_flap_recovers_on_retry(self):
        pre = {"A": {"ospf": 2}}
        seq = [{"A": {"ospf": 1}}, {"A": {"ospf": 2}}]                     # 한 번 흔들렸다 돌아옴
        H_snap, H.snapshot = H.snapshot, lambda devs, u, p: seq.pop(0)
        try:
            post, dr = H.check([{"name": "A"}], pre, "u", "p", sleep=lambda s: None)
        finally:
            H.snapshot = H_snap
        self.assertEqual(dr, [])
        self.assertEqual(post["A"]["ospf"], 2)


if __name__ == "__main__":
    unittest.main()

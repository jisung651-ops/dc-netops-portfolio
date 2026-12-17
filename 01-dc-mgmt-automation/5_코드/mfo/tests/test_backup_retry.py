"""자동 점검에서 설정을 못 읽은 장비 처리 시험 (12/02) — 집계 · Zabbix 전송 · 10분 뒤 재시도 예약 — mfo/run test
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "console")))
sys.argv = sys.argv[:1]
import console as c   # noqa: E402

INV = {"devices": [{"name": "A-1", "site": "A"}, {"name": "A-2", "site": "A"}, {"name": "B-1", "site": "B"}]}


class BackupFailed(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self._send, self._inv = c.zbx_send, c.load_inv
        c.zbx_send = lambda v, key=None, more=None: self.sent.append((v, key, more)) or "ok"
        c.load_inv = lambda: INV
        c.retry.update(at=0, devices=None)

    def tearDown(self):
        c.zbx_send, c.load_inv = self._send, self._inv
        c.retry.update(at=0, devices=None)

    def job(self, op, site, devices=None):
        return {"action": "read", "operator": op, "steps": [{"devices": devices, "site": site}]}

    def test_hourly_failure_schedules_retry_per_site(self):
        j = self.job(c.AUTO_USER, {"A": {"state": "failed", "result": {"A-1": {"failed": 0}, "A-2": {"failed": 1}}},
                                   "B": {"state": "failed"}})          # B 는 사이트 컨트롤러 자체 실패 → B 장비 전부
        c.backup_failed(j)
        self.assertEqual(j["backup_failed"], ["A-2", "B-1"])
        self.assertEqual(self.sent[-1], (2, c.ZBX_KEY_BKFAIL, {c.ZBX_KEY_BKLIST: "A-2, B-1"}))
        self.assertEqual(c.retry["devices"], {"A": ["A-2"], "B": ["B-1"]})

    def test_retry_failure_does_not_retry_again(self):
        j = self.job(c.AUTO_USER + " (재시도)", {"A": {"state": "done", "result": {"A-2": {"failed": 0}}},
                                                 "B": {"state": "failed"}}, {"A": ["A-2"], "B": ["B-1"]})
        c.backup_failed(j)
        self.assertEqual(j["backup_failed"], ["B-1"])                 # 사이트 실패면 재시도 대상 장비만 셈
        self.assertEqual(self.sent[-1][0], 1)
        self.assertIsNone(c.retry["devices"])

    def test_all_ok_sends_zero(self):
        c.backup_failed(self.job(c.AUTO_USER, {"A": {"state": "done", "result": {"A-1": {"failed": 0, "unreachable": 0}}}}))
        self.assertEqual(self.sent[-1], (0, c.ZBX_KEY_BKFAIL, {c.ZBX_KEY_BKLIST: "-"}))
        self.assertIsNone(c.retry["devices"])

    def test_unreachable_counts_as_failed(self):
        c.backup_failed(self.job(c.AUTO_USER, {"A": {"state": "done", "result": {"A-1": {"unreachable": 1}}}}))
        self.assertEqual(self.sent[-1][0], 1)


if __name__ == "__main__":
    unittest.main()

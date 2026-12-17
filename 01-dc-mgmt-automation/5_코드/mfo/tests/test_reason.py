"""변경 사유 시험 (12/02) — 장비 적용 · 정책 변경은 사유 필수 — mfo/run test
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "console")))
sys.argv = sys.argv[:1]
import console as c   # noqa: E402


class Reason(unittest.TestCase):
    def test_required(self):
        for b in ({}, {"reason": ""}, {"reason": "   "}):
            with self.assertRaises(ValueError):
                c.need_reason(b)

    def test_clean(self):
        self.assertEqual(c.need_reason({"reason": " CHG-12 \t BGW 상한\n추가 "}), "CHG-12 BGW 상한 추가")
        self.assertEqual(len(c.need_reason({"reason": "가" * 300})), 100)

    def test_apply_job_needs_reason(self):
        inv = {"sites": {"A": {}, "B": {}}, "devices": []}
        old, c.load_inv = c.load_inv, lambda all_devices=False: inv
        try:
            with self.assertRaises(ValueError):
                c.start_job({"action": "deploy", "check": False}, "admin")      # 사유 없는 적용 → 거부 (작업 안 만듦)
            self.assertIsNone(c.active["job"])
        finally:
            c.load_inv = old


if __name__ == "__main__":
    unittest.main()

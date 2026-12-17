"""드리프트 줄 비교 (devconf.related / side_by_side) 시험 — 12/01"""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'lib'))
import devconf as D   # noqa: E402

WANT = """vlan 3301
  name TN-INTERLINK-L3VNI
  vn-segment 50301
vrf context TN-INTERLINK
  vni 50301
interface Vlan3301
  description TN-INTERLINK-L3VNI
  no shutdown
  vrf member TN-INTERLINK
interface nve1
  member vni 50301 associate-vrf
"""
RUN = """vlan 1,3301
vlan 3301
  name L3VNI-TN-INTERLINK
  vn-segment 50301
vlan 110
  name INTRA-SVC
vrf context TN-INTERLINK
  description INTER-SITE-L3-VRF
  vni 50301
interface Vlan3301
  description L3VNI-TN-INTERLINK
  no shutdown
  vrf member TN-INTERLINK
interface nve1
  no shutdown
  member vni 50301 associate-vrf
  member vni 10110
"""
PATS = [r'(^|\s)TN-INTERLINK(\s|$)', r'\b50301\b', r'[Vv]lan ?3301\b']


class T(unittest.TestCase):
    def test_only_related(self):
        r = [s for _, s, _ in D.related(RUN, PATS)]
        self.assertIn('vlan 3301', r)
        self.assertNotIn('vlan 110', r)                  # 다른 VLAN 은 안 나옴
        self.assertNotIn('member vni 10110', r)          # nve 안에서도 관련 줄만
        self.assertIn('interface nve1', r)               # 관련 줄의 부모는 문맥으로

    def test_marks(self):
        w, r = D.side_by_side(WANT, RUN, PATS)
        wm = {l.strip(): m for m, l in w}
        rm = {l.strip(): m for m, l in r}
        self.assertEqual(wm['name TN-INTERLINK-L3VNI'], '+')       # 장비에 없음
        self.assertEqual(wm['vn-segment 50301'], ' ')
        self.assertEqual(rm['name L3VNI-TN-INTERLINK'], '-')       # 정책에 없음
        self.assertEqual(rm['description INTER-SITE-L3-VRF'], '-')
        self.assertEqual(rm['vni 50301'], ' ')


if __name__ == '__main__':
    unittest.main()

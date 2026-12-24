"""8-24 FRR zebra 패치 — EVPN-MH 동기 neigh 를 표준 커널 비트(NTF_EXT_EXT_VALIDATED)로 보냄.

원인: FRR 이 들고 있는 include/linux/neighbour.h 는 Cumulus 커널용이라 NDA_EXT_FLAGS(=15) 에 NTF_E_MH_PEER_SYNC(0x02)를 싣는다.
표준 커널에서 15 는 NDA_FLAGS_EXT, 0x02 는 NTF_EXT_LOCKED(브리지 FDB 전용) → NLA_POLICY_MASK 검사에서 "reserved bit set".
커널 7.0 에는 이 용도의 NTF_EXT_EXT_VALIDATED(1<<2, "외부 제어 평면이 확인한 neigh — 지우지 않고 probe 만")가 있다.
사용: python3 apply_patch.py <frr 소스 폴더>
"""
import sys

p = sys.argv[1] + "/zebra/rt_netlink.c"
s = open(p).read()
head = '''#include "zebra/rt_netlink.h"'''
add = head + '''

/* lab8 8-24: upstream 커널(7.0 확인)의 EVPN-MH 동기 neigh 비트. FRR 의 NDA_EXT_FLAGS 는 upstream NDA_FLAGS_EXT 와 같은 번호 */
#ifndef NTF_EXT_EXT_VALIDATED
#define NTF_EXT_EXT_VALIDATED (1 << 2)
#endif
'''
assert head in s, "include 자리 못 찾음"
s = s.replace(head, add, 1)
old_tx = '''	if (ext) {
		if (!nl_attr_put(&req->n, datalen, NDA_EXT_FLAGS, &ext_flags,
				 sizeof(ext_flags)))
			return 0;
	}'''
new_tx = '''	if (ext) {
		/* lab8 8-24: Cumulus 비트(PEER_SYNC 0x02 = upstream LOCKED) 대신 upstream EXT_VALIDATED 로 */
		uint32_t kext = (ext_flags & NTF_E_MH_PEER_SYNC) ? NTF_EXT_EXT_VALIDATED : 0;

		if (!nl_attr_put(&req->n, datalen, NDA_EXT_FLAGS, &kext,
				 sizeof(kext)))
			return 0;
	}'''
assert s.count(old_tx) == 1, "보내는 쪽 자리 못 찾음"
s = s.replace(old_tx, new_tx)
old_rx = "			if (ext_flags & NTF_E_MH_PEER_SYNC)"
assert s.count(old_rx) == 1, "받는 쪽 자리 못 찾음"
s = s.replace(old_rx, "			if (ext_flags & (NTF_E_MH_PEER_SYNC | NTF_EXT_EXT_VALIDATED))")
open(p, "w").write(s)
print("패치 적용:", p)

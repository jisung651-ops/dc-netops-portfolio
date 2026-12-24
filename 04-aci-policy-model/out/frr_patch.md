# 8-24 FRR shim 원인 추적 → zebra 패치로 shim 제거

## 원인

| 단계 | 확인한 것 |
|---|---|
| 오류 문구 | `Extended Error: reserved bit set` 는 커널 공통 netlink 검사 `lib/nlattr.c` 의 `NLA_POLICY_MASK` 에서 나온다 |
| 검사 대상 | `net/core/neighbour.c`: `[NDA_FLAGS_EXT] = NLA_POLICY_MASK(NLA_U32, NTF_EXT_MASK)` |
| 커널이 받는 비트 | 6.8: `NTF_EXT_MANAGED`(1<<0) 만 · 7.0: `MANAGED` + **`NTF_EXT_EXT_VALIDATED`(1<<2)** ("외부 제어 평면이 확인한 neigh — 지우지 않고 probe 만") |
| FRR 10.7.1 이 보내는 것 | 자체 `include/linux/neighbour.h`(Cumulus 커널용)의 `NDA_EXT_FLAGS` = 15 = 표준 `NDA_FLAGS_EXT` 와 같은 번호, 값 `NTF_E_MH_PEER_SYNC` = **0x02** |
| 충돌 | 표준 커널에서 0x02 는 `NTF_EXT_LOCKED`(브리지 FDB 전용) → 마스크 밖 → 거부. 동기 neigh(SET_STATIC) 만 0x02 를 실어서 동기 항목만 실패 |
| FRR 쪽 기록 | 이슈 #15253 (2024-01, 같은 증상) — 활동 없어 자동 종료, 2025-03 "아직 문제" 댓글. master 에도 미수정 (12/24 확인) |

## 패치 (`frr_patch/frr-evpn-mh-ext-validated.patch`, zebra/rt_netlink.c 15줄)

- 보낼 때: `NTF_E_MH_PEER_SYNC` 면 `NTF_EXT_EXT_VALIDATED`(1<<2) 로 바꿔 싣는다
- 받을 때: `NTF_EXT_EXT_VALIDATED` 도 동기 항목(dp_static)으로 알아본다
- 빌드: 서버 B 에서 FRR 10.7.1 소스(+FRR 공식 저장소 libyang3) → zebra 만 (`--with-pkg-extra-version=-l8`), 서버 A `/root/l8frr/`

## 결과 (서버 A, 커널 7.0.0-56, shim 없이)

| 시험 | FRR 10.7.1 그대로 | 패치한 zebra |
|---|---|---|
| zebra 의 커널 거부 (`reserved bit set`) | 2건 (다른 실행 10건) | **0건** (zebra 4개 전부) |
| l2 의 h1 neigh | 없음 | `REACHABLE proto zebra` (FRR arp-cache: local, Flags X = peer-proxy) |
| h2→h1 TCP 흐름 40개 (l3 L4 해시) | 29/40 (8-13: 22/40) | **40/40** |
| ES 링크 끊김 h2→h1 ping 300개 (l1 · l2) | 8-11 은 shim 으로 0 · 3 손실 | **0 · 1 손실 (shim 없음)** |

- 커널 6.8 은 새 비트를 모르므로 이 패치로도 거부된다 (7.0 처럼 `NTF_EXT_EXT_VALIDATED` 가 있는 커널에서만).
- 올바른 upstream 수정은 커널 기능을 확인해 비트를 고르는 것이다 (지원 안 하면 기존처럼 보내거나 확장 플래그를 빼고 경고).
- 사용: `python evpn_mh/mh.py up --no-shim --patched-zebra` → `python evpn_mh/mh.py sync-test`

# 8-11 EVPN 멀티호밍(ESI) — 리눅스 미니 패브릭 실측

장소: 관리 서버 A(10.99.34.112) 안 netns 6개. FRR 10.7.1 (deb.frrouting.org 공식 저장소), 커널 6.8.0-53.
명령: `python evpn_mh/mh.py up | status | shim | failover | acl | down`

```
        mh-s1 (스파인 · iBGP EVPN RR · OSPF)
       /    |    \
   mh-l1  mh-l2  mh-l3        L2VNI 10100(MH-WEB) · 10200(MH-DB), 대칭 IRB L3VNI 50900, Anycast GW
      \    /       |
      mh-h1(bond)  mh-h2      h1 = l1·l2 에 LACP 이중 연결 = ES 1 (타입 3, es-sys-mac 44:38:39:ff:00:01)
```

번호 규칙은 lab5 와 같게 했다: VNI = 10000 + VLAN, L3VNI 50900, 테넌트 TN-MH (`policy/tenants.yml`).

## 1. 컨트롤 플레인 — 정상

| 확인 | 결과 |
|---|---|
| BGP EVPN (s1 RR) | l1·l2·l3 세션 모두 Established |
| ES 1 | l1·l2 모두 `LR up`, DF = l1 / non-DF = l2 (preference 알고리즘) |
| type-1 (EAD per-ES · per-EVI) | l3 가 l1·l2 에서 4개 받음 (ESI-label 포함) |
| type-4 (ES) | l1·l2 서로 받음 |
| type-2 h1 MAC+IP | l1 이 ESI 붙여 광고, l2 는 `ND:Proxy` 로 같은 경로 광고 |
| l3 의 h1 경로 | `10.10.100.11/32` ECMP → VTEP 10.250.255.1 · .2 (nhid 그룹) |
| h1 LACP | 두 링크 같은 Aggregator, Partner MAC = es-sys-mac (두 리프가 한 스위치처럼 보임) |

## 2. 데이터 평면 — 커널 한계 1개를 보정해서 통함

| 증상 | 원인 (실측) |
|---|---|
| h2↔h1 양방향 100% 손실 | l3 가 ECMP 로 l2 를 고르면 l2 커널에 h1 ARP 가 없음 (`FAILED`) |
| l2 에 ARP 가 없는 이유 | zebra 가 동기 neigh 를 넣을 때 `RTM_NEWNEIGH … Extended Error: reserved bit set` — 커널 6.8 이 FRR 이 보내는 확장 플래그 비트를 모름 |
| 넣어 보니 중복 응답(DUP) | l2 FDB 에 zebra 가 넣은 `vlan 1` 항목만 있어 vlan 0 조회 실패 → 미지 유니캐스트로 퍼져 l1 을 거쳐 한 번 더 도착 |

보정 (`mh.py shim`): 두 ES 리프에서 FRR 이 아는 h1 ARP 를 커널에 `nud noarp` 로, MAC 을 `hb1` vlan 0 static FDB 로 넣는다.
커널이 동기 플래그를 지원하면 필요 없는 것으로, 장비(Cumulus·NX-OS)는 이 동기를 자체로 한다.
서버 A 에 HWE 커널 7.0 후보가 있지만 mfo-site · zabbix-proxy 가 도는 서버라 재부팅은 하지 않았다.

보정 후: h2→h1 20/20, h1→h2 20/20, 중복 없음.

## 3. ESI failover (50ms 간격 ping 300개, h2 → h1)

| 끊은 링크 | 손실 | 끊긴 뒤 ES |
|---|---|---|
| l1 ↔ h1 | **0 / 300** | l1 `down`, 남은 VTEP 10.250.255.2 |
| l2 ↔ h1 | **3 / 300 (약 150ms)** | l2 `down`, 남은 VTEP 10.250.255.1 |

복구 뒤 두 경우 모두 ES `up`, ping 정상. 흐름이 지나던 쪽(l2)을 끊었을 때만 잠깐 끊김 → type-1 철회 후 l3 가 남은 VTEP 으로 돌림.
비교: lab5 의 vPC 는 peer-link·keepalive 가 필요하지만 ESI 는 두 리프 사이 링크 없이 BGP 경로만으로 같은 일을 한다.

## 4. lab8 계약 → 리프 ACL (상태 없음) 집행

같은 계산기(`compile.leaf_rules` → `render_host.iptables_stateless`)로 `aci_mh.yml` 계약(web→db: mysql 3306 + icmp)을 리프에 넣었다.

| 통신 | 계약 | ACL 없이 | 리프 ACL |
|---|---|---|---|
| h1(web) → h2(db) tcp/3306 | 허용 | 통함 | 통함 |
| h1 → h2 tcp/8080 | 차단 | 통함 | **막힘** |
| h1 → h2 icmp | 허용 | 통함 | 통함 |
| h2(db) → h1 tcp/80 | 차단 | 통함 | **막힘** |
| h2 → h1 icmp (provider 가 먼저) | 차단 | 통함 | **막힘** |

5/5 일치. l3 카운터: 응답 tcp spt 3306 3개, echo-reply 2개 허용, "VRF 안 다른 EPG" 차단 4개.

찾은 것: SVI 가 VRF(l3mdev)에 묶이면 `FORWARD -i br100` 은 안 걸린다(카운터 0, 들어온 인터페이스가 `vrf-t` 로 보임).
SVI 들어오는 방향은 `mangle PREROUTING -i <SVI>` 에서 잡힌다 → `iptables_stateless(..., table="mangle")` 추가.
가상 스위치(vEOS·N9Kv)가 못 하던 "리프 ACL 집행"을 리눅스 리프에서는 확인한 셈.

## 5. 정리 상태

- 서버 A: FRR 10.7.1 패키지(공식 저장소, frr 서비스는 꺼 둠), bridge-utils · ifenslave · tcpdump 설치.
- 미니 패브릭은 시험 뒤 `mh.py down` 으로 지움 (netns · FRR 프로세스 · /etc/frr/{s1,l1,l2,l3}). 다시 할 땐 `up` → `shim`.

## 8-13 커널 7.0 으로 올리면 shim 이 필요 없어질까 → 아니다
서버 A 에 HWE 커널(`linux-generic-hwe-24.04`, 7.0.0-56)을 설치하고 재부팅했다. mfo-site·zabbix-proxy·snmpd 는 부팅 뒤 정상.

| 확인 | 커널 6.8 | 커널 7.0 |
|---|---|---|
| zebra 동기 neigh 설치 | `Extended Error: reserved bit set` | **같은 오류 그대로** (journal 2건) |
| l2 의 h1 neigh (보정 없이) | FAILED | INCOMPLETE (l2 가 직접 ARP 해도 응답 못 받음) |
| h2→h1 TCP 흐름 40개 (l3 L4 해시, 보정 없이) | — | **22/40** (l2 로 간 흐름 실패) |
| 같은 시험, shim 적용 | — | **40/40** |

- 원인은 커널 버전이 아니라 FRR 10.7 이 보내는 동기 neigh 메시지 쪽이다. 그래서 shim 은 계속 필요하다.
- l2 가 스스로 ARP 를 풀지 못하는 이유: l1·l2 가 anycast GW MAC 을 함께 쓴다. h1 의 ARP 응답은 bond 해시(MAC 기준)에 따라 한쪽 링크(이번엔 l1)로만 간다. 그래서 이웃 리프 동기화(type-2 + MH sync)가 꼭 필요하고, ESI 멀티호밍에서 sync neigh 가 하는 일이 바로 이것이다.
- 기본 ECMP 해시(L3)에서는 흐름이 한 리프로만 가서 우연히 20/20 이 나올 수 있다. 실패를 보려면 여러 흐름으로 시험해야 한다.

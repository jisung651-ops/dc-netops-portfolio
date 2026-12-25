# 8-6 이어서: APIC 가 계약을 리프 규칙으로 바꾼 결과 (DevNet ACI Simulator Always-On)

| 항목 | 값 |
|---|---|
| APIC | 6.1(4h) · 리프 2 (101 · 102) · 스파인 1 (시뮬레이터) |
| 보낸 것 | `apic_push.py --apply` 객체 115개 → 다시 읽어 정책과 **일치** |
| 배치 | LAB8_ 접근 정책 새로 만듦 (VLAN 3900~3949), EPG 6개를 리프 101 · 102 eth1/40 에 정적 경로 |
| 상태 점수 · 오류 | 배치 전 {'LAB8-TN-3TIER': {'health': '100', 'faults': []}, 'LAB8-TN-DAEHAN-PAY': {'health': '100', 'faults': []}, 'LAB8-TN-WEB': {'health': '100', 'faults': []}} → 배치 후 {'LAB8-TN-3TIER': {'health': '96', 'faults': []}, 'LAB8-TN-DAEHAN-PAY': {'health': '96', 'faults': []}, 'LAB8-TN-WEB': {'health': '96', 'faults': []}} |

## 리프 101 zoning rule (LAB8 VRF 만, 30줄)

| VRF | 출발 | 도착 | 필터 | 동작 | 우선순위 |
|---|---|---|---|---|---|
| LAB8-TN-3TIER | any | any | any | deny,log | any_any_any |
| LAB8-TN-3TIER | any | any | icmp | permit | any_any_filter |
| LAB8-TN-3TIER | any | any | arp | permit | any_any_filter |
| LAB8-TN-3TIER | any | (pcTag 15) | any | deny,log | any_vrf_any_deny |
| LAB8-TN-3TIER | app | db | tcp/3306 | permit | fully_qual |
| LAB8-TN-3TIER | app | web | tcp (출발 8080) | permit | fully_qual |
| LAB8-TN-3TIER | db | app | tcp (출발 3306) | permit | fully_qual |
| LAB8-TN-3TIER | web | app | tcp/8080 | permit | fully_qual |
| LAB8-TN-3TIER | any | BD:T3-APP | any | permit | src_dst_any |
| LAB8-TN-3TIER | any | BD:T3-DB | any | permit | src_dst_any |
| LAB8-TN-3TIER | any | BD:T3-WEB | any | permit | src_dst_any |
| LAB8-TN-DAEHAN-PAY | any | any | any | deny,log | any_any_any |
| LAB8-TN-DAEHAN-PAY | any | any | arp | permit | any_any_filter |
| LAB8-TN-DAEHAN-PAY | any | (pcTag 15) | any | deny,log | any_vrf_any_deny |
| LAB8-TN-DAEHAN-PAY | db | web | tcp (출발 3306) | permit | fully_qual |
| LAB8-TN-DAEHAN-PAY | db | web | icmp echo-rep | permit | fully_qual |
| LAB8-TN-DAEHAN-PAY | web | db | icmp echo | permit | fully_qual |
| LAB8-TN-DAEHAN-PAY | web | db | tcp/3306 | permit | fully_qual |
| LAB8-TN-DAEHAN-PAY | any | BD:PAY-DB | any | permit | src_dst_any |
| LAB8-TN-DAEHAN-PAY | any | BD:PAY-WEB | any | permit | src_dst_any |
| LAB8-TN-WEB | any | any | any | deny,log | any_any_any |
| LAB8-TN-WEB | any | any | arp | permit | any_any_filter |
| LAB8-TN-WEB | any | (pcTag 15) | any | deny,log | any_vrf_any_deny |
| LAB8-TN-WEB | VRF:TN-WEB | web | icmp echo | permit | fully_qual |
| LAB8-TN-WEB | VRF:TN-WEB | web | tcp/http, tcp/https | permit | fully_qual |
| LAB8-TN-WEB | VRF:TN-WEB | web | udp (출발 dns) | permit | fully_qual |
| LAB8-TN-WEB | web | (pcTag 15) | icmp echo-rep | permit | fully_qual |
| LAB8-TN-WEB | web | (pcTag 15) | tcp (출발 http), tcp (출발 https) | permit | fully_qual |
| LAB8-TN-WEB | web | (pcTag 15) | udp/dns | permit | fully_qual |
| LAB8-TN-WEB | any | BD:WEB-SVC | any | permit | src_dst_any |

## 리프 102 zoning rule (LAB8 VRF 만, 30줄)

| VRF | 출발 | 도착 | 필터 | 동작 | 우선순위 |
|---|---|---|---|---|---|
| LAB8-TN-3TIER | any | any | any | deny,log | any_any_any |
| LAB8-TN-3TIER | any | any | arp | permit | any_any_filter |
| LAB8-TN-3TIER | any | any | icmp | permit | any_any_filter |
| LAB8-TN-3TIER | any | (pcTag 15) | any | deny,log | any_vrf_any_deny |
| LAB8-TN-3TIER | app | db | tcp/3306 | permit | fully_qual |
| LAB8-TN-3TIER | app | web | tcp (출발 8080) | permit | fully_qual |
| LAB8-TN-3TIER | db | app | tcp (출발 3306) | permit | fully_qual |
| LAB8-TN-3TIER | web | app | tcp/8080 | permit | fully_qual |
| LAB8-TN-3TIER | any | BD:T3-APP | any | permit | src_dst_any |
| LAB8-TN-3TIER | any | BD:T3-DB | any | permit | src_dst_any |
| LAB8-TN-3TIER | any | BD:T3-WEB | any | permit | src_dst_any |
| LAB8-TN-DAEHAN-PAY | any | any | any | deny,log | any_any_any |
| LAB8-TN-DAEHAN-PAY | any | any | arp | permit | any_any_filter |
| LAB8-TN-DAEHAN-PAY | any | (pcTag 15) | any | deny,log | any_vrf_any_deny |
| LAB8-TN-DAEHAN-PAY | db | web | tcp (출발 3306) | permit | fully_qual |
| LAB8-TN-DAEHAN-PAY | db | web | icmp echo-rep | permit | fully_qual |
| LAB8-TN-DAEHAN-PAY | web | db | icmp echo | permit | fully_qual |
| LAB8-TN-DAEHAN-PAY | web | db | tcp/3306 | permit | fully_qual |
| LAB8-TN-DAEHAN-PAY | any | BD:PAY-DB | any | permit | src_dst_any |
| LAB8-TN-DAEHAN-PAY | any | BD:PAY-WEB | any | permit | src_dst_any |
| LAB8-TN-WEB | any | any | any | deny,log | any_any_any |
| LAB8-TN-WEB | any | any | arp | permit | any_any_filter |
| LAB8-TN-WEB | any | (pcTag 15) | any | deny,log | any_vrf_any_deny |
| LAB8-TN-WEB | VRF:TN-WEB | web | tcp/http, tcp/https | permit | fully_qual |
| LAB8-TN-WEB | VRF:TN-WEB | web | udp (출발 dns) | permit | fully_qual |
| LAB8-TN-WEB | VRF:TN-WEB | web | icmp echo | permit | fully_qual |
| LAB8-TN-WEB | web | (pcTag 15) | tcp (출발 http), tcp (출발 https) | permit | fully_qual |
| LAB8-TN-WEB | web | (pcTag 15) | icmp echo-rep | permit | fully_qual |
| LAB8-TN-WEB | web | (pcTag 15) | udp/dns | permit | fully_qual |
| LAB8-TN-WEB | any | BD:WEB-SVC | any | permit | src_dst_any |

## 정책 계약 ↔ 리프 규칙

| 계약 | 소비 → 제공 | 정책 포트 | 리프 규칙(정방향 · 역방향) |
|---|---|---|---|
| TN-DAEHAN-PAY/web-to-db | web → db | tcp/3306, icmp | icmp echo; tcp/3306 · icmp echo-rep; tcp (출발 3306) |
| TN-WEB/inet-to-web | 외부:internet → web | tcp/80,443, icmp | icmp echo; tcp/http, tcp/https; udp (출발 dns) · icmp echo-rep; tcp (출발 http), tcp (출발 https); udp/dns |
| TN-WEB/web-to-dns | web → 외부:internet | udp/53 | icmp echo-rep; tcp (출발 http), tcp (출발 https); udp/dns · icmp echo; tcp/http, tcp/https; udp (출발 dns) |
| TN-3TIER/web-to-app | web → app | tcp/8080 | tcp/8080 · tcp (출발 8080) |
| TN-3TIER/app-to-db | app → db | tcp/3306 | tcp/3306 · tcp (출발 3306) |
| TN-3TIER/any-icmp | any(vzAny) → any(vzAny) | icmp | arp; icmp · arp; icmp |

## 해석

| 관찰 | 내용 |
|---|---|
| 계약 6개 | 모두 리프 규칙으로 나타남. 정책에 없는 permit 은 시스템 기본(arp · BD 서브넷 · VRF 기본 deny)뿐 |
| 무상태 + 역방향 | ACI 도 `web→db tcp/3306` 에 `db→web tcp 출발 3306` 을 짝으로 만듦 (reverse filter ports). 8-1 의 `compile.leaf_rules` 가 만드는 스위치 ACL 과 같은 방식 |
| 0.0.0.0/0 외부 EPG | 자기 pcTag(32770)를 쓰지 않음 → 나가는 쪽 도착 = pcTag 15, 들어오는 쪽 출발 = VRF pcTag. 그래서 TN-WEB 의 두 계약(inet-to-web · web-to-dns)이 같은 EPG 쌍 줄에 섞여 보임 |
| icmp 방향 | 계약의 icmp 는 소비 → 제공 `icmp echo`, 제공 → 소비 `icmp echo-rep` 로 나눔 (주제 `icmp` 의 vzInTerm · vzOutTerm). 필터 하나(reverse filter ports)로 두면 역방향도 icmp 전체라 반대쪽 ping 까지 열림 (8-32 에서 발견) |
| vzAny | `any-icmp` 는 EPG 쌍마다가 아니라 VRF 전체 한 줄 `any any icmp` (any_any_filter) → TCAM 절약 |
| 기본 차단 | VRF 마다 `any any deny,log` + `any → pcTag 15 deny` 가 맨 뒤 — 정책 파일의 `mode: whitelist` 와 같음 |
| 상태 점수 100 → 96~97 | 우리 정책 오류가 아님: 시뮬레이터가 EPG 마다 같은 가짜 호스트(10.193.101.40 등)를 넣어 IP 중복(F3083) · 드롭률 경고(F110344) |

# 8-12 서비스 그래프 PBR 실제 집행 (리눅스 리프)

8-4 에서 vEOS·N9Kv 는 PBR 설정을 받기만 하고 실제로 돌리지 않았다. 그래서 8-11 미니 패브릭(서버 A, FRR 10.7)에 서비스 BD 와 방화벽을 붙여 실제 경로로 확인했다.

## 구성
| 항목 | 값 |
|---|---|
| 서비스 BD | MH-SVC VLAN 250 · VNI 10250 · GW 10.10.250.1/24 (모든 리프, anycast) |
| 방화벽 | `mh-fw` 10.10.250.10 (l3 에 연결), 상태 기반 iptables: 응답 · web→db 3306 새 연결 · ping 만 허용 |
| 정책 | `evpn_mh/policy/aci_mh.yml` `service_graphs: fw-web-db` (계약 web-to-db) |
| 규칙 계산 | 8-4 와 같은 `render_switch.sg_rules` → `render_host.pbr_linux` |
| 리프 집행 | `mangle PREROUTING -i br100`(가는 길) · `-i br200`(오는 길) 에서 MARK 0x64 → `ip rule iif <SVI> fwmark 0x64 lookup 1100` (pref 900, VRF 규칙 1000 앞) → 표 1100 기본 경로 = 방화벽 |

가는 길과 오는 길 모두 방화벽을 지나야 상태 기반 방화벽이 응답을 통과시킨다 (ACI PBR 의 대칭 조건과 같음).

## 결과 (`python evpn_mh/mh.py pbr`)
| 확인 | PBR 없이 | PBR 적용 |
|---|---|---|
| h1→h2 ping TTL | 62 | **60** (방화벽 + 리프 재라우팅 두 번 더) |
| l1 `ip route get … mark 0x64` | VRF 표 → l3 VTEP | **표 1100 → 10.10.250.10 dev br250** |
| h1→h2 tcp/3306 | 통함 (방화벽 0) | 통함, 방화벽 **새 연결 1 · 응답 10** |
| 방화벽 conntrack | — | `src=10.10.100.11 dport=3306 … [ASSURED]` (양방향 봄) |
| 방화벽이 3306 을 막으면 | — | **3306 막힘, ping 은 통함** → 실제로 방화벽 경로 |
| h1→h2 tcp/8080 (그래프 대상 아님) | 통함 | 통함, 방화벽 카운터 변화 없음 (돌리지 않음) |

리프 ACL(8-11) + PBR 함께 (`mh.py pbr-acl`): 5 시험 모두 계약과 일치 (3306·ping 허용, 8080·역방향 tcp/80·역방향 ping 차단). 허용된 트래픽만 방화벽을 거침 (새 연결 1 · ping 1 · 응답 8, 차단 0).

## 실측에서 나온 함정
| 함정 | 증상 | 해결 |
|---|---|---|
| **표시가 VXLAN 바깥 패킷에 남음** | 방화벽에 0 패킷. l2 `vx10250` 에서 VXLAN 안에 VXLAN 이 계속 싸임 | 같은 netns 안에서 캡슐화하면 skb mark 가 그대로라 언더레이 경로 찾기도 PBR 표를 탐 → `ip rule` 에 **`iif <SVI>`** 조건 |
| 한쪽만 돌림 (비대칭) | 오는 길만 방화벽을 지나자 방화벽이 응답 6개를 "그 밖 = 차단" | 가는 길·오는 길 SVI 둘 다 규칙 (`sg_rules` 의 FWD·REV) |
| MARK 와 ACL 순서 | mangle 에서 ACL 체인의 ACCEPT 는 표 순회를 끝냄 | PBR 체인을 `-I PREROUTING 1` 로 맨 앞에 (MARK 는 끝내지 않음) |
| 방화벽 같은 포트로 되돌려 보냄 | ICMP redirect 가능 | 방화벽 `send_redirects=0` |

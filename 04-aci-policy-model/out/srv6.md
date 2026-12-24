# 8-14 SRv6 L3VPN 미니 코어 (VXLAN EVPN 과 비교)

서버 A netns, FRR 10.7.1, 커널 7.0. `python srv6/sr.py up | status | compare | te | down`

```
          sr-p1 (fc00:0:11::/48)
   metric 10 /     \ metric 10
  sr-pe1            sr-pe2        PE: VRF vrf-t, BGP IPv4 VPN + SRv6 SID (End.DT4)
   metric 100\     / metric 100   언더레이: IS-IS IPv6 + SRv6 locator 광고
          sr-p2 (fc00:0:12::/48)
  sr-ce1 10.20.1.10        sr-ce2 10.20.2.10
```

## 제어 평면
| 확인 | 결과 |
|---|---|
| IS-IS | pe1 이웃 2 (p1·p2) Up, 각 노드 locator /48 을 IS-IS 로 광고 |
| SID | pe1 `fc00:0:1:1::` = End.DT4 vrftable 1001, 링크마다 End.X 자동 |
| BGP IPv4 VPN | `10.20.2.0/24 … sid=fc00:0:2:: sid_structure=[32,16,16,0]` (MPLS 레이블 대신 SID) |
| pe1 커널 | `10.20.2.0/24 encap seg6 mode encap segs 1 [ fc00:0:2:1:: ] via … dev e1` |
| P 노드 | VPN 경로 0개, IPv6 locator 경로만 (VXLAN 스파인과 같이 테넌트 상태 없음) |
| ce1 → ce2 | 0% 손실 |

## 헤더 비교 (p1→pe2 링크, ce1→ce2 ping, 안쪽 IPv4 128바이트)
| | SRv6 (이번 실측) | VXLAN (8-11) |
|---|---|---|
| 바깥 헤더 | IPv6 40 + SRH 24 = **64바이트** (`next-header Routing (43)`, `segleft=0`) | IPv4 20 + UDP 8 + VXLAN 8 + 안쪽 이더넷 14 = **50바이트** |
| 바깥 목적지 | 상대 PE 의 **SID** `fc00:0:2:1::` (주소 자체가 "VRF 로 풀어라" 명령) | 상대 VTEP 주소 + VNI |
| 프로토콜 수 | IPv6 하나 (언더레이 = 오버레이) | IPv4 + UDP + VXLAN |
| 경로 지정 | SRH 세그먼트 목록 (아래) | 없음 (ECMP 만) |

FRR 은 세그먼트 1개여도 SRH 를 붙인다 (H.Encaps). 축약 모드(H.Encaps.Red)나 uSID 를 쓰면 40바이트로 줄어 VXLAN 보다 작아진다.

## 트래픽 엔지니어링 (`sr.py te`)
IGP 최단 경로는 p1 (metric 20 < 200). pe1 VRF 에 ce2 호스트 경로 하나만 세그먼트 목록으로 바꿨다.

| | 경로 | 실측 |
|---|---|---|
| 기본 | pe1 → p1 → pe2 | p1 링크 3개, p2 링크 0개 |
| TE | `encap seg6 mode encap segs 2 [ fc00:0:12:e:: fc00:0:2:1:: ]` (p2 End → pe2 End.DT4) | **p2 링크에 SRH 2개 세그먼트 패킷** (`last-entry=1 … [1]fc00:0:12:e::`), 0% 손실 |

p2 에는 End SID 하나만 넣었다 (`seg6local action End`). 가운데 노드에 상태를 두지 않고 출발 PE 에서만 경로를 정한다 (SR-TE). 응답은 지정하지 않아 IGP 최단(p1)으로 돌아옴.

## 실측에서 나온 함정
| 함정 | 증상 | 해결 |
|---|---|---|
| rp_filter | SRH 패킷이 pe2 까지 오지만 ce2 로 안 나감. 오류 카운터에도 안 잡힘 | End.DT4 로 풀린 IPv4 는 vrf-t 로 들어오는데 역경로의 출구가 VRF 밖 언더레이(e1)라 역경로 검사에서 버림 → PE `rp_filter=0` |
| `net.vrf.strict_mode=1` | 없으면 End.DT4 vrftable 설치 실패 | PE netns 에서 켬 |
| `seg6_enabled` | 인터페이스마다 켜야 SRH 패킷을 받음 | 모든 인터페이스 1 |

# 8-22 Multi-Site — 정책 하나로 두 사이트 리프 ACL, 사이트 간 계약 실측

- 서버 A netns: 사이트1(AS 65101: 스파인 ms-s1 · 리프 ms-a1) ↔ IPN ↔ 사이트2(AS 65102: ms-s2 · ms-b1), FRR 10.7
- 사이트 간: 스파인끼리 eBGP EVPN (next-hop 그대로) → 리프 VTEP 끼리 직접 VXLAN. web EPG 는 두 사이트에 L2 확장 (같은 게이트웨이)
- 정책: `msite/policy/aci_ms.yml` 한 파일 → 리프마다 **그 사이트에 있는 네트워크만** ACL 생성

## 사이트별로 만들어진 리프 ACL

| 리프 | 사이트 | 네트워크 | EPG | 규칙 수 |
|---|---|---|---|---|
| ms-a1 | S1 | MS-WEB | web | 7 |
| ms-b1 | S2 | MS-WEB | web | 7 |
| ms-a1 | S1 | MS-APP | app | 9 |
| ms-b1 | S2 | MS-DB | db | 7 |

## 결과

| 단계 | 기대값 일치 | 계약 위반 | 비고 |
|---|---|---|---|
| ACL 없음 | - | - | 36/36 통함 (연결 확인) |
| 두 사이트 리프 ACL | **36/36** | 0 | 사이트 간 허용 흐름 10개 통함 |
| DCI 끊김 (IPN 사이트1 쪽) | - | 0 | 사이트 안 허용 2/2 유지, 사이트 간 허용 0/10 |

- DCI 다시 연결 → 사이트1 app → 사이트2 db (ping, 계약 app-to-db) 회복까지 **17.0초**

## 흐름별 (ACL 단계)

| 출발 | 도착 | 사이트 | 서비스 | 계약 | 기대 | ACL 없음 | ACL | DCI 끊김 |
|---|---|---|---|---|---|---|---|---|
| w1 | p1 | S1→S1 | tcp/8080 | web-to-app | 허용 | 통함 | 통함 | 통함 |
| w1 | p1 | S1→S1 | tcp/3306 | - | 차단 | 통함 | 막힘 | 막힘 |
| w1 | p1 | S1→S1 | icmp | web-to-app | 허용 | 통함 | 통함 | 통함 |
| w1 | w2 | S1→S2 | tcp/8080 | 같은 EPG | 허용 | 통함 | 통함 | 막힘 |
| w1 | w2 | S1→S2 | tcp/3306 | 같은 EPG | 허용 | 통함 | 통함 | 막힘 |
| w1 | w2 | S1→S2 | icmp | 같은 EPG | 허용 | 통함 | 통함 | 막힘 |
| w1 | d2 | S1→S2 | tcp/8080 | - | 차단 | 통함 | 막힘 | 막힘 |
| w1 | d2 | S1→S2 | tcp/3306 | - | 차단 | 통함 | 막힘 | 막힘 |
| w1 | d2 | S1→S2 | icmp | - | 차단 | 통함 | 막힘 | 막힘 |
| p1 | w1 | S1→S1 | tcp/8080 | - | 차단 | 통함 | 막힘 | 막힘 |
| p1 | w1 | S1→S1 | tcp/3306 | - | 차단 | 통함 | 막힘 | 막힘 |
| p1 | w1 | S1→S1 | icmp | - | 차단 | 통함 | 막힘 | 막힘 |
| p1 | w2 | S1→S2 | tcp/8080 | - | 차단 | 통함 | 막힘 | 막힘 |
| p1 | w2 | S1→S2 | tcp/3306 | - | 차단 | 통함 | 막힘 | 막힘 |
| p1 | w2 | S1→S2 | icmp | - | 차단 | 통함 | 막힘 | 막힘 |
| p1 | d2 | S1→S2 | tcp/8080 | - | 차단 | 통함 | 막힘 | 막힘 |
| p1 | d2 | S1→S2 | tcp/3306 | app-to-db | 허용 | 통함 | 통함 | 막힘 |
| p1 | d2 | S1→S2 | icmp | app-to-db | 허용 | 통함 | 통함 | 막힘 |
| w2 | w1 | S2→S1 | tcp/8080 | 같은 EPG | 허용 | 통함 | 통함 | 막힘 |
| w2 | w1 | S2→S1 | tcp/3306 | 같은 EPG | 허용 | 통함 | 통함 | 막힘 |
| w2 | w1 | S2→S1 | icmp | 같은 EPG | 허용 | 통함 | 통함 | 막힘 |
| w2 | p1 | S2→S1 | tcp/8080 | web-to-app | 허용 | 통함 | 통함 | 막힘 |
| w2 | p1 | S2→S1 | tcp/3306 | - | 차단 | 통함 | 막힘 | 막힘 |
| w2 | p1 | S2→S1 | icmp | web-to-app | 허용 | 통함 | 통함 | 막힘 |
| w2 | d2 | S2→S2 | tcp/8080 | - | 차단 | 통함 | 막힘 | 막힘 |
| w2 | d2 | S2→S2 | tcp/3306 | - | 차단 | 통함 | 막힘 | 막힘 |
| w2 | d2 | S2→S2 | icmp | - | 차단 | 통함 | 막힘 | 막힘 |
| d2 | w1 | S2→S1 | tcp/8080 | - | 차단 | 통함 | 막힘 | 막힘 |
| d2 | w1 | S2→S1 | tcp/3306 | - | 차단 | 통함 | 막힘 | 막힘 |
| d2 | w1 | S2→S1 | icmp | - | 차단 | 통함 | 막힘 | 막힘 |
| d2 | p1 | S2→S1 | tcp/8080 | - | 차단 | 통함 | 막힘 | 막힘 |
| d2 | p1 | S2→S1 | tcp/3306 | - | 차단 | 통함 | 막힘 | 막힘 |
| d2 | p1 | S2→S1 | icmp | - | 차단 | 통함 | 막힘 | 막힘 |
| d2 | w2 | S2→S2 | tcp/8080 | - | 차단 | 통함 | 막힘 | 막힘 |
| d2 | w2 | S2→S2 | tcp/3306 | - | 차단 | 통함 | 막힘 | 막힘 |
| d2 | w2 | S2→S2 | icmp | - | 차단 | 통함 | 막힘 | 막힘 |

## 제어 평면

```
### s1 BGP
BGP router identifier 10.251.255.1, local AS number 65101 VRF default vrf-id 0
BGP table version 0
RIB entries 6, using 960 bytes of memory
Peers 2, using 60 KiB of memory

Neighbor                  V         AS   MsgRcvd   MsgSent   TblVer  InQ OutQ  Up/Down State/PfxRcd   PfxSnt Desc
MGMT-SRV-A(10.251.255.2)  4      65102       327       336       15    0    0 00:00:04            8       16 FRRouting/10.7.1
MGMT-SRV-A(10.251.255.11) 4      65101       346       370       15    0    0 00:16:45            8       16 FRRouting/10.7.1

Total number of neighbors 2
### a1 이 받은 원격 MAC (사이트2 w2 포함?)
Number of MACs (local and remote) known for this VNI: 2
Flags: N=sync-neighs, I=local-inactive, P=peer-active, X=peer-proxy
MAC               Type   Flags Intf/Remote ES/VTEP                     VLAN  Seq #'s
fe:0f:96:35:bc:74 local        w1                                            0/0
d6:ab:fa:b3:36:4c remote       10.251.255.21                                 0/0
### a1 vrf-t 경로 (사이트2 db 대역)
Routing entry for 10.20.120.0/24
  Known via "bgp", distance 200, metric 0, vrf vrf-t, best
  Last update 00:00:02 ago
  Flags: Recursion iBGP Selected 
  Status: Installed 
  * 10.251.255.21, via br5000 onlink, weight 1

### a1 VTEP
VNI        Type VxLAN IF              # MACs   # ARPs   # Remote VTEPs  Tenant VRF      VLAN       BRIDGE                               
10110      L2   vx10110               1        1        0               vrf-t           1          br110                                
10100      L2   vx10100               2        2        1               vrf-t           1          br100                                
50910      L3   vx50910               1        1        n/a             vrf-t           1          br5000
```

## ACI Multi-Site 와 다른 점

- ACI 는 사이트마다 VNID·클래스 ID(pcTag)가 따로이고, 스파인이 사이트 간 트래픽의 ID 를 번역한다. 여기서는 두 사이트가 같은 VNI 를 쓰고 EVPN RT 를 공통으로 맞췄다 (번역 없음).
- ACI 는 계약을 목적지 리프에서 클래스 ID 로 집행한다. 여기서는 출발지 리프 SVI 에서 무상태 ACL 로 집행한다 (응답은 반대쪽 리프의 응답 허용 규칙).
- 정책 원본이 하나이고 사이트별 설정은 배치(네트워크의 sites)로 계산된다는 점은 같다 (NDO 의 스키마 → 사이트별 배포).

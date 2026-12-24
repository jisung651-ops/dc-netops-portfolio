# 8-25 실제 NOS 로 리프 ACL 집행 — Nokia SR Linux EVPN-VXLAN (containerlab)

가상 스위치(vEOS · N9Kv · SONiC-VS)는 ACL 을 받고도 집행하지 않았다. SR Linux 26.7.2 컨테이너(공식 무료 이미지)로
같은 정책(`evpn_mh/policy/aci_mh.yml`) → `compile.leaf_rules` → `render_srl` → IRB input ACL 을 넣고 실제 흐름으로 확인했다.

| 항목 | 값 |
|---|---|
| 장소 | PNET 호스트 docker 20.10 + containerlab 0.60.1 (최신판은 docker API 1.44 필요 → 구버전) |
| 패브릭 | 스파인 1 (7220 IXR-D3L) + 리프 3 (IXR-D2L), 언더레이 eBGP, 오버레이 iBGP EVPN (스파인 RR), 대칭 IRB · Anycast GW |
| 호스트 | h1 web(l1) · h2 db(l2) · h3 web · h4 db (l3) — network-multitool |
| 결과 | ACL 없음 9/9 통함 → ACL 적용 **9/9 기대와 일치** |

| 흐름 | 서비스 | 설명 | 정책 기대 | ACL 없음 | ACL 적용 |
|---|---|---|---|---|---|
| h1→h2 | tcp/3306 | web→db 리프 간 (계약) | 허용 | 통함 | 통함 ✓ |
| h1→h2 | icmp | web→db ping (계약) | 허용 | 통함 | 통함 ✓ |
| h1→h2 | tcp/22 | web→db 계약 밖 포트 | 차단 | 통함 | 막힘 ✓ |
| h2→h1 | tcp/22 | db→web (계약 없음) | 차단 | 통함 | 막힘 ✓ |
| h2→h1 | icmp | db→web ping (계약 없음) | 차단 | 통함 | 막힘 ✓ |
| h3→h2 | tcp/3306 | web(l3)→db(l2) (계약) | 허용 | 통함 | 통함 ✓ |
| h1→h3 | tcp/22 | web→web 같은 서브넷 L2 over VXLAN | 허용 | 통함 | 통함 ✓ |
| h4→h3 | tcp/3306 | db→web 같은 리프 l3 안 라우팅 (계약 없음) | 차단 | 통함 | 막힘 ✓ |
| h3→h4 | tcp/3306 | web→db 같은 리프 l3 안 (계약) | 허용 | 통함 | 통함 ✓ |

## 규칙별 카운터 (statistics-per-entry, 시험 한 번 뒤)

| 리프 | 필터 | entry | 규칙 | 일치 패킷 |
|---|---|---|---|---|
| l1 | EPG-MH-WEB | 10 | permit icmp → 10.10.100.1/32 (자기 게이트웨이) | 2 |
| l1 | EPG-MH-WEB | 20 | permit tcp → 10.10.200.0/24 (web-to-db → db) | 5 |
| l1 | EPG-MH-WEB | 30 | permit icmp → 10.10.200.0/24 (web-to-db → db) | 2 |
| l1 | EPG-MH-WEB | 50 | deny ip → 10.10.200.0/24 (VRF 안 다른 EPG (계약 없음)) | 2 |
| l2 | EPG-MH-DB | 10 | permit icmp → 10.10.200.1/32 (자기 게이트웨이) | 2 |
| l2 | EPG-MH-DB | 20 | permit tcp → 10.10.100.0/24 (web-to-db 응답 → web) | 7 |
| l2 | EPG-MH-DB | 30 | permit icmp → 10.10.100.0/24 (web-to-db 응답 → web) | 2 |
| l2 | EPG-MH-DB | 40 | deny ip → 10.10.100.0/24 (VRF 안 다른 EPG (계약 없음)) | 4 |
| l3 | EPG-MH-WEB | 10 | permit icmp → 10.10.100.1/32 (자기 게이트웨이) | 2 |
| l3 | EPG-MH-WEB | 20 | permit tcp → 10.10.200.0/24 (web-to-db → db) | 10 |
| l3 | EPG-MH-DB | 10 | permit icmp → 10.10.200.1/32 (자기 게이트웨이) | 2 |
| l3 | EPG-MH-DB | 20 | permit tcp → 10.10.100.0/24 (web-to-db 응답 → web) | 3 |
| l3 | EPG-MH-DB | 40 | deny ip → 10.10.100.0/24 (VRF 안 다른 EPG (계약 없음)) | 2 |

## 읽는 법

- 같은 서브넷(h1→h3) 은 IRB 를 안 거치는 L2 라 ACL 대상이 아니다. EOS · NX-OS SVI ACL, XDP(8-23) 와 같은 의미로 맞췄다.
- 무상태라 응답 허용 규칙(db → web sport 3306, echo-reply)도 규칙 목록에 있다. 분산 Anycast GW 라 모든 리프에 같은 필터 2개.
- 생성 설정: `out/srl/*.cfg` (패브릭), `out/srl/acl_leaf.cfg` (ACL).

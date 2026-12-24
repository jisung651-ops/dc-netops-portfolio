# 8-4 PBR 데이터 평면 시험 (12/23, vEOS-lab 4.29 B-LF-1)

손으로 돌린 시험 기록. 실행 위치는 맥, 장비는 CENTRAL 경유 eAPI.

| 순서 | 내용 |
|---|---|
| 1 | B-LF-1 Eth6 트렁크 (native 210, allowed 210·220·221) |
| 2 | `pbr_setup.sh` 를 docker34 안에서: ep-web(VLAN 220 .11) · ep-db(VLAN 221 .11) · ep-fw(VLAN 221 .50, 포워딩 켬, macvlan) |
| 3 | `pbr_measure.sh` 를 PNET 호스트에서: web→db tcp/3306 5번 + fw netns FORWARD 카운터 |
| 4 | B-LF-1 에 PBR: `SG-L8TEST`(tcp 220→221 eq 3306) → `set nexthop 10.2.221.50`, Vlan220 input |
| 5 | 다시 측정 |
| 6 | 설정 지움 · Eth6 access 210 · `pbr_clean.sh` |

| 단계 | 연결 | fw 통과 패킷 |
|---|---|---|
| PBR 없음 | 5/5 | 0 |
| PBR 적용 (show 에 Applied on Vlan220, 다음 홉 ARP 있음) | 5/5 | **0** |

결론: vEOS-lab 은 PBR 설정을 받고 적용됐다고 표시하지만 데이터 평면에서 돌리지 않는다 (ACL 과 같음).
N9Kv 는 `feature pbr` 꺼짐 상태 (켜고 시험하지 않음).

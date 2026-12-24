# 8-19 바꾸기 전 증명 — Batfish 차등 분석 vs 영향 분석 예측

- 지금: `policy/aci.yml` · 바꿀 것: `policy/aci_change_example.yml`
- Batfish 질의 70번, 달라진 패킷 예 8개 → 통신 단위 3개로 묶음

## 결론: **일치** — 설정에서 달라지는 통신이 예측과 정확히 같음

## Batfish 가 설정에서 찾은 변화

| 변화 | 테넌트 | 출발 EPG | 도착 EPG | 서비스 | 종류 | 장비 | 예측(impact.py) | 바뀐 ACL 줄 |
|---|---|---|---|---|---|---|---|---|
| 닫힘 | TN-WEB | web | internet | udp/53 | 새 연결 | b-lf-1, b-lf-2 | ○ 있음 | `120 permit udp 10.2.210.0/24 any eq 53` |
| 열림 | TN-DAEHAN-PAY | db | web | icmp | echo, 응답 경로(echo-reply) | b-lf-1, b-lf-2 | ○ 있음 | `80 permit icmp 10.2.220.0/24 10.2.221.0/24 echo-reply; 80 permit icmp 10.2.221.0/24 10.2.2` |
| 열림 | TN-WEB | internet | web | tcp/22 | 새 연결 | b-bl-1, b-bl-2 | ○ 있음 | `80 permit tcp any 10.2.210.0/24 eq 22` |

## 예측했는데 설정에 안 나타난 것

- 없음

## 영향 분석 예측 (비교 대상)

- 열림 ('TN-DAEHAN-PAY', 'db', 'web', 'icmp')
- 열림 ('TN-WEB', 'internet', 'web', 'tcp/22')
- 닫힘 ('TN-WEB', 'web', 'internet', 'udp/53')

검사 범위: EPG·L3OUT ACL, TCP/UDP 는 출발지 포트 49152~65535(새 연결) 전체, ICMP 는 모든 type. 응답 경로(echo-reply 등)는 거꾸로 방향 통신의 일부로 봄.

## 처음 돌렸을 때 찾은 것 (고치기 전)

처음 실행에서는 **불일치**였다. Batfish 가 예측에 없는 변화 하나를 찾았다.

| 변화 | 테넌트 | 출발 | 도착 | 서비스 | 장비 | 바뀐 ACL 줄 |
|---|---|---|---|---|---|---|
| 닫힘 | TN-WEB | web | **web** | udp/53 | b-lf-1, b-lf-2 | `100 permit udp 10.2.210.0/24 any eq 53` |

- 원인: 리프 ACL 의 "VRF 안 다른 EPG 차단" 줄이 **자기 서브넷을 빼고** 만들어져, 외부 EPG(any) 로 가는 허용 줄이 자기 서브넷 쪽 패킷까지 허용했다.
- 영향: 같은 서브넷 통신은 SVI 를 지나지 않아 실제 피해는 없다. 하지만 ACL 이 정책보다 넓었다. 8-7 형식 검증은 "다른 EPG 쌍"만 검사해서 못 봤다.
- 수정: `lib/compile.py` `leaf_rules` 가 자기 서브넷도 외부 허용 줄보다 먼저 차단한다. 리프 ACL 이 장비당 12줄 늘었다 (134 → 146). 수정한 뒤 다시 돌리면 위 표처럼 일치한다.

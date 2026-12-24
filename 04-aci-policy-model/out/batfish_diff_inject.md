# 8-19 바꾸기 전 증명 — Batfish 차등 분석 vs 영향 분석 예측

- 지금: `policy/aci.yml` · 바꿀 것: `policy/aci_change_example.yml` · **손 수정 흉내**: `B-LF-1:EPG-TN-3TIER-T3-WEB:permit tcp 10.2.240.0/24 10.2.242.0/24 eq 3306`
- Batfish 질의 80번, 달라진 패킷 예 9개 → 통신 단위 4개로 묶음

## 결론: **불일치** — 아래 ✕ 확인

## Batfish 가 설정에서 찾은 변화

| 변화 | 테넌트 | 출발 EPG | 도착 EPG | 서비스 | 종류 | 장비 | 예측(impact.py) | 바뀐 ACL 줄 |
|---|---|---|---|---|---|---|---|---|
| 닫힘 | TN-WEB | web | internet | udp/53 | 새 연결 | b-lf-1, b-lf-2 | ○ 있음 | `120 permit udp 10.2.210.0/24 any eq 53` |
| 열림 | TN-3TIER | web | db | tcp/3306 | 새 연결 | b-lf-1 | ✕ **예측에 없음** | `5 permit tcp 10.2.240.0/24 10.2.242.0/24 eq 3306` |
| 열림 | TN-DAEHAN-PAY | db | web | icmp | echo, 응답 경로(echo-reply) | b-lf-1, b-lf-2 | ○ 있음 | `80 permit icmp 10.2.220.0/24 10.2.221.0/24 echo-reply; 80 permit icmp 10.2.221.0/24 10.2.2` |
| 열림 | TN-WEB | internet | web | tcp/22 | 새 연결 | b-bl-1, b-bl-2 | ○ 있음 | `80 permit tcp any 10.2.210.0/24 eq 22` |

## 예측했는데 설정에 안 나타난 것

- 없음

## 영향 분석 예측 (비교 대상)

- 열림 ('TN-DAEHAN-PAY', 'db', 'web', 'icmp')
- 열림 ('TN-WEB', 'internet', 'web', 'tcp/22')
- 닫힘 ('TN-WEB', 'web', 'internet', 'udp/53')

검사 범위: EPG·L3OUT ACL, TCP/UDP 는 출발지 포트 49152~65535(새 연결) 전체, ICMP 는 모든 type. 응답 경로(echo-reply 등)는 거꾸로 방향 통신의 일부로 봄.

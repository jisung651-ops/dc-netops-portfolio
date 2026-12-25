# 8-2 영향 분석 ↔ 진짜 APIC (DevNet ACI Simulator)

| 항목 | 값 |
|---|---|
| 비교 | `policy/aci.yml` → `policy/aci_change_example.yml` |
| 예측 (장비 없이) | 열림 2 · 닫힘 1 · 위험 1: TN-WEB: 인터넷 전체(0.0.0.0/0) → web tcp/22 새로 열림 |
| APIC 리프 101 규칙 | 변경 전 32줄 → 후 34줄 (추가 4 · 삭제 2) |
| 반영 시간 | 변경 요청 → 리프 규칙 바뀜까지 약 42초 (2초 간격 측정, 시뮬레이터) |
| 결과 | **예측과 일치** — 예측한 흐름마다 정방향 · 역방향 규칙이 생기거나 사라졌고, 예측 밖 변화 없음 |

## 예측한 흐름 → 리프 규칙

| 종류 | 테넌트 | 소비 → 제공 | 서비스 | 정방향 규칙 | 역방향 규칙 |
|---|---|---|---|---|---|
| 열림 | TN-DAEHAN-PAY | db → web | icmp | ✓ `db→web icmp echo` | ✓ `web→db icmp echo-rep` |
| 열림 | TN-WEB | internet → web | tcp/22 | ✓ `VRF:TN-WEB→web tcp/22` | ✓ `web→(pcTag 15) tcp (출발 22)` |
| 닫힘 | TN-WEB | web → internet | udp/53 | ✓ `web→(pcTag 15) udp/53` | ✓ `VRF:TN-WEB→web udp (출발 53)` |

## 예측 밖 규칙 변화

없음

## APIC 에 한 변경

- 삭제 tn-LAB8-TN-WEB/ap-AP-TN-WEB/epg-web/rscons-web-to-dns
- 삭제 tn-LAB8-TN-WEB/out-L3OUT-internet/instP-internet/rsprov-web-to-dns
- 삭제 계약 LAB8-TN-WEB/web-to-dns
- 새 정책 올림 OK

# 8-2 영향 분석 ↔ 진짜 APIC (DevNet ACI Simulator)

| 항목 | 값 |
|---|---|
| 비교 | `policy/aci.yml` → `policy/aci_change_example.yml` |
| 예측 (장비 없이) | 열림 2 · 닫힘 1 · 위험 1: TN-WEB: 인터넷 전체(0.0.0.0/0) → web tcp/22 새로 열림 |
| APIC 리프 101 규칙 | 변경 전 32줄 → 후 32줄 (추가 2 · 삭제 2) |
| 반영 시간 | 변경 요청 → 리프 규칙 바뀜까지 약 42초 (2초 간격 측정, 시뮬레이터) |
| 결과 | **예측과 일치** — 예측한 흐름마다 정방향 · 역방향 규칙이 생기거나 사라졌고, 예측 밖 변화 없음 · 단 1건은 리프에서 이미 같은 상태 (＝ 표시) |

## 예측한 흐름 → 리프 규칙

| 종류 | 테넌트 | 소비 → 제공 | 서비스 | 정방향 규칙 | 역방향 규칙 |
|---|---|---|---|---|---|
| 열림 | TN-DAEHAN-PAY | db → web | icmp | ＝ `db→web icmp` 이미 있음 (다른 계약의 역방향 규칙) | ＝ `web→db icmp` |
| 열림 | TN-WEB | internet → web | tcp/22 | ✓ `VRF:TN-WEB→web tcp/22` | ✓ `web→(pcTag 15) tcp (출발 22)` |
| 닫힘 | TN-WEB | web → internet | udp/53 | ✓ `web→(pcTag 15) udp/53` | ✓ `VRF:TN-WEB→web udp (출발 53)` |

## 발견: 정책상 변화 ≠ 리프 변화

계약은 한 방향(소비 → 제공)이지만 APIC 는 계약마다 **역방향 규칙**을 같이 내려 보낸다 (무상태 리프).
icmp 처럼 포트가 없는 필터는 역방향 규칙이 정방향과 똑같아서, 반대 방향 계약을 새로 만들어도 리프 규칙은 하나도 안 바뀐다.
우리 리프 ACL(compile.leaf_rules)은 icmp 역방향을 echo-reply 로 좁혀 두어서, 우리 장비에서는 이 변경이 정말 새로 여는 것이 맞다.
→ APIC 에서도 같게 하려면 icmp 필터를 icmpv4T echo / echo-rep 로 나눠야 한다 (지금 render_apic 은 icmp 전체). 예측기는 우리 모델 기준이라 그대로 둠.

- 열림 TN-DAEHAN-PAY db → web icmp

## 예측 밖 규칙 변화

없음

## APIC 에 한 변경

- 삭제 tn-LAB8-TN-WEB/ap-AP-TN-WEB/epg-web/rscons-web-to-dns
- 삭제 tn-LAB8-TN-WEB/out-L3OUT-internet/instP-internet/rsprov-web-to-dns
- 삭제 계약 LAB8-TN-WEB/web-to-dns
- 새 정책 올림 OK

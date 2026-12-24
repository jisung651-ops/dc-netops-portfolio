# 변경 전 영향 분석

- 지금: `policy/aci.yml`
- 바꿀 것: `policy/aci_change_example.yml`

## 위험 표시

- ⚠ TN-WEB: 인터넷 전체(0.0.0.0/0) → web tcp/22 새로 열림

## 새로 열리는 통신

| 테넌트 | 시작(consumer) | 받는 쪽(provider) | 서비스 | 근거 계약 |
|---|---|---|---|---|
| TN-DAEHAN-PAY | db | web | icmp | db-to-web-ping |
| TN-WEB | internet | web | tcp/22 | inet-to-web |

## 닫히는 통신

| 테넌트 | 시작 | 받는 쪽 | 서비스 | 지금 근거 |
|---|---|---|---|---|
| TN-WEB | web | internet | udp/53 | web-to-dns |

## 시험 호스트 기준 결과 변화

| 테넌트 | 출발 | 도착 | 서비스 | 지금 | 바뀐 뒤 |
|---|---|---|---|---|---|
| TN-DAEHAN-PAY | pay-db-1 | pay-web-1 | icmp | 차단 | 허용 |

## 바뀌는 장비 설정

| 장비 | 추가 줄 | 빠지는 줄 |
|---|---|---|
| B-BL-1 | 2 | 2 |
| B-BL-2 | 2 | 2 |
| B-LF-1 | 6 | 2 |
| B-LF-2 | 6 | 2 |

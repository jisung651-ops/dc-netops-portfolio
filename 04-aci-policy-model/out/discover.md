# 8-8 트래픽으로 계약 추천

- 시각: 2026-12-23 21:22 · 테넌트 TN-DAEHAN-PAY · permit-all 로 두고 새 연결만 수집 (tcpdump, 도착 netns 들어오는 방향)
- 흐름 기록 23건 → EPG 쌍 4개

## 관찰 vs 지금 정책

| 출발 EPG | 도착 EPG | 서비스 | 횟수 | 지금 정책 | 판정 |
|---|---|---|---|---|---|
| db | web | tcp/9100 | 6 | - | 계약 없음 → 끊김 |
| web | db | icmp | 4 | web-to-db | 허용됨 |
| web | db | tcp/22 | 1 | - | 검토 필요 (적게 봄) |
| web | db | tcp/3306 | 12 | web-to-db | 허용됨 |

안 쓰는 계약: 없음

## 추천 계약 (3회 이상 본 흐름)

```yaml
filters:
  obs-db-web:
  - proto: tcp
    ports:
    - 9100
  obs-web-db:
  - proto: tcp
    ports:
    - 3306
  - proto: icmp
contracts:
- name: db-to-web
  consumer: db
  provider: web
  filters:
  - obs-db-web
- name: web-to-db
  consumer: web
  provider: db
  filters:
  - obs-web-db
```

## 추천을 그대로 넣으면 (영향 분석)


## 위험 표시

- 없음

## 새로 열리는 통신

| 테넌트 | 시작(consumer) | 받는 쪽(provider) | 서비스 | 근거 계약 |
|---|---|---|---|---|
| TN-DAEHAN-PAY | db | web | tcp/9100 | db-to-web |

## 닫히는 통신

| 테넌트 | 시작 | 받는 쪽 | 서비스 | 지금 근거 |
|---|---|---|---|---|
| - | | | | |

## 시험 호스트 기준 결과 변화

| 테넌트 | 출발 | 도착 | 서비스 | 지금 | 바뀐 뒤 |
|---|---|---|---|---|---|
| - | | | | | |

## 바뀌는 장비 설정

| 장비 | 추가 줄 | 빠지는 줄 |
|---|---|---|
| B-LF-1 | 4 | 0 |
| B-LF-2 | 4 | 0 |


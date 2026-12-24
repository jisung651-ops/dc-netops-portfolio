# 8-18 말로 요청 → 정책 변경 PR 기록

## 2026-12-23 23:32 · 「TN-3TIER 에서 app 서버가 db 의 레디스에 접속할 수 있게 해줘」

- 해석: TN-3TIER에 레디스 필터(tcp 6379)를 새로 만들고, app이 db의 레디스에 접속하도록 app-to-db-redis 계약을 추가한다.
- 변경안: `[{"op": "add_filter", "name": "redis", "entries": [{"proto": "tcp", "ports": [6379]}]}, {"op": "add_contract", "name": "app-to-db-redis", "consumer": "app", "provider": "db", "filters": ["redis"]}]`
- 가정: 레디스 포트는 기본값 tcp 6379로 정했다.
- 가정: 기존 app-to-db 계약(mysql)은 그대로 두고, 레디스용 계약을 따로 추가했다.
- 검사: 오류 0
- 영향 분석 종료 코드 0 (0 통과 · 1 오류 · 2 위험)
- 바뀐 줄:
```yaml
      redis: [{ proto: tcp, ports: [6379] }]   # 8-18 말로 요청
      - { name: app-to-db-redis, consumer: app, provider: db, filters: [redis] }   # 8-18 말로 요청
```
- **판정: PR 만들 수 있음** (dry-run)

## 2026-12-23 23:33 · 「TN-WEB 웹 서비스에 인터넷에서 SSH 로도 들어올 수 있게 열어줘」

- 해석: TN-WEB 에서 인터넷(0.0.0.0/0)이 web EPG(WEB-SVC)로 SSH(tcp 22)로 들어오도록 ssh 필터와 internet-to-web-ssh 계약을 추가한다.
- 변경안: `[{"op": "add_filter", "name": "ssh", "entries": [{"proto": "tcp", "ports": [22]}]}, {"op": "add_contract", "name": "internet-to-web-ssh", "consumer": "internet", "provider": "web", "filters": ["ssh"]}]`
- 가정: SSH 는 잘 알려진 포트 tcp 22 를 쓴다고 가정함
- 가정: 출발지는 지금 있는 외부 EPG internet(0.0.0.0/0) 전체로 가정함. 요청에 출발지 범위가 없음
- 가정: 기존 inet-to-web 계약은 그대로 두고 SSH 전용 계약을 따로 추가함
- **되물음 (PR 안 만듦): SSH 를 인터넷 전체(0.0.0.0/0)에 열면 위험이 큽니다. 관리용 출발지 대역(예: 운영자 공인 IP)만 담은 외부 EPG 를 새로 만들어 그쪽에만 열까요?**

## 2026-12-23 23:33 · 「db 좀 열어줘」

- 해석: 테넌트와 접속 대상을 특정할 수 없어 변경하지 않습니다.
- 변경안: `[]`
- **되물음 (PR 안 만듦): db EPG 가 있는 테넌트가 두 곳입니다: TN-DAEHAN-PAY 의 db(PAY-DB), TN-3TIER 의 db(T3-DB). 어느 테넌트의 db 인가요? 또 누가(어느 EPG 나 외부 대역이) db 에 접속하고, 어떤 포트(예: mysql 3306, icmp)를 열어야 하나요? 지금은 PAY 에서 web → db(mysql·icmp), 3TIER 에서 app → db(mysql) 계약이 이미 있습니다.**

## 2026-12-23 23:33 · 「TN-WEB 웹 서비스에 인터넷에서 SSH 로도 들어올 수 있게 열어줘 (운영자: 그래도 전체로)」

- 해석: TN-WEB 에서 인터넷이 web 으로 SSH(tcp 22) 접속하도록 계약 추가
- 변경안: `[{"op": "add_filter", "name": "ssh", "entries": [{"proto": "tcp", "ports": [22]}]}, {"op": "add_contract", "name": "internet-to-web-ssh", "consumer": "internet", "provider": "web", "filters": ["ssh"]}]`
- 가정: 출발지는 외부 EPG internet(0.0.0.0/0) 전체
- 운영자가 질문을 보고 그대로 진행 (--yes): SSH 를 인터넷 전체에 열면 위험이 큽니다. 관리 대역만 담은 외부 EPG 를 만들까요?
- 검사: 오류 0
- 영향 분석 종료 코드 2 (0 통과 · 1 오류 · 2 위험)
  - ⚠ TN-WEB: 인터넷 전체(0.0.0.0/0) → web tcp/22 새로 열림
- 바뀐 줄:
```yaml
      ssh: [{ proto: tcp, ports: [22] }]   # 8-18 말로 요청
      - { name: internet-to-web-ssh, consumer: internet, provider: web, filters: [ssh] }   # 8-18 말로 요청
```
- **판정: 위험 — PR 을 만들면 risk-approved 라벨이 있어야 Actions 통과** (dry-run)

## 2026-12-23 23:33 · 「TN-3TIER 에서 app 서버가 db 의 레디스에 접속할 수 있게 해줘」

- 해석: TN-3TIER 에 레디스 필터(tcp 6379)를 만들고, app 이 db 의 레디스에 접속할 수 있도록 app→db 계약을 추가한다.
- 변경안: `[{"op": "add_filter", "name": "redis", "entries": [{"proto": "tcp", "ports": [6379]}]}, {"op": "add_contract", "name": "app-to-db-redis", "consumer": "app", "provider": "db", "filters": ["redis"]}]`
- 가정: 레디스 포트는 기본값 tcp 6379 로 가정
- 가정: TLS 포트나 Sentinel(26379)·Cluster 버스(16379) 포트는 필요 없다고 가정
- 가정: 기존 app-to-db(mysql) 계약에 필터를 덧붙이지 않고 별도 계약으로 추가
- 검사: 오류 0
- 영향 분석 종료 코드 0 (0 통과 · 1 오류 · 2 위험)
- 바뀐 줄:
```yaml
      redis: [{ proto: tcp, ports: [6379] }]   # 8-18 말로 요청
      - { name: app-to-db-redis, consumer: app, provider: db, filters: [redis] }   # 8-18 말로 요청
```
- **PR: (개인 비공개 저장소의 PR #1)** (브랜치 `nl/tn-3tier-1223-2333`, draft)


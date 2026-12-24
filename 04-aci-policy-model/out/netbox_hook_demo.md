# 8-17 NetBox 변경 → 자동 배포 시연

## 시연

### 1. 네트워크 추가 (낮은 위험)

- 저널: {'value': 'success', 'label': 'Success'}

```
lab8 파이프라인: 자동 배포 완료

- 받은 이벤트: created ipam.prefix 10.2.223.0/24
- 받은 이벤트: created ipam.vlan PAY-WEB2 (223)
- 검사: 오류 0 · 경고 1
- 영향: 새로 열림 0 · 닫힘 0 · 장비 설정 바뀜 2대
  - TN-DAEHAN-PAY: 네트워크 PAY-WEB2 이 EPG web 에 추가됨 (같은 EPG 계약을 그대로 받음)
- 배포: TN-DAEHAN-PAY 시험 호스트 규칙 바뀜 web 3→4줄, db 5→8줄
- 재검증: probe 5/5 기대값 일치
- 8-9 기준 스냅샷 갱신 (이제 이 상태가 '원하는 상태')
- **판정: 자동 배포 완료** (31.2초)
```

### 2. EPG 소속 변경 (위험)

- 저널: {'value': 'danger', 'label': 'Danger'}

```
lab8 파이프라인: 거부 (정책 검사 오류)

- 받은 이벤트: updated ipam.prefix 10.2.221.0/24
- 검사: 오류 1 · 경고 2
  - TN-DAEHAN-PAY/endpoint pay-db-1: 10.2.221.11 가 EPG db 서브넷 밖
- 영향: 새로 열림 0 · 닫힘 0 · 장비 설정 바뀜 2대
  - ⚠ TN-DAEHAN-PAY: 네트워크 PAY-DB 의 EPG 가 db → web 로 바뀜 (그 서브넷의 모든 허용·차단이 바뀜)
- **판정: 거부 (정책 검사 오류)** (8.4초)
```

### 3. EPG 소속 원복

- 저널: {'value': 'info', 'label': 'Info'}

```
lab8 파이프라인: 통과 — 배포할 것 없음 (시험 호스트 규칙 같음)

- 받은 이벤트: updated ipam.prefix 10.2.221.0/24
- 검사: 오류 0 · 경고 1
- 영향: 새로 열림 0 · 닫힘 0 · 장비 설정 바뀜 0대
- **판정: 통과 — 배포할 것 없음 (시험 호스트 규칙 같음)** (8.7초)
```

### 4. 네트워크 삭제 (위험)

- 저널: {'value': 'warning', 'label': 'Warning'}

```
lab8 파이프라인: 보류 — 위험 변경, 사람 승인 필요 (8-7 risk-approved · POST /approve)

- 받은 이벤트: deleted ipam.prefix 10.2.223.0/24
- 받은 이벤트: deleted ipam.vlan PAY-WEB2 (223)
- 검사: 오류 0 · 경고 0
- 영향: 새로 열림 0 · 닫힘 0 · 장비 설정 바뀜 2대
  - ⚠ TN-DAEHAN-PAY: 네트워크 PAY-WEB2 이 EPG web 에서 빠짐 (whitelist 에서 모두 차단)
  - ⚠ TN-DAEHAN-PAY: 네트워크 PAY-WEB2 삭제
- **판정: 보류 — 위험 변경, 사람 승인 필요 (8-7 risk-approved · POST /approve)** (7.2초)
```

### 5. 사람 승인 뒤 배포

- 저널: {'value': 'success', 'label': 'Success'}

```
lab8 파이프라인: 자동 배포 완료

- 받은 이벤트: approve 사람 승인 
- 검사: 오류 0 · 경고 0
- 영향: 새로 열림 0 · 닫힘 0 · 장비 설정 바뀜 2대
  - ⚠ TN-DAEHAN-PAY: 네트워크 PAY-WEB2 이 EPG web 에서 빠짐 (whitelist 에서 모두 차단)
  - ⚠ TN-DAEHAN-PAY: 네트워크 PAY-WEB2 삭제
- 사람 승인으로 진행 (/approve)
- 배포: TN-DAEHAN-PAY 시험 호스트 규칙 바뀜 web 4→3줄, db 8→5줄
- 재검증: probe 5/5 기대값 일치
- 8-9 기준 스냅샷 갱신 (이제 이 상태가 '원하는 상태')
- **판정: 자동 배포 완료** (30.2초)
```


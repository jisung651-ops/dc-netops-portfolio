# 2-4. 승인 조치와 MFO 연동

코드: `server.py`의 `run_action()` · `add_proposal()` / `netlib.py`의 `propose_action()` · `MFO` 클래스

## 1. 원칙

| 원칙 | 구현 |
|---|---|
| AI는 바꾸지 않는다 | AI 도구에는 "조치안 올리기"(`propose_action`)만 있음. 실제 실행 함수(`post_apply`)는 MCP 도구로 내보내지 않음 |
| 사람이 본 뒤에 바꾼다 | deploy는 장비 미리보기를 먼저 해야 [승인 · 적용] 버튼이 나타남 |
| 이유를 남긴다 | 승인할 때 변경 사유 필수. 거절도 사유 기록 |
| 이미 있는 길로만 바꾼다 | 파이널 MFO의 배포 · 원복 · 읽기 작업을 그대로 부름 (백업 · 전후 비교 · 드리프트 재계산 포함) |
| 바꾼 뒤 확인한다 | 적용이 끝나면 AI가 자동으로 검증 턴을 돎 |

## 2. 조치 종류

| action | 뜻 | MFO 작업 | 장비 변경 | 승인 전에 화면에 보이는 것 |
|---|---|---|---|---|
| **deploy** | 정책대로 빠진 테넌트 설정 넣기 | `02_tenants_deploy` | 있음 (없는 줄만 추가) | 장비별 넣을 줄 → [장비 미리보기] 결과 (Ansible `--check`) |
| **restore** | 정책을 이전 버전으로 원복 | 원복 커밋 → `03_tenants_reclaim` → `02_tenants_deploy` | 있음 (지울 줄 회수) | 정책 diff + 장비별 지울 줄 |
| **read** | 장비 설정 다시 읽고 드리프트 다시 계산 | `04_backup` | 없음 | — |

MFO로 고칠 수 없는 것(DCI 라우터 MTU, BGP clear 등)은 조치안 대신 **권장 조치 글**로만 씁니다 (시험 R3 · R5).

## 3. 조치안 상태

```
proposed ──[장비 미리보기]──▶ checking ──▶ checked ──[승인·적용 + 사유]──▶ applying ──▶ applied ──▶ (자동 검증)
   │                                  └─▶ check_failed                         └─▶ apply_failed
   └──[거절 + 이유]──▶ rejected          (restore · read 는 미리보기 없이 proposed 에서 바로 승인)
```

![조치안 카드 — 미리보기를 마치고 승인을 기다리는 상태](../5_시연자료/사진/03_조치안_승인대기.png)

## 4. 버튼을 누르면 일어나는 일

| 버튼 | 캔버스 서버 → MFO 콘솔 API | 기록 |
|---|---|---|
| [장비 미리보기] | `POST /api/jobs {action: deploy, check: true, sites}` → 작업이 끝날 때까지 4초마다 확인 (30분 제한) | 장비별 바뀔 줄 · 결과가 카드에 |
| [승인 · 적용] (deploy) | `POST /api/jobs {action: deploy, check: false, sites, reason}` | MFO 작업 기록에 계정 `agentops`, 사유 `AI 캔버스 승인 (admin): <조치안 제목> — 진단 <ID> / <입력한 사유>` |
| [승인 · 적용] (restore) | `POST /api/restore {target, reason}` (정책 원복 커밋) → `POST /api/jobs {action: restore, old_commit, reason}` | 정책 저장소에 원복 커밋 |
| [승인 · 적용] (read) | `POST /api/jobs {action: read}` | — |
| [거절] | MFO 호출 없음 | 조치안 상태 rejected + 이유 |

- 캔버스는 MFO 콘솔에 **전용 계정 `agentops`**로 로그인합니다. MFO 작업 기록만 봐도 "AI 캔버스를 거쳐 사람이 승인한 변경"인지 구분됩니다.
- 실행은 MFO가 하는 것과 같습니다. 사이트 서버의 Ansible이 장비에 넣고, 배포 전후 상태를 비교하고, 직전 백업을 남깁니다 (파이널 자료 2-2 MFO 참고).

## 5. 자동 검증

적용이 끝나면 캔버스 서버가 같은 세션에 이런 메시지로 AI를 다시 부릅니다.

```
운영자가 승인한 조치가 실행됐다.
조치: <조치안 제목>
MFO 작업 결과:
- 02_tenants_deploy 사이트 B: done, 바뀐 장비 1대 (B-LF-2), 명령 …
처음 증상을 같은 방법으로 다시 확인하고 verify 카드에 전·후를 표로 남겨라.
```

AI가 덜 끝났다고 판단하면 **다음 조치안을 스스로 올립니다.** 시험 R1 · R9에서 실제로 그랬습니다. deploy 뒤 장비는 복구됐지만 MFO 드리프트가 "옛 백업 기준"이라 남아 있음을 짚고, read 조치안을 추가했습니다. read를 승인하자 드리프트 0과 Zabbix 해소를 확인하고 "확정"으로 마무리했습니다.

![자동 검증 카드 — 최초 · 배포 후 · 재읽기 후 비교 표](../5_시연자료/사진/04_자동검증.png)

## 6. 정책 원복 (restore) 예 — 시험 R2

| 단계 | 내용 |
|---|---|
| 상황 | MFO에 승인 안 된 테넌트 TN-LAB-TEMP(VLAN 240)가 추가 · 배포됨 |
| 입력 | "변경 관리 담당 연락: 오늘 23:14 에 TN-LAB-TEMP … 승인된 변경 요청이 없다. 되돌리는 조치안을 올려 줘" |
| AI | `mfo_policy`로 정책 이력 → 추가 직전 버전(24da269) 찾음 → `propose_action(restore, target_commit=24da269)` (도구 10번 · 33초) |
| 카드 | 정책 diff (TN-LAB-TEMP 블록 삭제) + 리프 3대에서 지울 줄 (VLAN · VNI · VRF · SVI) |
| 승인 | 원복 커밋 → 회수(리프 3대 10줄씩) → 배포(변경 0), 1분 44초 |
| 검증 | 드리프트 0, 세 리프에 VLAN 240 없음, 다른 테넌트 그대로 (11초) |

![restore 조치안 결과](../5_시연자료/사진/05_정책원복_restore.png)

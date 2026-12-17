# 5. 시연 자료

| 폴더 · 파일 | 내용 |
|---|---|
| [영상/](https://github.com/jisung651-ops/dc-netops-portfolio/releases/tag/demo-v1) | 시연 영상 10개 (L1 실시간 시연 1개 + R1~R9 시험 기록 재생 9개) |
| [사진/](사진/) | 문서에 넣은 화면 사진, 구조도 |
| [사진/진단결과/](사진/진단결과/) | L1 · R1~R9 진단이 끝난 시점의 캔버스 화면 한 장씩 (10장) |
| [진단기록/](진단기록/) | 캔버스가 저장한 진단 기록 원본 (실행별 폴더) |
| [맥_ClaudeCode_대화기록.md](맥_ClaudeCode_대화기록.md) | 캔버스 없이 맥 Claude Code에 netmcp만 붙여 질문한 기록 (MCP 방식 예) |

---

## 영상

> 영상 파일은 용량 때문에 저장소에 넣지 않고 [릴리스](https://github.com/jisung651-ops/dc-netops-portfolio/releases/tag/demo-v1)에 올렸습니다. 표의 이름을 누르면 영상이 열립니다.

모두 1680×1050 mp4입니다. 앞 3.5초는 제목 화면입니다.

| 파일 | 무엇을 보여 주나 | 시작 방법 | 모델 | 길이 |
|---|---|---|---|---|
| [L1_실시간시연_장애에서_승인조치까지](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-L1-live-incident-to-approval.mp4) | 12/12에 B-LF-2에서 테넌트 VLAN 230 설정을 일부러 지워 장애를 만듦 → Zabbix "MFO drift" → 장애에서 진단 시작, 20초 · 도구 12번에 빠진 3줄과 바뀐 시각을 찾음 → 장비 미리보기(--check) → 사유 입력 승인 → MFO 배포 → AI 검증이 "설정 다시 읽기(read)"를 추가 제안 → 승인 → 드리프트 0, Zabbix 장애 해소. 끝난 뒤 장비 설정을 시험 전과 똑같이 되돌림 | Zabbix 장애 | Sonnet | 3:19 |
| [R1_테넌트VLAN누락_승인조치_자동검증](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R1-missing-vlan-approve-verify.mp4) | B-LF-2에서 테넌트 VLAN 3줄이 빠진 장애. 빠진 줄과 바뀐 시각을 찾고 deploy 조치안 → 승인 → AI 검증이 read를 추가 제안 → 승인 → 드리프트 0, Zabbix 장애 해소 | Zabbix 장애 | Sonnet | 2:35 |
| [R2_승인없는정책변경_원복](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R2-unapproved-change-restore.mp4) | "승인 안 된 테넌트가 배포됐다"는 연락 문장만 입력. MFO 정책 이력에서 되돌릴 버전을 찾아 restore 조치안 → 승인 → 리프 3대에서 설정 회수 → 자동 검증 | 문장 입력 | Sonnet | 1:42 |
| [R3_DCI_MTU_고객신고](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R3-dci-mtu-customer-report.mp4) | "큰 파일만 가끔 멈춘다"는 고객 신고. 구간별 큰 패킷 ping으로 ECMP 두 경로 중 DCI-R1 Gi3(MTU 1500) 한쪽을 특정. 사람이 고친 뒤 재확인 | 문장 입력 | Sonnet | 2:12 |
| [R4_링크다운_자동진단](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R4-link-down-auto-diagnosis.mp4) | Zabbix "Link down"이 뜨자 캔버스가 사람 없이 진단 시작. 30초 만에 "물리 장애 아님, 설정으로 내린 포트" | 자동 진단 | Sonnet | 1:02 |
| [R5_NVE피어감소](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R5-nve-peer-drop.mp4) | NVE 피어 5 → 3. 경로 · ping 정상까지 확인하고 L3VNI 라우터 MAC 소실로 좁힘. 사람이 스파인 BGP를 초기화해 복구하고 결과를 알려 주자 AI가 원인 정리 | Zabbix 장애 | Sonnet | 2:10 |
| [R6_MLAG불일치_운영자정정](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R6-mlag-mismatch-operator-correction.mp4) | MLAG 설정 불일치. 처음엔 당일 시험 탓으로 추정 → 운영자가 반박하자 근거를 다시 보고 철회, "12/01 뒤 추가한 테넌트만 상대 쪽 값이 없음"으로 결론 | 문장 입력 | Sonnet | 3:47 |
| [R7_첫진단_사이트간간헐불통](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R7-first-diagnosis-intermittent-loss.mp4) | 첫 시험. 사이트 간 가끔 불통 신고 → BGP · NVE · DCI MTU · 경로를 차례로 확인 → 대화로 정정 → 정책 이력 근거 카드 → read 승인 | 문장 입력 | Sonnet | 3:27 |
| [R8_모델비교_Haiku](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R8-model-compare-haiku.mp4) | R1과 같은 장애를 Haiku로. 누락은 맞혔지만 장비에 없는 명령을 써서 근거를 놓침. 조치안은 운영자가 거절 | Zabbix 장애 | Haiku | 1:28 |
| [R9_모델비교_Opus](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R9-model-compare-opus.mp4) | 같은 장애를 Opus로. 장비 로그에서 바뀐 시각을 직접 찾고 같은 시간대 다른 작업을 하나씩 배제. deploy → read 승인 | Zabbix 장애 | Opus | 2:57 |

- **L1은 실제로 진행한 녹화**입니다. 화면 변화가 없는 대기는 줄이고 1.5배속으로 만들었습니다. 녹화 당시에는 진단이 끝난 직후 조치안 카드에 버튼이 바로 안 보이는 화면 문제가 있어서 화면을 한 번 다시 그려 버튼을 띄웠습니다. 이 문제는 녹화 뒤에 고쳤습니다 (맨 아래).
- **R1~R9는 재생**입니다. 캔버스의 "재생" 기능이 저장된 진단 기록([진단기록/](진단기록/))을 다시 그린 것이라 AI를 새로 부르지 않았습니다. 기록 시각 간격을 그대로 쓰되 긴 대기는 줄여서 보여 줍니다.
- 재생 화면에서는 버튼(미리보기 · 승인)이 보이지 않습니다. 재생 중에는 조치를 누를 수 없게 막아 두었기 때문입니다. 실제 승인 장면은 L1에서 보실 수 있습니다.

### 영상으로 보는 비교 포인트

| 보고 싶은 것 | 영상 |
|---|---|
| 장애 → 진단 → 승인 → 검증 한 바퀴 | L1, R1 |
| 알람 없이 사람 말만으로 시작 | R2, R3, R6, R7 |
| 사람 손을 전혀 안 거친 시작 | R4 |
| AI가 틀렸을 때 운영자가 바로잡는 장면 | R6, R7 |
| AI가 못 고치는 장애 (사람이 고치고 AI는 확인) | R3, R5 |
| 모델 차이 (같은 장애) | R1(Sonnet) · R8(Haiku) · R9(Opus) |

---

## 사진

| 파일 | 내용 | 쓰인 곳 |
|---|---|---|
| 구조도.png | 전체 구조 그림 | 1장 |
| 01_진단결과_화면.png | 진단이 끝난 캔버스 전체 (왼쪽 장애 · 기록, 가운데 판단 배너 · 카드, 오른쪽 대화) | 2-3 |
| 02_진단중.png | 진단 중: AI 작업 과정이 실시간으로 늘어나는 모습 | 2-3 |
| 03_조치안_승인대기.png | 장비 미리보기(--check)가 끝나 "승인 · 적용" 버튼이 나온 조치안 카드 | 2-4 |
| 04_자동검증.png | 적용 뒤 AI가 스스로 다시 조회해 결과를 확인한 대화 | 2-4 |
| 05_정책원복_restore.png | 정책 원복(restore) 조치안: 정책 바뀔 내용 · 지울 줄 | 2-4 |
| 06_AI작업과정.png | "AI 작업 과정"을 펼친 화면: 도구 이름 · 인자 · 결과 | 2-3 |
| 07_왼쪽_사용량_자동진단.png | 왼쪽 아래: 사용량 · 자동 진단 설정 | 2-3 |
| 08_Zabbix_장애메뉴.png | Zabbix 장애 메뉴의 "AI → AI 캔버스에서 진단" | 2-5 |
| 09_Zabbix_진단메모.png | 진단 결과가 Zabbix 장애 메모로 남은 모습 | 2-5 |
| 10_맥_ClaudeCode_netmcp.png | 맥 Claude Code에 netmcp를 붙여 질문한 화면 | 3장 |

---

## 진단 기록 다시 보기

[진단기록/](진단기록/)의 실행별 폴더 하나가 진단 한 건입니다.

| 파일 | 내용 |
|---|---|
| `meta.json` | 제목 · 상태 · 모델 · 조치안과 처리 이력 · 턴별 사용량 |
| `events.jsonl` | 화면에 그린 모든 사건을 시간순으로 (질문 · 도구 호출 · 결과 · 카드 · 답변) |
| `tools.jsonl` | 도구 호출 기록 (netmcp 쪽에서 남긴 것) |

폴더 밖 파일: `20261211_*.json` · `*.tools.jsonl` 은 캔버스를 만들기 전 `diagnose.sh`(명령줄)로 돌린 첫 시험 2건, `mac_claude_code.tools.jsonl` 은 맥 Claude Code에서 netmcp를 부른 기록, `auto.json` 은 자동 진단 설정입니다.

| 기록 | 영상 |
|---|---|
| 20261212-195027 | L1 (12/12 실시간 시연) |
| 20261212-194111 | L1 1차 시도. 진행은 끝까지 성공했지만 녹화 화면 일부가 잘려 다시 찍음. 사진 04에 씀 |
| 20261211-224511 · 231617 · 231146 · 230315 · 230437 · 225229 · 221616 · 232052 · 232141 | R1 · R2 · R3 · R4 · R5 · R6 · R7 · R8 · R9 |

캔버스 서버를 띄우고 이 폴더들을 `runs/` 아래에 두면, 화면 왼쪽 "진단 기록"에 나오고 **▶ 재생**으로 다시 볼 수 있습니다. 서버 없이 보실 때는 `events.jsonl`을 텍스트로 열면 됩니다.

---

## 시연 중 찾아서 고친 문제 (12/12)

| 증상 | 원인 | 고친 내용 |
|---|---|---|
| 진단 · 검증이 끝난 직후, 새로 올라온 조치안 카드에 "장비 미리보기" · "승인" 버튼이 안 보임 | 실행 상태가 "끝"으로 바뀔 때 머리글만 다시 그리고 카드는 다시 그리지 않음 | `index.html`의 `listen()` 상태 처리에서 화면 전체도 다시 그리게 함 (`schedule()` 한 줄 추가). 고친 뒤 짧은 시험 진단으로 끝나자마자 버튼이 보이는 것을 확인 |

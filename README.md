# 데이터센터 멀티사이트 운영 자동화 — 관리망 · 관제 · 자동화 · AI 진단

두 데이터센터(Site A · Site B)에 걸친 VXLAN EVPN 패브릭을 **한곳에서 보고, 한 번에 바꾸고, 안전하게 되돌리는** 운영 환경을 직접 만든 기록입니다.
네트워크 실무 과정의 파이널 팀 프로젝트에서 맡은 부분(관리망 · 관제 · 자동화)과, 그 위에 혼자 더 만든 AI 진단 · 작은 모델 감지 · ACI식 정책 모델을 담았습니다.

<p align="center">
  <a href="#시연-영상"><img src="docs/media/hero-overview.gif" width="880" alt="한눈에 보기: MFO 콘솔에서 배포와 드리프트 복구, Zabbix에서 링크 단절 감지, AI 진단에서 원인 특정과 승인 뒤 적용·검증"></a>
  <br><sub>MFO 콘솔(배포 · 드리프트 복구) → Zabbix 관제(링크 단절 감지) → AI 진단(원인 특정 · 승인 · 검증)을 약 30초로 줄인 화면입니다. 각 장면의 전체 영상은 아래 <a href="#시연-영상">시연 영상</a>에 있습니다.</sub>
</p>

| 20대 | 7초 | 21초 | 25 / 25 |
|:-:|:-:|:-:|:-:|
| Nexus · Arista 장비에 테넌트 10개를<br>미리보기 → 배포 → 원복 | 링크 단절을<br>Zabbix가 감지하기까지 | 실제 장애에서 AI가<br>원인을 찾기까지 (조회 12번) | 일부러 낸 어려운 장애에서<br>원인 · 조치 모두 맞음 |

| 항목 | 내용 |
|---|---|
| 기간 | 2026-11-27 ~ 12-24 (팀 발표 12/10, 이후 개인 추가 작업) |
| 환경 | 강의실 ESXi 위 PNETLab 가상 장비: Nexus 9000v · Arista vEOS · IOL 라우터 약 37대, Ubuntu 관리 서버 3대 |
| 내 역할 | 5명 팀에서 관리망 · 관제 · 자동화 담당. 패브릭(Site A · B · DCI · 외부망)은 다른 팀원이 구축 |
| 구현 | Python, Ansible(httpapi), Jinja2, Zabbix 7.0, git, Claude Code(헤드리스) + MCP, scikit-learn, gNMI, Batfish, FRR, Cilium · eBPF(XDP) |

<p align="center">
  <a href="#프로젝트-네-가지">프로젝트</a> ·
  <a href="#시연-영상">시연 영상</a> ·
  <a href="#구성">구성</a> ·
  <a href="#설계에서-고민한-점">설계에서 고민한 점</a> ·
  <a href="#폴더">폴더</a> ·
  <a href="#공개본에-대해">공개본에 대해</a>
</p>

---

## 프로젝트 네 가지

| | 프로젝트 | 한 줄 설명 | 확인한 결과 |
|---|---|---|---|
| 1 | [**관리망 · 관제 · 자동화**](01-dc-mgmt-automation/) (팀 프로젝트 중 내 담당) | 서비스망과 분리한 관리망, 두 사이트 · 두 벤더를 한 화면에서 보는 Zabbix, 직접 만든 오케스트레이터(MFO) | 테넌트 10개를 Nexus · Arista 20대에 미리보기 → 배포 → 원복. 손으로 바꾼 설정(드리프트) 찾아 되돌림. 링크 단절 7초 감지. 빈 장비를 승인 한 번으로 합류(ZTP) |
| 2 | [**AI 진단 캔버스**](02-ai-diagnosis-canvas/) (개인) | 장애가 나면 AI(Claude)가 장비 · Zabbix · MFO를 직접 조회해 원인을 찾고 조치안을 올림. 실제 변경은 사람이 승인한 뒤 MFO가 함 | 실시간 시연에서 21초 · 조회 12번에 원인 특정. 일부러 낸 어려운 장애 25건(모델 3종)에서 원인 · 조치 모두 맞음 |
| 3 | [**작은 모델로 장애 감지**](03-ml-anomaly-detect/) (개인) | Zabbix 수치 · 장비 로그로 Isolation Forest · 로그 분류 모델을 학습해 "평소와 다름"을 감지, 캔버스 자동 진단과 연결 | 로그 모델: 일부러 낸 장애 51건 중 8건 → 다시 학습 후 36건. 한계(손실 · 지연 · 트래픽 급증은 못 잡음)도 그대로 적음 |
| 4 | [**ACI식 정책 모델**](04-aci-policy-model/) (개인) | EPG · 계약 · L3Out · PBR 을 정책 파일 하나로 쓰고, 리프 ACL · 호스트 방화벽 · 쿠버네티스 정책 · XDP · APIC 객체를 생성. 바꾸기 전 영향 분석과 Batfish 증명, 카오스 · 내구 시험, gNMI 감시 | 가상 Cisco · Arista 는 ACL · PBR 을 집행하지 않아(직접 확인) 리눅스 미니 패브릭 · eBPF · SR Linux 로 실증: SR Linux 스위치 안 ACL 9/9, 두 사이트 36/36, 업링크 장애 끊김 23초 → 0.8초, ACL 삭제 감지 6초, Batfish 증명이 내 생성기 버그 1건을 찾음 |

---

## 시연 영상

그림을 누르면 영상(mp4)이 열립니다. 오른쪽 아래 숫자는 영상 길이입니다. 전체 18개는 [릴리스](https://github.com/jisung651-ops/dc-netops-portfolio/releases/tag/demo-v1)에 있습니다. 소리는 없습니다.

| | | |
|:-:|:-:|:-:|
| [![V1](docs/media/thumbs/dc-V1-tenant-deploy.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V1-tenant-deploy.mp4) | [![V2](docs/media/thumbs/dc-V2-drift-detect-fix.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V2-drift-detect-fix.mp4) | [![V3](docs/media/thumbs/dc-V3-rollback.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V3-rollback.mp4) |
| **V1 테넌트 배포**<br>정책 한 줄 → Nexus · Arista 각자 문법으로 생성 → 미리보기 → 적용 → 점검 | **V2 드리프트 감지 · 복구**<br>장비에서 한 줄을 손으로 지움 → "1건 다름" → 줄 비교 → 재배포 | **V3 원복**<br>정책 버전 고르기 → 장비별 지울 줄 미리보기 → 차이만 회수 |
| [![V4](docs/media/thumbs/dc-V4-ztp-join.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V4-ztp-join.mp4) | [![V5](docs/media/thumbs/dc-V5-link-down-monitoring.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V5-link-down-monitoring.mp4) | [![L1](docs/media/thumbs/ai-L1-live-incident-to-approval.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-L1-live-incident-to-approval.mp4) |
| **V4 ZTP 장비 증설**<br>설정 없는 Arista 리프 부팅 → 승인 → 관리 · 관제 · 패브릭 합류 | **V5 링크 단절 감지**<br>스파인 링크 차단 → Zabbix 맵 · 대시보드 · 메일 → 복구 | **L1 AI 진단 실시간 시연**<br>장애 → AI 진단 → 조치안 → 사람 승인 → MFO 적용 → AI 검증 |
| [![R3](docs/media/thumbs/ai-R3-dci-mtu-customer-report.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R3-dci-mtu-customer-report.mp4) | [![R6](docs/media/thumbs/ai-R6-mlag-mismatch-operator-correction.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R6-mlag-mismatch-operator-correction.mp4) | [![M1](docs/media/thumbs/ml-M1-small-model-detect-auto-diagnosis.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ml-M1-small-model-detect-auto-diagnosis.mp4) |
| **R3 고객 신고만으로 진단**<br>"큰 파일만 가끔 멈춘다" → 구간별 큰 패킷 ping → DCI 한쪽 MTU 1500 특정 | **R6 AI가 틀렸을 때**<br>첫 추정을 운영자가 반박 → 근거를 다시 보고 결론 수정 | **M1 작은 모델 감지 → 자동 진단**<br>모델 점수가 기준을 넘음 → Zabbix 장애 → 캔버스가 확인 · 원인 설명 |

<details>
<summary>영상 전체 목록 (18개)</summary>

| 묶음 | 영상 | 길이 | 내용 |
|---|---|---|---|
| 관리망 · 관제 · 자동화 | [V1 테넌트 배포](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V1-tenant-deploy.mp4) | 3:09 | 새 테넌트 양식 → 번호 자동 계산 → 장비별 생성 설정 → 미리보기 → 적용 → 점검 "모두 일치" |
| | [V2 드리프트 감지 · 복구](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V2-drift-detect-fix.mp4) | 2:41 | 장비에서 한 줄 삭제 → 점검 "1건 다름" · 줄 비교 → 재배포 → 일치 |
| | [V3 원복](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V3-rollback.mp4) | 4:01 | 정책 버전 선택 → 차이 · 장비별 지울 줄 미리보기 → 원복 커밋 → 회수 + 배포 |
| | [V4 ZTP 합류](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V4-ztp-join.mp4) | 2:44 | 빈 vEOS 부팅 → 승인 대기 → 승인 → 재부팅 → Day-1 → 합류 |
| | [V4b 증설 장비에 테넌트 배포](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V4b-new-leaf-tenant-deploy.mp4) | 1:15 | 합류한 B-LF-3에 기존 테넌트 배포 |
| | [V5 링크 단절 감지 · 복구](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V5-link-down-monitoring.mp4) | 5:03 | 링크 차단 → 맵 선 빨강 · 대시보드 · 메일 → 복구 → 해제 |
| | [V6 L2 확장 배포](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V6-l2-stretch-deploy.mp4) | 2:01 | 정책에 한 줄(사이트 간 L2 확장) → 양 사이트 리프 + BGW 7대 배포 |
| AI 진단 캔버스 | [L1 실시간 시연](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-L1-live-incident-to-approval.mp4) | 3:23 | 실제 장애 → 진단 → 미리보기 → 사유 입력 승인 → 배포 → 검증 → 드리프트 0 |
| | [R1 VLAN 누락 · 승인 조치 · 자동 검증](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R1-missing-vlan-approve-verify.mp4) | 2:39 | 빠진 줄과 바뀐 시각을 찾고 deploy → read 조치 |
| | [R2 승인 없는 정책 변경 원복](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R2-unapproved-change-restore.mp4) | 1:45 | 연락 문장만으로 정책 이력에서 되돌릴 버전을 찾아 restore |
| | [R3 DCI MTU · 고객 신고](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R3-dci-mtu-customer-report.mp4) | 2:16 | 구간별 큰 패킷 ping으로 ECMP 두 경로 중 한쪽 특정 |
| | [R4 링크 다운 자동 진단](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R4-link-down-auto-diagnosis.mp4) | 1:05 | 사람 없이 진단 시작, 30초 만에 "설정으로 내린 포트" |
| | [R5 NVE 피어 감소](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R5-nve-peer-drop.mp4) | 2:13 | 경로 · ping 정상까지 확인하고 L3VNI 라우터 MAC 소실로 좁힘 |
| | [R6 MLAG 불일치 · 운영자 정정](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R6-mlag-mismatch-operator-correction.mp4) | 3:50 | 틀린 추정 → 반박 → 근거 재확인 → 결론 수정 |
| | [R7 첫 진단 · 사이트 간 간헐 불통](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R7-first-diagnosis-intermittent-loss.mp4) | 3:30 | BGP · NVE · MTU · 경로를 차례로 확인, 대화로 정정 |
| | [R8 모델 비교 Haiku](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R8-model-compare-haiku.mp4) | 1:31 | R1과 같은 장애. 누락은 맞혔으나 근거를 놓침 |
| | [R9 모델 비교 Opus](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R9-model-compare-opus.mp4) | 3:01 | 같은 장애. 장비 로그에서 바뀐 시각을 직접 찾음 |
| 작은 모델 감지 | [M1 작은 모델 감지 → 자동 진단](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ml-M1-small-model-detect-auto-diagnosis.mp4) | 1:09 | 모델 경보 → Zabbix 장애 → 캔버스 자동 진단 |

R1~R9는 저장된 진단 기록을 캔버스의 재생 기능으로 다시 그린 화면이고, L1은 실제 장애를 만들어 진행한 녹화입니다.

</details>

---

## 구성

### 관리망 (서비스망과 분리)

관리 라우터 3대가 본사 NOC · 서울 DC · 부산 DC를 삼각형으로 잇고 OSPF로 길을 고릅니다. 전용선 하나가 끊겨도 나머지로 관리가 이어지는 것을 시험했습니다.

![관리망 구성도](docs/media/mgmt-network.png)

### 층마다 만들고 · 지키고 · 본다

![구현 한눈에](docs/media/dc-overview.png)

### AI 진단 캔버스 구조

AI는 조회와 제안까지만 합니다. 장비를 바꾸는 길은 "사람 승인 → MFO" 하나뿐입니다.

![AI 진단 캔버스 구조](docs/media/ai-canvas-architecture.png)

---

## 설계에서 고민한 점

| 고민 | 선택 | 이유 |
|---|---|---|
| 상용 컨트롤러(NDO · NDFC)를 쓸까 | 직접 만든 오케스트레이터(MFO) | 두 벤더(Cisco · Arista)를 같은 정책 파일 하나로 다루고, 미리보기 · 원복 동작을 직접 확인하려고 |
| 장비와 어떻게 통신할까 | NX-API · eAPI (Ansible httpapi). SSH는 Day-0 · 비상용만 | 결과를 구조화된 데이터로 받아 비교 · 검증하기 쉬움 |
| 원복을 어떻게 할까 | 설정 통째로 덮지 않고, 정책 버전 차이만큼만 회수 + 재배포 | 다른 사람이 손댄 설정까지 지우는 사고를 막으려고 |
| 관제와 자동화를 합칠까 | 분리 (Zabbix ↔ MFO 데이터를 직접 주고받지 않음) | 자동화 서버가 멈춰도 관제는 계속되게 |
| AI에게 장비 쓰기 권한을 줄까 | 안 줌. 읽기 전용 도구 14개만, 변경은 승인 뒤 MFO가 | AI 답은 틀릴 수 있음 (실제로 틀린 사례를 R6 · R7 영상에 남김) |

---

## 폴더

```
01-dc-mgmt-automation/   관리망 · 관제(Zabbix) · 자동화(MFO) · ZTP — 문서, 코드(5_코드), 시험 기록 · 사진
02-ai-diagnosis-canvas/  AI 진단 캔버스 — 문서, 코드(6_코드: canvas · netmcp · agent · eval), 진단 기록
03-ml-anomaly-detect/    작은 모델 감지 — 학습 · 채점 코드, 결과 표 · 그림
04-aci-policy-model/     ACI식 정책 모델 — 정책 · 생성기 · 시험 코드, 미니 패브릭 · 카오스 · XDP · SR Linux, 측정 결과(out)
docs/media/              이 README의 그림과 영상 썸네일
```

각 폴더의 README가 읽는 순서를 안내합니다. 문서는 모두 한국어입니다.

## 공개본에 대해

> [!NOTE]
> - 실습 환경(강의실 가상 장비 · 관리 서버)은 과정이 끝나면 없어지는 강의실 내부 환경입니다. 문서의 IP는 실습용 사설 주소 그대로이고, 강의실 인터넷 대역만 문서용 주소(203.0.113.x)로 바꿨습니다.
> - 실습 암호와 SNMP 커뮤니티는 `CHANGE_ME` · `CHANGE_ME_SNMP`로, 장비 설정 속 암호 해시는 `<removed>`로 바꿨습니다. 그대로 돌리려면 각 폴더 "따라 만드는 법"의 "고칠 값"을 보세요.
> - 팀원 이름은 역할로 바꿨고, 알림 메일 주소는 문서와 사진 모두 `alert@example.com`으로 바꿨습니다.
> - 팀 공동 작업물(패브릭 설계 · 발표 자료 등)은 넣지 않았습니다.

## 라이선스

[MIT](LICENSE)

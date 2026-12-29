# 데이터센터 두 곳의 운영 자동화 (관리망, 관제, 자동화, AI 진단)

네트워크 실무 과정 파이널 프로젝트에서 데이터센터 두 곳(Site A, Site B)을 잇는 VXLAN EVPN 패브릭을 5명이 함께 만들었고, 저는 그중 관리망과 관제, 자동화를 맡았습니다.
발표가 끝난 뒤에는 같은 환경 위에서 AI 진단, 작은 모델로 장애 감지, ACI식 정책 모델, 그리고 이 실습 환경 전체를 OVA 하나로 다시 세우는 랩 플랫폼을 혼자 더 만들어 봤습니다. 이 저장소는 그 기록입니다.

<p align="center">
  <a href="#시연-영상"><img src="docs/media/hero-overview.gif" width="880" alt="한눈에 보기: MFO 콘솔에서 배포와 드리프트 복구, Zabbix에서 링크 단절 감지, AI 진단에서 원인 특정과 승인 뒤 적용·검증, 랩 플랫폼에서 첫 설정·노드·영향 분석·랩 초기화"></a>
  <br><sub>MFO 콘솔에서 배포하고 드리프트를 되돌리는 장면, Zabbix가 링크 단절을 잡는 장면, AI가 원인을 찾고 승인 뒤 적용하는 장면, 랩 플랫폼에서 첫 설정부터 랩 초기화까지를 38초로 이어 붙였습니다. 전체 영상은 아래 <a href="#시연-영상">시연 영상</a>에 있습니다.</sub>
</p>

| 20대 | 7초 | 21초 | 25 / 25 |
|:-:|:-:|:-:|:-:|
| 테넌트 10개를 배포하고 원복한<br>Nexus, Arista 장비 수 | 링크가 끊기고 Zabbix가<br>알아채기까지 | 실제 장애에서 AI가<br>원인을 찾기까지 (조회 12번) | 일부러 낸 어려운 장애 중<br>원인과 조치를 모두 맞힌 수 |

| 항목 | 내용 |
|---|---|
| 기간 | 2026-11-27 ~ 12-29 (팀 발표는 12/10, 그 뒤는 개인 작업) |
| 환경 | 강의실 ESXi 위의 PNETLab 가상 장비 약 37대(Nexus 9000v, Arista vEOS, IOL 라우터)와 Ubuntu 관리 서버 3대 |
| 내 역할 | 관리망, 관제, 자동화. 패브릭(Site A, Site B, DCI, 외부망)은 다른 팀원들이 만들었습니다 |
| 사용한 것 | Python, Ansible(httpapi), Jinja2, Zabbix 7.0, git, Claude Code(헤드리스)와 MCP, scikit-learn, gNMI, Batfish, FRR, Cilium, eBPF(XDP), Cisco APIC(DevNet 시뮬레이터), VMware ESXi(govc), cloud-init, Prometheus, Grafana |

<p align="center">
  <a href="#프로젝트-다섯-가지">프로젝트</a> ·
  <a href="#시연-영상">시연 영상</a> ·
  <a href="#구성">구성</a> ·
  <a href="#설계에서-고민한-점">설계에서 고민한 점</a> ·
  <a href="#폴더">폴더</a> ·
  <a href="#공개본에-대해">공개본에 대해</a>
</p>

---

## 프로젝트 다섯 가지

### 1. [관리망, 관제, 자동화](01-dc-mgmt-automation/) (팀 프로젝트에서 제 담당)

서비스망과 따로 관리망을 깔고, 두 사이트와 두 벤더 장비를 Zabbix 한 화면에서 보게 했습니다. 장비 설정은 직접 만든 오케스트레이터(MFO)가 정책 파일을 보고 만듭니다.
테넌트 10개를 Nexus, Arista 20대에 미리보기, 배포, 원복까지 해 봤고, 누가 장비에서 손으로 바꾼 설정을 찾아 되돌리는 것, 링크 단절을 7초 만에 잡는 것, 빈 장비를 승인 한 번으로 패브릭에 넣는 것(ZTP)을 확인했습니다.

### 2. [AI 진단 캔버스](02-ai-diagnosis-canvas/) (개인)

장애가 나면 AI(Claude)가 장비, Zabbix, MFO를 직접 조회해서 원인을 찾고 조치안을 올립니다. 장비를 바꾸는 건 사람이 승인한 뒤 MFO가 합니다.
실시간 시연에서는 21초, 조회 12번 만에 원인을 찾았고, 일부러 낸 어려운 장애 25건(모델 3종)에서 원인과 조치를 모두 맞혔습니다. AI가 틀린 경우도 영상으로 남겼습니다.

### 3. [작은 모델로 장애 감지](03-ml-anomaly-detect/) (개인)

Zabbix 수치와 장비 로그로 Isolation Forest와 로그 분류 모델을 학습해서 "평소와 다르다"를 잡고, 그걸 캔버스 자동 진단에 연결했습니다.
로그 모델은 일부러 낸 장애 51건 중 처음엔 8건만 잡았고, 다시 학습한 뒤 36건까지 올렸습니다. 손실, 지연, 트래픽 급증은 여전히 못 잡습니다.

### 4. [ACI식 정책 모델](04-aci-policy-model/) (개인)

Cisco ACI처럼 EPG와 계약으로 정책을 쓰고, 그 파일에서 리프 ACL, 호스트 방화벽, 쿠버네티스 정책, XDP, APIC 객체를 만들어 봤습니다.
가상 Cisco, Arista는 ACL을 집행하지 않는다는 걸 직접 확인하고 나서, 리눅스 미니 패브릭과 SR Linux로 실제 차단을 보였습니다. 마지막엔 Cisco DevNet의 APIC 시뮬레이터에 같은 정책을 올려 APIC가 만든 리프 규칙이 제 계산과 맞는지 확인했고, GUI로 몰래 바꾼 설정을 웹소켓 알림으로 4초 안에 찾아 되돌렸습니다.


### 5. [실습 랩 플랫폼 labkit](05-lab-platform/) (개인)

앞의 프로젝트들을 하며 가장 오래 걸린 건 환경을 다시 세우는 일이었습니다. 그래서 OVA 하나를 ESXi에 배포하면 웹 포털에서 실습 VM을 찍어 내고, PNETLab에 EVPN 패브릭을 지어 테넌트 변경, 영향 분석, 준수 점검, 백업, 관제(Prometheus, Grafana)까지 하는 플랫폼을 만들었습니다.
인터넷이 없는 망을 기준으로 해서 이미지가 모두 OVA 안에 들어 있고, 새로 배포한 버전으로 8시간 내구 시험과 패브릭 회귀를 돌려 확인했습니다.

---

## 시연 영상

그림을 누르면 영상(mp4)이 열립니다. 오른쪽 아래 숫자가 영상 길이이고, 소리는 없습니다. 전체 29개는 [릴리스](https://github.com/jisung651-ops/dc-netops-portfolio/releases/tag/demo-v1)에 있습니다.

| | | |
|:-:|:-:|:-:|
| [![V1](docs/media/thumbs/dc-V1-tenant-deploy.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V1-tenant-deploy.mp4) | [![V2](docs/media/thumbs/dc-V2-drift-detect-fix.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V2-drift-detect-fix.mp4) | [![V3](docs/media/thumbs/dc-V3-rollback.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V3-rollback.mp4) |
| **V1 테넌트 배포**<br>정책 한 줄로 Nexus, Arista 설정을 각자 문법으로 만들고 미리 본 뒤 적용 | **V2 드리프트 찾기와 복구**<br>장비에서 한 줄을 손으로 지우면 점검이 "1건 다름"을 찾고, 재배포로 되돌림 | **V3 원복**<br>예전 정책 버전을 고르면 장비마다 지울 줄을 보여 주고 차이만 걷어 냄 |
| [![V4](docs/media/thumbs/dc-V4-ztp-join.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V4-ztp-join.mp4) | [![V5](docs/media/thumbs/dc-V5-link-down-monitoring.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V5-link-down-monitoring.mp4) | [![L1](docs/media/thumbs/ai-L1-live-incident-to-approval.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-L1-live-incident-to-approval.mp4) |
| **V4 ZTP 장비 증설**<br>설정이 없는 Arista 리프를 켜고 승인하면 관리, 관제, 패브릭에 들어옴 | **V5 링크 단절 감지**<br>스파인 링크를 끊으면 Zabbix 맵과 대시보드, 메일로 알림 | **L1 AI 진단 실시간 시연**<br>실제 장애를 AI가 진단하고, 사람이 승인하면 MFO가 적용, AI가 다시 확인 |
| [![R3](docs/media/thumbs/ai-R3-dci-mtu-customer-report.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R3-dci-mtu-customer-report.mp4) | [![R6](docs/media/thumbs/ai-R6-mlag-mismatch-operator-correction.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R6-mlag-mismatch-operator-correction.mp4) | [![M1](docs/media/thumbs/ml-M1-small-model-detect-auto-diagnosis.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ml-M1-small-model-detect-auto-diagnosis.mp4) |
| **R3 고객 신고만으로 진단**<br>"큰 파일만 가끔 멈춘다"는 말에서 시작해 DCI 한쪽 MTU 1500을 찾아냄 | **R6 AI가 틀렸을 때**<br>운영자가 첫 추정을 반박하자 근거를 다시 보고 결론을 고침 | **M1 작은 모델 감지와 자동 진단**<br>모델이 이상을 잡으면 Zabbix 장애가 뜨고 캔버스가 원인을 설명 |
| [![A1](docs/media/thumbs/aci-A1-apic-deploy-zoning-rules.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/aci-A1-apic-deploy-zoning-rules.mp4) | [![A2](docs/media/thumbs/aci-A2-apic-drift-websocket.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/aci-A2-apic-drift-websocket.mp4) | [![K0](docs/media/thumbs/kit-K0-full-walkthrough.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K0-full-walkthrough.mp4) |
| **A1 진짜 APIC에 정책 배포**<br>정책 파일을 APIC 시뮬레이터에 올리고, 리프 규칙이 계산과 같은지 확인한 뒤 지움 | **A2 몰래 바꾼 설정 찾아 되돌리기**<br>다른 세션이 GUI 설정을 바꾸면 웹소켓 알림으로 3.6초 만에 찾아 정책대로 되돌림 | **K0 랩 플랫폼 전체 흐름**<br>OVA 첫 설정부터 노드, 테넌트 변경, 영향 분석, 캡처, 랩 초기화, 웹 터미널까지 |

<details>
<summary>영상 전체 목록 (29개)</summary>

| 묶음 | 영상 | 길이 | 내용 |
|---|---|---|---|
| 관리망, 관제, 자동화 | [V1 테넌트 배포](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V1-tenant-deploy.mp4) | 3:09 | 새 테넌트를 양식에 넣으면 번호가 자동으로 정해지고, 장비별 설정을 미리 본 뒤 적용. 점검 결과 모두 일치 |
|  | [V2 드리프트 찾기와 복구](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V2-drift-detect-fix.mp4) | 2:41 | 장비에서 한 줄을 지우면 점검이 "1건 다름"을 찾고 줄 비교를 보여 줌. 재배포 후 다시 일치 |
|  | [V3 원복](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V3-rollback.mp4) | 4:01 | 정책 버전을 고르면 차이와 장비별로 지울 줄을 보여 줌. 원복 커밋 뒤 걷어 내고 다시 배포 |
|  | [V4 ZTP 합류](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V4-ztp-join.mp4) | 2:44 | 빈 vEOS를 켜면 승인 대기에 뜨고, 승인하면 재부팅과 Day-1 설정을 거쳐 합류 |
|  | [V4b 증설 장비에 테넌트 배포](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V4b-new-leaf-tenant-deploy.mp4) | 1:15 | 새로 들어온 B-LF-3에 기존 테넌트를 배포 |
|  | [V5 링크 단절 감지와 복구](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V5-link-down-monitoring.mp4) | 5:03 | 링크를 끊으면 맵의 선이 빨개지고 대시보드와 메일로 알림. 복구하면 해제 |
|  | [V6 L2 확장 배포](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V6-l2-stretch-deploy.mp4) | 2:01 | 정책에 사이트 간 L2 확장 한 줄을 넣고 양쪽 리프와 BGW 7대에 배포 |
| AI 진단 캔버스 | [L1 실시간 시연](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-L1-live-incident-to-approval.mp4) | 3:23 | 실제 장애를 진단하고, 사유를 적어 승인하면 배포와 검증까지. 끝나고 드리프트 0 |
|  | [R1 VLAN 누락, 승인 뒤 조치와 검증](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R1-missing-vlan-approve-verify.mp4) | 2:39 | 빠진 줄과 바뀐 시각을 찾아 deploy 후 read로 확인 |
|  | [R2 승인 없는 정책 변경 원복](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R2-unapproved-change-restore.mp4) | 1:45 | 연락 문장 하나로 정책 이력에서 되돌릴 버전을 찾아 restore |
|  | [R3 DCI MTU, 고객 신고](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R3-dci-mtu-customer-report.mp4) | 2:16 | 구간별로 큰 패킷 ping을 보내 ECMP 두 경로 중 문제 있는 쪽을 찾음 |
|  | [R4 링크 다운 자동 진단](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R4-link-down-auto-diagnosis.mp4) | 1:05 | 사람 없이 진단이 시작되고 30초 만에 "설정으로 내린 포트"라고 답함 |
|  | [R5 NVE 피어 감소](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R5-nve-peer-drop.mp4) | 2:13 | 경로와 ping은 정상인 걸 확인하고 L3VNI 라우터 MAC이 사라진 것으로 좁힘 |
|  | [R6 MLAG 불일치, 운영자 정정](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R6-mlag-mismatch-operator-correction.mp4) | 3:50 | 틀린 추정을 반박하자 근거를 다시 보고 결론을 고침 |
|  | [R7 첫 진단, 사이트 간 간헐 불통](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R7-first-diagnosis-intermittent-loss.mp4) | 3:30 | BGP, NVE, MTU, 경로를 차례로 보고 대화하면서 바로잡음 |
|  | [R8 모델 비교 Haiku](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R8-model-compare-haiku.mp4) | 1:31 | R1과 같은 장애. 누락은 맞혔지만 근거를 놓침 |
|  | [R9 모델 비교 Opus](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ai-R9-model-compare-opus.mp4) | 3:01 | 같은 장애. 장비 로그에서 바뀐 시각을 직접 찾음 |
| 작은 모델 감지 | [M1 작은 모델 감지와 자동 진단](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/ml-M1-small-model-detect-auto-diagnosis.mp4) | 1:09 | 모델 경보가 Zabbix 장애로 뜨고 캔버스가 자동으로 진단 |
| ACI식 정책 모델 | [A1 진짜 APIC에 정책 배포](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/aci-A1-apic-deploy-zoning-rules.mp4) | 3:41 | 객체 99개를 올리고 다시 읽어 비교, 리프에 배치한 뒤 계약 6개의 리프 규칙 확인, 마지막에 모두 지움 |
| | [A2 몰래 바꾼 설정 찾아 되돌리기](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/aci-A2-apic-drift-websocket.mp4) | 1:40 | 필터에 포트 추가, 계약에서 필터 빼기, 포트 범위 넓히기를 웹소켓 알림으로 찾아 되돌림. 위는 APIC 화면, 아래는 도구 출력 |
| 랩 플랫폼 | [K0 전체 운영 흐름](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K0-full-walkthrough.mp4) | 4:48 | 아래 여덟 개를 순서대로 이음 |
|  | [K1 첫 설정 마법사](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K1-setup-wizard.mp4) | 0:42 | OVA 배포 뒤 설정 코드, ESXi 연결, 배치, 노드 IP 풀, 암호를 넣고 적용 |
|  | [K2 노드 만들기](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K2-node-create.mp4) | 0:53 | 이름과 역할만 고르면 첫 부팅에 앱까지 켜진 VM이 나오고, 웹 터미널로 확인 |
|  | [K3 테넌트 변경과 승인](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K3-tenant-change-approval.mp4) | 0:39 | VLAN을 하나 더하면 장비별 설정을 미리 보여 주고, 승인하면 적용과 점검 |
|  | [K4 변경 전 영향 분석](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K4-impact-analysis.mp4) | 0:14 | 쓰고 있는 VLAN을 빼려 하면 끊기는 호스트를 찾아 높음으로 표시, 요청 반려 |
|  | [K5 여러 장비 명령과 설정 검색](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K5-multi-device-cli-search.mp4) | 0:36 | 장비 두 대에 show 명령을 한 번에 보내고 저장된 설정에서 문자열 찾기 |
|  | [K6 패킷 캡처](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K6-packet-capture.mp4) | 0:28 | 스파인 링크에서 30초를 잡아 프로토콜별 요약, pcap 받기 |
|  | [K7 랩 초기화](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K7-lab-reset.mp4) | 0:52 | 손으로 바꾼 장비 설정을 기준점과 다른 줄만 되돌려 원래대로 |
|  | [K8 웹 터미널](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K8-web-terminal.mp4) | 0:24 | 대시보드에서 장비 SSH를 바로 열고, 세션은 감사 기록에 남음 |

R1~R9는 저장해 둔 진단 기록을 캔버스의 재생 기능으로 다시 그린 화면이고, L1은 실제로 장애를 내고 찍은 녹화입니다.

</details>

---

## 구성

### 서비스 패브릭

서울(Site A)과 부산(Site B) 두 곳에 패브릭이 있고, 본사 백본의 DCI 라우터 두 대가 양쪽 BGW를 잇습니다(EVPN Multi-Site).
Site A에는 기존 Spine-Leaf(1세대)와 새로 만든 VXLAN EVPN 패브릭(2세대)이 같이 있고, 둘 사이에는 링크가 없습니다. 1세대는 사내용, 2세대와 Site B는 고객용 퍼블릭 DC입니다.
Site B의 리프는 Arista, 나머지는 Nexus입니다. B-LF-3은 나중에 ZTP로 붙인 장비이고, 외부망은 라우터, 스위치, ASA 방화벽이 두 줄로 이중화되어 있습니다.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/fabric-topology-dark.png">
  <img src="docs/media/fabric-topology.png" alt="서비스 패브릭 토폴로지: Site A 1세대 Spine-Leaf와 2세대 VXLAN EVPN, DCI 라우터 2대, Site B 패브릭(스파인 2, Arista 리프 3, 보더 리프 2, BGW 1)과 이중화된 외부망">
</picture>

### 관리망 (서비스망과 분리)

사이트마다 관리 서버와 관리 스위치가 있고, 장비의 관리 포트는 모두 여기에 붙습니다. 관리 대상은 관리 라우터까지 34대입니다. 관리 IP는 사이트 대역(10.255.0~2.0/24)에 역할별 끝자리를 붙여 정했습니다.
관리 라우터 3대는 전용선으로 삼각형을 이루고 OSPF로 길을 고릅니다. 전용선 하나를 끊어도 남은 길로 관리가 이어지는 걸 시험했습니다. 운영자는 접속망(10.99.34.0/24)에서 관리 서버로만 들어오고, 관리 서버는 두 망 사이를 라우팅하지 않습니다.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/mgmt-network-dark.png">
  <img src="docs/media/mgmt-network.png" alt="관리망 구성도: 운영자 접속망 아래 Site A, 본사 NOC, Site B. 각 사이트의 관리 서버와 관리 스위치에 장비 관리 포트가 붙고, 관리 라우터 3대가 전용선 3개로 연결">
</picture>

### 무엇을 어디서 하는지

굵게 쓴 항목은 발표 때 화면으로 보여 준 것이고, 나머지는 구현해서 시험 기록으로 남긴 것입니다.

| 층 | 만든다 (MFO 자동화) | 지킨다 (보호 · 안전장치) | 본다 (Zabbix 관제) |
|---|---|---|---|
| 관리망 | **독립 관리망, 2계층 운영**<br>Day-0와 Day-1 분리 | 관리 라우터 존 간 ACL<br>NX-API, eAPI 443 ACL<br>SSH 유휴 10분 종료 | **중앙 서버 + 사이트 수집 서버**<br>콘솔이 멈춰도 수집 계속<br>시각 기준 통일 (NTP) |
| 언더레이 (OSPF, PIM) | **ZTP 증설 (켜고 승인하면 합류)**<br>언더레이 설정도 정책에서 생성 | 정책 기준선으로 언더레이 감시<br>미사용 포트 차단, CoPP | **링크 단절 7초 감지와 메일**<br>OSPF, PIM 이웃 수 |
| 오버레이, 사이트 간 (EVPN, BGW) | **1세대 F&L, 2세대 EVPN 템플릿**<br>BGW 사이트 간 필터 대역 | BGW maximum-prefix<br>배포 전후 상태 확인 | NVE 피어, VNI, Multi-Site<br>사이트 간 연결 SLA |
| 테넌트, 호스트 (VRF, VNI, 포트) | **정책 한 줄로 VRF, VNI, 게이트웨이**<br>선택적 L2 확장, ARP 억제 | **드리프트 감지, 복구, 원복**<br>BPDU guard, storm-control<br>변경 사유 필수 | **구성 준수, 변경 추적 (누가, 언제, 무엇을)** |

### AI 진단 캔버스 구조

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/ai-canvas-architecture-dark.png">
  <img src="docs/media/ai-canvas-architecture.png" alt="AI 진단 캔버스 구조: 시작(장애, 질문) → 캔버스 서버 → Claude Code → netmcp → 장비, Zabbix, MFO 조회. 조치안은 운영자가 승인한 뒤에만 MFO가 실행">
</picture>

1. Zabbix 장애 목록에서 [진단]을 누르거나, 증상을 문장으로 적으면 캔버스 서버가 받습니다.
2. 캔버스 서버가 Claude Code를 헤드리스(`claude -p`)로 실행합니다. 내장 도구는 끄고 netmcp만 붙입니다.
3. AI가 쓸 수 있는 건 netmcp의 읽기 전용 도구 14개뿐입니다. show 명령은 허용 목록에 있는 것만 되고, 출력의 비밀번호 줄은 가립니다.
4. netmcp가 장비(NX-API, eAPI, SSH), Zabbix, MFO를 조회해서 결과를 돌려줍니다.
5. AI는 원인과 조치안을 카드로 올립니다. 운영자는 장비 미리보기를 보고 승인 여부를 정합니다.
6. 승인하면 캔버스 서버가 전용 계정으로 MFO를 불러 적용하고, AI가 같은 방법으로 다시 조회해서 고쳐졌는지 확인합니다.

맥의 Claude Code나 명령줄 예제도 ssh로 같은 netmcp를 씁니다.

---

## 설계에서 고민한 점

| 고민 | 선택 | 이유 |
|---|---|---|
| 상용 컨트롤러(NDO, NDFC)를 쓸까 | 오케스트레이터(MFO)를 직접 만듦 | Cisco와 Arista를 정책 파일 하나로 다루고, 미리보기와 원복이 어떻게 동작하는지 직접 보고 싶었음 |
| 장비와 어떻게 통신할까 | NX-API, eAPI (Ansible httpapi). SSH는 Day-0와 비상용으로만 | 결과를 구조화된 데이터로 받아야 비교하고 검증하기 쉬움 |
| 원복을 어떻게 할까 | 설정 통째로 덮지 않고, 정책 버전 차이만큼만 회수 + 재배포 | 다른 사람이 손댄 설정까지 지우는 사고를 막으려고 |
| 관제와 자동화를 합칠까 | 나눔 (Zabbix와 MFO는 데이터를 직접 주고받지 않음) | 자동화 서버가 멈춰도 관제는 계속되어야 해서 |
| AI에게 장비 쓰기 권한을 줄까 | 주지 않음. 읽기 전용 도구 14개만 주고, 변경은 승인 뒤 MFO가 | AI 답은 틀릴 수 있음 (실제로 틀린 경우를 R6, R7 영상에 남김) |

---

## 폴더

```
01-dc-mgmt-automation/   관리망, 관제(Zabbix), 자동화(MFO), ZTP. 문서와 코드(5_코드), 시험 기록, 사진
02-ai-diagnosis-canvas/  AI 진단 캔버스. 문서와 코드(6_코드: canvas, netmcp, agent, eval), 진단 기록
03-ml-anomaly-detect/    작은 모델 감지. 학습과 채점 코드, 결과 표와 그림
04-aci-policy-model/     ACI식 정책 모델. 정책과 생성기, 시험 코드, 미니 패브릭, SR Linux, APIC 도구, 측정 결과(out)
05-lab-platform/         실습 랩 플랫폼 labkit. 엔진과 포털, 이미지 빌더, 그림 사용 가이드, 운영 기록
docs/media/              이 README의 그림과 영상 썸네일
```

폴더마다 README에 읽는 순서를 적어 두었습니다. 문서는 모두 한국어입니다.

## 공개본에 대해

> [!NOTE]
> - 실습 환경(강의실 가상 장비와 관리 서버)은 과정이 끝나면 없어지는 강의실 내부 환경입니다. 문서의 IP는 실습용 사설 주소 그대로 두었고, 강의실 인터넷 대역만 문서용 주소(203.0.113.x)로 바꿨습니다.
> - 실습 암호와 SNMP 커뮤니티는 `CHANGE_ME`, `CHANGE_ME_SNMP`로, 장비 설정 속 암호 해시는 `<removed>`로 바꿨습니다. 직접 돌려 보려면 각 폴더 "따라 만드는 법"의 "고칠 값"을 보세요.
> - 팀원 이름은 역할로 바꿨고, 알림 메일 주소는 문서와 사진 모두 `alert@example.com`으로 바꿨습니다.
> - 팀이 함께 만든 것(패브릭 설계, 발표 자료 등)은 넣지 않았습니다.

## 라이선스

[MIT](LICENSE)

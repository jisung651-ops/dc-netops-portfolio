# 실습 랩 플랫폼 labkit (lab9)

앞의 네 프로젝트를 하면서 가장 시간이 많이 든 건 기능이 아니라 환경이었습니다. 관리 서버를 새로 깔고, IP와 계정을 손으로 넣고, PNETLab에 장비를 올려 패브릭을 다시 짓는 일을 몇 번이나 반복했습니다.
그래서 마지막으로, 그 반복을 한 번에 끝내는 작은 플랫폼을 만들었습니다. Nexus Dashboard처럼 "장비 하나 올리고 그 안에서 서비스를 켜는" 방식을 실습 랩 크기로 줄여 본 것입니다.

OVA 파일 하나를 ESXi에 배포하고 VM 콘솔에 나온 주소로 들어가면 첫 설정 화면이 뜹니다. 설정이 끝나면 웹 포털에서 실습용 VM(노드)을 이름과 역할만 정해 찍어 낼 수 있고, PNETLab이 있으면 스파인·리프 EVPN 패브릭을 지은 뒤 테넌트 변경, 준수 점검, 백업, 관제까지 같은 포털에서 합니다. 인터넷이 없는 망을 기준으로 만들어서, 노드 이미지와 앱 이미지가 OVA 안에 다 들어 있습니다.

배포판(OVA, 업그레이드 묶음)은 따로 떼어 낸 저장소 [labkit](https://github.com/jisung651-ops/labkit)의 [릴리스](https://github.com/jisung651-ops/labkit/releases/tag/v1.3.3)에서 받을 수 있습니다.

| 항목 | 내용 |
|---|---|
| 기간 | 2026-12-26 ~ 12-29 |
| 시험한 곳 | 강의실 PC의 VMware Workstation 위 중첩 ESXi 8.0.3, PNETLab 4.2.8의 NX-OSv 10.2.4 |
| 만든 것 | Python 엔진과 웹 포털(표준 라이브러리 위주), 골든 이미지 빌더, 컨트롤러 OVA, 서명한 업그레이드 묶음 |
| 단위 시험 | 134개, ESXi 없이 돌아갑니다 (`python -m unittest discover -s tests`) |
| 마지막 점검 | 1.3.2에서 8시간 내구 시험 48/49 (실패 1건은 시험하는 쪽 인터넷이 끊긴 것), 패브릭 회귀 전부 통과. 1.3.3은 중첩 ESXi에 새로 배포해 첫 설정을 일부러 틀리고 끊어 가며 다시 시험했고, 1.3.2에서 올리는 업그레이드도 확인 |

```
OVA 하나 (컨트롤러 + 노드 이미지 + 앱 이미지 8개)
    │  ESXi 에 배포 → VM 콘솔의 설정 코드 → 웹 첫 설정
    ▼
컨트롤러 lk-ctl  포털 :443 · 작업 큐 · 이미지 저장소 · Prometheus · Grafana
    │
    ├─ ESXi (govc)        노드 VM 찍어 내기. 첫 부팅 설정은 VMX guestinfo + cloud-init
    │                      노드 위에 앱(compose 묶음) 켜고 끄기
    │
    └─ PNETLab (REST, 콘솔) 의도 파일 → 주소·AS·링크 계산 → 랩 만들기 → 장비 설정
                           그 뒤 운영은 장비 API(NX-API) 와 gNMI 로
```

## 시연 영상

그림을 누르면 영상(mp4)이 열립니다. 소리는 없고, 기다리는 구간은 잘라 냈습니다.

| | | |
|:-:|:-:|:-:|
| [![K0](../docs/media/thumbs/kit-K0-full-walkthrough.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K0-full-walkthrough.mp4) | [![K1](../docs/media/thumbs/kit-K1-setup-wizard.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K1-setup-wizard.mp4) | [![K2](../docs/media/thumbs/kit-K2-node-create.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K2-node-create.mp4) |
| **K0 전체 운영 흐름**<br>아래 여덟 개를 순서대로 이은 것 | **K1 첫 설정 마법사**<br>설정 코드, ESXi 연결, 배치, 노드 IP 풀, 암호를 넣고 적용 | **K2 노드 만들기**<br>이름과 역할을 고르면 첫 부팅에 앱까지 켜진 VM이 나오고, 웹 터미널로 확인 |
| [![K3](../docs/media/thumbs/kit-K3-tenant-change-approval.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K3-tenant-change-approval.mp4) | [![K4](../docs/media/thumbs/kit-K4-impact-analysis.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K4-impact-analysis.mp4) | [![K5](../docs/media/thumbs/kit-K5-multi-device-cli-search.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K5-multi-device-cli-search.mp4) |
| **K3 테넌트 변경과 승인**<br>VLAN 하나를 더하면 장비별 설정을 미리 보여 주고, 승인하면 적용 뒤 점검까지 | **K4 변경 전 영향 분석**<br>쓰고 있는 VLAN을 빼려 하면 끊기는 호스트를 찾아 "높음"으로 표시하고 요청을 반려 | **K5 여러 장비 명령과 설정 검색**<br>장비 두 대에 show 명령을 한 번에 보내고, 저장된 설정에서 문자열을 찾음 |
| [![K6](../docs/media/thumbs/kit-K6-packet-capture.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K6-packet-capture.mp4) | [![K7](../docs/media/thumbs/kit-K7-lab-reset.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K7-lab-reset.mp4) | [![K8](../docs/media/thumbs/kit-K8-web-terminal.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/kit-K8-web-terminal.mp4) |
| **K6 패킷 캡처**<br>스파인 링크에서 30초를 잡아 프로토콜별로 요약하고 pcap으로 받음 | **K7 랩 초기화**<br>장비 설명을 손으로 바꿔 둔 뒤, 기준점과 다른 줄만 되돌려 25초 만에 원래대로 | **K8 웹 터미널**<br>대시보드에서 바로 장비 SSH를 열고, 세션은 감사 기록에 남음 |

## 만들면서 정한 것

ESXi 한 대만 있는 환경에서는 vCenter의 OVF 속성을 쓸 수 없습니다. 그래서 VM을 만들 때 VMX의 `guestinfo` 값으로 IP와 계정을 넘기고, 이미지 안의 cloud-init이 첫 부팅에 그걸 읽게 했습니다.
노드 목록은 따로 DB에 두지 않고 ESXi VM 주석에 적습니다. 컨트롤러를 지우고 다시 깔아도 노드를 그대로 다시 찾고, 주석이 `labkit:`으로 시작하지 않는 남의 VM은 건드리지 않습니다. 컨트롤러 두 대가 같은 ESXi를 쓰다가 서로의 노드를 지우는 버그를 새 배포 시험에서 찾았고, 주석에 주인 컨트롤러를 적어서 고쳤습니다.

패브릭 쪽은 lab5의 MFO에서 했던 방식을 가져왔습니다. 의도 파일에서 설정을 만들고, 바꾸기 전에 장비별 차이를 보여 주고, 승인한 뒤에만 적용합니다. 여기에 lab6·lab8에서 해 본 영향 분석과 드리프트 복구를 AI 없이 규칙으로 넣었습니다.
첫 설정은 장비 관리망이 아직 없을 때라 PNETLab 콘솔(telnet)로 넣고, 그다음부터는 NX-API로 합니다. 관제는 장비 API 수집(30초)과 gNMI(10초)를 Prometheus에 모아 Grafana로 봅니다.

배포 파일에는 제 개인 정보가 들어가면 안 돼서, OVA와 폴더를 훑어 메일 주소, 키, 잠기지 않은 암호, 찍어 낸 VM의 흔적을 찾는 점검(`image/scan_release.sh`)을 만들어 매번 돌렸습니다. 업그레이드는 서명한 묶음만 받고, 서명 키는 저장소 밖에 둡니다.

웹 터미널까지 넣은 1.3.1에서 기능 추가를 멈췄고, 그 뒤로는 새로 배포해 보면서 나온 버그만 고쳤습니다.

## 아직 못 한 것

Arista vEOS 이미지는 받을 수 없어서 혼합 패브릭의 일부 조합은 시험하지 못했습니다. 사이트를 잇는 BGW(EVPN Multi-Site)도 설정 줄만 확인했고, 두 사이트를 실제로 이어 보지는 못했습니다. 그러려면 NX-OSv가 여섯 대 넘게 필요했습니다.
통합 시험과 화면 점검은 컨트롤러에 대고 손으로 돌렸고, 패브릭을 늘 켜 두는 CI는 없습니다. 노드는 NIC가 하나뿐이고, vCenter는 시험하지 않았습니다.

## 읽는 순서

1. [사용 가이드](docs/guide.md): 처음 쓰는 사람 기준으로 OVA 배포부터 관리 화면까지, 번호를 붙인 화면으로 따라갑니다. 인쇄하거나 따로 보기 좋게 [PDF](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/labkit-guide-1.3.3.pdf)(64쪽)로도 받을 수 있습니다
2. [LABKIT.md](LABKIT.md): 원래 저장소의 README. 구성, 빠른 시작, 명령줄, 포털 배치
3. [노드·이미지·OVA](docs/nodes.md), [패브릭](docs/fabric.md), [운영](docs/operations.md), [플랫폼](docs/platform.md): 기능별 설명과 실측 기록, 만들면서 고친 것

문서의 IP는 강의실 실습용 사설 주소 그대로입니다. 암호는 설정 파일에 넣지 않고 환경 변수 이름만 적었습니다.

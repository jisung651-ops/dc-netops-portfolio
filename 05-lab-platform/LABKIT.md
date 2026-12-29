# labkit

ESXi 한 대에 실습 노드를 바로 찍어내는 작은 플랫폼입니다.
Ubuntu Server OVA 하나를 골든 이미지로 굽고, 이름·역할만 정하면 첫 부팅에 IP·계정·서비스까지 끝난 VM 이 나옵니다.
웹 포털에서 노드를 만들고 지우고, 노드 위에 앱(Grafana, NetBox 같은 compose 묶음)을 켜고 끕니다.
PNETLab 이 있으면 스파인·리프 EVPN/VXLAN 패브릭도 의도 하나로 지어 줍니다 (NX-OS·vEOS 혼합 또는 시스코 단일).
지은 패브릭은 관리망 API 로 계속 운영합니다: 테넌트 정책(추가·회수·미리 보기), 준수 점검, 설정 백업, 변경 이력, 관제(Prometheus·Grafana·경보), 경로 분석, 변경 전후 비교, 변경 전 영향 분석, 여러 장비 명령 실행 · 설정 검색, 패킷 캡처, 랩 초기화(기준점), 이미지 교체·장비 교체(RMA), 기존 장비 가져오기, 여러 패브릭에 같은 테넌트 배포(멀티 사이트), BGW 로 사이트 잇기(EVPN Multi-Site, 데모).
컨트롤러 자체는 감사 기록, API 토큰·OpenAPI·Ansible 모듈, 알림(웹훅·메일), 암호로 잠근 백업/복원, 백업 바깥 보관(Git · SFTP), 정기 리포트, 시스템 상태, 서명된 묶음만 받는 자체 업그레이드, 로그인 잠금을 갖습니다.

Nexus Dashboard 가 "장비 하나 올리고 그 안에서 서비스를 켜는" 방식이라면, labkit 은 그걸 실습 랩 크기로 줄인 것입니다.

```
              인터넷 되는 호스트 (빌드·부트스트랩)
              ├─ image/build_node_image.sh   OVA 디스크 → 골든 이미지
              ├─ labkit controller deploy    컨트롤러 장비 만들기 · 앱 이미지 넣기
              └─ labkit appliance build/export → labkit-controller-<버전>.ova (배포용 한 파일)
                         │
ESXi ────────────────────┼──────────────────────────────────────────────
  datastore1/labkit/images/node-2404-v2.vmdk        (골든 이미지)
  lk-ctl     컨트롤러: 포털 :443 · 엔진 · 관제(수집기·Prometheus·Grafana) · 이미지 저장소 :5000 · VM 콘솔 화면
  lk-…       노드: 역할(syslog, traffic, docker …) + 앱(monitoring, netbox …)
```

## 배포 형식

| 파일 | 쓰는 법 |
|---|---|
| `labkit-controller-<버전>.ova` | **이것 하나면 됩니다.** ESXi 에 배포 → 켜기 → VM 콘솔에 나온 주소로 접속 → 첫 설정 화면. 노드 이미지와 앱 이미지 8개가 안에 들어 있어 인터넷이 없어도 됩니다. 포털 **패브릭** 메뉴로 PNETLab 에 EVPN 패브릭을 짓고 운영까지 (1.3.1) |
| `node-2404-v2.vmdk` (+ `.sha256`) | 골든 이미지만 따로. CLI 로 쓰거나 다른 컨트롤러에 넣을 때 |
| 소스 (이 폴더) | 이미지를 다시 굽거나 역할·앱을 고칠 때 |

노드 이미지만 OVA 로 따로 내지는 않습니다. 배포 이미지는 암호가 잠겨 있고 키도 없어서, 컨트롤러 없이 배포하면 들어갈 방법이 없기 때문입니다 (일부러 그렇게 만듦).

## 무엇이 다른가

| | 보통 하는 방법 | labkit |
|---|---|---|
| VM 하나 만들기 | OVA 배포 → 콘솔 로그인 → IP·호스트명·계정 손으로 | `labkit node create syslog-1 -r syslog` 한 줄, 첫 부팅에 끝 |
| 설정 전달 | vCenter 의 OVF 속성 (단독 ESXi 에선 안 됨) | VMX `guestinfo` + cloud-init VMware 데이터소스 (단독 ESXi 에서 됨) |
| 노드 목록의 원본 | 별도 DB·엑셀 | ESXi VM 주석. 컨트롤러를 다시 깔아도 그대로 |
| NIC 찾기 | 이름(ens192 …)에 의존 | IP 에서 정한 고정 MAC 으로 찾음 (00:50:56:3a:xx:yy) |
| IP 충돌 | 배정표를 믿음 | 배정 전 주석 + ARP 로 한 번 더 확인 |
| 인터넷 없는 망 | 패키지·이미지 못 받음 | 패키지는 이미지에 굽고, 앱 이미지는 컨트롤러 저장소에서 |
| 남의 VM | 실수로 건드릴 수 있음 | 주석이 `labkit:` 인 VM 만 바꾸고 지움 |
| 시계 | 인터넷 NTP 를 기다림 | ESXi 호스트 시계를 따라감 (설정에 `ntp:` 를 두면 그쪽) |
| 처음 설치 | 설정 파일·명령 | OVA 배포 → VM 콘솔의 설정 코드 → 웹 마법사 |

## 구성

| 경로 | 내용 |
|---|---|
| `image/build_node_image.sh` | 골든 이미지 빌더. OVA 디스크를 붙이고 chroot 로 들어가 봉인, streamOptimized vmdk 로 |
| `image/provision.sh` | 빌더가 chroot 안에서 돌리는 부분: 업데이트·패키지, VM 용 커널(linux-virtual)만 남기기, 필요 없는 서비스 끄기, 점검 |
| `image/vbox_appliance.py` | ESXi 없이 OVA 굽기. VirtualBox 안 빌드 VM 에서 ESXi 빌드와 같은 함수(설치·앱·봉인)를 돌리고, VMware OVF 를 직접 써서 묶음 |
| `image/scan_release.sh` | 배포 전 점검. vmdk·OVA·폴더에 메일·키·잠기지 않은 암호·찍어낸 VM 흔적이 남았는지 |
| `labkit/` | 엔진. `config` 설정 · `esxi` govc · `ipam` IP·MAC · `cloudinit` 첫 부팅 · `catalog` 역할·앱 · `nodes` 수명 주기 · `apps` 앱 배포 · `controller` 장비 설치·업그레이드 · `appliance` OVA 만들기 · `setup` 첫 설정 마법사 · `console` VM 콘솔 화면 · `tls` 포털 인증서 · `monitor` 관제 수집기·gNMI 대상 · `monstack` Prometheus·Grafana·gnmic · `ops` 사건 묶기·데이터 상태 · `cli` · `web` 포털 |
| `roles/*.yml` | 역할 카탈로그 (첫 부팅에 굽는 설정): base, syslog, traffic, snmp-poller, docker, controller |
| `apps/<이름>/` | 앱 카탈로그 (compose 묶음): monitoring, netbox, oxidized, uptime-kuma, gnmic |
| `labkit/fabric/` | PNETLab 패브릭: `model` 의도→주소·AS·관리망 · `platforms` 이미지·호환 · `render` + `templates/` 벤더별 설정(회수 포함) · `pnet` API · `term` 콘솔 · `api` NX-API·eAPI · `verify` 확인 · `deploy` 단계 · `confdiff` 설정 비교(장비가 보여 주는 형태 차이 흡수) · `policy` 테넌트 정책·변경 요청·승인·되돌리기·준수·백업·이력 · `store` 포털 저장 · `snapshot` 변경 전후 비교 · `path` 경로 분석 · `endpoints` 엔드포인트 위치 · `ports` 인터페이스 · `resources` VLAN·VNI·주소 풀 · `techsupport` 기술 지원 묶음 · `lifecycle` 이미지 교체·RMA · `brownfield` 기존 장비 가져오기 · `orch` 멀티 사이트 · `multisite` 사이트 연결(BGW · DCI, 데모) · `impact` 변경 전 영향 분석 · `runcmd` 읽기 명령 · 설정 검색 · `baseline` 랩 초기화 · `capture` 패킷 캡처 |
| `labkit/webterm.py` | 웹 터미널: WebSocket · 노드/장비 SSH · PNET 콘솔 telnet · 세션 기록 |
| `labkit/system.py` · `rbac.py` · `apidoc.py` · `migrate.py` · `offsite.py` · `report.py` | 플랫폼: 백업 바깥 보관 · 정기 리포트 · 사용자 · 역할(관리자 · 운영자 · 조회, 승인 분리) · 감사 기록 · API 토큰 · 알림 · 암호 백업/복원 · 포털 암호 · 시스템 상태 · 서명한 릴리스 묶음·자체 업그레이드 · OpenAPI 문서 · 자료 형식 옮기기 |
| `labkit/web.py` · `routes_fabric.py` · `routes_system.py` · `views.py` · `jobs.py` | 포털 서버(인증 · 로그인 잠금 · TLS) · 패브릭/시스템 API · 화면용 묶음 조회 · 작업 큐 |
| `labkit/static/` | 포털 화면: `core` 틀·개요 · `infra` 노드 · `monitor` 관제 · `fabric` 패브릭 · `orch` 멀티 사이트 · `admin` 설정 · `term` 웹 터미널 · `app.css` |
| `labkit/e2e.py` | 통합 시험 (돌고 있는 컨트롤러 · 패브릭에 API 토큰으로) |
| `tools/smoke_ui.py` | 화면 점검: 헤드리스 Chrome 으로 로그인해 화면 33개를 하나씩 열고 스크립트 오류 · 빈 화면 · 불러오기 실패를 찾음 (표준 라이브러리만, 바꾸는 요청 없음). `--theme light` · `--user` 로 역할별 |
| `tools/soak.py` | 내구 시험: 정한 시간 동안 간격마다 상태(메모리 · 디스크 · 서비스 · 컨테이너) · 노드 만들기 → 웹 터미널 → 지우기 · 백업 · 리포트를 돌리고 바퀴마다 한 줄 기록 (표준 라이브러리만) |
| `ansible/` | Ansible 모듈 `labkit_tenant` + 예시 플레이북 (API 토큰으로) |
| `tests/` | ESXi 없이 도는 단위 시험 (134개). 원래 저장소에서는 GitHub Actions 가 Python 3.10 · 3.12 에서 시험 · 화면 스크립트 문법 · 꾸러미 만들기를 확인 (공개본에는 워크플로 파일 없음) |
| `labkit.example.yml` | 설정 예시. 암호는 환경 변수 이름만 |
| `fabric.example.yml` | 패브릭 의도 예시 (혼합 2+2, 테넌트 하나) |

## 빠른 시작

```bash
# 0) 인터넷 되는 리눅스 호스트에서: OVA 디스크로 골든 이미지 굽기
tar -xOf Ubuntu.ova Ubuntu-disk1.vmdk > base.vmdk
sudo image/build_node_image.sh --release base.vmdk node-2404-v2.vmdk
sudo image/scan_release.sh image node-2404-v2.vmdk

# 1) 설정
cp labkit.example.yml labkit.yml            # ESXi·포트 그룹·IP 풀
export LABKIT_ESXI_PASS='…'
labkit image import node-2404-v2.vmdk node-2404-v2
labkit status

# 2) 노드
labkit role list
labkit node create syslog-1 -r syslog         # 첫 부팅·역할 점검까지 기다림
labkit node create t1 -r traffic --cpu 4 --disk 40
labkit node list
labkit node ssh syslog-1 'ls /var/log/remote'
labkit node rm t1 -y

# 3) 컨트롤러 장비 + 포털 (C)
export LABKIT_WEB_PASS='…'
labkit controller deploy ctl --ip 10.99.34.120 --sync
# → https://10.99.34.120/  (노드 · 카탈로그 · 앱 켜기/끄기 · 작업 로그. http 로 오면 https 로 넘김)
labkit controller upgrade 10.99.34.120        # 설정은 두고 엔진·포털만 새로

# 4) 배포용 컨트롤러 OVA (앱 이미지·노드 이미지 내장). 서명 키가 없으면 먼저 한 번
labkit release --keygen                       # ~/.config/labkit/release_ed25519 (저장소 밖에 둘 것)
labkit appliance build appbuild --ip 10.99.34.140 --image node-2404-v2.vmdk
labkit appliance export appbuild --out ./release
sudo image/scan_release.sh image release/labkit-controller-<버전>.ova
labkit release                                # 포털 업그레이드용 서명 묶음 → dist/labkit-<버전>.tar.gz
```

### ESXi 없이 굽기 (VirtualBox)

ESXi 를 못 쓸 때 윈도 PC 의 VirtualBox 로 같은 OVA 를 굽습니다. 하드웨어만 다르고 단계와 함수는 같습니다.

| 단계 | 어디서 | 하는 일 |
|---|---|---|
| 준비 | PC | VirtualBox 는 앱 기능만 설치(`ADDLOCAL=VBoxApplication`, 네트워크 드라이버 없음). NAT 네트워크 `10.0.9.0/24`, Ubuntu OVA 로 빌드 VM(4 vCPU·8 GB, 작업 디스크 80 GB), 공유 폴더(빌드 VM → PC 로 큰 파일) |
| 노드 이미지 | 빌드 VM | `sudo image/build_node_image.sh --release <OVA 디스크> node-2404-v2.vmdk` |
| 시드 | 빌드 VM | `vbox_appliance.py seed node-2404-v2.vmdk app.vdi 10.0.9.20` — 골든 이미지 복사본에 임시 NoCloud 시드 |
| 켜기 | PC | app.vdi 로 VM(EFI·SATA·virtio, MAC 은 seed 가 알려 준 값) 만들어 켬 |
| 설치·봉인 | 빌드 VM | `vbox_appliance.py install 10.0.9.20 node-2404-v2.vmdk` — 꺼지면 디스크를 빌드 VM 으로 |
| 점검·묶기 | 빌드 VM | `vbox_appliance.py verify app.vdi` (종료 로그 비우기·빈 공간 0·봉인 19개 점검) → `export app.vdi ./release` → `scan_release.sh image` |

`LK_SRC` 가 가리키는 소스 트리가 OVA 에 들어갑니다(예: `git archive <태그>`). 서명은 `LABKIT_RELEASE_KEY` 옆 `.pub` 만 있으면 되고, 개인 키는 빌드 VM 에 두지 않습니다.
OVF 는 ESXi 빌드와 같은 하드웨어(vmx-20·EFI·pvscsi·vmxnet3)로 씁니다. VirtualBox 로 가져와 시험할 때는 EFI 를 손으로 켭니다.
qemu 가 만든 streamOptimized 디스크는 끝에 0 섹터가 여러 개 붙습니다. VMware 는 첫 0 섹터를 끝 표시로 보고 거기까지만 해시를 내서 Workstation 가져오기가 매니페스트 불일치로 실패하므로, `export` 가 마지막 그레인 뒤에 끝 표시 하나만 남기고 자릅니다.

### OVA 를 받은 쪽

1. ESXi 호스트 클라이언트 → 가상 머신 생성/등록 → OVF 또는 OVA 파일에서 배포 → 포트 그룹 고르기 → 켜기
2. VM 콘솔에 주소와 **설정 코드**가 나옵니다. DHCP 가 없으면 콘솔 메뉴 `1` 로 고정 IP 를 넣습니다
3. 브라우저로 그 주소에 들어가 첫 설정: 설정 코드 → ESXi 주소·계정(연결 확인) → 데이터스토어·포트 그룹 고르기 → 노드 IP 풀 → 포털 암호
4. 적용하면 OVA 안 노드 이미지를 데이터스토어로 가져오고 포털 로그인 화면으로 바뀝니다

콘솔 화면 글자는 영어입니다. 리눅스 텍스트 콘솔에 한글 글꼴이 없어서입니다.

| VM 콘솔 | 첫 설정: 배치 | 적용 |
|---|---|---|
| ![콘솔](docs/media/guide/10-console-first.png) | ![배치](docs/media/guide/16-setup-3-place.png) | ![적용](docs/media/guide/20-setup-6-done.png) |

포트 그룹은 컨트롤러 자신의 NIC MAC 으로 찾아 기본값으로 둡니다. 화면: [설정 코드 입력](docs/media/guide/13-setup-1-code.png)

## 문서

| 문서 | 내용 |
|---|---|
| **[사용 가이드 (그림)](docs/guide.md)** | **처음 쓰는 사람용: OVA 배포 → 콘솔 → 첫 설정 → 노드 → 패브릭 → 테넌트 변경 → 분석 · 관제 · 관리, 단계마다 번호 붙인 화면 66장** |
| [노드 · 이미지 · OVA](docs/nodes.md) | 골든 이미지 · 노드 · 앱 · 컨트롤러 OVA 실측, 만들며 고친 것 |
| [패브릭](docs/fabric.md) | PNETLab 에 EVPN/VXLAN 패브릭 짓기, 호환 이미지, 쓰는 법, 실측 |
| [운영](docs/operations.md) | 테넌트 정책 · 준수 · 백업 · 이력 · 분석 · 영향 분석 · 명령 · 검색 · 랩 초기화 · 패킷 캡처 · 이미지 교체 · RMA · 브라운필드 · 멀티 사이트 · 관제 |
| [플랫폼](docs/platform.md) | 감사 · API 토큰 · OpenAPI · Ansible · 알림 · 백업/복원 · 바깥 보관 · 정기 리포트 · 자체 업그레이드 · **보안** · HTTPS · 통합 시험 |
| [Ansible](ansible/README.md) | `labkit_tenant` 모듈 |

가이드를 그림이 들어간 HTML 한 파일과 PDF 로 만들려면 `python tools/guide_html.py` (markdown-it-py · Chrome 필요, 결과는 `dist/`).

## 포털 화면 배치

| 화면 | 배치 |
|---|---|
| 개요 | 머리 띠(ESXi · PNETLab 연결, 새로 고침 · 패브릭 만들기) → KPI 5칸(아이콘) → 왼쪽: 패브릭 카드(벤더 배지 · 정상 대수 · 준수 · 테넌트) + 새 패브릭 카드 · 최근 작업, 오른쪽: 경보 · 환경 |
| 패브릭 | 머리: 상태 알약(장비 · 준수 · 경보 · 승인 대기) + 주 동작(검증 · 준수 점검) + `작업` 메뉴. 탭 6개 = **대시보드 · 구성 · 변경 · 분석 · 수명주기 · 설정**, 각 탭 아래 2단 메뉴 (예: 변경 → 변경 요청 · 이력 · 전후 비교 · 백업). 대시보드 = KPI + 토폴로지 + 경보·최근 변경 + 인벤토리. 지우기 · 다시 만들기는 설정 탭 위험 구역 |
| 머리줄 | 빠른 찾기(`/` 키: 메뉴 · 패브릭 · 장비 이름 · 관리 주소 · 테넌트) · 경보 종 · 환경 설정 · 로그아웃 |
| 환경 설정 | 다크(기본) · 라이트 · 시스템 따름, 강조색 6가지, 글자 크기, 밀도, 첫 화면, 메뉴 접기, 시간 표시, 자동 새로 고침 주기, 움직임 줄이기, Grafana 테마 맞춤. 브라우저마다 저장 |
| 설정 | 왼쪽 세로 메뉴(포털 암호 · 알림 · API 토큰 · 백업·복원 · 업그레이드) + 오른쪽 내용 |

글꼴은 Pretendard(OFL), 아이콘은 Lucide(ISC)를 포털 안에 넣어 인터넷 없이 씁니다 (`labkit/static/LICENSES.txt`).

참고한 것: Juniper Apstra 블루프린트 탭(대시보드 · 분석 · 변경 대기 · 적용됨), PatternFly 의 2단 탭 · 주-상세(drawer) 패턴, GitHub 설정의 세로 메뉴와 위험 구역.

## 남은 것

- PNET 없이도 되는 패브릭: 노드 VM 에 FRR 을 올려 같은 의도로 EVPN 패브릭
- 노드 NIC 여러 개 (역할에 포트 그룹 목록)
- 패브릭 호환 표의 미검증 조합(veos-4.25.7M 스파인) 시험. Arista 이미지는 받을 수 없어 보류
- 사이트 연결(BGW · Multi-Site)은 데모. 설정 줄은 NX-OSv 10.2.4 에서 확인했지만 두 사이트를 실제로 이어 본 적은 없음 (NX-OSv 6대 이상 필요)
- 통합 시험(`labkit.e2e`)과 화면 점검(`tools/smoke_ui.py`)은 컨트롤러에 대고 손으로 돌림. 시험 패브릭을 늘 켜 두는 CI 는 없음 (단위 시험만 GitHub Actions)
- ESXi 가 NTP 를 안 쓰면 랩 전체 시계가 같이 틀림 → ESXi 쪽에서 NTP 를 켜는 것을 권장

## 한계

- ESXi 단독 호스트 기준입니다. vCenter 는 govc 가 같이 되지만 시험하지 않았습니다.
- 노드는 NIC 하나입니다. 여러 NIC 는 역할에 포트 그룹 목록을 두는 식으로 늘릴 수 있습니다.
- 패브릭은 PNETLab 4.2.8 에서만 시험했습니다. 작업은 패브릭마다 따로 돌지만, PNET 계정마다 열린 랩이 하나라 PNETLab 을 실제로 쓰는 단계(짓기 · 지우기 · 콘솔)는 한 줄로 기다립니다. 장비 API 로만 하는 점검 · 테넌트 적용은 다른 패브릭과 같이 돕니다.
- NX-OSv 의 gNMI 인증서는 장비가 처음 켤 때 스스로 만든 것이고 **1일짜리**입니다. 수집기는 검증하지 않고(skip-verify) 붙으므로 만료돼도 수집은 계속됩니다. 실장비라면 `crypto ca` 로 인증서를 넣고 `grpc certificate` 로 지정하세요.
- NX-OSv 에서 `feature grpc` 를 껐다 켜면 몇 분~십여 분 "enabled(not-running)" 에 머뭅니다. 껐다 켜지 말고, 꼬이면 장비를 재부팅하세요.
- vEOS 는 OpenConfig OSPF 를 안 주고, NX-OSv 카운터는 위처럼 보정이 필요합니다. 장비 API 수집(30초)이 기준이고 gNMI(10초)는 더 촘촘한 그래프용입니다.
- 포털 인증서는 스스로 서명한 것이라 처음 접속 때 브라우저가 경고합니다. 콘솔의 지문과 맞춰 보거나 자기 인증서로 바꾸세요.

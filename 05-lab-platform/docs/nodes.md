[← README](../README.md)

# 노드 · 이미지 · 컨트롤러 OVA

## 결과 (ESXi 8.0.3 한 대, 12/26 실측)

![노드 목록](media/guide/27-nodes.png)

| 무엇 | v1 | v2 (지금) |
|---|---|---|
| 골든 이미지 | 패키지 788개, vmdk 2.0 GB | **0.78 GB**, 패키지 726개. 커널은 VM 용(linux-virtual)만, 펌웨어·snapd·ModemManager·자동 업데이트 뺌 |
| 이미지 빌드 | 52분 | 22분 |
| 이미지 가져오기 | 79초 | 35초 |
| 노드 부팅 (systemd) | 58~70초 (cloud-init 38초) | **28.5초** (cloud-init 7초) |
| 노드 하나 (CLI, traffic) | 66초 | **58초**: 링크드 클론 → 부팅 → guestinfo 로 이름·IP·키 → 역할 서비스 → 점검 |

| 무엇 | 값 |
|---|---|
| 포털에서 노드 + 앱 2개 | 노드 68초 + monitoring 32초 + uptime-kuma 45초 = 클릭부터 Grafana 까지 약 2분 25초 |
| 앱 5개 | monitoring·uptime-kuma·netbox·oxidized·gnmic 모두 노드에서 켜서 맥에서 열림. netbox 는 첫 실행 DB 준비에 약 10분 |
| 노드 디스크 | 링크드 클론이라 처음 1 MB. 이미지보다 크게 달라면 thin 데이터 디스크를 붙여 첫 부팅에 LVM 으로 합침 |
| 앱 이미지 옮기기 | pull → save 스트림 → load → push. 부트스트랩 호스트 디스크는 그대로 |
| 컨트롤러 OVA | 1.1.3: 2.59 GiB 한 파일 (OS + 포털 + 패브릭·운영·관제 + 앱 이미지 8개 + 노드 이미지 + 업그레이드 신뢰 키), sha256 `57a32c2b…`. 빌드 + 내보내기 23분, ESXi 배포 98초. 배포 점검(scan_release) 통과. (1.0.0: 2.57 GiB, `060c7802…`) |
| 첫 설정 마법사 | 설정 코드 → ESXi 확인 → 노드 이미지 가져오기 35초 → 포털 전환. 그 컨트롤러로 노드 + 앱(내장 저장소에서 받음) 54.5초 (0.2.0). 1.0.0 은 새로 배포 → 콘솔 고정 IP → 마법사(노드 이미지 35초) → 서비스 5개 · 컨테이너 4개 · OpenAPI 56개 경로 · 토큰 만들기·Bearer·지우기 · 감사 기록 · PNET 연결 · 호환 표, 포털 자체 업그레이드(7초)까지 확인. 1.1.3 은 같은 순서에 더해 서명 없는 묶음 거절 · 서명 묶음 통과 · 백업 암호 · 포털 암호 바꾸기 · 로그인 잠금까지 확인 |
| traffic 노드 | HTTP 8080 응답, iperf3 1.33 Gbps |
| 시험 | 단위 시험 79개 (ESXi·PNET 없이) + 통합 시험 `labkit.e2e` (돌고 있는 패브릭에) |

만들면서 걸린 것과 고친 것:

| 증상 | 원인 | 고침 |
|---|---|---|
| 첫 노드가 initramfs 셸로 떨어짐 | chroot 안 `update-grub` 이 root 를 빌드용 매핑 이름으로 적음 | 빌더가 grub.cfg 를 실제 LV 경로로 바꾸고 남았으면 실패 |
| 노드 디스크가 25·100 GB 통째로 할당 | `datastore.cp` 는 thin 지정 불가 | 링크드 클론 + thin 데이터 디스크 |
| 역할 점검만 실패 | 배포 이미지는 암호를 잠가서 sudo 가 암호를 물음 | cloud-init 사용자에 암호 없는 sudo (클라우드 이미지와 같게) |
| 포털만 govc 실패 | systemd 작업 폴더가 `/`(읽기 전용) | `WorkingDirectory=/var/lib/labkit` |
| 배포 점검에 설치기 로그가 걸림 | 원본 OVA 설치기 로그·syslog 가 남음 | `--release` 가 /var/log 를 모두 비움 (v2 이미지부터) |
| 노드마다 부팅이 30초 늦음 | 내 설정 `90-labkit.cfg` 를 패키지의 `90_dpkg.cfg` 가 뒤에서 덮음 → cloud-init 이 GCE 메타데이터를 찾느라 DHCP 30초 대기 | `99-labkit.cfg` 로. 부팅 70 → 28.5초 |
| 옛 커널이 이미지에 남음 | 빌드 호스트의 실행 중 커널과 같은 버전이라 apt 가 지우기를 거부 | chroot 안에서 그 단계만 `uname -r` 을 다르게 보이게 하고 지움, 커널 하나인지 점검 |
| `postgres:16-alpine` 옮기기 실패 | `/` 없는 이름의 `:` 를 저장소 주소로 봄 | 이름 풀이 고치고 시험 추가 |
| gnmic·oxidized 가 빈 목록에서 멈춤 | 장비 0개면 종료 | gnmic 은 파일 로더(30초마다 다시 읽음), oxidized 는 문서용 주소 예시 한 줄 |
| 재시작 반복 앱을 "켜짐"으로 보고 | compose up 성공만 봄 | 올린 뒤 15초 지켜보고 재시작·멈춤이면 실패 + 로그 |
| 어플라이언스 첫 부팅이 멈춤 | firstboot 가 포털을 재시작 → 포털은 firstboot 가 끝나길 기다림 (교착) | firstboot 에서는 재시작 안 함, 콘솔 메뉴는 `--no-block` |
| DHCP 없는 망에서 부팅 2분 대기 | cloud-init 기본 DHCP 를 기다림 | 어플라이언스 DHCP 를 선택(optional)으로, 고정 IP 는 콘솔 메뉴 |
| OVA 에 빌드 VM 이름·주석이 남음 | ESXi 가 내보낸 OVF 형식이 예상과 다름 (`ovf:required` 속성, `VirtualSystemIdentifier`) | 정리 뒤 빌드 VM 이름이 어디든 남아 있으면 멈추게 함 |
| 마법사가 DCI 포트 그룹을 기본으로 | 목록 첫 항목. 자기 포트 그룹을 IP 로 찾았는데 콘솔에서 IP 를 막 바꾸면 VMware Tools 가 새 IP 를 늦게 알림 | 자기 NIC 의 MAC 으로 먼저 찾고, 서버도 고른 값이 ESXi 에 있는지 확인 |
| 컨트롤러에서 `labkit status` 가 권한 오류 | 설정·암호 파일은 labkit 계정만 읽음 | CLI 가 labkit 계정으로 바꿔 실행. 공개키 문자열을 파일 경로로 stat 하지 않게 |
| 설정 코드를 콘솔에서 잘못 읽음 (1.1.2) | 콘솔 글꼴에서 Z 와 2 가 거의 같음 (`Z2H3` 를 `ZZH3` 로) | 코드 글자에서 Z·S·B 를 빼고, 입력은 Z→2 · S→5 · B→8 로 맞춰 비교 (1.1.3) |
| 같은 ESXi 를 쓰는 두 번째 컨트롤러가 첫 컨트롤러의 노드를 자기 것으로 보고 지움 (1.3.1 새 배포 시험) | VM 주석에 labkit 표시만 있고 어느 컨트롤러 것인지가 없었음 | 노드 주석에 주인(컨트롤러 폴더)을 적음. 남의 노드는 목록에서 빠지고 켜기 · 끄기 · 지우기 · 같은 이름 만들기를 거절. 주소 고르기는 남의 노드 주소도 피함. 주인이 없는 1.3.1 이전 노드는 모두에게 보임 (1.3.2) |
| 지운 노드 IP 를 몇 분간 안 줌 | 오래된 ARP 기록(MAC 이 남은 확인 중 상태)을 "쓰는 중"으로 봄 | MAC 이 labkit 규칙 MAC 이고 확인 중이면 지운 노드의 흔적으로 봄. 모르는 MAC 은 그대로 막음 |

화면: [개요](media/guide/22-overview.png) · [노드의 앱](media/guide/28-node-apps.png) · [새 노드](media/guide/25-node-new.png) · [카탈로그](media/guide/23-catalog.png) · [작업 로그](media/guide/26-node-job.png)

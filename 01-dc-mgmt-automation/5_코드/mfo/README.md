# MFO (Multi-Fabric Orchestrator)

정책 파일 하나(`policy/tenants.yml`)로 두 사이트 패브릭의 테넌트를 배포·회수·점검한다.
형식 설명: [6_참고문서/MFO_정책파일_형식.md](../../6_참고문서/MFO_정책파일_형식.md)

## 구성

| 경로 | 내용 | 상태 |
|---|---|---|
| `policy/tenants.yml` | 정책 파일 (테넌트 3개: A 로컬·B 로컬·A+B 확장, 임시 이름) | 게이트웨이는 구축 후 장비에서 읽어 옴 |
| `inventory/devices.yml` | 대상 장비 22대 (2차 토폴로지 이름)·관리 IP·사이트 ASN·계정 이름 | ASN·관리 IP는 제안값 (세부설계 IP 배정표 3-2) |
| `lib/policy.py` | 정책 읽기·검사·장비별 배치 계산 | |
| `tools/validate_policy.py` | 정책 검사 | |
| `tools/render.py` | 장비별 설정 생성 / 회수 설정 생성 | |
| `templates/nxos.j2`, `nxos_delete.j2` | Nexus leaf·border·BGW 테넌트 설정 / 회수 | 장비 적용 전 |
| `templates/eos.j2`, `eos_delete.j2` | Arista leaf·border 테넌트 설정 / 회수 | 장비 적용 전 |
| `templates/mgmt_nxos.j2`, `mgmt_eos.j2` | 관리 기본 설정 Day-1 (계정·API·SNMP·syslog·NTP) — 접속 경로는 안 건드림 | 장비 적용 전 |
| `site/site_api.py` | 사이트 컨트롤러 (중앙 지시 → 자기 사이트 실행) | 11/30 A·B 설치 |
| `central/mfo_central.py` | 중앙 명령 mfo-central (지시·결과 모음·백업 이력) | 11/30 중앙 설치 |
| `tools/central_setup.py` | 중앙 git 원본·백업 저장소·사이트 사본·사이트 컨트롤러·mfo-central 설치 | |
| `console/` | **웹 콘솔** (중앙, http://10.99.34.111:8080) — 아래 "웹 콘솔" | 11/30 설치 |
| `lib/devconf.py` | 장비 running-config 읽기 → 정책과 비교(점검)·가져오기 제안·미리보기 줄 계산 | |
| `lib/policy_edit.py` | 정책 파일 글자 단위 수정 (주석 유지) · 새 테넌트 번호 자동 계산 | |
| `tests/test_policy.py` | 시험 41개 (검사·배치·생성·MFO 테넌트 추가/회수·장비 목록·관리 설정·Ansible 인벤토리) | |

## Ansible (ansible/)

| 플레이북 | 내용 | 접속 |
|---|---|---|
| `00_precheck` | 접속·버전 확인 (Arista 4.30 미만 경고) | API (`-e mfo_ssh=true` 면 SSH) |
| `01_mgmt_baseline` | 관리 기본 설정 Day-1 | **SSH + admin** (첫 적용) |
| `02_tenants_deploy` | 테넌트 배포 (없는 줄만 넣음) | API + mfo |
| `03_tenants_reclaim` | 이전 정책 대비 빠진 것 회수 (`-e old_policy=`) | API + mfo |
| `04_backup` | running-config 백업 → `backups/<장비>/` | API + mfo |

- 장비 목록이 바뀌면 `mfo/run inventory` 로 `ansible/inventory.yml` 을 다시 만듭니다.
- 실행: `mfo/run play 02_tenants_deploy --check --diff` (미리 보기) → `--check` 빼고 적용. 사이트 컨트롤러는 `--limit site_a` / `site_b`.
- 암호 `CHANGE_ME`, 커뮤니티 `CHANGE_ME_SNMP`가 기본값 (환경 변수 `MFO_DEVICE_PASSWORD`, `MFO_SNMP_COMMUNITY`로 덮어쓰기 가능). 실행자는 `MFO_OPERATOR`.
- 모든 배포는 넣기 직전 백업을 남기고, `logs/change_log.tsv` 에 시각·실행자·작업·미리보기/적용·대상·바뀐 장비·정책 커밋을 기록합니다.
- 장비 투입 파일은 `render --plain`(주석 제거본)으로 `out/deploy/` 에 만듭니다.

## 중앙 원본 · 사이트 사본 (11/30)

| 위치 | 경로 | 내용 |
|---|---|---|
| 중앙 MGMT-SRV-CENTRAL | `/srv/mfo/mfo.git` (계정 `mfogit`, git 명령만 허용) | 원본. 이 `mfo/` 폴더 전체 (out·logs·backups 제외) |
| 사이트 MGMT-SRV-A·B | `/opt/mfo` (계정 ubuntu) | 사본. 관리망으로 중앙에서 가져옴 (`ssh mfo-central`, 전용 키 `~/.ssh/id_mfo`) |

- 설치·정책 올리기 (맥에서): `tools/central_setup.py` (전부) / `--publish-only` (올리기만). 다시 실행해도 됨.
- 사이트 사본 갱신: 사이트 서버에서 `cd /opt/mfo && git pull origin main`.
- 사이트 실행은 대상 장비와 `localhost`를 같이 지정: `./run play 01_mgmt_baseline --limit B-LF-1,B-SP-1,localhost` (localhost 가 빠지면 설정 파일 생성 단계가 건너뛰어짐).
- 사이트 컨트롤러 `site/site_api.py` (서비스 `mfo-site`, 관리 IP:8443, HTTPS 자체 서명 + 토큰 `/etc/mfo/token`). 중앙만 접속 가능(방화벽).
  - `GET /status`, `POST /jobs` {playbook, check, devices, commit, old_commit, operator}, `GET /jobs/<id>`, `GET /jobs/<id>/log`
  - 지시받은 커밋으로 사본을 맞춘 뒤 실행. 다른 사이트 장비(403)·목록 밖 플레이북(400)은 거부, 동시에 하나만(409). 접속 실패 장비는 한 번 더 시도.
  - 중앙은 사이트 인증서를 `/etc/mfo/site_A.crt`·`site_B.crt` 로 검증.
- 중앙 명령 `mfo-central` (중앙 서버, `central/mfo_central.py`): 지시만 하고 실행은 사이트.
  - `mfo-central status` / `run <플레이북> [--apply] [--site B] [--devices B-LF-1,..] [--commit] [--old-commit]` / `job <사이트> <ID> [--log]` / `backups [--site B]`
  - 기본은 미리보기, 정책 버전은 중앙 원본 최신. 장비를 지정하면 사이트별로 나눠 동시에 지시하고 결과를 한 표로 모음. 기록 `/opt/mfo/logs/central_jobs.tsv`.
  - 사이트는 작업이 끝나면 장비별 백업(배포 직전 running-config, 시각 줄 제거)을 중앙 `/srv/mfo/backups.git` 브랜치 `site-A`·`site-B` 에 올림. 같으면 안 올림.
- 다시 실행해도 바뀌는 것이 없게 맞춤 (11/30 B-LF-1·B-SP-1 확인, `changed=0`): 계정은 user 모듈로 없을 때만, 저장은 우리가 바꿨을 때만.

## 웹 콘솔 (11/30)

- 주소 **http://10.99.34.111:8080** (강의실 망만, 공인 IP·관리망에는 안 엶). 계정 `admin` / `CHANGE_ME`. 계정 추가: 중앙에서 `MFO_CONSOLE_USERS=/etc/mfo/console_users.json python3 /opt/mfo/console/console.py adduser 이름`
- 서비스 `mfo-console` (계정 ubuntu, 작업 기록 `/var/lib/mfo-console`). 실행은 `mfo-central` 과 같이 사이트 컨트롤러에 지시만 함. 작업 기록 `central_jobs.tsv` 공용.
- 화면: 개요(구성 그림·점검 결과 — **장비 박스를 누르면 SSH 웹 터미널, 12/04**: 중앙이 관리망으로 admin 접속, 웹소켓 /ws/ssh, xterm.js 는 console/static/vendor) / 테넌트(카드·번호 지도·배치표·회수) / 새 테넌트(입력 양식, 번호 자동) / 정책 편집(검사·커밋·이력) / 배포(장비별 바뀔 줄 → 장비 미리보기 → 적용) / 점검·가져오기 / 백업·원복 / 작업 기록 / 사용 설명서(위임받은 담당자용, 12/04)
- **정책 파일 원본은 콘솔**: 콘솔 저장 = 중앙 `/opt/mfo` 에서 커밋 → `/srv/mfo/mfo.git` 에 올림. 맥에서 게시(`central_setup.py --publish-only`)해도 원본의 `policy/tenants.yml` 은 유지됨. 맥으로 받기 `--pull-policy`, 맥 것으로 덮기 `--push-policy`.
- 점검(드리프트)은 장비에 붙지 않고 중앙 백업 git 의 최신 running-config 와 비교. 건수는 Zabbix `MFO` 호스트 `mfo.drift.count` 로 보냄 (0보다 크면 트리거 "MFO drift detected").
- **12/01 범위 확장 — Site A(F&L) 포함**: `templates/nxos_fl.j2`·`nxos_fl_delete.j2` (리프 = VLAN·VNI·멀티캐스트 그룹 `239.1.<VLAN 백 자리>.<끝 두 자리>`·피어링크/STP VLAN 전체 한 줄, BVTEP = VRF·SVI·HSRP(VIP .1, -1 .2 우선순위 110, -2 .3), A-BGW = VRF·L3 VNI·`advertise l2vpn evpn`, 연동 테넌트는 BVTEP↔BGW dot1q 핸드오프·VRF eBGP 65010↔65001·prefix-list). 핸드오프 링크는 `inventory/devices.yml` `handoffs:` (A-BGW·A-BVTEP-1 포트는 장비 확인 전 = 미리보기에 '확인 필요'). 정책 `handoff: manual` 테넌트(TN-INTERLINK)는 핸드오프를 안 만듦. 실제 A-NEW-LF-1·A-OLD-LF-1·A-BVTEP-2 설정과 비교해 **바뀔 줄 0·드리프트 0** (tests/test_fl.py). 사이트 간 = BGW 간 EVPN Multi-Site, **DCI 는 언더레이라 MFO 대상 아님**. 배포·회수 플레이북 대상에 vtep 추가. Site A 실제 배포·점검은 **Site A Day-1(NX-API·mfo 계정) 적용 뒤**
- **12/01 Site B 구축 값에 맞춤**: 확장 테넌트 이름 TN-STRETCH → **TN-INTERLINK**(네트워크 INTERLINK-SVC), 게이트웨이 2개 가져오기 → 드리프트 0. 템플릿도 장비 값으로 (Nexus VRF RD `<Lo0>:<L3 VNI>`, L3VNI SVI `-L3VNI`·MTU 9214, BGW `maximum-paths 2` / Arista SVI `-GW`·MTU 9000, `redistribute connected` 는 leaf 만, SVI `no shutdown` 뺌). INTERLINK-SVC 는 사이트별 게이트웨이 `{A: 10.3.1.1/24, B: 10.3.2.1/24}` (팀 확인: L2 는 사이트 안, 사이트 간은 BGW·DCI L3) → BGW 에 multisite 복제 줄 안 넣음. 남은 차이는 B-BGW-1 VLAN 310 이름(STRETCH-SVC) 1줄
- **12/01 밤 구조 변경**: Site A = 1세대 F&L(본사 인트라 TN-INTRA, `nxos_fl.j2`) + 2세대 EVPN(A-BGW-1·A-EVPN-SP-1·A-EVPN-LF-1·2, 장비별 `overlay: evpn` → `nxos.j2`). 2세대 + Site B = 퍼블릭 DC(TN-INTERLINK), 1·2세대 사이 통신 없음. A-BVTEP·옛 A-BGW-2 철거로 핸드오프 없음. 두 세대 모두 콘솔 배포·점검 대상 (19대).
- 12/02 운영: 콘솔로 재구성된 BGW 관리 설정 재적용(01), 1세대 리프 VLAN 310 회수(03·02, STP 줄은 회수가 안 지워 직접 정리 — 템플릿 빈틈), 수동 백업(04, 19대). 콘솔 개요 그림은 Site A 를 세대별로 묶어 그림.
- 원복 = 예전 정책 버전을 새 커밋으로 만든 뒤 회수(03) → 배포(02). 장비 설정 전체를 통째로 바꾸지는 않음.
- 장비별 보낸(보낼) 명령: `push_config.yml` 이 `out/deploy/<장비>.cmds.json` 을 남기고 사이트 컨트롤러가 작업 결과(`commands`)에 실어 보냄.

## 장비 증설 ZTP (12/01)

Site B 신규 데이터센터에 Arista 리프를 **설정 없이 켜면 승인 한 번으로 합류**시키는 기능. 기존 장비 7대는 건드리지 않음.

| 단계 | 어디서 | 내용 |
|---|---|---|
| 1 | 새 장비 | 설정 없이 부팅 → EOS ZTP 가 Management1 로 DHCP 요청 |
| 2 | MGMT-SRV-B | dnsmasq: 임시 IP(풀 `10.255.2.200~209`) + 부트 파일 `http://10.255.2.10:8081/ztp/bootstrap` |
| 3 | 새 장비 | 부트 스크립트 실행 → MAC·모델·버전 알림 → 콘솔에 **승인 대기** (10초마다 다시 확인) |
| 4 | 콘솔 "장비 증설(ZTP)" | 후보 이름(장비 목록 `ztp: pending`) 골라 승인 → 중앙이 `templates/ztp_eos.j2` 로 설정 생성 → 사이트 서버로 |
| 5 | 새 장비 | 설정을 startup-config 로 저장 → 재부팅 |
| 6 | 자동 | 사이트 서버가 관리 IP:22 응답 확인 → 콘솔이 Day-1(`01_mgmt_baseline`, 그 장비만) → Zabbix 등록(같은 사이트·역할 장비 복제) → **합류** |

- 코드: `site/ztp.py`(사이트, `site_api.py` 가 같이 띄움), `console/console.py` ZTP 절, `templates/ztp_eos.j2`. 설치·갱신: `tools/central_setup.py --ztp`
- 상태: 사이트 `/var/lib/mfo-ztp/state.json`, 중앙 후속 작업 `/var/lib/mfo-console/ztp.json`
- `ztp: pending` 장비는 인벤토리 그룹 `ztp_b` 에만 들어감 (사이트 그룹 `site_b` 아님). 합류하면 사이트 컨트롤러가 사이트 장비로 취급 → 테넌트 배포·점검 대상. 맥에서 `ztp: done` 으로 바꾸는 건 나중에 정리용
- DHCP 는 모르는 장비에도 임시 IP 를 줌(승인 방식이라). 기존 장비는 고정 IP 라 영향 없음. 풀 범위는 관리 IP 규칙(.1~.78)과 안 겹침
- **언더레이 (12/03 정책에서 생성)**: 정책 `underlay.devices.<이름>` 값 + 공통 모양 `templates/ztp_underlay_eos.j2` (포트 설명은 같은 /31 상대 장비에서). 12/01 손으로 쓴 파일은 `tests/fixtures/ztp_underlay_B-LF-3_1201.cfg` — 생성 결과와 52줄 같음(시험). 옛 설명: B-LF-1 실제 설정 형식 (Eth1·2 ↔ B-SP-1·2 **E1/6**, 172.18.2.21/31·.23/31, Lo0 172.16.2.43, Lo1 172.17.2.43, OSPF + iBGP EVPN). 승인 때 첫 설정 뒤에 자동으로 붙음
  - **스파인 쪽은 미리 준비 (12/01 결정, 실무의 '스파인 포트 사전 준비' 방식)**: ZTP 는 새 리프만 설정하고 기존 장비는 안 바꿈. B-SP-1 `Ethernet1/6` 172.18.2.20/31, B-SP-2 `Ethernet1/6` 172.18.2.22/31 (OSPF UNDERLAY p2p, MTU 9000) + `neighbor 172.16.2.43 inherit peer RR-CLIENT` — Site B 담당 동의 후 미리보기 → 적용. 설명: 6_참고문서/ZTP_상세.md "ZTP 범위와 스파인 사전 준비"
  - Zabbix 맵(topology.yml)에 B-LF-3·링크 2개 넣어 둠 → 합류해 등록되면 `register.py --apply` 한 번 더
- 장비 준비(PNET): B-LF-3 = vEOS, Management1 → MGMT-B, 스파인 포트 연결. **설정 없이 부팅** (`zerotouch cancel` 하지 않음)

## 사용

```sh
mfo/run validate              # 정책 검사 (게이트웨이 비어 있음은 경고)
mfo/run validate --strict     # 경고도 실패 — 실제 배포 직전
mfo/run render                # mfo/out/<장비>.cfg 생성 (장비에는 넣지 않음)
mfo/run render --device B-LEAF1
mfo/run render --mgmt         # 관리 기본 설정 <장비>.mgmt.cfg (암호 CHANGE_ME·커뮤니티 CHANGE_ME_SNMP)
mfo/run render --old 이전.yml # 이전 → 현재에서 빠진 것만 <장비>.delete.cfg
mfo/run test
mfo/run inventory             # 장비 목록 → ansible/inventory.yml
mfo/run play 00_precheck       # 플레이북 실행 (ansible 옵션 그대로)
```

## 배치 규칙

- **leaf**: 자기 사이트에 네트워크가 있는 테넌트의 VRF + 그 네트워크(게이트웨이 포함)
- **bgw**: `l3_multisite: true` 테넌트의 VRF + 사이트 간 확장(`sites: [A, B]`) 네트워크의 L2 VNI만. 게이트웨이 없음
- **border**: `external: true` 테넌트의 VRF만 (서버 네트워크·게이트웨이 없음). EXT 라우터와의 L3 연결은 구축·EXTERNAL 담당
- **spine**: 테넌트 설정 없음, 관리 기본 설정만
- 템플릿은 **테넌트 부분만** 만든다. 언더레이·BGP 이웃·nve1/Vxlan1 기본·BGW multisite 기본은 사이트별 구축(A·B)/DCI 담당 설정을 전제로 한다.

## 장비에서 확인할 것 (PNET 구축 후)

- [ ] NX-OS 10.2(4): `route-target both ... evpn`, `redistribute direct route-map`, BGW `multisite ingress-replication` 문법
- [ ] EOS 이미지 `show version` — 4.30 미만이면 구축 담당이 multi-agent 모델 + 재부팅
- [x] RD: 11/30 수동으로 결정 (장비 값 그대로, 정책 `defaults.rd: manual`) — VRF = Arista `<Lo0>:<L3 VNI>`(예 `172.16.2.41:50201`) / Nexus `auto`, L2(VLAN) = 모두 `auto`
- [ ] 관리 기본 설정: 첫 적용은 SSH + `admin`, 이후 `mfo` + API. NX-OS 암호 강도 검사는 템플릿이 `no password strength-check`로 끔 (암호 CHANGE_ME)
- [ ] 설정 줄의 `!` 주석(한글)은 플레이북에서 빼고 보냄

# 2-2. MFO (Multi-Fabric Orchestrator) — 자동화

MFO는 두 사이트, 두 벤더(Nexus·Arista), 두 세대(VXLAN F&L·EVPN) 장비의 테넌트를 **정책 파일 하나로** 다루는 직접 만든 오케스트레이터입니다.
Python(표준 라이브러리 웹 서버) + Ansible + Jinja2 + git으로 만들었고, 코드는 `5_코드/mfo/`에 있습니다.

## 1. 구조 — 2계층

```
운영자 브라우저 ─(8080, 로그인)→ 중앙 MFO 콘솔 ─(8443 HTTPS + 토큰)→ 사이트 컨트롤러 A · B ─(장비 API, mfo 계정)→ 자기 사이트 장비
                                    │                                       │
                              정책 원본 git                           정책 사본 git (지시받은 커밋으로 맞춤)
                              설정 백업 git ←──── 작업 결과 · 백업 ──────────┘
```

| 부분 | 파일 | 방식 |
|---|---|---|
| 웹 콘솔 | `console/console.py` (약 1,500줄) | Python `ThreadingHTTPServer`, 화면은 같은 파일 안 HTML/JS. 로그인 세션 필요. 서비스 `mfo-console` |
| 중앙 명령 | `central/mfo_central.py` | 콘솔과 같은 지시를 명령줄로 (`mfo-central run …`). 사이트 서버에서는 로컬 모드 |
| 사이트 컨트롤러 | `site/site_api.py` | HTTPS(자체 서명) + 토큰. `POST /jobs` 로 지시를 받으면 정책 사본을 그 커밋으로 맞춘 뒤 Ansible 실행 |
| 정책 처리 | `lib/policy.py` · `policy_edit.py` | 정책 읽기·검사·장비별 배치 계산 / 주석을 살린 채 글자 단위 수정 |
| 장비 설정 비교 | `lib/devconf.py` · `baseline.py` | running-config ↔ 정책 비교(드리프트), 가져오기 제안, 기준선 비교 |
| 상태 재기 | `lib/health.py` | 배포 앞뒤 OSPF FULL · EVPN 세션 · VTEP 수 |
| 템플릿 | `templates/*.j2` | 정책 → 벤더별 설정 |
| 플레이북 | `ansible/playbooks/00~04` | 장비 접속·적용·백업 |
| ZTP | `site/ztp.py` | [2-3](2-3_ZTP_장비증설.md) |

**왜 2계층인가**: 중앙이 장비에 직접 붙으면 중앙이 단일 장애점이 되고, 모든 장비 접속이 사이트 간 관리 링크를 넘나듭니다. 사이트 컨트롤러를 두면 관리 링크로는 "이 정책 버전으로 이 플레이북을 실행하라"는 지시만 오갑니다. 중앙이 죽어도 사이트 서버가 가진 사본으로 자기 사이트를 운영합니다.

사이트 컨트롤러의 보호 장치:

| 요청 | 응답 |
|---|---|
| 토큰 없음·틀림 | 401 |
| 다른 사이트 장비 지정 | 403 |
| 목록에 없는 플레이북 | 400 |
| 이미 작업 중 | 409 (동시에 하나만) |
| 접속 실패 장비 | 한 번 자동 재시도 |

## 2. 정책 파일 (`policy/tenants.yml`)

"우리 데이터센터에 있어야 할 것"을 적은 단일 기준입니다. **장비가 이 파일과 다르면 장비가 틀린 것으로 봅니다.**

```yaml
defaults:
  rt_asn: 65000                  # RT = 65000:<VNI>
  rd: manual                     # VRF RD = Arista <Lo0>:<L3VNI> / Nexus auto
  anycast_gw_mac: "0000.2222.3333"

tenants:
  - name: TN-INTERLINK
    l3vni: 50301
    l3vni_vlan: 3301             # Nexus 전용
    overlay: evpn                # 2세대 EVPN 장비에만 (1세대 F&L 테넌트는 flood-learn)
    l3_multisite: true           # 양 BGW 에 VRF → 사이트 간 L3
    networks:
      - { name: INTERLINK-SVC, vlan: 310, vni: 10310,
          gw: {A: 10.3.1.1/24, B: 10.3.2.1/24}, sites: [A, B], bgw_l2: true }
```

| 항목 | 뜻 |
|---|---|
| `sites: [A]` / `[B]` | 로컬 네트워크 — 그 사이트 리프에만 |
| `sites: [A, B]` + 같은 `gw` | 사이트 간 L2 확장 — 양 사이트 리프 + 양 BGW에 L2 VNI |
| `sites: [A, B]` + 사이트별 `gw` | 사이트마다 다른 서브넷, 사이트 간은 BGW를 거치는 L3 |
| `external: true` | 보더 리프에 VRF만 넣음 (외부망 연결용) |
| `bgw_l2: true` | BGW에도 L2 VNI를 둠 (9000v BGW의 PIP를 리프가 알게 하려는 것, `6_참고문서/사이트간_데이터평면_트러블슈팅.md`) |

**번호 규칙** (새 테넌트 양식이 자동 계산): L2 VNI = 10000 + VLAN, L3 VNI = 501xx(A 로컬) · 502xx(B 로컬) · 503xx(사이트 간), Nexus L3 VNI용 VLAN = 3000 + L3 VNI 끝 세 자리, RT = 65000:VNI.

최종 정책의 테넌트는 10개입니다: NTP-SVC, SYSLOG-SVC(1세대 L2 전용), TN-WEB, TN-INTERLINK, TN-DAEHAN-ELEC, TN-DEV, TN-DAEHAN-PAY, TN-CLOUD-CUST, TN-GROUP-ERP, TN-DR-REPL.

### 정책 기준선 — 테넌트 밖 영역

정책 파일에는 테넌트 말고도 아래 기준선이 있습니다. `mode`에 따라 MFO가 넣거나 감시만 합니다.

| 절 | mode | 내용 |
|---|---|---|
| `mgmt` | manage | 관리 기본 설정 (중앙·사이트 서버 주소, NTP, 계정 이름). Day-1이 이 값으로 넣음 |
| `edge` | manage | 호스트 포트 보호: BPDU guard, errdisable 자동 복구, storm-control(Nexus만) |
| `protect` | manage | 관리 SSH 유휴 종료, CoPP 프로파일, BGW eBGP 경로 수 상한 |
| `os` | watch | 장비별 OS 이미지. 다르면 "표준 이미지 아님" |
| `multisite` | watch | BGW Multi-Site 설정(site-id, VIP, tracking, 이웃). DCI 담당 영역이라 감시만 |
| `underlay` | watch | 링크 IP, 루프백, OSPF, EVPN 이웃. 사이트 담당 영역이라 감시만 |

manage는 "MFO가 넣고 점검이 감시", watch는 "장비에 넣지 않고 다르면 알림만"입니다. 다른 팀원이 손으로 만든 영역(언더레이·Multi-Site)도 기준선과 달라지면 1시간 안에 어느 장비 어느 줄인지 알 수 있습니다. 기준선은 정상일 때 장비 백업에서 뽑아 넣습니다(`mfo/run baseline-import`).

## 3. 정책 → 장비 설정 (템플릿)

### 장비 역할별 배치 (`lib/policy.py`)

| 역할 | 들어가는 것 |
|---|---|
| leaf | 자기 사이트에 네트워크가 있는 테넌트의 VRF + 네트워크 + 게이트웨이 |
| border | `external: true` 테넌트의 VRF만 |
| bgw | `l3_multisite` 테넌트 VRF + 사이트 간 확장 네트워크 L2 VNI (게이트웨이 없음) + 경로 필터 대역 줄 |
| spine | 테넌트 없음, 관리 기본 설정만 |

### 같은 정책, 세 가지 문법

| 템플릿 | 대상 | 특징 |
|---|---|---|
| `eos.j2` | Arista 리프·보더 | `ip address virtual`, `vxlan vrf … vni`, L3 VNI용 VLAN 필요 없음 |
| `nxos.j2` | Nexus EVPN 리프·BGW | `fabric forwarding mode anycast-gateway`, L3 VNI용 VLAN·SVI, BGW는 필요할 때만 `multisite ingress-replication` |
| `nxos_fl.j2` | Nexus 1세대 F&L 리프 | VRF 없음, `member vni … mcast-group 239.1.x.y` (BUM 멀티캐스트 그룹을 VLAN에서 계산) |
| `*_delete.j2` | 위 셋의 회수용 | `no vlan`, `no vrf context`, `no interface Vlan` 등 |
| `mgmt_nxos.j2` · `mgmt_eos.j2` | 관리 기본 설정 (Day-1) | [2-1](2-1_관리망·관리서버.md) 4절 |

예: Arista 템플릿 일부 (`templates/eos.j2`)

```jinja
{% for n in networks %}
vlan {{ n.vlan }}
   name {{ n.name }}
{% if n.gw %}
interface Vlan{{ n.vlan }}
   description {{ n.name }}-GW
   mtu 9000
   vrf {{ n.tenant }}
   ip address virtual {{ n.gw }}
{% endif %}
{% endfor %}
interface Vxlan1
{% for n in networks %}
   vxlan vlan {{ n.vlan }} vni {{ n.vni }}
{% endfor %}
```

템플릿 값(설명 문구, MTU, RD 형식, `redistribute connected`를 리프에만 넣는 것 등)은 **팀원이 손으로 구축한 장비 값에 맞췄습니다.** 그래서 처음 MFO를 붙였을 때 손으로 만든 테넌트를 "바뀔 줄 0"으로 읽어 들일 수 있었습니다.

### 저장 전 검사 (`tools/validate_policy.py`)

VLAN·VNI 중복, 서브넷 겹침, 없는 테넌트 참조, 형식 오류를 잡아 저장 자체를 막습니다. 콘솔 정책 편집 화면과 새 테넌트 양식에서 저장할 때 자동으로 돕니다.

## 4. 플레이북

| 플레이북 | 하는 일 | 접속 |
|---|---|---|
| `00_precheck` | 접속·버전 확인 | API + mfo |
| `01_mgmt_baseline` | 관리 기본 설정 + edge·protect 기준선 넣기 | 첫 적용은 **SSH + admin** (그전엔 API 계정이 없음), 이후 API |
| `02_tenants_deploy` | 테넌트 배포 — 장비에 **없는 줄만** 넣음 | API + mfo |
| `03_tenants_reclaim` | 이전 정책에서 빠진 VRF·네트워크 회수 (`-e old_policy=`) | API + mfo |
| `04_backup` | running-config 읽어 백업 | API + mfo |

공통 작업 `ansible/tasks/push_config.yml`의 규칙:

| 규칙 | 이유 |
|---|---|
| `cisco.nxos.nxos_config` / `arista.eos.eos_config` + `match: line` | 이미 있는 줄은 건너뜀 → 다시 돌려도 `changed=0` |
| 넣기 전 모듈 `backup` | 직전 설정을 남김 |
| `save_when: changed` | 우리가 바꾼 장비만 저장. 팀원이 저장 안 한 설정까지 저장하지 않음 |
| `username` 줄은 따로 user 모듈로 | 장비가 암호를 해시로 저장해 매번 "바뀜"으로 보이기 때문. 없을 때만 만듦 |
| `--check --diff` | 장비를 바꾸지 않고 바뀔 줄만 보여 줌 (미리보기) |
| 장비별 보낸 명령 `out/deploy/<장비>.cmds.json` | 콘솔 작업 결과에 장비별 명령으로 표시 |
| `serial: 5` | 한 번에 5대씩 |

장비 접속은 `ansible.netcommon.httpapi`(Nexus NX-API / Arista eAPI, HTTPS 443, 관리 VRF)입니다.

## 5. 콘솔 화면과 동작

| 화면 | 하는 일 |
|---|---|
| 개요 | 사이트·세대별 장비 그림, 점검 결과. **장비 박스를 누르면 웹 SSH**, 콘솔 패널은 PNET 노드 콘솔 중계 |
| 테넌트 | 테넌트 카드, 번호 지도(VLAN·VNI 사용 현황), 장비 배치표, 테넌트 회수 |
| 새 테넌트 | 이름·사이트·서브넷만 넣으면 번호 자동 계산 → 장비별 생성 설정 미리보기 → 정책에 추가(커밋) |
| 정책 편집 | YAML 직접 편집 → 검사 → 커밋, 이력 |
| 배포 | ① 중앙 계산(최신 백업 기준 바뀔 줄) → ② 장비에서 미리보기(check) → ③ 적용(변경 사유 필수) |
| 점검·가져오기 | 장비별 정책과 다른 줄을 나란히 표시. "재배포"(장비를 정책에 맞춤) 또는 "가져오기"(장비 값을 정책에 반영) |
| 백업·원복 | 정책 버전 목록 → 차이와 장비별 지울 줄 미리보기 → 원복 커밋 → 회수 + 배포 |
| 장비 증설 (ZTP) | 승인 대기 장비 → 이름 골라 승인 ([2-3](2-3_ZTP_장비증설.md)) |
| 작업 기록 | 콘솔 작업·사이트 작업 표 (시각, 실행자, 작업, 대상, 바뀐 장비, 정책 커밋, 변경 사유) |
| 사용 설명서 | 위임받은 담당자용 화면 안내 |

### 배포 한 번의 흐름

| 순서 | 무엇 | 방식 |
|---|---|---|
| 1 | 중앙 계산 | 최신 백업과 정책을 비교해 장비별 바뀔 줄 (장비에 붙지 않아 빠름) |
| 2 | 장비 미리보기 | 사이트 컨트롤러가 `--check --diff` 실행. 실제 장비 기준 바뀔 줄 |
| 3 | 배포 전 상태 재기 | 대상 사이트 장비 전부의 OSPF FULL · EVPN Established · NVE 피어 수 (API, 읽기만) |
| 4 | 백업 | 넣기 직전 running-config를 중앙 `backups.git`(사이트별 브랜치)에 |
| 5 | 적용 | 사이트 A·B 컨트롤러가 동시에 플레이북 실행. 변경 사유 없으면 거부 |
| 6 | 배포 뒤 상태 재기 | 3번과 비교. 줄어든 장비·항목이 있으면 20초 간격 최대 3번 다시 잼(9000v 순간 흔들림 거르기) → 그래도 줄면 경고 + Zabbix + 메일 |
| 7 | 기록 | `change_log.tsv`, 중앙 작업 로그, 장비별 명령 |
| 8 | 점검 | 드리프트 다시 계산 → Zabbix |

### 드리프트 점검

| 순서 | 방식 |
|---|---|
| 1 | 콘솔이 1시간마다 "자동 점검"을 사이트에 지시 (`04_backup` = 설정 읽기). 콘솔 시작 5분 뒤 첫 점검 |
| 2 | 사이트가 running-config를 읽어 중앙 `backups.git`에 올림 (시각 줄 제거, 같으면 안 올림) |
| 3 | 중앙이 정책으로 만든 기대 설정 + 기준선을 백업과 비교 (`lib/devconf.py`, `baseline.py`) |
| 4 | 다른 줄 수를 Zabbix `MFO` 호스트의 trapper 항목 `mfo.drift.count`로 보냄 (Zabbix sender 프로토콜) |
| 5 | 0보다 크면 트리거 `MFO drift detected` → 메일 |

비교는 "정책에 있는데 장비에 없는 줄"과 "정책 대상 영역인데 장비에만 있는 줄"을 둘 다 봅니다. 읽기에 실패한 장비는 따로 세어 보냅니다.

### 정책 원복

**정책 원복 = 정책 파일을 이전 버전으로 되돌리고, 장비에서는 두 버전의 차이만큼 테넌트 설정을 지우거나 다시 넣는 것**입니다. 장비 running-config를 백업으로 통째로 덮는 방식이 아닙니다.

| 순서 | 무엇 | 코드 |
|---|---|---|
| 1 | 되돌릴 정책 버전 고르기 | 정책 git 이력 |
| 2 | 미리보기 | 지금 ↔ 고른 버전의 정책 차이 + 장비별 지울 줄(`no …`) |
| 3 | 정책 되돌리기 | 고른 버전 내용으로 **새 커밋** `정책 원복 → <버전>` (이력은 지우지 않고 쌓음) |
| 4 | 회수 (03) | 직전 정책과 새 정책을 비교 → 빠진 VRF·네트워크만 `*_delete.j2`로 `no` 줄 생성 → 그 장비에만 |
| 5 | 배포 (02) | 새 정책 기준으로 없는 줄만 넣음 → 남아야 할 설정이 빠져 있으면 채움 |
| 6 | 확인 | 배포 앞뒤 상태 비교, 다시 계산해 "바뀔 것 없음" |

| 되돌리는 것 | 되돌리지 않는 것 |
|---|---|
| 정책에서 빠진 VRF·VLAN·VNI·SVI·BGP 안 VRF/VLAN 줄, BGW 경로 필터 대역 줄 | 언더레이, BGP EVPN 이웃, NVE·Multi-Site 기반, 관리 설정, 사람이 정책 밖에서 넣은 설정 |

이렇게 한 이유는 다른 팀원이 손으로 만든 영역을 자동화가 덮어쓰면 안 되기 때문입니다.

한계: 회수 대상은 VRF 이름과 VLAN 번호로 고릅니다. 같은 VLAN에서 VNI나 게이트웨이 값만 바뀐 경우는 02가 새 값을 넣는 것에 맡기므로 미리보기로 확인해야 합니다.

| 비슷한 말 | 정책 | 장비 |
|---|---|---|
| 정책 원복 | 이전 버전으로 (새 커밋) | 차이만 회수·재배포 |
| 재배포 (드리프트 복구) | 그대로 | 사람이 지운 줄을 다시 넣음 |
| 테넌트 회수 | 테넌트 하나 뺌 (새 커밋) | 그 테넌트만 지움 |
| 가져오기 | 장비 값을 정책에 반영 | 그대로 |

### 변경 사유와 기록

장비를 바꾸는 적용, 정책 커밋, 원복, 테넌트 추가·회수에는 변경 사유가 필수입니다. 없으면 콘솔·API·`mfo-central` 모두 거부합니다. 사유는 작업 기록, 중앙 작업 로그, git 커밋 본문에 남습니다. 미리보기와 설정 읽기는 사유 없이 됩니다.

### 웹 SSH와 콘솔 중계

| 기능 | 방식 |
|---|---|
| 장비 박스 → SSH | 브라우저 ↔ 웹소켓(`/ws/ssh`) ↔ 중앙의 pty에서 `ssh admin@관리IP` (xterm.js) |
| 콘솔 패널 | 브라우저 ↔ 웹소켓(`/ws/console`) ↔ 중앙이 PNET 노드 콘솔(telnet)에 붙음. 장비 → 주소·포트 표는 서버에만 (`inventory/console_map.yml`) |

실제 콘솔 서버 장비 역할을 흉내 낸 것입니다. 관리망이 끊긴 장비도 콘솔로 들어갈 수 있습니다.

## 6. git 두 개

| 저장소 | 위치 | 내용 |
|---|---|---|
| 정책·코드 원본 | 중앙 `/srv/mfo/mfo.git` (계정 `mfogit`, git-shell만 허용) | 콘솔이 저장할 때마다 커밋 → 사이트 서버가 지시받은 커밋으로 가져옴 |
| 장비 설정 백업 | 중앙 `/srv/mfo/backups.git`, 브랜치 `site-A` · `site-B` | 작업마다, 1시간마다 장비별 running-config |

**주의**: 중앙 `/opt/mfo`를 손으로 고쳐 커밋만 하고 원본 저장소에 push하지 않으면, 사이트 작업이 "unknown revision"으로 실패합니다. 콘솔이나 API로 고치는 것이 안전합니다.

## 7. 시험 결과 (요약)

| 시험 | 결과 |
|---|---|
| 저장 전 정책 검사 | 겹치는 번호는 저장 안 됨 |
| 새 테넌트 배포 | A+B 6대 72초, 모두 정책과 같음 |
| 부분 실패 식별 | 막은 장비만 "실패 1", 나머지 정상 |
| 드리프트 감지·복구 | 1건 다름 → 재배포 → 일치 |
| 정책 원복·회수 | 6대 테넌트 제거 → 일치. 리프마다 10줄 회수, 배포 전후 OSPF 50 · EVPN 32 · VTEP 44 그대로 |
| 선택적 L2 확장 | 정책 한 줄 → 7대 66초, 상대 사이트 MAC 학습 |
| 중앙 장애 중 사이트 단독 배포 | 중앙 차단 중 Site B 로컬 배포 45초 |
| 콘솔 비인가 접근 | 로그인 없으면 조회·배포·저장 모두 401 |
| Day-1 | 20대 적용, 재실행 0줄, 빠진 27줄 복구 |
| 정책 기준선 | 20대 차이 0줄, 실제 사고 3건·고의 변경 7가지 모두 감지 |
| 배포 전후 상태 확인 | Site B 26/25/26 → 26/25/26 같음 |
| 변경 사유 필수 | 사유 없으면 콘솔·CLI·정책 커밋 모두 거부 |
| OS 기준선·문서 자동 생성 | 20대 일치, 바꾼 이미지 감지, 링크 28쌍 문서 생성 중 맞은편 없는 포트 12개 발견 |
| 코드 시험 | `mfo/run test` 133개 (정책 검사·배치·생성·회수·장비 목록·기준선 등) |

자세한 방법과 출력은 [시험 결과서](../6_참고문서/시험결과서_관리망·관제·자동화.md) 07-2절, 영상은 `4_시연자료/영상/V1`·`V2`·`V3`·`V6`입니다.

## 8. 더 볼 자료

| 파일 | 내용 |
|---|---|
| `6_참고문서/MFO_정책파일_형식.md` · `MFO_정책파일_해설.md` | 정책 파일 항목 하나하나 |
| `6_참고문서/MFO_플레이북_정리.md` | 플레이북별 단계 |
| `6_참고문서/MFO_웹콘솔_버튼별_동작.md` | 콘솔 버튼을 누르면 서버에서 일어나는 일 |
| `5_코드/mfo/README.md` | 코드 구성과 명령 |

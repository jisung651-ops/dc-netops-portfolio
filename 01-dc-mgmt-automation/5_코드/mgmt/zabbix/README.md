# Zabbix 등록 자동화

장비 목록을 읽어 Zabbix에 **35대를 한 번에 등록**하고 (패브릭 19, 관리 라우터 3, DCI 2, 외부망 8, 관리 서버 3 — 12/02 `--plan` 기준), **관제 화면(네트워크 맵 2단 4개 + 대시보드 4장)까지 만듭니다.**

| 파일 | 내용 |
|---|---|
| `zabbix.yml` | 종류별 템플릿(없으면 대체), 그룹, 존별 프록시, 메일 알림 조건 |
| `hosts_extra.yml` | MFO 대상이 아닌 장비 (관리 라우터, DCI, 외부망) |
| `topology.yml` | 맵 정의: 위 단(관리망·Site A·DCI R1/R2·Site B) + 하위 맵 3개, 링크 54개 (세부설계 3-3 링크 표). **포트 칸을 채우면 그 포트가 끊길 때 맵 선이 빨갛게** |
| (맵의 목표 설계 장비, 12/04) | `topology.yml` 하위 맵의 `images`(id 를 주면 선을 이을 수 있음) · `plan_links`(kind: leased 전용선 · vpn · inner) · `hide_links`(그 맵에서만 선 감춤) · `labels` · `icons` · `label_locations`(실제 호스트를 다른 이름·아이콘·글씨 위치로 보임). 없는 장비는 호스트 없이 그림으로만 — 감시·장애 표시 없음, 호스트 수·장애 집계에 안 섞임. 관리망 맵의 부산 방화벽·관리 스위치 2·콘솔 서버 2 (5개)가 이 방식이고 (12/06), 실제 라우터는 MGMT-R-A = 서울 관리 라우터, MGMT-R-NOC = 서울 관리 방화벽(붉은 방화벽 아이콘), MGMT-R-B = 부산 관리 라우터 자리 (`kind_override` 로 실제 A–B 링크를 전용선, NOC–A 링크를 안쪽 링크 모양으로). 맵만 다시 그리기: `register.py --apply --views-only` |
| `dashboard.yml` | 대시보드 "MFO 통합 관제" 4장: ① 전체 현황 ② 패브릭 ③ 사이트 간·관리망 ④ 서비스·구성 준수 (12/02) |
| `register.py` | `--plan` 계획만 / `--apply` Zabbix API로 등록 (다시 실행해도 같은 결과) / `--mail-only` Gmail 앱 비밀번호만 입력해 메일 설정 (12/01). ZTP 후보(`ztp: pending`)는 등록 안 함 — 합류 때 MFO 콘솔이 등록 |
| `nexus_template.py` | N9Kv 트래픽 카운터 보정 템플릿 "Cisco Nexus 9000v by SNMP" (11/30) |
| `bgp_template.py` | BGP 이웃 감시 템플릿 "MFO BGP peers by SNMP" — BGP4-MIB, Nexus·Arista·DCI·EXT 라우터 (12/01). 먼저 실행한 뒤 register.py |
| `views.py` | 맵·대시보드 생성 (register.py 가 부름). Zabbix 가 거부하는 위젯은 빼고 경고 |
| `checks.yml` · `mfo_checks.py` · `js/` | **차별화 관제 (12/02)** — B 구성 준수(boot 변수·이미지, 저장 안 한 변경, 관리 설정 누락, 누가·언제·무엇을 바꿨나) · C 오버레이(NVE 피어 기준선, VNI, Multi-Site 링크) · D 서비스 트리 + 사이트 간 연결 SLA(Multi-Site DCI·패브릭 링크). A 서비스 경로(시험 호스트 ping)는 12/02 뺌 — 호스트는 범위 밖 (`paths: []`, `js/path_ping.js` 는 남김). 장비 API(NX-API·eAPI)를 Zabbix Script 항목이 직접 불러 사이트 프록시가 수집, DCI 는 SSH 항목 |
| `tests/` | 가짜 API로 등록·맵·대시보드 시험 + 차별화 관제 시험(JS 는 node 로 실제 출력 형식 해석) (26개) |

### 관제 화면 순서
1. `--apply` 첫 실행: 호스트·맵·대시보드 생성 (맵 선은 색만, 장애 표시 없음)
2. 장비 수집이 시작되어 인터페이스가 자동 발견되면 (수십 분), `topology.yml` 포트 칸을 채우고 `--apply` 한 번 더 → 링크에 Link down 트리거 연결
3. 위치 조정은 `topology.yml` 의 `positions: { 장비: [x, y] }` 로 (웹에서 옮긴 위치는 다시 실행하면 파일 기준으로 돌아감)

패브릭 19대(+ ZTP 대기 B-LF-3 은 합류 때 등록)는 `mfo/inventory/devices.yml`, 서버는 `mgmt/servers/servers.yml`에서 읽습니다.

## 차별화 관제 (12/02) 순서

```sh
python mfo_checks.py --plan        # 만들 것 보기
python mfo_checks.py --apply       # 템플릿 2개(Nexus·Arista)·DCI 2대·서비스 11개·SLA (경로는 12/02 뺌 → 0개)
python register.py --apply         # 템플릿을 장비에 붙이고 호스트 태그(mfo.fabric·mfo.role)
python mfo_checks.py --baseline    # 패브릭이 정상일 때 NVE 피어 수를 장비별 기준선으로 저장
```
대시보드 4쪽 "서비스 · 구성 준수", 메뉴 Services 에서 서비스 트리·SLA 보고.

NVE 피어·OSPF FULL·PIM 이웃 수 트리거는 **최근 값 3개(1분 주기 = 약 2분)가 모두 기준 아래일 때만** 울린다 (12/02). Site A 1세대 9000v(메모리 97~98%)가 약 10분마다 20~40초씩 OSPF hello 를 놓쳐(`DEADTIME`, 설정 변경·로그인 없음) 발생·해제 메일이 쏟아졌기 때문. 진짜 끊김은 2분 늦게 잡힌다.

## 실행 (중앙 서버, Zabbix 웹 설정 마법사를 마친 뒤)

```sh
./register.py --plan
ZBX_URL=http://127.0.0.1/zabbix ZBX_USER=Admin ZBX_PASSWORD=... ZBX_SMTP_PASSWORD='Gmail 앱 비밀번호' ./register.py --apply   # 커뮤니티 기본 CHANGE_ME_SNMP
```

## 하는 일

1. 호스트 그룹, 프록시 MGMT-SRV-A/B (active)
2. 전역 매크로 `{$SNMP_COMMUNITY}` — 모든 SNMP 호스트가 이 값을 씀
3. 호스트: Site A → MGMT-SRV-A 프록시, Site B → MGMT-SRV-B, NOC(DCI·MGMT-R-NOC·중앙 서버) → 중앙 서버 직접
4. MFO 호스트 + 드리프트 항목 `mfo.drift.count`(trapper) + 트리거 `MFO drift detected`
5. 메일 알림 동작: 트리거 이름에 `Unavailable by ICMP ping` / `Link down` / `BGP` / `MFO drift` / `ASA failover: no standby` / `부팅 실패 위험`(12/02) 이 들어가면 메일 (12/02 지금은 동작을 꺼 둠 — 사용자 지시 후 켬) (조건이 바뀌면 다시 실행할 때 기존 동작도 맞춤)
   - ASA 페일오버(11/30): `EXT-B-FW-1`(활성 주소 .75)에 상태 항목 4개 + 트리거 `ASA failover: active unit changed`(화면만)·`ASA failover: no standby unit`(메일)
6. 메일 보내기: Email 미디어 타입을 Gmail SMTP(smtp.gmail.com:587, STARTTLS)로, Admin 사용자에 받는 주소 alert@example.com 등록
   — **메일은 중앙 서버만 보냄** (프록시는 수집만). Zabbix에 SMTP 기능이 들어 있어 postfix 같은 메일 서버 설치 불필요

## 장비·서버가 생긴 뒤 확인할 것

- [ ] Zabbix 7.0 템플릿 이름 (`Cisco Nexus 9000 Series by SNMP`, `Arista by SNMP`, `Cisco IOS by SNMP`) — 없으면 `Network Generic Device by SNMP`로 대체됨
- [ ] **BGP 이웃 감시 항목**: 장비가 SNMP로 EVPN 이웃까지 주는지 보고 항목·트리거 추가 (트리거 이름에 `BGP` 포함)
- [ ] Gmail 앱 비밀번호 만들기 (alert@example.com, 2단계 인증 켠 뒤 Google 계정 → 보안 → 앱 비밀번호) → 실행 때 `ZBX_SMTP_PASSWORD`
- [ ] Alerts → Media types → Email → Test 로 시험 메일 확인
- [ ] SNMP 트랩 수신(snmptrapd → Zabbix)은 폴링이 동작한 뒤 추가

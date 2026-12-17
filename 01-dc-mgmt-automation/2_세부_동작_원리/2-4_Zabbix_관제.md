# 2-4. Zabbix 관제

Zabbix 7.0 LTS로 두 사이트, 두 벤더 장비와 관리 라우터·DCI·외부망·서버까지 약 37대를 한 화면에서 봅니다.
등록·맵·대시보드·메일 설정은 웹에서 손으로 하지 않고 **Zabbix API를 부르는 스크립트**로 만들었습니다. 코드: `5_코드/mgmt/zabbix/`

## 1. 구조

| 부분 | 방식 |
|---|---|
| 서버 | 중앙: Zabbix 서버 + MySQL + 웹(Apache), http://10.99.34.111/zabbix |
| 프록시 | MGMT-SRV-A · B. **active** 방식(프록시가 중앙 10051로 접속), SQLite |
| 누가 수집 | Site A 장비 → 프록시 A, Site B 장비 → 프록시 B, NOC 존(DCI · MGMT-R-NOC · 중앙) → 중앙 직접 |
| 끊겼을 때 | 프록시가 최대 24시간 분량을 쌓아 두었다가(ProxyOfflineBuffer) 연결이 돌아오면 보냄 |
| 메일 | **중앙만** 보냄. Gmail SMTP(587, STARTTLS). Zabbix 기본 기능이라 메일 서버 설치 없음 |

프록시를 둔 이유는 두 가지입니다. 사이트 장비에 대한 SNMP·API 접근을 자기 사이트 서버에서 끝내 관리 링크에 수집 트래픽이 오가지 않게 하고, 관리 링크가 끊겨도 데이터를 잃지 않게 하려는 것입니다.

## 2. 무엇을 어떻게 모으나

| 관제 | 수집 방식 | 주기 | 장비 쪽 권한 | 정의 파일 |
|---|---|---|---|---|
| 응답 (ping) | ICMP | 1분 | — | Zabbix 기본 템플릿 |
| 인터페이스 · CPU · 메모리 | SNMP v2c 폴링 | 1분 | 커뮤니티 `CHANGE_ME_SNMP` (읽기 전용) | Zabbix 공식 템플릿 (Nexus · Arista · IOS) |
| Nexus 9000v 트래픽 보정 | SNMP | 1분 | 위와 같음 | `nexus_template.py` |
| BGP 이웃 | SNMP BGP4-MIB | 1분 | 위와 같음 | `bgp_template.py` |
| 링크 다운 등 이벤트 | SNMP 트랩 (snmptrapd) | 즉시 | — | 서버 `snmptrap.sh` |
| ASA 페일오버 | SNMP | 1분 | 위와 같음 | `register.py` |
| 오버레이 상태 | **Script 항목** → NX-API / eAPI | 1분 | zabbix 계정 (관제 전용 Role) | `js/*_overlay.js` |
| 구성 준수 | **Script 항목** → NX-API / eAPI | 5분 | zabbix 계정 (관제 전용 Role) | `js/*_compliance.js` |
| DCI 저장 안 한 변경 | SSH 항목 (IOS-XE는 API 없음) | 5분 | admin | `mfo_checks.py` |
| 드리프트 건수 | trapper (MFO 콘솔이 보냄) | 1시간 | — | `zabbix.yml` |

**SNMP를 기본으로 둔 이유**: IOL 라우터, IOS-XE, ASA까지 모두 지원하는 공통 방식이고, 공식 템플릿만 붙이면 바로 동작합니다. SNMP가 주지 않는 EVPN 고유 상태만 장비 API로 보충했습니다.

## 3. 차별화 관제 — Script 항목

출발점은 12/02에 실제로 겪은 사고 세 건입니다.

1. BGP·EVPN·Multi-Site가 다 Up인데 사이트 간 ping이 실패함 → 컨트롤 평면만 봐서는 모름
2. 콘솔로 장비를 재구성하다 관리 설정이 통째로 빠짐 → 관제가 끊기기 전에 알아야 함
3. boot 변수 없이 재부팅해 BGW가 loader로 빠짐 → 다음 재부팅 전에 알아야 함

### 동작 방식

```
Zabbix 템플릿 "MFO Nexus 오버레이·준수 (NX-API)" / "MFO Arista 오버레이·준수 (eAPI)"
  └ Script 항목 (JavaScript, 그 장비를 맡은 사이트 프록시가 실행)
       HttpRequest 로 장비 API 호출 (zabbix 계정, 읽기 명령만)
       → 결과를 JSON 한 줄로 반환
  └ 종속 항목들이 JSONPath 로 값을 나눠 가짐 (evpn_up, nve_peers, vni_down, …)
  └ 트리거가 판단 → 맵 · 대시보드 · 메일
```

```javascript
// js/eos_overlay.js 일부 — Arista eAPI 호출
function ea(cmd) {
    var r = new HttpRequest();
    r.addHeader('Content-Type: application/json');
    r.addHeader('Authorization: Basic ' + btoa(p.user + ':' + p.password));
    var body = r.post('https://' + p.ip + '/command-api', JSON.stringify({jsonrpc: '2.0', method: 'runCmds', id: 1,
        params: {version: 1, format: 'json', cmds: ['enable', cmd]}}));
    ...
}
```

| 스크립트 | 장비에 보내는 명령 (읽기만) | 만드는 값 |
|---|---|---|
| 오버레이 (1분) | `show nve peers` · `show nve vni` · `show bgp l2vpn evpn summary` · `show ip ospf neighbor` · `show ip pim neighbor` · `show nve multisite dci-links / fabric-links` (Arista는 `show vxlan vtep / vni`, `show bgp evpn summary`) | NVE 피어 수, VNI up/down, EVPN 이웃, OSPF FULL, PIM 이웃, Multi-Site 링크 |
| 구성 준수 (5분) | `show boot` · `show running-config diff` · running-config 안 관리 줄(username · snmp-server · logging · ntp) · `show accounting log` | 부팅 변수 정상(이미지 존재), 저장 안 한 줄 수, 관리 설정 빠진 줄, 마지막 변경(누가 · 언제 · 무엇) |

- NX-OS는 조회 전용 `cli_show` 형식을 씁니다. JSON-RPC 형식은 부를 때마다 "Configured from vty" syslog를 남겨, 12/02 시험에서 20번 호출에 26건 vs 0건 차이가 났습니다.
- "누가 바꿨나"는 MFO가 한 변경을 빼고 사람이 한 변경만 보여 줍니다.

### 오탐 줄이기

Site A 1세대 9000v(메모리 97~98%)가 약 10분마다 20~40초씩 OSPF hello를 놓쳐 발생·해제 메일이 쏟아졌습니다. 그래서 NVE 피어·OSPF FULL·PIM 이웃 수 트리거는 **최근 값 3개(약 2분)가 모두 기준 아래일 때만** 울리게 했습니다. 진짜 끊김은 2분 늦게 잡히는 대신 오탐이 사라졌습니다.

NVE 피어 기준은 장비마다 다르므로, 패브릭이 정상일 때 `mfo_checks.py --baseline`으로 장비별 기준선을 저장합니다.

## 4. 화면

| 화면 | 내용 | 만드는 곳 |
|---|---|---|
| 맵 | 위 단(관리망 · Site A · DCI · Site B) + 하위 맵 3개, 링크 54개. 링크에 포트를 연결해 **끊기면 선이 빨갛게**. 장비 아이콘은 벤더 색으로 직접 그림 | `topology.yml` + `views.py`, `icons/` |
| 대시보드 "MFO 통합 관제" | ① 전체 현황 ② 패브릭 ③ 사이트 간 · 관리망 ④ 서비스 · 구성 준수 | `dashboard.yml` |
| 서비스 트리 | 장애의 태그(`mfo.fabric` · `mfo.role` · `mfo.check`)로 서비스 상태 계산. 퍼블릭 DC · 범용 서비스 · 구성 준수 | `mfo_checks.py` |
| SLA | "퍼블릭 DC 사이트 간 가용성" SLO 99.9%, 일 단위 보고 (장기 실적은 없음) | `mfo_checks.py` |

맵의 링크 선은 Zabbix가 인터페이스를 자동 발견한 뒤(수십 분) `topology.yml`에 포트를 채우고 다시 등록해야 장애와 연결됩니다.

## 5. 알림 (메일)

트리거 이름에 아래 글자가 들어가면 메일을 보냅니다 (`zabbix.yml`의 `mail_trigger_name_contains`).

| 조건 | 뜻 |
|---|---|
| `Unavailable by ICMP ping` | 장비 응답 없음 (ping 3번 실패) |
| `Link down` | 링크 다운 (인터페이스 자동 발견 트리거) |
| `BGP` | BGP 이웃 끊김 (2분 연속 Established 아님) |
| `MFO drift` | 정책과 장비 설정이 다름 |
| `ASA failover: no standby` | 방화벽 이중화 깨짐 (활성 전환 자체는 화면만) |
| `부팅 실패 위험` | 다음 재부팅 때 loader로 빠질 설정 |

발생과 해제 때 한 통씩 옵니다. 유지보수 기간에는 수집은 계속되고 경고·메일만 멈춥니다.

## 6. 등록 자동화

```sh
python bgp_template.py                 # BGP 이웃 템플릿
python nexus_template.py               # 9000v 트래픽 보정 템플릿
python register.py --plan              # 만들 것 보기
python register.py --apply             # 그룹 · 프록시 · 호스트 · 템플릿 연결 · MFO 호스트 · 맵 · 대시보드 · 메일 동작
python mfo_checks.py --apply           # 차별화 템플릿 2개 · DCI SSH 항목 · 서비스 · SLA
python register.py --apply             # 템플릿을 장비에 붙이고 태그
python mfo_checks.py --baseline        # 정상일 때 NVE 피어 기준선
ZBX_SMTP_PASSWORD='앱 비밀번호' python register.py --mail-only   # Gmail 연결
```

- 장비 목록은 MFO와 같은 `mfo/inventory/devices.yml`을 읽고, MFO 대상이 아닌 장비(관리 라우터·DCI·외부망)는 `hosts_extra.yml`, 서버는 `mgmt/servers/servers.yml`에서 읽습니다. **장비 목록이 한 곳**이라 MFO와 Zabbix가 어긋나지 않습니다.
- 다시 실행해도 같은 결과가 나옵니다(있으면 고치고, 없으면 만듦).
- 맵을 고칠 때 `linktriggers`(링크와 트리거 연결)를 빠뜨리면 선이 빨갛게 변하지 않습니다.
- `tests/`에 가짜 API로 등록·맵·대시보드를 시험하는 코드와, JS를 node로 돌려 실제 장비 출력 형식을 해석하는 시험이 있습니다(32개).

## 7. 시험 결과

| 시험 | 결과 |
|---|---|
| 관제 독립 (MFO 콘솔 정지) | 정지 중에도 수집·트리거 계속 |
| 프록시 보관 후 전송 | 5분 단절 → 해제 13초 뒤 빈 구간 채움 |
| 링크 단절 감지·메일 | 감지 7초, 메일 1초 뒤, 맵 선 빨강 (영상 [V5_링크단절_감지복구.mp4](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V5-link-down-monitoring.mp4)) |
| 장비 응답 없음 | 약 3분에 경고·메일, 해제 메일 |
| ASA 페일오버 | 전환 감지, 대기 장비 2초 공백까지 메일 |
| 사람 변경 추적 | 누가 · 언제 · 무엇 표시 |
| 보호 동작 원인 알림 | BPDU guard · BGW 경로 수 상한 로그를 18초 안에 감지·메일, 옛 로그 오탐 0 |
| 실제 장애 (A-SSP-2 밤사이 재시작, 12/02~03) | 감지 즉시 메일, 정책 기준선이 빠진 28줄을 지목, 복구 뒤 해제 메일 7통 · 드리프트 0 |

로그: `4_시연자료/로그/1201_관제_시험4건/`, `1203_실제장애/`, 사진: `4_시연자료/사진/4_Zabbix_대시보드·메일/`

## 8. 더 볼 자료

| 파일 | 내용 |
|---|---|
| `6_참고문서/Zabbix_차별화_관제.md` | 차별화 관제 설계와 근거 |
| `6_참고문서/Zabbix_장비별_수집항목.md` | 장비 종류별 수집 항목 전체 |
| `6_참고문서/사이트간_데이터평면_트러블슈팅.md` | 사고 ①의 원인(PIP/VIP)을 패킷 캡처로 찾은 과정 |
| `5_코드/mgmt/zabbix/README.md` | 파일 구성과 실행 순서 |

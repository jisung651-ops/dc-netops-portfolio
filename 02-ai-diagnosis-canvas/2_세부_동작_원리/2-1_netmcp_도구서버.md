# 2-1. netmcp — AI가 쓰는 네트워크 도구 서버

코드: [`6_코드/netmcp/netmcp.py`](../6_코드/netmcp/netmcp.py) (도구 정의 143줄) · [`netlib.py`](../6_코드/netmcp/netlib.py) (실제 동작 513줄)

## 1. 하는 일

AI(Claude)는 장비에 직접 접속하지 않습니다. "이 도구를 이 값으로 불러 줘"라고 요청만 합니다. 그 요청을 받아 실제로 장비 · Zabbix · MFO에 접속하고, 결과를 글로 돌려주는 프로그램이 **netmcp**입니다.

```
Claude ──"device_show(B-LF-1, show ip bgp summary)"──▶ netmcp ──NX-API/eAPI/SSH──▶ 장비
       ◀──────────── 출력 (비밀 줄 가림, 6,000자까지) ──────────┘
```

- MCP 규격의 서버라서, MCP를 지원하는 AI 프로그램이면 어디든 붙일 수 있습니다. Claude Code, Claude Desktop, Anthropic SDK 등이 그렇습니다.
- 통신은 **stdio**(표준 입출력)로 합니다. AI 프로그램이 netmcp를 자식 프로세스로 띄우고, 파이프로 JSON 메시지를 주고받습니다. 그래서 따로 포트를 열 필요가 없습니다.
- 맥에서는 `ssh 서버 python netmcp.py` 형태로 띄워 원격으로 씁니다 ([3_AI_연결_방법.md](../3_AI_연결_방법.md) 3절).
- 파일은 두 개로 나눴습니다.
  - `netmcp.py`: MCP 껍데기입니다. 도구 이름과 설명을 정의합니다.
  - `netlib.py`: 실제 동작입니다. MCP 없이도 파이썬에서 바로 시험할 수 있습니다.

## 2. 도구 14개

**도구 설명(docstring)이 곧 AI에게 주는 사용 설명서입니다.** AI는 이 설명만 보고 언제 어떤 값으로 부를지 정합니다. 그래서 설명에 "Arista는 `show bgp evpn summary`, Nexus는 `show bgp l2vpn evpn summary`처럼 문법이 다르다" 같은 요령까지 적어 두었습니다.

### 조회 (12개, 전부 읽기 전용)

| 도구 | 입력 | 돌려주는 것 | 접속 대상 |
|---|---|---|---|
| `inventory` | site, role | 장비 이름 · 사이트 · 역할 · 플랫폼 · 관리 IP | `devices.yml` + `ios_devices.yml` (파일) |
| `topology` | device | 링크 목록 (a · 포트 ↔ b · 포트, 종류: underlay · peer · dci · ext · mgmt) | `topology.yml` (파일) |
| `device_show` | device, command | show 명령 출력 | Nexus NX-API · Arista eAPI (HTTPS) · IOS SSH |
| `device_ping` | device, target, size, df_bit, source, vrf, count | ping 결과. 명령은 도구가 조립 | 같음 |
| `ip_owner` | ip | 그 IP를 가진 장비 · 인터페이스 · VRF (보조 IP · vPC 공용 VTEP · Multi-Site VIP 포함) | `ipmap.json` (하루마다 새로 만듦) |
| `ipmap_refresh` | — | IP 표를 지금 새로 만듦 (25대 동시 조회, 약 20초, 198개) | 장비 |
| `zabbix_problems` | min_severity, host | 현재 장애 (최신 50개) | Zabbix API `problem.get` |
| `zabbix_items` | host, search | 항목 검색 → itemid · 마지막 값 | `item.get` |
| `zabbix_history` | itemid, hours | 항목 최근 값 (60개까지) | `history.get` |
| `mfo_drift` | — | 정책 대비 어긋남 (장비 · 항목 · 정책 줄 · 장비 줄 · 백업 시각) | MFO `/api/drift` |
| `mfo_policy` | tenant | 테넌트 정책 + 정책 버전 이력 12개 | MFO `/api/policy` |
| `mfo_preview` | device | 정책대로 배포하면 장비마다 새로 들어갈 줄 (장비 접속 없이 백업으로 계산) | MFO `/api/preview` |

### 화면 · 조치 (2개)

| 도구 | 하는 일 |
|---|---|
| `canvas_card` | 화면에 카드 한 장을 올림. 종류: summary(판단) · evidence(근거) · hypothesis(원인 후보 표) · chart(Zabbix 추이) · topology(관련 장비 그림) · next(사람이 볼 것) · verify(검증) · note |
| `propose_action` | 조치안을 올림 (**실행 안 함**). deploy · restore · read 중 하나. 올리면서 MFO 계획을 미리 계산해 붙임 (deploy = 장비별 넣을 줄, restore = 정책 diff · 지울 줄) |

`canvas_card` 도구 자체는 "카드를 올렸다"라는 답만 돌려줍니다. 실제로 화면에 카드를 띄우는 일은 캔버스 서버가 합니다. 캔버스 서버는 Claude의 출력 흐름에서 `canvas_card` 호출을 보고, 그 입력값(제목 · 본문 · 장비 목록)으로 카드를 그립니다 ([2-3](2-3_캔버스_서버와_화면.md)). AI가 화면 내용을 고르는 이 방식을 Cisco AI Canvas는 "생성형 화면"이라고 부릅니다.

## 3. 장비 종류별 접속

| 플랫폼 | 장비 | 방식 | 계정 |
|---|---|---|---|
| Nexus (nxos) | Site A 전체, B 스파인 · BGW | NX-API `POST https://<IP>/ins`, `cli_show_ascii` (사람이 보는 글자 출력) | **zabbix (network-operator, 읽기 전용)** |
| Arista (eos) | Site B 리프 · 보더 | eAPI `POST https://<IP>/command-api`, `runCmds` format text | **zabbix (읽기 전용)** |
| IOS | DCI-R1 · R2, 관리 라우터 3대 | 시스템 `ssh` + 옛 키 교환 옵션(`diffie-hellman-group14-sha1`, `ssh-rsa`) | admin (읽기 전용 계정이 없음 → 안전장치는 허용 목록뿐) |

- **읽기 전용 계정은 파이널 Zabbix 관제용으로 만든 것을 그대로 씁니다.** 시험해 보니 설정 명령을 보내도 장비가 거부했습니다. 도구가 실수해도 장비가 막아 주는 두 번째 벽입니다.
- **IOS 암호 전달:** 암호는 `SSH_ASKPASS`(`askpass.sh`가 환경 변수를 읽어 줌)로 넘깁니다. 그래서 명령줄이나 프로세스 목록에 암호가 남지 않습니다. 파이썬 SSH 라이브러리(paramiko 5)는 옛 키 교환을 지원하지 않아서 시스템 OpenSSH를 씁니다.
- **ping 조립:** ping은 AI가 명령을 직접 쓰지 않습니다. 크기 · DF 비트 · 출발지 · VRF 값만 받고 명령은 도구가 만듭니다. 플랫폼마다 문법이 달라서입니다. 예를 들어 Nexus는 `packet-size … df-bit … vrf`, EOS · IOS는 `size … df-bit repeat`입니다. 값마다 형식도 검사합니다. 크기는 36~9216, 횟수는 5 이하, 출발지는 인터페이스 이름 형식만 받습니다.

## 4. 안전장치 (모두 netlib.py 안)

| 장치 | 코드 | 내용 |
|---|---|---|
| 명령 허용 목록 | `SHOW_ALLOW` | `show` 뒤에 허용된 주제만: version · interface · ip route/bgp/ospf/arp/pim · bgp · nve · vxlan · l2route · evpn · mac address-table · vlan · spanning-tree · vpc · mlag · port-channel · lacp · lldp · cdp · logging last · hardware access-list tcam · vrf · ntp · processes cpu 등 |
| 금지 문자 | `FORBIDDEN_CHARS` | `; \| > < & \` $` 줄바꿈 → 명령 이어 붙이기 · 리다이렉트 차단 |
| 금지 주제 | `check_command` | `running-config` · `startup-config` · `tech-support` (설정 전체 · 대용량) |
| 비밀 가림 | `SECRET_LINE` | password · secret · community · key · key-string · passphrase · tacacs · radius가 들어간 줄은 `**** (비밀 줄 가림)`으로 바꾼 뒤 AI에 전달 |
| 출력 크기 | `MAX_OUT` | 도구 응답 하나에 6,000자까지 (AI가 읽는 양 = 한도 절약 겸) |
| Zabbix | `Zabbix.call` | `*.get`(조회)과 로그인만. 다른 메서드는 코드에서 거부 |
| MFO | `MFO.plan` | 조회(GET)와 계획 계산(`/api/restore/plan` 등, 커밋 없음)만. 실행(`post_apply`)은 MCP 도구로 내보내지 않고 캔버스 서버만 부름 |
| 오류 | `_run` | 도구 오류는 예외 대신 "[도구 오류] …" 글로 돌려줌 → AI가 읽고 다른 방법을 찾음 (예: 문법 틀린 명령을 고쳐 다시 부름) |

막힌 명령은 이렇게 돌아갑니다.

```
device_show(B-LF-2, "show running-config")  → [도구 오류] 허용 안 됨: 설정 전체·tech-support 는 읽지 않습니다
device_show(B-LF-2, "show vlan | include 230") → [도구 오류] 허용 안 됨: 명령에 ; | > < & ` $ 같은 문자는 쓸 수 없습니다
```

## 5. 기록

- 도구를 부를 때마다 `{시각, 도구, 입력, 결과}` 한 줄을 `NETMCP_RUN_LOG` 파일에 씁니다.
- 결과는 비밀 줄을 가린 뒤의 값입니다.
- 이 파일이 진단 기록의 `tools.jsonl`이며, 문서 근거로 씁니다.
- 맥 Claude Code에서 부른 것은 `mac_claude_code.tools.jsonl` 파일에 따로 쌓입니다.

## 6. 비밀은 어디에

| 비밀 | 위치 |
|---|---|
| 장비 · Zabbix · MFO 계정 | CENTRAL `~/.config/agentops/netmcp.env` (권한 600). netlib가 시작할 때 읽어 환경 변수로 |
| AI에게 가는 것 | 도구 결과만. 계정 · 암호는 AI 쪽으로 가지 않음 |

예시 파일: [`6_코드/설정_예시/netmcp.env.example`](../6_코드/설정_예시/netmcp.env.example)

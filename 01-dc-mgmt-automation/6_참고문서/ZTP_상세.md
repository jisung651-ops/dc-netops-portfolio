# 공부 5 — ZTP (새 장비 자동 합류)

## ① 한 줄 요약
설정이 없는 새 Arista 리프를 켜면, 사이트 서버의 DHCP·부트 스크립트로 접속하고, **콘솔에서 승인 한 번**이면 설정을 받아 재부팅한 뒤 Day-1·Zabbix 등록까지 자동으로 끝나 패브릭에 합류한다.

---

## ② 핵심 개념

### ZTP란
| 항목 | 내용 |
|---|---|
| 이름 | Zero Touch Provisioning — "손대지 않고 설정 넣기" |
| 하는 일 | 공장 출하 상태 장비가 전원만 켜면 네트워크로 설정을 받아 감 |
| 왜 필요한가 | 증설 때마다 콘솔 케이블 꽂고 한 대씩 입력하면 느리고 실수가 생김. 신규 데이터센터(Site B)는 앞으로 리프가 계속 늘어남 |
| 우리 시나리오 | Site B(부산, 신규 DC)에 리프 B-LF-3 증설. 외부망 없음. 기존 7대는 손대지 않음 |

### Arista EOS ZTP 동작
| 단계 | 동작 |
|---|---|
| 1. 시작 조건 | **startup-config가 없으면** 부팅 후 ZTP 모드로 들어감 |
| 2. DHCP | 연결된 포트(Management1, Ethernet)로 DHCP 요청을 보냄. Ethernet 쪽 상대(스파인)는 응답하지 않으니, 실제 응답은 관리 존 DHCP에서 옴 (모든 포트에 보내는지는 버전별 확인 필요) |
| 3. 부트 파일 | DHCP 응답의 **option 67(bootfile name)** 에 적힌 주소에서 파일을 받음 (HTTP/TFTP) |
| 4. 파일 종류 | 첫 줄이 `#!`로 시작하면 **스크립트로 실행**, 아니면 **설정 파일로 보고 startup-config로 저장** |
| 5. 끝 | 스크립트가 정상 종료(0)하거나 설정 저장이 끝나면 **재부팅** → 새 startup-config로 올라옴 |
| 6. 실패 시 | 스크립트가 실패하면 ZTP를 처음부터 다시 시도 |

| 명령 | 의미 |
|---|---|
| `zerotouch cancel` | 이번 ZTP를 멈추고 재부팅. 다음에도 설정이 없으면 다시 ZTP 시작 |
| `zerotouch disable` | ZTP를 끔 (플래시에 기록해 계속 유지). 수동 구성 장비에 씀 |
| 우리 Day-0 문서 | 기존 장비는 `zerotouch cancel` 후 수동 구성 / **B-LF-3는 하지 않음**(ZTP를 써야 하니까) |

### DHCP 기초
| 항목 | 내용 |
|---|---|
| DORA | Discover(브로드캐스트로 찾기) → Offer(서버가 주소 제안) → Request(그 주소 쓸게요) → Ack(확정) |
| 임대(lease) | 주소를 정해진 시간만 빌려 줌. 우리는 15분 — ZTP 동안만 쓰는 임시 주소라 짧게 |
| option 66 | TFTP 서버 이름 (Cisco POAP 등이 씀) |
| option 67 | 부트 파일 이름/주소. **Arista ZTP가 보는 값.** 우리는 URL 전체를 넣음 |
| option 60 | 장비 쪽이 보내는 "제조사 종류" 표시(vendor class). 서버가 장비 종류별로 다르게 응답할 때 씀 |
| option 3 | 기본 게이트웨이 (우리는 관리 라우터 .1) |
| 릴레이 | DHCP 요청은 브로드캐스트라 **라우터를 못 넘음.** 서버가 다른 대역이면 게이트웨이에 릴레이(`ip helper-address`) 필요. 우리는 사이트 서버와 장비 관리 포트가 **같은 L2(MGMT-B 포트 그룹)** 라 필요 없음 |

---

## ③ 우리 구현 (12/01 설치, 커밋 `7a72123`)

### 전체 흐름
```
[새 리프 B-LF-3]          [MGMT-SRV-B 10.255.2.10]                 [중앙 콘솔 10.99.34.111:8080]
 설정 없이 부팅
 DHCP 요청 ───────────→ dnsmasq: 임시 IP(.200~.209) + option 67
 부트 스크립트 받기 ←──── http://10.255.2.10:8081/ztp/bootstrap
 /ztp/hello (MAC·모델) ─→ 상태 "승인 대기" 기록 ─────────────────→ 화면에 뜸
 10초마다 /ztp/config ─→ 204(아직) …                              운영자: 이름 골라 승인
                         ←────── 설정 + 승인 (/ztp/approve, HTTPS+토큰) ← 템플릿으로 설정 생성
 설정 받음(200) → startup-config 저장 → /ztp/done → 재부팅
                         관리 IP:22 응답 감시 → "관리 연결" ──────→ Day-1(01_mgmt_baseline)
                                                                   → Zabbix 등록(B-LF-1 복제)
                         ←────── 합류 표시 (/ztp/mark) ─────────────
```

### 구성 요소와 실제 값
| 구성 | 위치 | 값·설명 |
|---|---|---|
| DHCP | MGMT-SRV-B, `/etc/dnsmasq.d/mfo-ztp.conf` | `port=0`(DNS 끔 — systemd-resolved 충돌 방지), `interface=ens38` + `bind-interfaces`(관리 NIC만), `dhcp-range=10.255.2.200,10.255.2.209,255.255.255.0,15m`, `dhcp-option=option:router,10.255.2.1`, `dhcp-option-force=67,"http://10.255.2.10:8081/ztp/bootstrap"`, `log-dhcp` |
| `dhcp-option-force` | 〃 | 장비가 요청 목록에 option 67을 안 넣어도 보냄 |
| 풀 범위 | .200~.209 | 장비 관리 IP 규칙(.1 라우터, .10 서버, .11~.78 장비)과 안 겹침 |
| 장비용 HTTP | `mfo/site/ztp.py` (site_api.py가 같이 띄움), 10.255.2.10:**8081** | `/ztp/bootstrap`(스크립트), `/ztp/hello`, `/ztp/config?mac=`, `/ztp/done`. 인증 없음 |
| 관리용 API | `mfo/site/site_api.py`, 8443 **HTTPS + 토큰** | `GET /ztp`, `POST /ztp/approve`, `/ztp/mark`, `/ztp/forget` — 중앙만 부름 |
| 상태 파일 | 사이트 `/var/lib/mfo-ztp/state.json` | MAC별 상태·기록 |
| 중앙 후속 기록 | `/var/lib/mfo-console/ztp.json` | Day-1·Zabbix 단계 |
| 설정 템플릿 | `mfo/templates/ztp_eos.j2` | hostname, admin, Management1(VRF MGMT, 관리 IP), 기본 경로, `management ssh vrf MGMT`, `service routing protocols model multi-agent`. 언더레이는 정책 `underlay` 절에 그 장비가 있으면 `templates/ztp_underlay_eos.j2` 로 만들어 붙임 (12/03, 전에는 장비별 손 파일) |
| 방화벽 | ufw (MGMT-SRV-B) | 관리 NIC 67/udp, 관리 존(10.255.2.0/24)→8081/tcp만 |
| 설치 | `mfo/tools/central_setup.py --ztp` | 코드 게시, 사이트 컨트롤러 재시작, dnsmasq·방화벽 |

### 부트 스크립트가 하는 일 (장비 안에서 실행)
1. 관리 포트(`ma1`) MAC과 `show version | json`(모델·버전·시리얼) 읽기 — `FastCli`, `ma1` 이름은 **실장비 시험 전 가정**
2. `/ztp/hello`로 알림 → 사이트가 "승인 대기" 기록
3. 10초마다 `/ztp/config?mac=…` — 204면 기다림, 404면(서버가 모름) hello부터 다시
4. 200이면 `/mnt/flash/startup-config`에 저장 → `/ztp/done` → 종료 코드 0 → EOS가 재부팅
5. 1시간 동안 승인이 없으면 종료 코드 1 → EOS가 ZTP를 다시 시작

### 상태 8단계 (콘솔 화면)
| # | 상태 | 누가 바꿈 |
|---|---|---|
| 1 | 승인 대기 (waiting) | 장비 hello |
| 2 | 승인 (approved) | 콘솔 승인 |
| 3 | 설정 전달 (config_sent) | 장비가 설정을 받아 감 |
| 4 | 재부팅 (rebooting) | 장비 done |
| 5 | 관리 연결 (online) | 사이트가 관리 IP:22 응답 확인 (10초마다) |
| 6 | Day-1 적용 | 중앙이 01_mgmt_baseline을 그 장비에만 |
| 7 | Zabbix 등록 | 중앙이 같은 사이트·역할 장비(B-LF-1) 호스트를 복제, IP만 바꿈 |
| 8 | 합류 (joined) | 중앙이 사이트에 표시 → 사이트 장비로 취급 |
| 예외 | 응답 없음 (no_response) | 설정 전달 후 20분간 SSH 없음 (확인은 계속) |

### 역할 나눔: 중앙은 판단, 사이트는 실행
| 일 | 사이트 서버 | 중앙 |
|---|---|---|
| DHCP·스크립트·설정 전달·상태 기록·SSH 감시 | ✔ | |
| 승인, 설정 생성, Day-1 지시, Zabbix 등록, 합류 결정 | | ✔ |
DHCP는 같은 L2에 있어야 하므로 사이트에 둠. 기존 MFO 구조("중앙은 지시, 사이트가 실행")와 같음.

### 인벤토리 처리
| 항목 | 내용 |
|---|---|
| 장비 목록 | `devices.yml`에 `B-LF-3 … mgmt_ip: 10.255.2.43, ztp: pending` |
| Ansible 그룹 | `ztp_b`에만 들어감 (`site_b` 아님) → 합류 전에는 "사이트 전체" 작업 대상 아님 |
| 합류 전 허용 작업 | 00 점검·01 관리 설정·04 백업만 (테넌트 배포 안 됨) |
| 합류 후 | 사이트 컨트롤러가 `site_b` + 합류 장비를 사이트 장비로 봄 → 테넌트 배포·점검 대상 |
| 콘솔 화면 | 합류 전에는 개요·배포·점검에 안 보임 |
| Zabbix 일괄 등록 | `register.py`는 `ztp: pending` 장비를 건너뜀 (합류 때 콘솔이 등록) |

**합류를 git이 아니라 사이트 상태로 판단한 이유:** 콘솔이 `devices.yml`을 자동 커밋하면, 맥에서 다음에 코드를 게시할 때 덮어써질 수 있음. 그래서 장비 목록은 그대로 두고, 합류 여부는 사이트 서버 상태 파일로 판단. `ztp: done`으로 바꾸는 건 나중에 손으로 정리.

### 예외 처리
| 상황 | 동작 |
|---|---|
| 서버가 재시작돼 장비를 모름 | `/ztp/config`가 404 → 스크립트가 hello부터 다시 |
| 합류했던 장비가 초기화돼 다시 ZTP | 이름 배정을 지우고 "승인 대기"부터 다시, 중앙 후속 기록도 새로 |
| 한 이름을 두 장비에 승인 | 거부 ("다른 장비에 이미 배정") |
| 장비 목록에 없는 이름 | 거부 ("ZTP 후보가 아님") |
| Day-1 실패·Zabbix 실패 | 그 단계에서 멈추고 "다시 시도" 버튼 |
| 다른 작업 실행 중 | Day-1은 작업이 끝날 때까지 기다렸다 시작 |
| 장비 설정에 한글 | 승인자 이름이 한글이면 영문 "console"로 바꿔 주석에 넣음 |

---

## ④ 왜 이렇게 했나

### 식별 방식
| 방식 | 장점 | 단점 | 선택 |
|---|---|---|---|
| MAC 미리 등록 | 단순·확실 | MAC을 미리 알아내 입력해야 함 | |
| **승인 방식** | 모르는 장비는 설정 못 받음. 화면에 "새 장비 왔다"가 보여 시연에 좋음 | 부트 스크립트·대기 로직이 더 필요 | ✔ (12/01 사용자 결정) |
| LLDP 이웃으로 자동 판별 | 사람 손 없음 | 구현이 복잡, 잘못 붙이면 엉뚱한 설정 | |

### 도구
| 방식 | 내용 | 우리에게 |
|---|---|---|
| 단순 설정 파일 | option 67에 장비별 설정 파일 주소 → 바로 저장·재부팅 | 승인 단계를 못 넣음. 아무 장비나 받아 감 |
| Arista ZTPServer | Arista 오픈소스. 부트 스크립트 + 장비 정의 + LLDP 패턴(neighbordb) | 구조는 우리와 비슷. 별도 서버라 콘솔 승인·Day-1·Zabbix 연동을 따로 만들어야 함. 최근 유지 상태 확인 필요 |
| Arista CloudVision | Arista 관리 플랫폼, ZTP·설정·관제 통합 | 상용 라이선스, 실습 환경에 없음 |
| Cisco POAP | Nexus의 ZTP. DHCP(66/67) → Python 스크립트가 이미지·설정 처리 | Nexus용. 우리 증설 대상은 Arista |
| **우리 방식** | EOS 표준 ZTP(option 67 + 스크립트) 위에 승인·MFO 연동을 얹음 | 콘솔 하나에서 승인→Day-1→Zabbix까지 이어짐 |

요약: **"EOS 표준 ZTP(DHCP option 67 + 부트 스크립트) 위에 승인 단계와 MFO 연동을 얹었다."**

### 범위 (12/01 결정)
| 항목 | 결정 |
|---|---|
| 넣을 설정 | 관리 설정 + **리프 쪽 언더레이까지** (12/03부터 정책 `underlay` 절에서 생성 — 12/01 B-LF-1 형식으로 손으로 쓴 파일과 같은 결과) |
| 기존 Arista 4대 | 손대지 않음 (수동 Day-0 유지) |
| 시연 장비 | 새 vEOS B-LF-3 (4GB, CPU Limit 해제, Management1 → MGMT-B, 스파인 E1/6 결선 — 팀이 PNET 에 만듦) |
| **스파인 쪽** | **미리 준비해 두는 방식 (12/01 결정)** — 아래 "ZTP 범위와 스파인 사전 준비" |

### ZTP 범위와 스파인 사전 준비 (12/01 결정)

리프 하나를 붙이는 일은 링크 **양 끝**의 일입니다. 리프 쪽은 ZTP 가 주지만, 스파인 쪽(포트 주소·OSPF·BGP 이웃)이 없으면 B-LF-3 는 관리망으로만 붙고 패브릭에는 못 들어옵니다.

**실무에서 나누는 단계**

| 단계 | 하는 일 | 우리 구현 |
|---|---|---|
| Day-0 (ZTP 본체) | 장비 확인(시리얼·MAC) → 표준 OS 로 올림 → 관리 IP·계정·접속 → 관리 시스템에 등록 | 승인 → 이름·관리 IP·SSH ACL (OS 업그레이드·배선 확인은 안 함) |
| Day-1 (패브릭 합류) | 언더레이·EVPN 이웃, 관제·로그 | 리프 쪽 언더레이는 ZTP 첫 설정에 포함, 관리 Day-1 자동. **스파인 쪽은 사전 준비** |
| Day-2 (서비스) | 테넌트·VLAN·VRF 배포, 변경, 점검 | MFO 배포(02)·점검 |

**스파인 쪽을 처리하는 실무 방식**

| 방식 | 내용 | 예 |
|---|---|---|
| 컨트롤러가 양 끝을 같이 | 새 리프 설정과 스파인 포트·이웃 설정을 컨트롤러가 함께 만들어 배포. 배선은 LLDP 로 먼저 확인 | Cisco NDFC(POAP), Arista CloudVision, Juniper Apstra |
| **스파인 사전 준비 (우리 선택)** | 앞으로 쓸 스파인 포트에 주소·라우팅·이웃을 **미리** 넣어 둠 → 증설 때 기존 장비를 바꾸지 않음 | 포트 미리 설정 |
| BGP 동적 이웃 | 스파인이 "이 대역에서 오는 iBGP 는 받음" → 리프가 늘어도 BGP 쪽 수정 없음 (링크 주소·OSPF 는 여전히 필요) | `neighbor 172.16.2.0/24` 형식 |
| BGP unnumbered | 링크에 IP 없이 IPv6 링크 로컬로 이웃 → 링크 주소 계획도 필요 없음 | RFC 5549 계열 |

**우리 선택 이유**: ① 시연에서 "새 장비만 켜면 BGP 이웃까지 올라온다"가 그대로 보임 ② 증설 때 기존 장비를 자동으로 바꾸지 않아 안전 (MFO 가 스파인까지 자동으로 바꾸게 만들면 위험하고 12/10 까지 크다) ③ 스파인 두 대에 한 번, 10줄 정도.

**스파인 준비 설정** (B-SP-1·2 각각, 기존 포트·이웃은 그대로 두고 추가만. **Site B 담당 동의 후** 미리보기 → 적용)

```
interface Ethernet1/6
  description TO-B-LF-3
  no switchport
  mtu 9000
  ip address 172.18.2.20/31        ← B-SP-2 는 172.18.2.22/31
  ip ospf network point-to-point
  ip router ospf UNDERLAY area 0.0.0.0
  no shutdown
router bgp 65002
  neighbor 172.16.2.43
    inherit peer RR-CLIENT
    description B-LF-3
```

| 상태 | B-LF-3 |
|---|---|
| 스파인 준비 전 | ZTP·Day-1·Zabbix 합류까지 됨. OSPF·BGP 이웃 없음 → Zabbix "BGP peer not established" 메일 2통 |
| 스파인 준비 후 | 재부팅 직후 OSPF → iBGP EVPN(스파인 RR) 성립, 다른 리프가 새 VTEP 172.17.2.43 을 앎. 테넌트는 MFO 배포(02)로 |

ZTP 시험이 **기존 장비에 주는 영향**: 설정 변경 없음 (Day-1 은 B-LF-3 한 대에만). ZTP 도중 B-LF-3 포트가 잠깐 L2 라 SP-1·SP-2 의 VLAN 1 이 이어지지만, 두 스파인 사이에 다른 L2 경로가 없고 VLAN 1 은 비어 있어 루프·영향 없음. 스파인 E1/6 은 지금 설정 없는 L2 포트(VLAN 1).

---

## ⑧ 더 볼 파일
| 파일 | 내용 |
|---|---|
| `mfo/site/ztp.py` | 사이트: 장비용 HTTP, 부트 스크립트, 상태, SSH 감시 |
| `mfo/site/site_api.py` | 사이트 관리 API (`/ztp`, approve·mark·forget), 후보 장비 허용 |
| `mfo/console/console.py` (ZTP 절) | 중앙: 설정 생성, 승인, Day-1·Zabbix·합류 자동 진행 |
| `mfo/templates/ztp_eos.j2` | ZTP로 주는 설정 |
| `mfo/tools/central_setup.py` (`ztp_conf`, `install_ztp`) | dnsmasq·방화벽 설치 |
| `mfo/README.md` "장비 증설 ZTP" | 요약 |
| `docs/노드_스펙_전달.md` | B-LF-3 노드 준비 |
| `docs/시연_시나리오_초안.md` 장면 B | 시연 순서 |

# 2-3. ZTP — 장비 증설

Site B에 Arista 리프를 **설정 없이 켜고 콘솔에서 승인만 하면** 관리망·관제·패브릭에 합류시키는 기능입니다. 기존 장비는 건드리지 않습니다.
코드: `5_코드/mfo/site/ztp.py`(사이트 서버), `console/console.py` ZTP 부분, `templates/ztp_eos.j2` · `ztp_underlay_eos.j2`

## 1. 흐름

```
새 Arista (설정 없음)            MGMT-SRV-B (사이트)                  MGMT-SRV-CENTRAL (콘솔)
      │ ① 부팅, EOS ZTP 가 Management1 로 DHCP 요청
      │ ─────────────────────────→ dnsmasq: 임시 IP 10.255.2.200~209
      │ ←───────────────────────── + option 67 = http://10.255.2.10:8081/ztp/bootstrap
      │ ② bootstrap 스크립트 받아 실행
      │ ── /ztp/hello (MAC·모델·버전) →  상태 "승인 대기"  ──────────→  콘솔 "장비 증설(ZTP)"에 표시
      │                                                               ③ 운영자가 이름 골라 승인
      │                                          ←── /ztp/approve ── 중앙이 첫 설정 + 언더레이 생성
      │ ④ 10초마다 /ztp/config 확인 → 설정 받음
      │    startup-config 로 저장 → /ztp/done → 재부팅
      │ ⑤ 관리 IP 로 부팅 ──────────→ 22번 응답 확인 → "관리 연결"
      │                                                               ⑥ Day-1(01_mgmt_baseline, 그 장비만)
      │                                                                  → Zabbix 등록 → "합류"
```

| 상태 | 뜻 |
|---|---|
| 승인 대기 | hello를 보낸 모르는 장비. 설정을 못 받음 |
| 승인 (설정 받기 대기) | 운영자가 이름을 고름 |
| 설정 전달 → 재부팅 중 | 장비가 설정을 받아 저장하고 재부팅 |
| 관리 연결 | 새 관리 IP의 22번이 열림 |
| 합류 | Day-1 · Zabbix 등록까지 끝 |
| 응답 없음 | 설정 전달 뒤 20분 안에 SSH가 안 열림 |

12/02 시험에서 B-LF-3 승인부터 합류까지 1회 약 3분 30초 걸렸습니다 (영상 [V4_ZTP_합류.mp4](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V4-ztp-join.mp4)). 합류 뒤 같은 정책으로 테넌트 배포까지 했습니다 ([V4b_B-LF-3_테넌트배포.mp4](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/dc-V4b-new-leaf-tenant-deploy.mp4)).

## 2. 첫 설정에 들어가는 것

| 부분 | 내용 | 출처 |
|---|---|---|
| Day-0 | hostname, admin, Management1(VRF MGMT, 관리 IP), 관리 기본 경로, SSH + SSH ACL | `ztp_eos.j2`, 장비 목록 `devices.yml`의 이름·관리 IP |
| 언더레이 | 스파인 쪽 링크 IP(/31), Lo0·Lo1, OSPF, iBGP EVPN 이웃 | 정책 `underlay.devices.<이름>` + `ztp_underlay_eos.j2`. 포트 설명은 같은 /31 상대 장비에서 계산 |
| Day-1 | mfo·zabbix 계정, eAPI, SNMP, syslog, NTP, 관리 ACL | 합류 뒤 `01_mgmt_baseline`이 넣음 (다른 장비와 같은 경로) |

SSH ACL을 첫 설정부터 넣어, 재부팅 직후에도 자기 사이트 서버와 중앙만 들어올 수 있게 했습니다.

## 3. 스파인 쪽 사전 준비

ZTP는 **새 장비만** 설정합니다. 기존 스파인의 포트와 BGP 이웃은 미리 넣어 둡니다(실무의 "스파인 포트 사전 준비" 방식).

```
B-SP-1  interface Ethernet1/6  172.18.2.20/31 (OSPF UNDERLAY p2p, MTU 9000)
B-SP-2  interface Ethernet1/6  172.18.2.22/31
        router bgp … neighbor 172.16.2.43 inherit peer RR-CLIENT
```

Site B 담당 동의를 받고 MFO 미리보기 → 적용 순서로 넣었습니다. 새 장비가 들어오기 전까지는 이 포트가 down이고 이웃이 Idle입니다.

## 4. 안전장치

| 위험 | 대응 |
|---|---|
| 아무 장비나 연결하면 설정을 받아 감 | 모르는 장비는 "승인 대기"만. 운영자가 이름을 골라야 설정 생성 |
| DHCP가 다른 망에 새어 나감 | dnsmasq는 B 존 관리망 NIC에서만. 강의실 망(10.99.34.0/24)에는 띄우지 않음 |
| 장비용 HTTP(8081, 인증 없음) | ufw로 B 관리 존에서만 열림. 조회·승인은 사이트 컨트롤러 HTTPS + 토큰으로만 |
| 기존 장비 영향 | 기존 장비는 고정 IP라 DHCP와 무관. 임시 풀(.200~.209)은 관리 IP 규칙(.1~.78)과 안 겹침 |
| 증설 대기 장비가 배포 대상에 섞임 | `ztp: pending` 장비는 인벤토리 그룹 `ztp_b`에만 들어감. 합류 뒤 사이트 장비로 취급 |

## 5. 준비할 것

| 무엇 | 내용 |
|---|---|
| 장비 목록 | `mfo/inventory/devices.yml`에 새 장비 한 줄 (이름, 사이트, 역할, 관리 IP, `ztp: pending`) |
| 정책 | `underlay.devices.<이름>`에 링크·루프백 값 |
| 사이트 서버 | `tools/central_setup.py --ztp` → dnsmasq·방화벽·ZTP 서비스 |
| PNET | vEOS 노드 추가, Management1 → MGMT-B Cloud, 스파인 Eth1/6 연결. **설정 없이 부팅** (`zerotouch cancel` 하지 않음) |
| Zabbix 맵 | `topology.yml`에 새 장비와 링크를 미리 넣어 두면 합류 뒤 `register.py --apply` 한 번으로 맵에 나옴 |

자세한 설명은 `6_참고문서/ZTP_상세.md`에 있습니다.

# 관리 라우터 3대 설정 (MGMT-R-NOC / A / B)

관리망 전용 IOL L3 라우터입니다. 서비스망(패브릭·DCI)과는 연결하지 않습니다. 값은 `docs/관리망_구성도_초안.md`, `docs/세부설계_협의자료_IP배정표.md` 3-3-1과 같습니다.

## 결선 (관리망_토폴로지.svg 기준, PNET 결선 때 확정)

| 라우터 | e0/0 (존 LAN) | e0/1 | e0/2 |
|---|---|---|---|
| MGMT-R-NOC | Cloud MGMT-SW-NOC, 10.255.0.1/24 | 관리 링크 1 → MGMT-R-A e0/1, 10.255.255.1/30 | 관리 링크 2 → MGMT-R-B e0/1, 10.255.255.5/30 |
| MGMT-R-A | Cloud MGMT-SW-A, 10.255.1.1/24 | 관리 링크 1 → MGMT-R-NOC e0/1, 10.255.255.2/30 | 관리 링크 3 → MGMT-R-B e0/2, 10.255.255.9/30 |
| MGMT-R-B | Cloud MGMT-SW-B, 10.255.2.1/24 | 관리 링크 2 → MGMT-R-NOC e0/2, 10.255.255.6/30 | 관리 링크 3 → MGMT-R-A e0/2, 10.255.255.10/30 |

## 들어 있는 것

| 항목 | 내용 |
|---|---|
| OSPF | 프로세스 1, area 0, 라우터 ID = 존 LAN 주소. 관리 링크는 point-to-point, 존 LAN은 passive |
| NTP | MGMT-R-NOC = 기준(`ntp master 3`), 사이트 라우터는 10.255.0.1에 동기 → 자기 존 장비·서버에 시간 제공 |
| SNMP | v2c 읽기 전용, 허용 = 자기 존 서버(.10) + 중앙 서버(10.255.0.10), 트랩 = 자기 존 서버 (NOC는 중앙 서버) |
| syslog | 자기 존 서버 + 중앙 서버 |
| 접속 | `admin` 계정, SSH만, 관리 존(10.255.0.0/16)에서만 |
| 존 간 ACL (12/03) | 존 LAN(e0/0) 들어오는 방향 `ACL-ZONE-<존>`: 사이트 존은 **중앙 서버·자기 라우터로만** 나갈 수 있음, NOC 존은 중앙 서버만 다른 존으로. 존 안 통신(장비 ↔ 자기 사이트 서버)은 라우터를 안 거쳐 영향 없음. 확인: A 서버 → B 장비 443 · DCI-R1 22 막힘, 중앙 ↔ 전부 · 사이트 서버 → 중앙 그대로 |
| 포트 | 모든 포트 `duplex full` (IOL 기본 half-duplex가 Zabbix 경고를 만듦) |

## 넣는 방법

1. 공통 암호 `CHANGE_ME`, SNMP 커뮤니티 `CHANGE_ME_SNMP`가 이미 들어 있습니다 (11/29 결정).
2. PNET 콘솔에서 `configure terminal` 후 붙여 넣고 `end`, `write memory`. 자동 투입: `tools/push.py` (11/30 공유 세션 4 콘솔 = NOC 30010 · A 30011 · B 30012). **팀이 모여 쓰는 공유 세션에 넣을 것** — 개인 세션에 올리면 팀원에게 안 보인다.
3. 설정 파일 안의 설명(`!` 줄)은 영어로만 적었습니다 (콘솔에 한글을 붙여 넣으면 깨질 수 있음).

## 확인

```
show ip ospf neighbor          ! 이웃 2개씩 FULL
show ip route ospf             ! 다른 두 존 /24 와 관리 링크 /30
show ntp associations          ! 사이트 라우터: 10.255.0.1 에 동기 (*)
ping 10.255.2.1 source 10.255.1.1
```

## 우회 시험 (검증 시나리오: 관리 링크 하나 단절) — 결과: `results/1130_관리망_구축_우회시험.md`

1. MGMT-R-NOC `interface Ethernet0/1` → `shutdown` (관리 링크 1 단절)
2. MGMT-R-NOC에서 `show ip route 10.255.1.0` → 다음 홉이 MGMT-R-B (10.255.255.6)로 바뀌는지
3. 중앙 서버 → Site A 장비 ping·Zabbix 수집이 계속되는지
4. `no shutdown`으로 원복 → 경로가 다시 링크 1로 돌아오는지

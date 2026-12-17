# PNET 환경에서 겪은 문제와 해결

실장비가 아니라 PNETLab 가상 환경에서 만들었기 때문에 생긴 문제를 모았습니다.
같은 환경에서 다시 만드실 때 먼저 읽어 두시면 같은 곳에서 시간을 덜 쓰실 수 있습니다.

설계나 코드 자체의 문제는 [3_따라_만드는_법.md](3_따라_만드는_법.md) 12절 "막히는 곳"에 있습니다. 이 문서는 **가상 환경 때문에 생긴 것**만 다룹니다.

---

## 1. 우리 환경

| 항목 | 값 |
|---|---|
| 가상화 | ESXi 1대 위에 PNETLab VM 3대 + 관리 서버 VM 3대 |
| PNETLab | .150 (관리 라우터 · DCI 라우터 · Site B), .149 (Site A 1세대), .148 (Site A 2세대) |
| 장비 이미지 | Nexus 9000v 10.2(4) · 10.3(8) lite, Arista vEOS 4.29, IOL 라우터 · 스위치, ASAv, VPCS |
| PNET ↔ 밖 연결 | PNET의 Cloud N (= 리눅스 브리지 pnetN) = PNET VM의 N+1번째 네트워크 어댑터 = ESXi 포트 그룹 |
| 우리 Cloud 배정 | Cloud1 관리망 NOC · Cloud2 관리망 A · Cloud3 관리망 B · Cloud4 인터넷 · Cloud5·6 PNET 사이 DCI 링크 |

처음에는 PNET 1대였습니다. 장비가 늘면서 CPU · 메모리가 모자라 3대로 나눴습니다. 나눈 뒤에는 PNET 사이 링크(DCI)를 ESXi 포트 그룹으로 이었습니다.

---

## 2. PNET 자체 (세션 · Cloud · 웹)

| # | 증상 | 원인 | 해결 |
|---|---|---|---|
| 2-1 | 내가 띄운 노드가 팀원 화면에 안 보임 | 같은 랩 파일(.unl)이라도 사용자마다 **세션이 따로** 생기고, 노드 프로세스도 세션마다 따로 뜸 | 팀이 함께 들어와 있는 **공유 세션**에서 작업. 아래 3절 명령으로 확인 |
| 2-2 | 멀쩡하던 장비 핑이 갑자기 끊김 (Zabbix 빨간불) | 다른 계정이 같은 랩을 따로 열어, 같은 장비가 **같은 IP · 같은 MAC으로 한 번 더** 뜸. Cloud(pnetN)는 세션을 넘어 PNET 전체가 함께 쓰기 때문에 충돌 | 복제된 세션을 닫음. 팀에 "랩은 공유 세션으로만 열기"를 먼저 정해 둘 것 |
| 2-3 | `/opt/unetlab/tmp/<N>`의 N이 무슨 번호인지 헷갈림 | N은 **세션 ID**. POD 번호도, 웹 계정 번호도, 웹에 보이는 세션 순번도 아님 | DB `lab_sessions`로 확인 (3절) |
| 2-4 | 콘솔 포트(3000N)가 노드 번호와 다름 | 콘솔 포트는 세션 안 노드 순서로 정해짐 | `ps -eo args \| grep iol_wrapper`의 `-P` 값(QEMU 장비는 해당 프로세스의 telnet 포트)으로 확인 |
| 2-5 | 웹에서 세션 삭제(destroy)가 멈춤 | DB에 "실행 중"으로 남은 값과 실제 프로세스가 어긋나 노드 정지가 실패 | 노드를 먼저 하나씩 정지 → 프로세스가 남았는지 확인한 뒤 삭제 |
| 2-6 | 스크립트가 웹 API로 로그인하면 사람이 쓰던 웹 화면이 끊김 | 같은 계정으로 두 곳에서 로그인 | 자동화는 웹을 쓰지 않음. 결선은 `.unl` 파일을 직접 고치고(먼저 백업, 소유자 `www-data` 유지) 설정은 콘솔 telnet으로 넣음 |
| 2-7 | PNET을 새로 설치했더니 기존 계정으로 로그인이 안 됨 | 계정 표를 복사해도 접속 상태 값이 남아 있음 | 계정 행을 복사한 뒤 `offline=1`로. 스크립트로 로그인할 때는 캡차를 끔(`ctrl_captcha=0`) |
| 2-8 | PNET 위 스크립트에서 Ansible 모듈이 안 돎 | PNET 기본 Python이 3.6이라 최신 Ansible 모듈이 동작하지 않음 | PNET에서는 `script` 모듈이나 셸 스크립트만 씀. Ansible은 관리 서버 · 작업 PC에서 실행 |
| 2-9 | 장비가 많아지자 부팅이 실패하거나 멈춤 | PNET 1대에 CPU · 메모리가 모자람 | PNET을 나눔 (사이트별). N9Kv는 **RAM 8GB 아래로 줄이지 않음** (실제로 대당 5.8~7.4GB 씀) |
| 2-10 | 장비 로그 시각이 서로 다름 | PNET 호스트와 장비의 시계가 따로 놂 | PNET 호스트 3대도 중앙 서버(NTP)로 맞춤: `timesyncd`의 `NTP=`에 중앙 서버 주소 |

---

## 3. 자주 쓴 확인 명령 (PNET VM, root)

```bash
# 세션 목록과 누가 어느 세션에 들어와 있는지 (joined 가 비어 있지 않으면 공유 세션)
mysql -upnetlab -ppnetlab pnetlab_db -e 'select * from lab_sessions\G'
mysql -upnetlab -ppnetlab pnetlab_db -e 'select pod,username,lab_session from users;'

# 실행 중인 노드와 콘솔 포트
ps -eo args | grep -E 'iol_wrapper|qemu' | grep -v grep

# 장비 콘솔 접속
telnet <PNET 주소> 3000N

# Cloud 브리지와 MTU
ip -d link show pnet5
```

---

## 4. 링크 · MTU (ESXi 포트 그룹)

| # | 증상 | 원인 | 해결 |
|---|---|---|---|
| 4-1 | PNET 사이 DCI를 잇자마자 STP 로그가 폭주 | DCI용 포트 그룹 두 개를 **둘 다 VLAN ID 0**으로 만들어 표준 vSwitch에서 한 L2로 합쳐짐. 게다가 N9Kv는 모든 포트가 **같은 MAC**이고 포트 기본값이 L2(VLAN 1) | 포트 그룹마다 VLAN ID를 다르게 (우리는 101 · 102). 장비 포트는 연결하기 **전에** `no switchport`로 L3 |
| 4-2 | 같은 VM의 한 NIC로 나간 프레임이 다른 NIC로 되돌아옴 | 원인 확정 못 함 (vSwitch 보안 3종 허용과 관련 추정) | 양 끝을 L3 포트로 두면 루프가 생기지 않음 |
| 4-3 | EVPN 세션이 holdtimer로 계속 끊겼다 붙음 | PNET VM 안 `eth5 · eth6 · pnet5 · pnet6`이 MTU 1500. 작은 패킷은 지나가서 Up은 되지만 큰 BGP 업데이트가 버려짐 | ESXi vSwitch · 포트 그룹 9000, **PNET VM 안 NIC와 브리지도 9000**. `/etc/network/interfaces`에 `post-up ip link set <이름> mtu 9000`을 넣어 재부팅해도 유지 |
| 4-4 | 사이트 간 VXLAN이 큰 패킷만 안 됨 | 위와 같은 MTU 문제 (VXLAN 헤더 50바이트) | 경로 전 구간 9000. 확인은 `ping … df-bit packet-size 8972` |
| 4-5 | IOL 스위치를 Cloud에 붙였더니 포트가 막힘 | 강의실 망 스위치의 BPDU가 들어와 IOL 포트가 차단됨 | IOL 쪽 `spanning-tree bpdufilter enable` + `no cdp enable`. 우리는 결국 관리 스위치를 IOL로 만들지 않고 **ESXi 포트 그룹 + Cloud**로 대신함 |
| 4-6 | Cloud 번호와 ESXi 어댑터가 하나씩 어긋남 | Cloud0이 첫 번째 어댑터(PNET 자체 관리)라서 | Cloud N = pnetN = 어댑터 N+1 로 표를 먼저 만들어 두고 결선 |

ESXi 포트 그룹은 **무차별 모드 · MAC 주소 변경 · 위조 전송 3가지를 모두 허용**해야 PNET 안 장비의 프레임이 지나갑니다.

---

## 5. 가상 장비 이미지

### Nexus 9000v (N9Kv)

| # | 증상 | 원인 | 해결 |
|---|---|---|---|
| 5-1 | SSH가 인사말 없이 바로 끊김 → 자동화(Day-1) 접속 실패 | RSA 키 없이 부팅됨 | Day-0에 `ssh key rsa 2048 force` |
| 5-2 | 재부팅했더니 `loader>`에서 멈춤 | boot 변수가 비어 있음 | `dir bootflash: \| include nxos`로 파일 이름 확인 → `boot nxos bootflash:<파일>` + 저장. Zabbix에 **"부팅 실패 위험"** 항목을 두어 미리 잡음 |
| 5-3 | 처음 부팅 때 `Error 9` 후 loader | 가상 이미지 첫 부팅 문제 | loader에서 손으로 `boot <파일>` 한 번 |
| 5-4 | 밤사이 장비가 재시작했는데 Ethernet 포트가 **아예 없음** (`Invalid range`) | 메모리 91% 뒤 포트 모듈 서비스가 heartbeat 실패로 다시 시작되며 포트 64개가 만들어지지 않음 | **저장하지 말고** `reload`. 이 상태에서 저장하면 저장본의 포트 설정까지 지워짐. 팀에 "저장 금지"를 먼저 알림 |
| 5-5 | 10분마다 OSPF 이웃 끊김 메일 | 메모리가 모자라 OSPF hello를 가끔 놓침 | Zabbix 트리거를 "최근 3개 값이 모두 기준 아래"일 때만 울리게 |
| 5-6 | 트래픽 그래프에 수 Tbps가 찍힘 | N9Kv가 64비트 카운터를 2³²배로 보냄 | 공식 템플릿을 복사해 Ethernet · 포트 채널만 2³²로 나누는 보정 템플릿 (`5_코드/mgmt/zabbix/`의 `nexus_template.py`). 실장비면 공식 템플릿 그대로 |
| 5-7 | `suppress-arp`가 거부됨 | 9000v는 TCAM 영역을 먼저 나눠야 함 | `hardware access-list tcam region racl 512` + `arp-ether 256 double-wide` → 저장 → 재부팅 (순서대로 한 대씩) |
| 5-8 | `unknown-peer-forwarding enable`이 `Invalid command` | 10.2(4) 9000v에 없는 명령 (`show running-config all`에만 보임) | 쓰지 않음. 사이트 간 문제는 아래 "PNET 문제처럼 보였지만 아닌 것" 참고 |
| 5-9 | BFD가 안 올라옴 | PNET 가상 이미지(IOL · N9Kv · vEOS)에서 동작 안 함 | 팀 공통으로 BFD를 쓰지 않고 기본 타이머 |

### IOL (관리 라우터 · 스위치)

| # | 증상 | 원인 | 해결 |
|---|---|---|---|
| 5-10 | 재부팅마다 half-duplex 경고 12건 | IOL이 `duplex full`을 startup-config에 남기지 않음 | 재부팅 뒤 `5_코드/mgmt/routers/tools/duplex.py`로 다시 넣음 |
| 5-11 | NTP가 동기화되지 않음 | `ntp master`를 예비로 두면 IOL이 자기 시계와 번갈아 고름 | `ntp master` 빼고 `ntp server <중앙> prefer`만 |
| 5-12 | IOL L3 이미지가 PNET에 넣은 startup-config를 무시하고 초기 마법사에서 멈춤 | 이미지 버전 특성 (IOL L2는 적용됨) | 콘솔 telnet으로 첫 설정을 넣음 (`5_코드/mgmt/routers/tools/push.py`) |
| 5-13 | IOL L2 스위치에서 `ip default-gateway`가 안 먹음 | IOL L2는 `ip routing`이 켜진 채 올라옴 | 기본 경로(`ip route 0.0.0.0 0.0.0.0 …`)로 넣거나 `no ip routing` |

### 그 밖의 이미지

| # | 증상 | 원인 | 해결 |
|---|---|---|---|
| 5-14 | ASAv를 지나는 핑이 갑자기 막힘 | 평가판 라이선스의 **연결 한도 100**을 Zabbix 프록시의 SNMP 연결(약 108개)이 다 씀 | `clear conn all protocol udp address <프록시 주소>` (`all`이 없으면 장비 자신으로 온 연결은 안 지워짐). 실장비 라이선스면 생기지 않음 |
| 5-15 | VPCS 콘솔에 들어가지지 않음 | VPCS 콘솔은 한 번에 한 명만 | 다른 사람에게 확인한 뒤 묵은 연결을 끊음 (`ss -K`) |

---

## 6. PNET 문제처럼 보였지만 아닌 것

| 증상 | 처음 의심 | 실제 원인 |
|---|---|---|
| BGP · EVPN · Multi-Site가 다 Up인데 사이트 간 호스트 통신이 안 됨 | PNET 브리지가 VXLAN을 버림 | 캡처해 보니 VXLAN은 상대 BGW까지 도착했음. 9000v BGW가 PIP로 보내는데 상대는 VIP만 알고 있어 버림. 자세한 과정은 [6_참고문서/사이트간_데이터평면_트러블슈팅.md](6_참고문서/사이트간_데이터평면_트러블슈팅.md) |
| BGW에서 "정책에 없는" L2 VNI를 지웠더니 사이트 간 통신이 끊김 | 링크 문제 | 9000v BGW는 패브릭 쪽으로도 PIP를 출발지로 씀. 리프가 그 PIP를 아는 건 BGW의 L2 VNI 덕분이라, BGW에 L2 VNI가 하나는 있어야 함 |

PNET 브리지를 의심할 때는 먼저 **PNET VM 안에서 해당 브리지를 `tcpdump`** 해 보시길 권합니다. 패킷이 브리지에 보이면 PNET은 제 할 일을 한 것입니다.

---

## 7. PNET 밖이지만 실습 환경 때문에 생긴 것

| 증상 | 원인 | 해결 |
|---|---|---|
| 아침에 Zabbix가 "Database error"로 약 2시간 멈춤 | Ubuntu 자동 업데이트(libc6) 뒤 서비스 일괄 재시작 중 MySQL과 Zabbix 서버가 서로 기다림 | 관리 서버 3대 자동 업데이트 타이머 끔, `needrestart` 자동 재시작 끔. 업데이트는 손으로 |
| 강의실 PC에서 관리 서버로 접속하면 답이 안 옴 | 접속이 강의실 NAT 주소로 들어오는데, 서버 기본 경로는 인터넷 NIC | 강의실 NAT 주소만 강의실 게이트웨이로 보내는 정적 경로 |
| ping으로 서버가 살았는지 확인이 안 됨 | 강의실 망에서 ICMP가 막혀 있음 | `nc -z <주소> 22`처럼 TCP로 확인 |
| 새 VM이 주소를 못 받음 | 강의실 DHCP가 주소를 주지 않음 | 콘솔에서 고정 주소를 직접 입력 |

---

## 8. 처음 만들 때 미리 해 둘 것

- [ ] 팀이 쓸 **공유 세션 하나**를 정하고, 다른 계정은 같은 랩을 따로 열지 않기
- [ ] Cloud 번호 ↔ ESXi 어댑터 ↔ 용도 표를 먼저 만들기
- [ ] PNET 사이 링크 포트 그룹은 **VLAN ID를 서로 다르게**, 보안 3종 허용, MTU 9000
- [ ] PNET VM 안 NIC · 브리지도 MTU 9000, 재부팅 뒤에도 남게
- [ ] N9Kv Day-0에 `ssh key rsa 2048 force`와 `boot nxos …` 넣고 저장
- [ ] N9Kv RAM 8GB 유지, PNET 1대에 너무 많이 올리지 않기
- [ ] IOL 재부팅 뒤 `duplex full` 다시 넣기
- [ ] 관리 서버 자동 업데이트 끄기
- [ ] BFD는 계획에서 빼기

[← README](../README.md)

# 패브릭 (PNETLab)

노드와 별개로, PNETLab 에 스파인·리프 EVPN/VXLAN 패브릭을 한 번에 짓습니다.
의도 파일(또는 포털 폼) 하나 → 랩 만들기 → 콘솔로 Day-0 → 언더레이 → 오버레이 → 테넌트 → 호스트 ping 까지 이어서 하고, 단계마다 확인하고 넘어갑니다.

```
fabric.yml (스파인 이미지·수, 리프 이미지·수, 테넌트)
   │  labkit fabric plan      주소·AS·링크·호스트 계산, 장비별 설정 미리보기
   ▼  labkit fabric up
PNET API   랩 → 노드(템플릿 기본값) → p2p 링크 → 켜기
콘솔       첫 부팅 질문 처리 (NX-OS POAP·암호, vEOS ZTP) → 이름·관리자·기능 → 저장
언더레이   /31 링크 + eBGP (스파인 같은 AS, 리프마다 AS)   → BGP 이웃 · VTEP 끼리 ping
오버레이   루프백 사이 eBGP EVPN, 리프 NVE/Vxlan1         → EVPN 이웃
테넌트     VRF · L3 VNI · VLAN→VNI · 애니캐스트 게이트웨이   → 원격 VTEP
호스트     VPCS 에 IP → 게이트웨이 · 같은 VLAN(L2) · 다른 VLAN(L3) ping
```

혼합(NX-OS 스파인 + vEOS 리프)과 시스코 단일 모두 같은 의도 파일에서 나옵니다. 둘이 섞여도 붙도록 맞춘 것:

| 맞춘 것 | 내용 |
|---|---|
| 루트 타깃 | 자동(auto) 대신 `rt_asn:VNI` 로 고정. 리프마다 AS 가 달라도, 벤더가 달라도 같은 값 |
| 스파인 | NX-OS 는 `retain route-target all` + next-hop 그대로 route-map, vEOS 스파인은 `next-hop-unchanged` |
| 게이트웨이 | 두 벤더 모두 같은 애니캐스트 MAC (`0000.2222.3333`) |
| BUM | 인그레스 복제 (멀티캐스트 언더레이 없음) |
| ARP | NX-OS 리프는 `suppress-arp` (Day-0 에 TCAM 을 잡고 한 번 재부팅). vEOS 리프는 기본 동작으로 됨 |
| L3 | 대칭 IRB, 테넌트마다 L3 VNI |

## 호환 이미지 (지금 PNET 에 있는 이미지 기준)

`labkit fabric images` 나 포털 패브릭 화면이 PNET 에 실제로 있는 이미지와 이 표를 맞춰 보여 줍니다.

| 이미지 | 스파인 | 리프 | 비고 |
|---|---|---|---|
| nxosv9k-10.3.8-lite | ✓ 검증됨 | ✓ 검증됨 | 노드당 8 GB. 리프는 Day-0 에 TCAM 을 잡고 한 번 재부팅 (suppress-arp) |
| nxosv9k-10.2.4 | ✓ 검증됨 | ✓ 검증됨 | 노드당 8 GB (6 GB 로는 부팅이 안 넘어감). 스파인 1 · 리프 1 로 Day-0(19분) → 테넌트 → 호스트 ping → 테넌트 변경 적용까지 확인. 리프끼리 VXLAN 은 리프 2대가 필요해 아직 안 봄 |
| veos-4.29.2F | ✓ 검증됨 | ✓ 검증됨 | 첫 부팅에 ZTP 취소 · multi-agent 전환으로 재부팅 두 번. 스파인은 vEOS 만으로 된 패브릭 dc2 에서 확인 |
| veos-4.25.7M | △ 미검증 | ✓ 검증됨 | 4.29.2F 리프를 이미지 교체로 바꿔서 확인. 4.29 처럼 multi-agent 재부팅이 필요 |

미검증 이미지도 고를 수는 있습니다. 단계마다 확인이 있어서 안 맞으면 그 단계에서 멈추고 장비 출력을 남깁니다.

## 쓰는 법

```bash
export LABKIT_PNET_PASS=...  LABKIT_FABRIC_PASS=...   # 장비 암호: 8자 이상, 대문자·소문자·숫자 (NX-OSv 규칙)
labkit fabric images -f fabric.yml
labkit fabric plan   -f fabric.yml --out plan/        # 장비별 설정 파일 (암호 가림)
labkit fabric up     -f fabric.yml --replace
labkit fabric verify -f fabric.yml
labkit fabric stage  -f fabric.yml tenant --only leaf-2   # 한 단계만 다시
labkit fabric stage  -f fabric.yml day0 --only spine-2 --wipe   # 노드 초기화 후 다시
labkit fabric down   -f fabric.yml -y
```

포털에서는 **패브릭** 메뉴: PNET 연결 → 호환 이미지 표 → 새 패브릭(이미지·수·테넌트) → 계획 → 만들기. 진행은 작업 로그로 봅니다.
PNET 계정마다 열린 랩이 하나라서, 컨트롤러 전용 PNET 계정을 두는 것을 권장합니다.

| 패브릭 화면 | 새 패브릭 | 계획 (설정 탭) | 만들기 작업 로그 |
|---|---|---|---|
| ![패브릭](media/guide/36-fabric-dash.png) | ![새 패브릭](media/guide/32-fabric-new.png) | ![계획](media/guide/33-fabric-config.png) | ![작업 로그](media/guide/35-job-log.png) |

## 결과 (PNETLab 4.2.8, 12/26 실측)

| 구성 | 결과 |
|---|---|
| 혼합: 스파인 2 × nxosv9k-10.3.8-lite, 리프 2 × veos-4.29.2F, 호스트 4 | 언더레이 eBGP 2/2 · VTEP ping, EVPN 2/2, 원격 VTEP 1/1, h1→h3 (L2) 3/3, h1→h4 (L3) 3/3 |
| 시스코 단일: 스파인 2 + 리프 2 × nxosv9k-10.3.8-lite, 호스트 4 | 언더레이 eBGP 2/2 · VTEP ping, EVPN 2/2, 원격 VTEP 1/1, 게이트웨이 4/4, h1→h3 (L2) 3/3, h1→h4 (L3) 3/3 |
| 포털에서 (컨트롤러 VM): 스파인 1 × NX-OSv, 리프 2 × vEOS, 호스트 4 | 폼 저장 → 만들기 → 작업 로그로 끝까지: EVPN 2/2·1/1, 원격 VTEP, 게이트웨이 4/4, L2 3/3, L3 3/3. **1246초** (vEOS Day-0 12분, NX-OSv 18분). 지우기도 포털에서 |
| 걸린 시간 | Day-0 가 대부분: NX-OSv 첫 부팅 11~22분 (4대 동시, PNET 이 붐빌수록 김), NX-OS 리프는 TCAM 재부팅 12~14분이 더해짐. 그 뒤 언더레이~호스트 3~4분 |

| 증상 | 원인 | 고침 |
|---|---|---|
| 노드가 한참 지나도 부팅 안 끝남 | API 로 노드를 넣을 때 템플릿 기본값을 안 주면 qemu 2.4.0 + CPU 제한으로 뜸 | 템플릿 기본값을 먼저 읽어 합친 뒤 추가 |
| NX-OS 가 관리자 암호를 거부 | POAP 중단 뒤 같은 질문이 syslog 로 다시 찍힘 → "yes" 를 또 보내서 강한 암호 검사가 켜짐 | 질문마다 한 번만 답하고, `%` 가 든 syslog 줄은 질문으로 보지 않음. 장비 암호는 대문자·소문자·숫자 필수로 |
| vEOS BGP 가 EVPN 을 안 받음 | 4.29 기본 라우팅 모델이 ribd | Day-0 에 multi-agent 를 넣고, 실제 동작 모델을 읽어 다르면 재부팅 |
| Python 3.13 에서 telnetlib 없음 | 표준 라이브러리에서 빠짐 | 콘솔용 최소 telnet 을 직접 (IAC 처리만) |
| NX-OSv 가 첫 부팅 중 스스로 리셋 → `loader >` | PNET CPU 가 거의 차서 서비스가 제때 안 올라옴 → NX-OS 가 시스템 재시작. 부트 변수 저장 전이라 loader 로 | loader 를 보면 bootflash 의 nxos 이미지로 부팅. 그래도 안 되면(bootflash 꼬임) 노드를 한 번 초기화하고 다시. NX-OSv 는 30초 간격으로 켬 |
| NX-OSv 가 POAP 앞에서 `Skip POAP? (yes/no)[n]` 를 몇 초마다 반복 | 시스템이 늦게 올라올 때만 나오는 질문 (부하) | 질문 목록에 넣음: yes 로 건너뛰고 관리자 설정으로 |
| 시스코 단일에서 같은 VLAN 만 리프를 못 넘음 (다른 VLAN 은 됨) | MAC·IMET 경로는 정상. h3→h1 은 되는데 h1→h3 는 안 됨: 원격 리프에서 온 **ARP 응답**을 NX-OSv 리프가 호스트로 넘기지 않음 | NX-OS 리프에 `suppress-arp` (리프가 EVPN 의 MAC·IP 로 직접 답함). TCAM `racl 512` + `arp-ether 256 double-wide` 를 Day-0 에 넣고 재부팅, 실제 잡혔는지 읽어서 확인 |
| 부팅이 `bash-4.4#` 리눅스 셸로 떨어지고, 그걸 NX-OS 프롬프트로 알고 설정을 넣음 | 부하로 'System is coming up' 이 안 끝남. 프롬프트 규칙이 `bash-4.4#` 도 받아들였음 | bash 셸은 부팅 실패로 보고 초기화 재시도. `command not found` 도 설정 오류로 |
| `boot nxos` 줄에서 시간 초과 | 이미지 검사가 부하 때 2분 넘음 | 그 줄만 15분까지 기다림 |
| TCAM 재부팅을 건너뜀 | `show hardware access-list tcam region` 은 재부팅 전에도 설정값을 보여 줌 | Day-0 를 넣기 **전에** 읽어서 0 이면 넣은 뒤 재부팅 |
| 작업 중 PNET API 가 "인증 안 됨" | PNET 은 같은 계정이 다른 곳에서 로그인하면 앞 세션을 끊음 | 끊기면 한 번 다시 로그인하고 열어 둔 랩에 다시 합류한 뒤 같은 요청 |
| 템플릿 오류인데 노드를 초기화함 | 첫 부팅 실패와 설정 거부를 같은 예외로 봄 | 설정 거부는 `ConfigError` 로 나눠 바로 실패 (초기화는 부팅·저장 문제일 때만) |
| 4대 동시 첫 부팅이 25분 넘음 | 위와 같은 부하 | NX-OS 첫 부팅 대기 1500 → 2700초 |
| ESXi 가 꺼져 있으면 패브릭 저장이 실패 (1.1.4) | 관리 주소를 고를 때 ESXi 노드 목록을 꼭 읽음 | 못 읽으면 풀 + ARP 확인만으로 고르고 경고를 돌려줌. PNET 만 쓰는 경우도 됨 (1.1.5) |
| 새 패브릭을 저장한 뒤 짓는 단추를 찾기 어려움 (1.1.4) | 짓기가 설정 탭 위험 구역의 "다시 만들기" 뿐 | 저장하면 설정 탭(계획)으로 가고, 계획 위에 **PNET 에 짓기** (1.1.5) |
| PNET 연결이 "로그인 실패" | 새로 설치한 PNETLab 은 로그인 캡차가 켜져 있어 API 로그인이 막힘 | PNET DB `control` 표에 `ctrl_captcha = 0` |

자원 기준 (실측): NX-OSv 9000 한 대가 부팅 뒤 쉬는 중에도 코어 1.5~1.9개, 메모리 7~7.5 GB 를 씁니다. vEOS 는 0.6~1.1개, 2 GB.
스파인 2 + 리프 2 를 NX-OSv 로 하면 코어 7개 남짓이 늘 필요하니, PNET 에 그만큼 여유가 있는지 먼저 보세요.

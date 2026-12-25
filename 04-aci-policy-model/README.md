# ACI식 정책 모델을 EVPN 패브릭 위에 (lab8)

파이널 프로젝트가 끝나고 혼자 이어서 해 본 실습입니다. 팀이 만든 VXLAN EVPN 패브릭과 제가 만든 정책 자동화 도구 MFO([01 폴더](../01-dc-mgmt-automation/))를 바탕으로, Cisco ACI의 정책 모델을 그 위에 얹을 수 있는지 시험했습니다.

ACI는 "누가 누구와 어떤 포트로 통신해도 되는가"를 EPG와 계약(Contract)으로 적어 두면 장비 설정이 거기서 만들어지는 구조입니다. 우리 패브릭은 VLAN과 VRF 단위로 정책을 적어 왔기 때문에, 같은 생각을 표준 EVPN 위에서도 쓸 수 있을지 궁금했습니다.

그래서 정책 파일(`policy/aci.yml`) 하나를 쓰고, 거기서 리프 ACL, 호스트 방화벽, 쿠버네티스 네트워크 정책, XDP 프로그램, APIC 객체를 만들어 실제로 막히는지 하나씩 재 봤습니다. 마지막에는 Cisco가 제공하는 ACI 시뮬레이터(DevNet Sandbox)에 같은 정책을 올려, 진짜 APIC가 만든 리프 규칙과 제 계산이 맞는지도 확인했습니다.

| 항목 | 내용 |
|---|---|
| 기간 | 2026-12-23 ~ 12-25 |
| 바탕 | lab5 MFO의 테넌트, VRF, 네트워크 정의 (읽기만 하고 고치지 않음) |
| 시험한 곳 | 강의실 PNET 가상 패브릭, 관리 서버 안의 리눅스 미니 패브릭(FRR, netns), kind와 Cilium 클러스터, containerlab의 SR Linux, Cisco DevNet ACI Simulator 6.1 |
| 단위 시험 | 41개, 장비 없이 돌아갑니다 (`python -m unittest discover -s tests`) |

```
policy/aci.yml  (EPG, 계약, 외부 EPG, 서비스 그래프)
      │   + lab5 tenants.yml, devices.yml (어느 리프에 어떤 네트워크가 있는지)
      ▼
lib/compile.py  계약을 리프 기준 규칙으로 바꿈 (무상태, 기본 차단)
      │
      ├─ 리프 SVI ACL (EOS, NX-OS)        ├─ 보더 리프 L3Out ACL
      ├─ PBR (서비스 그래프)               ├─ 호스트 방화벽 (iptables, nftables)
      ├─ CiliumNetworkPolicy              ├─ XDP C 프로그램
      ├─ SONiC config_db ACL              ├─ APIC REST 객체
      ├─ SR Linux IRB ACL                 └─ 감시 대시보드, 경보 규칙
      │
      └─ 바꾸기 전 영향 분석, Batfish 검증, 상태 점수, 자동 복구
```

## 먼저 부딪힌 문제: 가상 장비는 ACL을 집행하지 않는다

처음에는 강의실 가상 장비(Nexus 9000v, Arista vEOS)에 ACL을 넣고 막히는지 보려 했습니다. 그런데 직접 해 보니 대부분 집행을 하지 않았습니다.

| 장비 | 기능 | 실제로 본 것 |
|---|---|---|
| vEOS-lab 4.29 | SVI ACL | 명령 자체를 거부 (`not supported on this hardware platform`) |
| Nexus 9000v 10.3 | SVI ACL | 명령은 받지만 카운터 0, 패킷은 그냥 통과 |
| vEOS-lab 4.29 | PBR | "적용됨"으로 나오지만 패킷은 안 돌아감 |
| SONiC VS | ACL | ASIC_DB까지는 들어가는데 데이터 평면에서는 안 막음 |
| SR Linux 26.7 (컨테이너) | IRB ACL | 실제로 막고, 항목별 카운터도 올라감 |

그래서 Cisco와 Arista 설정은 실장비용으로 만들어 두기만 하고, 집행은 호스트 방화벽, 리눅스 미니 패브릭, eBPF로 보였습니다. 스위치 OS 안에서 막히는 건 SR Linux에서만 확인했습니다.

## 진짜 APIC에 올려 보기 (12/25)

Cisco DevNet의 ACI Simulator(항상 켜져 있는 공용 Sandbox)에 같은 정책을 올렸습니다. 다른 사람도 같이 쓰는 환경이라 객체 이름에 모두 `LAB8` 을 붙였고, 시험이 끝날 때마다 지웠습니다.

[![APIC 배포 시연 영상](../docs/media/thumbs/aci-A1-apic-deploy-zoning-rules.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/aci-A1-apic-deploy-zoning-rules.mp4)

영상(3분 41초)에서는 정책을 올리고, APIC 화면에서 테넌트와 계약을 확인하고, 리프 규칙 표를 읽은 뒤 모두 지우는 과정을 볼 수 있습니다.

| APIC에 생긴 테넌트 3개 | AP-TN-3TIER 토폴로지 (EPG 3개, 계약 2개) |
|:-:|:-:|
| ![테넌트 목록](media/apic-tenants.jpg) | ![토폴로지](media/apic-topology.jpg) |

**보낸 정책이 그대로 들어갔는지.** 객체 99개를 보내고 다시 읽어 비교했더니 정책과 같았습니다. EPG를 시뮬레이터 리프 101, 102에 배치하자 APIC가 계약 6개를 리프 규칙(zoning rule)으로 내려보냈고, 제 컴파일러가 계산한 규칙과 하나씩 맞춰 봤을 때 모두 일치했습니다. APIC도 제 쪽과 똑같이 정방향 규칙 하나와 출발 포트를 본 역방향 규칙 하나를 만들었습니다 ([out/apic_rules.md](out/apic_rules.md)).

![리프 규칙 표](media/apic-zoning-rules.jpg)

**바꾸기 전 예측이 맞는지.** 정책 변경안을 장비 없이 분석한 결과(새로 열림 2건, 닫힘 1건)를 APIC에 실제로 반영해 리프 규칙이 어떻게 바뀌는지 봤습니다. 반영에는 약 42초가 걸렸고, 예측에 없던 변화는 없었습니다. 다만 처음 돌렸을 때 한 건이 예상과 달랐습니다. db에서 web으로 가는 icmp를 "새로 열림"으로 예측했는데, 리프에는 이미 그 규칙이 있었습니다. 기존 계약(web에서 db로 가는 icmp)의 역방향 규칙이 똑같은 모양이었기 때문입니다. icmp 필터 하나로 계약을 만들면 역방향 규칙도 icmp 전체가 되어, 반대쪽에서 거는 ping까지 열려 버립니다.

제 리프 ACL과 호스트 방화벽은 소비 쪽에서 제공 쪽으로는 요청(echo)만, 반대로는 응답(echo-reply)만 열어 둡니다. APIC에서도 같게 하려고 icmp만 따로 주제(subject)를 두고 방향을 나눴습니다(vzInTerm은 echo, vzOutTerm은 echo-rep). 다시 돌리자 예측 3건이 모두 리프 규칙의 실제 변화로 나타났습니다 ([out/apic_impact.md](out/apic_impact.md)).

**누가 GUI로 몰래 바꾸면 찾을 수 있는지.** 다른 로그인 세션에서 세 가지를 바꿔 봤습니다. 필터에 tcp/22 추가, 계약에서 mysql 필터 빼기, 8080 포트를 8080~9000으로 넓히기입니다. 처음엔 2초마다 다시 읽어서 비교했는데 찾는 데 9초 정도 걸렸습니다. 테넌트 세 개를 다시 읽는 데만 5초가 걸렸기 때문입니다. APIC 웹소켓 구독으로 바꾸니 변경 알림이 바로 왔고(REST 한 번 왕복과 비슷한 1.6초), 찾기까지 3.6초 정도로 줄었습니다. 세 건 모두 정책대로 되돌렸습니다 ([out/apic_drift_ws.md](out/apic_drift_ws.md)).

| 바꾼 것 | 2초마다 확인 | 웹소켓 알림 |
|---|---|---|
| 필터에 tcp/22 추가 | 9.4초 | 3.5초 |
| 계약에서 mysql 필터 빼기 | 9.6초 | 3.6초 |
| 포트를 8080~9000으로 넓힘 | 9.1초 | 3.6초 |

[![드리프트 시연 영상](../docs/media/thumbs/aci-A2-apic-drift-websocket.jpg)](https://github.com/jisung651-ops/dc-netops-portfolio/releases/download/demo-v1/aci-A2-apic-drift-websocket.mp4)

영상(1분 40초)은 위에 APIC 화면, 아래에 감시 도구 출력을 함께 찍었습니다. APIC 화면이 실시간으로 바뀌는 동안 도구가 알림을 받고, 찾고, 되돌리는 순서가 보입니다. 화면에서 보이도록 찾은 뒤 4초씩 멈추게 했고, 이 시간은 측정에 넣지 않았습니다.

되돌릴 때 하나 배운 점은, APIC에 정책을 다시 POST하는 것만으로는 몰래 추가된 객체가 지워지지 않는다는 것입니다. POST는 합치는 동작이라, 기준에 없는 객체는 따로 DELETE해야 했습니다. 원래 쓰던 확인 기능(`apic_push.py --verify`)은 이름만 비교해서 포트를 바꾼 건 잡지 못했습니다.

### 샌드박스가 끝나기 전에 더 해 본 것 (12/25 밤)

**이미 운영 중인 테넌트를 정책 파일로 가져오기.** 시뮬레이터에 원래 있던 테넌트 두 개(Heroes, SnV)를 읽어서 제 정책 파일 형식으로 바꾸고, 그 파일을 `LAB8-IMP-` 이름으로 다시 올려 비교했습니다. 남의 테넌트라 원본은 읽기만 했습니다. 다시 읽은 복사본의 허용 쌍이 원본과 같았고, 복사본의 리프 규칙 22줄도 제가 계산한 것과 정확히 같았습니다 ([out/apic_import.md](out/apic_import.md)).

옮기면서 두 가지를 배웠습니다. 하나는 계약 범위(scope)입니다. SnV의 database 계약은 범위가 application-profile이라 같은 AP 안의 Web과 Database끼리만 통하고, 그래서 4쌍만 열립니다. 이걸 무시하고 VRF 전체로 펼치면 16쌍이 열립니다. 다른 하나는 모델이 다르다는 점입니다. 이 테넌트들은 서브넷(BD) 하나에 EPG를 여러 개 두는데(Heroes 3개, SnV 8개), 제 모델은 서브넷 하나가 EPG 하나라서 정책 검사에서 오류로 걸렸습니다. ACI는 포트와 VLAN으로 EPG를 가르지만, 제 리프 ACL은 IP 대역으로 가르기 때문에 같은 서브넷 안의 EPG는 나눌 수 없습니다.

**같은 정책을 Ansible로 올리면 결과가 같은지.** 정책을 cisco.aci 컬렉션 모듈 호출 95개로 풀어서 올리고, REST로 한 번에 올린 것과 APIC에 남은 객체를 속성까지 비교했습니다. 객체 175개가 같았고, 한 번 더 돌리면 바뀐 것이 0건이었습니다. 차이는 두 가지였습니다. 외부 EPG 모듈이 QoS 우선순위를 알아서 level3으로 넣었고, L3Out 모듈은 L3 도메인을 꼭 요구해서 그 부분만 REST 호출 모듈로 바꿨습니다. 시간은 REST 1.6초, Ansible 678초였습니다. 모듈을 부를 때마다 로그인하기 때문입니다 ([out/apic_ansible.md](out/apic_ansible.md)).

**서비스 그래프(PBR)를 진짜 APIC에서.** 정책 파일의 "web에서 app으로 가는 8080은 방화벽을 거친다"를 APIC 서비스 그래프로 올렸습니다. 방화벽 장치, 그래프 템플릿, 장치 선택 정책을 만들어 계약에 붙이자, 리프 두 대 모두에 방향마다 하나씩 redirect 규칙이 생겼습니다. 제 컴파일러가 기대한 모양과 같습니다. 시뮬레이터에는 실제 데이터 평면이 없어서 방화벽 목적지는 비활성으로 나오고 폴트도 몇 개 남지만, 정책을 해석한 결과인 리프 규칙은 확인할 수 있었습니다 ([out/apic_pbr.md](out/apic_pbr.md)).

## 실제로 막는 스위치 OS로 다시 (SR Linux, 12/24)

가상 Cisco, Arista로는 스위치 안 집행을 보일 수 없어서, Nokia SR Linux 컨테이너로 EVPN 패브릭을 띄웠습니다(스파인 1대, 리프 3대, 대칭 IRB).

- ACL 없이 9개 흐름이 모두 통하는 걸 먼저 확인하고, 계약에서 만든 IRB ACL을 넣었더니 9개 모두 정책대로 막히거나 통했습니다. 항목별 카운터도 흐름과 맞았습니다.
- gNMI로 Prometheus, Grafana에 지표를 모았습니다. 장비 지표만으로는 어느 항목이 "차단"인지 알 수 없어서, 대시보드와 경보 식도 정책 파일에서 만들었습니다. 계약 밖 시도는 2~6초, ACL이 지워진 건 6초 만에 잡혔습니다. 예전 방식(8-9)은 56초였습니다.
- 3초마다 흐름 9개를 확인하면서 10분마다 무작위로 장애를 내는 내구 시험을 돌렸습니다. 업링크를 20초 끊었는데 통신은 70초나 끊기는 문제가 나왔고, 원인은 BGP 재연결 대기 시간이었습니다. 재연결과 광고 간격을 1초로 줄여 30초로 줄였습니다. 이 시험은 2027년 1월 초까지 계속 돌리고 있습니다.
- 언더레이 MTU가 기본 1500이라 VXLAN을 넘으면 1450바이트보다 큰 패킷이 버려지고 있었습니다. 연결만 보는 시험에서는 안 보이다가 iperf3로 처음 드러났고, 9000으로 올린 뒤 시험에 1500바이트 DF 검사를 넣었습니다.
- EVPN 멀티호밍(ESI all-active, LACP)에서는 업링크 추적을 켜서 업링크 장애 때 끊김을 33초에서 0으로 줄였습니다. 호스트 ARP를 가진 리프 쪽 링크가 끊길 때만 7~30초 끊겼는데, 짝 리프가 받은 ARP를 다시 광고하지 않아서였습니다. 호스트가 두 링크로 주기적으로 GARP를 보내게 해서 0으로 만들었습니다.
- SR Linux 리프와 FRR 리프를 한 EVPN에 섞어도 같은 정책이 7개 흐름 모두 맞았습니다. 그 과정에서 FRR의 자동 RT가 다른 AS 번호로 만들어지는 것, 조용한 호스트를 FRR이 광고하지 않는 것을 발견해 고쳤습니다.
- 파이널 패브릭 Site B의 Arista 5대에서도 gNMI로 인터페이스 47개, BGP 14개를 읽기 전용으로 모으고, 정책에서 만든 경보 6종을 Zabbix 트리거로 연결했습니다.

## 그 밖에 해 본 것

| 단계 | 한 것 | 결과 |
|---|---|---|
| 8-1 | 계약으로 리프 ACL과 호스트 분산 방화벽 만들기 | 호스트 방화벽에서 10개 흐름 모두 정책과 일치 |
| 8-2, 8-19 | 바꾸기 전 영향 분석, Batfish 차등 분석과 비교 | 예측과 일치. 첫 실행에서 제 ACL 생성기 버그(자기 서브넷을 안 막음)를 Batfish가 찾아 줌 |
| 8-7 | Batfish로 생성한 설정 전체 검사, GitHub Actions | 계약 31항목 위반 0 |
| 8-4, 8-12, 8-36 | 서비스 그래프(PBR)로 방화벽 경유 | vEOS는 안 됨. 리눅스 미니 패브릭에서 TTL이 2 더 줄어드는 것으로 경유 확인. APIC에서는 리프 redirect 규칙까지 확인 |
| 8-15, 8-21 | 같은 정책으로 CiliumNetworkPolicy, 파드 대역을 EVPN type-5로 광고 | 32개 흐름 일치, 클러스터 밖 EPG 5/5 |
| 8-23 | 같은 리프 규칙을 XDP로 | 5/5. SYN 폭주 때 버린 패킷 하나당 커널 CPU가 iptables보다 23% 적음 |
| 8-22 | 두 사이트(AS 따로)와 IPN, 정책 하나로 사이트별 ACL | 36/36, DCI가 끊겨도 위반 없음, 17초에 회복 |
| 8-9 | 위반을 찾아 승인 뒤 재적용하는 자동 복구 | 일부러 넣은 위반을 56초에 복구 |
| 8-10, 8-17 | NetBox를 원본으로 두고 웹훅으로 자동 배포 | 추가는 자동, 소속 변경은 거부, 삭제는 승인 대기 |
| 8-20 | 장애 7종을 두 번씩 내는 카오스 시험 | 업링크 장애 끊김 23초를 업링크 추적으로 0.8초까지 |
| 8-24 | 멀티호밍 neigh가 커널에서 거부되는 원인 추적 | FRR 헤더의 플래그 값이 표준 커널과 겹쳤음. zebra 15줄 패치로 40/40 |
| 8-18 | 말로 요청하면 LLM이 정해진 형식의 변경안만 내고, 검사 뒤 draft PR | 위험한 요청은 승인 라벨이 있어야 통과 |

단계별 명령과 숫자, 원인 분석은 [실험기록.md](실험기록.md)에, 각 결과 원문은 [out/](out/)에 있습니다.

## 장비 없이 돌려 보기

```bash
pip install pyyaml jinja2
cd 04-aci-policy-model
python -m unittest discover -s tests          # 38개
python tools/render.py                         # 검사와 설정 생성 (out/switch, out/host, out/apic)
python tools/impact.py policy/aci.yml policy/aci_change_example.yml   # 영향 분석 (out/impact.md)
```

SR Linux 패브릭은 docker와 containerlab 0.60 이상이 있으면 `SRL_LOCAL=1 python srl/srl.py ci` 로 혼자 띄워서 시험합니다 ([ci/lab8-srl.yml](ci/lab8-srl.yml) 참고).

APIC 도구는 DevNet에서 ACI Simulator를 열면 나오는 주소와 계정을 환경 변수로 넘깁니다. 암호는 어느 파일에도 적지 않습니다.

```bash
export APIC_URL=https://<sandbox 주소> APIC_USER=admin APIC_PASS=...
python tools/apic_push.py --apply      # 정책 올리고 다시 읽어 비교
python tools/apic_deploy.py --apply    # 리프 배치, zoning rule 비교
python tools/apic_impact.py            # 영향 분석 예측과 실제 리프 규칙 비교
python tools/apic_drift.py --ws        # 몰래 바꾸기, 찾기, 되돌리기
bash tools/apic_demo.sh                # 영상에 나온 시연 (끝에 모두 지움)
```

강의실 실습망에 붙는 도구(`lab_endpoints`, `health`, `evpn_mh/`, `msite/`, `k8s_*`, `netbox_*`, `srl/`의 원격 모드, `zabbix_telemetry`)는 사설망 주소를 그대로 두었고, 암호는 `CHANGE_ME` 로 바꿨습니다.

## 아쉬운 점

- Cisco, Arista 스위치에서 ACL과 PBR이 실제로 막히는 건 끝내 확인하지 못했습니다. 실장비가 없었습니다.
- APIC는 시뮬레이터라서 리프 규칙이 만들어지는 것까지만 볼 수 있고 패킷은 흐르지 않습니다. 상태 점수가 100에서 96으로 떨어진 것도 시뮬레이터가 넣어 둔 가짜 호스트 때문이었습니다.
- 멀티호밍 ARP 문제는 호스트 쪽(GARP)으로 풀었고, 스위치 쪽 해법은 확인하지 못했습니다.
- 복구 3초 뒤에 두 번째 장애가 나면 6초 끊김이 남습니다. 실장비라면 restore-delay로 다룰 부분입니다.
- 미니 패브릭은 리눅스 netns라서 ASIC의 TCAM 한계나 하드웨어 타이밍은 보여 주지 못합니다.

## 공개본에서 바꾼 것

- lab5 경로를 이 저장소의 [01 폴더](../01-dc-mgmt-automation/5_코드/mfo/)로 바꿨습니다 (`lib/model.py`, `policy/*.yml`).
- Batfish 검사(8-7)가 읽는 Site B 장비의 실제 설정은 빼고, `LAB5_SITEB_CONFIGS` 로 폴더를 지정하게 했습니다. 결과는 [out/batfish.md](out/batfish.md)에 있습니다.
- CI 파일은 [ci/](ci/)에 참고용으로만 두었습니다. 이 저장소에서는 돌지 않습니다.

## 폴더

| 경로 | 내용 |
|---|---|
| `policy/` | 정책(`aci.yml`)과 영향 분석용 변경안 |
| `lib/` | 정책 읽기와 검사(`model`), 계약을 규칙으로(`compile`), 장비별 출력기(`render_*`), 영향 분석(`analysis`), 트래픽 분류(`discover`) |
| `tools/` | 생성, 영향 분석, Batfish, 상태 점수, 자동 복구, NetBox, 쿠버네티스, APIC 도구 |
| `evpn_mh/` | 리눅스 EVPN 멀티호밍 미니 패브릭, 카오스 시험, XDP |
| `msite/`, `srv6/`, `sonic/`, `frr_patch/` | 두 사이트 패브릭, SRv6 비교, SONiC, FRR zebra 패치 |
| `srl/` | SR Linux 패브릭, 멀티호밍, FRR 섞기, 내구 시험, 텔레메트리 설정 |
| `media/` | APIC 화면 사진 |
| `tests/` | 단위 시험 38개 |
| `out/` | 생성 결과와 측정 기록 |
| `ci/` | GitHub Actions 파이프라인 (참고용) |

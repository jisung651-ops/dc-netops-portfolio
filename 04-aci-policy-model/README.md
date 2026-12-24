# ACI식 정책 모델을 EVPN 패브릭 위에 (lab8)

파이널 프로젝트에서 만든 VXLAN EVPN 패브릭과 정책 자동화 도구 MFO([01 폴더](../01-dc-mgmt-automation/))에 **Cisco ACI 정책 모델**을 얹어 본 개인 실습입니다.
ACI 의 EPG · 계약(Contract) · L3Out · 서비스 그래프(PBR) · 상태 점수를 정책 파일 하나로 쓰고, 그 파일에서 **리프 ACL, 호스트 방화벽, 쿠버네티스 정책, XDP 프로그램, APIC 객체**를 만들어 실제로 집행되는지 측정했습니다.
마지막에는 ACL 을 실제로 집행하는 스위치 OS(Nokia SR Linux, 무료 컨테이너)로 EVPN 패브릭을 띄워, 같은 정책이 **스위치 안에서** 막히는 것까지 확인했습니다.

| 항목 | 내용 |
|---|---|
| 기간 | 2026-12-23 ~ 12-24 (단계 31개) |
| 바탕 | lab5 MFO 의 테넌트 · VRF · 네트워크 정의 (고치지 않고 읽기만) |
| 실증 장소 | PNET 가상 패브릭(Nexus 9000v · vEOS), 관리 서버 안 리눅스 미니 패브릭(FRR 10.7 · netns), kind + Cilium 클러스터, containerlab + SR Linux 26.7 |
| 시험 | 단위 시험 38개 (`python -m unittest discover -s tests`), 장비 없이 돔. SR Linux 패브릭 시험은 GitHub Actions 러너에서도 돔 (9/9, 약 4분) |

## 왜 했나

ACI 는 "누가 누구와 무엇으로 통신해도 되는가"를 EPG 와 계약으로 적고, 장비 설정은 그걸 보고 만들어집니다. 우리 패브릭은 VLAN · VRF 단위로 정책을 적었기 때문에, **같은 설계 생각을 표준 EVPN 위에 그대로 옮길 수 있는지** 보고 싶었습니다.

```
policy/aci.yml  (EPG · 계약 · 외부 EPG · 서비스 그래프)
      │   + lab5 tenants.yml · devices.yml (어느 리프에 어떤 네트워크가 있는지)
      ▼
lib/compile.py  ── 계약 → 규칙 (리프 기준, 무상태, 기본 차단)
      │
      ├─▶ 리프 SVI ACL (EOS · NX-OS)      ├─▶ 보더 리프 L3Out ACL
      ├─▶ PBR (서비스 그래프)              ├─▶ 호스트 방화벽 (iptables · nftables)
      ├─▶ CiliumNetworkPolicy             ├─▶ XDP C 프로그램
      ├─▶ SONiC config_db ACL             ├─▶ APIC REST 객체
      ├─▶ SR Linux IRB ACL (실제 집행)     └─▶ 감시 대시보드 · 경보 규칙
      │
      └─▶ 영향 분석 (바꾸기 전) · Batfish 증명 · 상태 점수 · 자동 복구
```

## 결과 한눈에

### 정책 모델과 설정 생성

| 단계 | ACI 기능 | 한 것 | 결과 |
|---|---|---|---|
| 8-1 | EPG · 계약 | 계약 → 리프 ACL + 호스트 분산 방화벽 | 호스트 방화벽 **10/10 일치** |
| 8-3 | L3Out · 외부 EPG | 외부 대역 계약 → 보더 리프 인터페이스 ACL | 설정 생성 |
| 8-4 · 8-12 | 서비스 그래프 (PBR) | 계약 트래픽을 방화벽으로 돌림 (양방향) | vEOS 는 집행 안 함 → 리눅스 미니 패브릭에서 **TTL 62→60, 방화벽이 막으면 끊김** |
| 8-6 | APIC | 같은 정책 → fvTenant · vzBrCP · l3extOut · vnsSvcRedirectPol | 미리 보기까지 (Sandbox 미사용) |
| 8-15 · 8-21 | ACI CNI 자리 | 같은 정책 → CiliumNetworkPolicy, 파드 대역을 BGP 로 보더 리프에 광고 → EVPN type-5 | **32/32 일치**, 클러스터 밖 EPG **5/5 · 5/5** |
| 8-16 · 8-23 | 화이트박스 | 같은 리프 규칙 → SONiC ACL, XDP | SONiC VS 는 집행 안 함 → XDP 로 **5/5**, 폭주 때 버린 패킷당 커널 CPU 23% 적음 |
| 8-22 | Multi-Site | 두 사이트(AS 따로) + IPN, 정책 하나 → 사이트별 리프 ACL | **36/36**, DCI 끊김에도 위반 0, 회복 17초 |

### 실제로 집행하는 스위치 OS (SR Linux, 12/24)

| 단계 | 한 것 | 결과 |
|---|---|---|
| 8-25 | containerlab 으로 SR Linux EVPN-VXLAN 패브릭(스파인 1 + 리프 3, 대칭 IRB), 같은 계약 → IRB ACL | ACL 없음 9/9 통함 → 적용 **9/9 정책과 일치**, 항목별 카운터도 흐름과 맞음 |
| 8-26 | gNMI → Prometheus → Grafana. 어느 항목이 차단인지는 장비 지표에 없어서 대시보드 · 감지 식도 정책에서 생성 | 계약 밖 시도 **2~6초**, ACL 삭제 **6초** 감지 (8-9 의 56초 대비) |
| 8-27 | 내구 시험 에이전트: 3초마다 흐름 9개, gNMI 로 ACL 상태 감시 · 자동 재적용, 약 10분마다 무작위 장애 5종 | 자동 재적용 10~15초. 시범에서 업링크 20초 장애에 **끊김 70초** 발견 → BGP connect-retry · 광고 간격 1초로 30초 (링크 복구 뒤 9.5초) |
| 8-28 | 파이널 패브릭 Site B 의 Arista 5대에서 gNMI 수집(읽기 전용), 정책에서 만든 경보 규칙 → Zabbix 트리거 | 인터페이스 47 · BGP 14 수집, 경보 6종이 Zabbix 에 |
| 8-29 | (발견) 언더레이 MTU 기본 1500 → VXLAN 너머 1450 넘는 패킷 버림. 연결만 보는 시험으로는 안 보이고 iperf3 에서 드러남 | ip-mtu 9000, 시험에 1500바이트 DF 검사 추가 |
| 8-30 | SR Linux EVPN 멀티호밍(ESI all-active + LACP), 장애 4종 × 2번에 iperf3 8흐름 | 업링크 추적(내장 이벤트 핸들러)으로 업링크 장애 끊김 **33초 → 0**. 호스트 ARP 를 가진 리프 쪽 링크 장애 7~30초는 호스트 주기 GARP 로 **0** |
| 8-31 | SR Linux 리프와 FRR 리프를 한 EVPN 에 섞고 같은 정책 (SR Linux = IRB ACL, FRR = iptables) | **7/7 일치**. FRR 자동 RT 가 다른 AS 로 만들어져 RT 명시, 조용한 호스트는 FRR 이 광고하지 않아 Anycast 게이트웨이끼리 ARP 응답을 가로챔 |

### 바꾸기 전에 확인하기

| 단계 | 한 것 | 결과 |
|---|---|---|
| 8-2 | 영향 분석: 두 정책 비교 → 열리는 · 닫히는 통신, 설정 변화, 위험 표시 | 장비 없이 계산 |
| 8-7 | Batfish 로 생성 설정 전수 탐색 + GitHub Actions | 계약 31항목 **위반 0** |
| 8-19 | Batfish 차등 분석 결과를 영향 분석 예측과 맞댐 | **예측과 일치**, 손으로 끼운 한 줄은 "예측에 없음"으로 잡음. 첫 실행에서 내 ACL 생성기 버그(자기 서브넷 미차단)를 찾아 고침 |
| 8-18 | 말로 요청 → LLM 은 정해진 JSON 변경안만 → 검사 · 영향 분석 → draft PR | Actions 통과, 위험 요청은 승인 라벨 필요, 애매하면 되물음 |

### 운영 · 장애

| 단계 | 한 것 | 결과 |
|---|---|---|
| 8-5 | 상태 점수: 정책 검사 + 드리프트 + Zabbix 문제 + 실측 → 0~100 | 실데이터로 계산 |
| 8-8 | 트래픽을 모아 EPG 로 분류 → 계약 추천 | 계약 없는 통신 1건 발견 |
| 8-9 | 자동 복구: 관찰 → 판단 → 승인 → 재적용 → 재검증 | 일부러 넣은 위반 **56초에 복구** |
| 8-10 · 8-17 | NetBox 를 원본으로: 변경 → 웹훅 → 검사 · 위험 판정 → 자동 배포 · 재검증 | 추가 = 자동 배포, 소속 변경 = 거부, 삭제 = 보류 후 승인 |
| 8-11 | ACI vPC 대신 EVPN 멀티호밍(ESI) | failover 손실 0~150ms |
| 8-20 | 카오스: 장애 7종 × 2번, 흐름 5개를 0.2초마다 측정 | 위반은 리프 셋 다 설정을 잃을 때만(0.9초). **업링크 장애 끊김 23초 → 0.8초** (업링크 추적 추가) |
| 8-24 | 멀티호밍 동기 neigh 가 커널에서 거부되는 원인 추적 | FRR 헤더의 플래그 값이 표준 커널과 겹침 → zebra 15줄 패치로 **40/40** |

단계별 명령, 숫자, 원인 분석은 [실험기록.md](실험기록.md), 각 결과 원문은 [out/](out/) 에 있습니다.

## 가상 장비의 한계 (중요)

| 장비 | 기능 | 결과 |
|---|---|---|
| vEOS-lab 4.29 | SVI ACL | 명령 거부 (`not supported on this hardware platform`) |
| Nexus 9000v 10.3 | SVI ACL | 명령은 받지만 카운터 0, 패킷 통과 |
| vEOS-lab 4.29 | PBR | "적용됨" 표시, 패킷은 안 돌아감 |
| SONiC VS | ACL | ASIC_DB 까지 설치, 데이터 평면은 집행 안 함 |
| **SR Linux 26.7** (컨테이너) | IRB ACL | **실제 집행**, 항목별 카운터 증가 (8-25) |

그래서 Cisco · Arista 설정은 **실장비용으로 생성만** 하고, 집행은 호스트 방화벽 · 리눅스 미니 패브릭(FRR + netns) · eBPF 로 보였습니다. 스위치 OS 안에서 막히는 것은 SR Linux 에서만 확인했습니다.

## 장비 없이 해 보기

```bash
pip install pyyaml jinja2
cd 04-aci-policy-model
python -m unittest discover -s tests          # 38개
python tools/render.py                         # 검사 + 설정 생성 → out/switch · out/host · out/apic
python tools/impact.py policy/aci.yml policy/aci_change_example.yml   # 영향 분석 → out/impact.md
```

SR Linux 패브릭은 docker 와 containerlab 0.60 이상이 있으면 `SRL_LOCAL=1 python srl/srl.py ci` 로 혼자 띄우고 시험합니다 (러너 예: [ci/lab8-srl.yml](ci/lab8-srl.yml)).

실습망에 붙는 도구(`lab_endpoints` · `health` · `evpn_mh/` · `msite/` · `k8s_*` · `netbox_*` · `srl/` 의 원격 모드 · `zabbix_telemetry`)는 강의실 사설망 주소를 그대로 쓰고, 암호는 `CHANGE_ME` 로 바꿔 두었습니다.

## 아쉬운 점 · 하지 않은 것

- **진짜 APIC 에는 안 보냈습니다.** DevNet Sandbox 주소를 확인하지 못해 REST 객체 미리 보기까지입니다.
- **Cisco · Arista 스위치 ACL · PBR 집행은 실장비에서 확인하지 못했습니다.** 위 한계 표 참고.
- 8-30 멀티호밍에서 호스트 ARP 는 bond 해시로 한 리프만 배우고, 짝 리프는 받은 항목을 다시 광고하지 않습니다. 그 리프의 링크 장애 때 라우팅된 흐름이 7~30초 끊겼고, 호스트가 두 링크로 주기 GARP 를 보내게 해서 0 으로 만들었습니다. 스위치 쪽 해법(동기 ARP 재광고)은 확인하지 못했습니다.
- 내구 시험(8-27)은 2027년 1월 초까지 돌리는 중이라 여기 숫자는 시범과 첫날 기준입니다.
- 8-20 이중 장애(복구 3초 뒤 두 번째 장애)는 6초 끊김이 남습니다. 실장비라면 restore-delay 로 다룰 영역입니다.
- 8-24 패치는 커널 7.0 이상을 전제로 해서 FRR 에 올릴 만큼 다듬지 않았습니다.
- 미니 패브릭은 리눅스 netns 라서 ASIC 의 TCAM 한계나 하드웨어 타이밍은 보여 주지 못합니다.

## 공개본에서 바꾼 것

- lab5 경로를 이 저장소의 [01 폴더](../01-dc-mgmt-automation/5_코드/mfo/)로 바꿨습니다 (`lib/model.py`, `policy/*.yml`).
- Batfish 점검(8-7)이 읽는 Site B 장비 실제 설정은 넣지 않았습니다. `LAB5_SITEB_CONFIGS` 로 폴더를 지정합니다. 결과는 [out/batfish.md](out/batfish.md).
- CI 파일은 [ci/lab8-policy.yml](ci/lab8-policy.yml) · [ci/lab8-srl.yml](ci/lab8-srl.yml) 에 참고용으로만 둡니다 (이 저장소에서는 돌지 않음).

## 폴더

| 경로 | 내용 |
|---|---|
| `policy/` | 정책 (`aci.yml`), 영향 분석용 변경안 |
| `lib/` | 읽기 · 검사 (`model`), 계약 → 규칙 (`compile`), 출력기 (`render_switch` · `render_host` · `render_apic` · `render_k8s` · `render_sonic` · `render_xdp`), 영향 분석 (`analysis`), 트래픽 분류 (`discover`) |
| `tools/` | 생성 · 영향 분석 · Batfish · 상태 점수 · 자동 복구 · NetBox · 쿠버네티스 · 말로 요청 도구 |
| `evpn_mh/` | 리눅스 EVPN 멀티호밍 미니 패브릭, 카오스 시험, XDP |
| `msite/` · `srv6/` · `sonic/` · `frr_patch/` | 두 사이트 패브릭 · SRv6 비교 · SONiC · FRR zebra 패치 |
| `srl/` | SR Linux 패브릭(`srl.py`), 멀티호밍(`srl_mh.py`), FRR 섞기(`srl_mix.py`), 내구 에이전트, `telemetry/` (gnmic · Prometheus · Grafana · 경보 규칙) |
| `tests/` | 단위 시험 38개 |
| `out/` | 생성 결과와 측정 기록 |
| `ci/` | GitHub Actions 파이프라인 (참고용) |

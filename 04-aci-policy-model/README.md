# ACI식 정책 모델을 EVPN 패브릭 위에 (lab8)

파이널 프로젝트에서 만든 VXLAN EVPN 패브릭과 정책 자동화 도구 MFO([01 폴더](../01-dc-mgmt-automation/))에 **Cisco ACI 정책 모델**을 얹어 본 개인 실습입니다.
ACI 의 EPG · 계약(Contract) · L3Out · 서비스 그래프(PBR) · 상태 점수를 정책 파일 하나로 쓰고, 그 파일에서 **리프 ACL, 호스트 방화벽, 쿠버네티스 정책, XDP 프로그램, APIC 객체**를 만들어 실제로 집행되는지 측정했습니다.

| 항목 | 내용 |
|---|---|
| 기간 | 2026-12-23 ~ 12-24 (단계 24개) |
| 바탕 | lab5 MFO 의 테넌트 · VRF · 네트워크 정의 (고치지 않고 읽기만) |
| 실증 장소 | PNET 가상 패브릭(Nexus 9000v · vEOS), 관리 서버 안 리눅스 미니 패브릭(FRR 10.7 · netns), kind + Cilium 클러스터 |
| 시험 | 단위 시험 32개 (`python -m unittest discover -s tests`), 장비 없이 돔 |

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
      ├─▶ SONiC config_db ACL             └─▶ APIC REST 객체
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

그래서 스위치 설정은 **실장비용으로 생성만** 하고, 집행은 호스트 방화벽 · 리눅스 미니 패브릭(FRR + netns) · eBPF 로 보였습니다. "가상 스위치가 막았다"고 쓴 곳은 없습니다.

## 장비 없이 해 보기

```bash
pip install pyyaml jinja2
cd 04-aci-policy-model
python -m unittest discover -s tests          # 32개
python tools/render.py                         # 검사 + 설정 생성 → out/switch · out/host · out/apic
python tools/impact.py policy/aci.yml policy/aci_change_example.yml   # 영향 분석 → out/impact.md
```

실습망에 붙는 도구(`lab_endpoints` · `health` · `evpn_mh/` · `msite/` · `k8s_*` · `netbox_*`)는 강의실 사설망 주소를 그대로 쓰고, 암호는 `CHANGE_ME` 로 바꿔 두었습니다.

## 아쉬운 점 · 하지 않은 것

- **진짜 APIC 에는 안 보냈습니다.** DevNet Sandbox 주소를 확인하지 못해 REST 객체 미리 보기까지입니다.
- **스위치 ACL · PBR 집행은 실장비에서 확인하지 못했습니다.** 위 한계 표 참고.
- 8-20 이중 장애(복구 3초 뒤 두 번째 장애)는 6초 끊김이 남습니다. 실장비라면 restore-delay 로 다룰 영역입니다.
- 8-24 패치는 커널 7.0 이상을 전제로 해서 FRR 에 올릴 만큼 다듬지 않았습니다.
- 미니 패브릭은 리눅스 netns 라서 ASIC 의 TCAM 한계나 하드웨어 타이밍은 보여 주지 못합니다.

## 공개본에서 바꾼 것

- lab5 경로를 이 저장소의 [01 폴더](../01-dc-mgmt-automation/5_코드/mfo/)로 바꿨습니다 (`lib/model.py`, `policy/*.yml`).
- Batfish 점검(8-7)이 읽는 Site B 장비 실제 설정은 넣지 않았습니다. `LAB5_SITEB_CONFIGS` 로 폴더를 지정합니다. 결과는 [out/batfish.md](out/batfish.md).
- CI 파일은 [ci/lab8-policy.yml](ci/lab8-policy.yml) 에 참고용으로만 둡니다 (이 저장소에서는 돌지 않음).

## 폴더

| 경로 | 내용 |
|---|---|
| `policy/` | 정책 (`aci.yml`), 영향 분석용 변경안 |
| `lib/` | 읽기 · 검사 (`model`), 계약 → 규칙 (`compile`), 출력기 (`render_switch` · `render_host` · `render_apic` · `render_k8s` · `render_sonic` · `render_xdp`), 영향 분석 (`analysis`), 트래픽 분류 (`discover`) |
| `tools/` | 생성 · 영향 분석 · Batfish · 상태 점수 · 자동 복구 · NetBox · 쿠버네티스 · 말로 요청 도구 |
| `evpn_mh/` | 리눅스 EVPN 멀티호밍 미니 패브릭, 카오스 시험, XDP |
| `msite/` · `srv6/` · `sonic/` · `frr_patch/` | 두 사이트 패브릭 · SRv6 비교 · SONiC · FRR zebra 패치 |
| `tests/` | 단위 시험 32개 |
| `out/` | 생성 결과와 측정 기록 |
| `ci/` | GitHub Actions 파이프라인 (참고용) |

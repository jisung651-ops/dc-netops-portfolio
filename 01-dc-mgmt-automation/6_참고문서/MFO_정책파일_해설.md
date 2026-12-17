# MFO 정책 파일 해설 — tenants.yml 항목별 뜻

> 기준: 중앙 정책 원본 `5108fa9` (12/02 14:32, INTERLINK-L2EXT 배포 상태). **12/02 저녁 `08e6bb9` 부터 관리 · 사이트 간 · 언더레이 기준선 추가 (9절).** 파일 위치 `mfo/policy/tenants.yml`, 중앙 `/srv/mfo/mfo.git`.
> 정책 파일은 **"우리 데이터센터에 있어야 할 테넌트 목록"** 이다. 운영자는 의도만 적고, 장비별 설정은 MFO 템플릿이 만든다. 장비 설정이 이 파일과 다르면 장비가 틀린 것으로 보고 점검(드리프트)에 잡는다.
> 아래 코드는 실제 파일에서 설명 주석만 뺀 것이다.

---

## 1. 전체 구조

| 덩어리 | 정하는 것 |
|---|---|
| `version` | 파일 형식 번호 (지금 1) |
| `defaults` | 수동 구축 팀원과 MFO 가 똑같이 따를 공통 값 (RT·RD·게이트웨이 MAC) |
| `sites` | 사이트 이름과 역할 |
| `tenants` | 테넌트(VRF) 3개와 그 안의 네트워크(VLAN·VNI·게이트웨이) |
| `acls` | 리프에 넣을 접근 규칙 (지금은 비어 있음) |
| `mgmt` | **(12/02 추가)** 관리 기본 설정 값 — Day-1 이 이 값으로 넣음 (manage) |
| `edge` | **(12/02 추가)** 호스트 포트 보호 — BPDU guard · 자동 복구 · storm-control (manage, Site B 리프 2대) |
| `protect` | **(12/02 추가)** 보조 보호 — 관리 SSH 유휴 종료 · CoPP · BGW 경로 수 상한 (manage, Site B) |
| `os` | **(12/02 추가)** OS 이미지 기준선 — 장비별 이미지 · 표준 목록 (watch) |
| `multisite` | **(12/02 추가)** 사이트 간 BGW 기준선 — 감시만 (watch) |
| `underlay` | **(12/02 추가)** 언더레이 핵심 기준선 — 감시만 (watch) |

---

## 2. 공통 값 — `defaults`

```yaml
version: 1

defaults:
  rt_asn: 65000
  rd: manual
  anycast_gw_mac: "0000.2222.3333"
  gw_prefix_len: 24
```

| 항목 | 값 | 뜻 |
|---|---|---|
| `rt_asn` | 65000 | Route Target 앞자리. RT = `65000:<VNI>` 로 L2·L3 VNI 모두 같은 규칙. 두 벤더가 같은 RT 를 써야 EVPN 경로를 주고받는다 |
| `rd` | manual | Route Distinguisher 는 장비 값 그대로 (11/30 결정). Arista VRF = `<Lo0>:<L3 VNI>` (예 172.16.2.41:50201), Nexus = auto |
| `anycast_gw_mac` | 0000.2222.3333 | 모든 리프가 같은 게이트웨이 MAC 을 씀. 호스트가 어느 리프에 붙어도 같은 게이트웨이로 보인다 (Arista 표기 00:00:22:22:33:33) |
| `gw_prefix_len` | 24 | 게이트웨이 서브넷 길이 기본값 |

---

## 3. 사이트 — `sites`

```yaml
sites:
  A: { name: 서울, role: 본사 내부 }
  B: { name: 부산, role: 웹 서비스 }
```

| 항목 | 뜻 |
|---|---|
| `A` · `B` | 아래 테넌트의 `sites: [A]` · `[B]` · `[A, B]` 가 가리키는 이름. 장비 목록(`devices.yml`)의 `site` 와 짝 |

---

## 4. 테넌트 — `tenants`

```yaml
tenants:

  - name: TN-INTRA
    description: Site A 본사 내부 인트라
    overlay: flood-learn
    l3vni: 50101
    l3vni_vlan: 3101
    l3_multisite: false
    external: false
    networks:
      - { name: INTRA-SVC, vlan: 110, vni: 10110, gw: 10.1.110.1/24, sites: [A] }

  - name: TN-WEB
    description: Site B 웹 서비스
    overlay: evpn
    l3vni: 50201
    l3vni_vlan: 3201
    l3_multisite: false
    external: true
    networks:
      - { name: WEB-SVC, vlan: 210, vni: 10210, gw: 10.2.210.1/24, sites: [B] }

  - name: TN-INTERLINK
    description: 사이트 간 확장 (A+B)
    l3vni: 50301
    l3vni_vlan: 3301
    overlay: evpn
    l3_multisite: true
    external: false
    networks:
      - { name: INTERLINK-SVC, vlan: 310, vni: 10310, gw: {A: 10.3.1.1/24, B: 10.3.2.1/24}, sites: [A, B], bgw_l2: true }
      - { name: INTERLINK-L2EXT, vlan: 320, vni: 10320, gw: 10.3.20.1/24, sites: [A, B] }
```

### 4-1. 테넌트 항목

| 항목 | 뜻 | 장비에 생기는 것 |
|---|---|---|
| `name` | 테넌트 = VRF 이름 | `vrf context TN-…` (Nexus) / `vrf instance TN-…` (Arista) |
| `description` | 설명 (사람용) | — |
| `overlay` | 어느 세대 패브릭에 넣을지. `flood-learn` = Site A 1세대(본사 인트라), `evpn` = Site A 2세대 + Site B(퍼블릭 DC) | 맞지 않는 세대의 장비에는 아예 안 들어감 → 두 세대가 서로 통신하지 않게 나눔 |
| `l3vni` | 테넌트의 L3 VNI. 사이트 간·리프 간 라우팅에 쓰는 VXLAN 번호 | `vni 50301` + VRF 에 RT `65000:50301` |
| `l3vni_vlan` | Nexus 가 L3 VNI 에 필요로 하는 VLAN (3000 + 끝 세 자리) | `vlan 3301` · `interface Vlan3301` (Nexus 만) |
| `l3_multisite` | true 면 양 사이트 BGW 에도 이 VRF 를 넣음 | BGW 에 VRF + L3 VNI → BGW 간 EVPN Multi-Site 로 사이트 간 L3 경로가 열림 |
| `external` | true 면 그 사이트 보더 리프에 VRF 를 넣음 | 보더 리프에 VRF 만 (외부망 링크·BGP 는 EXTERNAL 담당) |

### 4-2. 네트워크 항목 (`networks`)

| 항목 | 뜻 | 장비에 생기는 것 |
|---|---|---|
| `name` | 네트워크(서버 대역) 이름 | VLAN 이름 |
| `vlan` | 리프의 VLAN 번호 | `vlan 320` |
| `vni` | 그 VLAN 의 L2 VNI (= 10000 + VLAN) | `vn-segment 10320` + NVE `member vni` + EVPN RT |
| `gw` | Anycast 게이트웨이 주소. 한 값이면 양 사이트 같은 주소, `{A: …, B: …}` 면 사이트별 다른 서브넷 | Nexus `fabric forwarding mode anycast-gateway` / Arista `ip address virtual` |
| `sites` | 이 네트워크를 만들 사이트. `[A]`·`[B]` = 그 사이트 리프에만, `[A, B]` = 양 사이트 | `[A, B]` 이면 양 BGW 에 L2 VNI + `multisite ingress-replication` (사이트 간 L2 확장) |
| `bgw_l2` | BGW 에 L2 VNI 를 두되 사이트 간으로 늘리지는 않음 | 리프가 BGW 의 PIP 를 VXLAN 피어로 알게 됨. 없으면 사이트 간 호스트 통신이 끊김 (12/02 실제 사례) |

### 4-3. 테넌트 3개 한눈에

| 테넌트 | 쓰임 | 패브릭 | 들어가는 장비 | 사이트 간 |
|---|---|---|---|---|
| TN-INTRA | 본사 인트라 | 1세대 F&L | Site A 1세대 리프 | 없음 (Site A 안에서만) |
| TN-WEB | 부산 웹 서비스 | EVPN | Site B 리프 + 보더(외부 연결) | 없음 |
| TN-INTERLINK | 사이트 간 연동 | EVPN | A 2세대 리프 · B 리프 · 양 BGW | INTERLINK-SVC = **L3** (사이트별 서브넷), INTERLINK-L2EXT = **L2 확장** (양쪽 같은 서브넷) |

---

## 5. 리프 ACL — `acls`

```yaml
acls: []
```

| 항목 | 뜻 |
|---|---|
| `acls: []` | 지금은 비어 있음. 테넌트끼리는 VRF 로 아예 나뉘어 Route Leaking 이 없고, 외부 보안은 EXTERNAL 방화벽이 맡는다 |
| 형식 (예시만 있음) | `name` · `tenant` · `apply_to`(어느 네트워크 게이트웨이에) · `direction` · `rules`(permit/deny, proto, src, dst, port) — 형식과 저장 전 검사만 있고 배포 템플릿은 없음 |

---

## 6. 한 줄이 장비에 들어가는 모습 (INTERLINK-L2EXT, 12/02 실제 배포)

정책 한 줄 `- { name: INTERLINK-L2EXT, vlan: 320, vni: 10320, gw: 10.3.20.1/24, sites: [A, B] }` 를 넣으면:

| 장비 | 늘어난 줄 | 대표 줄 |
|---|---|---|
| A-BGW-1 · B-BGW-1 (Nexus BGW) | 각 10~12줄 | `vlan 320` `vn-segment 10320`, `member vni 10320` 아래 `multisite ingress-replication`, `evpn` `vni 10320 l2` RT 65000:10320 |
| A-EVPN-LF-1·2 (Nexus EVPN 리프, vPC) | 각 18~21줄 | peer-link 허용 VLAN 에 320, `interface Vlan320` `fabric forwarding mode anycast-gateway`, `ip address 10.3.20.1/24` |
| B-LF-1·2·3 (Arista 리프) | 각 12~14줄 | `vlan 320`, `interface Vlan320` `ip address virtual 10.3.20.1/24`, `Vxlan1` 에 `vlan 320 vni 10320` |
| Site A 1세대 리프 · Site B 보더 | 0줄 | `overlay: evpn` · 네트워크가 아니라서 안 들어감 |

→ 7대 적용 66초. 같은 의도가 장비 역할·벤더·세대에 맞는 문법으로 바뀐다.

---

## 7. 번호 규칙 (새 테넌트 양식이 자동 계산)

| 값 | 규칙 | 예 |
|---|---|---|
| L2 VNI | 10000 + VLAN | VLAN 320 → 10320 |
| L3 VNI | 50000 + 테넌트 번호 (1xx = A, 2xx = B, 3xx = 연동) | TN-INTERLINK → 50301 |
| L3 VNI VLAN (Nexus) | 3000 + L3 VNI 끝 세 자리 | 50301 → 3301 |
| RT | 65000:VNI | 65000:10320 |
| 연동 서브넷 | 10.3.<VLAN 끝 두 자리>.0/24, 사이트별 L3 는 +1 = A, +2 = B | VLAN 310 → A 10.3.1.0, B 10.3.2.0 / VLAN 320 → 10.3.20.0 |

저장 전 검사: VLAN·VNI·L3 VNI 중복, 서브넷 겹침, 없는 사이트·테넌트를 가리키는 값 → 저장 안 됨.

---

## 8. 이 파일이 정하지 않는 것

| 항목 | 누가 |
|---|---|
| 언더레이를 **고치는 것** (OSPF · BGP 이웃 · 루프백 · 스파인 링크) | 각 사이트 구축 담당 (ZTP 리프는 MFO 가 번호로 자동 계산). **12/02 부터 기준선은 이 파일에 있고 다르면 점검이 알림** |
| BGW Multi-Site · DCI 설정을 **고치는 것** (`dci-advertise-pip`, 경로 필터 route-map 틀, 외부 기본 경로 `0.0.0.0/0` 줄 등) | BGW/DCI 담당. **기준선은 이 파일 (감시)** |
| └ 예외: BGW 경로 필터의 **L3 확장 대역 줄** (`ip prefix-list <사이트 목록> seq <L2 VNI>`) | **MFO** (12/03 팀 결정). 테넌트를 넣으면 생기고 회수하면 빠짐. 목록 이름만 `multisite.bgws.<BGW>.evpn_filter` 에 적음 |
| vPC · MLAG | 사이트 구축 담당 |
| 외부망 라우팅 · 방화벽 정책 | EXTERNAL 담당 |
| 관리 공통 설정의 **템플릿 문장** (계정 · SNMP · 로그 · NTP · 관리 ACL) | MFO Day-1 템플릿. **값(서버 · NTP · 계정 이름)은 12/02 부터 이 파일 `mgmt:`** |
| 암호 · SNMP 커뮤니티 | 정책에 안 씀 — 실행 때 환경 변수 |

---

## 9. 정책 기준선 — 테넌트 밖 영역 (12/02 추가)

> 지금 구성이 다 끝난 시점을 기점으로, 테넌트 밖 영역도 이 파일에 적었다. 점검(1시간마다 · 콘솔 "점검")이 장비 백업에 이 값이 다 있는지 **영역별로** 본다. DCI · 사이트 담당 동의 (12/02).

| 절 | 모드 | 뜻 | 다르면 |
|---|---|---|---|
| `mgmt` | **manage** | MFO 가 넣는다 (Day-1 `01_mgmt_baseline` 이 이 값으로 템플릿을 만듦) | 드리프트 → Day-1 을 다시 돌리면 복구 |
| `edge` | **manage** | 호스트 포트 보호 (9-5) | 드리프트 → Day-1 다시 돌리면 복구 |
| `protect` | **manage** | 보조 보호 (9-6) | 드리프트 → Day-1 다시 돌리면 복구 |
| `multisite` | **watch** | 감시만. 장비에 넣지 않는다. 단 `evpn_filter` 칸은 테넌트 배포가 대역 줄을 넣을 목록 이름 (12/03) | 드리프트 · 메일 → 담당자가 고침 (대역 줄이 빠지면 테넌트 점검에서 잡힘) |
| `underlay` | **watch** | 감시만 | 드리프트 · 메일 → 담당자가 고침 |

값은 손으로 쓰지 않았다. **지금 장비 백업에서 뽑아 넣고(`mfo/run baseline-import`), 다시 비교해 20대 모두 차이 0줄인 것을 확인했다(`mfo/run baseline-check`).**

### 9-1. `mgmt` — 관리 기본 설정 값

```yaml
mgmt:
  mode: manage
  central: 10.255.0.10
  sites:
    A: { server: 10.255.1.10, ntp: 10.255.1.1 }
    B: { server: 10.255.2.10, ntp: 10.255.2.1 }
  accounts: { admin: admin, mfo: mfo, zabbix: zabbix }
```

| 항목 | 장비에 들어가는 곳 |
|---|---|
| `central` | SNMP · SSH 허용 ACL, syslog 받는 곳 |
| `sites.X.server` | 그 사이트 서버(Zabbix proxy · MFO 컨트롤러): SNMP · SSH 허용, 트랩 · syslog |
| `sites.X.ntp` | `ntp server` (존 관리 라우터 .1) |
| `accounts` | `mfo` = 쓰기(network-admin), `zabbix` = 관제 전용 읽기(커스텀 Role MON-RO: 읽기 + `show boot` · `show running-config`) |

접속 경로(관리 IP · 기본 경로 · admin · SSH)는 Day-0 몫이라 여기 없다 → 자동화가 스스로 접속을 끊지 않는다.

### 9-2. `multisite` — 사이트 간 BGW (감시)

```yaml
multisite:
  mode: watch
  bgws:
    A-BGW-1:
      site_id: 1
      options: [delay-restore time 300]   # dci-advertise-pip 는 12/03 뺌
      vip: 172.17.1.200
      vip_if: loopback100
      fabric_ifs: [Ethernet1/1]
      dci_ifs: {Ethernet1/3: 172.19.0.0/31, Ethernet1/4: 172.19.0.2/31}
      peers:
        172.16.2.61: {as: 65002, fabric_external: true, multihop: 5}
        172.19.0.1: {as: 65100}
        172.19.0.3: {as: 65100}
    B-BGW-1: { ... 같은 모양, site_id 2, vip 172.17.2.200,
               evpn_filter: {A: EVPN-SITE-A, B: EVPN-SITE-B} ... }   # 12/03: 이 BGW 만 경로 필터가 있음
```

| 항목 | 장비 설정 |
|---|---|
| `site_id` · `options` | `evpn multisite border-gateway <id>` 와 그 아래 `delay-restore time 300` (`dci-advertise-pip` 는 12/03 장비·기준선 모두 뺌) |
| `vip` · `vip_if` | 사이트 공용 VIP 루프백, `nve1` 의 `multisite border-gateway interface` |
| `fabric_ifs` | 스파인 쪽 포트 `evpn multisite fabric-tracking` |
| `dci_ifs` | DCI 라우터 쪽 포트 주소 + `evpn multisite dci-tracking` |
| `peers` | 상대 BGW(`peer-type fabric-external`, `ebgp-multihop 5`) + DCI 라우터 eBGP(AS 65100) |

### 9-3. `underlay` — 언더레이 핵심 (감시)

```yaml
underlay:
  mode: watch
  devices:
    A-OLD-LF-1:                         # 1세대 F&L 리프
      loopback0: 172.16.1.51            # BGP · OSPF ID
      loopback1: 172.17.1.51 172.17.1.104   # VTEP (두 번째 = vPC 공용 VTEP)
      area: 1
      pim: true
      ospf: UNDERLAY id 172.16.1.51
      vtep_src: loopback1
      links: {Ethernet1/1: 172.18.1.33/31, Ethernet1/2: 172.18.1.41/31, Vlan3901: 172.21.1.38/31}
      pim_global:
        - ip pim rp-address 172.16.1.250 group-list 239.1.0.0/16
    B-SP-1:                             # Site B 스파인 (EVPN RR)
      loopback0: 172.16.2.21
      area: 0
      ospf: UNDERLAY id 172.16.2.21
      bgp: 65002 id 172.16.2.21
      links: {Ethernet1/1: 172.18.2.0/31, ... Ethernet1/6: 172.18.2.20/31}
      evpn_peers: [172.16.2.41 B-LF-1, 172.16.2.42 B-LF-2, 172.16.2.43 B-LF-3, 172.16.2.51 B-BL-1, 172.16.2.52 B-BL-2, 172.16.2.61 B-BGW-1]
    # … 20대 전부 (파일 약 220줄)
```

| 항목 | 장비 설정 | 점검이 잡는 예 |
|---|---|---|
| `loopback0` · `loopback1` | 루프백 주소 (+ vPC · MLAG 공용 VTEP) | VTEP 주소가 바뀜 |
| `links` | 스파인-리프 P2P(172.18) · 쌍 사이 예비 SVI(172.21) 주소, MTU 9000, OSPF P2P | 링크 주소 · MTU 가 바뀜, **정책에 없는 링크가 생김** |
| `area` · `ospf` · `ospf_networks` | OSPF area, 프로세스 · router-id (Arista 는 network 문) | 링크가 다른 area 로 들어감 |
| `bgp` · `evpn_peers` | 오버레이 iBGP 이웃 (리프 → RR 스파인, 스파인 → 리프) | 이웃이 빠짐, **정책에 없는 이웃이 생김** |
| `vtep_src` | `nve1` / `Vxlan1` 출발지 루프백 | VTEP 출발지 변경 |
| `pim` · `pim_global` | F&L 멀티캐스트 (RP · anycast-RP) | anycast-RP 한 줄이 빠짐 |

### 9-4. 12/02 실제 사고를 이 기준선으로 비교하면

| 사고 시점 백업 | 잡힌 것 |
|---|---|
| A-BGW-1 08:38 (팀원이 콘솔로 다시 만들며 관리 설정이 빠짐) | 관리 **20줄 없음**, `dci-advertise-pip` 없음, 링크 `mtu 9000` 없음 |
| A-BGW-1 10:27 · B-BGW-1 10:30 (`dci-advertise-pip` 넣기 전, 사이트 간 데이터 평면 장애) | 사이트 간 **`dci-advertise-pip` 1줄 없음** |

그때는 관제가 끊기거나 통신이 안 된 뒤에야 알았다. **지금은 1시간 안에 점검이 어느 장비 · 어느 줄인지 알려 준다.** (시험 `mfo/tests/test_baseline.py`, 화면 `evidence/1202/gui/M15_점검_정책기준선_일치.png`)

### 9-5. `edge` — 호스트 포트 보호 (관리, 12/02 Site B 리프 2대 적용)

```yaml
edge:
  mode: manage
  bpduguard: default          # edge 포트 전부에 BPDU guard
  errdisable_recovery: 300    # 막힌 포트는 300초 뒤 자동 복구 (기본값이라 장비 설정엔 줄이 안 보임)
  storm: { broadcast: 1, multicast: 1 }   # 포트 대역 %
  storm_on: [nxos]            # vEOS 는 storm-control 미지원 ("not supported on this hardware platform") → Nexus 에만
  ports:
    B-LF-1: [Ethernet6, Ethernet7, Ethernet8]
    B-LF-2: [Ethernet6, Ethernet7]
```

| 항목 | 장비 설정 (Arista / Nexus) | 막는 것 |
|---|---|---|
| `bpduguard: default` | `spanning-tree edge-port bpduguard default` / `spanning-tree port type edge bpduguard default` | 서버 포트에 스위치 · 브리지가 꽂혀 STP 가 바뀌거나 루프 |
| `errdisable_recovery` | `errdisable recovery cause bpduguard` (+ 300 이 아니면 interval) | 막힌 포트가 계속 막혀 있는 것 |
| `storm` · `storm_on` | 포트마다 `storm-control broadcast/multicast level` (Nexus 는 `action trap` 도) | 한 서버의 브로드캐스트 폭주가 VXLAN 으로 다른 리프 · 사이트까지 퍼짐 |
| `ports` | 호스트 포트 목록 (12/02 백업의 edge · portfast 포트) | — |

적용 전 확인: 5개 포트 모두 받은 BPDU 0. 보더 리프는 외부 포트가 L3 서브인터페이스라 대상 아님 (구상안 `docs/팀협의_1202_호스트포트_보호_구상.md`).

### 9-6. `protect` — 보조 보호 (관리, 12/02 Site B 8대 적용)

```yaml
protect:
  mode: manage
  sites: [B]                  # 12/03 Site A 추가 → [B, A]
  session_timeout: 10
  copp: strict
  bgw_max_prefix: { dci: 100, bgw: 1000, threshold: 80, restart: 5 }
```

| 항목 | 장비 설정 | 막는 것 | 12/02 근거 |
|---|---|---|---|
| `session_timeout` | Nexus `line vty / exec-timeout 10`, Arista `management ssh / idle-timeout 10` | 열어 두고 잊은 관리 SSH | 기본값: Nexus 30분, Arista 무제한(0) |
| `copp` | Nexus `copp profile strict` | 제어 평면(CPU)으로 오는 트래픽 폭주. 지금 값이 기준선 → 누가 바꾸면 드리프트 | 장비 기본값이 이미 strict |
| `bgw_max_prefix` | BGW `neighbor <DCI> / address-family ipv4 unicast / maximum-prefix 100 80 restart 5`, `neighbor <상대 BGW> / address-family l2vpn evpn / maximum-prefix 1000 80 restart 5` | 상대 사이트 · DCI 실수로 경로가 쏟아져 BGW 가 넘침. 80% 에서 경고 로그, 넘으면 끊고 5분 뒤 재연결 | 실제 받는 경로 DCI 3개, 상대 BGW 4~8개 → 넉넉한 상한. 넣을 때 세션 안 끊김 확인 |

**EVPN 중복 MAC 감지**(같은 MAC 이 양 사이트를 오가는 것)는 장비 기본값(180초 안 5회 이동)이라 설정 파일에 안 보인다. 그래서 정책이 아니라 **Zabbix 구성 준수 항목**(`mfo.cfg.dupmac`, 5분마다 `show running-config all`)이 켜져 있는지 보고, 꺼지면 경고한다. Arista 4대 = 켜짐, Nexus 9000v 는 해당 설정이 없어 "확인 안 함".

**넣지 않은 것과 이유**: 로그인 실패 잠금(SSH 를 사이트 서버 · 중앙에서만 받아 대입 경로가 이미 막혀 있고, Arista 잠금은 사용자 단위라 자동화 계정 `mfo` 가 잠길 위험), telnet 끄기(두 벤더 모두 기본으로 꺼져 있음), 라우팅 인증(양쪽 동시 적용 · 세션 재연결 필요 → 추후 과제, 관리망 라우터 먼저).

### 9-7. `os` — OS 이미지 기준선 (감시, 12/02)

```yaml
os:
  mode: watch
  standard:
    nxos: [nxos64-cs-lite.10.3.8.M.bin, nxos64-cs.10.2.4.M.bin]
    eos: [EOS-4.29.2F]
  devices:
    A-SSP-1: nxos64-cs.10.2.4.M.bin
    B-LF-1: EOS-4.29.2F
    # … 20대
```

| 항목 | 장비에서 읽는 곳 | 점검이 잡는 것 |
|---|---|---|
| `devices` | Nexus `boot nxos bootflash:/<파일>` 줄, Arista 백업 첫 줄 `! device: <이름> (vEOS-lab, EOS-<버전>)` | 이미지가 바뀜 (업그레이드 · 잘못된 boot 변수) → "다름" |
| `standard` | — | 표준 목록에 없는 이미지 → "표준 이미지 아님" |

- 12/02: Nexus 두 종류(10.2.4 = BGW · 1세대 스파인, 10.3.8-lite = 그 밖), Arista 4.29.2F 하나.
- 업그레이드는 사람이 하고 여기 값을 바꾼다 (MFO 는 OS 를 바꾸지 않음). 12/02 B-BGW-1 boot 변수 사고(loader)는 Zabbix "부팅 실패 위험"이 따로 잡음.

### 9-8. 정책 → 문서 자동 생성 (12/02)

`mfo/run docs` 가 정책의 underlay · multisite · edge · protect · os 절로 **배선표 · 루프백 표 · 오버레이 BGP 이웃 · 사이트 간 · 보호 설정** 문서(`docs/정책_자동생성_배선표.md`)를 만든다. 문서를 손으로 고치지 않고 정책 기준선을 바꾼 뒤 다시 생성 → 설계 문서와 장비가 어긋나지 않는다. 12/02 생성 때 Site A 1세대에서 **주소는 있는데 맞은편 장비가 없는 포트 12개**(축소 토폴로지에서 만들지 않은 2번 스파인 · 3·4번 리프 쪽, 정리 계획 `docs/정리_1202_SiteA_맞은편없는포트.md`)가 드러났다.

### 9-9. 기준선을 바꾸고 싶을 때

- 구성을 일부러 바꿨으면(예: 링크 추가) **이 파일의 기준선도 같이 바꾼다** = 변경 승인 기록이 git 에 남는다.
- 여러 대를 한꺼번에 바꿨으면 `mfo/run baseline-import <백업 폴더>` 로 다시 뽑아 바꾼 부분만 붙인다.

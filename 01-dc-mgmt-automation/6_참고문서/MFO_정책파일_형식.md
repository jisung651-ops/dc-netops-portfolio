# MFO 정책 파일 형식

> 테넌트를 MFO로 관리하려면 테넌트 정보를 정해진 형식의 파일 하나(`tenants.yml`)에 적어야 합니다.

---

## 2. 생김새 (한 테넌트 예시)

```yaml
defaults:
  rt_asn: 65000                      # RT = 65000:<VNI>
  rd: manual                         # VRF RD = Arista <Lo0>:<L3 VNI> / Nexus auto, L2 RD = auto (11/30)
  anycast_gw_mac: "0000.2222.3333"

tenants:
  - name: TN-INTERLINK
    description: 사이트 간 확장
    l3vni: 50301
    l3vni_vlan: 3301                 # Nexus 전용 (L3 VNI용 VLAN)
    l3_multisite: true               # 양 사이트 BGW에 이 VRF를 넣어 사이트 간 L3 허용
    external: false                  # true면 보더 리프에 이 VRF를 넣음 (외부망 연결용)
    networks:
      - { name: INTERLINK-SVC, vlan: 310, vni: 10310, gw: {A: 10.3.1.1/24, B: 10.3.2.1/24}, sites: [A, B], bgw_l2: true }
```

전체 파일: `lab5_final_project/mfo/policy/tenants.yml` (테넌트 3개)

---

## 3. 항목 설명

| 항목 | 뜻 | 예 |
|---|---|---|
| `name` | 테넌트(VRF) 이름 | TN-WEB |
| `l3vni` | 테넌트 L3 VNI | 50201 |
| `l3vni_vlan` | L3 VNI용 VLAN (Nexus만 필요) | 3201 |
| `l3_multisite` | `true`면 양 사이트 BGW에 이 VRF를 넣음 → 사이트 간 라우팅 가능 | 확장 테넌트만 true |
| `external` | `true`면 그 사이트 **보더 리프**에 이 VRF를 넣음 (외부망과 L3 연결용) | TN-INTRA, TN-WEB |
| `networks.name` | 네트워크 이름 (장비 VLAN 이름으로도 씀) | WEB-SVC |
| `networks.vlan` / `vni` | VLAN과 L2 VNI | 210 / 10210 |
| `tenants.handoff` | (선택) `manual` = Site A BVTEP ↔ A-BGW 핸드오프를 구축 담당이 손으로 만든 테넌트 → MFO 가 핸드오프(서브인터페이스·eBGP)를 만들지 않음. 비우면 MFO 가 규칙대로 만듦: 태그 = L3 VNI 용 VLAN, 주소 172.20.1.<8×(L3 VNI 끝 두 자리−1)+base>/31 (12/01) | TN-INTERLINK: `manual` |
| `networks.gw` | Anycast 게이트웨이 주소. 모든 리프가 같은 값을 가짐. **사이트마다 서브넷이 다르면 `{A: .., B: ..}`** — 이때 L2 는 사이트 안에서만, 사이트 간은 BGW·DCI 를 거치는 L3 (BGW 에 multisite 복제 줄을 안 넣음, 12/01) | 10.2.210.1/24 · `{A: 10.3.1.1/24, B: 10.3.2.1/24}` |
| `networks.bgw_l2` | (선택, 12/02) `true` = **BGW 에도 이 L2 VNI 를 둠** (사이트 간 확장은 안 함, multisite 복제 줄 없음). Nexus 9000v BGW 는 패브릭 쪽으로도 자기 PIP 로 보내는데, 리프는 BGW 의 L2 VNI 광고로만 그 PIP 를 피어로 앎 → 연동 테넌트에 하나는 필요. 12/02 이 L2 를 '정책에 없음'으로 지웠다가 사이트 간 호스트 통신이 끊겨 되돌림 | INTERLINK-SVC: `true` |
| **`networks.sites`** | **이 네트워크를 만들 사이트** | 아래 표 |

**확장과 로컬은 `sites` 하나로 표현합니다.**

| `sites` | 의미 | 들어가는 곳 |
|---|---|---|
| `[A]` 또는 `[B]` | **로컬** | 그 사이트 리프에만. BGW에는 넣지 않음 |
| `[A, B]` | **확장** (사이트 간 L2) | 양 사이트 리프 + 양 BGW |

> 확장하지 않는 네트워크를 두 사이트에 같은 대역으로 만들면 같은 서브넷이 L2 연결 없이 두 곳에 생겨 통신이 꼬입니다. 그래서 로컬 네트워크는 **한 사이트에만** 둡니다.

**장비 역할별로 들어가는 것**

| 역할 | 장비 (2차 토폴로지) | 들어가는 것 |
|---|---|---|
| 리프 | A-OLD-LF-3·4, A-NEW-LF-1~4, B-LF-1·2 | 자기 사이트 테넌트의 VRF + 네트워크 + 게이트웨이 |
| 보더 리프 | A-BL-1·2, B-BL-1·2 | `external: true` 테넌트의 **VRF만** (서버 네트워크·게이트웨이 없음). EXT 라우터와의 L3 연결은 구축·EXTERNAL 담당 |
| BGW | A-BGW-1, B-BGW-1 | `l3_multisite` 테넌트 VRF + 확장 네트워크 L2 VNI (게이트웨이 없음) |
| BGW (필터 있는 것) | B-BGW-1 | L3 확장 네트워크(사이트별 `gw`) 대역 줄 `ip prefix-list <사이트 목록> seq <L2 VNI> permit <대역>`. 목록 이름은 `multisite.bgws.<BGW>.evpn_filter: {A: EVPN-SITE-A, B: EVPN-SITE-B}`. route-map 틀과 0.0.0.0/0 줄은 BGW/DCI 담당 (12/03) |
| 스파인 | 나머지 | 테넌트 설정 없음 |

| 테넌트 (임시 이름) | 리프 | 보더 리프 | BGW |
|---|---|---|---|
| TN-INTRA (A 로컬) | Site A | Site A | — |
| TN-WEB (B 로컬) | Site B | Site B | — |
| TN-INTERLINK (확장) | Site A·B | — (지금은 외부 접속 없음) | 양쪽 |

---

## 4. 번호 규칙 (입력 화면에서 자동 계산)

| 값 | 규칙 | 예 |
|---|---|---|
| L3 VNI | Site A 로컬 `501xx`, Site B 로컬 `502xx`, **사이트 간 확장 `503xx`** | TN-INTRA 50101, TN-WEB 50201, TN-INTERLINK 50301 |
| L3 VNI용 VLAN | `3000 + L3 VNI 끝 세 자리` | 50101 → 3101 |
| L2 VNI | `10000 + VLAN` | VLAN 110 → 10110 |
| RT | `65000:<VNI>` (L2·L3 모두) | 10110 → 65000:10110 |

---

## 5. 이 파일에 없는 것 (각 담당자 영역)

- 언더레이(OSPF), BGP EVPN 이웃, VTEP 기본 설정 → Site A·B 구축 담당 (각자 사이트)
- 보더 리프 ↔ EXT 라우터 L3 연결 (링크, 서브인터페이스, **eBGP: A 65001 ↔ EXT-A 65011, B 65002 ↔ EXT-B 65012**) → Site A·B 구축 담당 + EXTERNAL 담당 (수동). 드리프트 점검에서 eBGP 이웃 줄은 비교하지 않음
- BGW 기반 설정, DCI → DCI 담당
- 방화벽 정책 → EXTERNAL 담당
- 테넌트끼리는 통신하지 않으므로 Route Leaking 없음 (`acls`도 비워 둠)

---

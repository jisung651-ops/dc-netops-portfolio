# 8-36 PBR 서비스 그래프 ↔ 진짜 APIC

`policy/aci.yml` 의 TN-3TIER `service_graphs: fw-web-app` (web-to-app 계약을 방화벽 10.2.249.10 으로) 를 APIC 서비스 그래프로 배포. 장치는 관리하지 않는(unmanaged) GoTo 방화벽 1대, one-arm (서비스 BD T3-SVC). 리프 배치는 8-6 과 같은 eth1/40.

서비스 쪽 객체 39개 · 배포부터 확인까지 33초

## 리프 redirect 규칙

리프 101: redir 2줄
- `app → web` tcp (출발 8080) · redir · 계약 LAB8-TN-3TIER:web-to-app
- `web → app` tcp/8080 · redir · 계약 LAB8-TN-3TIER:web-to-app

리프 102: redir 2줄
- `app → web` tcp (출발 8080) · redir · 계약 LAB8-TN-3TIER:web-to-app
- `web → app` tcp/8080 · redir · 계약 LAB8-TN-3TIER:web-to-app

## 리프 규칙 전체 (리프 101, TN-3TIER)

| 출발 | 도착 | 필터 | 동작 |
|---|---|---|---|
| any | any | any | deny,log |
| any | any | icmp | permit |
| any | any | arp | permit |
| any | (pcTag 15) | any | deny,log |
| 49155 | web | tcp (출발 8080) | permit |
| app | db | tcp/3306 | permit |
| app | web | tcp (출발 8080) | redir |
| db | app | tcp (출발 3306) | permit |
| web | app | tcp/8080 | redir |
| 49155 | app | any | permit |
| any | BD:T3-APP | any | permit |
| any | BD:T3-DB | any | permit |
| any | BD:T3-SVC | any | permit |
| any | BD:T3-WEB | any | permit |

읽는 법: `49155` 는 APIC 가 서비스 노드(방화벽 커넥터)에 붙인 숨은 EPG(shadow EPG)의 pcTag. 방화벽에서 나온 패킷이 web · app 으로 가도록 permit 이 따로 생긴다. redir 두 줄은 lab8 compile 이 기대한 것(web → app tcp/8080 과 돌아오는 길 모두 방화벽)과 같다.

## 목적지 · 그래프 상태

- 목적지 리프 101: 10.2.249.10 00:50:56:AA:BB:01 상태 disabled
- 목적지 리프 102: 10.2.249.10 00:50:56:AA:BB:01 상태 disabled
- 그래프 인스턴스 `ctx-TN-3TIER]` configSt=applied
- 노드 인스턴스 1개

시뮬레이터라 데이터 평면이 없어 목적지 operSt 는 disabled, 그래프 인스턴스는 ID 할당 폴트(F0758 등)가 남는다. 그래도 정책 해석 결과인 리프 redir 규칙은 만들어진다.

## 폴트

- F0523 (minor) Configuration failed for EPG app due to BD IDs Not Allocated
- F0523 (minor) Configuration failed for EPG db due to BD IDs Not Allocated
- F0523 (minor) Configuration failed for EPG web due to BD IDs Not Allocated,Context IDs Not Allocated
- F0758 (minor) Service graph  for tenant LAB8-TN-3TIER could not be instantiated. Info: Unable to allocate ID for FabricEncap or unable to associate ESG to this graphInst:  Te
- F0759 (minor) Service graph  for tenant LAB8-TN-3TIER could not be instantiated. Function node N1 configuration is invalid.
- F0764 (minor) L4-L7 Devices configuration T3-FW for tenant LAB8-TN-3TIER is invalid.
- F0772 (minor) LIf configuration one-arm for L4-L7 Devices T3-FW for tenant LAB8-TN-3TIER is invalid.
- F0951 (cleared) Failed to form relation to MO epRPol-default of class fvEpRetPol in context 
- F0953 (cleared) Failed to form relation to MO snPol-default of class igmpSnoopPol in context 
- F0960 (cleared) Failed to form relation to MO bgpCtxP-default of class bgpCtxPol in context 
- F0963 (cleared) Failed to form relation to MO epRPol-default of class fvEpRetPol in context 
- F0964 (cleared) Failed to form relation to MO ospfCtxP-default of class ospfCtxPol in context 
- F0971 (cleared) Failed to form relation to MO qoscustom-default of class qosCustomPol in context 
- F0979 (cleared) Failed to form relation to MO monepg-default of class monEPGPol in context 
- F1534 (cleared) Failed to form relation to MO ndifpol-default of class ndIfPol in context 
- F1678 (cleared) Failed to form relation to MO rttag-default of class l3extRouteTagPol in context 
- F2975 (cleared) Failed to form relation to MO vrfvalidationpol-default of class l3extVrfValidationPol in context 
- F3083 (major) In Tenant LAB8-TN-3TIER, 10.193.101.40 is detected on multiple MACs (Context: 2686976. First 3 fvCEps: uni/tn-LAB8-TN-3TIER/ap-AP-TN-3TIER/epg-app/cep-42:3D:BE:
- F3083 (major) In Tenant LAB8-TN-3TIER, 10.193.102.40 is detected on multiple MACs (Context: 2686976. First 3 fvCEps: uni/tn-LAB8-TN-3TIER/ap-AP-TN-3TIER/epg-web/cep-43:3D:BE:
- F3083 (major) In Tenant LAB8-TN-3TIER, 2222::65:28 is detected on multiple MACs (Context: 2686976. First 3 fvCEps: uni/tn-LAB8-TN-3TIER/ap-AP-TN-3TIER/epg-app/cep-42:3D:BE:C4
- F3083 (major) In Tenant LAB8-TN-3TIER, 2222::66:28 is detected on multiple MACs (Context: 2686976. First 3 fvCEps: uni/tn-LAB8-TN-3TIER/ap-AP-TN-3TIER/epg-web/cep-43:3D:BE:C4
- F3302 (cleared) Failed to form relation to MO mldsnoopPol-default of class mldSnoopPol in context 

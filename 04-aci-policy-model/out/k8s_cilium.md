# 8-15 쿠버네티스 Cilium 마이크로세그멘테이션 (lab8 정책 그대로)

서버 B kind 클러스터 `l8` (노드 1대, Kubernetes 1.38 · Cilium 1.20.6 · Hubble). `python tools/k8s_cilium.py test`

## ACI → 쿠버네티스 맞대응 (`lib/render_k8s.py`)
| ACI | 쿠버네티스 / Cilium |
|---|---|
| 테넌트 | 네임스페이스 (`tn-3tier`) |
| EPG | 파드 라벨 `epg=web` (Cilium 은 라벨 묶음마다 보안 ID 를 붙여 IP 대신 ID 로 판단) |
| 계약 (provider 쪽) | `CiliumNetworkPolicy` ingress `fromEndpoints epg=<consumer>` + `toPorts` / `icmps` |
| vzAny | 네임스페이스 안 모든 EPG 를 consumer 로 풀어서 |
| 같은 EPG 안 허용 | `fromEndpoints epg=<자기>` |
| 외부 EPG | `fromEntities: world` (0.0.0.0/0) 또는 `fromCIDRSet` |
| whitelist | EPG 마다 정책이 하나씩 걸려 있어 그 파드는 기본 차단 |
| 응답 방향 | eBPF conntrack (상태 기반) — 역방향 규칙 불필요 |
| 서비스 그래프 (PBR) | 범위 밖 (서비스 메시·Cilium Envoy 로 따로) |

매니페스트: `out/k8s/tn-3tier.yaml`, `out/k8s/tn-daehan-pay.yaml` (정책 파일에서 생성, 손 수정 안 함)

## 결과
| 단계 | 결과 |
|---|---|
| 정책 없이 | 32/32 통함 |
| 정책 적용 | **32/32 기대값 일치** (기대값은 `compile.allowed` 로 계산, 적지 않음) |

| 테넌트 | 출발 → 도착 | 서비스 | 기대 | 실측 | 근거 |
|---|---|---|---|---|---|
| TN-3TIER | web → app | tcp/80 | 차단 | 막힘 | — |
| TN-3TIER | web → app | tcp/3306 | 차단 | 막힘 | — |
| TN-3TIER | web → app | tcp/8080 | 허용 | 통함 | web-to-app |
| TN-3TIER | web → app | icmp | 허용 | 통함 | any-icmp |
| TN-3TIER | web → db | tcp/80 | 차단 | 막힘 | — |
| TN-3TIER | web → db | tcp/3306 | 차단 | 막힘 | — |
| TN-3TIER | web → db | tcp/8080 | 차단 | 막힘 | — |
| TN-3TIER | web → db | icmp | 허용 | 통함 | any-icmp |
| TN-3TIER | app → web | tcp/80 | 차단 | 막힘 | — |
| TN-3TIER | app → web | tcp/3306 | 차단 | 막힘 | — |
| TN-3TIER | app → web | tcp/8080 | 차단 | 막힘 | — |
| TN-3TIER | app → web | icmp | 허용 | 통함 | any-icmp |
| TN-3TIER | app → db | tcp/80 | 차단 | 막힘 | — |
| TN-3TIER | app → db | tcp/3306 | 허용 | 통함 | app-to-db |
| TN-3TIER | app → db | tcp/8080 | 차단 | 막힘 | — |
| TN-3TIER | app → db | icmp | 허용 | 통함 | any-icmp |
| TN-3TIER | db → web | tcp/80 | 차단 | 막힘 | — |
| TN-3TIER | db → web | tcp/3306 | 차단 | 막힘 | — |
| TN-3TIER | db → web | tcp/8080 | 차단 | 막힘 | — |
| TN-3TIER | db → web | icmp | 허용 | 통함 | any-icmp |
| TN-3TIER | db → app | tcp/80 | 차단 | 막힘 | — |
| TN-3TIER | db → app | tcp/3306 | 차단 | 막힘 | — |
| TN-3TIER | db → app | tcp/8080 | 차단 | 막힘 | — |
| TN-3TIER | db → app | icmp | 허용 | 통함 | any-icmp |
| TN-DAEHAN-PAY | web → db | tcp/80 | 차단 | 막힘 | — |
| TN-DAEHAN-PAY | web → db | tcp/3306 | 허용 | 통함 | web-to-db |
| TN-DAEHAN-PAY | web → db | tcp/8080 | 차단 | 막힘 | — |
| TN-DAEHAN-PAY | web → db | icmp | 허용 | 통함 | web-to-db |
| TN-DAEHAN-PAY | db → web | tcp/80 | 차단 | 막힘 | — |
| TN-DAEHAN-PAY | db → web | tcp/3306 | 차단 | 막힘 | — |
| TN-DAEHAN-PAY | db → web | tcp/8080 | 차단 | 막힘 | — |
| TN-DAEHAN-PAY | db → web | icmp | 차단 | 막힘 | — |

## Hubble 이 본 차단 (일부)
```
Dec 23 13:55:12.232: tn-daehan-pay/db-1:37460 (ID:18580) <> tn-daehan-pay/web-1:80 (ID:2349) policy-verdict:none INGRESS DENIED (TCP Flags: SYN)
Dec 23 13:55:12.232: tn-daehan-pay/db-1:37460 (ID:18580) <> tn-daehan-pay/web-1:80 (ID:2349) Policy denied DROPPED (TCP Flags: SYN)
Dec 23 13:55:13.925: tn-daehan-pay/db-1:32986 (ID:18580) <> tn-daehan-pay/web-1:3306 (ID:2349) policy-verdict:none INGRESS DENIED (TCP Flags: SYN)
Dec 23 13:55:13.925: tn-daehan-pay/db-1:32986 (ID:18580) <> tn-daehan-pay/web-1:3306 (ID:2349) Policy denied DROPPED (TCP Flags: SYN)
Dec 23 13:55:14.984: tn-daehan-pay/db-1:32986 (ID:18580) <> tn-daehan-pay/web-1:3306 (ID:2349) policy-verdict:none INGRESS DENIED (TCP Flags: SYN)
Dec 23 13:55:14.984: tn-daehan-pay/db-1:32986 (ID:18580) <> tn-daehan-pay/web-1:3306 (ID:2349) Policy denied DROPPED (TCP Flags: SYN)
Dec 23 13:55:16.770: tn-daehan-pay/db-1:35120 (ID:18580) <> tn-daehan-pay/web-1:8080 (ID:2349) policy-verdict:none INGRESS DENIED (TCP Flags: SYN)
Dec 23 13:55:16.770: tn-daehan-pay/db-1:35120 (ID:18580) <> tn-daehan-pay/web-1:8080 (ID:2349) Policy denied DROPPED (TCP Flags: SYN)
Dec 23 13:55:17.801: tn-daehan-pay/db-1:35120 (ID:18580) <> tn-daehan-pay/web-1:8080 (ID:2349) policy-verdict:none INGRESS DENIED (TCP Flags: SYN)
Dec 23 13:55:17.801: tn-daehan-pay/db-1:35120 (ID:18580) <> tn-daehan-pay/web-1:8080 (ID:2349) Policy denied DROPPED (TCP Flags: SYN)
Dec 23 13:55:19.210: tn-daehan-pay/db-1 (ID:18580) <> tn-daehan-pay/web-1 (ID:2349) policy-verdict:none INGRESS DENIED (ICMPv4 EchoRequest)
Dec 23 13:55:19.210: tn-daehan-pay/db-1 (ID:18580) <> tn-daehan-pay/web-1 (ID:2349) Policy denied DROPPED (ICMPv4 EchoRequest)
```

차단마다 출발·도착 파드, 보안 ID, 포트, `Policy denied DROPPED` 가 남는다. 8-8(트래픽으로 계약 추천)은 tcpdump 로 흐름을 모았는데, 쿠버네티스에서는 Hubble 흐름을 그대로 입력으로 쓸 수 있다.


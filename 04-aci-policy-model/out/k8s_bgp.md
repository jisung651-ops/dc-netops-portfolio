# 8-21 쿠버네티스(Cilium)를 BGP 로 EVPN 패브릭에 붙이기

- 서버 A: kind 클러스터 `l8a`(노드 1대, Cilium 1.20.6, BGP Control Plane) + 8-11 리눅스 미니 패브릭
- Cilium 이 PodCIDR 를 eBGP(65010→65000)로 border leaf mh-l3 의 vrf-t 에 광고하고, FRR 이 이를 EVPN type-5 로 l1·l2 에 퍼뜨린다
- 계약 `web-to-api`(tcp 8080 + ping) 하나에서 리프 ACL·border ACL(lib/compile.py)과 CiliumNetworkPolicy(lib/render_k8s.cluster_policies)를 함께 만든다

## 시험 결과 (h1 = web EPG, h2 = db EPG → 파드 api-1)

| 출발 | 서비스 | 계약상 | 정책 없음 | 파드 정책만 | 리프 ACL + 파드 정책 | 막는 곳 (마지막 단계) |
|---|---|---|---|---|---|---|
| h1 (web) | tcp/8080 | 허용 | 통함 | 통함 | 통함 | - |
| h1 (web) | tcp/3306 | 차단 | 통함 | 막힘 | 막힘 | 리프 l1/l2 (web ACL) |
| h1 (web) | icmp | 허용 | 통함 | 통함 | 통함 | - |
| h2 (db) | tcp/8080 | 차단 | 통함 | 막힘 | 막힘 | 리프 l3 (db ACL) |
| h2 (db) | icmp | 차단 | 통함 | 막힘 | 막힘 | 리프 l3 (db ACL) |

- 기대값 일치: 파드 정책만 5/5, 리프 ACL + 파드 정책 5/5

## 파드 정책만 — Hubble 이 파드 앞에서 막은 기록

```
Dec 24 00:38:28.961: 10.10.100.11:40588 (ID:16777218) -> tn-mh/api-1:8080 (ID:61427) to-endpoint FORWARDED (TCP Flags: SYN)
Dec 24 00:38:28.961: 10.10.100.11:40588 (ID:16777218) <- tn-mh/api-1:8080 (ID:61427) to-stack FORWARDED (TCP Flags: SYN, ACK)
Dec 24 00:38:28.961: 10.10.100.11:40588 (ID:16777218) -> tn-mh/api-1:8080 (ID:61427) to-endpoint FORWARDED (TCP Flags: ACK)
Dec 24 00:38:28.961: 10.10.100.11:40588 (ID:16777218) <- tn-mh/api-1:8080 (ID:61427) to-stack FORWARDED (TCP Flags: ACK, FIN)
Dec 24 00:38:28.961: 10.10.100.11:40588 (ID:16777218) -> tn-mh/api-1:8080 (ID:61427) to-endpoint FORWARDED (TCP Flags: ACK, FIN)
Dec 24 00:38:28.962: 10.10.100.11:40588 (ID:16777218) <- tn-mh/api-1:8080 (ID:61427) to-stack FORWARDED (TCP Flags: ACK)
Dec 24 00:38:29.085: 10.10.100.11:41402 (ID:16777218) <> tn-mh/api-1:3306 (ID:61427) Policy denied DROPPED (TCP Flags: SYN)
Dec 24 00:38:30.122: 10.10.100.11:41402 (ID:16777218) <> tn-mh/api-1:3306 (ID:61427) Policy denied DROPPED (TCP Flags: SYN)
Dec 24 00:38:31.542: 10.10.100.11 (ID:16777218) -> tn-mh/api-1 (ID:61427) to-endpoint FORWARDED (ICMPv4 EchoRequest)
Dec 24 00:38:31.542: 10.10.100.11 (ID:16777218) <- tn-mh/api-1 (ID:61427) to-stack FORWARDED (ICMPv4 EchoReply)
Dec 24 00:38:32.658: 10.10.200.12:33512 (world) <> tn-mh/api-1:8080 (ID:61427) Policy denied DROPPED (TCP Flags: SYN)
Dec 24 00:38:33.706: 10.10.200.12:33512 (world) <> tn-mh/api-1:8080 (ID:61427) Policy denied DROPPED (TCP Flags: SYN)
Dec 24 00:38:35.080: 10.10.200.12 (world) <> tn-mh/api-1 (ID:61427) Policy denied DROPPED (ICMPv4 EchoRequest)
Dec 24 00:38:36.139: 10.10.200.12 (world) <> tn-mh/api-1 (ID:61427) Policy denied DROPPED (ICMPv4 EchoRequest)
```

## 리프 ACL + 파드 정책 — Hubble 기록 (리프가 먼저 막으면 여기 안 남음)

```
Dec 24 00:38:48.965: 10.10.100.11:42258 (ID:16777218) -> tn-mh/api-1:8080 (ID:61427) to-endpoint FORWARDED (TCP Flags: SYN)
Dec 24 00:38:48.965: 10.10.100.11:42258 (ID:16777218) <- tn-mh/api-1:8080 (ID:61427) to-stack FORWARDED (TCP Flags: SYN, ACK)
Dec 24 00:38:48.966: 10.10.100.11:42258 (ID:16777218) -> tn-mh/api-1:8080 (ID:61427) to-endpoint FORWARDED (TCP Flags: ACK)
Dec 24 00:38:48.966: 10.10.100.11:42258 (ID:16777218) <- tn-mh/api-1:8080 (ID:61427) to-stack FORWARDED (TCP Flags: ACK, FIN)
Dec 24 00:38:48.967: 10.10.100.11:42258 (ID:16777218) -> tn-mh/api-1:8080 (ID:61427) to-endpoint FORWARDED (TCP Flags: ACK, FIN)
Dec 24 00:38:48.967: 10.10.100.11:42258 (ID:16777218) <- tn-mh/api-1:8080 (ID:61427) to-stack FORWARDED (TCP Flags: ACK)
Dec 24 00:38:51.474: 10.10.100.11 (ID:16777218) -> tn-mh/api-1 (ID:61427) to-endpoint FORWARDED (ICMPv4 EchoRequest)
Dec 24 00:38:51.474: 10.10.100.11 (ID:16777218) <- tn-mh/api-1 (ID:61427) to-stack FORWARDED (ICMPv4 EchoReply)
```

## 리프 ACL 차단 카운터 (리프 ACL + 파드 정책 단계)

```
l2|2|0.0.0.0/0→0.0.0.0/0 /* whitelist
l3|4|0.0.0.0/0→0.0.0.0/0 /* whitelist
```

## 경로 (h1 → 파드)

```
파드 IP 10.244.0.244
h1 → 파드 ping TTL: ttl=61  (64 에서 줄어든 만큼 라우팅 홉: l1 · l3 · 노드)
--- l1 (web 리프): 파드 대역은 EVPN type-5, 다음 홉 l3 VTEP
  Known via "bgp", distance 200, metric 0, vrf vrf-t, best
  * 10.250.255.3, via br5000 onlink, weight 1
--- l3 (border): Cilium 이 eBGP 로 광고, 다음 홉 노드
  Known via "bgp", distance 20, metric 0, vrf vrf-t, best
  * 172.18.0.2, via k8s0, weight 1
--- Cilium 쪽
Node                Local AS   Peer AS   Peer Address   Session State   Uptime   Family         Received   Advertised
l8a-control-plane   65010      65000     172.18.0.250   established     4m6s     ipv4/unicast   6          1    
Node                VRouter   Peer           Prefix          NextHop      Age    Attrs
l8a-control-plane   65010     172.18.0.250   10.244.0.0/24   172.18.0.2   4m9s   [{Origin: i} {AsPath: 65010} {Nexthop: 172.18.0.2}]
```

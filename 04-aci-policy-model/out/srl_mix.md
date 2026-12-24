# 1-C 섞인 패브릭 — SR Linux 리프 + FRR 리프, 같은 EVPN · 같은 정책

| 항목 | 값 |
|---|---|
| 스파인 · 리프 | s1 · l1 = SR Linux 26.7.2, f2 = FRR 10.7.1 (공식 컨테이너) + 리눅스 bridge · VXLAN · VRF |
| 맞춘 것 | VNI 10100 · 10200 · L3VNI 50900, RT 65000:VNI (FRR 자동 RT 는 local-as 가 아니라 본 AS 65104 로 만들어져 SR Linux 가 안 받음 → FRR 에 RT 명시), Anycast GW MAC 00:00:5e:00:01:01 |
| ACL | l1 = `render_srl` (IRB input), f2 = `render_host.iptables_stateless` (SVI br100 · br200) — 둘 다 `compile.leaf_rules` |
| 결과 | ACL 없음 7/7 통함 → 적용 **7/7 정책과 일치**, 1500바이트 DF ping 통함 |
| 함정 1 | 조용한 호스트: FRR 은 커널 이웃(ARP) 항목이 있어야 MAC/IP(type-2)를 광고한다. 없으면 SR Linux 는 자기 IRB(같은 Anycast MAC)로 ARP 를 보내고, 응답은 f2 의 같은 MAC 브리지가 먹어 라우팅이 끊긴다 → 시험 전 각 호스트가 게이트웨이 ping (실제 운영이면 ARP 억제·주기적 갱신) |
| 함정 2 | PNET 커널 4.15 는 컨테이너 네임스페이스에 `bridge-nf-call-iptables=1` → 같은 서브넷 L2 프레임까지 `PREROUTING -i br100` 에 걸려 h1→h3 가 막힘 → f2 네임스페이스에서만 0 (값이 네임스페이스별이라 다른 랩 영향 없음) |

| 흐름 | 서비스 | 설명 | 기대 | ACL 없음 | ACL 적용 |
|---|---|---|---|---|---|
| h1→h2 | tcp/3306 | web(SR Linux l1) → db(FRR f2) 계약 | 허용 | 통함 | 통함 ✓ |
| h1→h2 | tcp/22 | web(l1) → db(f2) 계약 밖 | 차단 | 통함 | 막힘 ✓ |
| h2→h1 | tcp/22 | db(f2) → web(l1) 계약 없음 | 차단 | 통함 | 막힘 ✓ |
| h1→h3 | tcp/22 | web(l1) → web(f2) 같은 서브넷 L2 (SR Linux ↔ FRR VXLAN) | 허용 | 통함 | 통함 ✓ |
| h3→h2 | tcp/3306 | web(f2) → db(f2) 같은 리프 FRR 안 (계약) | 허용 | 통함 | 통함 ✓ |
| h2→h3 | tcp/3306 | db(f2) → web(f2) 같은 리프 FRR 안 (계약 없음) | 차단 | 통함 | 막힘 ✓ |
| h1→h2 | icmp | web → db ping (계약) | 허용 | 통함 | 통함 ✓ |

## FRR 리프 iptables 카운터 (0 아닌 줄)

```
2      168 ACCEPT     icmp --  *      *       10.10.200.0/24       10.10.200.1          icmptype 8 /* 자기 게이트웨이 */
7      386 ACCEPT     tcp  --  *      *       10.10.200.0/24       10.10.100.0/24       tcp spt:3306 /* web-to-db 응답 → web */
4     3168 ACCEPT     icmp --  *      *       10.10.200.0/24       10.10.100.0/24       icmptype 0 /* web-to-db 응답 → web */
4      240 DROP       all  --  *      *       0.0.0.0/0            10.10.100.0/24       /* VRF 안 다른 EPG (계약 없음) */
2      168 ACCEPT     icmp --  *      *       10.10.100.0/24       10.10.100.1          icmptype 8 /* 자기 게이트웨이 */
4      204 ACCEPT     tcp  --  *      *       10.10.100.0/24       10.10.200.0/24       tcp dpt:3306 /* web-to-db → db */
```

"""lab8 리프 ACL 규칙 → XDP(eBPF) C 프로그램 (8-23).

compile.leaf_rules 가 만든 규칙 목록(iptables·스위치 ACL 과 같은 것)을 if 문으로 그대로 옮긴다.
  - 리프의 호스트 포트(브리지 들어가기 전)에 붙인다 → skb 를 만들기 전에 버림
  - SVI ACL 과 의미를 맞추려고 목적지 MAC 이 Anycast 게이트웨이 MAC 인 프레임(= 라우팅될 것)만 검사, 같은 서브넷 L2 는 통과
  - 규칙마다 PERCPU 카운터 (bpftool map dump 로 읽음) — 스위치 ACL 의 per-entry 카운터 자리
  - 무상태: 응답 허용 규칙(sport)도 규칙 목록에 이미 있다
"""
import ipaddress

ICMP = {"echo": 8, "echo-reply": 0}
PROTO = {"tcp": 6, "udp": 17, "icmp": 1}


def _net(a):
    if a in (None, "any", "0.0.0.0/0"):
        return None
    n = ipaddress.ip_network(a, strict=False)
    return int(n.network_address), int(n.netmask)


def _cond(r):
    c = []
    for key, var in (("src", "s"), ("dst", "d")):
        n = _net(r[key])
        if n:
            c.append(f"(({var} & 0x{n[1]:08x}) == 0x{n[0]:08x})")
    if r["proto"] != "ip":
        c.append(f"p == {PROTO[r['proto']]}")
    for key, var in (("sport", "sp"), ("dport", "dp")):
        pr = r.get(key)
        if pr:
            lo, hi = pr
            c.append(f"{var} == {lo}" if lo == hi else f"({var} >= {lo} && {var} <= {hi})")
    if r["proto"] == "icmp" and r.get("icmp"):
        c.append(f"it == {ICMP[r['icmp']]}")
    return " && ".join(c) or "1"


def xdp_c(rules, name, gw_mac):
    """규칙 목록 → C 소스. 마지막 규칙(deny any any)까지 그대로 옮기고, 그래도 안 걸리면 통과."""
    mac = ", ".join(f"0x{x}" for x in gw_mac.lower().split(":"))
    L = [f"/* lab8 {name} — 생성: lib/render_xdp.py (손으로 고치지 말 것). 규칙 {len(rules)}개 */",
         "#include <linux/bpf.h>", "#include <linux/if_ether.h>", "#include <linux/ip.h>", "#include <linux/in.h>",
         "#include <linux/tcp.h>", "#include <linux/udp.h>",
         "#include <bpf/bpf_helpers.h>", "#include <bpf/bpf_endian.h>", "",
         "struct {", "    __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);", f"    __uint(max_entries, {len(rules) + 1});",
         "    __type(key, __u32);", "    __type(value, __u64);", "} hits SEC(\".maps\");", "",
         "struct l8icmp { __u8 type; __u8 code; __u16 csum; };   /* linux/icmp.h 는 glibc 헤더를 끌어와 BPF 대상에서 깨짐 */", "",
         "static __always_inline void hit(__u32 i) { __u64 *v = bpf_map_lookup_elem(&hits, &i); if (v) *v += 1; }", "",
         f"static const unsigned char gw[6] = {{{mac}}};", "",
         "SEC(\"xdp\")", f"int {name.replace('-', '_').lower()}(struct xdp_md *ctx)", "{",
         "    void *data = (void *)(long)ctx->data, *end = (void *)(long)ctx->data_end;",
         "    struct ethhdr *eth = data;",
         "    if ((void *)(eth + 1) > end) return XDP_PASS;",
         "    if (eth->h_proto != bpf_htons(ETH_P_IP)) return XDP_PASS;          /* ARP 등 */",
         "    for (int k = 0; k < 6; k++) if (eth->h_dest[k] != gw[k]) return XDP_PASS;   /* 같은 서브넷 L2 = SVI ACL 대상 아님 */",
         "    struct iphdr *ip = (void *)(eth + 1);",
         "    if ((void *)(ip + 1) > end) return XDP_PASS;",
         "    __u32 s = bpf_ntohl(ip->saddr), d = bpf_ntohl(ip->daddr);",
         "    __u8 p = ip->protocol, it = 255;",
         "    __u16 sp = 0, dp = 0;",
         "    void *l4 = (void *)ip + ip->ihl * 4;",
         "    if (p == IPPROTO_TCP) { struct tcphdr *t = l4; if ((void *)(t + 1) > end) return XDP_DROP; sp = bpf_ntohs(t->source); dp = bpf_ntohs(t->dest); }",
         "    else if (p == IPPROTO_UDP) { struct udphdr *u = l4; if ((void *)(u + 1) > end) return XDP_DROP; sp = bpf_ntohs(u->source); dp = bpf_ntohs(u->dest); }",
         "    else if (p == IPPROTO_ICMP) { struct l8icmp *c = l4; if ((void *)(c + 1) > end) return XDP_DROP; it = c->type; }",
         ""]
    for i, r in enumerate(rules):
        act = "XDP_PASS" if r["action"] == "permit" else "XDP_DROP"
        L.append(f"    /* {i}: {r['note']} */")
        L.append(f"    if ({_cond(r)}) {{ hit({i}); return {act}; }}")
    L += [f"    hit({len(rules)});", "    return XDP_PASS;", "}", "", "char LICENSE[] SEC(\"license\") = \"GPL\";", ""]
    return "\n".join(L)

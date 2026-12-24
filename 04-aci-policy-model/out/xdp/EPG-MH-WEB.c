/* lab8 EPG-MH-WEB — 생성: lib/render_xdp.py (손으로 고치지 말 것). 규칙 8개 */
#include <linux/bpf.h>
#include <linux/if_ether.h>
#include <linux/ip.h>
#include <linux/in.h>
#include <linux/tcp.h>
#include <linux/udp.h>
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_endian.h>

struct {
    __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
    __uint(max_entries, 9);
    __type(key, __u32);
    __type(value, __u64);
} hits SEC(".maps");

struct l8icmp { __u8 type; __u8 code; __u16 csum; };   /* linux/icmp.h 는 glibc 헤더를 끌어와 BPF 대상에서 깨짐 */

static __always_inline void hit(__u32 i) { __u64 *v = bpf_map_lookup_elem(&hits, &i); if (v) *v += 1; }

static const unsigned char gw[6] = {0x00, 0x00, 0x22, 0x22, 0x33, 0x33};

SEC("xdp")
int epg_mh_web(struct xdp_md *ctx)
{
    void *data = (void *)(long)ctx->data, *end = (void *)(long)ctx->data_end;
    struct ethhdr *eth = data;
    if ((void *)(eth + 1) > end) return XDP_PASS;
    if (eth->h_proto != bpf_htons(ETH_P_IP)) return XDP_PASS;          /* ARP 등 */
    for (int k = 0; k < 6; k++) if (eth->h_dest[k] != gw[k]) return XDP_PASS;   /* 같은 서브넷 L2 = SVI ACL 대상 아님 */
    struct iphdr *ip = (void *)(eth + 1);
    if ((void *)(ip + 1) > end) return XDP_PASS;
    __u32 s = bpf_ntohl(ip->saddr), d = bpf_ntohl(ip->daddr);
    __u8 p = ip->protocol, it = 255;
    __u16 sp = 0, dp = 0;
    void *l4 = (void *)ip + ip->ihl * 4;
    if (p == IPPROTO_TCP) { struct tcphdr *t = l4; if ((void *)(t + 1) > end) return XDP_DROP; sp = bpf_ntohs(t->source); dp = bpf_ntohs(t->dest); }
    else if (p == IPPROTO_UDP) { struct udphdr *u = l4; if ((void *)(u + 1) > end) return XDP_DROP; sp = bpf_ntohs(u->source); dp = bpf_ntohs(u->dest); }
    else if (p == IPPROTO_ICMP) { struct l8icmp *c = l4; if ((void *)(c + 1) > end) return XDP_DROP; it = c->type; }

    /* 0: 자기 게이트웨이 */
    if (((s & 0xffffff00) == 0x0a0a6400) && ((d & 0xffffffff) == 0x0a0a6401) && p == 1 && it == 8) { hit(0); return XDP_PASS; }
    /* 1: web-to-db → db */
    if (((s & 0xffffff00) == 0x0a0a6400) && ((d & 0xffffff00) == 0x0a0ac800) && p == 6 && dp == 3306) { hit(1); return XDP_PASS; }
    /* 2: web-to-db → db */
    if (((s & 0xffffff00) == 0x0a0a6400) && ((d & 0xffffff00) == 0x0a0ac800) && p == 1 && it == 8) { hit(2); return XDP_PASS; }
    /* 3: 자기 서브넷 (SVI 로 올 일 없음) */
    if (((d & 0xffffff00) == 0x0a0a6400)) { hit(3); return XDP_DROP; }
    /* 4: VRF 안 다른 EPG (계약 없음) */
    if (((d & 0xffffff00) == 0x0a0ac800)) { hit(4); return XDP_DROP; }
    /* 5: web-to-api → k8s-api */
    if (((s & 0xffffff00) == 0x0a0a6400) && ((d & 0xffff0000) == 0x0af40000) && p == 6 && dp == 8080) { hit(5); return XDP_PASS; }
    /* 6: web-to-api → k8s-api */
    if (((s & 0xffffff00) == 0x0a0a6400) && ((d & 0xffff0000) == 0x0af40000) && p == 1 && it == 8) { hit(6); return XDP_PASS; }
    /* 7: whitelist 기본 차단 */
    if (1) { hit(7); return XDP_DROP; }
    hit(8);
    return XDP_PASS;
}

char LICENSE[] SEC("license") = "GPL";

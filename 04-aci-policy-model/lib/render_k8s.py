"""lab8 정책 → 쿠버네티스 (Cilium) 마이크로세그멘테이션 (8-15).

ACI 와 맞대응
  테넌트          → 네임스페이스 (소문자)
  EPG             → 파드 라벨 epg=<이름>   (ACI CNI 의 EPG 주석과 같은 자리)
  계약 (provider) → CiliumNetworkPolicy ingress: fromEndpoints epg=<consumer> + toPorts / icmps
  vzAny           → 같은 네임스페이스의 모든 EPG 파드
  같은 EPG 안     → 허용 (ACI 기본)
  외부 EPG        → fromCIDRSet (0.0.0.0/0 은 fromEntities: world)
  whitelist       → EPG 마다 정책을 하나씩 두면 그 파드는 기본 차단(default deny)이 된다
상태 기반(eBPF conntrack)이라 응답 방향 규칙은 필요 없다. 서비스 그래프(PBR)는 이 구현 범위 밖.

8-21 패브릭 밖 클러스터: 외부 EPG 에 `k8s: {namespace, selector}` 가 있으면 그 EPG 는 패브릭에서 보면 L3Out 너머
파드 대역이고, 클러스터 안에서 보면 파드 라벨이다 → cluster_policies() 가 provider 쪽 CNP 를 만든다
(consumer 가 패브릭 EPG 면 그 서브넷을 fromCIDRSet 으로). 같은 계약이 리프 ACL 과 파드 정책 양쪽에서 집행된다.
"""
import ipaddress

import compile as C  # noqa: E402


def ns_name(t):
    return t.lower()


def _rules_for(peer, ents):
    """(proto, (lo,hi)|None) 목록 → ingress 규칙. tcp·udp 는 toPorts, icmp 는 echo-request, ip 는 모두"""
    if any(proto == "ip" for proto, _ in ents):
        return [dict(peer)]
    ports, out = [], []
    for proto, pr in ents:
        if proto in ("tcp", "udp"):
            if pr is None:
                ports.append({"port": "0", "protocol": proto.upper()})
            elif pr[0] == pr[1]:
                ports.append({"port": str(pr[0]), "protocol": proto.upper()})
            else:
                ports.append({"port": str(pr[0]), "endPort": pr[1], "protocol": proto.upper()})
    if ports:
        out.append(dict(peer, toPorts=[{"ports": ports}]))
    if any(proto == "icmp" for proto, _ in ents):
        out.append(dict(peer, icmps=[{"fields": [{"type": 8, "family": "IPv4"}]}]))
    return out


def policies(m, t):
    """테넌트 하나 → CiliumNetworkPolicy dict 목록"""
    ns = ns_name(t)
    out = []
    internal = m.epgs(t, external=False)
    for epg in internal:
        ingress = [{"fromEndpoints": [{"matchLabels": {"epg": epg}}]}]        # 같은 EPG 안
        by_cons = {}
        for p in C.pairs(m, t):
            if p["provider"] == epg:
                by_cons.setdefault(p["consumer"], []).append((p["proto"], p["ports"]))
        for cons, ents in sorted(by_cons.items()):
            if m.is_external(t, cons):
                pfx = m.pol[t]["external_epgs"][cons].get("prefixes") or []
                if any(ipaddress.ip_network(x).prefixlen == 0 for x in pfx):
                    peer = {"fromEntities": ["world"]}
                else:
                    peer = {"fromCIDRSet": [{"cidr": x} for x in pfx]}
            else:
                peer = {"fromEndpoints": [{"matchLabels": {"epg": cons}}]}
            ingress += _rules_for(peer, sorted(set(ents), key=str))
        contracts = sorted({p["contract"] for p in C.pairs(m, t) if p["provider"] == epg})
        out.append({
            "apiVersion": "cilium.io/v2", "kind": "CiliumNetworkPolicy",
            "metadata": {"name": f"epg-{epg}", "namespace": ns,
                         "annotations": {"lab8/contracts": ",".join(contracts) or "(없음 — 같은 EPG 만)"}},
            "spec": {"endpointSelector": {"matchLabels": {"epg": epg}}, "ingress": ingress},
        })
    return out


def manifests(m, tenants=None):
    """네임스페이스 + 정책 (YAML 여러 문서로 합칠 dict 목록)"""
    out = []
    for t in tenants or m.pol:
        if not m.epgs(t, external=False):
            continue
        out.append({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns_name(t), "labels": {"lab8/tenant": t}}})
        out += policies(m, t)
    return out


def cluster_policies(m, t):
    """8-21 외부 EPG(k8s: 표시) → 그 파드들을 지키는 CNP. consumer 가 패브릭 EPG 면 서브넷 CIDR 로."""
    out = []
    for ext, xd in (m.pol[t].get("external_epgs") or {}).items():
        k = xd.get("k8s")
        if not k:
            continue
        ingress, by_cons = [], {}
        for p in C.pairs(m, t):
            if p["provider"] == ext:
                by_cons.setdefault(p["consumer"], []).append((p["proto"], p["ports"]))
        for cons, ents in sorted(by_cons.items()):
            pfx = m.epg_prefixes(t, cons)
            if any(ipaddress.ip_network(x).prefixlen == 0 for x in pfx):
                peer = {"fromEntities": ["world"]}
            else:
                peer = {"fromCIDRSet": [{"cidr": x} for x in pfx]}
            ingress += _rules_for(peer, sorted(set(ents), key=str))
        contracts = sorted({p["contract"] for p in C.pairs(m, t) if p["provider"] == ext})
        out.append({
            "apiVersion": "cilium.io/v2", "kind": "CiliumNetworkPolicy",
            "metadata": {"name": f"epg-{ext}", "namespace": k["namespace"], "annotations": {"lab8/contracts": ",".join(contracts)}},
            "spec": {"endpointSelector": {"matchLabels": dict(k["selector"])}, "ingress": ingress},
        })
    return out

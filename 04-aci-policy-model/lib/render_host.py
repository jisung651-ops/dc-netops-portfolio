"""규칙 → 호스트 분산 방화벽 (iptables-restore · nftables).

ACI 대신 호스트에서 집행하는 마이크로세그멘테이션 (NSX DFW · Cilium 과 같은 자리).
상태 기반이라 응답 트래픽은 conntrack 으로 허용 — provider 쪽 들어오는 방향만 막으면 계약과 같아진다.
"""


def _match(r, ipt=True):
    parts = []
    if r["src"] != "any":
        parts.append(f"-s {r['src']}" if ipt else f"ip saddr {r['src']}")
    if r["dst"] != "any":
        parts.append(f"-d {r['dst']}" if ipt else f"ip daddr {r['dst']}")
    if r["proto"] == "icmp":
        parts.append("-p icmp --icmp-type echo-request" if ipt else "icmp type echo-request")
    elif r["proto"] in ("tcp", "udp"):
        if ipt:
            parts.append(f"-p {r['proto']}")
        if r["dport"]:
            lo, hi = r["dport"]
            parts.append(f"--dport {lo}" if ipt and lo == hi else f"--dport {lo}:{hi}" if ipt else
                         f"{r['proto']} dport {lo}" if lo == hi else f"{r['proto']} dport {lo}-{hi}")
        elif not ipt:
            parts.append(f"meta l4proto {r['proto']}")
    return " ".join(parts)


def iptables(rules, chain, iface):
    """iptables-restore 입력 (filter 표만, --noflush 로 다른 규칙은 그대로)"""
    out = ["*filter", f":{chain} - [0:0]",
           f"-A INPUT -i {iface} -j {chain}",
           f"-A {chain} -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT",
           f"-A {chain} -p icmp --icmp-type echo-reply -j ACCEPT"]
    for r in rules:
        act = "ACCEPT" if r["action"] == "permit" else "DROP"
        note = r["note"].replace('"', "'")[:200]
        out.append(f"-A {chain} {_match(r)} -m comment --comment \"{note}\" -j {act}".replace("  ", " "))
    out.append("COMMIT")
    return "\n".join(out) + "\n"


def nftables(rules, table, iface):
    out = [f"table inet {table} {{", "  chain input {", "    type filter hook input priority 0; policy accept;",
           f"    iifname != \"{iface}\" return", "    ct state established,related accept"]
    for r in rules:
        act = "accept" if r["action"] == "permit" else "drop"
        m = _match(r, ipt=False)
        out.append(f"    {m + ' ' if m else ''}{act} comment \"{r['note'][:120]}\"")
    out += ["  }", "}"]
    return "\n".join(out) + "\n"


def iptables_stateless(rules, chain, iface, table="filter"):
    """스위치 ACL 그대로 (상태 없음) — 리눅스 리프의 SVI 들어오는 방향.
    EOS · NX-OS 로 만든 줄과 같은 의미를 리눅스 데이터 평면에서 집행해 보기 위한 것 (8-11)
    table="mangle": SVI 가 VRF(l3mdev)에 묶이면 FORWARD 의 -i 가 VRF 장치로 바뀌므로 PREROUTING -i <SVI> 에 건다."""
    hook = "PREROUTING" if table == "mangle" else "FORWARD"
    out = [f"*{table}", f":{chain} - [0:0]", f"-A {hook} -i {iface} -j {chain}"]
    for r in rules:
        parts = []
        if r["src"] != "any":
            parts.append(f"-s {r['src']}")
        if r["dst"] != "any":
            parts.append(f"-d {r['dst']}")
        if r["proto"] == "icmp":
            parts.append("-p icmp" + ({"echo": " --icmp-type echo-request", "echo-reply": " --icmp-type echo-reply"}.get(r.get("icmp"), "")))
        elif r["proto"] in ("tcp", "udp"):
            parts.append(f"-p {r['proto']}")
            for k, flag in (("sport", "--sport"), ("dport", "--dport")):
                if r[k]:
                    lo, hi = r[k]
                    parts.append(f"{flag} {lo}" if lo == hi else f"{flag} {lo}:{hi}")
        act = "ACCEPT" if r["action"] == "permit" else "DROP"
        note = r["note"].replace('"', "'")[:200]
        out.append(f"-A {chain} {' '.join(parts)} -m comment --comment \"{note}\" -j {act}".replace("  ", " "))
    out.append("COMMIT")
    return "\n".join(out) + "\n"


def pbr_linux(rules, chain, iface, mark, table_id, next_hop, nh_dev):
    """서비스 그래프 PBR → 리눅스 리프 (8-12).
    mangle PREROUTING -i <SVI> 에서 계약 트래픽에 표시(MARK) → ip rule fwmark 로 별도 표 → 기본 경로 = 서비스 장비.
    ip rule 우선순위 900 은 VRF(l3mdev) 규칙 1000 보다 앞이라 VRF 표보다 먼저 본다.
    MARK 는 끝내지 않는 동작이라 뒤의 ACL 체인도 그대로 탄다 (PBR 체인을 맨 앞에 넣을 것)."""
    ipt = ["*mangle", f":{chain} - [0:0]", f"-I PREROUTING 1 -i {iface} -j {chain}"]
    for r in rules:
        parts = []
        if r["src"] != "any":
            parts.append(f"-s {r['src']}")
        if r["dst"] != "any":
            parts.append(f"-d {r['dst']}")
        if r["proto"] == "icmp":
            parts.append("-p icmp")
        elif r["proto"] in ("tcp", "udp"):
            parts.append(f"-p {r['proto']}")
            for k, flag in (("sport", "--sport"), ("dport", "--dport")):
                if r[k]:
                    lo, hi = r[k]
                    parts.append(f"{flag} {lo}" if lo == hi else f"{flag} {lo}:{hi}")
        note = r["note"].replace('"', "'")[:200]
        ipt.append(f"-A {chain} {' '.join(parts)} -m comment --comment \"{note}\" -j MARK --set-mark {mark}")
    ipt.append("COMMIT")
    # iif 조건 필수: 표시(skb mark)는 같은 netns 안 VXLAN 캡슐화 뒤 바깥 패킷에도 남는다.
    # iif 없이 두면 언더레이 경로 찾기도 PBR 표를 타서 VXLAN 안에 VXLAN 을 다시 싸는 고리가 생김 (실측 8-12)
    route = [f"ip rule del iif {iface} fwmark {mark} 2>/dev/null; ip rule add iif {iface} fwmark {mark} lookup {table_id} pref 900",
             f"ip route replace default via {next_hop} dev {nh_dev} table {table_id}"]
    return "\n".join(ipt) + "\n", route

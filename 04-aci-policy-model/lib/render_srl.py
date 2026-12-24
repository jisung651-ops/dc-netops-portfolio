"""lab8 리프 ACL 규칙 → Nokia SR Linux 설정 (set 명령, 8-25).

compile.leaf_rules 가 만든 규칙 목록(EOS · NX-OS ACL, iptables, XDP 와 같은 것)을 SR Linux acl-filter 로 옮긴다.
  - 필터 하나 = EPG 하나, IRB 서브인터페이스(= SVI 자리) input 에 붙임 → 같은 서브넷 L2 는 검사 안 함 (SVI ACL 과 같은 의미)
  - statistics-per-entry 켬 → 규칙별 카운터 (스위치 ACL per-entry 카운터)
  - 무상태: 응답 허용 규칙(sport · echo-reply)은 규칙 목록에 이미 있다
"""

ACT = {"permit": "accept", "deny": "drop"}


def _pfx(a):
    if a in (None, "any", "0.0.0.0/0"):
        return None
    return a if "/" in a else a + "/32"


def _ports(key, pr):
    lo, hi = pr
    if lo == hi:
        return [f"match transport {key} value {lo}"]
    return [f"match transport {key} range start {lo}", f"match transport {key} range end {hi}"]


def acl_filter(rules, name):
    """규칙 목록 → set 명령 줄 목록. entry 번호는 10, 20 … (규칙 순서 그대로)"""
    base = f"set / acl acl-filter {name} type ipv4"
    L = [f"{base} description \"lab8 {name} — render_srl.py 생성\"", f"{base} statistics-per-entry true"]
    for i, r in enumerate(rules):
        e = f"{base} entry {(i + 1) * 10}"
        L.append(f"{e} description \"{r['note']}\"")
        m = []
        if r["proto"] != "ip":
            m.append(f"match ipv4 protocol {r['proto']}")
        for key, fld in (("src", "source-ip"), ("dst", "destination-ip")):
            p = _pfx(r[key])
            if p:
                m.append(f"match ipv4 {fld} prefix {p}")
        if r.get("sport"):
            m += _ports("source-port", r["sport"])
        if r.get("dport"):
            m += _ports("destination-port", r["dport"])
        if r["proto"] == "icmp" and r.get("icmp"):
            m.append(f"match ipv4 icmp type {r['icmp']}")
        L += [f"{e} {x}" for x in m]
        L.append(f"{e} action {ACT[r['action']]}")
    return L


def bind(name, subif):
    return [f"set / acl interface {subif} input acl-filter {name} type ipv4"]


def unbind(name, subif):
    return [f"delete / acl interface {subif}", f"delete / acl acl-filter {name} type ipv4"]

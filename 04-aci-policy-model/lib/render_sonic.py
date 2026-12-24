"""lab8 리프 규칙 → SONiC config_db ACL (8-16).

EOS·NX-OS 와 같은 상태 없는 리프 ACL (compile.leaf_rules) 을 SONiC 의 ACL_TABLE / ACL_RULE 로.
  ACL_TABLE  <이름>: type L3, stage ingress, ports [<SVI 또는 포트>]
  ACL_RULE   <표>|RULE_<n>: PRIORITY (위가 큼), PACKET_ACTION FORWARD/DROP, SRC_IP, DST_IP, IP_PROTOCOL,
             L4_SRC_PORT(_RANGE), L4_DST_PORT(_RANGE), ICMP_TYPE
any 는 0.0.0.0/0 으로 둔다 (조건이 하나도 없는 규칙은 orchagent 가 거부할 수 있어서).
"""

PROTO = {"tcp": 6, "udp": 17, "icmp": 1}
ICMP = {"echo": 8, "echo-reply": 0}


def acl(rules, table, ports, desc=""):
    rule_db = {}
    top = 9999
    for i, r in enumerate(rules, 1):
        e = {"PRIORITY": str(top - i), "PACKET_ACTION": "FORWARD" if r["action"] == "permit" else "DROP",
             "SRC_IP": "0.0.0.0/0" if r["src"] == "any" else r["src"],
             "DST_IP": "0.0.0.0/0" if r["dst"] == "any" else r["dst"]}
        if r["proto"] in PROTO:
            e["IP_PROTOCOL"] = str(PROTO[r["proto"]])
        if r["proto"] == "icmp" and r.get("icmp") in ICMP:
            e["ICMP_TYPE"] = str(ICMP[r["icmp"]])
        for k, name in (("sport", "L4_SRC_PORT"), ("dport", "L4_DST_PORT")):
            if r.get(k):
                lo, hi = r[k]
                if lo == hi:
                    e[name] = str(lo)
                else:
                    e[name + "_RANGE"] = f"{lo}-{hi}"
        rule_db[f"{table}|RULE_{i}"] = e
    return {"ACL_TABLE": {table: {"type": "L3", "stage": "ingress", "ports": list(ports),
                                  "policy_desc": (desc or table)[:60]}},
            "ACL_RULE": rule_db}


def merge(*dbs):
    out = {"ACL_TABLE": {}, "ACL_RULE": {}}
    for d in dbs:
        for k in out:
            out[k].update(d.get(k, {}))
    return out

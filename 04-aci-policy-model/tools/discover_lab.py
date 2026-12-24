#!/usr/bin/env python
"""8-8 실증 — permit-all 로 두고 실제 트래픽을 흘려 흐름을 모으고, 계약을 추천한다.

1) 시험 호스트(lab_endpoints 와 같은 구성) 설치, 방화벽 규칙 없음
2) 각 netns 들어오는 방향의 '새 연결'만 tcpdump (PNET 호스트에서 nsenter) — 흐름 기록
3) 애플리케이션 흉내 트래픽 (PROFILE)
4) 흐름 → EPG 분류 → 지금 정책과 비교 → 추천 계약 · 정책 초안(policy/aci_discovered.yml) · 영향 분석
5) 원복

사용: python tools/discover_lab.py   결과: out/discover.md, out/flows.json, policy/aci_discovered.yml
"""
import datetime
import json
import os
import re
import subprocess
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
sys.path.insert(0, HERE)
import model as M  # noqa: E402
import discover as D  # noqa: E402
import analysis as AN  # noqa: E402
import lab_endpoints as LE  # noqa: E402

# 운영 중 애플리케이션 흉내: (출발, 도착, proto, port, 횟수)
PROFILE = [
    ("pay-web-1", "pay-db-1", "tcp", 3306, 12),   # 앱 → DB
    ("pay-web-1", "pay-db-1", "icmp", None, 4),   # 헬스체크
    ("pay-db-1", "pay-web-1", "tcp", 9100, 6),    # DB 쪽 수집기가 web 의 메트릭(9100)을 긁음 — 정책에 없음
    ("pay-web-1", "pay-db-1", "tcp", 22, 1),      # 가끔 SSH — 적게 봄
]
FILTER = "(tcp[tcpflags] & (tcp-syn|tcp-ack) == tcp-syn) or (icmp[icmptype] == icmp-echo)"
LINE = re.compile(r"IP (\d+\.\d+\.\d+\.\d+)(?:\.(\d+))? > (\d+\.\d+\.\d+\.\d+)(?:\.(\d+))?: (Flags \[S\]|ICMP echo request)")


def main():
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    t = LE.TENANT
    eps = {e["name"]: e for e in LE.plan(m)}
    extra = {}
    for a, b, proto, port, _ in PROFILE:
        if port:
            extra.setdefault(b, set()).add(port)
    flows_raw = ""
    try:
        LE.setup(m)
        LE.clear(m)
        for name, ports in extra.items():   # PROFILE 용 추가 수신 포트
            have = set(eps[name]["ports"])
            more = sorted(ports - have)
            if more:
                LE.box(f"(ip netns exec {eps[name]['ns']} nohup python3 /tmp/l8_listen.py {' '.join(map(str, more))} >/dev/null 2>&1 &)")
        caps = "; ".join(
            f"({LE._nsenter(e['ns'])} timeout 600 tcpdump -l -nn -Q in -i eth1 '{FILTER}' > /tmp/l8flow_{e['name']}.txt 2>/dev/null &)"
            for e in eps.values())
        LE.pnet(caps + "; sleep 2; echo cap")
        for a, b, proto, port, n in PROFILE:
            src, dst = eps[a], eps[b]
            for _ in range(n):
                if proto == "icmp":
                    LE.box(f"ip netns exec {src['ns']} ping -c1 -W1 {dst['ip']} >/dev/null 2>&1 || true")
                else:
                    LE.box(f"ip netns exec {src['ns']} python3 /tmp/l8_probe.py {dst['ip']} {port}")
        LE.pnet("sleep 2; pkill -f 'tcpdump -l -nn -Q in'; sleep 1")
        flows_raw = LE.pnet("cat /tmp/l8flow_*.txt; rm -f /tmp/l8flow_*.txt")
    finally:
        LE.teardown(m)
    agg_in = {}
    for ln in flows_raw.splitlines():
        mm = LINE.search(ln)
        if not mm:
            continue
        src, _, dst, dport, kind = mm.groups()
        proto = "icmp" if kind.startswith("ICMP") else "tcp"
        k = (src, dst, proto, int(dport) if dport and proto == "tcp" else None)
        agg_in[k] = agg_in.get(k, 0) + 1
    flows = [dict(src=s, dst=d, proto=p, dport=port, count=c) for (s, d, p, port), c in sorted(agg_in.items(), key=str)]
    agg = D.aggregate(m, t, flows)
    rows, unused = D.compare(m, t, agg)
    filters, contracts = D.suggest(m, t, agg)
    raw = D.proposed_policy(m, t, filters, contracts)
    newp = os.path.join(LAB8, "policy", "aci_discovered.yml")
    with open(newp, "w") as f:
        f.write("# 8-8 트래픽으로 만든 정책 초안 (tools/discover_lab.py 가 만듦, 손으로 고치지 말 것)\n")
        yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False, width=140)
    d = AN.diff(m, M.Model(newp))
    L = ["# 8-8 트래픽으로 계약 추천", "", f"- 시각: {datetime.datetime.now():%Y-%m-%d %H:%M} · 테넌트 {t} · permit-all 로 두고 새 연결만 수집 (tcpdump, 도착 netns 들어오는 방향)",
         f"- 흐름 기록 {sum(f['count'] for f in flows)}건 → EPG 쌍 {len(agg)}개", "",
         "## 관찰 vs 지금 정책", "", "| 출발 EPG | 도착 EPG | 서비스 | 횟수 | 지금 정책 | 판정 |", "|---|---|---|---|---|---|"]
    for r in rows:
        L.append(f"| {r['src']} | {r['dst']} | {r['svc']} | {r['count']} | {', '.join(r['contracts']) or '-'} | {r['state']} |")
    L += ["", f"안 쓰는 계약: {', '.join(unused) or '없음'}", "", "## 추천 계약 (3회 이상 본 흐름)", "", "```yaml",
          yaml.safe_dump({"filters": filters, "contracts": contracts}, allow_unicode=True, sort_keys=False).strip(), "```", "",
          "## 추천을 그대로 넣으면 (영향 분석)", ""]
    L += AN.report_md(d, "policy/aci.yml", "policy/aci_discovered.yml").split("\n")[4:]
    md = "\n".join(L) + "\n"
    open(os.path.join(LAB8, "out", "discover.md"), "w").write(md)
    json.dump(flows, open(os.path.join(LAB8, "out", "flows.json"), "w"), indent=1)
    print(md)


if __name__ == "__main__":
    main()

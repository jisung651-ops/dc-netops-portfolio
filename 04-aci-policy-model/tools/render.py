#!/usr/bin/env python
"""정책 검사 + 허용 표 + 장비·호스트·APIC 설정 생성 → out/

사용: python tools/render.py [policy/aci.yml]
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402
import compile as C  # noqa: E402
import render_switch as RS  # noqa: E402
import render_host as RH  # noqa: E402
import render_apic as RA  # noqa: E402


def matrix_md(m, t):
    epgs = m.epgs(t)
    mx = C.matrix(m, t)
    L = [f"### {t} (mode: {m.pol[t].get('mode', 'whitelist')})", "",
         "| 시작 ↓ / 받는 쪽 → | " + " | ".join(epgs) + " |", "|---|" + "---|" * len(epgs)]
    for a in epgs:
        row = []
        for b in epgs:
            if a == b:
                row.append("같은 EPG")
            else:
                row.append("<br>".join(mx.get((a, b), [])) or "✕")
        L.append(f"| **{a}** | " + " | ".join(row) + " |")
    return "\n".join(L) + "\n"


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(LAB8, "policy", "aci.yml")
    m = M.Model(path)
    E, W = M.validate(m)
    for w in W:
        print("경고:", w)
    for e in E:
        print("오류:", e)
    if E:
        sys.exit(1)
    out = os.path.join(LAB8, "out")
    for sub in ("switch", "host", "apic"):
        os.makedirs(os.path.join(out, sub), exist_ok=True)

    md = ["# 허용 표 (계약 → 실제 허용)", "", "행 = 통신을 시작하는 EPG, 열 = 받는 EPG. ✕ = 차단", ""]
    for t in m.pol:
        md.append(matrix_md(m, t))
    open(os.path.join(out, "matrix.md"), "w").write("\n".join(md))

    summary = {}
    for d in m.devices():
        if d.get("ztp") == "pending":
            continue
        cfg, summ = RS.device_config(m, d)
        if not cfg:
            continue
        open(os.path.join(out, "switch", f"{d['name']}.cfg"), "w").write("\n".join(cfg) + "\n")
        open(os.path.join(out, "switch", f"{d['name']}_delete.cfg"), "w").write(
            "\n".join(RS.delete_config(summ, d)) + "\n")
        summary[d["name"]] = summ
    json.dump(summary, open(os.path.join(out, "switch", "summary.json"), "w"), ensure_ascii=False, indent=1)

    for t, tp in m.pol.items():
        for e in m.epgs(t, external=False):
            rules = C.host_rules(m, t, e)
            if not rules:
                continue
            chain = f"L8-{t[3:] if t.startswith('TN-') else t}-{e}"[:28].upper()
            open(os.path.join(out, "host", f"{t}_{e}.iptables"), "w").write(RH.iptables(rules, chain, "eth1"))
            open(os.path.join(out, "host", f"{t}_{e}.nft"), "w").write(RH.nftables(rules, "lab8_" + e.replace("-", "_"), "eth1"))

    pl = RA.payload(m)
    json.dump(pl, open(os.path.join(out, "apic", "polUni.json"), "w"), ensure_ascii=False, indent=1)
    print(f"검사 통과 (경고 {len(W)})")
    print(f"장비 설정: {len(summary)}대 → out/switch/")
    for dn, s in summary.items():
        print(f"  {dn:12} " + ", ".join(f"{x.get('acl') or x.get('policy')}({x.get('rules', 'pbr')})" for x in s))
    print(f"호스트 방화벽: out/host/   APIC 객체: {RA.count(pl)}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""정책 기준선 가져오기 — 지금 장비 설정(백업)에서 multisite · underlay 절을 만들어 출력 (12/02)

사용:  mfo/run baseline-import <백업 폴더>      (폴더 안에 <장비>.cfg — 중앙 backups.git 의 site-A·B 를 풀어 둔 것)
결과:  정책 파일에 붙일 YAML 문단 (화면 출력). 붙인 뒤 'mfo/run baseline-check <백업 폴더>' 로 차이 0줄 확인
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MFO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(MFO, "lib"))
import baseline as B   # noqa: E402
import policy as P     # noqa: E402


def flow(d):
    """사전 → 한 줄 YAML ({a: b, c: [x, y]})"""
    def v(x):
        if isinstance(x, dict):
            return "{" + ", ".join(f"{k}: {v(y)}" for k, y in x.items()) + "}"
        if isinstance(x, list):
            return "[" + ", ".join(v(y) for y in x) + "]"
        if isinstance(x, bool):
            return "true" if x else "false"
        return str(x)
    return v(d)


def text(ms, ul, inv):
    out = ["# =====================================================================",
           "#  2. 사이트 간 (EVPN Multi-Site BGW) 기준선 — 감시 전용 (DCI 담당 동의 12/02)",
           "#     장비에 넣지 않는다. 장비가 이 값과 다르면 드리프트 → 메일. 고치는 건 담당자",
           "#     12/02 백업에서 가져옴 (mfo/run baseline-import). 값을 바꾸면 = 기준선을 바꾸는 것",
           "# =====================================================================",
           "multisite:", "  mode: watch", "  bgws:"]
    for n, b in ms["bgws"].items():
        out.append(f"    {n}:")
        out.append(f"      site_id: {b['site_id']}               # evpn multisite border-gateway <id>")
        out.append(f"      options: {flow(b['options'])}")
        out.append(f"      vip: {b['vip']}                # {b['vip_if']} = 사이트 공용 VIP (nve1 multisite border-gateway interface)")
        out.append(f"      vip_if: {b['vip_if']}")
        out.append(f"      fabric_ifs: {flow(b['fabric_ifs'])}         # evpn multisite fabric-tracking (스파인 쪽)")
        out.append(f"      dci_ifs: {flow(b['dci_ifs'])}   # dci-tracking (DCI 라우터 쪽)")
        out.append("      peers:                        # 상대 BGW (fabric-external) + DCI 라우터 eBGP")
        for ip, p in b["peers"].items():
            out.append(f"        {ip}: {flow(p)}")
    out += ["",
            "# =====================================================================",
            "#  3. 언더레이 핵심 기준선 — 감시 전용 (사이트 담당 동의 12/02)",
            "#     loopback0 = BGP·OSPF ID, loopback1 = VTEP(두 번째 값 = vPC·MLAG 공용 VTEP)",
            "#     links = 스파인-리프 P2P(172.18) · 쌍 사이 예비 SVI(172.21) 주소. 'area N' = 장비 기본 area 와 다를 때만",
            "#     evpn_peers = 오버레이 BGP 이웃 (루프백 주소 + 장비), pim = F&L 멀티캐스트",
            "#     12/02 백업에서 가져옴. 정책에 없는 링크 · BGP 이웃이 생겨도 드리프트로 알림",
            "# =====================================================================",
            "underlay:", "  mode: watch", "  devices:"]
    order = {d["name"]: i for i, d in enumerate(inv["devices"])}
    for n in sorted(ul["devices"], key=lambda x: order.get(x, 99)):
        e = dict(ul["devices"][n])
        links = e.pop("links", {})
        peers = e.pop("evpn_peers", None)
        pg = e.pop("pim_global", None)
        nets = e.pop("ospf_networks", None)
        out.append(f"    {n}:")
        out += [f"      {k}: {flow(v)}" for k, v in e.items()]
        out.append(f"      links: {flow(links)}")
        if nets:
            out.append(f"      ospf_networks: {flow(nets)}")
        if peers:
            out.append(f"      evpn_peers: {flow(peers)}")
        if pg:
            out.append("      pim_global:")
            out += [f"        - {x}" for x in pg]
    return "\n".join(out) + "\n"


def load_dir(inv, folder):
    return {d["name"]: open(os.path.join(folder, d["name"] + ".cfg"), encoding="utf-8").read()
            for d in inv["devices"] if os.path.exists(os.path.join(folder, d["name"] + ".cfg"))}


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("import", "import-os", "check"):
        print(__doc__)
        return 1
    inv = P.annotate(P.load_yaml(os.path.join(MFO, "inventory", "devices.yml")))
    texts = load_dir(inv, sys.argv[2])
    if sys.argv[1] == "import":
        ms, ul = B.import_sections(inv, texts)
        sys.stdout.write(text(ms, ul, inv))
        return 0
    if sys.argv[1] == "import-os":
        o = B.import_os(inv, texts)
        out = ["os:", "  mode: watch", "  standard:"] + [f"    {k}: {flow(v)}" for k, v in o["standard"].items()] + ["  devices:"]
        out += [f"    {n}: {i}" for n, i in o["devices"].items()]
        print("\n".join(out))
        return 0
    pol = P.load_yaml(os.path.join(MFO, "policy", "tenants.yml"))
    sys.path.insert(0, HERE)
    import render as R   # noqa: E402
    e = R.env()
    pw, comm = R.secrets()
    bad = 0
    for d in inv["devices"]:
        if d["name"] not in texts:
            print(f"  {d['name']:12} 백업 없음")
            continue
        mg = e.get_template(f"mgmt_{d['platform']}.j2").render(device=d, m=P.mgmt_context(inv, d, pw, comm, pol))
        mg = "\n".join(l for l in mg.splitlines() if l.strip() and not l.lstrip().startswith("!")) + "\n"
        res = []
        for it in B.check(pol, inv, d, texts[d["name"]], mg):
            res.append(f"{it['key'][5:]} {it['lines']}줄 " + ("일치" if it["state"] == "ok" else f"{it['state']} {it['detail'][:6]}"))
            bad += it["state"] != "ok"
        print(f"  {d['name']:12} " + " | ".join(res))
    print(f"다른 항목 {bad}개")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

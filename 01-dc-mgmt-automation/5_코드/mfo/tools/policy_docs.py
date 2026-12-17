#!/usr/bin/env python3
"""정책 → 문서 자동 생성 (12/02) — 배선표 · 루프백 표 · 오버레이 BGP · 사이트 간 · 보호 설정 · OS

사용:  mfo/run docs [출력 md]      (기본 ../docs/정책_자동생성_배선표.md)
원본은 정책 파일(tenants.yml)의 underlay · multisite · edge · protect · os 절과 장비 목록(devices.yml).
문서를 손으로 고치지 않는다 — 구성이 바뀌면 정책 기준선을 바꾸고 다시 생성한다.
"""
import datetime
import ipaddress
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MFO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(MFO, "lib"))
import policy as P   # noqa: E402


def links(ul):
    """정책 links → /31 쌍으로 묶은 배선 [(망, [(장비, 포트, 주소, area)…])]"""
    by_net = {}
    for dev, e in ul.items():
        for ifn, spec in (e.get("links") or {}).items():
            parts = str(spec).split()
            area = parts[2] if len(parts) >= 3 and parts[1] == "area" else e.get("area")
            ip = ipaddress.ip_interface(parts[0]).ip
            for n in e.get("ospf_networks") or []:          # Arista: area 는 network 문에서
                if area is None and ip in ipaddress.ip_network(n.split()[0], strict=False):
                    area = n.split()[2]
            area = None if area is None else str(area)
            net = ipaddress.ip_interface(parts[0]).network
            by_net.setdefault(net, []).append((dev, ifn, parts[0].split("/")[0], area, "unused" in parts))
    return sorted(by_net.items(), key=lambda x: (int(x[0].network_address)))


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else os.path.normpath(os.path.join(MFO, "..", "docs", "정책_자동생성_배선표.md"))
    pol = P.load_yaml(os.path.join(MFO, "policy", "tenants.yml"))
    inv = P.annotate(P.load_yaml(os.path.join(MFO, "inventory", "devices.yml")))
    dev = {d["name"]: d for d in inv["devices"]}
    ul = (pol.get("underlay") or {}).get("devices") or {}
    ms = (pol.get("multisite") or {}).get("bgws") or {}
    osd = (pol.get("os") or {}).get("devices") or {}
    try:
        rev = subprocess.run(["git", "-C", MFO, "log", "-1", "--format=%h %ad", "--date=format:%m/%d %H:%M", "--", "policy/tenants.yml"],
                             capture_output=True, text=True).stdout.strip()
    except OSError:
        rev = "-"
    L = ["# 정책 자동 생성 문서 — 배선표 · 루프백 · 오버레이 · 사이트 간 · 보호 설정",
         "",
         f"> **손으로 고치지 않는 문서.** `mfo/run docs` 가 정책 파일(`mfo/policy/tenants.yml`, 버전 {rev})에서 만든다. "
         f"생성 {datetime.datetime.now().strftime('%m/%d %H:%M')}.",
         "> 정책 기준선은 장비 백업에서 가져온 값이고, 점검이 1시간마다 장비와 비교한다 → **이 문서 = 지금 장비 구성**.",
         ""]

    # 1. 장비 · 루프백 · OS
    L += ["## 1. 장비 · 루프백 · OS", "",
          "| 사이트 | 장비 | 역할 | 관리 IP | loopback0 (ID) | loopback1 (VTEP) | OSPF | BGP AS | OS 이미지 |",
          "|---|---|---|---|---|---|---|---|---|"]
    for d in inv["devices"]:
        e = ul.get(d["name"], {})
        lo1 = str(e.get("loopback1") or "—").split()
        lo1s = lo1[0] + (f" (공용 {lo1[1]})" if len(lo1) > 1 else "")
        ospf = str(e.get("ospf") or "—").split()[0] + (f" area {e['area']}" if e.get("area") is not None else "")
        bgp = str(e.get("bgp") or "—").split()[0] if e.get("bgp") else (str(inv["sites"][d["site"]].get("asn", "—")) if d["name"] in ms else "—")
        L.append(f"| {d['site']} | {d['name']} | {d['role']} | {d['mgmt_ip']} | {e.get('loopback0', '—')} | {lo1s} | {ospf} | {bgp} | {osd.get(d['name'], '—')} |")
    L.append("")

    # 2. 배선표
    L += ["## 2. 배선표 — 스파인-리프 P2P (172.18) · 쌍 사이 예비 SVI (172.21)", "",
          "| 망 | A쪽 장비 · 포트 · 주소 | B쪽 장비 · 포트 · 주소 | OSPF area |", "|---|---|---|---|"]
    lone = []
    for net, ends in links(ul):
        if len(ends) == 2:
            (a, b) = sorted(ends)
            area = a[3] if a[3] == b[3] else f"{a[3]} / {b[3]} (다름!)"
            L.append(f"| {net} | {a[0]} {a[1]} {a[2]} | {b[0]} {b[1]} {b[2]} | {area if area is not None else '—'} |")
        else:
            lone += [(net, x) for x in ends]
    L.append("")
    unused = [(n, x) for n, x in lone if x[4]]
    lone = [(n, x) for n, x in lone if not x[4]]
    if unused:
        L += ["### 미사용 포트 (shutdown) — 상대 장비를 만들지 않은 쪽. 정책에 `unused`, 누가 켜면 점검이 드리프트로 알림 (12/03, `docs/정리_1202_SiteA_맞은편없는포트.md`)", "",
              "| 망 | 장비 | 포트 | 주소 |", "|---|---|---|---|"]
        L += [f"| {net} | {x[0]} | {x[1]} | {x[2]} |" for net, x in unused]
        L.append("")
    if lone:
        L += ["상대가 정책에 없는 링크 — 상대 장비가 MFO 대상이 아닌 쪽:", ""]
        L += [f"- {net}: {x[0]} {x[1]} {x[2]}" for net, x in lone]
        L.append("")

    # 3. 오버레이 BGP
    L += ["## 3. 오버레이 BGP (EVPN) 이웃", "", "| 장비 | AS | 이웃 |", "|---|---|---|"]
    for d in inv["devices"]:
        e = ul.get(d["name"], {})
        if e.get("evpn_peers"):
            peers = ", ".join(f"{p.split()[1] if len(p.split()) > 1 else '?'} ({p.split()[0]})" for p in e["evpn_peers"])
            L.append(f"| {d['name']} | {str(e.get('bgp', '')).split()[0]} | {peers} |")
    L.append("")

    # 4. 사이트 간
    L += ["## 4. 사이트 간 (EVPN Multi-Site BGW)", "",
          "| BGW | site-id | VIP | 패브릭 쪽 포트 | DCI 쪽 포트 · 주소 → 상대 | eBGP 이웃 | 옵션 |", "|---|---|---|---|---|---|---|"]
    for n, b in ms.items():
        dci = []
        for i, ip in (b.get("dci_ifs") or {}).items():
            net = ipaddress.ip_interface(ip).network
            peer = next((str(h) for h in net if str(h) != ip.split("/")[0]), "?")
            dci.append(f"{i} {ip} → {peer}")
        peers = ", ".join(f"{ip} AS{p['as']}" + (" (상대 BGW)" if p.get("fabric_external") else "") for ip, p in (b.get("peers") or {}).items())
        L.append(f"| {n} | {b['site_id']} | {b.get('vip')} ({b.get('vip_if')}) | {', '.join(b.get('fabric_ifs') or [])} | {'<br>'.join(dci)} | {peers} | {', '.join(b.get('options') or [])} |")
    L.append("")

    # 5. 보호 설정
    ed, pr = pol.get("edge") or {}, pol.get("protect") or {}
    L += ["## 5. 보호 설정", "", "| 항목 | 값 | 대상 |", "|---|---|---|"]
    if ed:
        ports = "; ".join(f"{k}: {', '.join(v)}" for k, v in (ed.get("ports") or {}).items())
        L.append(f"| 호스트 포트 BPDU guard | {ed.get('bpduguard')} · 막히면 {ed.get('errdisable_recovery')}초 뒤 복구 | {ports} |")
        L.append(f"| storm-control | broadcast {ed.get('storm', {}).get('broadcast')}% · multicast {ed.get('storm', {}).get('multicast')}% | {', '.join(ed.get('storm_on') or [])} 장비만 |")
    if pr:
        mp = pr.get("bgw_max_prefix") or {}
        L.append(f"| 관리 SSH 유휴 종료 | {pr.get('session_timeout')}분 | Site {', '.join(pr.get('sites') or [])} |")
        L.append(f"| CoPP | {pr.get('copp')} | Site {', '.join(pr.get('sites') or [])} Nexus |")
        L.append(f"| BGW 경로 수 상한 | DCI {mp.get('dci')} · 상대 BGW {mp.get('bgw')} · 경고 {mp.get('threshold')}% · 넘으면 {mp.get('restart')}분 뒤 재연결 | Site {', '.join(pr.get('sites') or [])} BGW |")
    L += [""]
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    print(f"생성 {out_path} — 장비 {len(inv['devices'])}, 링크 {sum(1 for _, e in links(ul) if len(e) == 2)}쌍, 외짝 {len(lone)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

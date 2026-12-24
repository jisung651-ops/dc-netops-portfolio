"""8-2 변경 전 영향 분석 (NDI Pre-Change Analysis 흉내).

두 정책(지금 · 바꿀 것)을 비교해 배포 전에 보여 준다.
  - 허용 표 변화: 새로 열리는 통신 / 닫히는 통신
  - 장비 설정 변화: 어느 장비 어느 ACL 이 몇 줄 바뀌나
  - 실측 항목(probe) 결과 변화: 시험 호스트 기준 무엇이 달라지나
  - 위험 표시: any 계약, 0.0.0.0/0 에서 들어오는 새 허용, 같은 EPG 경고 등
"""
import re
from collections import Counter

import compile as C
import render_switch as RS


def flows(m):
    """{(tenant, consumer, provider, service): 근거 계약} — 비교 단위"""
    out = {}
    for t in m.pol:
        for p in C.pairs(m, t):
            k = (t, p["consumer"], p["provider"], C._svc(p["proto"], p["ports"]))
            out.setdefault(k, set()).add(p["contract"])
    return out


def probe_results(m):
    """probe 마다 정책상 기대값 (허용 근거 목록)"""
    out = {}
    for t, tp in m.pol.items():
        eps = m.endpoints(t)
        for pr in tp.get("probes") or []:
            a, b = eps[pr["from"]], eps[pr["to"]]
            why = C.allowed(m, t, a["epg"], b["epg"], pr["proto"], pr.get("port"))
            key = (t, pr["from"], pr["to"], pr["proto"] + (f"/{pr['port']}" if pr.get("port") else ""))
            out[key] = why
    return out


def device_lines(m):
    out = {}
    for d in m.devices():
        if d.get("ztp") == "pending":
            continue
        cfg, _ = RS.device_config(m, d)
        if cfg:
            out[d["name"]] = cfg
    return out


def _noseq(line):
    """ACL 순번은 빼고 비교 (한 줄 끼우면 뒤 순번이 다 밀리므로)"""
    return re.sub(r"^(\s*)\d+ ", r"\1", line)


def risks(m_old, m_new, opened):
    out = []
    for (t, c, p, svc) in opened:
        if m_new.is_external(t, c) and "0.0.0.0/0" in m_new.epg_prefixes(t, c):
            out.append(f"{t}: 인터넷 전체(0.0.0.0/0) → {p} {svc} 새로 열림")
        if svc == "ip":
            out.append(f"{t}: {c} → {p} 모든 프로토콜(ip) 허용")
    for t, tp in m_new.pol.items():
        for ct in tp.get("contracts") or []:
            if "any" in (ct["consumer"], ct["provider"]):
                old = [x for x in (m_old.pol.get(t, {}).get("contracts") or []) if x["name"] == ct["name"]]
                if not old:
                    out.append(f"{t}: vzAny 계약 {ct['name']} 추가 — VRF 안 모든 EPG 에 영향")
        if tp.get("mode") == "permit-all" and m_old.pol.get(t, {}).get("mode", "whitelist") == "whitelist":
            out.append(f"{t}: whitelist → permit-all (모든 차단 해제)")
    return out


def diff(m_old, m_new):
    fo, fn = flows(m_old), flows(m_new)
    opened = sorted(set(fn) - set(fo))
    closed = sorted(set(fo) - set(fn))
    po, pn = probe_results(m_old), probe_results(m_new)
    probes = [(k, bool(po.get(k)), bool(pn.get(k)), pn.get(k) or po.get(k)) for k in sorted(set(po) | set(pn))
              if bool(po.get(k)) != bool(pn.get(k))]
    do, dn = device_lines(m_old), device_lines(m_new)
    devices = []
    for d in sorted(set(do) | set(dn)):
        a, b = do.get(d, []), dn.get(d, [])
        a, b = Counter(_noseq(x) for x in a), Counter(_noseq(x) for x in b)
        add = list((b - a).elements())
        rem = list((a - b).elements())
        if add or rem:
            devices.append((d, len(add), len(rem)))
    return dict(opened=opened, closed=closed, probes=probes, devices=devices, risks=risks(m_old, m_new, opened),
                why_open={k: sorted(fn[k]) for k in opened}, why_closed={k: sorted(fo[k]) for k in closed})


def report_md(d, old_path, new_path):
    L = [f"# 변경 전 영향 분석", "", f"- 지금: `{old_path}`", f"- 바꿀 것: `{new_path}`", ""]
    L += ["## 위험 표시", ""] + ([f"- ⚠ {r}" for r in d["risks"]] or ["- 없음"]) + [""]
    L += ["## 새로 열리는 통신", "", "| 테넌트 | 시작(consumer) | 받는 쪽(provider) | 서비스 | 근거 계약 |", "|---|---|---|---|---|"]
    L += [f"| {t} | {c} | {p} | {s} | {', '.join(d['why_open'][(t, c, p, s)])} |" for (t, c, p, s) in d["opened"]] or ["| - | | | | |"]
    L += ["", "## 닫히는 통신", "", "| 테넌트 | 시작 | 받는 쪽 | 서비스 | 지금 근거 |", "|---|---|---|---|---|"]
    L += [f"| {t} | {c} | {p} | {s} | {', '.join(d['why_closed'][(t, c, p, s)])} |" for (t, c, p, s) in d["closed"]] or ["| - | | | | |"]
    L += ["", "## 시험 호스트 기준 결과 변화", "", "| 테넌트 | 출발 | 도착 | 서비스 | 지금 | 바뀐 뒤 |", "|---|---|---|---|---|---|"]
    L += [f"| {k[0]} | {k[1]} | {k[2]} | {k[3]} | {'허용' if a else '차단'} | {'허용' if b else '차단'} |" for k, a, b, _ in d["probes"]] or ["| - | | | | | |"]
    L += ["", "## 바뀌는 장비 설정", "", "| 장비 | 추가 줄 | 빠지는 줄 |", "|---|---|---|"]
    L += [f"| {dv} | {a} | {r} |" for dv, a, r in d["devices"]] or ["| - | | |"]
    return "\n".join(L) + "\n"

#!/usr/bin/env python
"""8-9 자동 복구 (closed loop) — 관찰 → 판단 → 승인 → 실행 → 재검증 → 기록.

대상: 8-1 호스트 분산 방화벽 (시험 호스트). 정책이 '원하는 상태', 장비가 '실제 상태'.
  관찰  : 엔드포인트마다 iptables 체인을 읽어 기준 스냅샷(정책을 적용한 직후)과 비교 + probe 실측
  판단  : 어긋남(드리프트) · 계약 위반이 있으면 복구안 = "정책 규칙 다시 적용"
  승인  : --auto 면 '정책으로 되돌리기'만 자동 승인 (위험 낮음). 아니면 제안서만 남기고 멈춤
  실행  : 다시 적용 → 재검증(probe) → 기록 out/remediation.md

사용: python tools/remediate.py demo [--auto]   (설치 → 적용 → 기준 → 일부러 망가뜨림 → 복구 → 원복)
      python tools/remediate.py check|fix --auto  (시험 호스트가 떠 있을 때)
"""
import datetime
import difflib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
sys.path.insert(0, HERE)
import model as M  # noqa: E402
import lab_endpoints as LE  # noqa: E402

STATE = os.path.join(LAB8, "out", "remediation")
LOG = os.path.join(LAB8, "out", "remediation.md")


def chain(e):
    return f"L8-{e['epg']}".upper()


def actual(m):
    return {e["name"]: LE.pnet(f"{LE._nsenter(e['ns'])} iptables -S").strip().splitlines() for e in LE.plan(m)}


def golden_save(m):
    os.makedirs(STATE, exist_ok=True)
    json.dump(actual(m), open(os.path.join(STATE, "golden.json"), "w"), indent=1)


def observe(m):
    gold = json.load(open(os.path.join(STATE, "golden.json")))
    now = actual(m)
    drift = {}
    for ep, lines in now.items():
        d = [ln for ln in difflib.unified_diff(gold.get(ep, []), lines, lineterm="", n=0)
             if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]
        if d:
            drift[ep] = d
    probes = LE.probe(m)
    viol = [p for p in probes if p["expected"] != p["got"]]
    return drift, viol, probes


def log(lines):
    new = not os.path.exists(LOG)
    with open(LOG, "a") as f:
        if new:
            f.write("# 8-9 자동 복구 기록\n\n")
        f.write("\n".join(lines) + "\n\n")


def cycle(m, auto):
    t0 = datetime.datetime.now()
    drift, viol, _ = observe(m)
    if not drift and not viol:
        print("정상 — 정책과 같음")
        return "ok"
    L = [f"## {t0:%Y-%m-%d %H:%M:%S} 사건", "", "**관찰**", ""]
    for ep, d in drift.items():
        L += [f"- {ep} 방화벽이 기준과 다름:"] + [f"  - `{x}`" for x in d]
    for v in viol:
        L.append(f"- 계약 위반: {v['src']} → {v['dst']} {v['svc']} 기대 {'허용' if v['expected'] else '차단'}, 실측 {'통함' if v['got'] else '막힘'}")
    L += ["", "**판단** 복구안 = 정책 규칙 다시 적용 (정책으로 되돌리기, 위험 낮음)", ""]
    if not auto:
        L.append("**승인** 대기 — `remediate.py fix --auto` 또는 사람이 확인 후 실행")
        log(L)
        print("\n".join(L))
        return "proposed"
    L.append("**승인** 자동 (규칙: 정책으로 되돌리기는 자동 승인)")
    LE.apply(m)
    drift2, viol2, probes = observe(m)
    t1 = datetime.datetime.now()
    L += ["", f"**실행 · 재검증** {(t1 - t0).total_seconds():.0f}초 — 드리프트 {len(drift2)}, 계약 위반 {len(viol2)}", "",
          "| 출발 | 도착 | 서비스 | 기대 | 실측 |", "|---|---|---|---|---|"]
    L += [f"| {p['src']} | {p['dst']} | {p['svc']} | {'허용' if p['expected'] else '차단'} | {'통함' if p['got'] else '막힘'} |" for p in probes]
    log(L)
    print("\n".join(L))
    return "fixed" if not drift2 and not viol2 else "failed"


def demo(m, auto):
    try:
        LE.setup(m)
        LE.apply(m)
        golden_save(m)
        print("1) 정상 상태 확인:", cycle(m, auto))
        db = next(e for e in LE.plan(m) if e["epg"] == "db")
        LE.pnet(f"{LE._nsenter(db['ns'])} iptables -I {chain(db)} 1 -m comment --comment 'temp debug' -j ACCEPT")
        print("2) 누군가 db 방화벽 맨 위에 '전부 허용'을 넣음")
        print("3) 루프:", cycle(m, auto))
        print("4) 다시 관찰:", cycle(m, auto))
    finally:
        LE.teardown(m)


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "check"
    auto = "--auto" in sys.argv
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    if act == "demo":
        if os.path.exists(LOG):
            os.remove(LOG)
        demo(m, auto)
    else:
        cycle(m, auto and act == "fix")


if __name__ == "__main__":
    main()

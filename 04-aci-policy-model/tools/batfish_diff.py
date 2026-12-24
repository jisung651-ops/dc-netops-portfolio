#!/usr/bin/env python
"""8-19 바꾸기 전 증명 — Batfish 차등 분석으로 "설정에서 실제로 달라지는 통신"을 전수 탐색하고
impact.py(정책 모델 계산)의 예측과 하나하나 맞대 본다.

두 방법은 서로 독립이다.
  - impact.py : 정책 YAML → 계약 쌍 계산 → 열리고 닫히는 통신 (설정을 보지 않음)
  - 이 도구   : 정책 YAML → 실제 장비 설정(ACL) 생성 → Batfish 가 지금·바꿀 것 두 스냅샷의
                ACL 을 패킷 공간 전체에서 비교 (계약을 보지 않음, 찾은 패킷을 EPG 로 거꾸로 분류)
둘이 같으면 "설정 생성기가 의도대로 만들었고, 의도하지 않은 변화는 없다"는 증명이 된다.
설정에 손으로 한 줄 끼우는 경우(--inject)를 넣으면 예측에 없는 변화를 잡아내는지도 본다.

사용 (pybatfish 있는 곳, BATFISH_HOST):
  python tools/batfish_diff.py policy/aci.yml policy/aci_change_example.yml [--out out/batfish_diff.md]
      [--inject "B-LF-1:EPG-TN-3TIER-T3-WEB:permit tcp any any eq 22"]
결과: 일치하면 종료 코드 0, 예측과 다르면 5
"""
import ipaddress
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402
import analysis as AN  # noqa: E402
import batfish_check as BC  # noqa: E402

EPH = "49152-65535"
CAP = 40          # 필터·도착 대역·프로토콜 하나에서 찾을 최대 개수 (무한 반복 방지)


def classify(m, t, ip):
    """IP → EPG (최장 일치, 외부 EPG 0.0.0.0/0 은 가장 짧음)"""
    a = ipaddress.ip_address(ip)
    best = None
    for e in m.epgs(t):
        for p in m.epg_prefixes(t, e):
            n = ipaddress.ip_network(p)
            if a in n and (best is None or n.prefixlen > best[0]):
                best = (n.prefixlen, e)
    return best[1] if best else "?"


def tenant_of(filter_name, tenants):
    for t in sorted(tenants, key=len, reverse=True):
        if filter_name.startswith(("EPG-" + t + "-", "L3OUT-" + t + "-")):
            return t
    return None


def inject(cfgdir, spec):
    """'NODE:ACL:줄' → 바꿀 것 스냅샷의 그 ACL 맨 앞에 한 줄 (손 수정·드리프트 흉내)"""
    node, acl, line = spec.split(":", 2)
    p = os.path.join(cfgdir, node + ".cfg")
    s = open(p).read()
    head = f"ip access-list {acl}\n"
    if head not in s:
        raise SystemExit(f"--inject: {node} 에 {acl} 없음")
    s = s.replace(head, head + f"   5 {line}\n", 1)
    open(p, "w").write(s)


def snap(bf, m, name, spec=None):
    tmp = tempfile.mkdtemp(prefix="l8bfd_")
    try:
        BC.snapshot(m, tmp)
        if spec:
            inject(os.path.join(tmp, "configs"), spec)
        acls = {}
        for fn in os.listdir(os.path.join(tmp, "configs")):
            node = fn[:-4].lower()
            for a in re.findall(r"^ip access-list ((?:EPG|L3OUT)-\S+)", open(os.path.join(tmp, "configs", fn)).read(), re.M):
                acls.setdefault(a, set()).add(node)
        bf.init_snapshot(tmp, name=name, overwrite=True)
        return acls
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def enumerate_changes(bf, m_old, m_new, acls):
    """바뀐 필터만 골라, 도착 EPG 대역 × 프로토콜마다 찾은 것을 빼 가며 끝까지 찾는다."""
    from pybatfish.datamodel.flow import HeaderConstraints as H
    tenants = set(m_old.pol) | set(m_new.pol)
    found, queries = [], 0

    def q(hc, flt, node):
        nonlocal queries
        queries += 1
        return bf.q.searchFilters(headers=hc, filters=flt, nodes=node).answer(
            snapshot="cand", reference_snapshot="base").frame()

    for flt, nodes in sorted(acls.items()):
        t = tenant_of(flt, tenants)
        for node in sorted(nodes):
            if q(H(), flt, node).empty:            # 이 장비의 이 ACL 은 안 바뀜
                continue
            ms = [x for x in (m_new, m_old) if t in x.pol]
            dsts = {}
            for x in ms:
                for e in x.epgs(t):
                    for p in x.epg_prefixes(t, e):
                        if x.is_external(t, e):
                            p = p + "".join(f" \\ {i}" for i in x.internal_prefixes(t))
                        dsts[p] = e
            for dpfx in sorted(dsts):
                for proto in ("tcp", "udp", "icmp"):
                    seen = []
                    for _ in range(CAP):
                        if proto == "icmp":
                            rest = [i for i in range(256) if i not in seen]
                            if not rest:
                                break
                            hc = H(dstIps=dpfx, ipProtocols=["icmp"], icmpTypes=rest)
                        else:
                            comp = BC._complement([(p, p) for p in seen])
                            if not comp:
                                break
                            hc = H(dstIps=dpfx, ipProtocols=[proto], srcPorts=EPH, dstPorts=comp)
                        a = q(hc, flt, node)
                        if a.empty:
                            break
                        r = a.iloc[0]
                        f = r["Flow"]
                        src, dst, pr, port = f.srcIp, f.dstIp, proto, (f.icmpVar if proto == "icmp" else f.dstPort)
                        seen.append(port)
                        found.append(dict(node=node, filter=flt, tenant=t, src=classify(m_new if t in m_new.pol else m_old, t, src),
                                          dst=classify(m_new if t in m_new.pol else m_old, t, dst), proto=pr, port=port,
                                          new=r["Snapshot_Action"], old=r["Reference_Action"],
                                          line=str(r["Snapshot_Line_Content"] if r["Snapshot_Action"] == "PERMIT" else r["Reference_Line_Content"]),
                                          flow=str(f)))
    return found, queries


def keyof(r):
    """Batfish 발견 → impact.py 와 같은 키. ICMP echo-reply(0) 는 거꾸로 방향 echo 의 응답 경로."""
    if r["proto"] == "icmp":
        if r["port"] == 0:
            return (r["tenant"], r["dst"], r["src"], "icmp"), "응답 경로(echo-reply)"
        return (r["tenant"], r["src"], r["dst"], "icmp"), "echo" if r["port"] == 8 else f"type {r['port']}"
    return (r["tenant"], r["src"], r["dst"], f"{r['proto']}/{r['port']}"), "새 연결"


def svc_covers(svc, key_svc):
    """impact 의 서비스(tcp/1000-2000 같은 구간 포함)가 Batfish 의 tcp/1500 을 덮나"""
    if svc == key_svc:
        return True
    ap, _, ar = svc.partition("/")
    bp, _, br = key_svc.partition("/")
    if ap == "ip":
        return True
    if ap != bp or not ar or not br:
        return False
    lo, _, hi = ar.partition("-")
    return int(lo) <= int(br) <= int(hi or lo)


def compare(d, found):
    pred = {("열림", k) for k in d["opened"]} | {("닫힘", k) for k in d["closed"]}
    seen = {}
    for r in found:
        k, kind = keyof(r)
        way = "열림" if r["new"] == "PERMIT" else "닫힘"
        seen.setdefault((way, k), dict(kinds=set(), nodes=set(), lines=set()))
        s = seen[(way, k)]
        s["kinds"].add(kind)
        s["nodes"].add(r["node"])
        s["lines"].add(r["line"].strip())
    rows = []
    for (way, k), s in sorted(seen.items()):
        hit = next((p for p in pred if p[0] == way and p[1][:3] == k[:3] and svc_covers(p[1][3], k[3])), None)
        rows.append(dict(way=way, key=k, ok=hit is not None, **s))
    missing = [p for p in sorted(pred) if not any(r["way"] == p[0] and r["key"][:3] == p[1][:3] and svc_covers(p[1][3], r["key"][3])
                                                 for r in rows)]
    return rows, missing


def report(old_p, new_p, spec, d, rows, missing, queries, nfound):
    bad = [r for r in rows if not r["ok"]]
    L = ["# 8-19 바꾸기 전 증명 — Batfish 차등 분석 vs 영향 분석 예측", "",
         f"- 지금: `{old_p}` · 바꿀 것: `{new_p}`" + (f" · **손 수정 흉내**: `{spec}`" if spec else ""),
         f"- Batfish 질의 {queries}번, 달라진 패킷 예 {nfound}개 → 통신 단위 {len(rows)}개로 묶음", "",
         f"## 결론: {'**일치** — 설정에서 달라지는 통신이 예측과 정확히 같음' if not bad and not missing else '**불일치** — 아래 ✕ 확인'}", "",
         "## Batfish 가 설정에서 찾은 변화", "",
         "| 변화 | 테넌트 | 출발 EPG | 도착 EPG | 서비스 | 종류 | 장비 | 예측(impact.py) | 바뀐 ACL 줄 |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        t, c, p, s = r["key"]
        L.append(f"| {r['way']} | {t} | {c} | {p} | {s} | {', '.join(sorted(r['kinds']))} | {', '.join(sorted(r['nodes']))} | "
                 f"{'○ 있음' if r['ok'] else '✕ **예측에 없음**'} | `{'; '.join(sorted(r['lines']))[:90]}` |")
    L += ["", "## 예측했는데 설정에 안 나타난 것", ""]
    L += [f"- ✕ {w} {k}" for w, k in missing] or ["- 없음"]
    L += ["", "## 영향 분석 예측 (비교 대상)", ""]
    L += [f"- 열림 {k}" for k in d["opened"]] + [f"- 닫힘 {k}" for k in d["closed"]]
    L += ["", "검사 범위: EPG·L3OUT ACL, TCP/UDP 는 출발지 포트 49152~65535(새 연결) 전체, ICMP 는 모든 type. "
          "응답 경로(echo-reply 등)는 거꾸로 방향 통신의 일부로 봄."]
    return "\n".join(L) + "\n", bool(bad or missing)


def main():
    from pybatfish.client.session import Session
    argv = sys.argv[1:]
    out = os.path.join(LAB8, "out", "batfish_diff.md")
    spec = None
    if "--out" in argv:
        i = argv.index("--out"); out = argv[i + 1]; del argv[i:i + 2]
    if "--inject" in argv:
        i = argv.index("--inject"); spec = argv[i + 1]; del argv[i:i + 2]
    old_p, new_p = argv[0], argv[1]
    m_old, m_new = M.Model(old_p), M.Model(new_p)
    d = AN.diff(m_old, m_new)
    bf = Session(host=os.environ.get("BATFISH_HOST", "localhost"))
    bf.set_network("lab8-diff")
    a1 = snap(bf, m_old, "base")
    a2 = snap(bf, m_new, "cand", spec)
    acls = {k: a1.get(k, set()) | a2.get(k, set()) for k in set(a1) | set(a2)}
    found, queries = enumerate_changes(bf, m_old, m_new, acls)
    rows, missing = compare(d, found)
    md, bad = report(os.path.relpath(old_p, LAB8), os.path.relpath(new_p, LAB8), spec, d, rows, missing, queries, len(found))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "w").write(md)
    print(md)
    sys.exit(5 if bad else 0)


if __name__ == "__main__":
    main()

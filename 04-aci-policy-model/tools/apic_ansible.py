#!/usr/bin/env python
"""8-35 같은 정책을 REST 도구(apic_push)와 cisco.aci Ansible 로 각각 배포해 APIC 에 남은 객체를 비교.

1. render_apic 결과(polUni 트리)를 풀어 Ansible 변수(out/ansible/aci_vars.yml)로 → 뿌리가 같음
2. REST 로 한 번에 POST → 스냅숏 A (config-only, 테넌트 아래 모든 객체) → 테넌트 삭제
3. ansible-playbook 실행 → 스냅숏 B → A 와 비교 (빠진 객체 · 더 생긴 객체 · 속성 차이)
4. ansible-playbook 한 번 더 → changed 0 이면 멱등
5. 정리: ansible-playbook -e st=absent → 테넌트 0 확인

사용: APIC_URL=... APIC_USER=... APIC_PASS=... python tools/apic_ansible.py [vars|run]
"""
import ipaddress
import json
import os
import re
import subprocess
import sys
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import apic_drift as DR  # noqa: E402
import apic_push as P  # noqa: E402
import model as M  # noqa: E402
import render_apic as RA  # noqa: E402

VARS = os.path.join(LAB8, "out", "ansible", "aci_vars.yml")
PLAY = os.path.join(LAB8, "ansible", "aci_lab8.yml")
ICMP = {"echo": "echo", "echo-rep": "echo_reply"}


def walk(o):
    (cls, b), = o.items()
    return cls, b.get("attributes", {}), b.get("children") or []


def to_vars(m):
    """polUni → 모듈별 목록. 객체 하나 = 목록 한 줄 = 모듈 호출 한 번"""
    V = {k: [] for k in ("tenants vrfs vzany bds subnets filters entries contracts subjects subject_filters "
                         "aps epgs epg_contracts l3outs extepgs extsubnets extepg_contracts pbr pbr_dest").split()}
    _, _, tns = walk(RA.payload(m, list(m.pol)))
    for t in tns:
        _, ta, tk = walk(t)
        tn = ta["name"]
        V["tenants"].append(dict(tenant=tn, descr=ta["descr"]))
        for o in tk:
            cls, a, ch = walk(o)
            if cls == "fvCtx":
                V["vrfs"].append(dict(tenant=tn, vrf=a["name"], enf=a["pcEnfPref"]))
                for z in ch:
                    for r in walk(z)[2]:
                        rc, ra, _ = walk(r)
                        V["vzany"].append(dict(tenant=tn, vrf=a["name"], contract=ra["tnVzBrCPName"],
                                               type="consumer" if rc == "vzRsAnyToCons" else "provider"))
            elif cls == "fvBD":
                vrf = next(walk(c)[1]["tnFvCtxName"] for c in ch if walk(c)[0] == "fvRsCtx")
                V["bds"].append(dict(tenant=tn, bd=a["name"], vrf=vrf, descr=a["descr"]))
                for c in ch:
                    cc, ca, _ = walk(c)
                    if cc == "fvSubnet":
                        ip = ipaddress.ip_interface(ca["ip"])
                        V["subnets"].append(dict(tenant=tn, bd=a["name"], gw=str(ip.ip), mask=ip.network.prefixlen, scope=[ca["scope"]]))
            elif cls == "vzFilter":
                V["filters"].append(dict(tenant=tn, filter=a["name"]))
                for e in ch:
                    _, ea, _ = walk(e)
                    row = dict(tenant=tn, filter=a["name"], entry=ea["name"], ether_type=ea["etherT"])
                    if "prot" in ea:
                        row["proto"] = ea["prot"]
                    if "dFromPort" in ea:
                        row.update(dfrom=ea["dFromPort"], dto=ea["dToPort"])
                    if "icmpv4T" in ea:
                        row["icmp"] = ICMP[ea["icmpv4T"]]
                    V["entries"].append(row)
            elif cls == "vzBrCP":
                V["contracts"].append(dict(tenant=tn, contract=a["name"], scope=a["scope"]))
                for s in ch:
                    _, sa, sk = walk(s)
                    terms = [walk(x) for x in sk]
                    oneway = any(tc in ("vzInTerm", "vzOutTerm") for tc, _, _ in terms)
                    V["subjects"].append(dict(tenant=tn, contract=a["name"], subject=sa["name"],
                                              rev=sa.get("revFltPorts", "yes") == "yes", both="one-way" if oneway else "both"))
                    for tc, ta2, tk2 in terms:
                        if tc == "vzRsSubjFiltAtt":
                            V["subject_filters"].append(dict(tenant=tn, contract=a["name"], subject=sa["name"],
                                                             filter=ta2["tnVzFilterName"], direction="both"))
                        else:
                            for r in tk2:
                                V["subject_filters"].append(dict(tenant=tn, contract=a["name"], subject=sa["name"], filter=walk(r)[1]["tnVzFilterName"],
                                                                 direction="consumer_to_provider" if tc == "vzInTerm" else "provider_to_consumer"))
            elif cls == "fvAp":
                V["aps"].append(dict(tenant=tn, ap=a["name"]))
                for e in ch:
                    _, ea, ek = walk(e)
                    bd = next(walk(c)[1]["tnFvBDName"] for c in ek if walk(c)[0] == "fvRsBd")
                    V["epgs"].append(dict(tenant=tn, ap=a["name"], epg=ea["name"], bd=bd))
                    for c in ek:
                        cc, ca, _ = walk(c)
                        if cc in ("fvRsCons", "fvRsProv"):
                            V["epg_contracts"].append(dict(tenant=tn, ap=a["name"], epg=ea["name"], contract=ca["tnVzBrCPName"],
                                                           type="consumer" if cc == "fvRsCons" else "provider"))
            elif cls == "l3extOut":
                vrf = next(walk(c)[1]["tnFvCtxName"] for c in ch if walk(c)[0] == "l3extRsEctx")
                V["l3outs"].append(dict(tenant=tn, l3out=a["name"], vrf=vrf, descr=a["descr"]))
                for x in ch:
                    xc, xa, xk = walk(x)
                    if xc != "l3extInstP":
                        continue
                    V["extepgs"].append(dict(tenant=tn, l3out=a["name"], extepg=xa["name"]))
                    for c in xk:
                        cc, ca, _ = walk(c)
                        if cc == "l3extSubnet":
                            V["extsubnets"].append(dict(tenant=tn, l3out=a["name"], extepg=xa["name"], ip=ca["ip"], scope=[ca["scope"]]))
                        else:
                            V["extepg_contracts"].append(dict(tenant=tn, l3out=a["name"], extepg=xa["name"], contract=ca["tnVzBrCPName"],
                                                              type="consumer" if cc == "fvRsCons" else "provider"))
            elif cls == "vnsSvcCont":
                for p in ch:
                    _, pa, pk = walk(p)
                    V["pbr"].append(dict(tenant=tn, policy=pa["name"]))
                    for d in pk:
                        _, da, _ = walk(d)
                        V["pbr_dest"].append(dict(tenant=tn, policy=pa["name"], ip=da["ip"], mac=da["mac"], descr=da["descr"]))
            else:
                raise SystemExit(f"모르는 객체 {cls} — to_vars 에 추가 필요")
    return V


def playbook(extra=()):
    t0 = time.time()
    r = subprocess.run(["ansible-playbook", PLAY, "-e", "@" + VARS, *extra], capture_output=True, text=True,
                       env=dict(os.environ, ANSIBLE_STDOUT_CALLBACK="default", ANSIBLE_NOCOLOR="1"))
    dt = time.time() - t0
    rec = re.search(r"localhost\s+:\s+ok=(\d+)\s+changed=(\d+)\s+unreachable=(\d+)\s+failed=(\d+)", r.stdout)
    calls = len(re.findall(r"^(ok|changed): \[localhost\] => \(item=", r.stdout, re.M))
    if not rec or int(rec[4]):
        print(r.stdout[-4000:], r.stderr[-2000:])
        raise SystemExit("ansible-playbook 실패")
    return dict(sec=round(dt, 1), ok=int(rec[1]), changed=int(rec[2]), items=calls,
                changed_items=len(re.findall(r"^changed: \[localhost\] => \(item=", r.stdout, re.M)))


def main():
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    V = to_vars(m)
    os.makedirs(os.path.dirname(VARS), exist_ok=True)
    with open(VARS, "w", encoding="utf-8") as f:
        f.write("# tools/apic_ansible.py 가 policy/aci.yml → render_apic → 모듈별 목록으로 만듦 (손으로 고치지 않음)\n")
        yaml.safe_dump(V, f, allow_unicode=True, sort_keys=False, width=200)
    n_items = sum(len(v) for v in V.values())
    print("변수:", os.path.relpath(VARS, LAB8), {k: len(v) for k, v in V.items() if v}, "합계", n_items)
    if sys.argv[1:2] == ["vars"]:
        return
    env = os.environ
    api = P.Apic(env["APIC_URL"], env["APIC_USER"], env["APIC_PASS"])
    tenants = list(m.pol)
    # 1) REST
    t0 = time.time()
    api.post("/api/mo/uni.json", RA.payload(m, tenants))
    rest_sec = time.time() - t0
    A = DR.snapshot(api, tenants)
    print(f"REST: POST 1번 {rest_sec:.1f}초 → 객체 {len(A)}")
    api.post("/api/mo/uni.json", RA.payload(m, tenants, delete=True))
    time.sleep(3)
    left = [x for x in api.get("/api/class/fvTenant.json")["imdata"] if x["fvTenant"]["attributes"]["name"].startswith(RA.PREFIX)]
    print("REST 결과 지움, 남은 LAB8 테넌트", len(left))
    # 2) Ansible 첫 실행
    r1 = playbook()
    B = DR.snapshot(api, tenants)
    miss, extra, chg = DR.diff(A, B)
    print(f"Ansible 1회: {r1} → 객체 {len(B)} · 빠짐 {len(miss)} · 더 생김 {len(extra)} · 속성 차이 {len(chg)}")
    # 3) 두 번째 (멱등)
    r2 = playbook()
    print(f"Ansible 2회: {r2}")
    # 4) 정리
    r3 = playbook(["-e", "st=absent"])
    time.sleep(3)
    left = [x["fvTenant"]["attributes"]["name"] for x in api.get("/api/class/fvTenant.json")["imdata"]
            if x["fvTenant"]["attributes"]["name"].startswith(RA.PREFIX)]
    print(f"정리: {r3} · 남은 LAB8 테넌트 {left}")
    res = dict(objects_rest=len(A), objects_ansible=len(B), rest_sec=round(rest_sec, 1), run1=r1, run2=r2, absent=r3,
               miss=[DR.short(x) for x in miss], extra=[DR.short(x) for x in extra],
               changed=[(x, {k: list(v) for k, v in d.items()}) for x, d in chg], items=n_items,
               per_module={k: len(v) for k, v in V.items() if v}, left=left)
    json.dump(res, open(os.path.join(LAB8, "out", "apic_ansible.json"), "w"), ensure_ascii=False, indent=1)
    report(res)


def report(r):
    same = not r["miss"] and not r["extra"] and not r["changed"]
    L = ["# 8-35 같은 정책을 REST 도구와 cisco.aci Ansible 로 — APIC 에 남은 것 비교", "",
         "`policy/aci.yml` 하나에서 출발. REST 도구는 render_apic 트리를 POST 한 번으로, Ansible 은 같은 트리를 모듈별 목록으로 풀어 "
         "(`out/ansible/aci_vars.yml`) `ansible/aci_lab8.yml` 로 올렸다. 각각 올린 직후 테넌트 아래 객체를 설정 속성(config-only)까지 찍어 비교.", "",
         "| | REST (apic_push) | Ansible (cisco.aci 2.13) |", "|---|---|---|",
         f"| APIC 호출 | POST 1번 | 모듈 호출 {r['run1']['items']}번 (호출마다 로그인) |",
         f"| 걸린 시간 | {r['rest_sec']}초 | {r['run1']['sec']}초 |",
         f"| 남은 객체 | {r['objects_rest']} | {r['objects_ansible']} |",
         f"| 다시 실행 | 같은 POST (바뀐 것 알 수 없음) | {r['run2']['sec']}초, changed {r['run2']['changed_items']}건 {'→ **멱등**' if r['run2']['changed_items'] == 0 else ''} |",
         f"| 지우기 | 테넌트 status=deleted | `-e st=absent` {r['absent']['sec']}초 |", "",
         f"객체 비교: 빠짐 {len(r['miss'])} · 더 생김 {len(r['extra'])} · 속성 차이 {len(r['changed'])} → {'**같음**' if same else '차이 있음'}", ""]
    for x in r["miss"]:
        L.append(f"- Ansible 에 없음 `{x}`")
    for x in r["extra"]:
        L.append(f"- Ansible 에만 있음 `{x}`")
    for x, d in r["changed"]:
        L.append(f"- 속성 `{DR.short(x)}`: " + ", ".join(f"{k} REST={v[0]} / Ansible={v[1]}" for k, v in d.items()))
    L += ["", "모듈별 호출 수: " + ", ".join(f"{k} {v}" for k, v in r["per_module"].items()), "",
          f"정리 뒤 남은 LAB8 테넌트: {len(r['left'])}"]
    open(os.path.join(LAB8, "out", "apic_ansible.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()

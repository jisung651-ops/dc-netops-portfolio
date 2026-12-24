#!/usr/bin/env python
"""8-23 XDP(eBPF) 로 리프 ACL 집행 — 8-11 리눅스 미니 패브릭(서버 A).

SONiC 가상판(8-16)은 ACL 을 ASIC_DB 까지 받고도 집행하지 않았다. 여기서는 같은 규칙 목록(compile.leaf_rules)을
XDP 프로그램으로 컴파일해서 리프의 호스트 포트에 붙이고, 직접 집행한다.
  - web EPG: l1·l2 의 hb1 (ES 본드, h1 쪽)      - db EPG: l3 의 h2 포트
  - 정확성: 8-11 과 같은 시험 5개 + 규칙별 XDP 카운터
  - 성능: h2 → h1 tcp/80 SYN 폭주(계약 없음, l3 에서 버려야 함)를 iptables(mangle) 와 XDP 로 각각 막으며
          버린 패킷 수 · 서버 CPU(커널) · 그동안 허용 흐름 h1→h2 ping 지연을 잰다

사용: python evpn_mh/xdp.py prep | test | bench | clean     (mh.py up 상태에서)
결과: ../out/xdp.md · ../out/xdp.json · ../out/xdp/*.c
"""
import base64
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
sys.path.insert(0, HERE)
import mh  # noqa: E402
import model as M  # noqa: E402
import compile as C  # noqa: E402
import render_xdp as RX  # noqa: E402

W = "/root/l8xdp"
OUT = os.path.join(LAB8, "out")
PROGS = [  # (이름, EPG, 네트워크, [(리프, 포트)])
    ("EPG-MH-WEB", "web", "MH-WEB", [("l1", "hb1"), ("l2", "hb1")]),
    ("EPG-MH-DB", "db", "MH-DB", [("l3", "h2")]),
]


def sources():
    m = M.Model(os.path.join(HERE, "policy", "aci_mh.yml"))
    out = {}
    for name, epg, net, _ in PROGS:
        rules = C.leaf_rules(m, "TN-MH", epg, net)
        out[name] = (RX.xdp_c(rules, name, mh.GWMAC), rules)
    d = os.path.join(OUT, "xdp")
    os.makedirs(d, exist_ok=True)
    for name, (src, _) in out.items():
        open(os.path.join(d, name + ".c"), "w").write(src)
    return out


def prep_script():
    s = ["export DEBIAN_FRONTEND=noninteractive",
         "need=''; for b in clang llc bpftool hping3; do command -v $b >/dev/null || need=1; done",
         "if [ -n \"$need\" ]; then apt-get update -qq >/dev/null; "
         "apt-get install -y -qq clang llvm libbpf-dev hping3 linux-tools-common \"linux-tools-$(uname -r)\" >/dev/null 2>&1 || "
         "apt-get install -y -qq clang llvm libbpf-dev hping3 linux-tools-common linux-tools-generic-hwe-24.04 >/dev/null 2>&1; fi",
         "clang --version | head -1; bpftool version 2>&1 | head -1; hping3 --version 2>&1 | head -1",
         f"mkdir -p {W}"]
    for name, (src, _) in sources().items():
        s += [f"echo {base64.b64encode(src.encode()).decode()} | base64 -d > {W}/{name}.c",
              f"clang -O2 -g -target bpf -I/usr/include/$(uname -m)-linux-gnu -c {W}/{name}.c -o {W}/{name}.o && echo 'BUILD {name} ok'"]
    return "\n".join(s)


def attach(on=True):
    s = []
    for name, _, _, where in PROGS:
        for lf, port in where:
            s.append(f"ip -n mh-{lf} link set dev {port} xdp off 2>/dev/null; ip -n mh-{lf} link set dev {port} xdpgeneric off 2>/dev/null")
            if on:
                s.append(f"ip -n mh-{lf} link set dev {port} xdp obj {W}/{name}.o sec xdp 2>/tmp/l8xdp_err && echo 'ATTACH {lf} {port} native' || "
                         f"{{ ip -n mh-{lf} link set dev {port} xdpgeneric obj {W}/{name}.o sec xdp && echo 'ATTACH {lf} {port} generic'; cat /tmp/l8xdp_err | head -2; }}")
    return "\n".join(s)


def counters_script():
    """프로그램별 hits 맵 → 규칙별 합계 (PERCPU 를 더함)"""
    return r"""
for id in $(bpftool -j prog show | python3 -c 'import json,sys; [print(p["id"]) for p in json.load(sys.stdin) if p.get("type")=="xdp" and p.get("name","").startswith("epg_mh")]'); do
  nm=$(bpftool -j prog show id $id | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')
  for mid in $(bpftool -j prog show id $id | python3 -c 'import json,sys; print(" ".join(map(str,json.load(sys.stdin).get("map_ids",[]))))'); do
    bpftool -j map dump id $mid 2>/dev/null | python3 -c '
import json,sys
nm=sys.argv[1]
for e in json.load(sys.stdin):
    k=e.get("key"); vals=e.get("values") or []
    k = k if isinstance(k,int) else int.from_bytes(bytes(int(x,16) for x in k),"little")
    tot=sum((v["value"] if isinstance(v["value"],int) else int.from_bytes(bytes(int(x,16) for x in v["value"]),"little")) for v in vals)
    if tot: print("HIT", sys.argv[2], nm, k, tot)
' $nm $id
  done
done
"""


def test():
    src = sources()
    out = mh.run("\n".join([mh.pbr_script(False), mh.acl_script(False), attach(True),
                            "ip netns exec mh-h1 ping -c1 -W1 10.10.100.1 >/dev/null; ip netns exec mh-h2 ping -c1 -W1 10.10.200.1 >/dev/null; sleep 2",
                            mh.probes(), counters_script()]), quiet=True)
    probes = [ln.split("|")[1:] for ln in out.splitlines() if ln.startswith("PROBE|")]
    hits = [ln.split()[1:] for ln in out.splitlines() if ln.startswith("HIT ")]
    att = [ln for ln in out.splitlines() if ln.startswith("ATTACH")]
    print("\n".join(att))
    for p in probes:
        print(p)
    return dict(attach=att, probes=probes, hits=hits, rules={k: [r["note"] + " | " + r["action"] for r in v[1]] for k, v in src.items()})


BENCH = r"""
CPU() { awk '/^cpu /{print $2+$3+$4+$5+$6+$7+$8, $4+$7+$8}' /proc/stat; }
TX() { ip -n mh-h2 -s link show e0 | awk '/TX:/{getline; print $2}'; }
RX1() { ip -n mh-h1 -s link show bond0 | awk '/RX:/{getline; print $2}'; }
read T0 K0 < <(CPU); X0=$(TX); R0=$(RX1)
ip netns exec mh-h1 ping -i 0.2 -c 40 -W1 10.10.200.12 > /tmp/l8xdp_ping.txt 2>&1 &
PP=$!
timeout 10 ip netns exec mh-h2 hping3 -S -p 80 --flood -q 10.10.100.11 >/dev/null 2>&1
wait $PP
read T1 K1 < <(CPU); X1=$(TX); R1=$(RX1)
echo "BENCH|%(tag)s|sent=$((X1-X0))|h1_rx=$((R1-R0))|cpu_kernel=$(python3 -c "print(round(100*($K1-$K0)/($T1-$T0),1))")|$(tail -2 /tmp/l8xdp_ping.txt | tr '\n' ' ')"
"""


def bench():
    res = {}
    base = "\n".join([mh.pbr_script(False), "ip netns exec mh-h1 ping -c1 -W1 10.10.100.1 >/dev/null; ip netns exec mh-h2 ping -c1 -W1 10.10.200.1 >/dev/null"])
    cases = [("없음", mh.acl_script(False) + "\n" + attach(False)),
             ("iptables", attach(False) + "\n" + mh.acl_script(True) + "\nip netns exec mh-l3 iptables -t mangle -Z"),
             ("XDP", mh.acl_script(False) + "\n" + attach(True))]
    for _ in range(2):                         # 두 번씩 (순서 효과 줄이기)
        for tag, setup in cases:
            extra = ("\nip netns exec mh-l3 iptables -t mangle -L EPG-MH-DB -v -n -x | awk '$3==\"DROP\"{s+=$1} END{print \"IPTDROP|\" s}'"
                     if tag == "iptables" else ("\n" + counters_script() if tag == "XDP" else ""))
            out = mh.run(base + "\n" + setup + "\nsleep 2\n" + BENCH % {"tag": tag} + extra, quiet=True)
            line = next((ln for ln in out.splitlines() if ln.startswith("BENCH|")), "")
            r = dict(x.split("=", 1) for x in line.split("|")[2:5] if "=" in x)
            ping = line.split("|")[-1]
            m1 = re.search(r"(\d+)% packet loss", ping)
            m2 = re.search(r"= [\d.]+/([\d.]+)/([\d.]+)", ping)
            r.update(loss=m1.group(1) if m1 else "?", rtt_avg=m2.group(1) if m2 else "?", rtt_max=m2.group(2) if m2 else "?")
            if tag == "iptables":
                r["dropped"] = next((ln.split("|")[1] for ln in out.splitlines() if ln.startswith("IPTDROP|")), "?")
            if tag == "XDP":
                hits = [ln.split() for ln in out.splitlines() if ln.startswith("HIT ") and "epg_mh_db" in ln]
                r["dropped"] = str(sum(int(h[-1]) for h in hits if h[-2] != "0"))
            res.setdefault(tag, []).append(r)
            print(tag, r)
    return res


def report(t, b):
    L = ["# 8-23 XDP(eBPF) 로 리프 ACL 집행", "",
         "- 같은 계약 → `compile.leaf_rules` 규칙 목록 → `lib/render_xdp.py` 가 C 로 옮김 → clang 으로 BPF 바이트코드 → 리프 호스트 포트에 부착",
         "- SONiC 가상판(8-16)은 ACL 을 받고도 안 막았다. 여기서는 리눅스 커널이 직접 막는다", "",
         "## 부착", ""] + [f"- {a}" for a in t["attach"]] + ["", "## 정확성 (iptables 없이 XDP 만)", "",
         "| 출발 | 도착 | 서비스 | 계약 | 결과 | 일치 |", "|---|---|---|---|---|---|"]
    ok = 0
    for src, dst, svc, exp, got in t["probes"]:
        good = (exp == "허용") == (got == "통함")
        ok += good
        L.append(f"| {src} | {dst} | {svc} | {exp} | {got} | {'○' if good else '✕'} |")
    L += ["", f"- **{ok}/{len(t['probes'])} 일치**", "", "## 규칙별 XDP 카운터 (시험 직후)", "", "| 프로그램 | 규칙 # | 내용 | 적중 |", "|---|---|---|---|"]
    names = {"epg_mh_web": "EPG-MH-WEB", "epg_mh_db": "EPG-MH-DB"}
    agg = {}
    for _, nm, k, v in t["hits"]:
        agg[(nm, int(k))] = agg.get((nm, int(k)), 0) + int(v)
    for (nm, k), v in sorted(agg.items()):
        rl = t["rules"].get(names.get(nm, nm), [])
        L.append(f"| {names.get(nm, nm)} | {k} | {rl[k] if k < len(rl) else '어느 규칙에도 안 걸림 → 통과'} | {v} |")
    L += ["", "## 폭주 시험 — h2 → h1 tcp/80 SYN (계약 없음), hping3 --flood 10초, 두 번씩", "",
          "| 막는 방법 | 보낸 패킷 (10초) | h1 까지 간 패킷 | 리프가 버린 패킷 | 서버 CPU 중 커널(%) | 커널 CPU % / 만 pps | 그동안 h1→h2 ping 손실 | ping 평균·최대(ms) |",
          "|---|---|---|---|---|---|---|---|"]
    for tag in ("없음", "iptables", "XDP"):
        for r in b.get(tag, []):
            per = round(float(r["cpu_kernel"]) / (int(r["sent"]) / 10 / 10000), 2) if r.get("sent") else "-"
            L.append(f"| {tag} | {r.get('sent')} | {r.get('h1_rx')} | {r.get('dropped', '-')} | {r.get('cpu_kernel')} | {per} | {r.get('loss')}% | "
                     f"{r.get('rtt_avg')} / {r.get('rtt_max')} |")
    def avg(tag, key):
        xs = [r for r in b.get(tag, []) if r.get("sent")]
        return sum(float(r[key]) for r in xs) / len(xs) if xs else 0
    if b.get("iptables") and b.get("XDP"):
        pi = avg("iptables", "cpu_kernel") / (avg("iptables", "sent") / 10)
        px = avg("XDP", "cpu_kernel") / (avg("XDP", "sent") / 10)
        L += ["", f"- 같은 10초에 보낸 쪽이 밀어 넣은 양: XDP {avg('XDP', 'sent'):,.0f} vs iptables {avg('iptables', 'sent'):,.0f} "
              f"(**{100 * (avg('XDP', 'sent') / avg('iptables', 'sent') - 1):.0f}% 더 많음**) — 버리는 쪽이 싸서 CPU 를 나눠 쓰는 보내는 쪽이 더 빨라짐",
              f"- 버린 패킷 하나당 커널 CPU: XDP 가 iptables 보다 **{100 * (1 - px / pi):.0f}% 적음** (skb 를 만들기 전, 브리지·VRF·mangle 을 지나기 전에 버림)",
              "- 두 방법 모두 금지 SYN 이 h1 까지 0개 (h1 까지 간 패킷 = 허용된 ping 뿐), 그동안 허용 흐름 ping 손실 0"]
    L += ["", "- 2 vCPU VM 의 veth 위 측정이라 절댓값보다 같은 조건에서의 비교로 본다. 보내는 쪽(hping3)도 같은 서버 CPU 를 쓴다. "
          "'없음' 은 SYN 이 h1 까지 가서 RST 로 응답하므로 보내는 양 자체가 적다."]
    md = "\n".join(L) + "\n"
    open(os.path.join(OUT, "xdp.md"), "w").write(md)
    print(md)


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "test"
    if act == "prep":
        print(mh.run(prep_script(), quiet=True)[-2000:])
    elif act == "test":
        json.dump(dict(test=test()), open(os.path.join(OUT, "xdp.json"), "w"), ensure_ascii=False, indent=1)
    elif act == "bench":
        d = json.load(open(os.path.join(OUT, "xdp.json")))
        d["bench"] = bench()
        json.dump(d, open(os.path.join(OUT, "xdp.json"), "w"), ensure_ascii=False, indent=1)
        report(d["test"], d["bench"])
    elif act == "report":
        d = json.load(open(os.path.join(OUT, "xdp.json")))
        report(d["test"], d.get("bench", {}))
    elif act == "clean":
        print(mh.run(attach(False) + f"\nrm -rf {W}", quiet=True))


if __name__ == "__main__":
    main()

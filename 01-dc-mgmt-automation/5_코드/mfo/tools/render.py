#!/usr/bin/env python3
"""정책 파일 → 장비별 설정 문장 생성 (장비에 넣지 않고 파일로만 만든다).

사용:
  mfo/run render                          테넌트 설정 (leaf·bgw) → mfo/out/<장비>.cfg
  mfo/run render --device A-OLEAF1        한 대만, 화면에 출력
  mfo/run render --old 이전정책.yml       이전 → 현재 정책에서 빠진 것만 회수 설정 (<장비>.delete.cfg)
  mfo/run render --mgmt                   관리 기본 설정 (모든 Nexus·Arista) → <장비>.mgmt.cfg
  --plain                                 주석 줄을 뺀 장비 투입용 (Ansible이 이 옵션으로 호출)

관리 기본 설정의 암호·SNMP 커뮤니티 기본값은 CHANGE_ME / CHANGE_ME_SNMP (11/29 결정).
  환경 변수 MFO_DEVICE_PASSWORD, MFO_SNMP_COMMUNITY 를 주면 그 값이 우선
생성 전에 정책·장비 목록 검사를 먼저 돌리고, 오류가 있으면 만들지 않는다.
나중에 Ansible 플레이북이 같은 templates/*.j2 를 그대로 쓴다.
"""
import argparse
import os
import sys

import jinja2

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
import policy as P  # noqa: E402
import baseline as B  # noqa: E402  호스트 포트 보호 (12/02)

MFO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def mac_eos(mac):
    """0000.2222.3333 → 00:00:22:22:33:33 (Arista 표기)"""
    h = str(mac).replace(".", "").lower()
    return ":".join(h[i:i + 2] for i in range(0, 12, 2))


def env():
    e = jinja2.Environment(
        loader=jinja2.FileSystemLoader(os.path.join(MFO, "templates")),
        trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
        undefined=jinja2.StrictUndefined,
    )
    e.filters["mac_eos"] = mac_eos
    e.filters["ipif"] = lambda x: __import__("ipaddress").ip_interface(str(x))   # F&L 게이트웨이 계산 (12/01)
    return e


def vlan_list(vids):
    """[110, 310, 3901, 3902] → '110,310,3901-3902' (NX-OS 가 running-config 에 쓰는 모양)"""
    out, run = [], []
    for v in sorted(set(vids)):
        if run and v == run[-1] + 1:
            run.append(v)
            continue
        if run:
            out.append(str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}")
        run = [v]
    if run:
        out.append(str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}")
    return ",".join(out)


def tenant_ctx(inv, device, defaults, vrfs, networks, all_networks=None, filters=()):
    """테넌트 템플릿 변수 (render·콘솔 공용)
    F&L 사이트(12/01)는 추가로: site 값, 테넌트별 핸드오프·서브넷, BVTEP 번호(HSRP), 피어링크 VLAN 전체 목록
    all_networks = 이 장비에 있어야 할 전체 네트워크 (피어링크·STP 줄은 전체 목록 한 줄이라 일부만 배포할 때도 전체가 필요)
    filters = BGW 사이트 간 경로 필터의 테넌트 대역 줄 (P.evpn_filters / removed_filters, 12/03)"""
    site = inv["sites"][device["site"]]
    ctx = dict(device=device, asn=device.get("asn", site["asn"]), defaults=defaults,
               vrfs=vrfs, networks=networks, lo0=P.lo0(inv, device), site=site, peer_vlans="",
               filters=list(filters))
    if device.get("overlay") != "flood-learn" and device.get("vpc_peer_link"):
        # 2세대 vPC 리프 (12/02): peer-link 허용 VLAN = 이 장비 테넌트 VLAN + L3 VNI VLAN 은 빼고 + 인프라 VLAN (구축 값 '310,3901' 모양)
        #   원격에서 공용 VTEP 주소로 온 트래픽이 반대 리프에 떨어지면 peer-link 로 넘겨야 함 → 새 VLAN 이 빠지면 단일 연결 호스트가 끊김
        nets = networks if all_networks is None else all_networks
        ctx["peer_vlans"] = vlan_list([n["vlan"] for n in nets] + list(device.get("infra_vlans") or [])) if nets else ""
    if device.get("overlay") == "flood-learn":
        import ipaddress
        ho, own, remote = {}, {}, {}
        for t in vrfs:
            ho[t["name"]] = P.handoffs(inv, device, t)
            own[t["name"]], remote[t["name"]] = [], []
            for n in t.get("networks") or []:
                for s_ in n["sites"]:
                    g = P.gw_for(n, s_)
                    if g:
                        (own if s_ == device["site"] else remote)[t["name"]].append(str(ipaddress.ip_interface(g).network))
        nets = networks if all_networks is None else all_networks
        infra = (site.get("infra_vlans") or {}).get(device["role"], [])
        ctx.update(handoffs=ho, own_subnets=own, remote_subnets=remote, ho_names=[k for k, v in ho.items() if v],
                   vtep_idx=int(device["name"][-1]) if device["name"][-1].isdigit() else 1,
                   peer_vlans=vlan_list([n["vlan"] for n in nets] + list(infra)) if nets else "")
    return ctx


def short(path):
    r = os.path.relpath(path)
    return path if r.startswith("../..") else r


def load(path, label):
    try:
        return P.load_yaml(path)
    except Exception as e:  # 파일 없음, YAML 문법 오류
        print(f"[중단] {label}을(를) 읽지 못함: {e}")
        sys.exit(2)


def check(path, label):
    pol = load(path, f"{label} 정책")
    errors, _ = P.validate(pol)
    if errors:
        print(f"[중단] {label} 정책에 오류 {len(errors)}건 — 먼저 'mfo/run validate {path}' 로 확인")
        for e in errors[:10]:
            print(f"  - {e}")
        sys.exit(1)
    return pol


def secrets():
    return (os.environ.get("MFO_DEVICE_PASSWORD") or "CHANGE_ME",
            os.environ.get("MFO_SNMP_COMMUNITY") or "CHANGE_ME_SNMP")


def main():
    ap = argparse.ArgumentParser(description="MFO 설정 생성")
    ap.add_argument("--policy", default=os.path.join(MFO, "policy", "tenants.yml"))
    ap.add_argument("--inventory", default=os.path.join(MFO, "inventory", "devices.yml"))
    ap.add_argument("--old", help="이전 정책 파일 — 주면 빠진 것만 회수 설정을 만든다")
    ap.add_argument("--mgmt", action="store_true", help="관리 기본 설정 (Day-1) 생성")
    ap.add_argument("--device", help="한 장비만 (화면 출력)")
    ap.add_argument("--out", default=os.path.join(MFO, "out"))
    ap.add_argument("--plain", action="store_true", help="주석(!) 줄을 빼고 장비에 넣을 문장만 (Ansible 배포용)")
    a = ap.parse_args()
    if a.mgmt and a.old:
        print("[중단] --mgmt 와 --old 는 같이 쓰지 않음")
        return 1

    inv = P.annotate(load(a.inventory, "장비 목록"))
    inv_err = P.validate_inventory(inv)
    if inv_err:
        print(f"[중단] 장비 목록 오류 {len(inv_err)}건")
        for e in inv_err[:10]:
            print(f"  - {e}")
        return 1
    new = check(a.policy, "현재")             # --mgmt 도 정책 mgmt: 절을 읽음 (12/02)
    old = check(a.old, "이전") if a.old else None

    devices = inv["devices"]
    if a.device:
        devices = [d for d in devices if d["name"] == a.device]
        if not devices:
            print(f"[중단] 장비 목록에 {a.device} 없음")
            return 1

    e = env()
    os.makedirs(a.out, exist_ok=True)
    if a.mgmt:
        pw, comm = secrets()
        print(f"관리 기본 설정: {short(a.inventory)}  (커뮤니티 {comm})")
    else:
        print(f"정책: {short(a.policy)}" + (f"  (이전: {short(a.old)})" if a.old else ""))

    for d in devices:
        if a.mgmt:
            tpl, suffix, what = f"mgmt_{d['platform']}.j2", ".mgmt.cfg", "관리"
            ctx = dict(device=d, m=P.mgmt_context(inv, d, pw, comm, new))
            summary = f"관리 IP {d['mgmt_ip']}"
        else:
            if d["role"] not in P.TENANT_ROLES:
                continue  # spine 은 테넌트 설정 없음
            if old is not None:
                vrfs, nets = P.removed(old, new, d)
                flt = P.removed_filters(old, new, d)
                tpl, suffix, what = P.template_name(d, delete=True), ".delete.cfg", "회수"
                if not vrfs and not nets and not flt:
                    if not a.device:
                        print(f"  {d['name']:10} 회수할 것 없음")
                    continue
            else:
                vrfs, nets = P.placement(new, d)
                flt = P.evpn_filters(new, d)
                tpl, suffix, what = P.template_name(d), ".cfg", "생성"
            ctx = tenant_ctx(inv, d, new["defaults"], vrfs, nets, all_networks=P.placement(new, d)[1], filters=flt)
            summary = f"VRF {len(vrfs)} / 네트워크 {len(nets)}" + (f" / 대역 줄 {len(flt)}" if flt else "")
        text = e.get_template(tpl).render(**ctx)
        if a.mgmt:                                   # 호스트 포트 보호 (정책 edge: 절, 12/02)
            edge = B.want_edge(new, inv, d)
            prot = B.want_protect(new, inv, d)
            if prot:
                text = text.rstrip("\n") + "\n! ---- 보조 보호 (정책 protect:) ----\n" + prot
            if edge:
                text = text.rstrip("\n") + "\n! ---- 호스트 포트 보호 (정책 edge:) ----\n" + edge
        if a.plain:
            text = "\n".join(l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("!")) + "\n"
        if a.device:
            print(text)
            continue
        path = os.path.join(a.out, d["name"] + suffix)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"  {d['name']:10} {what}  {summary}  → {short(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""설정 비교: 들여쓰기 구조(부모 줄 포함)로 의도 줄과 장비 running-config 를 맞춰 본다.

  missing(의도 줄, running)   장비에 없는 의도 줄 (부모 줄과 함께) → 미리 보기 · 넣을 줄
  present(경로, running)      그 줄이 장비에 있는지 → 지울 줄 거르기
  extra(플랫폼, running, 의도) 의도에 없는 테넌트 VRF · VNI (누가 손으로 넣은 것)
"""
import re

# 장비가 기본값이라 running-config 에 안 보여 주는 줄 (있어야 할 줄로 세지 않음)
HIDDEN = {
    "nxos": {"no shutdown", "switchport", "switchport mode access"},
    "eos": {"no shutdown", "switchport", "switchport mode access"},
}
SKIP = re.compile(r"^(!|version |end$|Command: |Running configuration|Time: |Building configuration)")


def _norm(line):
    return " ".join(line.split())


def paths(lines):
    """줄 목록(들여쓰기 있음) → [(부모…, 줄)] 순서대로"""
    out, stack = [], []          # stack: [(들여쓰기, 정규화 줄)]
    for raw in lines:
        if not raw.strip() or SKIP.match(raw.strip()):
            continue
        ind = len(raw) - len(raw.lstrip(" "))
        while stack and stack[-1][0] >= ind:
            stack.pop()
        node = _norm(raw)
        out.append(tuple(s[1] for s in stack) + (node,))
        stack.append((ind, node))
    return out


def tree(text):
    return set(paths(text.splitlines()))


BOTH = re.compile(r"^route-target both (.+)$")


# 기본 포트를 붙여 보여 주는 줄: EOS 4.25 는 'logging vrf X host Y' 를 '... 514' 로 (4.29 는 안 붙임, 12/26)
DEFAULT_PORT = re.compile(r"^logging (?:vrf \S+ )?host \S+$")


def _shown_as(p, have):
    """장비가 다른 모양으로 보여 주는 줄: NX-OS 는 'route-target both X' 를 import · export 두 줄로 펼친다 (12/26)"""
    m = BOTH.match(p[-1])
    if m:
        return all(p[:-1] + (f"route-target {k} {m.group(1)}",) in have for k in ("import", "export"))
    if DEFAULT_PORT.match(p[-1]):
        return p[:-1] + (p[-1] + " 514",) in have
    return False


# 기본값이 '꺼짐'이라 켜 두면 'no shutdown' 을 보여 주는 곳: NX-OS SVI (L2 포트는 기본 켜짐이라 안 보임)
SHOWN = {"nxos": re.compile(r"^interface Vlan\d+$")}


def _hidden_ok(p, have, hidden, platform=""):
    """기본값 줄은 장비가 안 보여 준다. 그래도 부모(인터페이스)가 장비에 있어야 있는 것으로 친다.
    새 인터페이스면 보내야 하고 (12/26 새 SVI 가 shutdown 으로 남음), 'no shutdown' 은 'shutdown' 이 보이면 빠진 것."""
    if p[-1] not in hidden:
        return False
    par = p[:-1]
    if par and par not in have:
        return False
    if par and platform in SHOWN and SHOWN[platform].match(par[-1]):
        return False
    if p[-1] == "no shutdown" and par + ("shutdown",) in have:
        return False
    return True


def missing(want_lines, running_text, platform):
    """장비에 없는 의도 줄. 부모 줄을 붙여 그대로 보낼 수 있는 줄 목록으로 돌려준다."""
    have = tree(running_text)
    hidden = HIDDEN.get(platform, set())
    out, sent_parents = [], set()
    src = [l for l in want_lines if l.strip()]
    for p, raw in zip(paths(src), [l for l in src if not SKIP.match(l.strip())]):
        if p in have or _shown_as(p, have) or _hidden_ok(p, have, hidden, platform):
            continue
        # 부모 줄 중 아직 안 보낸 것을 앞에 (부모가 이미 장비에 있어도 설정 모드 위치를 잡으려면 필요)
        for i in range(1, len(p)):
            par = p[:i]
            if par not in sent_parents:
                out.append("  " * (i - 1) + par[-1])
                sent_parents.add(par)
        out.append("  " * (len(p) - 1) + p[-1])
        sent_parents.add(p)
    return out


def present(path, have):
    return tuple(path) in have


def removable(delete_lines, running_text):
    """지울 줄('no …')에서 장비에 실제로 있는 대상만 남긴다. 부모 줄은 남는 자식이 있을 때만."""
    have = tree(running_text)
    src = [l for l in delete_lines if l.strip()]
    ps = paths(src)
    keep = []
    for p in ps:
        last = p[-1]
        if last.startswith("no "):
            target = p[:-1] + (last[3:],)
            if target in have or _prefix_in(target, have):
                keep.append(p)
    out, sent = [], set()
    for p in keep:
        for i in range(1, len(p)):
            if p[:i] not in sent:
                out.append("  " * (i - 1) + p[i - 1])
                sent.add(p[:i])
        out.append("  " * (len(p) - 1) + p[-1])
    return out


def _prefix_in(target, have):
    """'no vxlan vlan 10 vni 10010' 처럼 대상 줄이 장비 줄의 앞부분일 때도 있는 것으로"""
    par, last = target[:-1], target[-1]
    return any(h[:-1] == par and (h[-1] == last or h[-1].startswith(last + " ")) for h in have)


def extra(platform, running_text, fab):
    """의도에 없는 테넌트 VRF · L2/L3 VNI"""
    have = tree(running_text)
    want_vrf = {t["name"] for t in fab.tenants}
    want_vni = {v["vni"] for t in fab.tenants for v in t["vlans"]} | {t["l3vni"] for t in fab.tenants}
    out = []
    if platform == "nxos":
        for p in have:
            m = re.match(r"vrf context (\S+)$", p[-1]) if len(p) == 1 else None
            if m and m.group(1) not in want_vrf and m.group(1) != "management":
                out.append(f"VRF {m.group(1)}")
            m = re.match(r"member vni (\d+)", p[-1]) if len(p) == 2 and p[0] == "interface nve1" else None
            if m and int(m.group(1)) not in want_vni:
                out.append(f"VNI {m.group(1)}")
    else:
        for p in have:
            m = re.match(r"vrf instance (\S+)$", p[-1]) if len(p) == 1 else None
            if m and m.group(1) not in want_vrf and m.group(1) != "MGMT":
                out.append(f"VRF {m.group(1)}")
            m = re.match(r"vxlan (?:vlan \d+|vrf \S+) vni (\d+)", p[-1]) if len(p) == 2 and p[0] == "interface Vxlan1" else None
            if m and int(m.group(1)) not in want_vni:
                out.append(f"VNI {m.group(1)}")
    return sorted(set(out))


def extra_delete(platform, running_text, fab):
    """의도에 없는 VRF · VNI 를 지우는 줄 (드리프트 바로잡기). 부모 줄과 함께, 안쪽부터 지운다."""
    have = tree(running_text)
    want_vrf = {t["name"] for t in fab.tenants}
    want_vni = {v["vni"] for t in fab.tenants for v in t["vlans"]} | {t["l3vni"] for t in fab.tenants}
    inner, outer = [], []
    if platform == "nxos":
        for p in sorted(have):
            m = re.match(r"member vni (\d+)", p[-1]) if len(p) == 2 and p[0] == "interface nve1" else None
            if m and int(m.group(1)) not in want_vni:
                inner.append(("interface nve1", f"no {p[-1]}"))
            m = re.match(r"vni (\d+) l2$", p[-1]) if len(p) == 2 and p[0] == "evpn" else None
            if m and int(m.group(1)) not in want_vni:
                inner.append(("evpn", f"no {p[-1]}"))
            m = re.match(r"vrf context (\S+)$", p[-1]) if len(p) == 1 else None
            if m and m.group(1) not in want_vrf and m.group(1) != "management":
                outer.append(f"no vrf context {m.group(1)}")
    else:
        for p in sorted(have):
            m = re.match(r"vxlan (?:vlan \d+|vrf \S+) vni (\d+)", p[-1]) if len(p) == 2 and p[0] == "interface Vxlan1" else None
            if m and int(m.group(1)) not in want_vni:
                inner.append(("interface Vxlan1", f"no {p[-1]}"))
            m = re.match(r"vrf instance (\S+)$", p[-1]) if len(p) == 1 else None
            if m and m.group(1) not in want_vrf and m.group(1) != "MGMT":
                outer.append(f"no vrf instance {m.group(1)}")
    order = {"interface nve1": 0, "evpn": 1, "interface Vxlan1": 0}      # NX-OS: nve 멤버를 먼저 빼야 evpn vni 가 지워짐
    out, cur = [], None
    for par, line in sorted(inner, key=lambda x: order.get(x[0], 9)):
        if par != cur:
            out.append(par)
            cur = par
        out.append("  " + line)
    return out + outer

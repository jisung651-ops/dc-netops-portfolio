"""정책 파일(tenants.yml) 글자 단위 수정 — 주석·순서를 그대로 두고 필요한 줄만 바꾼다

콘솔의 입력 양식·회수·가져오기가 이 함수들로 새 정책 글을 만들고, 저장 전에 policy.validate 로 다시 검사한다.
  next_numbers(policy, scope, count)  범위(A1 / A2 / B / AB)에 맞는 다음 L3 VNI·VLAN·VNI·게이트웨이 제안
  tenant_from_form(policy, form)      입력 양식 → 테넌트 dict
  add_tenant(text, t, note)           테넌트 블록 추가 (마지막 테넌트 뒤)
  remove_tenant(text, name)           테넌트 블록 삭제
  set_gw(text, net, gw, site=None)    네트워크 한 줄의 gw 값만 교체 (site 를 주면 {A: .., B: ..} 안의 그 사이트 값만)
  add_network(text, tenant, net)      테넌트 networks 끝에 한 줄 추가
"""
import json
import re

# 범위 → (사이트, VLAN 시작, L3 VNI 시작, 사이트 번호, overlay) — 12/03 Site A 1·2세대 구분
#   A1 = A 1세대 로컬 (F&L 범용 서비스, L2 전용 — 1세대에는 게이트웨이 장비 없음)
#   A2 = A 2세대 로컬 (EVPN 퍼블릭 DC)
#   B  = B 로컬 (EVPN)
#   AB = A 2세대–B 연동 (EVPN 퍼블릭 DC 끼리만, 1세대는 연결 안 함)
#   A1·A2 는 번호 묶음(VLAN 1xx · L3 VNI 501xx)을 같이 써서 번호가 겹치지 않음
SCOPE = {"A1": (["A"], 100, 50100, 1, "flood-learn"), "A2": (["A"], 100, 50100, 1, "evpn"),
         "B": (["B"], 200, 50200, 2, "evpn"), "AB": (["A", "B"], 300, 50300, 3, "evpn")}


def _q(s):
    """YAML 값 — 특수문자가 있으면 큰따옴표"""
    s = str(s)
    return s if re.fullmatch(r"[\w가-힣 .()/-]+", s) and not s[0].isspace() else json.dumps(s, ensure_ascii=False)


def scope_of(net_sites):
    s = sorted(net_sites)
    return "AB" if s == ["A", "B"] else s[0]


def next_numbers(policy, scope, count=1):
    sites, vbase, l3base, code, _ = SCOPE[scope]
    tenants = policy.get("tenants") or []
    l3used = {t.get("l3vni") for t in tenants}
    vused = {n.get("vlan") for t in tenants for n in t.get("networks") or []} | {t.get("l3vni_vlan") for t in tenants}
    l3 = next(x for x in range(l3base + 1, l3base + 100) if x not in l3used)
    vlans, v = [], vbase + 10
    while len(vlans) < count and v < vbase + 100:
        if v not in vused:
            vlans.append(v)
        v += 10
    if scope == "A1":                     # 1세대 F&L = L2 전용 → L3 VNI 안 씀 (12/03)
        l3 = None
    return {"sites": sites, "l3vni": l3, "l3vni_vlan": 3000 + l3 % 1000 if l3 else None,
            "networks": [{"vlan": vl, "vni": 10000 + vl, "gw": auto_gw(scope, vl)} for vl in vlans]}


def auto_gw(scope, vlan):
    """게이트웨이 번호 규칙 (12/01)
    A·B 로컬: 10.<사이트>.<VLAN>.1/24 (예: B VLAN 220 → 10.2.220.1/24)
    A+B 연동: 사이트별 서브넷 — L2 는 사이트 안, 사이트 간은 BGW·DCI L3 (팀 결정)
              10.3.<VLAN 끝 두 자리 + 사이트 번호>.1/24 (예: VLAN 320 → A 10.3.21.1/24, B 10.3.22.1/24)
              기존 TN-INTERLINK(VLAN 310)는 구축 값 10.3.1·10.3.2 그대로
    A+B L2 확장 (12/02, 정책 편집에서 직접): 게이트웨이 하나 10.3.<VLAN 끝 두 자리>.1/24 (예: VLAN 320 → 10.3.20.1/24)"""
    code = SCOPE[scope][3]
    if scope == "A1":                     # 1세대 F&L = L2 전용 (게이트웨이 장비 없음, 12/03 장비 확인)
        return None
    if scope == "AB":
        return {"A": f"10.3.{vlan % 100 + 1}.1/24", "B": f"10.3.{vlan % 100 + 2}.1/24"}
    return f"10.{code}.{vlan}.1/24"


def _int(v):
    try:
        return int(str(v).strip()) if str(v or "").strip() else None
    except ValueError:
        raise ValueError(f"숫자가 아님: {v!r}")


def tenant_from_form(policy, form):
    """form = {name, description, scope: A1|A2|B|AB, external: bool, l2ext: bool, networks: [{name, gw?}]}
    l2ext (AB 만, 12/07): 사이트 간 L2 확장 — 게이트웨이 하나(양 사이트 같은 서브넷). 없으면 L3 연동(사이트별 서브넷)"""
    scope = form.get("scope") or "AB"
    if scope not in SCOPE:
        raise ValueError("범위는 A1(A 1세대 로컬), A2(A 2세대 로컬), B(B 로컬), AB(A 2세대–B 연동) 중 하나")
    nets_in = [n for n in form.get("networks") or [] if str(n.get("name", "")).strip()]
    if scope == "A1":       # 12/03: 1세대 = 서비스 하나 = VLAN 하나 — 테넌트 이름이 곧 네트워크(VLAN) 이름 (예: SYSLOG-SVC)
        tn = str(form.get("name", "")).strip()
        first = (form.get("networks") or [{}])[0] or {}
        nets_in = [{"name": tn, "vlan": first.get("vlan")}] if tn else []
    num = next_numbers(policy, scope, max(1, len(nets_in)))
    l3 = None if scope == "A1" else (_int(form.get("l3vni")) or num["l3vni"])   # 직접 입력하면 그 값 (검사는 정책 검사가 함). A1 은 L3 VNI 없음
    nets, taken = [], set()
    for i, n in enumerate(nets_in):
        vl = _int(n.get("vlan"))
        if vl is None:                                          # 자동: 남은 번호 중 앞에서부터 (직접 넣은 번호는 피함)
            free = [x["vlan"] for x in next_numbers(policy, scope, len(nets_in) + len(taken) + 1)["networks"]]
            free = [x for x in free if x not in taken and x not in {_int(m.get("vlan")) for m in nets_in}]
            if not free:
                raise ValueError("이 범위의 VLAN 번호가 모자람")
            vl = free[0]
        taken.add(vl)
        auto = auto_gw(scope, vl)
        if scope == "AB" and form.get("l2ext"):                # L2 확장: 게이트웨이 하나 → BGW 에 L2 VNI · 사이트 간 복제
            gw = str(n.get("gw") or "").strip() or f"10.3.{vl % 100}.1/24"
        elif scope == "AB":
            gw = {s: (str(n.get("gw_" + s) or "").strip() or auto[s]) for s in ("A", "B")}
        elif scope == "A1":
            gw = None                                           # L2 전용
        else:
            gw = str(n.get("gw") or "").strip() or auto
        nets.append({"name": str(n["name"]).strip().upper(), "vlan": vl, "vni": 10000 + vl, "gw": gw, "sites": num["sites"]})
    return {"name": str(form.get("name", "")).strip().upper(),
            "description": str(form.get("description") or "콘솔에서 추가").strip(),
            "l3vni": l3, "l3vni_vlan": 3000 + l3 % 1000 if l3 else None,
            "l3_multisite": scope == "AB", "external": bool(form.get("external")) and scope != "A1",
            # 범위마다 overlay 를 꼭 적음 — 없으면 Site A 1·2세대 양쪽에 다 들어감 (12/03 발견).
            # A 1세대와 2세대는 서로 연결하지 않음, 사이트 간 연동은 A 2세대–B 만
            "overlay": SCOPE[scope][4],
            "networks": nets}


def net_line(n):
    gw = n.get("gw") or "null"
    if isinstance(gw, dict):
        gw = "{" + ", ".join(f"{k}: {v}" for k, v in sorted(gw.items())) + "}"
    return (f"      - {{ name: {n['name']}, vlan: {n['vlan']}, vni: {n['vni']}, gw: {gw}, "
            f"sites: [{', '.join(n['sites'])}]{', bgw_l2: true' if n.get('bgw_l2') else ''} }}")


def tenant_block(t, note=""):
    lines = [f"  - name: {t['name']}" + (f"                  # {note}" if note else ""),
             f"    description: {_q(t.get('description', ''))}",
             *([f"    l3vni: {t['l3vni']}", f"    l3vni_vlan: {t['l3vni_vlan']}"] if t.get("l3vni") else []),
             f"    l3_multisite: {'true' if t.get('l3_multisite') else 'false'}",
             *([f"    overlay: {t['overlay']}"] if t.get("overlay") else []),
             f"    external: {'true' if t.get('external') else 'false'}",
             "    networks:"]
    lines += [net_line(n) for n in t.get("networks") or []] or ["      []"]
    return lines


def _blocks(lines):
    """tenants: 구역 안 테넌트 블록 → [(이름, 시작, 끝(포함 안 함))], 구역 끝 줄 번호"""
    try:
        start = next(i for i, l in enumerate(lines) if re.match(r"^tenants:\s*$", l))
    except StopIteration:
        raise ValueError("tenants: 구역을 찾지 못함")
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if re.match(r"^[A-Za-z_#]", lines[i]):
            end = i
            break
    heads = [(i, re.match(r"^  - name:\s*(\S+)", lines[i]).group(1)) for i in range(start + 1, end)
             if re.match(r"^  - name:\s*\S+", lines[i])]
    blocks = []
    for k, (i, name) in enumerate(heads):
        j = heads[k + 1][0] if k + 1 < len(heads) else end
        while j > i + 1 and not lines[j - 1].strip():      # 블록 뒤 빈 줄은 블록에서 뺌
            j -= 1
        blocks.append((name, i, j))
    return blocks, start, end


def add_tenant(text, t, note=""):
    lines = text.splitlines()
    blocks, start, end = _blocks(lines)
    if any(b[0] == t["name"] for b in blocks):
        raise ValueError(f"이미 있는 테넌트 {t['name']}")
    at = blocks[-1][2] if blocks else start + 1
    new = [""] + tenant_block(t, note)
    lines[at:at] = new
    return "\n".join(lines) + "\n"


def remove_tenant(text, name):
    lines = text.splitlines()
    blocks, _, _ = _blocks(lines)
    b = next((b for b in blocks if b[0] == name), None)
    if not b:
        raise ValueError(f"정책에 없는 테넌트 {name}")
    _, i, j = b
    # 블록 바로 앞 빈 줄 하나도 같이 지움 (간격 유지)
    if i > 0 and not lines[i - 1].strip():
        i -= 1
    del lines[i:j]
    return "\n".join(lines) + "\n"


def set_gw(text, net, gw, site=None):
    pat = re.compile(r"^(\s*- \{\s*name:\s*" + re.escape(net) + r"\s*,.*?\bgw:\s*)(\{[^}]*\}|[^,}\s]+)")
    out, hit = [], False
    for l in text.splitlines():
        m = pat.match(l)
        if m and not hit:
            cur = m.group(2)
            if site is None:
                val = gw or "null"
            else:                                        # {A: x, B: y} 안의 한 사이트만
                d = {}
                if cur.startswith("{"):
                    for kv in cur.strip("{} ").split(","):
                        if ":" in kv:
                            k, v = kv.split(":", 1)
                            d[k.strip()] = v.strip()
                d[site] = gw or "null"
                val = "{" + ", ".join(f"{k}: {v}" for k, v in sorted(d.items())) + "}"
            l = l[:m.start(2)] + val + l[m.end(2):]
            hit = True
        out.append(l)
    if not hit:
        raise ValueError(f"네트워크 {net} 줄을 찾지 못함 (한 줄 형식 '- {{ name: ... }}' 만 고침)")
    return "\n".join(out) + "\n"


def add_network(text, tenant, n):
    lines = text.splitlines()
    blocks, _, _ = _blocks(lines)
    b = next((b for b in blocks if b[0] == tenant), None)
    if not b:
        raise ValueError(f"정책에 없는 테넌트 {tenant}")
    _, i, j = b
    last = max((k for k in range(i, j) if re.match(r"^\s+- \{", lines[k])), default=None)
    if last is None:
        nk = next((k for k in range(i, j) if re.match(r"^\s+networks:", lines[k])), None)
        if nk is None:
            raise ValueError(f"{tenant} 에 networks: 줄이 없음")
        lines[nk] = "    networks:"
        if nk + 1 < j and lines[nk + 1].strip() == "[]":
            del lines[nk + 1]
        last = nk
    lines.insert(last + 1, net_line(n))
    return "\n".join(lines) + "\n"

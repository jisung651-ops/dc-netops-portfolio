"""포털용 저장소: 패브릭 정의(/etc/labkit/fabrics/<이름>.yml)와 PNET 접속·장비 암호(/etc/labkit/fabric.json, 600).
fabric.json 의 두 암호는 잠가서(vault, "lk1:…") 둔다. 옛 평문은 처음 읽을 때 잠가 다시 쓴다.

정의 파일에는 암호를 넣지 않는다. 불러올 때 pnet 절과 암호를 붙여 model.parse 에 넘긴다.
"""
import json
import os
from pathlib import Path

import yaml

from . import model, platforms

ETC = Path(os.environ.get("LABKIT_ETC", "/etc/labkit"))
PNET_ENV, ADMIN_ENV = "LABKIT_PNET_PASS", "LABKIT_FABRIC_PASS"


def _dir():
    d = ETC / "fabrics"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _atomic(path, text):
    tmp = path.with_suffix(path.suffix + ".new")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def _write_secrets(d):
    from .. import vault
    out = {**d, "pnet": {**(d.get("pnet") or {})}}
    out["pnet"]["password"] = vault.seal(out["pnet"].get("password", ""))
    out["admin_password"] = vault.seal(d.get("admin_password", ""))
    _atomic(ETC / "fabric.json", json.dumps(out, ensure_ascii=False, indent=1))


def secrets():
    """→ 암호를 푼 {"pnet": {url, user, password}, "admin_password"}. 못 풀면 그 암호는 빈 값 (연결 화면에서 다시 넣게)"""
    from .. import vault
    p = ETC / "fabric.json"
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        return {}
    pn = d.get("pnet") or {}
    raw = [pn.get("password", ""), d.get("admin_password", "")]
    plain = []
    for v in raw:
        try:
            plain.append(vault.unseal(v))
        except (ValueError, OSError):
            plain.append("")
    d = {**d, "pnet": {**pn, "password": plain[0]}, "admin_password": plain[1]}
    if any(v and not vault.sealed(v) for v in raw) and os.geteuid() != 0 and os.access(p, os.W_OK):
        try:
            _write_secrets(d)                                    # 옛 평문 → 잠금
        except (ValueError, OSError):
            pass
    return d


def save_secrets(url, user, password, admin_password):
    cur = secrets()
    d = {"pnet": {"url": url.rstrip("/"), "user": user,
                  "password": password or cur.get("pnet", {}).get("password", "")},
         "admin_password": admin_password or cur.get("admin_password", "")}
    _write_secrets(d)
    return d


def pnet_public():
    s = secrets()
    p = s.get("pnet") or {}
    return {"url": p.get("url", ""), "user": p.get("user", ""), "configured": bool(p.get("url") and p.get("password")),
            "admin_set": bool(s.get("admin_password"))}


def _env():
    s = secrets()
    return {PNET_ENV: (s.get("pnet") or {}).get("password", ""), ADMIN_ENV: s.get("admin_password", "")}


def _with_pnet(raw):
    s = secrets().get("pnet") or {}
    raw = dict(raw)
    raw["pnet"] = {"url": s.get("url", ""), "user": s.get("user", ""), "password_env": PNET_ENV}
    raw["admin"] = {**(raw.get("admin") or {}), "password_env": ADMIN_ENV}
    raw["admin"].pop("password", None)
    return raw


def names():
    d = ETC / "fabrics"            # 읽기만 할 때는 폴더를 만들지 않음 (권한 없는 CLI 환경)
    return sorted(p.stem for p in d.glob("*.yml")) if d.is_dir() else []


def raw(name):
    p = _dir() / f"{name}.yml"
    if not p.exists():
        raise ValueError(f"패브릭 {name} 없음")
    return yaml.safe_load(p.read_text()) or {}


def load(name):
    """정의 + PNET·암호 → Fabric, PNET 설정"""
    r = _with_pnet(raw(name))
    m = r.get("mgmt")
    if m and not m.get("collector") and m.get("ips"):
        # collector 를 넣기 전에 만든 패브릭: 장비 쪽으로 나가는 컨트롤러 자신의 주소로 채운다 (저장은 안 함)
        from ..setup import own_ip
        r = {**r, "mgmt": {**m, "collector": own_ip(next(iter(m["ips"].values())))}}
    fab = model.parse(r, _env())
    return fab, model.pnet_settings(fab, _env())


def save(d):
    """검증한 뒤 저장 (pnet·암호는 빼고)"""
    d = {k: v for k, v in d.items() if k != "pnet"}
    d.setdefault("admin", {}).pop("password", None)
    fab = model.parse(_with_pnet(d), _env())       # 형식·암호 규칙까지 확인
    _atomic(_dir() / f"{fab.name}.yml", yaml.safe_dump(d, allow_unicode=True, sort_keys=False))
    return fab


def with_intent(name, tenants=None, interfaces=None, hosts=None, freeform=None, multisite=None):
    """저장된 정의에서 테넌트 · 포트 설정만 바꾼 Fabric 과 정의 (아직 저장 안 함) — 미리 보기 · 적용용.
    None 이면 지금 값 그대로. multisite 는 {} 면 사이트 연결(데모)을 뺀다."""
    d = raw(name)
    if tenants is not None:
        # 테넌트를 바꿔도 호스트가 옮겨 다니지 않게: 지금 VLAN 이 새 테넌트에도 있으면 그 VLAN 으로 고정
        try:
            cur = model.parse(_with_pnet(raw(name)), _env())
            keep = {v["id"] for t in tenants for v in (t.get("vlans") or []) if isinstance(v, dict) and "id" in v}
            keep = {int(x) for x in keep}
            d["hosts"] = [{"name": h.name, "vlan": h.vlan} for h in cur.hosts if h.vlan in keep]
        except Exception:
            pass
        d["tenants"] = tenants
    if interfaces is not None:
        d["interfaces"] = interfaces
    if hosts is not None:
        d["hosts"] = hosts
    if freeform is not None:
        d["freeform"] = {k: v for k, v in freeform.items() if str(v or "").strip()}
    if multisite is not None:
        if multisite:
            d["multisite"] = multisite
        else:
            d.pop("multisite", None)
    return model.parse(_with_pnet(d), _env()), d


def with_tenants(name, tenants):
    return with_intent(name, tenants=tenants)


def with_image(name, device, image):
    """장비 하나의 이미지를 바꾼 정의 → (Fabric, raw). 역할의 images 목록에서 그 장비 자리만 바꾼다"""
    fab, _ = load(name)
    d = fab.device(device)
    if not d:
        raise ValueError(f"없는 장비: {device}")
    if platforms.of_image(image).name != d.platform.name:
        raise ValueError(f"{device} 는 {d.platform.label} — 다른 제조사 이미지({image})로는 못 바꿉니다")
    r = raw(name)
    same = fab.by_role(d.role)
    imgs = [x.image for x in same]
    imgs[same.index(d)] = image
    r[d.role] = {**(r.get(d.role) or {}), "images": imgs, "image": imgs[0]}
    new = model.parse(_with_pnet(r), _env())
    return new, r


def save_raw(d):
    """검증 없이 그대로 (with_tenants 로 이미 검증한 것)"""
    _atomic(_dir() / f"{d['name']}.yml", yaml.safe_dump(d, allow_unicode=True, sort_keys=False))


def remove(name):
    p = _dir() / f"{name}.yml"
    if p.exists():
        p.unlink()


def used_mgmt_ips(exclude=None):
    out = set()
    for n in names():
        if n == exclude:
            continue
        try:
            out |= {str(v) for v in ((raw(n).get("mgmt") or {}).get("ips") or {}).values()}
        except (OSError, ValueError, yaml.YAMLError):
            pass
    return out


def allocate_mgmt(d, cfg, nodes, check_arp=True):
    """정의 d 에 mgmt 절을 채운다: 대역·경로는 labkit 망 설정, 주소는 노드와 같은 풀에서 (없는 장비만)"""
    from .. import ipam
    m = d.setdefault("mgmt", {})
    m.setdefault("network", "pnet0")
    m.setdefault("prefix", cfg.cidr.prefixlen)
    if "collector" not in m:            # 장비 → 컨트롤러 syslog. 컨트롤러 자신의 주소 (노드 망 쪽)
        try:
            from ..setup import own_ip
            m["collector"] = own_ip(str(cfg.pool[0]))
        except Exception:
            pass
    if cfg.gateway and "gateway" not in m:
        m["gateway"] = cfg.gateway
    if "routes" not in m:
        m["routes"] = [{"to": str(r["to"]), "via": str(r["via"])} for r in cfg.routes or []]
    ips = m.setdefault("ips", {})
    names_ = model.device_names(d)
    for k in list(ips):
        if k not in names_:
            ips.pop(k)          # 장비 수를 줄였을 때
    taken = used_mgmt_ips(exclude=d.get("name")) | set(ips.values())
    for n in names_:
        if n not in ips:
            ip = ipam.pick(cfg.pool, nodes, check_arp=check_arp, taken=taken)
            ips[n] = ip
            taken.add(ip)
    return d


def _built(name):
    from . import policy
    try:
        return policy.built(name)
    except OSError:
        return False


def listing():
    out = []
    for n in names():
        try:
            r = raw(n)
            out.append({"name": n, "spine": r.get("spine"), "leaf": r.get("leaf"),
                        "hosts_per_leaf": r.get("hosts_per_leaf", 2), "bgw": r.get("bgw"),
                        "site_id": (r.get("bgw") or {}).get("site_id") or 1,     # BGW 없는 패브릭은 기본 언더레이 = 사이트 1
                        "multisite": bool(r.get("multisite")), "built": _built(n),
                        "mgmt": (r.get("mgmt") or {}).get("ips") or {},
                        "tenants": [t.get("name") for t in r.get("tenants") or []]})
        except (OSError, ValueError, yaml.YAMLError) as e:
            out.append({"name": n, "error": str(e)})
    return out

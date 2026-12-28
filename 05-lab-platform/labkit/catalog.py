"""역할(roles/*.yml)과 앱(apps/<이름>/app.yml + compose.yml) 카탈로그."""
from pathlib import Path

import yaml

ROLE_KEYS = {"name", "summary", "detail", "suggest", "size", "files", "run", "check", "apps"}
APP_KEYS = {"name", "summary", "detail", "ports", "images", "needs", "url"}


class CatalogError(ValueError):
    pass


def _load(path, keys):
    d = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    extra = set(d) - keys
    if extra:
        raise CatalogError(f"{path}: 모르는 키 {sorted(extra)}")
    if "name" not in d:
        raise CatalogError(f"{path}: name 없음")
    return d


def roles(cfg):
    out = {}
    for p in sorted(Path(cfg.roles_dir).glob("[!._]*.yml")):
        r = _load(p, ROLE_KEYS)
        if r["name"] != p.stem:
            raise CatalogError(f"{p}: name({r['name']}) 과 파일 이름이 다름")
        r.setdefault("size", {})
        r["size"] = {"cpu": 2, "mem": 2048, "disk": 25, **r["size"]}
        out[r["name"]] = r
    return out


def role(cfg, name):
    rs = roles(cfg)
    if name not in rs:
        raise CatalogError(f"역할 {name} 없음 — 있는 것: {', '.join(rs)}")
    return rs[name]


def apps(cfg):
    out = {}
    for p in sorted(Path(cfg.apps_dir).glob("[!._]*/app.yml")):
        a = _load(p, APP_KEYS)
        if not (p.parent / "compose.yml").exists():
            raise CatalogError(f"{p.parent}: compose.yml 없음")
        a["dir"] = str(p.parent)
        out[a["name"]] = a
    return out

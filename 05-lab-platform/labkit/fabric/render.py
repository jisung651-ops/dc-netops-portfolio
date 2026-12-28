"""계획 → 단계별 설정 줄. templates/<플랫폼>/<단계>.j2"""
from pathlib import Path

import jinja2

STAGES = ("day0", "mgmt", "underlay", "overlay", "tenant", "dci")      # dci: BGW 만 (데모)
TEMPLATES = Path(__file__).resolve().parent / "templates"


def _mac_nxos(m):
    return f"{m[0:4]}.{m[4:8]}.{m[8:12]}"


def _mac_eos(m):
    return ":".join(m[i:i + 2] for i in range(0, 12, 2))


def _env():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATES)), trim_blocks=True,
                             lstrip_blocks=True, undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters["mac_nxos"] = _mac_nxos
    env.filters["mac_eos"] = _mac_eos
    return env


ENV = _env()


def text(fab, dev, stage, **extra):
    if stage not in STAGES + ("tenant_delete", "dci_delete"):
        raise ValueError(f"단계 이름: {', '.join(STAGES)}")
    t = ENV.get_template(f"{dev.platform.name}/{stage}.j2")
    return t.render(d=dev, fab=fab, rt=int(fab.raw["overlay"]["rt_asn"]), **extra)


def lines(fab, dev, stage, **extra):
    """보낼 줄만 (빈 줄·주석 제외, 들여쓰기는 그대로)"""
    return [l.rstrip() for l in text(fab, dev, stage, **extra).splitlines()
            if l.strip() and not l.lstrip().startswith("!")]


def write_all(fab, out_dir):
    """사람이 볼 수 있게 장비별 전체 설정 파일로 (fabric plan --out)"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for d in fab.devices:
        body = []
        for st in STAGES:
            ls = lines(fab, d, st)
            if ls:
                body += [f"! ---- {st}", *ls]
        p = out / f"{d.name}.cfg"
        p.write_text("\n".join(body).replace(fab.admin_password, "********") + "\n")
        paths.append(p)
    return paths

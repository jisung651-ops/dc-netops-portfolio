"""설정 읽기. 암호는 파일에 두지 않고 환경 변수 이름만 적는다."""
import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent.parent
SEARCH = [os.environ.get("LABKIT_CONFIG", ""), "./labkit.yml", "~/.config/labkit/labkit.yml", "/etc/labkit/labkit.yml"]


@dataclass
class Config:
    esxi_host: str
    esxi_user: str
    esxi_password: str
    datastore: str
    network: str
    folder: str                      # 데이터스토어 안 labkit 폴더
    images: dict                     # 이름 → 데이터스토어 경로
    default_image: str
    cidr: ipaddress.IPv4Network
    pool: list                       # 배정 가능한 IP 목록
    gateway: str | None
    routes: list
    dns: list
    ssh_user: str
    ssh_keys: list                   # 공개 키 문자열
    ssh_private_key: str | None
    timezone: str
    roles_dir: Path
    apps_dir: Path
    registry: str | None             # 앱 이미지 저장소 (C), 예: 10.99.34.120:5000
    path: Path | None = None
    raw: dict = field(default_factory=dict)

    @property
    def govc_env(self):
        return {
            "GOVC_URL": f"https://{self.esxi_host}/sdk",
            "GOVC_USERNAME": self.esxi_user,
            "GOVC_PASSWORD": self.esxi_password,
            "GOVC_INSECURE": "1",
            "GOVC_DATASTORE": self.datastore,
        }


def _pool(spec, net):
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if "-" in part:
            a, b = (ipaddress.IPv4Address(x.strip()) for x in part.split("-"))
            out += [str(ipaddress.IPv4Address(i)) for i in range(int(a), int(b) + 1)]
        elif part:
            out.append(part)
    bad = [ip for ip in out if ipaddress.IPv4Address(ip) not in net]
    if bad:
        raise ValueError(f"풀 IP 가 {net} 밖에 있음: {bad}")
    return out


KEY_PREFIXES = ("ssh-", "ecdsa-", "sk-")


def _keys(items):
    """키 문자열은 그대로, 아니면 파일 경로로 읽는다 (키 문자열을 stat 하면 현재 폴더 권한에 걸릴 수 있음)"""
    keys = []
    for k in items or []:
        k = k.strip()
        if k.startswith(KEY_PREFIXES):
            keys.append(k)
            continue
        p = Path(os.path.expanduser(k))
        try:
            keys.append(p.read_text().strip() if p.is_file() else k)
        except OSError:
            keys.append(k)
    return [k for k in keys if k]


def load(path=None):
    cands = [path] if path else SEARCH
    for c in cands:
        if c and Path(os.path.expanduser(c)).exists():
            p = Path(os.path.expanduser(c)).resolve()
            break
    else:
        raise SystemExit("labkit.yml 을 찾지 못함 (LABKIT_CONFIG 또는 ./labkit.yml)")
    return parse(yaml.safe_load(p.read_text(encoding="utf-8")), p)


def parse(d, path=None, esxi_password=None):
    """설정 사전 → Config. 첫 설정 마법사는 파일을 쓰기 전에 이걸로 검증한다."""
    e, n, a = d["esxi"], d["network"], d.get("access", {})
    pw_env = e.get("password_env", "LABKIT_ESXI_PASS")
    net = ipaddress.ip_network(n["cidr"], strict=False)
    base = path.parent if path else HERE

    def where(key, default):
        q = base / d.get(key, default)
        return q.resolve() if q.exists() else HERE / default

    return Config(
        esxi_host=e["host"], esxi_user=e.get("user", "root"),
        esxi_password=esxi_password if esxi_password is not None else os.environ.get(pw_env, ""),
        datastore=e["datastore"], network=e["portgroup"], folder=e.get("folder", "labkit"),
        images=d.get("images", {}), default_image=d.get("default_image") or next(iter(d.get("images", {})), ""),
        cidr=net, pool=_pool(n["pool"], net), gateway=n.get("gateway") or None,
        routes=n.get("routes") or [], dns=n.get("dns") or [],
        ssh_user=a.get("user", "ubuntu"), ssh_keys=_keys(a.get("ssh_keys")),
        ssh_private_key=os.path.expanduser(a["ssh_private_key"]) if a.get("ssh_private_key") else None,
        timezone=d.get("timezone", "Asia/Seoul"),
        roles_dir=where("roles_dir", "roles"), apps_dir=where("apps_dir", "apps"),
        registry=d.get("registry"), path=path, raw=d,
    )

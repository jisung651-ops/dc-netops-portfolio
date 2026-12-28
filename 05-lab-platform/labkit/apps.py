"""앱 배포: 컨트롤러가 노드에 SSH 로 compose 묶음을 밀어 넣는다 (노드에 에이전트 없음)."""
import io
import json
import subprocess
import tarfile
import time
from pathlib import Path

from . import catalog
from .nodes import ssh

BASE = "/opt/labkit/apps"


def _tar(app_dir):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for p in sorted(Path(app_dir).rglob("*")):
            if p.name == "app.yml":
                continue
            t.add(p, arcname=str(p.relative_to(app_dir)), recursive=False)
    return buf.getvalue()


def _ssh_stdin(cfg, ip, command, data, timeout=120):
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
           "-o", "LogLevel=ERROR"]
    if cfg.ssh_private_key:
        cmd += ["-i", cfg.ssh_private_key]
    p = subprocess.run(cmd + [f"{cfg.ssh_user}@{ip}", command], input=data, capture_output=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).decode(errors="replace").strip()


def env_text(cfg, secrets=None):
    lines = []
    if cfg.registry:
        lines.append(f"REG={cfg.registry}")
    for k, v in (secrets or {}).items():
        lines.append(f"{k}={v}")
    return "\n".join(lines) + "\n"


GENERATED = {"APP_PASSWORD": 16, "APP_SECRET": 50}     # compose 가 쓰면 처음 켤 때 무작위로 만든다


def _secrets(cfg, ip, d, app_dir, given):
    """compose 가 쓰는 APP_* 값: 준 값 > 노드에 이미 있는 값(다시 올릴 때 DB 암호 유지) > 새로 만듦"""
    import secrets as rnd
    compose = (Path(app_dir) / "compose.yml").read_text()
    _, old = ssh(cfg, ip, f"sudo cat {d}/.env 2>/dev/null", timeout=30)
    have = dict(l.split("=", 1) for l in old.splitlines() if "=" in l)
    out, new = dict(given or {}), []
    for k, n in GENERATED.items():
        if k in out or f"${{{k}" not in compose:
            continue
        if have.get(k):
            out[k] = have[k]
        elif k == "APP_PASSWORD" and cfg.raw.get("app_password"):
            out[k] = str(cfg.raw["app_password"])               # 실습망: labkit.yml 에 정한 공통 암호
        else:
            out[k] = rnd.token_urlsafe(n)[:n]
            new.append(k)
    return out, new


def up(cfg, ip, name, secrets=None, timeout=900):
    app = catalog.apps(cfg).get(name)
    if not app:
        raise ValueError(f"앱 {name} 없음")
    d = f"{BASE}/{name}"
    secrets, created = _secrets(cfg, ip, d, app["dir"], secrets)
    rc, out = _ssh_stdin(cfg, ip, f"sudo mkdir -p {d} && sudo tar -xzf - -C {d} && sudo chown -R root:root {d}",
                         _tar(app["dir"]))
    if rc:
        return {"ok": False, "step": "copy", "detail": out[-400:]}
    rc, out = _ssh_stdin(cfg, ip, f"sudo tee {d}/.env >/dev/null && sudo chmod 600 {d}/.env",
                         env_text(cfg, secrets).encode())
    if rc:
        return {"ok": False, "step": "env", "detail": out[-400:]}
    # docker 역할이 아니면 Docker 가 꺼져 있다 (골든 이미지엔 깔려 있음) → 켜고 올린다
    rc, out = ssh(cfg, ip, f"(systemctl is-active -q docker || sudo systemctl enable --now docker) && cd {d} && sudo docker compose pull -q && sudo docker compose up -d",
                  timeout=timeout)
    url = app.get("url", "").format(ip=ip)
    if rc:
        return {"ok": False, "step": "up", "detail": out[-400:], "url": url}
    bad = settle(cfg, ip, name)
    if bad:
        _, logs = ssh(cfg, ip, f"cd {d} && sudo docker compose logs --tail 5 {' '.join(bad)}", timeout=60)
        return {"ok": False, "step": "settle", "detail": f"재시작 반복: {', '.join(bad)}\n{logs[-400:]}", "url": url}
    res = {"ok": True, "step": "up", "detail": out[-400:], "url": url}
    if "APP_PASSWORD" in created:
        res["password"] = secrets["APP_PASSWORD"]          # 처음 만든 앱 암호는 한 번 보여 준다
    return res


def settle(cfg, ip, name, rounds=3, every=5):
    """올린 뒤 몇 초 지켜보고, 한 번이라도 재시작 중이거나 멈춘 서비스 이름을 돌려준다 (없으면 빈 목록)."""
    bad = set()
    for _ in range(rounds):
        time.sleep(every)
        bad |= {c["service"] for c in status(cfg, ip).get(name, []) if c["state"] in ("restarting", "exited", "dead")}
    return sorted(bad)


def down(cfg, ip, name, purge=False):
    d = f"{BASE}/{name}"
    rc, out = ssh(cfg, ip, f"cd {d} && sudo docker compose down {'-v' if purge else ''}"
                           f"{f' && sudo rm -rf {d}' if purge else ''}", timeout=300)
    return {"ok": rc == 0, "detail": out[-400:]}


def status(cfg, ip):
    """노드에 올라간 앱별 컨테이너 상태."""
    rc, out = ssh(cfg, ip, f"for d in {BASE}/*/; do [ -d \"$d\" ] || continue; n=$(basename $d); "
                           f"echo \"@@$n\"; (cd $d && sudo docker compose ps --format json 2>/dev/null); done",
                  timeout=60)
    res = {}
    cur = None
    for line in out.splitlines():
        if line.startswith("@@"):
            cur = line[2:]
            res[cur] = []
        elif cur and line.strip().startswith("{"):
            try:
                c = json.loads(line)
                res[cur].append({"service": c.get("Service"), "state": c.get("State"), "status": c.get("Status")})
            except ValueError:
                pass
    return res

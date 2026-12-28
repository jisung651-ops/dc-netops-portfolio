"""컨트롤러 장비 설치: labkit 이 찍어낸 노드 하나를 플랫폼(엔진·포털·이미지 저장소)으로 만든다.

설치는 인터넷 되는 '부트스트랩 호스트'에서 돈다. 컨트롤러 자체는 인터넷이 없어도 된다:
  - 엔진·포털: 이 소스를 /opt/labkit/lib 로 복사 (pip 안 씀, PyYAML 은 이미지에 있음)
  - govc: 부트스트랩 호스트의 바이너리를 복사
  - 앱 이미지: 부트스트랩 호스트가 docker pull → save 스트림 → 컨트롤러 load → 저장소 push (파일 안 남김)
"""
import io
import shutil
import subprocess
import tarfile
from pathlib import Path

import yaml

from . import catalog
from .apps import _ssh_stdin
from .nodes import ssh

SRC = Path(__file__).resolve().parent.parent
REG_IMAGE = "registry:2"


def _src_tar():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for top in ("labkit", "roles", "apps", "pyproject.toml", "labkit.example.yml", "fabric.example.yml"):
            p = SRC / top
            if not p.exists():
                continue
            t.add(p, arcname=top, filter=lambda ti: None if "__pycache__" in ti.name else ti)
    return buf.getvalue()


def _sh(cfg, ip, cmd, timeout=300, data=None):
    if data is not None:
        rc, out = _ssh_stdin(cfg, ip, cmd, data, timeout=timeout)
    else:
        rc, out = ssh(cfg, ip, cmd, timeout=timeout)
    if rc:
        raise RuntimeError(f"{cmd[:80]}… 실패: {out[-400:]}")
    return out


def ctl_config(cfg, ip, ctl_pub):
    """컨트롤러 안에서 쓸 labkit.yml — 부트스트랩 설정에서 경로·키·저장소만 바꾼다."""
    d = yaml.safe_load(cfg.path.read_text())
    acc = d.setdefault("access", {})
    keys = [k for k in cfg.ssh_keys] + [ctl_pub]
    acc["ssh_keys"] = list(dict.fromkeys(keys))
    acc["ssh_private_key"] = "/var/lib/labkit/.ssh/id_ed25519"
    d["roles_dir"] = "/opt/labkit/lib/roles"
    d["apps_dir"] = "/opt/labkit/lib/apps"
    d["registry"] = f"{ip}:5000"
    d.setdefault("esxi", {})["password_env"] = "LABKIT_ESXI_PASS"
    return "# labkit 컨트롤러 설정 (labkit controller deploy 가 만듦). 암호는 secret.env\n" + \
        yaml.safe_dump(d, allow_unicode=True, sort_keys=False)


UNIT = """[Unit]
Description=labkit portal
After=network-online.target docker.service labkit-firstboot.service
Wants=network-online.target

[Service]
User=labkit
Group=labkit
EnvironmentFile=-/etc/labkit/secret.env
Environment=PYTHONPATH=/opt/labkit/lib
WorkingDirectory=/var/lib/labkit
# '+' = root 로: 설정 코드·컨트롤러 키·관리자 키 맞추기 (첫 설정 직후 다시 뜰 때도)
ExecStartPre=+/usr/bin/python3 -m labkit.console --firstboot
# 포털·첫 설정 모두 HTTPS(443). 80 은 https 로 넘기기만. 인증서는 위 firstboot 가 만들고 주소가 바뀌면 다시 만듦
ExecStart=/usr/bin/python3 -m labkit.web -c /etc/labkit/labkit.yml --port 443 --redirect-port 80 --tls-cert /etc/labkit/tls/portal.crt --tls-key /etc/labkit/tls/portal.key --setup-if-missing
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=always
RestartSec=2
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/var/lib/labkit /etc/labkit
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""

FIRSTBOOT_UNIT = """[Unit]
Description=labkit first boot (setup code, controller key)
After=local-fs.target
Before=labkit-web.service labkit-console.service

[Service]
Type=oneshot
Environment=PYTHONPATH=/opt/labkit/lib
ExecStart=/usr/bin/python3 -m labkit.console --firstboot

[Install]
WantedBy=multi-user.target
"""

CONSOLE_UNIT = """[Unit]
Description=labkit console (tty1)
After=labkit-firstboot.service systemd-user-sessions.service
Conflicts=getty@tty1.service

[Service]
Environment=PYTHONPATH=/opt/labkit/lib
ExecStart=/usr/bin/python3 -m labkit.console
StandardInput=tty
StandardOutput=tty
TTYPath=/dev/tty1
TTYReset=yes
TTYVHangup=yes
Restart=always
RestartSec=1

[Install]
WantedBy=multi-user.target
"""

MONITOR_UNIT = """[Unit]
Description=labkit monitor (fabric collector + Prometheus/Grafana)
After=network-online.target docker.service labkit-firstboot.service
Wants=network-online.target

[Service]
User=labkit
Group=labkit
Environment=PYTHONPATH=/opt/labkit/lib
WorkingDirectory=/var/lib/labkit
# '+' = root 로: Prometheus·Grafana 설정 파일·컨테이너 맞추기 (OVA 첫 부팅·업그레이드 때도)
ExecStartPre=+/usr/bin/python3 -m labkit.monstack install
ExecStart=/usr/bin/python3 -m labkit.monitor
# syslog UDP 514
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/var/lib/labkit
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""

# 자체 업그레이드: 포털(labkit 계정)이 request.json 을 쓰면 root 로 한 번 돈다 (labkit.system.upgrade_run)
UPGRADE_PATH = """[Unit]
Description=labkit self-upgrade trigger

[Path]
PathExists=/var/lib/labkit/platform/upgrade/request.json
MakeDirectory=yes

[Install]
WantedBy=multi-user.target
"""

UPGRADE_UNIT = """[Unit]
Description=labkit self-upgrade (portal upload)

[Service]
Type=oneshot
Environment=PYTHONPATH=/opt/labkit/lib
ExecStart=/usr/bin/python3 -m labkit.system upgrade-run
TimeoutStartSec=900
"""

# Docker(앱 저장소 · Prometheus · Grafana · gnmic) 는 시계가 맞은 뒤에. Workstation 은 하드웨어 시계를 현지 시각으로 줘서
# 부팅 직후 몇 분 동안 9시간 앞서 있다 → 그때 뜬 Prometheus 는 미래 시각을 저장하고 그 뒤 수집을 모두 버린다.
# chrony-wait 는 최대 3분 기다리고, NTP 가 없는 랩이면 그냥 넘어간다 (Wants)
DOCKER_TIME = """[Unit]
After=time-sync.target chrony-wait.service
Wants=chrony-wait.service
"""

UNITS = {"docker.service.d/10-labkit-timesync.conf": DOCKER_TIME, "labkit-web.service": UNIT, "labkit-firstboot.service": FIRSTBOOT_UNIT, "labkit-console.service": CONSOLE_UNIT,
         "labkit-monitor.service": MONITOR_UNIT, "labkit-upgrade.path": UPGRADE_PATH, "labkit-upgrade.service": UPGRADE_UNIT}
ENABLE = "labkit-firstboot labkit-web labkit-console labkit-monitor labkit-upgrade.path"

WRAP = """#!/bin/sh
# labkit CLI (컨트롤러). 설정·암호는 labkit 계정만 읽으므로 그 계정·작업 폴더(govc 가 씀)로 바꿔 실행한다
[ "$(id -un)" = labkit ] || exec sudo -u labkit "$0" "$@"
cd /var/lib/labkit || exit 1
set -a; [ -r /etc/labkit/secret.env ] && . /etc/labkit/secret.env; set +a
PYTHONPATH=/opt/labkit/lib exec python3 -m labkit -c /etc/labkit/labkit.yml "$@"
"""


def _copy_lib(cfg, ip):
    _sh(cfg, ip, "sudo rm -rf /opt/labkit/lib.new && sudo mkdir -p /opt/labkit/lib.new && "
                 "sudo tar -xzf - -C /opt/labkit/lib.new && sudo rm -rf /opt/labkit/lib && "
                 "sudo mv /opt/labkit/lib.new /opt/labkit/lib", data=_src_tar())


def _units(cfg, ip):
    for name, body in UNITS.items():
        _sh(cfg, ip, f"sudo mkdir -p $(dirname /etc/systemd/system/{name}) && sudo tee /etc/systemd/system/{name} >/dev/null", data=body.encode())
    _sh(cfg, ip, "sudo install -m 755 /dev/stdin /usr/local/bin/labkit", data=WRAP.encode())
    _sh(cfg, ip, "sudo install -d -m 755 -o labkit -g labkit /var/lib/labkit/platform /var/lib/labkit/platform/upgrade; "
                 f"sudo systemctl daemon-reload && sudo systemctl enable {ENABLE} >/dev/null 2>&1 && "
                 "sudo systemctl start labkit-upgrade.path && sudo systemctl disable getty@tty1 >/dev/null 2>&1; true")


def write_units_local():
    """컨트롤러 안에서 root 로 (자체 업그레이드 뒤): 새 버전의 서비스 파일 · CLI 감싸개를 쓰고 켠다"""
    for name, body in UNITS.items():
        p = Path(f"/etc/systemd/system/{name}")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    w = Path("/usr/local/bin/labkit")
    w.write_text(WRAP)
    w.chmod(0o755)
    subprocess.run(["systemctl", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "enable", *ENABLE.split()], check=False, capture_output=True)


def _trust(cfg, ip, log=print):
    """업그레이드 묶음 서명을 확인할 공개 키를 컨트롤러에 (빌드하는 쪽 ~/.config/labkit/release_ed25519.pub).
    키가 없으면 건너뜀 — 그 컨트롤러는 포털 업그레이드를 받지 않는다 (서명 없는 묶음은 거절)"""
    from . import system
    pub = Path(str(system.release_key()) + ".pub")
    if not pub.exists():
        log("      서명 공개 키 없음 — 포털 업그레이드는 꺼진 채로 (labkit release --keygen)")
        return False
    _sh(cfg, ip, "sudo install -m 644 -o root -g root /dev/stdin /etc/labkit/release-keys",
        data=system.trust_line(pub.read_text()).encode())
    return True


def upgrade(cfg, ip, log=print):
    """설정·비밀·저장소는 두고 엔진·포털·서비스 파일만 바꾼다."""
    log("[u1] 엔진·포털 교체")
    _copy_lib(cfg, ip)
    _trust(cfg, ip, log)
    log("[u2] 서비스 파일 · 다시 시작")
    _units(cfg, ip)
    _sh(cfg, ip, "sudo install -d -m 750 -o labkit -g labkit /etc/labkit; sudo install -d -m 755 /opt/labkit/images; "
                 "sudo systemctl restart labkit-firstboot labkit-web labkit-console labkit-monitor && sleep 2 && systemctl is-active labkit-web")
    return {"ok": True}


def prepare(cfg, ip, log=print):
    """설치·어플라이언스 공통: 엔진·포털, govc, labkit 계정, 이미지 저장소, 서비스 파일 (포털은 아직 안 켬)."""
    log("[c1] 엔진·포털 복사 → /opt/labkit/lib")
    _copy_lib(cfg, ip)
    log("[c2] govc 복사")
    govc = shutil.which("govc")
    if not govc:
        raise RuntimeError("부트스트랩 호스트에 govc 가 없음")
    _sh(cfg, ip, "sudo install -m 755 /dev/stdin /usr/local/bin/govc", data=Path(govc).read_bytes(), timeout=600)
    log("[c3] labkit 계정·폴더")
    _sh(cfg, ip, "id labkit >/dev/null 2>&1 || sudo useradd -r -m -d /var/lib/labkit -s /usr/sbin/nologin labkit 2>/dev/null; "
                 "sudo usermod -aG docker labkit; sudo chown labkit:labkit /var/lib/labkit; "
                 "sudo install -d -m 750 -o labkit -g labkit /etc/labkit; sudo install -d -m 755 /opt/labkit/images")
    log("[c4] 이미지 저장소 (registry:2)")
    sync_image(cfg, ip, REG_IMAGE, push=False, log=log)
    _sh(cfg, ip, "sudo docker rm -f labkit-registry >/dev/null 2>&1; sudo mkdir -p /var/lib/labkit/registry && "
                 "sudo docker run -d --name labkit-registry --restart=always -p 5000:5000 "
                 f"-v /var/lib/labkit/registry:/var/lib/registry {REG_IMAGE} >/dev/null")
    log("[c5] 서비스 파일 (포털 · 첫 부팅 · 콘솔 · 관제) · 업그레이드 서명 키")
    _units(cfg, ip)
    _trust(cfg, ip, log)


def install(cfg, ip, esxi_password, web_password, log=print):
    """부트스트랩 설치: 지금 설정(ESXi·풀)을 그대로 넣고 포털을 켠다."""
    prepare(cfg, ip, log)
    log("[c6] 컨트롤러 SSH 키·설정·비밀")
    pub = _sh(cfg, ip, "sudo -u labkit sh -c 'mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
                       "[ -f ~/.ssh/id_ed25519 ] || ssh-keygen -q -t ed25519 -N \"\" -C labkit-controller -f ~/.ssh/id_ed25519'; "
                       "sudo cat /var/lib/labkit/.ssh/id_ed25519.pub")
    pub = next((l for l in pub.splitlines() if l.startswith("ssh-ed25519 ")), None)
    if not pub:
        raise RuntimeError("컨트롤러 공개 키를 읽지 못함")
    _sh(cfg, ip, "sudo install -m 640 -o root -g labkit /dev/stdin /etc/labkit/labkit.yml",
        data=ctl_config(cfg, ip, pub).encode())
    secret = f"LABKIT_ESXI_PASS={esxi_password}\nLABKIT_WEB_PASS={web_password}\n"
    _sh(cfg, ip, "sudo install -m 640 -o root -g labkit /dev/stdin /etc/labkit/secret.env", data=secret.encode())
    log("[c7] 포털·콘솔 켜기")
    _sh(cfg, ip, "sudo systemctl restart labkit-firstboot labkit-web labkit-console labkit-monitor && sleep 2 && "
                 "systemctl is-active labkit-web && curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1/api/session")
    return {"ok": True, "portal": f"https://{ip}/", "controller_key": pub}


def local_ref(image):
    """docker.io/x/y:t, ghcr.io/x/y:t, x/y:t → 저장소 안 경로 x/y:t (postgres:16 처럼 / 없으면 그대로)"""
    if "/" not in image:
        return image
    first, rest = image.split("/", 1)
    if "." in first or ":" in first or first == "localhost":
        return rest
    return image


def sync_image(cfg, ip, image, push=True, log=print):
    """부트스트랩 호스트에서 받은 이미지를 컨트롤러로 흘려보낸다 (파일 없이 파이프)."""
    log(f"      {image}: 받기")
    subprocess.run(["docker", "pull", "-q", image], check=True, capture_output=True)
    save = subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE)
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
           "-o", "LogLevel=ERROR"] + (["-i", cfg.ssh_private_key] if cfg.ssh_private_key else []) + \
          [f"{cfg.ssh_user}@{ip}", "sudo docker load -q"]
    p = subprocess.run(cmd, stdin=save.stdout, capture_output=True, text=True)
    save.wait()
    if p.returncode:
        raise RuntimeError(f"{image} 옮기기 실패: {p.stderr[-300:]}")
    if push:
        ref = f"localhost:5000/{local_ref(image)}"
        _sh(cfg, ip, f"sudo docker tag {image} {ref} && sudo docker push -q {ref} >/dev/null && "
                     f"sudo docker rmi {image} {ref} >/dev/null", timeout=900)
        log(f"      {image}: 저장소에 올림 → {ip}:5000/{local_ref(image)}")
    subprocess.run(["docker", "rmi", image], capture_output=True)


def sync_apps(cfg, ip, names=None, log=print):
    done = []
    for name, a in catalog.apps(cfg).items():
        if names and name not in names:
            continue
        log(f"[앱] {name}")
        for img in a.get("images", []):
            sync_image(cfg, ip, img, log=log)
            done.append(img)
    return done

"""노드 수명 주기: 만들기 → 준비 확인 → 목록 → 지우기. CLI 와 웹 포털이 같이 쓴다."""
import subprocess
import time
from datetime import datetime, timezone

from . import catalog, cloudinit, ipam
from .esxi import PREFIX, Esxi

NAME_OK = set("abcdefghijklmnopqrstuvwxyz0123456789-")


def vm_name(name):
    return name if name.startswith(PREFIX) else PREFIX + name


def check_name(name):
    if not (2 <= len(name) <= 30) or set(name) - NAME_OK or name[0] == "-" or name[-1] == "-":
        raise ValueError("이름은 소문자·숫자·- 로 2~30자")


def listing(cfg, esx=None):
    esx = esx or Esxi(cfg)
    rows = []
    for v in esx.nodes():
        m = v["labkit"]
        rows.append({
            "name": m.get("name") or v["vm"], "vm": v["vm"], "role": m.get("role"), "ip": m.get("ip"),
            "power": v["power"], "guest_ip": v["guest_ip"], "cpu": v["cpu"], "mem": v["mem"],
            "disk": m.get("disk"), "image": m.get("image"), "apps": m.get("apps", []),
            "created": m.get("created"),
        })
    return sorted(rows, key=lambda r: r["name"])


def plan(cfg, name, role_name, ip=None, cpu=None, mem=None, disk=None, image=None, apps=(), esx=None,
         check_arp=True, outside_pool=False):
    """만들기 전에 무엇을 할지 계산만 한다 (dry-run 과 실제 실행이 같은 값을 쓴다)."""
    check_name(name)
    esx = esx or Esxi(cfg)
    role = catalog.role(cfg, role_name)
    known = catalog.apps(cfg)
    for a in apps:
        if a not in known:
            raise ValueError(f"앱 {a} 없음 — 있는 것: {', '.join(known) or '-'}")
    apps = list(dict.fromkeys([*role.get("apps", []), *apps]))
    nodes = esx.nodes(everyone=True)                 # 다른 컨트롤러 노드 주소도 피함
    ip = ipam.pick(cfg.pool, nodes, want=ip, check_arp=check_arp, net=cfg.cidr if outside_pool else None)
    size = role["size"]
    p = {
        "name": name, "vm": vm_name(name), "role": role_name, "ip": ip, "mac": ipam.mac_for(ip),
        "cpu": cpu or size["cpu"], "mem": mem or size["mem"], "disk": disk or size["disk"],
        "image": image or cfg.default_image, "apps": apps,
    }
    meta = cloudinit.metadata(cfg, name, ip, p["mac"])
    user = cloudinit.userdata(cfg, name, ip, role)
    p["guestinfo"] = cloudinit.guestinfo(meta, user)
    p["_userdata"] = user
    return p


def create(cfg, p, esx=None, wait=True, log=print):
    esx = esx or Esxi(cfg)
    meta = {k: p[k] for k in ("name", "role", "ip", "disk", "image", "apps")}
    meta["owner"] = cfg.folder                       # 같은 ESXi 를 쓰는 다른 컨트롤러와 구분
    meta["created"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.time()
    log(f"[1/4] VM {p['vm']} 만들기 ({p['cpu']} vCPU, {p['mem']} MB, {p['disk']} GB, {p['image']})")
    esx.create(p["vm"], p["image"], p["cpu"], p["mem"], p["disk"], p["mac"], meta, p["guestinfo"])
    log("[2/4] 전원 켜기")
    esx.power(p["vm"], True)
    if not wait or esx.dry:
        return {"ok": True, "seconds": round(time.time() - t0, 1), "ready": None}
    log("[3/4] 첫 부팅 대기 (VMware Tools 가 IP 를 알릴 때까지)")
    got = esx.wait_ip(p["vm"], timeout=420)
    log(f"      guest IP = {got}")
    log("[4/4] 준비 확인 (cloud-init 끝 + 역할 점검)")
    r = ready(cfg, p["ip"], catalog.role(cfg, p["role"]).get("check"), timeout=420)
    r["seconds"] = round(time.time() - t0, 1)
    return r


def ssh(cfg, ip, command, timeout=20):
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
           "-o", f"ConnectTimeout={min(timeout, 10)}", "-o", "LogLevel=ERROR"]
    if cfg.ssh_private_key:
        cmd += ["-i", cfg.ssh_private_key]
    cmd += [f"{cfg.ssh_user}@{ip}", command]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, "timeout"


def ready(cfg, ip, check=None, timeout=420):
    t0 = time.time()
    last = ""
    while time.time() - t0 < timeout:
        rc, out = ssh(cfg, ip, "cloud-init status --wait >/dev/null 2>&1; cloud-init status; cat /var/lib/labkit/ready")
        last = out
        if rc == 0 and "done" in out:
            ok = True
            detail = ""
            if check:
                rc2, detail = ssh(cfg, ip, f"sudo sh -c {sh_quote(check)} && echo CHECK-OK")
                ok = rc2 == 0 and "CHECK-OK" in detail
            return {"ok": ok, "ready": out.splitlines()[-1], "check": check, "detail": detail[-300:]}
        time.sleep(5)
    return {"ok": False, "ready": None, "detail": last[-300:]}


def sh_quote(s):
    return "'" + s.replace("'", "'\"'\"'") + "'"


def delete(cfg, name, esx=None):
    esx = esx or Esxi(cfg)
    esx.destroy(vm_name(name))

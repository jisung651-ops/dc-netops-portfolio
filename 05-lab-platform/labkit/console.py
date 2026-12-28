"""컨트롤러 어플라이언스의 VM 콘솔 화면 (tty1, root).

리눅스 텍스트 콘솔에는 한글 글꼴이 없어서 화면 문구는 영어로 쓴다.
  python3 -m labkit.console --firstboot   첫 부팅 준비: 설정 코드·컨트롤러 SSH 키·포털 인증서 (oneshot)
  python3 -m labkit.console               콘솔 화면: 주소·포털·설정 코드 + 메뉴
"""
import argparse
import ipaddress
import json
import os
import pwd
import select
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, setup, tls

NETPLAN = Path("/etc/netplan/60-labkit-console.yaml")
CLOUD_NET_OFF = Path("/etc/cloud/cloud.cfg.d/99-labkit-console-network.cfg")
TTY_W = 72


def sh(*cmd, check=False, timeout=None):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=check, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "timeout")


# ---- 첫 부팅 준비 (oneshot, 매 부팅마다 돌아도 됨)
def firstboot():
    try:
        uid, gid = pwd.getpwnam("labkit")[2:4]
    except KeyError:
        uid = gid = 0
    key = setup.CTL_KEY
    if not key.exists():
        key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "labkit-controller", "-f", str(key), check=True)
        for p in (key.parent, key, key.with_suffix(".pub")):
            os.chown(p, uid, gid)
    if setup.pending() and not setup.CODE_FILE.exists():
        write_code(uid, gid, restart=False)      # 포털은 firstboot 뒤에 뜨므로 재시작하면 서로 기다림(교착)
    ensure_cert(gid, restart=False)              # 포털 ExecStartPre 에서도 돌므로 여기선 재시작 안 함
    if not setup.pending():
        sync_admin_keys(key.with_suffix(".pub"))
    return 0


def ensure_cert(gid=None, restart=True):
    """포털 인증서: 없거나 지금 주소가 SAN 에 없으면 새로 (자동 인증서만). 새로 만들면 포털 재시작."""
    if gid is None:
        try:
            gid = pwd.getpwnam("labkit")[3]
        except KeyError:
            gid = 0
    try:
        made = tls.ensure([c.split("/")[0] for _, c, _ in addrs()], owner=(0, gid))
    except Exception as e:        # 인증서 문제로 콘솔·첫 부팅이 멈추면 안 됨
        print(f"labkit: certificate: {e}", file=sys.stderr)
        return False
    if made and restart:
        sh("systemctl", "restart", "--no-block", "labkit-web")
    return made


def sync_admin_keys(ctl_pub, user="ubuntu"):
    """첫 설정에서 넣은 관리자 공개 키를 컨트롤러 자신의 계정에도 (컨트롤러 키는 빼고). 없는 키만 더한다."""
    import yaml
    try:
        d = yaml.safe_load((setup.ETC / "labkit.yml").read_text())
        pw = pwd.getpwnam(user)
    except (OSError, KeyError, ValueError):
        return
    mine = ctl_pub.read_text().strip() if ctl_pub.exists() else ""
    keys = [k for k in (d.get("access") or {}).get("ssh_keys") or [] if k.strip() and k.strip() != mine]
    if not keys:
        return
    ssh = Path(pw.pw_dir) / ".ssh"
    ssh.mkdir(mode=0o700, exist_ok=True)
    ak = ssh / "authorized_keys"
    have = ak.read_text().splitlines() if ak.exists() else []
    add = [k.strip() for k in keys if k.strip() not in {h.strip() for h in have}]
    if not add and ak.exists():
        return
    ak.write_text("".join(f"{l}\n" for l in have + add))
    for p in (ssh, ak):
        os.chown(p, pw.pw_uid, pw.pw_gid)
    ak.chmod(0o600)


def write_code(uid=None, gid=None, restart=True):
    if uid is None:
        uid, gid = pwd.getpwnam("labkit")[2:4]
    setup.STATE.mkdir(parents=True, exist_ok=True)
    f = setup.CODE_FILE
    f.write_text(setup.new_code() + "\n")
    os.chown(f, uid, gid)
    f.chmod(0o600)
    if restart:
        sh("systemctl", "restart", "--no-block", "labkit-web")     # 틀린 횟수 초기화


# ---- 화면
def addrs():
    out = []
    try:
        for a in json.loads(sh("ip", "-j", "-4", "addr").stdout):
            if a.get("ifname") == "lo" or a.get("ifname", "").startswith(("docker", "br-", "veth")):
                continue
            for i in a.get("addr_info", []):
                out.append((a["ifname"], f"{i['local']}/{i['prefixlen']}", i.get("dynamic", False)))
    except ValueError:
        pass
    return out


def nic():
    for a in json.loads(sh("ip", "-j", "link").stdout or "[]"):
        n = a.get("ifname", "")
        if n != "lo" and not n.startswith(("docker", "br-", "veth")):
            return n, a.get("address")
    return None, None


def screen():
    os.system("clear")
    line = "=" * TTY_W
    print(line)
    print(f"  labkit controller {__version__}".ljust(TTY_W - 18) + time.strftime("%Y-%m-%d %H:%M"))
    print(line)
    ips = addrs()
    if ips:
        for ifn, cidr, dyn in ips:
            print(f"  Network     {ifn}  {cidr}  ({'DHCP' if dyn else 'static'})")
        ip = ips[0][1].split("/")[0]
        print(f"  Portal      https://{ip}/")
        fp = tls.fingerprint()
        if fp:      # 브라우저 경고 창의 인증서 지문과 맞춰 보라고
            print(f"  Cert SHA256 {fp[:48]}")
            print(f"              {fp[48:]}")
    else:
        print("  Network     no address yet - choose 1 to set a static IP")
    if setup.pending():
        code = setup.CODE_FILE.read_text().strip() if setup.CODE_FILE.exists() else "(not ready)"
        print()
        print("  First-time setup is waiting. Open the portal and enter this code:")
        print()
        print(f"        Setup code:   {code}")
    else:
        print("  Status      configured")
    # 첫 부팅에는 docker 가 아직 뜨는 중이라 docker CLI 가 한없이 기다릴 수 있다 → 화면은 늘 그려지게 시간 제한 (12/27 1.3.0 OVA)
    web = sh("systemctl", "is-active", "labkit-web", timeout=5).stdout.strip() or "starting"
    reg = sh("docker", "inspect", "-f", "{{.State.Status}}", "labkit-registry", timeout=5).stdout.strip() or "starting"
    print(f"  Services    portal {web}, registry {reg}")
    print(line)
    print("  1) Static IP   2) DHCP   3) New setup code   4) Set 'ubuntu' password")
    print("  5) Shell login   Enter) Refresh")
    print(line)


def ask(prompt, default=""):
    s = input(f"  {prompt}{f' [{default}]' if default else ''}: ").strip()
    return s or default


def apply_netplan(eth, mac, body):
    NETPLAN.write_text(
        "# labkit console\nnetwork:\n  version: 2\n  ethernets:\n"
        f"    lk0:\n      match: {{macaddress: \"{mac}\"}}\n      set-name: {eth}\n{body}")
    NETPLAN.chmod(0o600)
    CLOUD_NET_OFF.write_text("network: {config: disabled}\n")
    for p in Path("/etc/netplan").glob("*.yaml"):
        if p != NETPLAN:
            p.unlink()
    r = sh("netplan", "apply")
    print("  applied" if r.returncode == 0 else f"  netplan error: {r.stderr.strip()[:200]}")
    time.sleep(2)


def static_ip():
    eth, mac = nic()
    if not eth:
        print("  no network interface")
        return
    try:
        cidr = ipaddress.ip_interface(ask("IP address/prefix (e.g. 192.0.2.120/24)"))
        gw = ask("Gateway (empty = none)")
        if gw:
            ipaddress.ip_address(gw)
        dns = [str(ipaddress.ip_address(x)) for x in ask("DNS servers", "1.1.1.1").replace(",", " ").split()]
        extra = []
        while True:
            r = ask("Extra route 'net/len via hop' (empty = done)")
            if not r:
                break
            to, _, via = r.partition(" via ")
            extra.append((str(ipaddress.ip_network(to.strip(), strict=False)), str(ipaddress.ip_address(via.strip()))))
    except ValueError as e:
        print(f"  invalid: {e}")
        time.sleep(2)
        return
    routes = ([("default", gw)] if gw else []) + extra
    body = f"      addresses: [{cidr}]\n"
    if routes:
        body += "      routes:\n" + "".join(f"        - {{to: {t}, via: {v}}}\n" for t, v in routes)
    body += f"      nameservers: {{addresses: [{', '.join(dns)}]}}\n"
    apply_netplan(eth, mac, body)


def dhcp():
    eth, mac = nic()
    if eth:
        apply_netplan(eth, mac, "      dhcp4: true\n")


def set_password():
    import getpass
    p1 = getpass.getpass("  New password for 'ubuntu': ")
    p2 = getpass.getpass("  Again: ")
    if not p1 or p1 != p2:
        print("  passwords do not match")
    else:
        r = subprocess.run(["chpasswd"], input=f"ubuntu:{p1}\n", text=True, capture_output=True)
        sh("passwd", "-u", "ubuntu")
        print("  password set (console login; SSH stays key-only)" if r.returncode == 0 else "  failed")
    time.sleep(2)


def loop():
    while True:
        ensure_cert()          # DHCP 로 주소가 늦게·바뀌어 들어와도 인증서가 따라가게
        screen()
        print("  > ", end="", flush=True)
        ready, _, _ = select.select([sys.stdin], [], [], 15)     # 15초마다 새로 그림 (DHCP 늦게 받는 경우)
        if not ready:
            continue
        c = sys.stdin.readline()
        if not c:
            time.sleep(5)
            continue
        c = c.strip()
        if c == "1":
            static_ip()
        elif c == "2":
            dhcp()
        elif c == "3" and setup.pending():
            write_code()
        elif c == "4":
            set_password()
        elif c == "5":
            os.execv("/bin/login", ["login"])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="labkit-console")
    ap.add_argument("--firstboot", action="store_true")
    a = ap.parse_args(argv)
    if a.firstboot:
        sys.exit(firstboot())
    try:
        loop()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

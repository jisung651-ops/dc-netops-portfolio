"""첫 설정 마법사 (컨트롤러 어플라이언스).

/etc/labkit/labkit.yml 이 없으면 포털 대신 이 화면이 뜬다. 순서:
  설정 코드(VM 콘솔에 보임) → ESXi 연결 확인 → 데이터스토어·포트 그룹 → 노드 IP 풀 → 포털 암호
→ 어플라이언스에 든 노드 이미지를 ESXi 로 가져오고 → 설정을 쓰고 → 포털로 전환(서비스 재시작).

ESXi 암호·포털 암호는 secret.env(600)에만 쓴다. 설정 코드를 30번 틀리면 잠기고, 콘솔에서 새 코드를 만든다.
"""
import ipaddress
import json
import os
import socket
import subprocess
import threading
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import yaml

from . import __version__, config
from .esxi import Esxi, EsxiError, friendly

ETC = Path(os.environ.get("LABKIT_ETC", "/etc/labkit"))
STATE = Path(os.environ.get("LABKIT_STATE", "/var/lib/labkit"))
BUNDLE = Path(os.environ.get("LABKIT_BUNDLE", "/opt/labkit/images"))
LIB = Path(os.environ.get("LABKIT_LIB", "/opt/labkit/lib"))
CODE_FILE = STATE / "setup-code"
CTL_KEY = STATE / ".ssh" / "id_ed25519"
MAX_TRIES = 30
CODE_ALPHABET = "ACDEFGHJKLMNPQRTUVWXY23456789"   # 콘솔 글꼴에서 헷갈리는 0/O · 1/I · 2/Z · 5/S · 8/B 중 글자 쪽을 뺌


def pending():
    return not (ETC / "labkit.yml").exists()


def norm_code(code):
    """사람이 넣은 코드: 대문자 · 빈칸 무시 · 헷갈리는 글자는 코드에 쓰는 숫자로 (Z→2, S→5, B→8, O→0 없음)"""
    return (code or "").strip().upper().replace(" ", "").translate(str.maketrans("ZSBO", "2580"))


def new_code():
    import secrets
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def bundled_images():
    return {p.stem: p for p in sorted(BUNDLE.glob("*.vmdk"))}


def own_ip(toward="10.255.255.255"):
    """밖으로 나가는 인터페이스의 IP (패킷은 보내지 않음)"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((toward, 9))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def own_macs(sys_net="/sys/class/net"):
    """물리(가상) NIC 의 MAC 목록 — docker·브리지·veth 는 뺀다"""
    out = []
    for d in sorted(os.listdir(sys_net)) if os.path.isdir(sys_net) else []:
        if d == "lo" or d.startswith(("docker", "br-", "veth", "virbr")):
            continue
        try:
            with open(os.path.join(sys_net, d, "address")) as f:
                out.append(f.read().strip())
        except OSError:
            pass
    return out


def suggest():
    """이 장비의 IP·대역·게이트웨이로 노드 망 기본값을 제안한다 (풀은 내 IP 다음 19개).
    기본 경로가 없는 망도 있으므로 IP 는 인터페이스 주소에서 고른다."""
    ip, cidr, gw = own_ip(), None, None
    try:
        for a in json.loads(subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True).stdout):
            if a.get("ifname") == "lo" or a.get("ifname", "").startswith(("docker", "br-", "veth")):
                continue
            for i in a.get("addr_info", []):
                if ip is None:
                    ip = i.get("local")
                if i.get("local") == ip:
                    cidr = str(ipaddress.ip_interface(f"{ip}/{i['prefixlen']}").network)
        for r in json.loads(subprocess.run(["ip", "-j", "-4", "route"], capture_output=True, text=True).stdout):
            if r.get("dst") == "default":
                gw = r.get("gateway")
    except (ValueError, OSError):
        pass
    pool = ""
    if ip and cidr:
        net, me = ipaddress.ip_network(cidr), ipaddress.ip_address(ip)
        hosts = [h for h in net.hosts() if h > me and str(h) != gw][:19]
        if hosts:
            pool = f"{hosts[0]}-{hosts[-1]}"
    return {"ip": ip, "cidr": cidr, "gateway": gw, "pool": pool}


def _probe_cfg(host, user, password, datastore=""):
    return SimpleNamespace(esxi_password=password, datastore=datastore, folder="labkit", govc_env={
        "GOVC_URL": f"https://{host}/sdk", "GOVC_USERNAME": user, "GOVC_PASSWORD": password,
        "GOVC_INSECURE": "1", "GOVC_DATASTORE": datastore})


def probe(f):
    host, user, pw = (f.get("host") or "").strip(), (f.get("user") or "root").strip(), f.get("password") or ""
    if not host or not pw:
        raise ValueError("ESXi 주소와 암호를 넣으세요")
    esx = Esxi(_probe_cfg(host, user, pw))
    try:
        about = esx.about()
    except EsxiError as e:
        raise ValueError(friendly(e, host)) from None
    if esx.maintenance():
        raise ValueError(f"ESXi 가 유지보수 모드입니다 ({about}) — 호스트 클라이언트에서 '유지보수 모드 종료' 를 누른 뒤 다시 하세요")
    try:
        mine = esx.portgroup_of(own_ip(host), own_macs())
    except Exception:          # 기본값 고르기는 실패해도 됨
        mine = None
    return {"about": about, "datastores": esx.datastores(), "networks": esx.networks(), "mine": mine}


def _lines(text):
    return [l.strip() for l in (text or "").splitlines() if l.strip() and not l.strip().startswith("#")]


def _routes(text):
    out = []
    for l in _lines(text):
        parts = l.replace("->", " via ").split()
        if len(parts) != 3 or parts[1] != "via":
            raise ValueError(f"경로는 '대상/길이 via 다음홉' 형식: {l}")
        ipaddress.ip_network(parts[0], strict=False), ipaddress.ip_address(parts[2])
        out.append({"to": parts[0], "via": parts[2]})
    return out


def build(f, ctl_pub, ip):
    """입력 → labkit.yml 사전. 검증까지 (config.parse)."""
    keys = [ctl_pub] + [k for k in _lines(f.get("ssh_keys")) if k.split()[0].startswith(("ssh-", "ecdsa-"))]
    imgs = bundled_images()
    folder = (f.get("folder") or "labkit").strip().strip("/")
    d = {
        "esxi": {"host": f["host"].strip(), "user": (f.get("user") or "root").strip(),
                 "password_env": "LABKIT_ESXI_PASS", "datastore": f["datastore"], "portgroup": f["portgroup"],
                 "folder": folder},
        "images": {n: f"{folder}/images/{n}.vmdk" for n in imgs},
        "default_image": list(imgs)[-1] if imgs else "",
        "network": {"cidr": f["cidr"].strip(), "pool": f["pool"].strip(), "gateway": (f.get("gateway") or "").strip() or None,
                    "routes": _routes(f.get("routes")),
                    "dns": [x.strip() for x in (f.get("dns") or "").replace(",", " ").split() if x.strip()]},
        "access": {"user": "ubuntu", "ssh_keys": keys, "ssh_private_key": str(CTL_KEY), "password_auth": False},
        "timezone": f.get("timezone") or "Asia/Seoul",
        "roles_dir": str(LIB / "roles"), "apps_dir": str(LIB / "apps"),
        "registry": f"{ip}:5000",
    }
    if (f.get("app_password") or "").strip():
        d["app_password"] = f["app_password"].strip()     # 실습망용 앱 공통 암호 (labkit.yml 은 600)
    cfg = config.parse(d, esxi_password=f.get("password") or "")
    net = cfg.cidr
    if ip and ipaddress.ip_address(ip) in net and ip in cfg.pool:
        raise ValueError(f"풀에 이 컨트롤러 IP({ip})가 들어 있음")
    if cfg.gateway and ipaddress.ip_address(cfg.gateway) not in net:
        raise ValueError("게이트웨이가 대역 밖")
    for x in cfg.dns:
        ipaddress.ip_address(x)
    if len(f.get("web_password") or "") < 8:
        raise ValueError("포털 암호는 8자 이상")
    if not imgs:
        raise ValueError(f"어플라이언스에 노드 이미지가 없음 ({BUNDLE})")
    return d, cfg


def apply(f, log):
    ip = own_ip(f.get("host", "").strip() or "10.255.255.255")
    pub = CTL_KEY.with_suffix(".pub").read_text().strip()
    d, cfg = build(f, pub, ip)
    esx = Esxi(cfg)
    log(f"ESXi 연결 확인: {esx.about()}")
    if cfg.datastore not in {x["name"] for x in esx.datastores()}:
        raise ValueError(f"데이터스토어 {cfg.datastore} 가 ESXi 에 없음")
    if cfg.network not in esx.networks():
        raise ValueError(f"포트 그룹 {cfg.network} 이 ESXi 에 없음")
    for name, path in bundled_images().items():
        state = esx.image_state(name)
        if state == "ok":
            log(f"노드 이미지 {name}: 데이터스토어에 이미 있음 — 그대로 씀")
            continue
        if state == "partial":
            log(f"노드 이미지 {name}: 지난번에 끝까지 가져오지 못한 파일이 있음 — 지우고 다시 가져옴")
        esx.image_clear(name)          # 파일이 없어도 끊긴 가져오기의 임시 VM 등록이 남아 있을 수 있음
        log(f"노드 이미지 {name} 가져오는 중 ({path.stat().st_size / 2**30:.1f} GiB, 1~3분)")
        t = time.time()
        esx.image_import(str(path), name)
        log(f"노드 이미지 {name}: 끝 ({time.time() - t:.0f} 초)")
    log("설정 저장")
    ETC.mkdir(parents=True, exist_ok=True)
    head = "# labkit 컨트롤러 설정 (첫 설정 마법사가 만듦). 암호는 secret.env\n"
    _write(ETC / "secret.env", f"LABKIT_ESXI_PASS={f['password']}\nLABKIT_WEB_PASS={f['web_password']}\n")
    _write(ETC / "labkit.yml", head + yaml.safe_dump(d, allow_unicode=True, sort_keys=False))
    CODE_FILE.unlink(missing_ok=True)
    log(f"끝. 포털로 전환합니다: https://{ip}/")
    return {"ok": True, "portal": f"https://{ip}/"}


def _write(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.replace(tmp, path)


# ---- HTTP (web.py 의 처리기가 설정 모드일 때 이쪽으로 넘긴다)
class Setup:
    def __init__(self):
        self.tries = 0
        self.job = None
        self.lock = threading.Lock()

    def code_ok(self, code):
        with self.lock:
            if self.tries >= MAX_TRIES:
                raise PermissionError("설정 코드를 너무 많이 틀렸음 — VM 콘솔에서 새 코드를 만드세요")
            want = CODE_FILE.read_text().strip() if CODE_FILE.exists() else None
            ok = bool(want) and norm_code(code) == norm_code(want)
            if not ok:
                self.tries += 1
        if not ok:
            time.sleep(1)
        return ok

    def state(self):
        j = self.job
        return {"setup": True, "version": __version__, "suggest": suggest(),
                "images": {n: round(p.stat().st_size / 2**30, 2) for n, p in bundled_images().items()},
                "job": j and {"state": j["state"], "log": j["log"], "result": j.get("result")}}

    def start(self, f):
        if self.job and self.job["state"] == "running":
            raise ValueError("이미 진행 중")
        build(f, CTL_KEY.with_suffix(".pub").read_text().strip() if CTL_KEY.with_suffix(".pub").exists() else "",
              own_ip(f.get("host", "").strip() or "10.255.255.255"))       # 먼저 입력만 검증
        j = self.job = {"state": "running", "log": []}

        def say(m):
            j["log"].append(f"{time.strftime('%H:%M:%S')}  {m}")

        def work():
            try:
                j["result"] = apply(f, say)
                j["state"] = "done"
                threading.Timer(3, lambda: os._exit(0)).start()   # systemd 가 다시 띄우면 포털 모드
            except Exception as e:
                msg = friendly(e, (f.get("host") or "").strip()) if isinstance(e, EsxiError) else str(e)
                say(f"오류: {msg}")
                j["result"] = {"ok": False, "error": msg, "trace": traceback.format_exc()[-600:]}
                j["state"] = "failed"

        threading.Thread(target=work, daemon=True).start()

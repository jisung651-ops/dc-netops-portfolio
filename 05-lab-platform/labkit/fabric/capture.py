"""패킷 캡처 — 장비 포트에서 오가는 패킷을 PNET 호스트의 탭 인터페이스에서 받아 pcap 으로.

가상 장비의 포트는 PNET 호스트에서 탭 vunl<노드 id>_<인터페이스 번호> 로 보인다 (0번 = 관리 포트,
NX-OS Ethernet1/N = N, EOS EthernetN = N, 호스트는 0). 컨트롤러가 PNET 호스트에 SSH 로 붙어
tcpdump 를 정한 시간만큼 돌리고 stdout 으로 받은 pcap 을 패브릭 상태 폴더에 남긴다.

  한 번에 하나 · 최대 60초 · 최대 10 MB (넘으면 거기서 멈추고 마지막 온전한 패킷까지 남김)
  필터는 tcpdump 식 (글자 제한, 따옴표로 감싸 보냄) · 최근 KEEP 개만 남김
  PNET 호스트 SSH 계정은 관리자가 넣고, 암호는 금고(vault)로 잠가 둔다. 암호를 비우면 컨트롤러 SSH 키로 붙는다.
"""
import json
import os
import re
import shlex
import struct
import subprocess
import threading
import time
import urllib.parse
from collections import Counter

from .. import system

MAX_SECONDS = 60
MAX_BYTES = 10 * 2**20
KEEP = 10
FILTER_RE = re.compile(r"^[\w .:/()!&|<>=\[\]-]{0,200}\Z")      # 빈칸만 (줄바꿈 · 따옴표 · ; · $ · ` 없음)
ID_RE = re.compile(r"^\d{8}-\d{6}$")
LOCK = threading.Lock()
DEFAULT = {"host": "", "port": 22, "user": "root", "password": ""}


# ---- 설정 (관리자)
def _cfg_path():
    return system.root() / "capture.json"


def settings(masked=True):
    from . import store
    c = {**DEFAULT, **system._jread(_cfg_path(), {})}
    if not c["host"]:
        url = ((store.secrets().get("pnet") or {}).get("url") or "")
        c["host"] = urllib.parse.urlparse(url).hostname or ""
        c["host_default"] = True
    if masked:
        c["password"] = "********" if c["password"] else ""
    return c


def set_settings(b):
    cur = system._jread(_cfg_path(), {})
    host = str(b.get("host") or "").strip()
    user = str(b.get("user") or "root").strip()
    if host and not re.match(r"^[A-Za-z0-9.:-]+$", host):
        raise ValueError("PNET 호스트 주소가 올바르지 않음")
    if not re.match(r"^[A-Za-z0-9._-]+$", user):
        raise ValueError("계정 이름이 올바르지 않음")
    c = {"host": host, "port": int(b.get("port") or 22), "user": user}
    pw = b.get("password")
    if pw in (None, "********"):
        c["password"] = cur.get("password", "")
    elif pw == "":
        c["password"] = ""
    else:
        from .. import vault
        c["password"] = vault.seal(str(pw))
    system._jwrite(_cfg_path(), c)
    return settings()


# ---- SSH
def _ssh(cfg, remote, timeout, stdout=subprocess.PIPE):
    from ..setup import CTL_KEY
    env = dict(os.environ)
    cmd = ["ssh", "-p", str(cfg["port"]), "-o", "BatchMode=no", "-o", "ConnectTimeout=10", "-o", "NumberOfPasswordPrompts=1",
           "-o", f"UserKnownHostsFile={system.root() / 'capture_known_hosts'}", "-o", "StrictHostKeyChecking=accept-new"]
    if CTL_KEY.exists():
        cmd += ["-i", str(CTL_KEY)]
    if cfg.get("password"):
        from .. import vault
        ap = system.root() / "askpass.sh"
        if not ap.exists():
            ap.write_text('#!/bin/sh\nprintf "%s\\n" "$LK_SSH_PW"\n')
            os.chmod(ap, 0o700)
        env.update(SSH_ASKPASS=str(ap), SSH_ASKPASS_REQUIRE="force", DISPLAY=env.get("DISPLAY", ":0"),
                   LK_SSH_PW=vault.unseal(cfg["password"]))
    else:
        cmd[cmd.index("BatchMode=no")] = "BatchMode=yes"
    cmd += [f"{cfg['user']}@{cfg['host']}", remote]
    return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.PIPE, env=env)


def test():
    cfg = settings(masked=False)
    if not cfg["host"]:
        raise ValueError("PNET 호스트 주소가 없음")
    p = _ssh(cfg, "command -v tcpdump && id -u", 20)
    try:
        out, err = p.communicate(timeout=25)
    except subprocess.TimeoutExpired:
        p.kill()
        raise RuntimeError("SSH 응답 없음 (25초)")
    if p.returncode:
        raise RuntimeError(_err(err) or f"SSH 실패 ({p.returncode})")
    lines = out.decode().split()
    if len(lines) < 2:
        raise RuntimeError("PNET 호스트에 tcpdump 가 없음")
    return {"ok": True, "message": f"연결됨 · tcpdump {lines[0]}" + (" · root" if lines[-1] == "0" else " · root 아님 (탭을 못 볼 수 있음)")}


def _err(b):
    lines = [l for l in b.decode(errors="replace").splitlines() if l.strip() and not l.startswith("Warning: Permanently added")]
    return "\n".join(lines[-3:])[:400]


# ---- 어디서
def iface_index(dev, port):
    """장비 포트 이름 → PNET 인터페이스 번호"""
    for i in range(0, dev.ethernet):
        if dev.platform.ifname(i) == port:
            return i
    raise ValueError(f"{dev.name} 에 {port} 포트가 없음")


def targets(fab):
    """화면용: 장비 · 호스트와 캡처할 수 있는 포트 (연결된 상대 표시)"""
    out = []
    for d in fab.devices:
        peer = {p.ifname: p.peer for p in d.links + d.host_ports + ([d.dci] if d.dci else [])}
        ports = [{"name": d.platform.ifname(0), "peer": "관리망"}] + \
                [{"name": n, "peer": peer.get(n, "")} for n in d.port_names()]
        out.append({"device": d.name, "ports": ports})
    for h in fab.hosts:
        out.append({"device": h.name, "host": True, "ports": [{"name": "eth0", "peer": f"{h.leaf} {h.leaf_if}"}]})
    return out


def _tap(run, fab, device, port):
    hosts = {h.name: h for h in fab.hosts}
    if device in hosts:
        idx = 0
    else:
        dev = next((d for d in fab.devices if d.name == device), None)
        if not dev:
            raise ValueError(f"{device} 장비 없음")
        idx = iface_index(dev, port)
    run.connect()
    node = run.pn.node_by_name(device)
    if not node:
        raise RuntimeError(f"PNET 랩에 {device} 노드가 없음")
    return f"vunl{runtime_id(node)}_{idx}"


def runtime_id(node):
    """탭 vunl<번호>_<포트> 의 번호는 랩 파일의 노드 id 가 아니라 PNET 이 켤 때 매기는 실행 번호다.
    랩을 지우고 다시 지으면 둘이 달라진다 (12/27 완전 초기화 뒤 spine-1: id 1 · 실행 5).
    콘솔 포트가 30000 + 실행 번호라 거기서 얻는다 (꺼져 있어 포트가 없으면 id)"""
    port = int(node.get("port") or 0)
    return port - 30000 if 30000 < port < 40000 else int(node["id"])


# ---- 캡처
def _dir(name):
    from . import policy
    d = policy.state_dir(name) / "captures"
    d.mkdir(parents=True, exist_ok=True)
    return d


def trim(blob):
    """pcap 을 마지막 온전한 패킷까지 자름 → (bytes, 패킷 수)"""
    if len(blob) < 24:
        return b"", 0
    magic = blob[:4]
    end = "<" if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1") else ">"
    off, n = 24, 0
    while off + 16 <= len(blob):
        incl = struct.unpack(end + "I", blob[off + 8:off + 12])[0]
        if off + 16 + incl > len(blob):
            break
        off += 16 + incl
        n += 1
    return blob[:off], n


def summarize(blob):
    """패킷 수 · 걸린 시간 · 프로토콜 · 많이 주고받은 쌍 (이더넷만)"""
    if len(blob) < 24:
        return {"packets": 0, "seconds_seen": 0, "protocols": [], "talkers": []}
    end = "<" if blob[:4] in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1") else ">"
    off, n, first, last = 24, 0, None, None
    proto, talk = Counter(), Counter()
    while off + 16 <= len(blob):
        ts, _, incl, _ = struct.unpack(end + "IIII", blob[off:off + 16])
        pk = blob[off + 16:off + 16 + incl]
        off += 16 + incl
        n += 1
        first = ts if first is None else first
        last = ts
        p, pair = _classify(pk)
        proto[p] += 1
        if pair:
            talk[pair] += 1
    return {"packets": n, "seconds_seen": (last - first) if n else 0,
            "protocols": proto.most_common(8), "talkers": [[f"{a} → {b}", c] for (a, b), c in talk.most_common(6)]}


def _ip4(b):
    return ".".join(str(x) for x in b)


def _classify(pk):
    if len(pk) < 14:
        return "?", None
    et, o = struct.unpack("!H", pk[12:14])[0], 14
    while et in (0x8100, 0x88A8) and len(pk) >= o + 4:          # VLAN 태그
        et, o = struct.unpack("!H", pk[o + 2:o + 4])[0], o + 4
    if et == 0x0806:
        return "ARP", None
    if et == 0x88CC:
        return "LLDP", None
    if et == 0x86DD:
        return "IPv6", None
    if pk[0:6] == b"\x01\x80\xc2\x00\x00\x00":
        return "STP", None
    if pk[0:6] == b"\x01\x00\x0c\xcc\xcc\xcc":
        return "CDP", None
    if et != 0x0800 or len(pk) < o + 20:
        return f"0x{et:04x}", None
    ihl = (pk[o] & 0x0F) * 4
    pr, src, dst = pk[o + 9], _ip4(pk[o + 12:o + 16]), _ip4(pk[o + 16:o + 20])
    l4 = o + ihl
    if pr == 1:
        return "ICMP", (src, dst)
    if pr == 89:
        return "OSPF", (src, dst)
    if pr in (6, 17) and len(pk) >= l4 + 4:
        sp, dp = struct.unpack("!HH", pk[l4:l4 + 4])
        if pr == 6:
            return ("BGP" if 179 in (sp, dp) else "SSH" if 22 in (sp, dp) else "HTTPS" if 443 in (sp, dp) else "TCP"), (src, dst)
        name = {4789: "VXLAN", 514: "syslog", 161: "SNMP", 162: "SNMP", 123: "NTP", 53: "DNS", 3784: "BFD", 67: "DHCP", 68: "DHCP"}
        return name.get(dp) or name.get(sp) or "UDP", (src, dst)
    return f"IP {pr}", (src, dst)


def run(run_, fab, device, port, seconds=30, flt="", who="", say=print):
    """캡처 한 번 → 메타"""
    seconds = int(seconds)
    if not 1 <= seconds <= MAX_SECONDS:
        raise ValueError(f"시간은 1~{MAX_SECONDS}초")
    flt = (flt or "").strip()
    if not FILTER_RE.match(flt):
        raise ValueError("필터에 쓸 수 없는 글자가 있음 (tcpdump 식: host 10.0.0.1 and port 179)")
    cfg = settings(masked=False)
    if not cfg["host"]:
        raise ValueError("PNET 호스트 SSH 설정이 없음 — 캡처 탭의 'PNET 호스트 SSH' 를 먼저 넣으세요")
    if not LOCK.acquire(blocking=False):
        raise ValueError("다른 캡처가 진행 중 — 한 번에 하나만 합니다")
    try:
        try:
            tap = _tap(run_, fab, device, port)
        finally:
            run_.close()
        say(f"{device} {port} → PNET 탭 {tap} · {seconds}초" + (f" · 필터 {flt}" if flt else ""))
        q = shlex.quote(tap)
        remote = (f"ip link show {q} >/dev/null 2>&1 || {{ echo NO_SUCH_TAP >&2; exit 3; }}; "
                  f"timeout {seconds} tcpdump -i {q} -U -s 0 -w - {shlex.quote(flt) if flt else ''} 2>/dev/null; true")
        p = _ssh(cfg, remote, seconds + 30)
        buf, cut = bytearray(), False
        end = time.time() + seconds + 30
        while True:
            chunk = p.stdout.read1(65536) if hasattr(p.stdout, "read1") else p.stdout.read(65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) >= MAX_BYTES:
                cut = True
                say(f"10 MB 에 닿아 멈춤")
                p.kill()
                break
            if time.time() > end:
                p.kill()
                break
        try:
            _, err = p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
            err = b""
        if not buf:
            if b"NO_SUCH_TAP" in err:
                raise RuntimeError(f"PNET 호스트에 탭 {tap} 이 없음 — 노드가 꺼져 있거나 랩을 다시 지은 뒤 번호가 바뀜")
            raise RuntimeError(f"받은 패킷 없음 — {_err(err) or '탭 이름이나 SSH 권한을 확인하세요'}")
        blob, n = trim(bytes(buf[:MAX_BYTES]))
        cid = time.strftime("%Y%m%d-%H%M%S")
        d = _dir(fab.name)
        (d / f"{cid}.pcap").write_bytes(blob)
        meta = {"id": cid, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "who": who, "device": device, "port": port, "tap": tap,
                "seconds": seconds, "filter": flt, "bytes": len(blob), "cut": cut, **summarize(blob)}
        (d / f"{cid}.json").write_text(json.dumps(meta, ensure_ascii=False))
        for p_ in sorted(d.glob("*.json"))[:-KEEP]:
            p_.unlink(missing_ok=True)
            p_.with_suffix(".pcap").unlink(missing_ok=True)
        size = f"{len(blob) // 1024} KB" if len(blob) >= 1024 else f"{len(blob)} B"
        say(f"패킷 {meta['packets']}개 · {size}" + (" (10 MB 에서 자름)" if cut else ""))
        return meta
    finally:
        LOCK.release()


def listing(name):
    out = []
    for p in sorted(_dir(name).glob("*.json"), reverse=True):
        try:
            out.append(json.loads(p.read_text()))
        except ValueError:
            pass
    return out


def pcap(name, cid):
    if not ID_RE.match(cid or ""):
        raise ValueError("캡처 id 형식이 아님")
    p = _dir(name) / f"{cid}.pcap"
    if not p.exists():
        raise ValueError("캡처 없음")
    return p.read_bytes()

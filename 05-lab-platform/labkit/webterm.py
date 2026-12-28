"""웹 터미널: 브라우저(xterm.js) ↔ 웹소켓(/ws/term) ↔ 장비 SSH · PNET 콘솔(telnet) · 노드 SSH.

- 대상은 이름으로만 고른다 (주소를 브라우저가 줄 수 없음). 패브릭 장비는 관리망이 있으면 SSH, 없거나 호스트면 PNET 콘솔.
- 운영자 이상, 패브릭 범위 안에서만 (rbac 를 POST /api/fabric/<f>/terminal · /api/nodes/<n>/terminal 로 판정).
- 열고 닫을 때 감사 기록, 화면 출력은 세션 기록 파일로 (관리자만 봄). 입력이 30분 없으면 끊음, 동시 6개.
- 여기서 바꾼 장비 설정은 의도와 달라 드리프트로 잡힌다 — 처음에 그렇게 알려 준다.
MFO 콘솔(lab5)의 웹 SSH 를 옮겨 온 것. 표준 라이브러리만 쓴다.
"""
import base64
import fcntl
import hashlib
import os
import pty
import re
import select
import signal
import socket
import struct
import termios
import threading
import time

from . import system

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
IDLE_SEC = 1800
MAX_SESSIONS = 6
LOG_MAX = 2 * 2**20
KEEP = 200
ACTIVE = {}
_LOCK = threading.Lock()
ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][\w.-]{0,62}$")


# ---- 웹소켓 (RFC 6455, 서버 쪽: 보내는 프레임은 가리지 않음, 받는 프레임은 가려져 옴)
def ws_frame(op, data):
    n = len(data)
    head = bytes([0x80 | op]) + (bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536
                                 else b"\x7f" + struct.pack(">Q", n))
    return head + data


def ws_read(rfile):
    """프레임 하나 → (op, 내용). 끊기면 (8, b'')"""
    h = rfile.read(2)
    if len(h) < 2:
        return 8, b""
    op, n, masked = h[0] & 0x0F, h[1] & 0x7F, h[1] & 0x80
    if n == 126:
        n = struct.unpack(">H", rfile.read(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", rfile.read(8))[0]
    if n > 1_000_000:
        return 8, b""
    mask = rfile.read(4) if masked else b""
    data = rfile.read(n)
    if len(data) < n:
        return 8, b""
    if masked:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return op, data


def accept_key(key):
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()


def telnet_clean(buf, sock, carry=None):
    """telnet 협상(IAC)을 걸러 내고 거절 응답. 화면에 쓸 바이트만.
    carry(bytearray)를 주면 읽기 끝에서 잘린 IAC 조각을 담아 두었다 다음 읽기 앞에 붙임"""
    if carry is not None:
        buf, carry[:] = bytes(carry) + buf, b""
    out, i = bytearray(), 0
    while i < len(buf):
        b = buf[i]
        if b != 255:
            out.append(b)
            i += 1
        elif i + 1 < len(buf) and buf[i + 1] == 255:
            out.append(255)
            i += 2
        elif i + 2 < len(buf) and buf[i + 1] in (251, 252, 253, 254):
            cmd, opt = buf[i + 1], buf[i + 2]
            if cmd == 253:                                   # DO → WONT
                sock.sendall(bytes([255, 252, opt]))
            elif cmd == 251:                                 # WILL → 에코 · SGA 만 받아들임
                sock.sendall(bytes([255, 253 if opt in (1, 3) else 254, opt]))
            i += 3
        elif i + 1 < len(buf) and buf[i + 1] == 250:         # 부속 협상은 SE 까지 버림
            j = buf.find(bytes([255, 240]), i)
            if j < 0 and carry is not None:
                carry[:] = buf[i:]
                break
            i = len(buf) if j < 0 else j + 2
        elif carry is not None and (i + 1 >= len(buf) or (buf[i + 1] in (251, 252, 253, 254) and i + 2 >= len(buf))):
            carry[:] = buf[i:]                                # 잘린 IAC: 다음 읽기에서 마저
            break
        else:
            i += 2
    return bytes(out)


# ---- 대상 찾기
def resolve(cfg, kind, fabric, name):
    """이름 → 접속 방법. 주소 · 암호는 서버 안에서만"""
    if not NAME_RE.match(name or ""):
        raise ValueError("대상 이름이 올바르지 않음")
    if kind == "node":
        from . import nodes
        n = next((x for x in nodes.listing(cfg) if x["name"] == name), None)
        if not n or not n.get("ip"):
            raise ValueError(f"노드 {name} 없음 (또는 주소 없음)")
        return {"label": f"노드 {name}", "how": "ssh", "host": n["ip"], "user": cfg.ssh_user,
                "key": cfg.ssh_private_key, "password": None, "fabric": None}
    if kind != "dev":
        raise ValueError("kind 는 dev 또는 node")
    from .fabric import deploy, policy, store
    if not NAME_RE.match(fabric or ""):
        raise ValueError("패브릭 이름이 올바르지 않음")
    fab, pcfg = store.load(fabric)
    if not policy.built(fabric):
        raise ValueError(f"아직 짓지 않은 패브릭입니다 ({fabric})")
    dev = next((d for d in fab.devices if d.name == name), None)
    host = next((h for h in fab.hosts if h.name == name), None)
    if not dev and not host:
        raise ValueError(f"{fabric} 에 {name} 없음")
    if dev and fab.mgmt and dev.mgmt_ip:
        return {"label": f"{fabric} · {name}", "how": "ssh", "host": dev.mgmt_ip, "user": fab.admin_user,
                "password": fab.admin_password, "key": None, "fabric": fabric}
    if deploy.PNET_LOCK.locked():
        raise ValueError("PNET 을 다른 작업이 쓰는 중 — 끝난 뒤 콘솔을 여세요")
    r = deploy.Run(fab, pcfg)
    try:
        r.connect()
        node = r.pn.node_by_name(name)
        if not node:
            raise ValueError(f"PNET 랩에 {name} 노드가 없음")
        h, port = r.pn.console(node)
    finally:
        r.close()
    return {"label": f"{fabric} · {name} (콘솔)", "how": "telnet", "host": h, "port": port, "fabric": fabric}


def banner(t):
    how = {"ssh": f"SSH {t.get('user')}@{t['host']}", "telnet": "PNET 콘솔"}[t["how"]]
    lines = [f"[labkit] {t['label']} — {how}", "[labkit] 이 세션은 기록됩니다 (감사 기록 · 세션 기록)."]
    if t.get("fabric"):
        lines.append("[labkit] 여기서 바꾼 설정은 의도와 달라 드리프트로 표시됩니다. 설정 변경은 변경 요청으로 하세요.")
    return ("\r\n".join(f"\x1b[36m{x}\x1b[0m" for x in lines) + "\r\n\r\n").encode()


# ---- 세션 기록
def _dir():
    d = system.root() / "terminal"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _prune():
    fs = sorted(_dir().glob("*.log"))
    for f in fs[:-KEEP]:
        f.unlink(missing_ok=True)


def listing():
    out = []
    for f in sorted(_dir().glob("*.log"), reverse=True):
        head = f.open("rb").readline().decode(errors="replace").strip()
        out.append({"id": f.stem, "bytes": f.stat().st_size, "head": head[:200]})
    with _LOCK:
        active = [dict(v) for v in ACTIVE.values()]
    return {"sessions": out, "active": active}


def transcript(sid):
    if not ID_RE.match(sid or ""):
        raise ValueError("세션 id 형식")
    f = _dir() / f"{sid}.log"
    if not f.exists():
        raise ValueError("없는 세션")
    return f.read_bytes()


# ---- 이어 주기
def _ssh_child(t):
    cmd = ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
           "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=30", "-o", "NumberOfPasswordPrompts=1"]
    env = dict(os.environ, TERM="xterm-256color", LANG="C.UTF-8")
    if t.get("password"):
        ap = system.root() / "askpass.sh"
        if not ap.exists():
            ap.write_text('#!/bin/sh\nprintf "%s\\n" "$LK_SSH_PW"\n')
            os.chmod(ap, 0o700)
        env.update(SSH_ASKPASS=str(ap), SSH_ASKPASS_REQUIRE="force", DISPLAY=env.get("DISPLAY", ":0"), LK_SSH_PW=t["password"])
        cmd += ["-o", "PubkeyAuthentication=no"]
    elif t.get("key"):
        cmd += ["-i", t["key"], "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes"]
    cmd.append(f"{t['user']}@{t['host']}")
    return cmd, env


def serve(h, t, who, cols=120, rows=32):
    """웹소켓으로 올리고(101) 대상과 양방향으로 잇는다. 끝날 때까지 돌아오지 않음"""
    with _LOCK:
        if len(ACTIVE) >= MAX_SESSIONS:
            return h.send(429, {"error": f"웹 터미널은 동시에 {MAX_SESSIONS}개까지"})
        sid = time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(3).hex()
        ACTIVE[sid] = {"id": sid, "who": who, "target": t["label"], "since": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "ip": h.client_ip()}
    ip = h.client_ip()
    h.wfile.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Accept: {accept_key(h.headers.get('Sec-WebSocket-Key', ''))}\r\n\r\n").encode())
    h.wfile.flush()
    h.close_connection = True
    h._status = 101
    lock, stop, t0 = threading.Lock(), threading.Event(), time.time()
    log = (_dir() / f"{sid}.log").open("ab")
    log.write(f"{ACTIVE[sid]['since']}  {who}  {t['label']}  ({t['how']} {t['host']})\n".encode())
    logged = [0]
    system.audit("WS", "/ws/term", 101, ip, who, note=f"웹 터미널 열림 {t['label']} · 세션 {sid}")

    def send(op, data):
        with lock:
            h.wfile.write(ws_frame(op, data))
            h.wfile.flush()

    def record(d):
        if logged[0] < LOG_MAX:
            log.write(d[:LOG_MAX - logged[0]])
            logged[0] += len(d)

    pid = fd = sk = None
    try:
        send(2, banner(t))
        if t["how"] == "ssh":
            cmd, env = _ssh_child(t)
            pid, fd = pty.fork()
            if pid == 0:                                     # 자식: ssh 로 바뀜
                try:
                    os.execvpe("ssh", cmd, env)
                finally:
                    os._exit(127)
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

            def read_out():
                return os.read(fd, 4096) if select.select([fd], [], [], 1)[0] else b"\0"

            def write_in(b):
                os.write(fd, b)

            def resize(c, r):
                fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", max(r, 2), max(c, 2), 0, 0))
        else:
            sk = socket.create_connection((t["host"], int(t["port"])), timeout=8)
            sk.settimeout(None)
            sk.sendall(b"\r")                                # 콘솔은 조용하므로 한 줄 깨움
            tcarry = bytearray()

            def read_out():
                if not select.select([sk], [], [], 1)[0]:
                    return b"\0"
                d = sk.recv(4096)
                return telnet_clean(d, sk, tcarry) or (b"\0" if d else b"")

            def write_in(b):
                sk.sendall(b.replace(b"\xff", b"\xff\xff"))

            def resize(c, r):
                pass

        def pump():                                          # 대상 출력 → 브라우저 · 기록
            try:
                while not stop.is_set():
                    d = read_out()
                    if d == b"\0":
                        continue
                    if not d:
                        break
                    record(d)
                    send(2, d)
            except OSError:
                pass
            stop.set()
            try:
                send(2, "\r\n\x1b[33m[labkit] 연결이 끝났습니다\x1b[0m\r\n".encode())
                send(8, b"")
            except OSError:
                pass
        threading.Thread(target=pump, daemon=True).start()
        h.connection.settimeout(IDLE_SEC)
        while not stop.is_set():
            op, data = ws_read(h.rfile)                      # 브라우저 → 대상 (입력 'i…' · 크기 'r<열>,<줄>')
            if op == 8:
                break
            if op == 9:
                send(10, data)
            elif op in (1, 2) and data:
                kind, body = chr(data[0]), data[1:]
                if kind == "i":
                    write_in(body)
                elif kind == "r":
                    c, r = (int(x) for x in body.decode().split(","))
                    resize(c, r)
    except (OSError, ValueError, socket.timeout) as e:
        try:
            send(2, f"\r\n\x1b[31m[labkit] {e}\x1b[0m\r\n".encode())
        except OSError:
            pass
    finally:
        stop.set()
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
            except OSError:
                pass
        for x in (fd,):
            if x is not None:
                try:
                    os.close(x)
                except OSError:
                    pass
        if sk:
            sk.close()
        log.close()
        with _LOCK:
            ACTIVE.pop(sid, None)
        _prune()
        system.audit("WS", "/ws/term", 101, ip, who,
                     note=f"웹 터미널 닫힘 {t['label']} · {int(time.time() - t0)}초 · 출력 {logged[0]} B · 세션 {sid}")

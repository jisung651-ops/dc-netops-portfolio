"""labkit 컨트롤러 내구 시험: 일정 간격으로 운영 흐름을 반복하고 자원 · 오류를 기록.
python soak.py <url> <시간(h)> <간격(분)> <로그>   (LK_WEB_PASS 환경 변수)
한 바퀴: 상태(메모리 · 디스크 · 서비스 · 컨테이너) · 노드 만들기 → 웹 터미널 uptime → 지우기 · 백업 · 리포트(매 6바퀴) · 화면용 GET 들"""
import base64, http.cookiejar, json, os, socket, ssl, struct, sys, time, urllib.error, urllib.parse, urllib.request

URL, HOURS, GAP, LOG = sys.argv[1].rstrip("/"), float(sys.argv[2]), float(sys.argv[3]), sys.argv[4]
ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), urllib.request.HTTPCookieProcessor(jar))


def log(*a):
    line = time.strftime("%m-%d %H:%M:%S ") + " ".join(str(x) for x in a)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def req(m, p, b=None, t=180):
    r = urllib.request.Request(URL + p, method=m, data=json.dumps(b).encode() if b is not None else None,
                               headers={"Content-Type": "application/json"})
    try:
        with op.open(r, timeout=t) as f:
            return f.status, f.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def j(m, p, b=None, t=180):
    c, d = req(m, p, b, t)
    try:
        return c, json.loads(d)
    except ValueError:
        return c, d[:200]


def login():
    return j("POST", "/api/login", {"user": "admin", "password": os.environ["LK_WEB_PASS"]})[0] == 200


def job(d, limit=600):
    jid = d.get("id") if isinstance(d, dict) else None
    t0 = time.time()
    while jid and time.time() - t0 < limit:
        time.sleep(5)
        c, jd = j("GET", f"/api/jobs/{jid}")
        if isinstance(jd, dict) and jd.get("state") != "running":
            return jd.get("state"), int(time.time() - t0), (jd.get("result") or {}).get("error") if isinstance(jd.get("result"), dict) else None
    return "timeout", int(time.time() - t0), None


def term(name, cmd="uptime"):
    """웹 터미널로 노드에 붙어 명령 하나 → 출력에 load average 가 있으면 성공"""
    u = urllib.parse.urlparse(URL)
    cookie = "; ".join(f"{c.name}={c.value}" for c in jar)
    s = ctx.wrap_socket(socket.create_connection((u.hostname, u.port or 443), timeout=20), server_hostname=u.hostname)
    key = base64.b64encode(os.urandom(16)).decode()
    q = urllib.parse.urlencode({"kind": "node", "name": name, "fabric": "", "cols": 120, "rows": 40})
    s.sendall((f"GET /ws/term?{q} HTTP/1.1\r\nHost: {u.netloc}\r\nOrigin: {URL}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nCookie: {cookie}\r\n\r\n").encode())
    head = s.recv(4096)
    if b" 101 " not in head.split(b"\r\n")[0]:
        return False, head[:80]

    def send(t):
        d, m = t.encode(), os.urandom(4)
        s.sendall(bytes([0x81, 0x80 | len(d)]) + m + bytes(b ^ m[i % 4] for i, b in enumerate(d)))
    out, t0, sent = b"", time.time(), False
    s.settimeout(2)
    while time.time() - t0 < 25:
        try:
            h = s.recv(2)
            if len(h) < 2:
                break
            n = h[1] & 0x7f
            if n == 126:
                n = struct.unpack(">H", s.recv(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", s.recv(8))[0]
            body = b""
            while len(body) < n:
                body += s.recv(n - len(body))
            if h[0] & 0x0f == 8:
                break
            out += body
        except socket.timeout:
            pass
        if not sent and b"$ " in out:
            send("i" + cmd + "\r"); sent = True
        if sent and b"load average" in out:
            send("iexit\r"); time.sleep(1); break
    s.close()
    return b"load average" in out, len(out)


login()
end, n, fails = time.time() + HOURS * 3600, 0, 0
log(f"시작 {URL} {HOURS}h 간격 {GAP}분")
while time.time() < end:
    n += 1; t0 = time.time(); bad = []
    try:
        c, st = j("GET", "/api/system/status")
        if c == 401:
            login(); c, st = j("GET", "/api/system/status")
        svc = [s["name"] for s in st.get("services", []) if s.get("state") not in ("active", "running")]
        mem = round((st["mem"]["total"] - st["mem"]["avail"]) / 2**20)
        disk = st["disks"][0]["pct"]
        cont = len(st.get("containers") or [])
        if svc:
            bad.append(f"서비스 {svc}")
        if cont < 4:
            bad.append(f"컨테이너 {cont}")
        c, d = j("POST", "/api/nodes", {"name": "soak", "role": "base"}, t=60)
        state, sec, err = job(d)
        if state != "done":
            bad.append(f"노드 만들기 {state} {err}")
        else:
            okt, info = term("soak")
            if not okt:
                bad.append(f"웹 터미널 {info}")
        c, d = j("DELETE", "/api/nodes/soak", t=60)
        st2, sec2, err2 = job(d, 300)
        if st2 != "done":
            bad.append(f"노드 지우기 {st2} {err2}")
        c, bk = req("POST", "/api/system/backup", {"passphrase": "Soak-backup-1"})
        if c != 200:
            bad.append(f"백업 {c}")
        if n % 6 == 1:
            c, d = j("POST", "/api/reports", {"period": "daily"})
            if c not in (200, 202):
                bad.append(f"리포트 {c}")
        for p in ("/api/nodes", "/api/catalog", "/api/fabric", "/api/system/audit?limit=50", "/api/system/terminals", "/api/jobs"):
            c, _ = req("GET", p)
            if c != 200:
                bad.append(f"GET {p} {c}")
        fails += bool(bad)
        log(f"#{n} {'OK ' if not bad else '실패'} 메모리 {mem}MB 디스크 {disk}% 컨테이너 {cont} 노드 {sec}초 load {st['load'][0]} "
            f"{int(time.time() - t0)}초 {' | '.join(bad)}")
    except Exception as e:
        fails += 1
        log(f"#{n} 예외 {type(e).__name__}: {e}")
        time.sleep(30)
        try:
            login()
        except Exception as e2:  # 망이 잠깐 끊겨도 시험은 계속 (다음 바퀴에서 다시)
            log(f"#{n} 다시 로그인 실패 {type(e2).__name__}: {e2}")
    time.sleep(max(10, GAP * 60 - (time.time() - t0)))
log(f"끝 {n}바퀴 실패 {fails}")

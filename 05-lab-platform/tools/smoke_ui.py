#!/usr/bin/env python3
"""포털 화면 점검: 헤드리스 Chrome 으로 로그인한 뒤 화면을 하나씩 열어 스크립트 오류 · 빈 화면 · 불러오기 실패를 찾는다.

  python3 tools/smoke_ui.py https://<컨트롤러> [--user admin]      # 암호는 LABKIT_SMOKE_PASS 또는 물어봄
  python3 tools/smoke_ui.py https://127.0.0.1:19445 --theme light --shots /tmp/lk-shots

표준 라이브러리만 쓴다 (Chrome DevTools 프로토콜을 작은 웹소켓으로 직접). Chrome · Chromium 이 있어야 한다.
바꾸는 요청은 보내지 않는다 (로그인 · 로그아웃만). 결과: 화면마다 한 줄, 하나라도 실패하면 종료 코드 1.
"""
import argparse
import base64
import getpass
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

FTABS = ["overview", "tenants", "interfaces", "freeform", "resources", "requests", "history", "delta", "backups",
         "endpoints", "path", "cli", "capture", "compliance", "logs", "images", "baseline", "config"]          # static/fabric.js FGROUPS
PAGES = ["overview", "nodes", "catalog", "fabrics", *[f"fabrics/{{f}}/{t}" for t in FTABS], "orch", "monitor", "alerts", "reports", "quality",
         "jobs", "audit", "system", "admin/account", "admin/users", "admin/notify", "admin/tokens", "admin/backup", "admin/upgrade", "apidoc"]

CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]


class WS:
    """CDP 에 필요한 만큼만: 텍스트 프레임 주고받기 (클라이언트는 가림 필수, 서버 프레임은 안 가림)"""

    def __init__(self, url):
        u = urllib.parse.urlparse(url)
        self.s = socket.create_connection((u.hostname, u.port), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.s.recv(1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise RuntimeError(f"웹소켓 연결 실패: {head[:80]!r}")

    def send(self, text):
        data, mask = text.encode(), os.urandom(4)
        n = len(data)
        hdr = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536
                               else bytes([0x80 | 127]) + struct.pack(">Q", n))
        self.s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            c = self.s.recv(n - len(buf))
            if not c:
                raise RuntimeError("웹소켓이 끊김")
            buf += c
        return buf

    def recv(self):
        out = b""
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            data = self._read(n)
            op = b1 & 0x0F
            if op == 9:                                   # ping → pong
                continue
            if op in (1, 0):
                out += data
                if b1 & 0x80:
                    return out.decode()


class Browser:
    def __init__(self, port=9399, theme="dark"):
        exe = next((c for c in CHROMES if os.path.exists(c) or shutil.which(c)), None)
        if not exe:
            raise SystemExit("Chrome · Chromium 을 찾지 못함")
        self.prof = tempfile.mkdtemp(prefix="lk-smoke-")
        self.p = subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={self.prof}",
                                   "--window-size=1440,900", "--ignore-certificate-errors", "--no-first-run", "--lang=ko-KR",
                                   "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.25)
        else:
            raise SystemExit("Chrome 디버그 포트가 열리지 않음")
        self.ws, self.n, self.errors = WS(page["webSocketDebuggerUrl"]), 0, []
        self.cdp("Runtime.enable")
        self.cdp("Page.enable")
        self.cdp("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": theme}])

    def _event(self, m):
        meth, p = m.get("method"), m.get("params", {})
        if meth == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails", {})
            self.errors.append((d.get("exception") or {}).get("description") or d.get("text", "?"))
        elif meth == "Runtime.consoleAPICalled" and p.get("type") == "error":
            self.errors.append(" ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", [])))
        elif meth == "Page.javascriptDialogOpening":     # confirm · alert 가 뜨면 닫음 (바꾸는 일은 하지 않음)
            self.n += 1
            self.ws.send(json.dumps({"id": self.n, "method": "Page.handleJavaScriptDialog", "params": {"accept": False}}))

    def cdp(self, method, **params):
        self.n += 1
        my = self.n
        self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv())
            if "method" in m:
                self._event(m)
                continue
            if m.get("id") == my:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result", {})

    def js(self, expr):
        r = self.cdp("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if r.get("exceptionDetails"):
            raise RuntimeError((r["exceptionDetails"].get("exception") or {}).get("description", "js 오류"))
        return r.get("result", {}).get("value")

    def wait(self, expr, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if self.js(expr):
                return True
            time.sleep(0.3)
        return False

    def shot(self, path):
        d = self.cdp("Page.captureScreenshot", format="png")["data"]
        with open(path, "wb") as f:
            f.write(base64.b64decode(d))

    def close(self):
        self.p.terminate()
        shutil.rmtree(self.prof, ignore_errors=True)


# 한 화면이 다 그려졌는지: '불러오는 중' 이 사라지고, fail() 이 그린 오류 띠만 있지 않을 것
STATE_JS = r"""(() => {
  const m = document.querySelector('#main'); if (!m) return {ok:false, why:'틀 없음'};
  const txt = m.innerText || '';
  if (/불러오는 중/.test(txt) && txt.length < 200) return {wait:true};
  const kids = [...m.children];
  if (kids.length === 2 && kids[0].classList.contains('ph') && kids[1].matches('.banner.warn'))
    return {ok:false, why:'불러오기 실패: ' + kids[1].innerText.slice(0, 160)};
  if (txt.trim().length < 20) return {wait:true};
  return {ok:true, size: m.innerHTML.length, title: (m.querySelector('h1') || {}).innerText || ''};
})()"""


def main():
    ap = argparse.ArgumentParser(description="labkit 포털 화면 점검 (헤드리스 Chrome)")
    ap.add_argument("url")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--theme", choices=["dark", "light"], default="dark")
    ap.add_argument("--shots", help="화면마다 PNG 를 남길 폴더")
    ap.add_argument("--port", type=int, default=9399)
    a = ap.parse_args()
    pw = os.environ.get("LABKIT_SMOKE_PASS") or getpass.getpass(f"{a.user} 암호: ")
    url = a.url.rstrip("/")
    b = Browser(a.port, a.theme)
    fails = 0
    try:
        b.cdp("Page.navigate", url=url + "/")
        b.wait("!!document.querySelector('#lf') || !!document.querySelector('#main')", 30)
        b.js(f"localStorage.setItem('labkit.prefs', JSON.stringify({{...(typeof P === 'object' ? P : {{}}), theme: {json.dumps(a.theme)}}}))")
        if b.js("!!document.querySelector('#lf')"):
            r = b.js(f"""fetch('/api/login', {{method:'POST', headers:{{'Content-Type':'application/json'}},
                     body: JSON.stringify({{user:{json.dumps(a.user)}, password:{json.dumps(pw)}}})}}).then(r => r.status)""")
            if r != 200:
                raise SystemExit(f"로그인 실패 ({r})")
        b.js("location.hash = '#/overview'; location.reload()"); time.sleep(1)
        if not b.wait("!!document.querySelector('nav a')", 30):
            raise SystemExit("포털 틀이 뜨지 않음")
        fabs = b.js("fetch('/api/fabric').then(r => r.json()).then(d => d.fabrics.filter(f => f.built !== false).map(f => f.name))") or []
        f0 = fabs[0] if fabs else None
        print(f"labkit 화면 점검 · {url} · {a.user} · {a.theme} · 패브릭 {', '.join(fabs) or '없음'}")
        if a.shots:
            os.makedirs(a.shots, exist_ok=True)
        for i, pg in enumerate(PAGES, 1):
            if "{f}" in pg and not f0:
                print(f"  -    {pg:28s} 건너뜀 (지은 패브릭 없음)")
                continue
            h = pg.format(f=f0)
            b.errors.clear()
            b.js(f"document.querySelector('#main').innerHTML = ''; location.hash = '#/{h}'")   # 앞 화면이 남아 잘못 보지 않게
            st, t0 = {}, time.time()
            while time.time() - t0 < 25:
                time.sleep(0.4)
                st = b.js(STATE_JS) or {}
                if not st.get("wait"):
                    break
            time.sleep(0.6)                                 # 그린 직후 이어지는 비동기 오류까지
            errs = list(b.errors)
            ok = st.get("ok") and not errs
            why = st.get("why") or ("시간 초과" if st.get("wait") else "") or (errs[0].splitlines()[0][:160] if errs else "")
            print(f"  {'ok' if ok else '실패':4s} {h:28s} {f'{time.time() - t0:4.1f}초':>6s}  {st.get('title', '') if ok else why}")
            fails += not ok
            if a.shots:
                b.shot(os.path.join(a.shots, f"{i:02d}-{h.replace('/', '_')}.png"))
        b.js("fetch('/api/logout', {method:'POST'})")
    finally:
        b.close()
    print(f"{len(PAGES)}개 중 실패 {fails}" if fails else "모두 통과")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()

"""labkit 웹 포털 (표준 라이브러리만): 개요 · 노드 · 카탈로그 · 작업.

  LABKIT_WEB_PASS='...' python -m labkit.web [--port 8443] [--bind 0.0.0.0]
      [--tls-cert portal.crt --tls-key portal.key [--redirect-port 80]]

긴 작업(노드 만들기·앱 켜기)은 작업 큐로 돌리고, 화면은 /api/jobs/<id> 로 로그를 따라간다.
"""
import argparse
import hashlib
import hmac
import json
import os
import secrets
import socket
import ssl
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, apps, catalog, config, nodes, rbac, setup, tls
from .esxi import Esxi, EsxiError

from .jobs import JOBS, fabric_busy, run_job
from .views import STATIC, GRAFANA, PROMETHEUS, COLLECTOR, HOP, local_get, monitor_view
from .routes_fabric import FabricRoutes
from .routes_system import SystemRoutes

SESSION_TTL = 12 * 3600

UPLOAD_MAX = 200 * 2**20


class App:
    def __init__(self, cfg, password, persist=True):
        self.cfg = cfg
        self.persist = persist
        self.key = self._load_key()
        self.pw_hash = hashlib.sha256(password.encode()).digest()
        self.fails, self.flock = {}, threading.Lock()
        self.ufails = {}                      # 사용자 이름마다 틀린 시각 (주소를 바꿔 가며 한 계정을 두드리는 것 막기)
        self.revoked = {}                     # 로그아웃한 쿠키 서명 → 끝나는 시각 (쿠키를 지워도 사본은 남으므로)
        self.seen = {}                        # 쿠키 서명 → 사람이 마지막으로 만진 시각 (입력 없이 오래 두면 끝)

    def _load_key(self, new=False):
        """세션 키는 파일로 둔다 — 업그레이드 · 재시작 뒤에도 로그인이 이어짐. 못 쓰면 메모리에만"""
        if not self.persist:
            return secrets.token_bytes(32)
        from . import system
        try:
            p = system.root() / "session.key"
            if not new and p.exists() and len(p.read_bytes()) == 32:
                return p.read_bytes()
            k = secrets.token_bytes(32)
            p.write_bytes(k)
            p.chmod(0o600)
            return k
        except OSError:
            return secrets.token_bytes(32)

    def token(self, user="admin"):
        """끝나는 시각.무작위.사용자.서명 — 무작위가 있어 로그아웃 뒤 같은 초에 다시 들어와도 다른 쿠키 (이름에 . 이 있어도 됨)"""
        exp, nonce = str(int(time.time()) + SESSION_TTL), secrets.token_hex(6)
        sig = hmac.new(self.key, f"{exp}.{nonce}.{user}".encode(), "sha256").hexdigest()
        return f"{exp}.{nonce}.{user}.{sig}"

    def valid(self, tok, active=True):
        """맞으면 사용자 이름, 아니면 None"""
        return self.check(tok, active)[0]

    def check(self, tok, active=True):
        """→ (사용자 이름 또는 None, 까닭). active=False 는 화면이 저절로 부른 요청 (사람 입력 아님)"""
        try:
            head, sig = tok.rsplit(".", 1)
            exp, nonce, user = head.split(".", 2)
            good = hmac.new(self.key, head.encode(), "sha256").hexdigest()
            if not (hmac.compare_digest(sig, good) and int(exp) > time.time()):
                return None, "expired"
        except (ValueError, AttributeError):
            return None, "bad"
        now = time.time()
        with self.flock:
            if sig in self.revoked:
                return None, "logout"
            idle = rbac.idle_seconds()
            last = self.seen.get(sig)
            if idle and last and now - last > idle:
                self.revoked[sig] = int(exp)
                self.seen.pop(sig, None)
                return None, "idle"
            if active or last is None:
                self.seen[sig] = now
            if len(self.seen) > 2000 or len(self.revoked) > 2000:
                self.revoked = {k: e for k, e in self.revoked.items() if e > now}
                self.seen = {k: t for k, t in self.seen.items() if now - t < SESSION_TTL}
        return user, ""

    def revoke(self, tok):
        """로그아웃: 이 쿠키는 끝 (사본이 남아 있어도)"""
        try:
            exp, sig = tok.split(".", 1)[0], tok.rsplit(".", 1)[1]
            with self.flock:
                self.revoked[sig] = int(exp)
                self.seen.pop(sig, None)
        except (ValueError, AttributeError):
            pass

    def rotate(self):
        """세션 키를 새로 — 이미 받은 쿠키는 모두 무효 (admin 암호를 바꾼 뒤)"""
        self.key = self._load_key(new=True)

    # 로그인 막기: 주소마다 5분에 5번 틀리면 5분, 한 사용자 이름을 5분에 5번 틀리면 그 이름 5분,
    # 전체로 5분에 30번 틀리면 2분 잠금
    FAIL_WIN, FAIL_IP, FAIL_ALL, LOCK_IP, LOCK_ALL = 300, 5, 30, 300, 120

    def locked(self, ip, user=None):
        """잠겨 있으면 남은 초, 아니면 0"""
        now = time.time()
        with self.flock:
            for d in (self.fails, self.ufails):
                for k in list(d):
                    d[k] = [t for t in d[k] if now - t < self.FAIL_WIN]
                    if not d[k]:
                        del d[k]
            mine = self.fails.get(ip, [])
            name = self.ufails.get(user, []) if user else []
            every = sorted(t for v in self.fails.values() for t in v)
            if len(mine) >= self.FAIL_IP:
                return max(1, int(mine[-1] + self.LOCK_IP - now))
            if len(name) >= self.FAIL_IP:
                return max(1, int(name[-1] + self.LOCK_IP - now))
            if len(every) >= self.FAIL_ALL:
                return max(1, int(every[-1] + self.LOCK_ALL - now))
            return 0

    def failed(self, ip, user=None):
        with self.flock:
            self.fails.setdefault(ip, []).append(time.time())
            if user:
                self.ufails.setdefault(user, []).append(time.time())

    def check_pw(self, pw):
        """포털에서 바꾼 암호가 있으면 그것, 없으면 secret.env 의 처음 암호"""
        from . import system
        changed = system.portal_pass_check(pw)
        if changed is not None:
            return changed
        return hmac.compare_digest(hashlib.sha256((pw or "").encode()).digest(), self.pw_hash)


def system_audit_denied(h, method, p):
    """역할로 막힌 바꾸는 요청도 감사 기록에 남긴다"""
    from . import system
    try:
        system.audit(method, p, 403, h.client_ip(), getattr(h, "who", "?"), note="권한 없음")
    except Exception:
        pass


def make_handler(app):
    cfg = app.cfg

    def app_up(j, ip, a, secrets):
        j.say(f"{a} 올리기 ({ip}) — 이미지 받는 데 몇 분 걸릴 수 있음")
        r = apps.up(cfg, ip, a, secrets=secrets)
        j.say(f"{'켜짐 ' + r.get('url', '') if r['ok'] else '실패: ' + r['detail']}")
        if r.get("password"):
            j.say(f"관리자 암호 (처음 한 번만 표시): {r['password']}")
        return r

    class H(FabricRoutes, SystemRoutes, BaseHTTPRequestHandler):
        cfg = app.cfg
        portal = app            # 세션 키 · 암호 확인 · 로그인 잠금

        def cookie(self, user=None):
            return f"lk={app.token(user or getattr(self, 'user', 'admin'))}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_TTL}" + ("; Secure" if self.secure else "")
        server_version = f"labkit/{__version__}"
        secure = False          # HTTPS 로 뜨면 main 이 True 로: 쿠키에 Secure

        def log_message(self, fmt, *args):
            pass

        # ---- 응답 도우미
        def send(self, code, body, ctype="application/json; charset=utf-8", headers=None):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
            self.drain()
            self._status = code
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            if "Cache-Control" not in (headers or {}):
                self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def drain(self):
            """읽지 않은 요청 본문을 비운다 (작은 것만). 남긴 채 닫으면 RST 가 응답보다 먼저 갈 수 있음"""
            n = int(self.headers.get("Content-Length") or 0) if self.command == "POST" else 0
            if n and not getattr(self, "_body_read", False) and n <= 2**20:
                self._body_read = True
                self.rfile.read(n)

        def body(self):
            self._body_read = True
            n = int(self.headers.get("Content-Length") or 0)
            if n and self.headers.get("Content-Type", "").split(";")[0].strip() in ("application/gzip", "application/octet-stream"):
                if n > UPLOAD_MAX:
                    raise ValueError(f"파일이 너무 큼 (최대 {UPLOAD_MAX // 2**20} MB)")
                return {"_raw": self.rfile.read(n)}
            return json.loads(self.rfile.read(n) or b"{}") if n else {}

        def authed(self):
            """로그인 쿠키(사용자) 또는 API 토큰. self.who = 감사 기록 이름, self.role = 지금 역할"""
            c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
            self.scope, self.why = None, ""
            idle_h = self.headers.get("X-LK-Idle")    # 화면이 보내는 '마지막 입력 뒤 초' (저절로 새로 고침은 크게 옴)
            active = idle_h is None or (idle_h.isdigit() and int(idle_h) < 120)
            user, self.why = app.check(c["lk"].value, active) if "lk" in c else (None, "")
            if user:
                role = rbac.role_of(user)               # 지워졌거나 막힌 사용자는 쿠키가 있어도 끝
                if role:
                    self.who, self.user, self.role = user, user, role
                    self.scope = rbac.scope_of(user)    # 패브릭 범위 (None = 전부)
                    return True
            a = self.headers.get("Authorization", "")
            if a.startswith("Bearer "):
                from . import system
                t = system.token_auth(a[7:].strip())
                if t:
                    self.who, self.user, self.role = f"token:{t[0]}", None, t[1]
                    return True
            return False

        def permit(self, method, p):
            """역할로 막힌 요청이면 403 을 보내고 False"""
            if rbac.allowed(getattr(self, "role", None), method, p, getattr(self, "scope", None)):
                return True
            self.send(403, {"error": rbac.denied_msg(getattr(self, "role", None), getattr(self, "scope", None))})
            return False

        def client_ip(self):
            return self.client_address[0] if self.client_address else ""

        def need_login(self):
            why = getattr(self, "why", "")
            msg = {"idle": "입력이 없어 로그아웃되었습니다", "logout": "로그아웃된 세션입니다"}.get(why, "로그인 필요")
            return self.send(401, {"error": msg, **({"why": why} if why else {})})

        def audited(self, method, p, fn, body=None):
            """바꾸는 요청은 결과와 함께 감사 기록에 남긴다"""
            from . import system
            self._status, self._audit_body = None, body
            try:
                return fn()
            finally:
                try:
                    system.audit(method, p, self._status or 0, self.client_ip(), getattr(self, "who", "?"), self._audit_body)
                except Exception:
                    pass

        def proxy(self, addr):
            """로그인한 사용자만 컨트롤러 안 Grafana 로 중계 (같은 주소·HTTPS·로그인 하나로)"""
            import http.client
            if not self.authed():
                self.send_response(302)
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            n = int(self.headers.get("Content-Length") or 0)
            self._body_read = True
            body = self.rfile.read(n) if n else None
            hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
            hdrs["Host"] = f"{addr[0]}:{addr[1]}"
            c = http.client.HTTPConnection(*addr, timeout=60)
            try:
                c.request(self.command, self.path, body=body, headers=hdrs)
                r = c.getresponse()
                data = r.read()
            except OSError as e:
                return self.send(502, {"error": f"관제 스택 응답 없음 ({e})"})
            finally:
                c.close()
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() in HOP:
                    continue
                if k.lower() == "location":      # Grafana 가 root_url(localhost) 로 적는 주소 → 상대 경로
                    for pre in ("http://localhost", "http://127.0.0.1:3000", "http://127.0.0.1"):
                        if v.startswith(pre):
                            v = v[len(pre):] or "/"
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def ws_term(self):
            """웹 터미널 웹소켓. 같은 출처만, 권한은 POST …/terminal 로 판정 (조회 역할 · 범위 밖은 거절)"""
            from urllib.parse import parse_qs
            from . import webterm
            if "websocket" not in self.headers.get("Upgrade", "").lower() or not self.headers.get("Sec-WebSocket-Key"):
                return self.send(400, {"error": "웹소켓 요청이 아님"})
            origin = self.headers.get("Origin", "")
            if not origin or origin.split("://", 1)[-1] != self.headers.get("Host", ""):
                return self.send(403, {"error": "다른 출처에서 연 웹 터미널은 거절"})
            q = {k: v[0] for k, v in parse_qs(self.path.partition("?")[2]).items()}
            kind, fab, name = q.get("kind", ""), q.get("fabric", ""), q.get("name", "")
            check = f"/api/fabric/{fab}/terminal" if kind == "dev" else f"/api/nodes/{name}/terminal"
            if not rbac.allowed(getattr(self, "role", None), "POST", check, getattr(self, "scope", None)):
                return self.send(403, {"error": "웹 터미널은 운영자 이상, 맡은 패브릭 안에서만 쓸 수 있습니다"})
            try:
                t = webterm.resolve(cfg, kind, fab, name)
            except (ValueError, KeyError, RuntimeError, OSError) as e:
                return self.send(400, {"error": str(e)})
            try:
                cols, rows = max(20, min(400, int(q.get("cols") or 120))), max(5, min(200, int(q.get("rows") or 32)))
            except ValueError:
                cols, rows = 120, 32
            return webterm.serve(self, t, getattr(self, "who", "?"), cols, rows)

        # ---- 라우팅
        def do_GET(self):
            p = self.path.split("?")[0]
            if p == "/grafana" or p.startswith("/grafana/"):
                return self.proxy(GRAFANA)
            if p in ("/", "/index.html"):
                return self.send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            if p.startswith("/static/"):
                f = (STATIC / p[len("/static/"):]).resolve()
                if STATIC in f.parents and f.exists():
                    ctype = {"css": "text/css", "js": "text/javascript", "svg": "image/svg+xml", "woff2": "font/woff2",
                             "txt": "text/plain; charset=utf-8"}.get(f.suffix[1:], "application/octet-stream")
                    # 글꼴은 버전이 바뀌어도 같으므로 하루 캐시. 화면 코드는 업그레이드 뒤 바로 바뀌어야 하므로 캐시 안 함
                    hdr = {"Cache-Control": "max-age=86400"} if f.suffix == ".woff2" else None
                    return self.send(200, f.read_bytes(), ctype, headers=hdr)
                return self.send(404, {"error": "없음"})
            if p == "/api/session":
                ok = self.authed()
                return self.send(200, {"authed": ok, "version": __version__, **({"why": self.why} if not ok and self.why else {}),
                                       **({"user": self.who, "role": self.role, "role_name": rbac.ROLES.get(self.role, self.role),
                                           "separate_approval": rbac.settings()["separate_approval"],
                                           "fabrics": sorted(self.scope) if self.scope is not None else None,
                                           "idle_minutes": rbac.settings()["idle_minutes"]} if ok else {})})
            if not self.authed():
                return self.need_login()
            if p == "/ws/term":
                return self.ws_term()
            if not self.permit("GET", p):
                return
            try:
                return self.api_get(p)
            except ValueError as e:                  # 입력 · 사용 방법 오류
                return self.send(400, {"error": str(e)})
            except Exception as e:
                return self.send(500, {"error": str(e)})

        def do_POST(self):
            p = self.path.split("?")[0]
            if p.startswith("/grafana/"):
                return self.proxy(GRAFANA)
            if p == "/api/login":
                from . import system
                ip = self.client_ip()
                b = self.body()                      # 잠겨도 본문은 읽는다 — 안 읽고 닫으면 RST 가 응답보다 먼저 가 클라이언트가 못 받음
                user = str(b.get("user") or "admin").strip().lower()[:32]
                wait = app.locked(ip, user)
                if wait:
                    system.audit("POST", p, 429, ip, user, note="로그인 잠김")
                    return self.send(429, {"error": f"여러 번 틀려 잠겼습니다. {wait}초 뒤에 다시 하세요"}, headers={"Retry-After": str(wait)})
                if user == rbac.ADMIN:
                    ok = app.check_pw(b.get("password", ""))
                    if ok:
                        rbac.touch_admin()
                else:
                    ok = bool(rbac.check(user, b.get("password", "")))
                try:
                    system.audit("POST", p, 200 if ok else 403, ip, user, note="로그인" if ok else "로그인 실패")
                except Exception:
                    pass
                if ok:
                    return self.send(200, {"ok": True, "user": user, "role": rbac.role_of(user)}, headers={"Set-Cookie": self.cookie(user)})
                app.failed(ip, user)
                time.sleep(1)
                return self.send(403, {"error": "사용자 또는 암호가 다름"})
            if p == "/api/logout":
                c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
                if "lk" in c:
                    app.revoke(c["lk"].value)
                return self.send(200, {"ok": True}, headers={"Set-Cookie": "lk=; Path=/; Max-Age=0"})
            if not self.authed():
                return self.need_login()
            if not self.permit("POST", p):
                return system_audit_denied(self, "POST", p)
            def go():
                try:
                    b = self.body()
                    self._audit_body = None if "_raw" in b else b
                    return self.api_post(p, b)
                except (ValueError, catalog.CatalogError) as e:
                    return self.send(400, {"error": str(e)})
                except Exception as e:
                    return self.send(500, {"error": str(e)})
            return self.audited("POST", p, go)

        def do_DELETE(self):
            if not self.authed():
                return self.need_login()
            if not self.permit("DELETE", self.path.split("?")[0]):
                return system_audit_denied(self, "DELETE", self.path.split("?")[0])
            return self.audited("DELETE", self.path.split("?")[0], self.do_delete2)

        def do_delete2(self):
            parts = self.path.strip("/").split("/")
            try:
                if parts[:2] == ["api", "fabric"] and len(parts) == 3:
                    return self.fabric_job("down", parts[2])
                if parts[:2] == ["api", "nodes"] and len(parts) == 3:
                    name = parts[2]
                    j = run_job("node.rm", name, lambda j: (j.say(f"{name} 끄고 지우기"),
                                                           nodes.delete(cfg, name), {"ok": True})[-1])
                    return self.send(202, j.view())
                if parts[:2] == ["api", "nodes"] and len(parts) == 5 and parts[3] == "apps":
                    name, a = parts[2], parts[4]
                    ip = self.node_ip(name)
                    j = run_job("app.down", f"{name}/{a}", lambda j: (j.say(f"{a} 내리기 ({ip})"),
                                                                     apps.down(cfg, ip, a, purge=True))[-1])
                    return self.send(202, j.view())
            except ValueError as e:
                return self.send(400, {"error": str(e)})
            return self.send(404, {"error": "없음"})

        # ---- API
        def node_ip(self, name):
            for n in nodes.listing(cfg):
                if n["name"] == name:
                    return n["ip"]
            raise ValueError(f"{name} 없음")

        def api_get(self, p):
            if p.startswith("/api/reports"):
                return self.report_get(p)
            if p == "/api/overview":
                esx = Esxi(cfg)
                try:                    # ESXi 가 안 닿아도 개요의 나머지(패브릭·경보·작업)는 보여 준다
                    ns = nodes.listing(cfg, esx)
                    about, free, err = esx.about(), round(esx.datastore_free() / 2**30), None
                except EsxiError as e:
                    ns, about, free, err = [], "ESXi 연결 안 됨", None, str(e)
                return self.send(200, {
                    "esxi": {"host": cfg.esxi_host, "about": about, "datastore": cfg.datastore,
                             "free_gib": free, "portgroup": cfg.network, "error": err},
                    "pool": {"first": cfg.pool[0], "last": cfg.pool[-1], "size": len(cfg.pool),
                             "used": len({n["ip"] for n in ns} & set(cfg.pool))},
                    "images": cfg.images, "default_image": cfg.default_image, "registry": cfg.registry,
                    "nodes": {"total": len(ns), "on": sum(n["power"] == "poweredOn" for n in ns)},
                    "jobs": sorted((j.view() for j in JOBS.values()), key=lambda x: -x["started"])[:8],
                })
            if p == "/api/nodes":
                return self.send(200, nodes.listing(cfg))
            if p == "/api/catalog":
                return self.send(200, {"roles": list(catalog.roles(cfg).values()),
                                       "apps": [{k: v for k, v in a.items() if k != "dir"}
                                                for a in catalog.apps(cfg).values()]})
            if p == "/api/jobs":
                return self.send(200, sorted((j.view() for j in JOBS.values()), key=lambda x: -x["started"]))
            if p.startswith("/api/fabric"):
                return self.fabric_get(p)
            if p.startswith("/api/system/") or p == "/api/openapi.json":
                return self.system_get(p)
            if p == "/api/orch/catalog":
                from .fabric import orch_catalog
                return self.send(200, orch_catalog.catalog())
            if p == "/api/orch/multisite":
                from .fabric import multisite
                pl = multisite.plan()
                pl["todo"] = [{"fabric": f, "what": w} for f, _, w in multisite.todo(pl)]
                pl["last_verify"] = multisite.last_verify()
                return self.send(200, pl)
            if p == "/api/orch":
                from .fabric import orch, store
                fabs = []
                for n in store.names():
                    try:
                        fabs.append({"name": n, "tenants": [t["name"] for t in store.raw(n).get("tenants") or []]})
                    except Exception:
                        pass
                return self.send(200, {"templates": orch.status(), "fabrics": fabs, "busy": fabric_busy()})
            if p == "/api/monitor/state":
                try:
                    return self.send(200, local_get(COLLECTOR, "/state"))
                except OSError:
                    return self.send(200, {})          # 수집기가 아직 안 뜸
            if p == "/api/monitor/logs":
                import urllib.parse
                q = urllib.parse.urlparse(self.path).query
                try:
                    return self.send(200, local_get(COLLECTOR, "/logs?" + q))
                except OSError:
                    return self.send(200, [])
            if p == "/api/monitor/alerts":
                try:
                    d = local_get(PROMETHEUS, "/api/v1/alerts")
                    return self.send(200, (d.get("data") or {}).get("alerts") or [])
                except (OSError, ValueError):
                    return self.send(503, {"error": "Prometheus 응답 없음"})
            if p in ("/api/monitor/incidents", "/api/monitor/quality"):
                return self.send(200, monitor_view(p.rsplit("/", 1)[1]))
            parts = p.strip("/").split("/")
            if parts[:2] == ["api", "jobs"] and len(parts) == 3 and parts[2] in JOBS:
                return self.send(200, JOBS[parts[2]].view(full=True))
            if parts[:2] == ["api", "nodes"] and len(parts) == 4 and parts[3] == "apps":
                return self.send(200, apps.status(cfg, self.node_ip(parts[2])))
            return self.send(404, {"error": "없음"})

        def api_post(self, p, b):
            if p == "/api/search":
                return self.fabric_search(b)
            if p.startswith("/api/reports"):
                return self.report_post(p, b)
            if p.startswith("/api/fabric"):
                return self.fabric_post(p, b)
            if p.startswith("/api/orch"):
                return self.orch_post(p, b)
            if p.startswith("/api/system/"):
                return self.system_post(p, b)
            if p == "/api/nodes":
                plan = nodes.plan(cfg, b.get("name", ""), b.get("role", ""), ip=b.get("ip") or None,
                                  cpu=b.get("cpu") or None, mem=b.get("mem") or None, disk=b.get("disk") or None,
                                  apps=b.get("apps") or [])

                def work(j):
                    j.say(f"계획: {plan['ip']} · {plan['cpu']} vCPU · {plan['mem']} MB · {plan['disk']} GB")
                    r = nodes.create(cfg, plan, log=j.say)
                    if r.get("ok"):
                        for a in plan["apps"]:
                            j.say(f"앱 {a} 올리는 중")
                            ar = apps.up(cfg, plan["ip"], a)
                            j.say(f"앱 {a}: {'켜짐 ' + ar.get('url', '') if ar['ok'] else '실패 ' + ar['detail']}")
                            if ar.get("password"):
                                j.say(f"앱 {a} 관리자 암호 (처음 한 번만 표시): {ar['password']}")
                    j.say(f"준비 {'끝' if r.get('ok') else '실패'} — {r.get('seconds')} 초")
                    return r

                j = run_job("node.create", plan["name"], work)
                return self.send(202, j.view())
            parts = p.strip("/").split("/")
            if parts[:2] == ["api", "nodes"] and len(parts) == 5 and parts[3] == "apps":
                name, a = parts[2], parts[4]
                ip = self.node_ip(name)
                j = run_job("app.up", f"{name}/{a}",
                            lambda j: app_up(j, ip, a, b.get("secrets")))
                return self.send(202, j.view())
            if parts[:2] == ["api", "nodes"] and len(parts) == 4 and parts[3] in ("on", "off"):
                Esxi(cfg).power(nodes.vm_name(parts[2]), parts[3] == "on")
                return self.send(200, {"ok": True})
            return self.send(404, {"error": "없음"})

    return H


SETUP_STATIC = ("app.css", "prefs.js", "icons.js", "favicon.svg", "fonts/PretendardVariable.woff2")


def make_setup_handler(st):
    """첫 설정 모드: 설정 코드가 맞을 때만 ESXi 확인·적용."""

    class S(BaseHTTPRequestHandler):
        server_version = f"labkit/{__version__}"

        def log_message(self, fmt, *args):
            pass

        def send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            p = self.path.split("?")[0]
            if p in ("/", "/index.html", "/setup"):
                return self.send(200, (STATIC / "setup.html").read_bytes(), "text/html; charset=utf-8")
            if p.startswith("/static/") and p[len("/static/"):] in SETUP_STATIC:   # 첫 설정 화면이 쓰는 공통 모양·글꼴·아이콘만
                name = p[len("/static/"):]
                ctype = {"css": "text/css", "js": "text/javascript", "svg": "image/svg+xml", "woff2": "font/woff2"}[name.rsplit(".", 1)[1]]
                return self.send(200, (STATIC / name).read_bytes(), ctype)
            if p == "/api/session":
                return self.send(200, {"authed": False, "setup": True, "version": __version__})
            if p == "/api/setup/state":
                return self.send(200, st.state())
            return self.send(404, {"error": "첫 설정 중"})

        def do_POST(self):
            p = self.path.split("?")[0]
            n = int(self.headers.get("Content-Length") or 0)
            try:
                b = json.loads(self.rfile.read(n) or b"{}") if n else {}
                if not st.code_ok(b.get("code")):
                    return self.send(403, {"error": "설정 코드가 다름 (VM 콘솔 화면에 있음)"})
                if p == "/api/setup/code":
                    return self.send(200, {"ok": True})
                if p == "/api/setup/probe":
                    return self.send(200, setup.probe(b))
                if p == "/api/setup/apply":
                    st.start(b)
                    return self.send(202, {"ok": True})
            except PermissionError as e:
                return self.send(429, {"error": str(e)})
            except (ValueError, KeyError) as e:
                return self.send(400, {"error": f"입력 확인: {e}"})
            except Exception as e:
                return self.send(500, {"error": str(e)})
            return self.send(404, {"error": "없음"})

    return S


class TLSServer(ThreadingHTTPServer):
    """요청마다 스레드 안에서 TLS 악수를 한다 (느린 클라이언트 하나가 accept 를 막지 않게)."""
    daemon_threads = True

    def __init__(self, addr, handler, ctx):
        self.ctx = ctx
        super().__init__(addr, handler)

    def finish_request(self, request, client_address):
        request.settimeout(15)
        try:
            conn = self.ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return                    # 평문 HTTP·끊긴 악수 → 조용히 닫음
        conn.settimeout(60)            # 멈춘 연결이 스레드를 붙잡지 않게
        try:
            super().finish_request(conn, client_address)
        finally:
            try:
                conn.close()
            except OSError:
                pass


def redirect_handler(https_port):
    """80 번: 모든 요청을 https:// 로 넘긴다."""

    class R(BaseHTTPRequestHandler):
        server_version = f"labkit/{__version__}"

        def log_message(self, fmt, *args):
            pass

        def go(self):
            host = (self.headers.get("Host") or "").strip()
            if host.startswith("["):
                host = host[:host.find("]") + 1]
            else:
                host = host.split(":")[0]
            host = host or socket.gethostname()
            port = "" if https_port == 443 else f":{https_port}"
            self.send_response(308)
            self.send_header("Location", f"https://{host}{port}{self.path}")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = go

    return R


def serve(handler, bind, port, cert=None, key=None, redirect_port=None):
    if cert:
        handler.secure = True
        srv = TLSServer((bind, port), handler, tls.context(cert, key))
        if redirect_port:
            r = ThreadingHTTPServer((bind, redirect_port), redirect_handler(port))
            r.daemon_threads = True
            threading.Thread(target=r.serve_forever, daemon=True).start()
    else:
        srv = ThreadingHTTPServer((bind, port), handler)
    return srv


def main(argv=None):
    ap = argparse.ArgumentParser(prog="labkit-web")
    ap.add_argument("-c", "--config")
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--tls-cert", help="HTTPS 인증서 (PEM). 주면 HTTPS 로 뜬다")
    ap.add_argument("--tls-key", help="HTTPS 개인 키 (PEM)")
    ap.add_argument("--redirect-port", type=int, help="HTTPS 일 때 이 포트(보통 80)는 https 로 넘기기만")
    ap.add_argument("--setup-if-missing", action="store_true",
                    help="설정 파일이 없으면 첫 설정 마법사로 뜬다 (어플라이언스)")
    a = ap.parse_args(argv)
    if bool(a.tls_cert) != bool(a.tls_key):
        raise SystemExit("--tls-cert 와 --tls-key 는 같이 주세요")
    scheme = "https" if a.tls_cert else "http"
    tls_args = (a.tls_cert, a.tls_key, a.redirect_port)
    if a.setup_if_missing and a.config and not Path(a.config).exists():
        srv = serve(make_setup_handler(setup.Setup()), a.bind, a.port, *tls_args)
        print(f"labkit {__version__} 첫 설정: {scheme}://{a.bind}:{a.port}")
        return srv.serve_forever()
    pw = os.environ.get("LABKIT_WEB_PASS")
    if not pw:
        raise SystemExit("LABKIT_WEB_PASS 환경 변수에 포털 암호를 넣으세요")
    cfg = config.load(a.config)
    from . import migrate, system
    from .fabric import pnet
    migrate.run(system.root())
    from .views import pnet_kicked
    pnet.ON_KICK.append(pnet_kicked)
    from . import jobs, system
    jobs.enable_store(system.root() / "jobs")          # 작업 기록이 재시작 · 업그레이드를 넘어감
    srv = serve(make_handler(App(cfg, pw)), a.bind, a.port, *tls_args)
    print(f"labkit 포털 {__version__}: {scheme}://{a.bind}:{a.port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()

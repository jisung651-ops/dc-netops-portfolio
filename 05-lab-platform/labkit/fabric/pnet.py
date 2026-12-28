"""PNETLab API (4.2.x 에서 확인). 웹 계정 하나로 랩·노드·링크·전원을 다룬다.

PNETLab 은 계정마다 '지금 연 랩 세션'이 하나다. 컨트롤러 전용 계정을 쓰는 게 좋다
(사람이 같은 계정으로 웹에서 다른 랩을 열면 그 계정의 세션이 바뀐다).
"""
import http.cookiejar
import json
import ssl
import threading
import urllib.error
import urllib.request


class PnetError(RuntimeError):
    pass


# 세션이 끊겨 다시 로그인할 때 부르는 함수들 (포털이 기록 · 경고용으로 등록). 인자: (url, user)
ON_KICK = []


class Pnet:
    def __init__(self, url, user, password, timeout=60):
        self.url, self.user, self.password, self.timeout = url.rstrip("/"), user, password, timeout
        self.path = None                         # 열어 둔 랩 (세션이 끊기면 다시 합류)
        self._lock = threading.Lock()            # 다시 로그인은 한 스레드만
        self._gen = 0                            # 다시 로그인할 때마다 +1
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE          # PNET 기본 인증서는 자체 서명
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx),
                                              urllib.request.HTTPCookieProcessor(self.jar))

    # ---- 저수준
    def _req(self, method, path, body=None, _retry=True):
        gen = self._gen
        try:
            return self._req1(method, path, body)
        except PnetError as e:
            # PNET 은 같은 계정이 다른 곳에서 로그인하면 이 세션을 끊는다 (포털에서 이미지 표를 여는 것만으로도).
            # 오래 콘솔만 쓰면(vEOS 첫 부팅 16분) 웹 세션도 만료된다.
            # 한 번 다시 로그인하고, 열어 둔 랩이 있으면 다시 합류한 뒤 같은 요청을 보낸다 (12/26).
            # 여러 스레드(호스트 확인 등)가 함께 끊겨도 로그인은 한 번만: 둘이 로그인하면 뒤의 것이 앞의 것을 끊는다
            if not (_retry and "90001" in str(e) and not path.startswith("/store/public/auth")):
                raise
            with self._lock:
                if self._gen == gen:             # 다른 스레드가 아직 안 했으면
                    self.login()
                    if self.path:
                        self._req1("POST", "/api/labs/session/factory/create", {"path": self.path})
                    self._gen += 1
                    for fn in ON_KICK:
                        try:
                            fn(self.url, self.user)
                        except Exception:
                            pass
            return self._req(method, path, body, _retry=False)

    def _req1(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.url + path, data=data, method=method,
                                   headers={"Content-Type": "application/json", "Accept": "application/json"})
        try:
            with self.op.open(r, timeout=self.timeout) as resp:
                raw = resp.read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")
        except (urllib.error.URLError, OSError) as e:
            raise PnetError(f"PNET 에 닿지 않음 ({self.url}): {e}")
        try:
            out = json.loads(raw)
        except ValueError:
            raise PnetError(f"PNET 응답이 JSON 이 아님 ({method} {path}): {raw[:200]}")
        if out.get("status") == "fail" or out.get("result") is False or str(out.get("code", "200"))[0] in "45":
            raise PnetError(f"{method} {path}: {out.get('message') or out}")
        return out

    def login(self):
        try:
            self._req("POST", "/store/public/auth/login/login",
                      {"username": self.user, "password": self.password, "html": "0", "captcha": ""})
        except PnetError as e:
            raise PnetError(f"PNET 로그인 실패 — 주소·계정·암호를 확인하세요 ({e})") from None
        me = self._req1("GET", "/api/auth").get("data") or {}
        if me.get("username") != self.user:
            raise PnetError("PNET 로그인 실패")
        return me

    def me(self):
        return self._req("GET", "/api/auth").get("data") or {}

    # ---- 이미지·랩
    def images(self, template):
        try:
            d = self._req("GET", f"/api/list/templates/{template}")
        except PnetError:
            return []
        img = ((d.get("data") or {}).get("options") or {}).get("image") or {}
        return sorted((img.get("options") or {}).keys())

    def all_images(self, templates):
        return {t: self.images(t) for t in templates}

    def labs(self, folder="/"):
        d = self._req("GET", "/api/folders" if folder == "/" else f"/api/folders{folder}")
        return [l["path"] for l in (d.get("data") or {}).get("labs") or []]

    def lab_create(self, name, description=""):
        self._req("POST", "/api/labs", {"path": "/", "name": name, "author": "labkit",
                                         "description": description, "version": "1"})
        return f"/{name}.unl"

    def lab_delete(self, path):
        self._req("DELETE", "/api/labs", {"path": path})

    # ---- 세션 (이 계정이 연 랩)
    def open(self, path):
        """랩을 이 계정의 세션으로 연다 (이미 있으면 합류)"""
        self._req("POST", "/api/labs/session/factory/create", {"path": path})
        self.path = path
        sid = self.me().get("lab")
        if not sid:
            raise PnetError("세션이 열리지 않음")
        return sid

    def close(self, destroy=False):
        """destroy=True 면 노드를 모두 끄고 지운 뒤 세션 삭제"""
        sid = self.me().get("lab")
        if not sid:
            return
        if destroy:
            t, self.timeout = self.timeout, max(self.timeout, 600)   # 노드를 모두 끄고 지우느라 수 분 걸림
            try:
                self._req("POST", "/api/labs/session/factory/destroy", {"lab_session": sid})
            finally:
                self.timeout = t
        else:
            self._req("POST", "/api/labs/session/factory/leave", {})

    def nodes(self):
        d = self._req("GET", "/api/labs/session/nodes").get("data") or {}
        return {int(k): v for k, v in d.items()} if isinstance(d, dict) else {}

    def node_by_name(self, name):
        return next((n for n in self.nodes().values() if n.get("name") == name), None)

    def template_defaults(self, template):
        """웹 화면처럼 템플릿 기본값(qemu 버전·옵션·NIC·CPU 제한…)을 깐다.
        안 깔면 PNET 이 옛 qemu(2.4)·CPU 제한으로 띄워 NX-OSv·vEOS 부팅이 한없이 느려진다"""
        d = self._req("GET", f"/api/list/templates/{template}")
        opts = (d.get("data") or {}).get("options") or {}
        return {k: v.get("value") for k, v in opts.items() if isinstance(v, dict) and "value" in v}

    def node_add(self, **p):
        """노드 추가 → 새 노드 id. p 는 PNET 노드 인자 (template, type, image, name, cpu, ram, ethernet…)"""
        base = self.template_defaults(p["template"])
        p = {**base, "console": "telnet", "config": 0, "delay": 0, "left": 0, "top": 0, **p}
        self._req("POST", "/api/labs/session/nodes/add", p)
        n = self.node_by_name(p["name"])
        if not n:
            raise PnetError(f"노드 {p['name']} 가 만들어지지 않음")
        return int(n["id"])

    def link(self, name, a_id, a_if, b_id, b_if):
        self._req("POST", "/api/labs/session/networks/p2p",
                  {"name": name, "src_id": a_id, "src_if": a_if, "dest_id": b_id, "dest_if": b_if})

    def networks(self):
        d = self._req("GET", "/api/labs/session/networks").get("data") or {}
        return {int(k): v for k, v in d.items()} if isinstance(d, dict) else {}

    def cloud(self, name, kind="pnet0", left=40, top=40):
        """클라우드 네트워크(pnet0 = PNET 관리 NIC 브리지) → 네트워크 id. 이름이 같은 것이 있으면 그대로"""
        def find():
            return next((i for i, n in self.networks().items() if n.get("name") == name), None)
        nid = find()
        if nid is None:
            self._req("POST", "/api/labs/session/networks/add",
                      {"name": name, "type": kind, "left": left, "top": top, "visibility": 1, "postfix": 0})
            nid = find()
        if nid is None:
            raise PnetError(f"네트워크 {name} 가 만들어지지 않음")
        return nid

    def attach(self, node_id, iface, network_id):
        """노드 인터페이스(번호)를 네트워크에 붙임 (노드가 꺼져 있을 때)"""
        self._req("POST", "/api/labs/session/interfaces/edit",
                  {"node_id": node_id, "data": {str(iface): network_id}})

    def start(self, node_id):
        self._req("POST", "/api/labs/session/nodes/start", {"id": node_id})

    def stop(self, node_id):
        self._req("POST", "/api/labs/session/nodes/stop", {"id": node_id})

    def console(self, node):
        """노드 → (호스트, 텔넷 포트). 포트는 켠 뒤에만 정해진다"""
        port = int(node.get("port") or 0)
        if not port:
            raise PnetError(f"{node.get('name')} 콘솔 포트가 없음 (꺼져 있음?)")
        host = self.url.split("://", 1)[-1].split("/")[0].split(":")[0]
        return host, port

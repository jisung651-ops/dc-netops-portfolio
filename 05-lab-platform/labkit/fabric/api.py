"""관리망으로 장비 API 에 붙는 클라이언트: NX-API(JSON-RPC) · Arista eAPI.

콘솔 드라이버(term.Driver)와 같은 메서드(show · show_json · configure · save · running)를 갖는다.
그래서 검증(verify) · 테넌트 정책 · 백업 코드는 콘솔이든 API 든 같은 식으로 부른다.
장비 인증서는 첫 부팅 때 스스로 만든 것이라 검증하지 않는다 (관리망 안에서만 씀).
"""
import base64
import json
import re
import ssl
import time
import urllib.error
import urllib.request

from .term import ConfigError, ConsoleError


class ApiError(ConsoleError):
    pass


def _ctx():
    c = ssl.create_default_context()
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE
    return c


class _Api:
    PATH = ""
    CTYPE = "application/json"

    def __init__(self, ip, user, password, name="", timeout=60, log=None):
        self.ip, self.name, self.timeout = ip, name or ip, timeout
        self.log = log or (lambda m: None)
        tok = base64.b64encode(f"{user}:{password}".encode()).decode()
        self.headers = {"Content-Type": self.CTYPE, "Authorization": f"Basic {tok}"}
        self.ctx = _ctx()

    def _post(self, body, timeout=None):
        req = urllib.request.Request(f"https://{self.ip}{self.PATH}", data=json.dumps(body).encode(),
                                     headers=self.headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout, context=self.ctx) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return json.loads(raw)         # NX-API 는 명령 오류도 500 + JSON 으로 준다
            except ValueError:
                raise ApiError(f"{self.name}: HTTP {e.code} {raw[:200]!r}") from None
        except (urllib.error.URLError, OSError) as e:
            raise ApiError(f"{self.name}: API 접속 실패 ({self.ip}): {getattr(e, 'reason', e)}") from None

    # 콘솔 드라이버와 맞추는 자리
    def ready(self, *a, **k):
        return self

    def close(self):
        pass

    def reachable(self, tries=2):
        # vEOS eAPI 가 가끔 첫 호출에 15초 넘게 멈춤 (관제 수집기가 막 다시 떠 장비를 한꺼번에 물을 때, 12/26) → 한 번 더
        for i in range(tries):
            try:
                self.show("show version", timeout=20)
                return True
            except ConsoleError:
                if i + 1 < tries:
                    time.sleep(2)
        return False

    @staticmethod
    def _clean(lines):
        return [l.strip() for l in lines if l.strip() and not l.strip().startswith("!")]


class NxApi(_Api):
    """NX-API JSON-RPC: 명령마다 한 항목, 한 요청 안에서는 설정 모드 위치가 이어진다."""
    PATH = "/ins"
    CTYPE = "application/json-rpc"

    BUSY_TRIES = 6

    def _rpc(self, cmds, method="cli", timeout=None):
        body = [{"jsonrpc": "2.0", "method": method, "params": {"cmd": c, "version": 1}, "id": i + 1}
                for i, c in enumerate(cmds)]
        for n in range(self.BUSY_TRIES):
            r = self._post(body, timeout)
            r = r if isinstance(r, list) else [r]
            # NX-API 는 요청을 몇 개만 동시에 받는다. 넘치면 'Server is busy' — 잠깐 쉬고 다시 (수집기 · 작업이 겹칠 때)
            if not any("busy" in json.dumps((it or {}).get("error") or "").lower() for it in r) or n == self.BUSY_TRIES - 1:
                break
            time.sleep(1.5 * (n + 1))
        for item, c in zip(r, cmds):
            err = (item or {}).get("error")
            if err:
                data = err.get("data") or {}
                msg = data.get("msg") if isinstance(data, dict) else data
                raise ConfigError(f"{self.name}: '{c}' 거부: {str(msg or err.get('message')).strip()[:300]}")
        return [(item or {}).get("result") for item in r]

    def show(self, line, timeout=120):
        res = self._rpc([line], "cli_ascii", timeout)[0] or {}
        return res.get("msg", "")

    def show_json(self, line, timeout=120):
        res = self._rpc([line], "cli", timeout)[0] or {}
        return res.get("body") or {}

    SLOW = re.compile(r"^feature \S+$")      # 켜는 데 몇 분 걸리는 기능 (grpc·openconfig)

    def configure(self, lines, timeout=120):
        """기능 켜기 줄은 하나씩 보낸다. NX-API 는 2~3분 넘는 명령을 'took too long' 으로 끊지만
        장비는 뒤에서 계속 켠다 — 그때는 running-config 에 줄이 보일 때까지 기다린다."""
        ls, batch = self._clean(lines), []
        for l in ls:
            if self.SLOW.match(l):
                if batch:
                    self._batch(batch, timeout)
                    batch = []
                self._feature(l, timeout)
            else:
                batch.append(l)
        if batch:
            self._batch(batch, timeout)

    SLOW_TRIES = 3

    def _batch(self, batch, timeout):
        """막 부팅한 NX-OSv 는 설정 한 묶음에 2분 넘게 걸리다 응답 없이 끊기기도 한다 (12/27, TCAM 재부팅 직후 leaf).
        설정 줄은 다시 보내도 결과가 같으니, 장비가 다시 답할 때까지 기다렸다가 같은 묶음을 다시 보낸다."""
        for n in range(self.SLOW_TRIES):
            try:
                return self._rpc(batch, "cli", timeout)
            except ConfigError:
                raise
            except ApiError as e:
                if "timed out" not in str(e) or n == self.SLOW_TRIES - 1:
                    raise
                self.log(f"{self.name}: 설정 응답이 늦음 — 장비가 답할 때까지 기다렸다 다시 보냄 ({n + 1}/{self.SLOW_TRIES - 1})")
                self._wait_answer(timeout)
                timeout = max(timeout, 300)

    def _wait_answer(self, timeout):
        end = time.time() + max(timeout, 300)
        while time.time() < end:
            time.sleep(15)
            try:
                self.show("show clock", 30)
                return
            except ConsoleError:
                pass

    def _feature(self, line, timeout):
        try:
            self._rpc([line], "cli", timeout)
            return
        except ConfigError as e:
            if "too long" not in str(e):
                raise
        except ApiError as e:            # 응답 없이 끊겨도 장비는 뒤에서 켜는 중일 수 있음
            if "timed out" not in str(e):
                raise
        self.log(f"{self.name}: '{line}' 가 오래 걸림 — 장비가 끝낼 때까지 기다림")
        end = time.time() + max(timeout, 300)
        while time.time() < end:
            time.sleep(15)
            try:
                if line in (x.strip() for x in self.show("show running-config | include feature", 60).splitlines()):
                    return
            except ConsoleError:
                pass
        raise ConfigError(f"{self.name}: '{line}' 이(가) {int(max(timeout, 300))}초 안에 켜지지 않음")

    def save(self, wait=600):
        """막 부팅한 장비는 API 가 붙어도 한동안 'system not ready' 로 저장을 거부한다 (콘솔 쪽과 같게 될 때까지 다시)"""
        end = time.time() + wait
        while True:
            try:
                self._rpc(["copy running-config startup-config"], "cli", 300)
                return
            except ConfigError as e:
                if "not ready" not in str(e) or time.time() > end:
                    raise
                self.log(f"{self.name}: 저장 대기 — 장비가 아직 준비 중 (30초 뒤 다시)")
                time.sleep(30)

    def running(self):
        return self.show("show running-config", 120)


class Eapi(_Api):
    """Arista eAPI runCmds: 한 요청 안에서 enable → configure → 줄들 → end."""
    PATH = "/command-api"

    def _run(self, cmds, fmt="json", timeout=None):
        r = self._post({"jsonrpc": "2.0", "method": "runCmds", "id": "labkit",
                        "params": {"version": 1, "cmds": cmds, "format": fmt}}, timeout)
        err = (r or {}).get("error")
        if err:
            detail = ""
            for d in err.get("data") or []:
                if isinstance(d, dict) and d.get("errors"):
                    detail = "; ".join(d["errors"])
            raise ConfigError(f"{self.name}: {err.get('message', '')[:200]} {detail[:200]}".strip())
        return r.get("result") or []

    def show(self, line, timeout=120):
        return (self._run(["enable", line], "text", timeout)[1] or {}).get("output", "")

    def show_json(self, line, timeout=120):
        return self._run(["enable", line], "json", timeout)[1] or {}

    def configure(self, lines, timeout=120):
        ls = self._clean(lines)
        if ls:
            self._run(["enable", "configure", *ls, "end"], "json", timeout)

    def save(self):
        self._run(["enable", "write memory"], "json", 120)

    def running(self):
        return self.show("show running-config", 120)


CLIENTS = {"nxos": NxApi, "eos": Eapi}


def client(fab, dev, log=None):
    if not dev.mgmt_ip:
        raise ApiError(f"{dev.name}: 관리 주소가 없음 (패브릭에 mgmt 절이 없으면 콘솔만 씀)")
    return CLIENTS[dev.platform.name](dev.mgmt_ip, fab.admin_user, fab.admin_password, name=dev.name, log=log)

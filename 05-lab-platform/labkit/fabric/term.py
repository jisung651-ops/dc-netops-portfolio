"""PNET 콘솔(텔넷)과 장비별 드라이버.

콘솔만 쓰므로 장비 관리망이 없어도 된다 (컨트롤러 → PNET 호스트의 콘솔 포트만 닿으면 됨).
telnetlib 은 파이썬 3.13 에서 빠져서 작은 텔넷을 직접 둔다.

드라이버 공통 동작
  ready(first_boot)  첫 부팅 질문·로그인을 넘겨 enable 프롬프트까지
  configure(lines)   설정 모드에서 한 줄씩, 줄마다 프롬프트를 기다리고 오류 줄을 모아 실패
  show(cmd)          출력 텍스트 (프롬프트·에코 제외)
  save()
"""
import json
import os
import re
import select
import socket
import time

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
ECHO, SGA = 1, 3


class ConsoleError(RuntimeError):
    pass


class ConfigError(ConsoleError):
    """장비가 설정 줄을 거부함 (템플릿·이미지 차이). 다시 켜도 같으니 재시도하지 않는다."""


class Telnet:
    def __init__(self, host, port, timeout=10):
        self.sock = socket.create_connection((host, port), timeout)
        self.sock.setblocking(False)
        self._sb = False

    def _filter(self, data):
        out, i = bytearray(), 0
        while i < len(data):
            b = data[i]
            if self._sb:                                   # 하위 협상은 SE 까지 버림
                if b == IAC and i + 1 < len(data) and data[i + 1] == SE:
                    self._sb = False
                    i += 1
            elif b == IAC and i + 1 < len(data):
                cmd = data[i + 1]
                if cmd in (DO, DONT, WILL, WONT) and i + 2 < len(data):
                    opt = data[i + 2]
                    if cmd == DO:
                        self._raw(bytes([IAC, WILL if opt == SGA else WONT, opt]))
                    elif cmd == WILL:
                        self._raw(bytes([IAC, DO if opt in (ECHO, SGA) else DONT, opt]))
                    i += 2
                elif cmd == SB:
                    self._sb = True
                    i += 1
                elif cmd == IAC:
                    out.append(IAC)
                    i += 1
                else:
                    i += 1
            else:
                out.append(b)
            i += 1
        return bytes(out)

    def _raw(self, b):
        self.sock.sendall(b)

    def read(self, wait=0.3):
        r, _, _ = select.select([self.sock], [], [], wait)
        if not r:
            return ""
        try:
            data = self.sock.recv(65536)
        except BlockingIOError:
            return ""
        if not data:
            raise ConsoleError("콘솔 연결이 끊김")
        return self._filter(data).decode(errors="replace")

    def write(self, s):
        self._raw(s.encode().replace(bytes([IAC]), bytes([IAC, IAC])))

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


ERROR_RE = re.compile(r"^% ?(Invalid|Incomplete|Ambiguous|Unavailable|Unrecognized|Error)|^ERROR:|^% Permission|: command not found$",
                      re.M)


class Driver:
    PROMPT = re.compile(r"(?:^|\n)\r?([A-Za-z0-9._-]+)(\(config[^)\n]*\))?# ?$")

    def __init__(self, host, port, user, password, log=print, name=""):
        self.t = Telnet(host, port)
        self.user, self.password, self.log, self.name = user, password, log, name
        self.buf = ""
        trace = os.environ.get("LABKIT_FABRIC_TRACE")     # 콘솔 기록 폴더 (원인 추적용)
        self.trace = open(os.path.join(trace, f"{name}.log"), "a", encoding="utf-8") if trace and name else None

    # ---- 읽기
    def _pump(self, wait=0.3):
        d = self.t.read(wait)
        if d and self.trace:
            self.trace.write(d.replace(self.password, "********") if self.password else d)
            self.trace.flush()
        if d:
            self.buf += d.replace("\r\n", "\n").replace("\r", "\n").replace("\x08", "")   # loader 는 프롬프트 뒤에 백스페이스를 찍음
            self.buf = self.buf[-200000:]
        return d

    def tail(self):
        s = self.buf.rstrip("\n")
        return s.splitlines()[-1].strip() if s.strip() else ""

    def expect(self, patterns, timeout):
        """패턴 중 하나가 버퍼 끝에 나올 때까지. (번호, 앞쪽 텍스트)"""
        pats = [re.compile(p) if isinstance(p, str) else p for p in patterns]
        end = time.time() + timeout
        while time.time() < end:
            self._pump()
            for i, p in enumerate(pats):
                m = p.search(self.buf)
                if m:
                    before = self.buf[:m.start()]
                    self.buf = self.buf[m.end():]
                    return i, before
        raise ConsoleError(f"{self.name}: 기다리던 출력이 {timeout}초 안에 안 나옴 (마지막: {self.tail()[-80:]!r})")

    def drain(self, quiet=1.0, limit=10):
        end, last = time.time() + limit, time.time()
        while time.time() < end and time.time() - last < quiet:
            if self._pump(0.2):
                last = time.time()
        out, self.buf = self.buf, ""
        return out

    def send(self, line):
        if self.trace:
            self.trace.write(f"\n<<< {'********' if line and line == self.password else line!r}\n")
        self.t.write(line + "\r")

    # ---- 명령
    def cmd(self, line, timeout=120):
        """명령 하나 → 출력 (에코·프롬프트 제외)"""
        self.drain(0.3, 3)
        self.send(line)
        end = time.time() + timeout
        while True:
            try:
                _, out = self.expect([self.PROMPT], min(20, max(1, end - time.time())))
                break
            except ConsoleError:
                if time.time() >= end:
                    raise
                self.send("")                      # 시스템 로그가 프롬프트를 덮었을 때 다시 부름
        lines = out.split("\n")
        if lines and line.strip()[:20] in lines[0]:
            lines = lines[1:]
        return "\n".join(lines).strip("\n")

    def show(self, line, timeout=120):
        return self.cmd(line, timeout)

    def running(self):
        """API 가 안 뜬 장비를 콘솔로 점검 · 백업할 때 (API 드라이버와 같은 이름)"""
        self.cmd("terminal length 0")
        return self.show("show running-config", 300)

    def show_json(self, line, timeout=120):
        out = self.show(line + self.JSON, timeout)
        a, b = out.find("{"), out.rfind("}")
        if a < 0 or b < a:
            raise ConsoleError(f"{self.name}: JSON 이 아님: {line} → {out[:120]!r}")
        return json.loads(out[a:b + 1])

    def configure(self, lines, timeout=120):
        errs = []
        self.cmd(self.CONF_T, timeout)
        for i, l in enumerate(lines, 1):
            out = self.cmd(l, timeout)
            if ERROR_RE.search(out):
                errs.append(f"{i}: {l.strip()}  →  {out.strip().splitlines()[-1][:160]}")
        self.cmd("end", timeout)
        if errs:
            raise ConfigError(f"{self.name}: 설정 오류 {len(errs)}줄\n  " + "\n  ".join(errs[:10]))
        return len(lines)

    def close(self):
        self.t.close()
        if self.trace:
            self.trace.close()


class NxosDriver(Driver):
    """NX-OSv 9000. 첫 부팅: POAP 중단 → 강한 암호 검사 끔 → admin 암호 → 기본 설정 대화 건너뜀.
    질문 중 빈 엔터는 기본값(POAP 계속, 강한 암호 [y])으로 들어가므로 보내지 않는다 (lab3 에서 겪음)."""
    CONF_T = "configure terminal"
    JSON = " | json-pretty"

    QUESTIONS = (   # (이름, 찾을 패턴, 답) — 첫 부팅 대화 순서대로
        ("poap", r"Abort (Power On )?Auto Provisioning", "yes"),
        # 시스템이 늦게 올라오면(부하) POAP 앞에서 이 질문을 몇 초마다 다시 찍는다. yes = POAP 건너뛰고 관리자 설정으로 (12/26)
        ("skip", r"System is not fully online\. Skip POAP\?", "yes"),
        ("secure", r"secure password standard", "no"),
        ("basic", r"basic configuration dialog", "no"),
    )

    def ready(self, timeout=2700, first_boot=True, wake=None):   # 부하 많은 PNET 에서 4대 동시 첫 부팅 25분 넘음 (12/26)
        """질문마다 한 번만 답한다. POAP 를 끊은 뒤에도 같은 문구가 시스템 로그로 다시 찍히는데,
        거기에 또 'yes' 를 보내면 다음 질문(강한 암호 검사 [y])에 들어가 암호가 거부된다 (12/26 겪음).
        같은 질문이 마지막 줄에 다시 떠 있고 90초가 지났을 때만 다시 답한다."""
        end, quiet, tried_pw = time.time() + timeout, time.time(), 0
        wake = wake or (120 if first_boot else 2)
        answered, done, loaders = {}, set(), 0
        while time.time() < end:
            if self._pump(1.0):
                quiet = time.time()
            t, recent = self.tail(), self.buf[-3000:]
            if re.search(r"bash-[\d.]+#\s*$", t):      # 앞에 진행 점(..)이 붙어 찍힘
                # 부하 때 'System is coming up' 이 끝나지 않으면 리눅스 셸로 떨어진다 (12/26 leaf-2). NX-OS 가 아님
                raise ConsoleError(f"{self.name}: 부팅이 리눅스 셸(bash)로 떨어짐")
            if re.search(r"^loader >\s*$", t):
                # 부트 변수를 저장하기 전에 리셋되면(동시 첫 부팅 부하) loader 로 떨어진다 (12/26 spine-2)
                loaders += 1
                if loaders > 2:
                    raise ConsoleError(f"{self.name}: loader 에서 부팅을 못 함")
                self.loader_boot()
                answered, done = {}, set()            # 첫 부팅을 처음부터 다시
                end = max(end, time.time() + timeout)
                quiet = time.time()
                continue
            if "Disabling POAP" in recent or "System Admin Account Setup" in recent:
                done.update(("poap", "skip"))
            hit = None
            for key, pat, ans in self.QUESTIONS:
                if key in done or not re.search(pat, recent):
                    continue
                # 시스템 로그 줄(%POAP-…)은 질문이 아니다: POAP 를 끊은 뒤 같은 문장을 로그로 다시 찍고
                # 롤백(5~15분) 동안 조용해서 그 줄이 마지막 줄로 오래 남는다 (12/26 콘솔 기록으로 확인)
                again = (re.search(pat, t) and "%" not in t and t.rstrip().endswith(":")
                         and time.time() - answered.get(key, 0) > 90)
                if key not in answered or again:
                    hit = (key, ans)
                    break
            if hit:
                key, ans = hit
                if key == "poap":
                    self.log(f"{self.name}: POAP 중단")
                answered[key] = time.time()
                self.buf = ""
                self.send(ans)
                continue
            if re.search(r"(Enter|Confirm) the password for", t):
                self.buf = ""
                self.send(self.password)
                tried_pw += 1
            elif re.search(r"login:\s*$", t):
                self.buf = ""
                self.send(self.user)
            elif re.search(r"Password:\s*$", t):
                self.buf = ""
                self.send(self.password)
                tried_pw += 1
            elif re.search(r"\(config[^)]*\)#\s*$", t):
                self.buf = ""
                self.send("end")
            elif re.search(r"^[A-Za-z][A-Za-z0-9._-]*#\s*$", t):
                break
            elif tried_pw > 4 and re.search(r"Login incorrect|Wrong Password|Length should be|[Ww]eak", self.buf[-600:]):
                raise ConsoleError(f"{self.name}: 암호가 거부됨: {' '.join(self.buf[-300:].split())[-160:]}")
            elif time.time() - quiet > wake:           # 조용한 콘솔(이미 부팅 끝)만 엔터로 깨움
                self.send("")
                quiet = time.time()
        else:
            raise ConsoleError(f"{self.name}: {timeout}초 안에 프롬프트가 안 나옴 (마지막: {self.tail()[-80:]!r})")
        self.buf = ""
        self.cmd("terminal length 0")
        self.cmd("terminal width 511")
        return True

    def loader_boot(self):
        """loader 프롬프트에서 bootflash 의 nxos 이미지를 찾아 부팅한다."""
        self.buf = ""
        self.send("dir")
        _, out = self.expect([r"loader >\s*$"], 60)
        imgs = re.findall(r"\b(nxos\S*\.bin)\b", out)
        if not imgs:
            raise ConsoleError(f"{self.name}: loader 에서 nxos 이미지를 못 찾음: {' '.join(out.split())[-160:]!r}")
        self.log(f"{self.name}: loader 로 떨어짐 → boot {imgs[0]}")
        self.buf = ""
        self.send(f"boot {imgs[0]}")

    def arp_tcam_set(self):
        """arp-ether TCAM 이 설정돼 있는가. 이 표시는 재부팅 전에도 설정값을 보여 주므로,
        Day-0 를 넣기 전에 읽어서 0 이면 넣은 뒤 재부팅해야 한다 (12/26 확인)"""
        m = re.search(r"\[arp-ether\]\s+size\s*=\s*(\d+)", self.show("show hardware access-list tcam region"))
        return bool(m and int(m.group(1)) > 0)

    def reload(self):
        """저장된 설정으로 재부팅. 다음 ready() 로 다시 붙는다."""
        self.drain(0.3, 3)
        self.send("reload")
        i, _ = self.expect([r"\(y/n\)\?\s*\[n\]\s*$", r"[Ss]ave.*\(y/n\)"], 60)
        self.send("y" if i == 0 else "n")
        if i == 1:
            self.expect([r"\(y/n\)\?\s*\[n\]\s*$"], 60)
            self.send("y")
        self.buf = ""

    def wait_modules(self, timeout=900):
        """재부팅 뒤 프롬프트가 떠도 라인카드(모듈 1)가 아직 안 붙어 있으면 Ethernet 설정이 '% Invalid command'
        로 거부되고 NX-API 도 안 뜬다 (12/26 leaf-1, 수 분). 모듈이 ok 가 되고 Eth1/1 이 보일 때까지 기다린다."""
        end = time.time() + timeout
        while True:
            mod = self.show("show module")
            if re.search(r"^\s*1\s+\d+\s+.*\b(ok|active)\s*$", mod, re.M) and "Eth1/1" in self.show("show interface brief"):
                return
            if time.time() > end:
                raise ConsoleError(f"{self.name}: {timeout}초 안에 라인카드가 안 붙음")
            time.sleep(20)

    def boot_line(self):
        v = self.show("show version")
        m = re.search(r"bootflash:/*(\S+\.bin)", v)
        return [f"boot nxos bootflash:{m.group(1)}"] if m else []

    def save(self, wait=600):
        """첫 부팅 직후에는 로그인이 돼도 'system not ready' 로 저장을 거부한다 (부하 때 수 분). 될 때까지 다시."""
        end = time.time() + wait
        while True:
            out = self.cmd("copy running-config startup-config", 300)
            if "100%" in out or "Copy complete" in out:
                return
            if "not ready" not in out or time.time() > end:
                raise ConsoleError(f"{self.name}: 저장 실패: {out[-120:]}")
            time.sleep(30)


class EosDriver(Driver):
    """vEOS. 첫 부팅은 ZTP 가 돈다: admin(암호 없음) 로그인 → 설정·저장하면 다음 부팅부터 ZTP 안 함.
    4.30 미만은 multi-agent 모델을 넣고 재부팅해야 EVPN 이 된다."""
    CONF_T = "configure terminal"
    JSON = " | json"

    def ready(self, timeout=900, first_boot=True):
        end, quiet, tried_pw = time.time() + timeout, time.time(), 0
        wake = 30 if first_boot else 2
        while time.time() < end:
            if self._pump(1.0):
                quiet = time.time()
            t = self.tail()
            if re.search(r"login:\s*$", t):
                self.buf = ""
                self.send(self.user)
            elif re.search(r"Password:\s*$", t):
                self.buf = ""
                self.send(self.password)
                tried_pw += 1
            elif re.search(r"\(config[^)]*\)#\s*$", t):
                self.buf = ""
                self.send("end")
            elif re.search(r"^[A-Za-z][A-Za-z0-9._-]*#\s*$", t):
                break
            elif re.search(r"^[A-Za-z0-9._-]+>\s*$", t):
                self.buf = ""
                self.send("enable")
            elif tried_pw > 3 and "Login incorrect" in self.buf[-300:]:
                raise ConsoleError(f"{self.name}: 암호가 거부됨")
            elif time.time() - quiet > wake:
                self.send("")
                quiet = time.time()
        else:
            raise ConsoleError(f"{self.name}: {timeout}초 안에 프롬프트가 안 나옴 (마지막: {self.tail()[-80:]!r})")
        self.buf = ""
        self.cmd("terminal length 0")
        self.cmd("terminal width 32767")
        return True

    def ztp_active(self):
        return bool(re.search(r"ZeroTouch Mode\s*:?\s*Active|Mode:\s*Active", self.show("show zerotouch"), re.I))

    def ztp_cancel(self):
        """ZTP 를 끄면 장비가 스스로 재부팅한다"""
        self.drain(0.3, 3)
        self.send("zerotouch cancel")
        time.sleep(5)
        self.drain(1, 10)

    def operating_model(self):
        m = re.search(r"Operating routing protocol model:\s*(\S+)", self.show("show ip route summary"))
        return m.group(1) if m else ""

    def save(self):
        out = self.cmd("write memory", 120)
        if ERROR_RE.search(out):
            raise ConsoleError(f"{self.name}: 저장 실패: {out[-120:]}")

    def reload(self):
        self.drain(0.3, 3)
        self.send("reload now")
        time.sleep(3)
        self.drain(1, 5)


class VpcsDriver(Driver):
    PROMPT = re.compile(r"(?:^|\n)([A-Za-z0-9._-]+)> ?$")

    def ready(self, timeout=60, first_boot=False):
        end = time.time() + timeout
        while time.time() < end:
            self.send("")
            try:
                self.expect([self.PROMPT], 5)
                return True
            except ConsoleError:
                pass
        raise ConsoleError(f"{self.name}: VPCS 프롬프트가 안 나옴")

    def set_ip(self, ip, gw):
        return self.cmd(f"ip {ip} {gw}", 30)

    def ping(self, ip, count=3):
        out = self.cmd(f"ping {ip} -c {count}", 60)
        ok = len(re.findall(r"bytes from", out))
        return ok, out


DRIVERS = {"nxos": NxosDriver, "eos": EosDriver, "vpcs": VpcsDriver}

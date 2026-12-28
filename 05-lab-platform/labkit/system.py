"""컨트롤러 플랫폼 기능 (Nexus Dashboard 의 Admin 쪽): 감사 기록 · API 토큰 · 알림 · 백업/복원 · 시스템 상태 · 자체 업그레이드.

  audit()/audit_list()     포털·API 로 바꾼 모든 요청 (시각 · 주소 · 방법 · 경로 · 결과 · 토큰 이름)
  token_*                  Ansible · 스크립트용 Bearer 토큰 (해시만 저장, 원문은 만들 때 한 번)
  notify_*                 경보(Prometheus) · 작업 실패를 웹훅(Slack 호환 JSON) · 메일로
  backup_make/restore      설정 · 의도 · 이력 · 비밀을 tar.gz 하나로, 늘 암호로 잠금 (AES-256 + HMAC, 이미지 저장소 · 관제 데이터 제외)
  portal_pass_*            포털 암호 바꾸기 (처음 암호는 secret.env, 바꾼 암호는 PBKDF2 해시로 platform/portal.pass)
  release_*                업그레이드 묶음: 파일마다 sha256 을 적은 release.json 에 ssh-keygen -Y 서명. 신뢰 키(/etc/labkit/release-keys)로만 설치
  status()                 CPU · 메모리 · 디스크 · 서비스 · 컨테이너 · 인증서 만료 · ESXi/PNET 연결
  upgrade_*                포털에서 올린 꾸러미를 검사 → root 유닛(labkit-upgrade.path)이 설치 → 포털이 안 뜨면 자동 되돌림

포털은 labkit 계정(root 아님)으로 돈다. /opt/labkit/lib 를 바꾸는 일만 root 유닛이 하고, 둘은 파일로만 주고받는다
(upgrade/request.json → upgrade/status.json). root 쪽은 꾸러미 안 경로를 다시 검사한 뒤 푼다.
"""
import hashlib
import hmac
import io
import json
import os
import re
import secrets as _secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from . import DATA_FORMAT

LIB = Path(os.environ.get("LABKIT_LIB", "/opt/labkit/lib"))
ETC = Path(os.environ.get("LABKIT_ETC", "/etc/labkit"))
VAR = Path(os.environ.get("LABKIT_VAR", "/var/lib/labkit"))


def root():
    env = os.environ.get("LABKIT_PLATFORM")
    if env:
        d = Path(env)
    elif VAR.is_dir() and os.access(VAR, os.W_OK):
        d = VAR / "platform"
    else:
        d = Path.home() / ".local/share/labkit/platform"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _jread(p, default):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return default


def _jwrite(p, data, mode=0o600):
    p = Path(p)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    os.chmod(tmp, mode)
    tmp.replace(p)


# ---- 포털 암호
PW_ITER = 200_000


def _pw_policy(pw):
    if len(pw or "") < 8:
        raise ValueError("암호는 8자 이상")
    if pw.lower() in ("password", "12345678", "admin123", "labkit123"):
        raise ValueError("너무 흔한 암호")


def portal_pass_set(new):
    """바꾼 포털 암호를 해시로 저장 (secret.env 의 처음 암호보다 우선)"""
    _pw_policy(new)
    salt = _secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", new.encode(), salt, PW_ITER)
    _jwrite(root() / "portal.pass", {"alg": "pbkdf2-sha256", "iter": PW_ITER, "salt": salt.hex(), "hash": h.hex(),
                                     "time": time.strftime("%Y-%m-%d %H:%M:%S")})


def portal_pass_check(pw):
    """바꾼 암호가 있으면 True/False, 없으면 None (처음 암호로 확인)"""
    d = _jread(root() / "portal.pass", None)
    if not d:
        return None
    h = hashlib.pbkdf2_hmac("sha256", (pw or "").encode(), bytes.fromhex(d["salt"]), int(d["iter"]))
    return hmac.compare_digest(h.hex(), d["hash"])


def portal_pass_info():
    d = _jread(root() / "portal.pass", None)
    return {"changed": d.get("time") if d else None}


# ---- 감사 기록
AUDIT_MAX = 5 * 2**20
SECRET_KEYS = re.compile(r"pass|secret|token|key", re.I)


def _scrub(b):
    """요청 본문 요약: 키 이름 · 짧은 값만, 비밀은 가림"""
    if not isinstance(b, dict):
        return None
    out = {}
    for k, v in list(b.items())[:12]:
        if SECRET_KEYS.search(k):
            out[k] = "********"
        elif isinstance(v, (str, int, float, bool)) or v is None:
            out[k] = v if not isinstance(v, str) else v[:80]
        elif isinstance(v, list):
            out[k] = f"[{len(v)}개]"
        else:
            out[k] = "{…}"
    return out


def audit(method, path, status, ip="", who="portal", body=None, note=None):
    p = root() / "audit.jsonl"
    if p.exists() and p.stat().st_size > AUDIT_MAX:
        p.replace(root() / "audit.1.jsonl")
    e = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "ip": ip, "who": who, "method": method, "path": path, "status": status}
    s = _scrub(body)
    if s:
        e["body"] = s
    if note:
        e["note"] = note
    with open(p, "a") as f:
        f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return e


def audit_list(limit=200, q=""):
    out = []
    for name in ("audit.jsonl", "audit.1.jsonl"):
        p = root() / name
        if not p.exists():
            continue
        for line in reversed(p.read_text().splitlines()):
            if q and q.lower() not in line.lower():
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
            if len(out) >= limit:
                return out
    return out


# ---- API 토큰
def _tokens():
    return _jread(root() / "tokens.json", [])


def token_new(name, role="admin"):
    name = str(name or "").strip()[:40]
    if not re.match(r"^[\w .-]{1,40}$", name):
        raise ValueError("토큰 이름: 영문·숫자·공백·._- 40자")
    if role not in ("admin", "operator", "viewer"):
        raise ValueError("토큰 역할: admin · operator · viewer")
    raw = "lk_" + _secrets.token_urlsafe(30)
    ts = _tokens()
    tid = _secrets.token_hex(4)
    ts.append({"id": tid, "name": name, "role": role, "hash": hashlib.sha256(raw.encode()).hexdigest(),
               "created": time.strftime("%Y-%m-%d %H:%M:%S"), "used": None})
    _jwrite(root() / "tokens.json", ts)
    return {"id": tid, "name": name, "role": role, "token": raw}


def token_check(raw):
    """맞으면 토큰 이름, 아니면 None"""
    a = token_auth(raw)
    return a[0] if a else None


def token_auth(raw):
    """맞으면 (토큰 이름, 역할), 아니면 None (마지막 사용 시각 갱신). 1.2 전에 만든 토큰은 역할이 없어 admin"""
    if not raw or not raw.startswith("lk_"):
        return None
    h = hashlib.sha256(raw.encode()).hexdigest()
    ts = _tokens()
    for t in ts:
        if _secrets.compare_digest(t["hash"], h):
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            if (t.get("used") or "")[:16] != now[:16]:          # 1분에 한 번만 쓴다
                t["used"] = now
                _jwrite(root() / "tokens.json", ts)
            return t["name"], t.get("role", "admin")
    return None


def token_list():
    return [{k: v for k, v in t.items() if k != "hash"} for t in _tokens()]


def token_del(tid):
    ts = _tokens()
    left = [t for t in ts if t["id"] != tid]
    if len(left) == len(ts):
        raise ValueError("토큰 없음")
    _jwrite(root() / "tokens.json", left)


# ---- 알림
NOTIFY_DEFAULT = {"webhook": "", "mail": {"host": "", "port": 587, "tls": True, "user": "", "password": "", "from": "", "to": ""},
                  "severity": "warning", "jobs": True}
SEV = {"info": 0, "warning": 1, "critical": 2}


def notify_get(masked=True):
    c = {**NOTIFY_DEFAULT, **_jread(root() / "notify.json", {})}
    c["mail"] = {**NOTIFY_DEFAULT["mail"], **(c.get("mail") or {})}
    if masked and c["mail"].get("password"):
        c["mail"] = {**c["mail"], "password": "********"}
    return c


def notify_set(b):
    cur = notify_get(masked=False)
    c = {"webhook": str(b.get("webhook") or "").strip(), "severity": b.get("severity") if b.get("severity") in SEV else "warning",
         "jobs": bool(b.get("jobs", True))}
    if c["webhook"] and not re.match(r"^https?://\S+$", c["webhook"]):
        raise ValueError("웹훅 주소는 http(s):// 로 시작")
    m = b.get("mail") or {}
    pw = m.get("password")
    c["mail"] = {"host": str(m.get("host") or "").strip(), "port": int(m.get("port") or 587), "tls": bool(m.get("tls", True)),
                 "user": str(m.get("user") or "").strip(), "from": str(m.get("from") or "").strip(), "to": str(m.get("to") or "").strip(),
                 "password": cur["mail"].get("password", "") if pw in (None, "", "********") else str(pw)}
    _jwrite(root() / "notify.json", c)
    return notify_get()


def _webhook(url, title, text, level):
    import urllib.request
    body = {"text": f"[{level}] {title}\n{text}", "title": title, "level": level, "source": "labkit"}
    r = urllib.request.Request(url, json.dumps(body, ensure_ascii=False).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=10) as resp:
        resp.read()


def _mail(m, title, text, html=None):
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["Subject"] = f"[labkit] {title}"
    msg["From"] = m["from"] or m["user"]
    msg["To"] = m["to"]
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")        # 리포트: 메일 앱은 HTML 쪽을 보여 줌
    with smtplib.SMTP(m["host"], int(m["port"]), timeout=15) as s:
        if m.get("tls"):
            s.starttls()
        if m.get("user"):
            s.login(m["user"], m["password"])
        s.send_message(msg)


def notify(title, text, level="warning", force=False, html=None):
    """설정된 곳으로 보낸다 → [(채널, 결과)]. level 이 기준보다 낮으면 안 보냄 (force 면 보냄)"""
    c = notify_get(masked=False)
    if not force and SEV.get(level, 1) < SEV.get(c["severity"], 1):
        return []
    out = []
    if c["webhook"]:
        try:
            _webhook(c["webhook"], title, text, level)
            out.append(("webhook", "ok"))
        except Exception as e:
            out.append(("webhook", f"실패: {e}"))
    m = c["mail"]
    if m["host"] and m["to"]:
        try:
            _mail(m, title, text, html)
            out.append(("mail", "ok"))
        except Exception as e:
            out.append(("mail", f"실패: {e}"))
    _log_notify(title, level, out)
    return out


def _log_notify(title, level, out):
    p = root() / "notify.jsonl"
    with open(p, "a") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "title": title, "level": level, "sent": out},
                           ensure_ascii=False) + "\n")


def notify_log(limit=50):
    p = root() / "notify.jsonl"
    if not p.exists():
        return []
    out = []
    for line in reversed(p.read_text().splitlines()[-limit:]):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def alerts_tick(alerts, state_path=None, muted=()):
    """관제 수집기가 주기마다 부른다: Prometheus 경보 목록에서 새로 울린 것 · 풀린 것만 알림. 보낸 것 수
    muted: 작업 중인 패브릭 (교체 · 적용으로 일부러 내린 장비) — 그 패브릭 경보는 보류했다가 작업 뒤에도 남아 있으면 보냄"""
    sp = Path(state_path or root() / "notify_state.json")
    seen = _jread(sp, {})
    now = {}
    sent = 0
    for k, v in seen.items():                       # 보류 중인 패브릭의 지난 경보는 그대로 둔다 (풀림도 보류)
        if v.get("fabric") in muted:
            now[k] = v
    for a in alerts or []:
        if a.get("state") != "firing":
            continue
        lb = a.get("labels") or {}
        if lb.get("fabric") in muted:
            continue
        key = "|".join(f"{k}={lb[k]}" for k in sorted(lb))
        now[key] = {"name": lb.get("alertname", "?"), "sev": lb.get("severity", "warning"), "fabric": lb.get("fabric"),
                    "where": " ".join(str(lb[k]) for k in ("fabric", "device", "ifname") if lb.get(k)),
                    "text": (a.get("annotations") or {}).get("summary") or (a.get("annotations") or {}).get("description") or ""}
    for k, v in now.items():
        if k not in seen:
            notify(f"경보 {v['name']} {v['where']}", v["text"] or v["name"], v["sev"])
            sent += 1
    for k, v in seen.items():
        if k not in now:
            notify(f"풀림 {v['name']} {v['where']}", "경보가 풀렸습니다", v["sev"])     # 울릴 때 보낸 곳에 풀림도 (같은 등급)
            sent += 1
    _jwrite(sp, now)
    return sent


# ---- 백업 · 복원
BACKUP_ITEMS = [  # (원래 경로, 꾸러미 안 이름)
    (ETC / "labkit.yml", "etc/labkit.yml"), (ETC / "secret.env", "etc/secret.env"), (ETC / "fabric.json", "etc/fabric.json"),
    (ETC / "fabrics", "etc/fabrics"), (VAR / "fabrics", "var/fabrics"), (VAR / "platform", "var/platform"),
    (VAR / ".ssh", "var/ssh"),
]
# 복원해도 되돌리지 않는 것: 감사 · 알림 기록은 덧붙이기만 (복원 자체도 기록에 남아야 함), 업그레이드 상태
KEEP_ON_RESTORE = re.compile(r"^var/platform/(audit(\.1)?\.jsonl|notify\.jsonl|notify_state\.json|upgrade/.*|restore-prev-.*)$")
SKIP_IN_BACKUP = re.compile(r"(^|/)(__pycache__|\.busy|.*\.tmp|restore-prev-.*|staged\.tar\.gz|offsite\.lock|offsite\.dirty)$|"
                            r"(^|/)offsite(/|$)")     # 바깥 보관 작업 폴더(Git 사본)는 다시 만들 수 있으므로 뺌


BK_MAGIC = b"LKBK1\n"
BK_ITER = 200_000


def _openssl_enc(data, passphrase, decrypt=False):
    """openssl enc (AES-256-CBC, PBKDF2 20만 번). 암호는 환경 변수로 넘긴다 (명령줄 · ps 에 안 보이게)"""
    args = ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", str(BK_ITER), "-pass", "env:LK_BK_PASS"]
    if decrypt:
        args.insert(2, "-d")
    else:
        args.insert(4, "-salt")
    r = subprocess.run(args, input=data, capture_output=True, env={**os.environ, "LK_BK_PASS": passphrase})
    if r.returncode:
        raise ValueError("백업 암호가 다름 (또는 파일이 손상됨)" if decrypt else f"암호화 실패: {r.stderr.decode()[-200:]}")
    return r.stdout


def backup_encrypt(data, passphrase):
    """[LKBK1][HMAC 솔트 16][openssl 암호문][HMAC-SHA256 32]. 복원 때 HMAC 을 먼저 맞춰 본다 (틀린 암호 · 손상 구분 없이 거절)"""
    _pw_policy(passphrase)
    salt = _secrets.token_bytes(16)
    mk = hashlib.pbkdf2_hmac("sha256", passphrase.encode(), b"labkit-backup-mac" + salt, BK_ITER)
    body = BK_MAGIC + salt + _openssl_enc(data, passphrase)
    return body + hmac.new(mk, body, "sha256").digest()


def backup_decrypt(blob, passphrase):
    if not blob.startswith(BK_MAGIC):
        raise ValueError("암호로 잠근 labkit 백업이 아님 (1.1 부터 백업은 늘 암호로 잠금)")
    if not passphrase:
        raise ValueError("백업 암호를 넣으세요")
    body, tag = blob[:-32], blob[-32:]
    salt = body[len(BK_MAGIC):len(BK_MAGIC) + 16]
    mk = hashlib.pbkdf2_hmac("sha256", passphrase.encode(), b"labkit-backup-mac" + salt, BK_ITER)
    if not hmac.compare_digest(hmac.new(mk, body, "sha256").digest(), tag):
        raise ValueError("백업 암호가 다름 (또는 파일이 손상됨)")
    return _openssl_enc(body[len(BK_MAGIC) + 16:], passphrase, decrypt=True)


def backup_make(version="", passphrase=None):
    """→ (파일 이름, bytes). 비밀(ESXi·PNET·포털 암호, 컨트롤러 SSH 키)이 들어 있어 passphrase 로 잠근다.
    passphrase=None 은 컨트롤러 안에만 남기는 복원 전 사본용 (내려보내지 않음)"""
    buf = io.BytesIO()
    man = {"kind": "labkit-controller-backup", "version": version, "data_format": DATA_FORMAT,
           "time": time.strftime("%Y-%m-%d %H:%M:%S"), "host": socket.gethostname(), "items": []}
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for src, arc in BACKUP_ITEMS:
            if not src.exists():
                continue
            try:
                t.add(src, arcname=arc, filter=lambda ti: None if SKIP_IN_BACKUP.search(ti.name) else ti)
                man["items"].append(arc)
            except PermissionError:
                man.setdefault("skipped", []).append(arc)
        data = json.dumps(man, ensure_ascii=False, indent=1).encode()
        ti = tarfile.TarInfo("manifest.json")
        ti.size, ti.mtime = len(data), int(time.time())
        t.addfile(ti, io.BytesIO(data))
    stamp = time.strftime('%Y%m%d-%H%M%S')
    if passphrase is None:
        return f"labkit-backup-{stamp}.tar.gz", buf.getvalue()
    return f"labkit-backup-{stamp}.lkbk", backup_encrypt(buf.getvalue(), passphrase)


def _safe_members(t, allowed_tops):
    out = []
    for m in t.getmembers():
        n = m.name
        if n.startswith("/") or ".." in Path(n).parts or not (m.isfile() or m.isdir()):
            raise ValueError(f"꾸러미에 허용되지 않는 항목: {n}")
        if n != "manifest.json" and not any(n == a or n.startswith(a + "/") for a in allowed_tops):
            raise ValueError(f"꾸러미에 모르는 경로: {n}")
        out.append(m)
    return out


def backup_inspect(data, passphrase=None):
    """잠근 백업이면 passphrase 로 푼 뒤 검사. → manifest"""
    if data.startswith(BK_MAGIC):
        data = backup_decrypt(data, passphrase)
    elif passphrase is not None:
        raise ValueError("암호로 잠근 labkit 백업이 아님")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        _safe_members(t, [a for _, a in BACKUP_ITEMS])
        m = t.extractfile("manifest.json")
        man = json.loads(m.read()) if m else {}
    if man.get("kind") != "labkit-controller-backup":
        raise ValueError("labkit 컨트롤러 백업이 아님")
    if int(man.get("data_format", 1)) > DATA_FORMAT:
        raise ValueError(f"더 새 버전({man.get('version')})에서 만든 백업 — 이 컨트롤러를 먼저 업그레이드하세요")
    return man


def backup_restore(data, passphrase):
    """잠근 백업을 풀어 원래 자리로. 지금 것은 platform/restore-prev-<시각>.tar.gz 로 먼저 남긴다 (컨트롤러 안에만)"""
    if not data.startswith(BK_MAGIC):
        raise ValueError("암호로 잠근 labkit 백업이 아님 (1.1 부터 백업은 늘 암호로 잠금)")
    data = backup_decrypt(data, passphrase)
    man = backup_inspect(data)
    _, prev = backup_make("before-restore")
    (root() / f"restore-prev-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz").write_bytes(prev)
    dest = {arc: src for src, arc in BACKUP_ITEMS}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        for m in _safe_members(t, list(dest)):
            if m.name == "manifest.json" or not m.isfile() or KEEP_ON_RESTORE.search(m.name):
                continue
            top = next(a for a in dest if m.name == a or m.name.startswith(a + "/"))
            target = dest[top] / m.name[len(top) + 1:] if m.name != top else dest[top]
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".restore")
            tmp.write_bytes(t.extractfile(m).read())
            os.chmod(tmp, 0o600 if ("secret" in m.name or "/ssh/" in m.name or m.name.endswith(".json")) else 0o644)
            tmp.replace(target)
    return man


# ---- 시스템 상태
SERVICES = ["labkit-web", "labkit-monitor", "labkit-console", "labkit-upgrade.path", "docker"]


def _run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def _tcp(host, port, timeout=3):
    t = time.time()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return round((time.time() - t) * 1000)
    except OSError:
        return None


def _meminfo():
    d = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            d[k] = int(v.split()[0]) * 1024
    except (OSError, ValueError):
        pass
    return d


def _cert_days(path):
    rc, out = _run(["openssl", "x509", "-enddate", "-noout", "-in", str(path)])
    if rc or "=" not in out:
        return None, None
    end = out.split("=", 1)[1]
    try:
        import email.utils
        ts = email.utils.parsedate_to_datetime(end.replace("GMT", "+0000").replace("  ", " ")).timestamp()
    except (TypeError, ValueError):
        try:
            ts = time.mktime(time.strptime(end.replace(" GMT", ""), "%b %d %H:%M:%S %Y"))
        except ValueError:
            return end, None
    return end, int((ts - time.time()) // 86400)


def status(cfg=None, pnet_url=""):
    load = Path("/proc/loadavg").read_text().split()[:3] if Path("/proc/loadavg").exists() else []
    mi = _meminfo()
    disks = []
    for label, path in (("시스템 /", "/"), ("데이터 /var/lib/labkit", str(VAR))):
        try:
            u = shutil.disk_usage(path)
            disks.append({"name": label, "total": u.total, "used": u.used, "pct": round(u.used * 100 / u.total)})
        except OSError:
            pass
    svcs = []
    for s in SERVICES:
        rc, out = _run(["systemctl", "is-active", s])
        svcs.append({"name": s, "state": out or ("active" if rc == 0 else "unknown")})
    rc, out = _run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Status}}\t{{.Image}}"])
    conts = [dict(zip(("name", "status", "image"), l.split("\t"))) for l in out.splitlines() if l.strip()] if rc == 0 else []
    up = None
    try:
        up = int(float(Path("/proc/uptime").read_text().split()[0]))
    except (OSError, ValueError):
        pass
    end, days = _cert_days(ETC / "tls" / "portal.crt")
    links = []
    if cfg is not None and getattr(cfg, "esxi_host", None):
        links.append({"name": f"ESXi {cfg.esxi_host}", "ms": _tcp(cfg.esxi_host, 443)})
    if pnet_url:
        h = pnet_url.split("://", 1)[-1].split("/")[0]
        host, _, port = h.partition(":")
        links.append({"name": f"PNET {host}", "ms": _tcp(host, int(port or (443 if pnet_url.startswith("https") else 80)))})
    links.append({"name": "Prometheus (내부)", "ms": _tcp("127.0.0.1", 9090)})
    links.append({"name": "Grafana (내부)", "ms": _tcp("127.0.0.1", 3000)})
    return {"host": socket.gethostname(), "python": sys.version.split()[0], "uptime": up, "load": load,
            "cpus": os.cpu_count(), "mem": {"total": mi.get("MemTotal"), "avail": mi.get("MemAvailable")},
            "disks": disks, "services": svcs, "containers": conts, "cert": {"end": end, "days": days}, "links": links,
            "upgrade": upgrade_status()}


# ---- 자체 업그레이드
def _updir():
    d = root() / "upgrade"
    d.mkdir(parents=True, exist_ok=True)
    return d


REL_TOPS = ["labkit", "roles", "apps", "pyproject.toml", "labkit.example.yml", "fabric.example.yml", "release.json"]
# 서명 · 공개 키는 labkit/ 아래에 둔다: 서명을 모르는 1.0 도 이 묶음을 받아 1.1 로 올라올 수 있게 (1.0 검사기는 labkit/* 를 허용)
SIG, PUB = "labkit/RELEASE.sig", "labkit/RELEASE.pub"
REL_META = {"release.json", SIG, PUB}
VER_RE = re.compile(r'__version__\s*=\s*"([^"]+)"')
SIGN_NS = "labkit-release"                          # ssh-keygen -Y 의 namespace · 서명자 이름
TRUST = ETC / "release-keys"                        # 신뢰하는 서명 공개 키 (allowed_signers 형식)


def release_key(path=None):
    """서명 키: LABKIT_RELEASE_KEY 또는 ~/.config/labkit/release_ed25519 (저장소 밖, 빌드하는 쪽에만)"""
    return Path(path or os.environ.get("LABKIT_RELEASE_KEY") or Path.home() / ".config/labkit/release_ed25519")


def release_keygen(path=None):
    k = release_key(path)
    if k.exists():
        raise ValueError(f"이미 있음: {k}")
    k.parent.mkdir(parents=True, exist_ok=True)
    rc, out = _run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", SIGN_NS, "-f", str(k)])
    if rc:
        raise ValueError(out)
    return k


def trust_line(pub_text):
    """공개 키 한 줄 → allowed_signers 한 줄"""
    parts = pub_text.split()
    return f'{SIGN_NS} namespaces="{SIGN_NS}" {parts[0]} {parts[1]}\n'


def _sign(data, key):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "release.json"
        f.write_bytes(data)
        rc, out = _run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", SIGN_NS, str(f)])
        if rc:
            raise ValueError(f"서명 실패: {out[-200:]}")
        return (Path(d) / "release.json.sig").read_bytes()


def _verify(data, sig, trust):
    if not Path(trust).exists():
        raise ValueError(f"신뢰하는 서명 키가 없음 ({trust}) — 서명된 묶음만 설치합니다")
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "s").write_bytes(sig)
        r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(trust), "-I", SIGN_NS, "-n", SIGN_NS,
                            "-s", str(Path(d) / "s")], input=data, capture_output=True)
        if r.returncode:
            raise ValueError("서명이 맞지 않음 — 신뢰하는 키로 서명한 묶음이 아님")


def trust_first_use(lib=None):
    """서명을 모르던 버전(1.0)에서 처음 올라올 때만: 묶음에 든 공개 키를 신뢰 키로 (root 유닛이 부름).
    신뢰 키가 이미 있으면 건드리지 않는다 — 그 뒤로는 그 키로 서명한 묶음만 설치된다"""
    pub = Path(lib or LIB) / PUB
    if TRUST.exists() or not pub.exists():
        return False
    TRUST.write_text(trust_line(pub.read_text()))
    os.chmod(TRUST, 0o644)
    return True


def release_make(src_tar, version, key=None):
    """controller._src_tar() 결과 → 서명한 꾸러미 bytes.
    release.json = 버전 · 자료 형식 · 파일마다 sha256, RELEASE.sig = 그 서명, RELEASE.pub = 서명 공개 키(처음 한 번 신뢰용)"""
    key = release_key(key)
    if not key.exists():
        raise ValueError(f"서명 키가 없음: {key} — `labkit release --keygen` 으로 만들고, 빌드하는 곳에만 두세요")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(src_tar), mode="r:gz") as s:
        for m in s.getmembers():
            if m.isfile():
                files[m.name] = hashlib.sha256(s.extractfile(m).read()).hexdigest()
    rel = json.dumps({"kind": "labkit-release", "version": version, "data_format": DATA_FORMAT,
                      "time": time.strftime("%Y-%m-%d %H:%M:%S"), "content_sha256": hashlib.sha256(src_tar).hexdigest(),
                      "files": files}, indent=1, sort_keys=True).encode()
    meta = {"release.json": rel, SIG: _sign(rel, key), PUB: Path(str(key) + ".pub").read_bytes()}
    buf = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(src_tar), mode="r:gz") as s, tarfile.open(fileobj=buf, mode="w:gz") as t:
        for m in s.getmembers():
            t.addfile(m, s.extractfile(m) if m.isfile() else None)
        for n, data in meta.items():
            ti = tarfile.TarInfo(n)
            ti.size, ti.mtime = len(data), int(time.time())
            t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def release_inspect(data, trust=None):
    """꾸러미 검사 → {version, files, sha256, signer}. 경로 · 서명 · 파일 해시 · 버전 · 필수 파일 · 자료 형식"""
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        ms = _safe_members(t, REL_TOPS)
        names = {m.name for m in ms}
        for need in ("labkit/__init__.py", "labkit/web.py", "labkit/monitor.py", "labkit/static/index.html", "release.json", SIG):
            if need not in names:
                raise ValueError(f"꾸러미에 {need} 가 없음" + (" (서명 안 된 묶음은 설치하지 않음)" if need == SIG else ""))
        raw = t.extractfile("release.json").read()
        _verify(raw, t.extractfile(SIG).read(), trust or TRUST)
        rel = json.loads(raw)
        want = rel.get("files") or {}
        got = {m.name: hashlib.sha256(t.extractfile(m).read()).hexdigest() for m in ms if m.isfile() and m.name not in REL_META}
        if got != want:
            bad = sorted(set(got) ^ set(want)) or sorted(k for k in got if got[k] != want.get(k))
            raise ValueError(f"서명한 목록과 파일이 다름: {', '.join(bad[:5])}")
        init = t.extractfile("labkit/__init__.py").read().decode()
    m = VER_RE.search(init)
    if rel.get("kind") != "labkit-release" or not m or m.group(1) != rel.get("version"):
        raise ValueError("labkit 꾸러미가 아니거나 버전이 맞지 않음")
    return {"version": rel["version"], "built": rel.get("time"), "files": len(ms), "sha256": hashlib.sha256(data).hexdigest(),
            "data_format": int(rel.get("data_format", 1)), "signed": True}


def upgrade_stage(data, current=""):
    try:
        info = release_inspect(data)
    except (tarfile.TarError, EOFError, OSError, KeyError) as e:     # 망가진 · 다른 파일 → 서버 오류(500)가 아니라 입력 오류
        raise ValueError(f"labkit 꾸러미(tar.gz)가 아님 — 받은 파일이 망가졌는지 보세요 ({type(e).__name__})") from None
    if info["data_format"] < DATA_FORMAT:
        raise ValueError(f"이 묶음({info['version']})은 지금 자료 형식({DATA_FORMAT})을 읽지 못함 — 더 옛 버전으로는 내릴 수 없음")
    d = _updir()
    (d / "staged.tar.gz").write_bytes(data)
    info["current"] = current
    _jwrite(d / "staged.json", info, 0o644)
    return info


def upgrade_request(action="install"):
    d = _updir()
    if action == "install" and not (d / "staged.json").exists():
        raise ValueError("올린 꾸러미가 없음")
    if action == "rollback" and not (LIB.parent / "lib.prev").exists():
        raise ValueError("되돌릴 이전 버전이 없음")
    st = _jread(d / "status.json", {})
    if st.get("state") == "running":
        raise ValueError("업그레이드가 이미 진행 중")
    _jwrite(d / "status.json", {"state": "queued", "action": action, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "log": []}, 0o644)
    _jwrite(d / "request.json", {"action": action, "sha256": (_jread(d / "staged.json", {}) or {}).get("sha256"),
                                 "time": time.time()}, 0o644)
    return upgrade_status()


def upgrade_status():
    d = _updir()
    prev = LIB.parent / "lib.prev"
    pv = None
    if (prev / "labkit/__init__.py").exists():
        m = VER_RE.search((prev / "labkit/__init__.py").read_text())
        pv = m.group(1) if m else None
    return {"staged": _jread(d / "staged.json", None), "status": _jread(d / "status.json", None), "previous": pv}


# root 쪽 (labkit-upgrade.service): python3 -m labkit.system upgrade-run
def _portal_ok(timeout=90):
    import ssl
    import urllib.request
    ctx = ssl._create_unverified_context()
    t = time.time()
    while time.time() - t < timeout:
        try:
            with urllib.request.urlopen("https://127.0.0.1/api/session", context=ctx, timeout=5) as r:
                v = json.loads(r.read()).get("version")
                return v
        except Exception:
            time.sleep(3)
    return None


def upgrade_run(updir=None):
    d = Path(updir) if updir else VAR / "platform" / "upgrade"
    req = _jread(d / "request.json", None)
    if not req:
        return
    (d / "request.json").unlink()
    st = {"state": "running", "action": req["action"], "time": time.strftime("%Y-%m-%d %H:%M:%S"), "log": []}

    def say(m):
        st["log"].append(f"{time.strftime('%H:%M:%S')}  {m}")
        _jwrite(d / "status.json", st, 0o644)
    lib, new, prev = LIB, LIB.parent / "lib.new", LIB.parent / "lib.prev"
    try:
        if req["action"] == "rollback":
            if not prev.exists():
                raise RuntimeError("이전 버전이 없음")
            say("이전 버전으로 되돌림")
            shutil.rmtree(new, ignore_errors=True)
            lib.rename(new)
            prev.rename(lib)
            new.rename(prev)
        else:
            data = (d / "staged.tar.gz").read_bytes()
            info = release_inspect(data)                 # root 쪽에서 다시 검사 (포털이 쓴 파일을 믿지 않음)
            if req.get("sha256") and info["sha256"] != req["sha256"]:
                raise RuntimeError("꾸러미가 검사 뒤 바뀜")
            say(f"꾸러미 {info['version']} 검사 통과 ({info['files']}개 항목)")
            shutil.rmtree(new, ignore_errors=True)
            new.mkdir(parents=True)
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
                for m in _safe_members(t, REL_TOPS):
                    if sys.version_info >= (3, 12):
                        t.extract(m, new, filter="data")
                    else:
                        t.extract(m, new)
            rc, out = _run(["env", f"PYTHONPATH={new}", sys.executable, "-c",
                            "import labkit.web, labkit.monitor, labkit.fabric.deploy; print('ok')"], timeout=60)
            if rc or "ok" not in out:
                raise RuntimeError(f"새 코드 불러오기 실패: {out[-300:]}")
            say("새 코드 불러오기 확인 · 바꿔 끼움")
            shutil.rmtree(prev, ignore_errors=True)
            lib.rename(prev)
            new.rename(lib)
        say("서비스 파일 · 다시 시작")
        _run(["env", f"PYTHONPATH={lib}", sys.executable, "-m", "labkit.system", "units"], timeout=60)
        _run(["systemctl", "daemon-reload"])
        _run(["systemctl", "restart", "labkit-web", "labkit-monitor", "labkit-console"], timeout=120)
        v = _portal_ok()
        if not v:
            raise RuntimeError("새 버전 포털이 90초 안에 안 뜸")
        say(f"포털 응답 확인 — 버전 {v}")
        st["state"] = "done"
        st["version"] = v
        if req["action"] == "install":                   # 설치한 꾸러미는 치움 — 화면에 '설치' 단추가 남지 않게
            for f in ("staged.tar.gz", "staged.json"):
                (d / f).unlink(missing_ok=True)
    except Exception as e:
        say(f"실패: {e}")
        if req["action"] == "install" and prev.exists() and (lib / "labkit").exists() and not str(e).startswith("꾸러미"):
            v_now = _portal_ok(5)
            if not v_now:
                say("자동 되돌림: 이전 버전으로")
                shutil.rmtree(new, ignore_errors=True)
                lib.rename(new)
                prev.rename(lib)
                _run(["systemctl", "restart", "labkit-web", "labkit-monitor", "labkit-console"], timeout=120)
                say("되돌림 끝 — 포털 " + (_portal_ok() or "응답 없음"))
        st["state"] = "failed"
        st["error"] = str(e)[:300]
    _jwrite(d / "status.json", st, 0o644)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="labkit.system")
    ap.add_argument("cmd", choices=["upgrade-run", "units", "status"])
    a = ap.parse_args(argv)
    if a.cmd == "upgrade-run":
        upgrade_run()
    elif a.cmd == "units":
        from .controller import write_units_local
        write_units_local()
        trust_first_use()
    else:
        print(json.dumps(status(), ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()

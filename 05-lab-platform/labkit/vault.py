"""저장하는 비밀(장비 관리자 암호 · PNET 암호)을 파일에 그대로 두지 않게 잠근다.

  seal("암호")   → "lk1:<base64>"   AES-256-CBC (openssl enc) + HMAC-SHA256 앞 16바이트
  unseal(값)     → 원래 암호. "lk1:" 로 시작하지 않으면 옛 평문으로 보고 그대로 돌려줌 (옮겨 가는 동안)

열쇠는 <플랫폼 폴더>/secret.key (32바이트 무작위, 600) — fabric.json 과 다른 폴더에 둔다.
/etc/labkit 만 복사해 가거나 지원 파일에 섞여 나가도 암호가 보이지 않게 하는 것이 목적이고,
root 로 두 파일을 다 읽는 사람까지 막지는 못한다. 컨트롤러 백업에는 두 파일이 함께 들어가고 백업 자체가 암호로 잠긴다.
"""
import base64
import hashlib
import hmac
import os
import secrets as _secrets
import subprocess
import threading

from . import system

PREFIX = "lk1:"
_LOCK = threading.Lock()
_CACHE = {}          # 잠근 값 → 푼 값 (같은 값을 여러 번 풀 때 openssl 을 다시 부르지 않게)


def key_path():
    return system.root() / "secret.key"


def _key():
    p = key_path()
    with _LOCK:
        try:
            k = bytes.fromhex(p.read_text().strip())
            if len(k) == 32:
                return k
        except (OSError, ValueError):
            pass
        if p.exists():
            raise ValueError(f"{p} 가 손상됨 — 백업에서 되살리거나 PNET 연결 화면에서 암호를 다시 넣으세요")
        k = _secrets.token_bytes(32)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(k.hex() + "\n")
        if os.geteuid() == 0:                                   # root 로 처음 만들었으면 폴더 주인(labkit)에게
            st = p.parent.stat()
            os.chown(p, st.st_uid, st.st_gid)
        return k


def _enc(data, k, decrypt=False):
    args = ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "10000", "-pass", "env:LK_VAULT"]
    args.insert(2, "-d" if decrypt else "-salt")
    r = subprocess.run(args, input=data, capture_output=True, env={**os.environ, "LK_VAULT": k.hex()})
    if r.returncode:
        raise ValueError("저장된 암호를 풀 수 없음 (열쇠가 바뀌었거나 파일이 손상됨)")
    return r.stdout


def _tag(k, ct):
    return hmac.new(k, b"labkit-vault" + ct, hashlib.sha256).digest()[:16]


def sealed(v):
    return isinstance(v, str) and v.startswith(PREFIX)


def seal(text):
    if not text or sealed(text):
        return text or ""
    k = _key()
    ct = _enc(text.encode(), k)
    out = PREFIX + base64.b64encode(_tag(k, ct) + ct).decode()
    _CACHE[out] = text
    return out


def unseal(v):
    if not sealed(v):
        return v or ""
    if v in _CACHE:
        return _CACHE[v]
    raw = base64.b64decode(v[len(PREFIX):])
    k = _key()
    tag, ct = raw[:16], raw[16:]
    if not hmac.compare_digest(tag, _tag(k, ct)):
        raise ValueError("저장된 암호를 풀 수 없음 (열쇠가 바뀌었거나 파일이 손상됨)")
    text = _enc(ct, k, decrypt=True).decode()
    if len(_CACHE) > 64:
        _CACHE.clear()
    _CACHE[v] = text
    return text

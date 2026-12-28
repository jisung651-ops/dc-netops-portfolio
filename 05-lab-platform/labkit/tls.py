"""포털 HTTPS 인증서.

컨트롤러가 스스로 서명한 인증서를 만든다 (SAN = 호스트 이름 + 지금 주소들).
주소가 바뀌면 포털이 다시 뜰 때 새로 만든다. 사용자가 자기 인증서를 넣으면 그대로 쓴다:
  /etc/labkit/tls/portal.crt · portal.key 를 바꿔 넣고 portal.auto 를 지운 뒤 labkit-web 재시작.
"""
import hashlib
import ipaddress
import os
import socket
import ssl
import subprocess
from pathlib import Path

DIR = Path("/etc/labkit/tls")
CRT, KEY, AUTO = "portal.crt", "portal.key", "portal.auto"   # AUTO = 자동으로 만든 것 표시 + SAN 목록
DAYS = 825


def names(ips, host=None):
    """SAN 목록: 호스트 이름·localhost·127.0.0.1 + 주어진 주소. 정렬·중복 제거."""
    host = host or socket.gethostname()
    out = {f"DNS:{host}", "DNS:localhost", "IP:127.0.0.1"}
    for ip in ips:
        out.add(f"IP:{ipaddress.ip_address(ip)}")
    return sorted(out)


def ensure(ips, d=DIR, host=None, owner=None):
    """인증서가 없거나, 자동 인증서인데 SAN 이 지금 주소를 다 담지 못하면 새로 만든다.
    사용자 인증서(AUTO 표시 없음)는 건드리지 않는다. 돌려주는 값: 새로 만들었는지."""
    d = Path(d)
    crt, key, auto = d / CRT, d / KEY, d / AUTO
    want = names(ips, host)
    if crt.exists() and key.exists():
        if not auto.exists():
            return False
        have = set(auto.read_text().split())
        if set(want) <= have:
            return False
    d.mkdir(mode=0o750, parents=True, exist_ok=True)
    cn = (host or socket.gethostname())[:64]
    tmp_key, tmp_crt = d / (KEY + ".tmp"), d / (CRT + ".tmp")
    r = subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
         "-nodes", "-days", str(DAYS), "-subj", f"/O=labkit/CN={cn}",
         "-addext", "subjectAltName=" + ",".join(want),
         "-addext", "extendedKeyUsage=serverAuth",
         "-keyout", str(tmp_key), "-out", str(tmp_crt)],
        capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"인증서 만들기 실패: {r.stderr.strip()[-300:]}")
    os.chmod(tmp_key, 0o640)
    os.chmod(tmp_crt, 0o644)
    if owner:
        for p in (d, tmp_key, tmp_crt):
            os.chown(p, *owner)
    tmp_key.replace(key)
    tmp_crt.replace(crt)
    auto.write_text("\n".join(want) + "\n")
    return True


def fingerprint(crt=DIR / CRT):
    """SHA-256 지문 (브라우저 인증서 창과 같은 AA:BB:… 형식). 없으면 None."""
    try:
        der = ssl.PEM_cert_to_DER_cert(Path(crt).read_text())
    except (OSError, ValueError):
        return None
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def context(crt, key):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(crt), str(key))
    return ctx

"""사용자 · 역할 (RBAC).

  admin     관리자: 전부 (사용자 · API 토큰 · 알림 · 백업 · 복원 · 업그레이드 · PNET 연결 포함)
  operator  운영자: 노드 · 패브릭 · 테넌트 · 변경 요청 · 멀티 사이트 작업
  viewer    조회:   보기만 (경로 분석처럼 장비를 바꾸지 않는 물음은 됨)

관리자 계정 `admin` 은 첫 설정 때 정한 포털 암호(또는 포털에서 바꾼 암호)를 그대로 쓴다.
다른 사용자는 platform/users.json 에 PBKDF2 해시로. 역할은 요청마다 다시 읽으므로 바꾸면 바로 적용된다.
승인 분리를 켜면 변경 요청을 만든 사람은 그 요청을 승인할 수 없다 (4-eyes).
패브릭 범위: 사용자마다 다룰 패브릭을 정할 수 있다 (없으면 전부). 범위 밖 패브릭은 목록에서 빠지고 요청이 막히며,
범위가 있는 사용자는 새 패브릭 만들기 · 여러 패브릭을 만지는 오케스트레이터 작업을 못 한다.
"""
import hashlib
import hmac
import re
import secrets
import time

from . import system

ROLES = {"admin": "관리자", "operator": "운영자", "viewer": "조회"}
ADMIN = "admin"
NAME_RE = re.compile(r"^[a-z][a-z0-9._-]{1,31}$")

# 관리자만: 바꾸는 요청(POST · DELETE) / 보는 요청(GET)
ADMIN_WRITE = ("/api/system/tokens", "/api/system/notify", "/api/system/backup", "/api/system/restore",
               "/api/system/upgrade", "/api/system/users", "/api/system/rbac", "/api/fabric/pnet", "/api/system/offsite", "/api/reports/", "/api/system/capture")
ADMIN_READ = ("/api/system/tokens", "/api/system/notify", "/api/system/users", "/api/system/offsite", "/api/system/capture",
              "/api/system/terminals")
ANY_WRITE = ("/api/system/password", "/api/logout")          # 누구나: 내 암호 바꾸기 · 로그아웃
VIEWER_WRITE = re.compile(r"^/api/(fabric/[^/]+/(path|run|search)|search)$")   # 조회도 되는 POST: 경로 분석 · 읽기 명령 · 설정 검색


FABRIC_RE = re.compile(r"^/api/fabric/([^/]+)")
FABRIC_FIXED = ("images", "pnet")                          # /api/fabric/ 아래 패브릭 이름이 아닌 경로


def in_scope(scope, method, path):
    """패브릭 범위가 있는 사용자 (scope = 이름 집합)"""
    m = FABRIC_RE.match(path)
    if m and m.group(1) not in FABRIC_FIXED:
        return m.group(1) in scope
    if method != "GET" and (path == "/api/fabric" or path.startswith("/api/orch")):
        return False                                       # 새 패브릭 · 여러 패브릭 작업
    if path.startswith("/api/reports"):
        return False                                       # 리포트는 모든 패브릭을 담음
    return True


def allowed(role, method, path, scope=None):
    if role == ADMIN:
        return True
    if role not in ROLES:
        return False
    if scope is not None and not in_scope(scope, method, path):
        return False
    if method == "GET":
        return not path.startswith(ADMIN_READ)
    if path in ANY_WRITE:
        return True
    if role == "viewer":
        return bool(VIEWER_WRITE.match(path))
    return not path.startswith(ADMIN_WRITE)


def denied_msg(role, scope=None):
    if scope is not None and role != ADMIN:
        return f"{ROLES.get(role, role)} 권한 또는 맡은 패브릭 범위({', '.join(sorted(scope)) or '없음'}) 밖이라 할 수 없습니다"
    return f"{ROLES.get(role, role)} 권한으로는 할 수 없습니다"


def _fabrics(v):
    """[] 또는 None = 전부. 이름은 패브릭 이름 규칙대로"""
    if v is None:
        return None
    if isinstance(v, str):
        v = [x for x in re.split(r"[,\s]+", v) if x]
    out = sorted({str(x).strip() for x in v if str(x).strip()})
    for x in out:
        if not re.match(r"^[a-z0-9][a-z0-9_-]{0,31}$", x):
            raise ValueError(f"패브릭 이름이 아님: {x}")
    return out


# ---- 사용자
def _path():
    return system.root() / "users.json"


def _users():
    return system._jread(_path(), [])


def _save(us):
    system._jwrite(_path(), us)


def _hash(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    return {"alg": "pbkdf2-sha256", "iter": system.PW_ITER, "salt": salt.hex(),
            "hash": hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, system.PW_ITER).hex()}


def _find(us, name):
    for u in us:
        if u["name"] == name:
            return u
    return None


def users_list():
    return [{"name": ADMIN, "role": ADMIN, "builtin": True, "disabled": False,
             "created": None, "last_login": system._jread(system.root() / "admin.login", {}).get("time")}] + \
           [{k: v for k, v in u.items() if k not in ("alg", "iter", "salt", "hash")} for u in _users()]


def user_add(name, role, password, fabrics=None):
    name = str(name or "").strip().lower()
    if name == ADMIN or not NAME_RE.match(name):
        raise ValueError("사용자 이름: 영문 소문자로 시작, 소문자 · 숫자 · ._- 2~32자 (admin 은 예약)")
    if role not in ROLES:
        raise ValueError(f"역할: {', '.join(ROLES)}")
    system._pw_policy(password)
    us = _users()
    if _find(us, name):
        raise ValueError(f"이미 있는 사용자: {name}")
    fabs = _fabrics(fabrics)
    us.append({"name": name, "role": role, "disabled": False, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
               "last_login": None, **({"fabrics": fabs} if fabs else {}), **_hash(password)})
    _save(us)
    return {"name": name, "role": role, "fabrics": fabs or []}


def user_set(name, role=None, password=None, disabled=None, fabrics=None):
    if name == ADMIN:
        raise ValueError("admin 은 바꿀 수 없습니다. 암호는 설정 → 내 암호에서 바꿉니다")
    us = _users()
    u = _find(us, name)
    if not u:
        raise ValueError(f"사용자 없음: {name}")
    if role is not None:
        if role not in ROLES:
            raise ValueError(f"역할: {', '.join(ROLES)}")
        u["role"] = role
    if password is not None:
        system._pw_policy(password)
        u.update(_hash(password))
        u["pw_changed"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if disabled is not None:
        u["disabled"] = bool(disabled)
    if fabrics is not None:
        fabs = _fabrics(fabrics)
        if fabs:
            u["fabrics"] = fabs
        else:
            u.pop("fabrics", None)                         # 비우면 전부
    _save(us)
    return {"name": name, "role": u["role"], "disabled": u["disabled"], "fabrics": u.get("fabrics", [])}


def user_del(name):
    if name == ADMIN:
        raise ValueError("admin 은 지울 수 없습니다")
    us = _users()
    left = [u for u in us if u["name"] != name]
    if len(left) == len(us):
        raise ValueError(f"사용자 없음: {name}")
    _save(left)


def check(name, pw):
    """admin 이 아닌 사용자 암호 확인 → 역할 또는 None"""
    us = _users()
    u = _find(us, name)
    if not u or u.get("disabled"):
        hashlib.pbkdf2_hmac("sha256", b"x", b"0" * 16, system.PW_ITER)       # 없는 이름도 같은 시간
        return None
    h = hashlib.pbkdf2_hmac("sha256", (pw or "").encode(), bytes.fromhex(u["salt"]), int(u["iter"]))
    if not hmac.compare_digest(h.hex(), u["hash"]):
        return None
    u["last_login"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _save(us)
    return u["role"]


def touch_admin():
    system._jwrite(system.root() / "admin.login", {"time": time.strftime("%Y-%m-%d %H:%M:%S")})


def role_of(name):
    """지금 역할 (지워졌거나 막혔으면 None) — 요청마다 부른다"""
    if name == ADMIN:
        return ADMIN
    u = _find(_users(), name)
    return None if not u or u.get("disabled") else u["role"]


def scope_of(name):
    """다룰 패브릭 이름 집합, 정하지 않았으면 None (전부). admin 은 늘 전부"""
    if name == ADMIN:
        return None
    u = _find(_users(), name) or {}
    return set(u["fabrics"]) if u.get("fabrics") else None


def pw_info(name):
    if name == ADMIN:
        return system.portal_pass_info()
    u = _find(_users(), name) or {}
    return {"changed": u.get("pw_changed")}


# ---- 설정
IDLE_CHOICES = (0, 15, 30, 60, 120, 480)                  # 분. 0 = 끔


def settings():
    return {"separate_approval": False, "idle_minutes": 30, **system._jread(system.root() / "rbac.json", {})}


def idle_seconds():
    try:
        return int(settings()["idle_minutes"]) * 60
    except (TypeError, ValueError):
        return 1800


def settings_set(b):
    s = settings()
    if "separate_approval" in b:
        s["separate_approval"] = bool(b["separate_approval"])
    if "idle_minutes" in b:
        v = int(b["idle_minutes"])
        if v not in IDLE_CHOICES:
            raise ValueError(f"입력 없으면 로그아웃: {', '.join(map(str, IDLE_CHOICES))} 분 중 하나 (0 = 끔)")
        s["idle_minutes"] = v
    system._jwrite(system.root() / "rbac.json", s)
    return s


def check_approver(request, who):
    """승인 분리가 켜져 있으면 요청을 만든 사람은 승인 못 함"""
    if settings()["separate_approval"] and request.get("who") and request.get("who") == who:
        raise ValueError("승인 분리가 켜져 있어, 요청을 만든 사람은 직접 승인할 수 없습니다")

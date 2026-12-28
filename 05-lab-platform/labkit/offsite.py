"""백업 바깥 보관 — 컨트롤러가 죽어도 설정이 남게, 장비 설정을 컨트롤러 밖으로 보낸다.

  Git   장비 설정(시각 줄을 뺀 본문)과 패브릭 의도를 저장소 하나에 패브릭 · 장비별 파일로 두고,
        바뀌면 커밋해 push 한다 (oxidized 방식). 누가 · 언제 · 무엇을 바꿨는지 git log 로 남는다.
  SFTP  하루 한 번 정한 시각에, 모든 패브릭의 최근 설정 · 의도를 tar.gz 하나로 보낸다.
        암호를 넣어 두면 컨트롤러 전체 백업(.lkbk, 암호로 잠금)도 같이 보낸다. 받는 쪽에 keep 개만 남긴다.

인증은 컨트롤러의 SSH 키(/var/lib/labkit/.ssh/id_ed25519)로 하고, 처음 붙는 서버의 호스트 키는 기억해 두고
다음부터 바뀌면 거부한다 (offsite_known_hosts). 감시 서비스(labkit-monitor)가 주기마다 tick() 을 부르고,
포털의 '지금 보내기' 는 run_now() 를 부른다. 두 프로세스가 겹치지 않게 파일 잠금을 쓴다.
"""
import fcntl
import io
import os
import re
import shutil
import subprocess
import tarfile
import threading
import time
from pathlib import Path

from . import system

DEFAULT = {"git": {"enabled": False, "url": "", "branch": "main"},
           "sftp": {"enabled": False, "host": "", "port": 22, "user": "", "path": "labkit-backup", "hour": 2, "keep": 14,
                    "passphrase": ""}}
GIT_EVERY = 3600          # 바뀐 것이 없어도 이 간격으로 한 번 맞춰 봄 (push 못 한 커밋 다시 보내기)
RETRY = 900               # 실패하면 15분 뒤 다시
TIMEOUT = 90
URL_RE = re.compile(r"^(ssh://[\w.@:/~+-]+|[\w.-]+@[\w.-]+:[\w./~+-]+|file://[\w./~+-]+)$")
HOST_RE = re.compile(r"^[A-Za-z0-9.:-]+$")
USER_RE = re.compile(r"^[A-Za-z0-9._-]+$")
PATH_RE = re.compile(r"^[\w./~+-]+$")
SECRET = re.compile(r"pass|secret|token|key", re.I)
_TH_LOCK = threading.Lock()


def _p(name):
    return system.root() / name


def key_path():
    from .setup import CTL_KEY
    return Path(os.environ.get("LABKIT_OFFSITE_KEY", str(CTL_KEY)))


def public_key():
    p = key_path().with_suffix(".pub")
    try:
        return p.read_text().strip()
    except OSError:
        return ""


# ---- 설정
def get(masked=True):
    c = system._jread(_p("offsite.json"), {})
    out = {k: {**v, **(c.get(k) or {})} for k, v in DEFAULT.items()}
    if masked:
        out["sftp"]["passphrase"] = "********" if out["sftp"].get("passphrase") else ""
    return out


def put(b):
    cur = get(masked=False)
    g, s = b.get("git") or {}, b.get("sftp") or {}
    git = {"enabled": bool(g.get("enabled")), "url": str(g.get("url") or "").strip(),
           "branch": str(g.get("branch") or "main").strip()}
    if git["url"] and not URL_RE.match(git["url"]):
        raise ValueError("Git 주소는 ssh://사용자@서버/경로.git 또는 사용자@서버:경로.git 형식")
    if not re.match(r"^[\w./-]{1,60}$", git["branch"]):
        raise ValueError("브랜치 이름이 올바르지 않음")
    if git["enabled"] and not git["url"]:
        raise ValueError("Git 을 켜려면 저장소 주소가 필요")
    sftp = {"enabled": bool(s.get("enabled")), "host": str(s.get("host") or "").strip(), "port": int(s.get("port") or 22),
            "user": str(s.get("user") or "").strip(), "path": str(s.get("path") or "labkit-backup").strip(),
            "hour": int(s.get("hour") if s.get("hour") not in (None, "") else 2), "keep": int(s.get("keep") or 14)}
    if sftp["host"] and not HOST_RE.match(sftp["host"]):
        raise ValueError("SFTP 서버 주소가 올바르지 않음")
    if sftp["user"] and not USER_RE.match(sftp["user"]):
        raise ValueError("SFTP 계정 이름이 올바르지 않음")
    if not PATH_RE.match(sftp["path"]) or ".." in sftp["path"].split("/"):
        raise ValueError("SFTP 폴더가 올바르지 않음")
    if not (1 <= sftp["port"] <= 65535 and 0 <= sftp["hour"] <= 23 and 1 <= sftp["keep"] <= 365):
        raise ValueError("포트 1~65535 · 시각 0~23 · 남길 개수 1~365")
    if sftp["enabled"] and not (sftp["host"] and sftp["user"]):
        raise ValueError("SFTP 를 켜려면 서버와 계정이 필요")
    pw = s.get("passphrase")
    if pw in (None, "********"):
        sftp["passphrase"] = cur["sftp"].get("passphrase", "")
    elif pw == "":
        sftp["passphrase"] = ""
    else:
        if len(pw) < 8:
            raise ValueError("컨트롤러 백업 암호는 8자 이상")
        from . import vault
        sftp["passphrase"] = vault.seal(pw)
    system._jwrite(_p("offsite.json"), {"git": git, "sftp": sftp})
    st = state()                                       # 보낼 곳을 바꾸면 옛 결과(실패 표시)는 지움
    if git["url"] != cur["git"]["url"] or git["branch"] != cur["git"]["branch"]:
        st.pop("git", None)
    if (sftp["host"], sftp["user"], sftp["path"], sftp["port"]) != (cur["sftp"]["host"], cur["sftp"]["user"], cur["sftp"]["path"], cur["sftp"]["port"]):
        st.pop("sftp", None)
    system._jwrite(_p("offsite_state.json"), st)
    return get()


def state():
    return system._jread(_p("offsite_state.json"), {})


def _set_state(kind, **kw):
    st = state()
    st[kind] = {**(st.get(kind) or {}), **kw}
    system._jwrite(_p("offsite_state.json"), st)


def kick():
    """백업이 새로 생겼다는 표시 — 다음 tick 에 Git 으로 보냄"""
    try:
        _p("offsite.dirty").write_text(time.strftime("%Y-%m-%d %H:%M:%S"))
    except OSError:
        pass


# ---- 공통: ssh
def _ssh_opts(port=None):
    kh = _p("offsite_known_hosts")
    o = ["-i", str(key_path()), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
         "-o", f"UserKnownHostsFile={kh}", "-o", "StrictHostKeyChecking=accept-new"]
    if port:
        o += ["-P" if port[0] == "sftp" else "-p", str(port[1])]
    return o


def _run(cmd, cwd=None, env=None, data=None, timeout=TIMEOUT):
    """성공하면 stdout 만 (ssh 경고 같은 stderr 줄이 결과에 섞이지 않게), 실패하면 둘 다로 까닭을 만듦"""
    r = subprocess.run(cmd, cwd=cwd, env={**os.environ, **(env or {})}, input=data, capture_output=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(_clean((r.stdout + r.stderr).decode(errors="replace")) or f"{cmd[0]} 실패 ({r.returncode})")
    return r.stdout.decode(errors="replace").strip()


def _clean(msg):
    """ssh 경고 줄을 줄이고 마지막 몇 줄만"""
    lines = [l for l in msg.splitlines() if l.strip() and not l.startswith("Warning: Permanently added")]
    return "\n".join(lines[-4:])[:600]


class _Lock:
    def __enter__(self):
        self.f = open(_p("offsite.lock"), "w")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.close()
            raise RuntimeError("다른 보내기가 진행 중")
        return self

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


# ---- 보낼 내용
def _intent_text(name):
    import yaml
    from .fabric import store

    def scrub(x):
        if isinstance(x, dict):
            return {k: ("********" if SECRET.search(str(k)) and isinstance(v, str) else scrub(v)) for k, v in x.items()}
        if isinstance(x, list):
            return [scrub(v) for v in x]
        return x
    return yaml.safe_dump(scrub(store.raw(name)), allow_unicode=True, sort_keys=False)


def collect():
    """{패브릭: {"intent": 본문, "configs": {장비: (백업 id, 본문)}}} — 지어 본 패브릭만"""
    from .fabric import policy, store
    out = {}
    for name in store.names():
        try:
            fab, _ = store.load(name)
        except Exception:
            continue
        if not policy.built(name):
            continue
        cfgs = {}
        for d in fab.devices:
            bid, text = policy.latest(name, d.name)
            if text:
                cfgs[d.name] = (bid, policy._stable(text) + "\n")
        out[name] = {"intent": _intent_text(name), "configs": cfgs}
    return out


# ---- Git
def _git_env():
    return {"GIT_SSH_COMMAND": " ".join(["ssh"] + _ssh_opts()), "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "labkit", "GIT_AUTHOR_EMAIL": "labkit@controller",
            "GIT_COMMITTER_NAME": "labkit", "GIT_COMMITTER_EMAIL": "labkit@controller"}


def _git(repo, *args, timeout=TIMEOUT):
    return _run(["git", "-C", str(repo), *args], env=_git_env(), timeout=timeout)


def git_sync(cfg=None, data=None):
    """바뀐 파일이 있으면 커밋, 원격보다 앞서 있으면 push → 요약 문자열"""
    if not shutil.which("git"):
        raise RuntimeError("컨트롤러에 git 이 없음 (sudo apt install git)")
    cfg = cfg or get(masked=False)["git"]
    repo = _p("offsite") / "git"
    if not (repo / ".git").is_dir():
        repo.mkdir(parents=True, exist_ok=True)
        _git(repo, "init", "-q")
    _git(repo, "checkout", "-q", "-B", cfg["branch"])
    remotes = _git(repo, "remote").split()
    if "origin" in remotes:
        _git(repo, "remote", "set-url", "origin", cfg["url"])
    else:
        _git(repo, "remote", "add", "origin", cfg["url"])
    data = collect() if data is None else data
    keep = {"README.md"}
    for name, v in data.items():
        d = repo / name
        d.mkdir(exist_ok=True)
        files = {"intent.yml": v["intent"], **{f"{dn}.cfg": t for dn, (_, t) in v["configs"].items()}}
        for fn, text in files.items():
            p = d / fn
            if not p.exists() or p.read_text() != text:
                p.write_text(text)
            keep.add(f"{name}/{fn}")
    (repo / "README.md").write_text(
        "# labkit 설정 보관\n\n패브릭마다 폴더 하나: `intent.yml`(패브릭 의도, 암호는 가림) · `<장비>.cfg`(running-config, 시각 줄 제외).\n"
        "labkit 컨트롤러가 자동 백업에서 바뀐 것을 찾으면 커밋합니다. 변경 내역은 `git log -p` 로 봅니다.\n")
    for p in repo.rglob("*"):                      # 없어진 패브릭 · 장비 파일은 지움 (이력에는 남음)
        rel = p.relative_to(repo).as_posix()
        if p.is_file() and not rel.startswith(".git/") and rel not in keep:
            p.unlink()
    _git(repo, "add", "-A")
    changed = _git(repo, "status", "--porcelain")
    msg = "바뀐 것 없음"
    if changed:
        names = sorted({l[3:].split("/")[0] for l in changed.splitlines() if "/" in l[3:]})
        _git(repo, "commit", "-q", "-m", f"labkit: {', '.join(names) or '정리'} 설정 바뀜 ({time.strftime('%Y-%m-%d %H:%M')})")
        msg = f"커밋 {len(changed.splitlines())}개 파일"
    try:
        head = _git(repo, "rev-parse", "--short", "HEAD", timeout=10)
    except RuntimeError:
        return "보낼 것 없음 (지어 본 패브릭 · 백업이 없음)"
    _git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{cfg['branch']}", timeout=120)
    return f"{msg} · push {head}"


def git_test(cfg=None):
    if not shutil.which("git"):
        raise RuntimeError("컨트롤러에 git 이 없음 (sudo apt install git)")
    cfg = cfg or get(masked=False)["git"]
    out = _run(["git", "ls-remote", "--heads", cfg["url"]], env=_git_env(), timeout=45)
    return f"연결됨 · 브랜치 {len(out.splitlines())}개"


# ---- SFTP
def _tarball(data):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, v in data.items():
            files = {"intent.yml": v["intent"], **{f"{dn}.cfg": tx for dn, (_, tx) in v["configs"].items()}}
            for fn, text in files.items():
                b = text.encode()
                ti = tarfile.TarInfo(f"{name}/{fn}")
                ti.size, ti.mtime, ti.mode = len(b), int(time.time()), 0o600
                t.addfile(ti, io.BytesIO(b))
    return buf.getvalue()


def _sftp(cfg, batch, timeout=TIMEOUT):
    cmd = ["sftp"] + _ssh_opts(("sftp", cfg["port"])) + ["-b", "-", f"{cfg['user']}@{cfg['host']}"]
    return _run(cmd, data=batch.encode(), timeout=timeout)


def sftp_send(cfg=None, data=None):
    from . import __version__
    if not shutil.which("sftp"):
        raise RuntimeError("컨트롤러에 sftp 가 없음")
    cfg = cfg or get(masked=False)["sftp"]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tmp = _p("offsite") / "out"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    files = [(f"configs-{stamp}.tar.gz", _tarball(collect() if data is None else data))]
    if cfg.get("passphrase"):
        from . import vault
        fn, blob = system.backup_make(__version__, vault.unseal(cfg["passphrase"]))
        files.append((f"controller-{stamp}.lkbk", blob))
    for fn, blob in files:
        (tmp / fn).write_bytes(blob)
        os.chmod(tmp / fn, 0o600)
    path = cfg["path"]
    batch = [f"-mkdir {path}"] + [f'put "{tmp / fn}" "{path}/{fn}"' for fn, _ in files]
    try:
        _sftp(cfg, "\n".join(batch) + "\n", timeout=300)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    removed = _sftp_prune(cfg)
    size = sum(len(b) for _, b in files)
    return f"{len(files)}개 파일 · {size // 1024 or 1} KB" + (f" · 옛것 {removed}개 지움" if removed else "")


def _sftp_prune(cfg):
    """받는 쪽 폴더에서 종류별로 최근 keep 개만 남김"""
    out = _sftp(cfg, f"ls -1 {cfg['path']}\n", timeout=60)
    names = [l.strip().split("/")[-1] for l in out.splitlines() if not l.startswith("sftp>")]
    gone = []
    for pre in ("configs-", "controller-"):
        mine = sorted(n for n in names if re.match(rf"^{pre}\d{{8}}-\d{{6}}\.(tar\.gz|lkbk)$", n))
        gone += mine[:-cfg["keep"]] if len(mine) > cfg["keep"] else []
    if gone:
        _sftp(cfg, "".join(f'rm "{cfg["path"]}/{n}"\n' for n in gone), timeout=60)
    return len(gone)


def sftp_test(cfg=None):
    cfg = cfg or get(masked=False)["sftp"]
    _sftp(cfg, f"-mkdir {cfg['path']}\nls {cfg['path']}\n", timeout=45)
    return f"연결됨 · {cfg['path']} 쓰기 가능"


# ---- 실행
def _do(kind, fn, notify=True):
    t0 = time.time()
    try:
        msg = fn()
    except Exception as e:
        err = str(e) or type(e).__name__
        prev = state().get(kind) or {}
        _set_state(kind, last_try=time.strftime("%Y-%m-%d %H:%M:%S"), try_ts=time.time(), ok=False, error=err,
                   fails=int(prev.get("fails") or 0) + 1)
        if notify and not prev.get("fails"):           # 실패가 시작될 때 한 번만 알림
            system.notify(f"바깥 보관 실패 ({'Git' if kind == 'git' else 'SFTP'})", err, "warning")
        return False, err
    _set_state(kind, last_try=time.strftime("%Y-%m-%d %H:%M:%S"), try_ts=time.time(), ok=True, error="", fails=0,
               last_ok=time.strftime("%Y-%m-%d %H:%M:%S"), ok_day=time.strftime("%Y-%m-%d"), result=msg,
               seconds=round(time.time() - t0, 1))
    return True, msg


def due(now=None):
    """지금 보낼 것: ["git", "sftp"] 중"""
    now = now or time.time()
    c, st = get(masked=False), state()
    out = []
    g, gs = c["git"], st.get("git") or {}
    if g["enabled"] and g["url"]:
        last = gs.get("try_ts") or 0
        wait = RETRY if gs.get("ok") is False else GIT_EVERY
        if _p("offsite.dirty").exists() and (gs.get("ok") is not False or now - last >= RETRY) or now - last >= wait:
            out.append("git")
    s, ss = c["sftp"], st.get("sftp") or {}
    if s["enabled"] and s["host"]:
        lt = time.localtime(now)
        today = time.strftime("%Y-%m-%d", lt)
        if lt.tm_hour >= s["hour"] and ss.get("ok_day") != today and now - (ss.get("try_ts") or 0) >= RETRY:
            out.append("sftp")
    return out


def run(kinds, notify=True):
    """kinds 를 차례로 보냄 → {kind: (ok, msg)}"""
    res = {}
    with _Lock():
        data = collect()
        for k in kinds:
            if k == "git":
                dirty = _p("offsite.dirty")
                mark = dirty.stat().st_mtime if dirty.exists() else None
                res[k] = _do(k, lambda: git_sync(data=data), notify)
                if res[k][0] and mark is not None and dirty.exists() and dirty.stat().st_mtime == mark:
                    dirty.unlink()
            elif k == "sftp":
                res[k] = _do(k, lambda: sftp_send(data=data), notify)
    return res


def tick():
    """감시 서비스 주기마다: 보낼 것이 있으면 뒤에서 (관제 수집을 막지 않게)"""
    kinds = due()
    if not kinds or not _TH_LOCK.acquire(blocking=False):
        return

    def go():
        try:
            for k, (ok, msg) in run(kinds).items():
                print(f"labkit-monitor: 바깥 보관 {k} {'ok' if ok else '실패'}: {msg}", flush=True)
        except Exception as e:
            print(f"labkit-monitor: 바깥 보관 {e}", flush=True)
        finally:
            _TH_LOCK.release()
    threading.Thread(target=go, daemon=True).start()


def run_now(kind):
    if kind not in ("git", "sftp", "all"):
        raise ValueError("git · sftp · all 중 하나")
    c = get(masked=False)
    kinds = [k for k in ("git", "sftp") if (kind in (k, "all")) and (c[k]["url"] if k == "git" else c[k]["host"])]
    if not kinds:
        raise ValueError("보낼 곳이 설정되지 않음")
    r = run(kinds, notify=False)
    return {k: {"ok": ok, "message": msg} for k, (ok, msg) in r.items()}


def test(kind):
    c = get(masked=False)
    try:
        return {"ok": True, "message": git_test(c["git"]) if kind == "git" else sftp_test(c["sftp"])}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def info():
    return {"config": get(), "state": state(), "public_key": public_key(),
            "pending": _p("offsite.dirty").exists(),
            "tools": {"git": bool(shutil.which("git")), "sftp": bool(shutil.which("sftp"))}}

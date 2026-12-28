"""포털 API — 플랫폼: 시스템 상태 · 감사 기록 · API 토큰 · 알림 · 백업/복원 · 업그레이드 · 포털 암호 · OpenAPI.
포털 요청 처리기(web.make_handler)가 이 믹스인을 상속한다."""
import os
import threading

from . import __version__
from .jobs import fabric_busy


class SystemRoutes:
    def system_get(self, p):
        import urllib.parse
        from . import system
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
        if p == "/api/openapi.json":
            from . import apidoc
            return self.send(200, apidoc.spec(__version__))
        if p == "/api/system/status":
            from .fabric import store
            return self.send(200, {**system.status(self.cfg, (store.secrets().get("pnet") or {}).get("url", "")),
                                   "version": __version__})
        if p == "/api/system/audit":
            return self.send(200, system.audit_list(int(q.get("limit") or 200), q.get("q", "")))
        if p == "/api/system/tokens":
            return self.send(200, system.token_list())
        if p == "/api/system/terminals":
            from . import webterm
            return self.send(200, webterm.listing())
        if p.startswith("/api/system/terminals/") and p.endswith(".txt"):
            from . import webterm
            return self.send(200, webterm.transcript(p.rsplit("/", 1)[1][:-4]), "text/plain; charset=utf-8")
        if p == "/api/system/notify":
            return self.send(200, {"config": system.notify_get(), "log": system.notify_log()})
        if p == "/api/system/backup":
            raise ValueError("백업은 암호를 넣어 POST /api/system/backup {\"passphrase\": …} 로 받습니다")
        if p == "/api/system/offsite":
            from . import offsite
            return self.send(200, offsite.info())
        if p == "/api/system/capture":
            from .fabric import capture
            return self.send(200, capture.settings())
        if p == "/api/system/password":
            from . import rbac
            return self.send(200, {**rbac.pw_info(getattr(self, "user", None) or "admin"), "user": getattr(self, "user", None)})
        if p == "/api/system/users":
            from . import rbac
            return self.send(200, {"users": rbac.users_list(), "roles": rbac.ROLES, "settings": rbac.settings()})
        if p == "/api/system/upgrade":
            return self.send(200, {**system.upgrade_status(), "version": __version__})
        return self.send(404, {"error": "없음"})

    # ---- 정기 리포트
    def report_get(self, p):
        from . import report
        parts = p.strip("/").split("/")
        if p == "/api/reports":
            return self.send(200, {"config": report.get(), "reports": report.listing()})
        if p == "/api/reports/config":
            return self.send(200, report.get())
        if len(parts) == 3:
            return self.send(200, report.page(parts[2]).encode(), "text/html; charset=utf-8",
                             {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})
        return self.send(404, {"error": "없음"})

    def report_post(self, p, b):
        from . import report
        parts = p.strip("/").split("/")
        if p == "/api/reports":
            m = report.make(b.get("period") or "daily", send=bool(b.get("send")))
            self._audit_body = {"note": f"리포트 만듦 {m['id']}"}
            return self.send(200, m)
        if p == "/api/reports/config":
            return self.send(200, report.put(b))
        if len(parts) == 4 and parts[3] == "delete":
            report.delete(parts[2])
            return self.send(200, {"ok": True})
        return self.send(404, {"error": "없음"})

    def passphrase(self, b):
        """잠근 백업 암호: JSON 은 본문 passphrase, 파일 올리기는 X-Labkit-Passphrase 머리글(URL 인코딩)"""
        import urllib.parse
        return b.get("passphrase") or urllib.parse.unquote(self.headers.get("X-Labkit-Passphrase", ""))

    def system_post(self, p, b):
        from . import system
        parts = p.strip("/").split("/")
        if p == "/api/system/backup":
            fn, data = system.backup_make(__version__, self.passphrase(b))
            self._audit_body = {"note": "컨트롤러 백업 받음 (암호로 잠금)"}
            return self.send(200, data, "application/octet-stream", {"Content-Disposition": f'attachment; filename="{fn}"'})
        if p == "/api/system/password":
            from . import rbac
            me = getattr(self, "user", None)
            if not me:
                raise ValueError("API 토큰으로는 암호를 바꿀 수 없습니다")
            cur = b.get("current_password", "")
            if not (self.portal.check_pw(cur) if me == rbac.ADMIN else rbac.check(me, cur)):
                raise ValueError("지금 암호가 다름")
            new = b.get("new_password", "")
            if new != b.get("new_password2", new):
                raise ValueError("새 암호 두 칸이 다름")
            if new == cur:
                raise ValueError("지금 암호와 같음")
            if me == rbac.ADMIN:
                system.portal_pass_set(new)
                self.portal.rotate()                             # 다른 곳에 열린 세션은 모두 끊김
            else:
                rbac.user_set(me, password=new)
            return self.send(200, {"ok": True, **rbac.pw_info(me)}, headers={"Set-Cookie": self.cookie()})
        if p == "/api/system/users":
            from . import rbac
            return self.send(200, rbac.user_add(b.get("name"), b.get("role", "viewer"), b.get("password", ""), b.get("fabrics")))
        if len(parts) == 5 and parts[2] == "users" and parts[4] in ("set", "delete"):
            from . import rbac
            if parts[4] == "delete":
                rbac.user_del(parts[3])
                return self.send(200, {"ok": True})
            return self.send(200, rbac.user_set(parts[3], role=b.get("role"), password=b.get("password"),
                                                disabled=b.get("disabled"), fabrics=b.get("fabrics")))
        if p == "/api/system/rbac":
            from . import rbac
            return self.send(200, rbac.settings_set(b))
        if p == "/api/system/tokens":
            return self.send(200, system.token_new(b.get("name"), b.get("role") or "operator"))
        if len(parts) == 5 and parts[2] == "tokens" and parts[4] == "delete":
            system.token_del(parts[3])
            return self.send(200, {"ok": True})
        if p == "/api/system/notify":
            return self.send(200, system.notify_set(b))
        if p in ("/api/system/capture", "/api/system/capture/test"):
            from .fabric import capture
            if p.endswith("/test"):
                try:
                    return self.send(200, capture.test())
                except Exception as e:
                    return self.send(200, {"ok": False, "message": str(e)})
            return self.send(200, capture.set_settings(b))
        if p in ("/api/system/offsite", "/api/system/offsite/test", "/api/system/offsite/run"):
            from . import offsite
            if p.endswith("/test"):
                return self.send(200, offsite.test(b.get("kind") or "git"))
            if p.endswith("/run"):
                r = offsite.run_now(b.get("kind") or "all")
                self._audit_body = {"note": "바깥 보관 지금 보내기 " + " · ".join(f"{k} {'ok' if v['ok'] else '실패'}" for k, v in r.items())}
                return self.send(200, {"result": r, **offsite.info()})
            return self.send(200, {**offsite.info(), "config": offsite.put(b)})
        if p == "/api/system/notify/test":
            r = system.notify("시험 알림", f"labkit {__version__} 에서 보낸 시험 알림입니다.", "warning", force=True)
            if not r:
                raise ValueError("보낼 곳이 없음 — 웹훅이나 메일을 먼저 설정하세요")
            return self.send(200, {"sent": r})
        if p == "/api/system/restore":
            if "_raw" not in b:
                raise ValueError("백업 파일(tar.gz)을 올리세요")
            if b.get("_raw") and fabric_busy():
                raise ValueError("패브릭 작업이 진행 중 — 끝난 뒤 복원하세요")
            man = system.backup_restore(b["_raw"], self.passphrase(b))
            threading.Timer(1.5, lambda: os._exit(0)).start()      # 포털을 새 설정으로 다시 띄움 (systemd 가 재시작)
            return self.send(200, {"ok": True, "manifest": man, "restart": True})
        if p == "/api/system/restore/inspect":
            if "_raw" not in b:
                raise ValueError("백업 파일(tar.gz)을 올리세요")
            return self.send(200, system.backup_inspect(b["_raw"], self.passphrase(b)))
        if p == "/api/system/upgrade/upload":
            if "_raw" not in b:
                raise ValueError("꾸러미(tar.gz)를 올리세요")
            return self.send(200, system.upgrade_stage(b["_raw"], __version__))
        if p in ("/api/system/upgrade/install", "/api/system/upgrade/rollback"):
            if fabric_busy():
                raise ValueError("패브릭 작업이 진행 중 — 끝난 뒤 업그레이드하세요 (서비스가 다시 시작됨)")
            return self.send(200, system.upgrade_request(parts[3]))
        return self.send(404, {"error": "없음"})

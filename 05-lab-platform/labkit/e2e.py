"""통합 시험: 돌고 있는 컨트롤러와 패브릭에 API 토큰으로 붙어 운영 흐름 한 바퀴를 돈다.

    LABKIT_TOKEN=lk_… python3 -m labkit.e2e https://<컨트롤러> <패브릭>

검증 → 준수 점검 → 임시 테넌트 추가 요청 → 승인(적용) → 준수 → 원래 의도로 되돌리는 요청 → 승인 → 준수 → 경로 분석.
장비 설정은 시험 테넌트 하나만 넣었다 뺀다. 중간에 실패해도 시험 테넌트가 남아 있으면 지우는 요청을 낸다.
"""
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

TENANT = "LKE2E"


class Client:
    def __init__(self, url, token, insecure=True):
        self.url, self.token = url.rstrip("/"), token
        self.ctx = ssl.create_default_context()
        if insecure:                       # 컨트롤러 인증서는 자체 CA — 시험에서는 확인을 끈다
            self.ctx.check_hostname, self.ctx.verify_mode = False, ssl.CERT_NONE

    def call(self, method, path, body=None, timeout=60):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self.ctx) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error")
            except ValueError:
                msg = ""
            raise RuntimeError(f"{method} {path} → {e.code} {msg}") from None

    def job(self, path, body=None, limit=3600):
        """작업을 걸고 끝날 때까지 기다린다. 결과(dict)를 돌려준다"""
        j = self.call("POST", path, body or {})
        t0 = time.time()
        while time.time() - t0 < limit:
            time.sleep(5)
            x = self.call("GET", f"/api/jobs/{j['id']}")
            if x["state"] != "running":
                if x["state"] != "done":
                    raise RuntimeError(f"작업 {j['id']} {x['state']}: {(x.get('log') or [''])[-1]}")
                return x.get("result") or {}
        raise RuntimeError(f"작업 {j['id']} 시간 초과")


def free_values(c, fab, tenants):
    """시험 테넌트 값: 패브릭 자원 풀에서 다음 빈 값(포털 자원 화면과 같은 계산), 서브넷은 겹치지 않는 192.168.x"""
    nxt = {p["pool"]: p["next"] for p in c.call("GET", f"/api/fabric/{fab}/resources")["pools"]}
    nets = {v.get("gateway", "").split(".")[2] for t in tenants for v in t.get("vlans", []) if v.get("gateway", "").count(".") == 3}
    net = next(n for n in range(239, 250) if str(n) not in nets)
    return {"name": TENANT, "l3vni": nxt["l3vni"][0], "l3vlan": nxt["l3vlan"][0],
            "vlans": [{"id": nxt["vlan"][-1], "vni": nxt["l2vni"][0], "gateway": f"192.168.{net}.1/24"}]}


def run(c, fab, say=print):
    res, t_all = [], time.time()

    def step(name, fn):
        t0 = time.time()
        try:
            detail = fn() or ""
            res.append((name, True, detail, time.time() - t0))
            say(f"  통과  {name} ({time.time() - t0:.0f}초) {detail}")
        except Exception as e:
            res.append((name, False, str(e), time.time() - t0))
            say(f"  실패  {name} ({time.time() - t0:.0f}초) {e}")
            raise

    def apply_tenants(tenants, note):
        pv = c.job(f"/api/fabric/{fab}/tenants/preview", {"tenants": tenants, "note": note})
        if not pv.get("request"):
            raise RuntimeError("변경 요청이 안 생김")
        lines = sum(len(x["add"]) + len(x["delete"]) for x in pv["devices"].values())
        rq = next(r for r in c.call("GET", f"/api/fabric/{fab}/requests") if r["id"] == pv["request"])
        if rq["status"] != "pending":
            raise RuntimeError(f"요청 상태 {rq['status']}")
        ap = c.job(f"/api/fabric/{fab}/requests/{pv['request']}/approve", {})
        st = next(r for r in c.call("GET", f"/api/fabric/{fab}/requests") if r["id"] == pv["request"])["status"]
        if st != "applied":
            raise RuntimeError(f"승인 뒤 요청 상태 {st}")
        return f"요청 {pv['request']} · 장비 {len(pv['devices'])}대 {lines}줄 · 백업 {ap.get('backup') or '-'}"

    def compliant():
        r = c.job(f"/api/fabric/{fab}/check")
        if not r.get("compliant"):
            bad = [d for d, x in r["devices"].items() if not x["ok"]]
            raise RuntimeError("차이 있음: " + ", ".join(bad))
        return f"{len(r['devices'])}대 준수"

    say(f"labkit 통합 시험 — {c.url} · 패브릭 {fab}")
    st = c.call("GET", "/api/system/status")
    say(f"  컨트롤러 labkit {st.get('version')}")
    info = c.call("GET", f"/api/fabric/{fab}")
    base = info["raw"].get("tenants") or []
    if any(t["name"] == TENANT for t in base):
        raise RuntimeError(f"시험 테넌트 {TENANT} 이(가) 이미 있음 — 지난 시험이 남긴 것. 먼저 빼세요")
    if info.get("pending_requests"):
        say(f"  주의: 승인 대기 요청 {info['pending_requests']}건 — 시험은 따로 요청을 만든다")
    extra = free_values(c, fab, base)
    added = False
    try:
        step("검증 (언더레이 · 오버레이 · 테넌트 · 호스트)", lambda: c.job(f"/api/fabric/{fab}/verify") and "")
        step("준수 점검 (시작)", compliant)
        step(f"테넌트 {TENANT} 추가 요청 → 승인", lambda: apply_tenants(base + [extra], "통합 시험: 임시 테넌트 추가"))
        added = True

        def has_tenant():
            names = [t["name"] for t in c.call("GET", f"/api/fabric/{fab}")["raw"].get("tenants") or []]
            if TENANT not in names:
                raise RuntimeError("의도에 시험 테넌트가 없음")
            return f"VLAN {extra['vlans'][0]['id']} · VNI {extra['vlans'][0]['vni']} · L3VNI {extra['l3vni']}"
        step("의도에 반영됨", has_tenant)
        step("준수 점검 (추가 뒤)", compliant)
        step(f"테넌트 {TENANT} 빼기 요청 → 승인", lambda: apply_tenants(base, "통합 시험: 임시 테넌트 빼기"))
        added = False
        step("준수 점검 (원복 뒤)", compliant)
        hosts = info.get("hosts") or []
        if len(hosts) >= 2:
            a, b = hosts[0]["name"], hosts[1]["name"]
            step(f"경로 분석 {a} → {b}", lambda: (lambda r: f"{r.get('verdict')} · {r.get('kind', '')}")(
                c.call("POST", f"/api/fabric/{fab}/path", {"src": a, "dst": b})))
    except Exception:
        if added:
            say(f"  정리: 시험 테넌트 {TENANT} 빼기")
            try:
                apply_tenants(base, "통합 시험 정리: 임시 테넌트 빼기")
            except Exception as e:
                say(f"  정리 실패: {e} — 포털에서 직접 빼세요")
    ok = all(x[1] for x in res)
    say(f"{'통과' if ok else '실패'} — {sum(x[1] for x in res)}/{len(res)}단계 · {time.time() - t_all:.0f}초")
    return ok, res


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or not os.environ.get("LABKIT_TOKEN"):
        print(__doc__.strip())
        return 2
    ok, _ = run(Client(argv[0], os.environ["LABKIT_TOKEN"]), argv[1])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

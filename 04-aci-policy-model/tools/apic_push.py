#!/usr/bin/env python
"""8-6 같은 정책을 진짜 APIC(ACI) 에 REST 로 배포 · 확인 · 삭제.

기본은 미리 보기(dry-run) — 보낼 JSON 과 객체 수만 보여 준다.
DevNet Sandbox 주소·계정은 Sandbox 를 열면 나온다 (12/23 기준 옛 주소 sandboxapicdc.cisco.com 응답 없음, 지금 주소 미확인).

사용:
  python tools/apic_push.py                         # 미리 보기 (out/apic/polUni.json)
  APIC_URL=https://<apic> APIC_USER=... APIC_PASS=... python tools/apic_push.py --apply [--tenant TN-3TIER]
  ... --verify     : APIC 에서 EPG · 계약 · 필터를 다시 읽어 정책과 비교
  ... --delete     : LAB8- 테넌트 삭제
공유 Sandbox 에서는 다른 사람 객체와 겹치지 않게 테넌트 이름 앞에 LAB8- 를 붙인다.
"""
import http.cookiejar
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402
import render_apic as RA  # noqa: E402


class Apic:
    def __init__(self, url, user, pwd):
        self.url = url.rstrip("/")
        self._cred = (user, pwd)
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
                                              urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
        for i in range(4):  # 공용 Sandbox 는 짧은 간격 로그인을 가끔 400 으로 거절 (12/25) → 잠깐 쉬고 다시
            try:
                self.post("/api/aaaLogin.json", {"aaaUser": {"attributes": {"name": user, "pwd": pwd}}})
                break
            except urllib.error.HTTPError:
                if i == 3:
                    raise
                time.sleep(3 * (i + 1))

    def post(self, path, body):
        req = urllib.request.Request(self.url + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        return json.load(self.op.open(req, timeout=30))

    def get(self, path):
        for i in range(4):  # 공용 Sandbox 는 가끔 SSL 핸드셰이크가 늦음 (12/25) → 다시 (읽기만, 쓰기는 한 번)
            try:
                return json.load(self.op.open(self.url + path, timeout=30))
            except urllib.error.HTTPError as ex:
                if ex.code == 403 and i < 3:  # 로그인 세션 만료 (기본 600초, 8-34 에서 겪음) → 다시 로그인
                    u, p = self._cred
                    self.post("/api/aaaLogin.json", {"aaaUser": {"attributes": {"name": u, "pwd": p}}})
                    continue
                raise
            except OSError:
                if i == 3:
                    raise
                time.sleep(2)


def verify(api, m, tenants):
    """APIC 에서 다시 읽어 정책과 비교 → 차이 목록"""
    diffs = []
    for t in tenants:
        name = RA.PREFIX + t
        r = api.get(f"/api/mo/uni/tn-{name}.json?query-target=subtree"
                    "&target-subtree-class=fvAEPg,vzBrCP,vzFilter,fvRsCons,fvRsProv,fvBD")
        got = {}
        for o in r.get("imdata", []):
            for cls, body in o.items():
                got.setdefault(cls, set()).add(body["attributes"].get("name") or body["attributes"].get("tnVzBrCPName")
                                               + "@" + body["attributes"]["dn"].split("/epg-")[-1].split("/")[0])
        tp = m.pol[t]
        flt = {ch["vzFilter"]["attributes"]["name"] for ch in RA.tenant(m, t)["fvTenant"]["children"] if "vzFilter" in ch}
        want = {"fvAEPg": set(tp.get("epgs") or {}), "vzBrCP": {c["name"] for c in tp.get("contracts") or []},
                "vzFilter": flt, "fvBD": set(m.nets(t))}
        for cls, w in want.items():
            g = got.get(cls, set())
            if w - g:
                diffs.append(f"{name} {cls} 없음: {sorted(w - g)}")
            if g - w:
                diffs.append(f"{name} {cls} 남는 것: {sorted(g - w)}")
        print(f"{name}: EPG {len(got.get('fvAEPg', []))} · 계약 {len(got.get('vzBrCP', []))} · 필터 {len(got.get('vzFilter', []))}"
              f" · BD {len(got.get('fvBD', []))} · 연결 cons {len(got.get('fvRsCons', []))}/prov {len(got.get('fvRsProv', []))}")
    return diffs


def main():
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    E, _ = M.validate(m)
    if E:
        raise SystemExit("\n".join(E))
    tenants = [sys.argv[sys.argv.index("--tenant") + 1]] if "--tenant" in sys.argv else list(m.pol)
    delete = "--delete" in sys.argv
    body = RA.payload(m, tenants, delete=delete)
    os.makedirs(os.path.join(LAB8, "out", "apic"), exist_ok=True)
    json.dump(body, open(os.path.join(LAB8, "out", "apic", "polUni.json"), "w"), ensure_ascii=False, indent=1)
    if not any(a in sys.argv for a in ("--apply", "--verify", "--delete")):
        print(json.dumps(body, ensure_ascii=False, indent=1)[:3000], "\n...")
        print("객체 수:", RA.count(body))
        print("미리 보기만 함. 보내려면 APIC_URL · APIC_USER · APIC_PASS 와 --apply")
        return
    url, user, pwd = os.environ.get("APIC_URL"), os.environ.get("APIC_USER"), os.environ.get("APIC_PASS")
    if not (url and user and pwd):
        raise SystemExit("APIC_URL · APIC_USER · APIC_PASS 환경 변수가 필요함")
    api = Apic(url, user, pwd)
    if "--apply" in sys.argv or delete:
        r = api.post("/api/mo/uni.json", body)
        print("APIC 응답:", json.dumps(r)[:300])
    if "--verify" in sys.argv or "--apply" in sys.argv:
        d = verify(api, m, tenants)
        print("\n".join(d) if d else "정책과 APIC 객체 일치")


if __name__ == "__main__":
    main()

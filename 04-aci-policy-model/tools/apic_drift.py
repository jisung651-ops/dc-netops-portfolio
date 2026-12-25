#!/usr/bin/env python
"""8-6 B: 진짜 APIC 에서 '누가 GUI 로 바꾼 것' 찾기 · 되돌리기 (드리프트).

1. policy/aci.yml 을 APIC 에 올리고, 바로 테넌트 객체 전체(설정 속성만)를 읽어 기준으로 삼는다
   (방금 정책대로 올린 상태 = 정책의 APIC 표현).
2. 다른 세션(= GUI 사용자 대신)이 몰래 바꾼다: 필터에 포트 추가 / 계약에서 필터 빼기 / 포트 범위 넓히기.
3. 감시자가 2초마다 다시 읽어 기준과 비교 → 찾은 시간.
4. 되돌리기: 정책 다시 POST (빠진 것 · 바뀐 것) + 남는 객체 DELETE → 기준과 같아질 때까지 시간.

사용: APIC_URL=... APIC_USER=... APIC_PASS=... python tools/apic_drift.py [--keep]
"""
import json
import os
import queue
import ssl
import threading
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import apic_push as P  # noqa: E402
import model as M  # noqa: E402
import render_apic as RA  # noqa: E402

SKIP = {"childAction", "status", "modTs", "uid", "userdom", "lcOwn", "monPolDn", "extMngdBy", "annotation",
        "configIssues", "rn", "dn", "nameAlias", "ownerKey", "ownerTag", "triggerSt", "forceResolve", "rType",
        "state", "stateQual", "tCl", "tType", "tDn", "tContextDn", "tRn"}
T = "LAB8-TN-3TIER"


def snapshot(api, tenants):
    """테넌트 아래 모든 객체 → {dn: (클래스, 설정 속성)}"""
    out = {}
    for t in tenants:
        for i in range(4):  # 공용 Sandbox 는 가끔 SSL 핸드셰이크가 늦음 (12/25) → 다시
            try:
                r = api.get(f"/api/mo/uni/tn-{RA.PREFIX}{t}.json?query-target=subtree&rsp-prop-include=config-only")
                break
            except OSError:
                if i == 3:
                    raise
                time.sleep(2)
        for o in r.get("imdata", []):
            for cls, body in o.items():
                a = body["attributes"]
                out[a["dn"]] = (cls, tuple(sorted((k, v) for k, v in a.items() if k not in SKIP)))
    return out


def diff(base, now):
    miss = sorted(set(base) - set(now))
    extra = sorted(set(now) - set(base))
    chg = []
    for dn in sorted(set(base) & set(now)):
        if base[dn] != now[dn]:
            b, n = dict(base[dn][1]), dict(now[dn][1])
            chg.append((dn, {k: (b.get(k), n.get(k)) for k in set(b) | set(n) if b.get(k) != n.get(k)}))
    return miss, extra, chg


def short(dn):
    return dn.replace(f"uni/tn-{T}/", "")


def delete(api, dn):
    api.op.open(urllib.request.Request(f"{api.url}/api/mo/{dn}.json", method="DELETE"), timeout=30)


class Watch:
    """APIC 웹소켓 구독: 테넌트 아래 객체가 생기거나 바뀌거나 지워지면 APIC 가 바로 밀어 줌"""
    def __init__(self, api, tenants):
        import websocket
        tok = api.get("/api/aaaRefresh.json")["imdata"][0]["aaaLogin"]["attributes"]["token"]
        self.ws = websocket.create_connection(api.url.replace("https://", "wss://") + "/socket" + tok,
                                              sslopt={"cert_reqs": ssl.CERT_NONE}, timeout=None)
        self.api, self.q, self.ids = api, queue.Queue(), []
        for t in tenants:
            r = api.get(f"/api/mo/uni/tn-{RA.PREFIX}{t}.json?query-target=subtree&subscription=yes")
            self.ids.append(r["subscriptionId"])
        threading.Thread(target=self._rx, daemon=True).start()
        threading.Thread(target=self._refresh, daemon=True).start()

    def _rx(self):
        while True:
            try:
                msg = json.loads(self.ws.recv())
            except Exception:
                return
            for o in msg.get("imdata", []):
                for cls, body in o.items():
                    self.q.put((time.time(), cls, body["attributes"].get("dn", ""), body["attributes"].get("status", "")))

    def _refresh(self):  # 구독은 60초마다 갱신해야 유지됨
        while True:
            time.sleep(45)
            for i in self.ids:
                try:
                    self.api.get(f"/api/subscriptionRefresh.json?id={i}")
                except Exception:
                    pass

    def drain(self, wait=0.0):
        time.sleep(wait)
        while not self.q.empty():
            self.q.get_nowait()


def sync(name):
    """시연 녹화용: DEMO_SYNC=폴더 이면 <이름>.done 을 쓰고 <이름>.go 를 기다림"""
    d = os.environ.get("DEMO_SYNC")
    if not d:
        return
    open(os.path.join(d, name + ".done"), "w").close()
    while not os.path.exists(os.path.join(d, name + ".go")):
        time.sleep(0.3)


def main():
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    tenants = list(m.pol)
    env = os.environ
    api = P.Apic(env["APIC_URL"], env["APIC_USER"], env["APIC_PASS"])   # 감시 · 되돌리기
    gui = P.Apic(env["APIC_URL"], env["APIC_USER"], env["APIC_PASS"])   # 몰래 바꾸는 사람 (다른 세션)
    api.post("/api/mo/uni.json", RA.payload(m, tenants))
    time.sleep(3)
    base = snapshot(api, tenants)
    print(f"기준: 객체 {len(base)}개 (테넌트 {len(tenants)})")
    flt = f"uni/tn-{T}/flt-app-api"
    e8080 = next(dn for dn, (c, _) in base.items() if c == "vzEntry" and dn.startswith(flt + "/"))
    drifts = [
        ("필터에 포트 추가", "web → app 에 ssh 도 열림",
         lambda: gui.post(f"/api/mo/{flt}.json", {"vzEntry": {"attributes": {"name": "tcp-22", "etherT": "ip", "prot": "tcp",
                                                                         "dFromPort": "22", "dToPort": "22"}}})),
        ("계약에서 필터 빼기", "app → db mysql 끊김 (장애)",
         lambda: delete(gui, f"uni/tn-{T}/brc-app-to-db/subj-subj/rssubjFiltAtt-mysql")),
        ("포트 범위 넓히기", "8080 → 8080~9000 (조용히 더 열림)",
         lambda: gui.post(f"/api/mo/{e8080}.json", {"vzEntry": {"attributes": {"dToPort": "9000"}}})),
    ]
    rows, detail, evt = [], [], []
    watch = Watch(api, tenants) if "--ws" in sys.argv else None
    if watch:
        print("웹소켓 구독:", watch.ids)
    hold = float(os.environ.get("DRIFT_HOLD", "0"))  # 시연: 찾은 뒤 되돌리기 전 잠깐 멈춤 (화면에서 보이게, 시간 측정엔 안 들어감)
    for i, (name, effect, fn) in enumerate(drifts, 1):
        sync(f"pre{i}")
        if watch:
            watch.drain()
        print(f"\n━━ {i}. 다른 세션이 몰래 바꿈: {name} ({effect})")
        t0 = time.time()  # 바꾸는 요청 보내기 직전부터
        fn()
        if watch:  # 알림 기다림 → 알림 온 테넌트만 다시 읽어 비교
            te, cls, dn, st = watch.q.get(timeout=60)
            t_evt = te - t0
            print(f"  [알림] {t_evt:.2f}초  웹소켓: {cls} {st}  {short(dn)}")
            tn = dn.split("/")[1][3:] if dn.startswith("uni/tn-") else None
            scope = [t for t in tenants if RA.PREFIX + t == tn] or tenants
            pre = tuple(f"uni/tn-{RA.PREFIX}{t}" for t in scope)
            bsub = {k: v for k, v in base.items() if k.startswith(pre)}
            miss, extra, chg = diff(bsub, snapshot(api, scope))
            evt.append(f"{cls} {st} {t_evt:.2f}초")
        else:
            while True:  # 감시: 2초마다
                time.sleep(2)
                miss, extra, chg = diff(base, snapshot(api, tenants))
                if miss or extra or chg or time.time() - t0 > 60:
                    break
        t_det = time.time() - t0
        found = [f"빠짐 `{short(d)}`" for d in miss] + [f"추가 `{short(d)}`" for d in extra] + \
                [f"바뀜 `{short(d)}` " + ", ".join(f"{k} {a}→{b}" for k, (a, b) in c.items()) for d, c in chg]
        for f in found:
            print(f"  [찾음] {t_det:.1f}초  기준과 다름: {f.replace('`', '')}")
        if hold:
            time.sleep(hold)
        print("  [되돌림] 정책 다시 POST + 기준에 없는 객체 DELETE ...")
        t1 = time.time()
        api.post("/api/mo/uni.json", RA.payload(m, tenants))      # 빠진 것 · 바뀐 것
        for d in sorted(extra, key=len):                           # 남는 것 (위에서부터)
            if any(d.startswith(x + "/") for x in extra if x != d):
                continue
            delete(api, d)
        vt, vb = (scope, bsub) if watch else (tenants, base)
        while True:
            left = diff(vb, snapshot(api, vt))
            if not any(left) or time.time() - t1 > 60:
                break
            time.sleep(1)
        t_fix = time.time() - t1
        if watch:
            watch.drain(1.5)  # 되돌리면서 생긴 알림은 버림
        print(f"  [되돌림] {t_fix:.1f}초  기준과 같아짐 (정책과 일치)")
        rows.append(f"| {name} | {effect} | {'<br>'.join(found)} | " + (f"{evt[-1].split()[-1]} | " if watch else "")
                    + f"{t_det:.1f}초 | {t_fix:.1f}초 |")
        detail.append(dict(drift=name, found=found, detect_s=round(t_det, 1), restore_s=round(t_fix, 1), event=evt[-1] if watch else None))

    final = diff(base, snapshot(api, tenants))
    L = ["# 8-6 B 드리프트: GUI 로 몰래 바꾼 것 찾기 · 되돌리기 (진짜 APIC)" + (" — 웹소켓 구독" if watch else ""), "",
         "| 항목 | 값 |", "|---|---|",
         f"| 기준 | `policy/aci.yml` 을 올린 직후 테넌트 3개 객체 {len(base)}개 (설정 속성만) |",
         "| 몰래 바꾸는 쪽 | 다른 로그인 세션 (GUI 사용자 대신 REST) |",
         ("| 감시 | APIC 웹소켓 구독(테넌트 3개 subtree) → 알림이 오면 그 테넌트만 다시 읽어 기준과 비교 |" if watch else
          "| 감시 | 2초마다 다시 읽어 기준과 비교 (dn · 클래스 · 설정 속성) |"),
         "| 되돌리기 | 정책 다시 POST (빠진 것 · 바뀐 것) + 기준에 없는 객체 DELETE |",
         f"| 끝 상태 | {'기준과 같음' if not any(final) else '차이 남음: ' + str(final)} |", "",
         ("| 바꾼 것 | 효과 | 감시가 찾은 내용 | 알림 도착 | 찾음(내용 확인까지) | 되돌림 |" if watch else
          "| 바꾼 것 | 효과 | 감시가 찾은 내용 | 찾음 | 되돌림 |"),
         "|---|---|---|---|---|---|" if watch else "|---|---|---|---|---|"] + rows + ["",
         "## 읽는 법", "",
         "- 기존 `apic_push.py --verify` 는 EPG · 계약 · 필터 **이름**만 비교 → 위 3가지 중 '포트 추가 · 범위 넓히기'는 못 잡는다.",
         "  드리프트 감시는 속성까지 비교해서 셋 다 잡는다.",
         "- 정책 POST 만으로는 '추가된 객체'(tcp-22 항목)가 안 지워진다 (APIC POST 는 합치기). 그래서 남는 객체는 따로 DELETE.",
         *(["- 웹소켓: APIC 가 바뀐 객체를 바로 밀어 준다 (알림 도착 = 바꾸는 요청을 보낸 뒤 그 REST 응답과 거의 같은 때).",
            "  찾음 시간은 거의 '그 테넌트 하나 다시 읽기'(약 1.5~2초)다. 2초 감시(apic_drift.md)는 대기 + 3개 다시 읽기라 약 7초."]
           if watch else []),
         "- 찾음 시간 ≈ 2초 대기 + 테넌트 3개 다시 읽기(공용 Sandbox 에서 약 5초). 즉시 알림이 필요하면 APIC 웹소켓 구독으로 바꿀 수 있다."]
    if os.environ.get("DEMO_SYNC"):  # 시연: 결과 파일은 안 덮고 요약만
        h = next(i for i, x in enumerate(L) if x.startswith("| 바꾼 것"))
        print("\n━━ 정리\n" + "\n".join([L[8]] + L[h:h + 2 + len(rows)]))
        sync("end")
    else:
        open(os.path.join(LAB8, "out", "apic_drift_ws.md" if watch else "apic_drift.md"), "w").write("\n".join(L) + "\n")
        json.dump(dict(objects=len(base), drifts=detail, final_clean=not any(final)),
                  open(os.path.join(LAB8, "out", "apic_drift_ws.json" if watch else "apic_drift.json"), "w"), ensure_ascii=False, indent=1)
        print("\n".join(L))
    if "--keep" not in sys.argv:
        r = api.post("/api/mo/uni.json", RA.payload(m, tenants, delete=True))
        print("정리(테넌트 삭제):", json.dumps(r)[:80])


if __name__ == "__main__":
    main()

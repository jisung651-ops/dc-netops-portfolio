"""포털 화면용 자료 (읽기만): 관제 · 실시간 토폴로지 · PNET 이미지 · 이미지/교체 화면 · 사전 점검"""
import json
import time
from pathlib import Path

from .jobs import JOBS, fabric_busy

STATIC = Path(__file__).resolve().parent / "static"
GRAFANA, PROMETHEUS, COLLECTOR = ("127.0.0.1", 3000), ("127.0.0.1", 9090), ("127.0.0.1", 9108)
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "cookie", "authorization", "content-length"}


def local_get(addr, path, timeout=10):
    """컨트롤러 안 서비스(수집기·Prometheus)에서 JSON 읽기"""
    import http.client
    c = http.client.HTTPConnection(*addr, timeout=timeout)
    try:
        c.request("GET", path)
        r = c.getresponse()
        return json.loads(r.read() or b"null")
    finally:
        c.close()


def monitor_view(what):
    """사건(경보 묶음) · 데이터 상태. 수집기 · Prometheus 가 없으면 빈 값"""
    from . import ops
    from .fabric import policy

    def get(addr, path, default):
        try:
            return local_get(addr, path)
        except (OSError, ValueError):
            return default
    logs = get(COLLECTOR, "/logs?limit=2000", [])
    if what == "incidents":
        al = (get(PROMETHEUS, "/api/v1/alerts", {}).get("data") or {}).get("alerts") or []
        return ops.incidents(al, logs)
    state = get(COLLECTOR, "/state", {})
    targets = (get(PROMETHEUS, "/api/v1/targets", {}).get("data") or {}).get("activeTargets") or []
    hist = {f: policy.history(f, 300) for f in state if not f.startswith("_")}
    import urllib.parse
    g = get(PROMETHEUS, "/api/v1/query?query=" + urllib.parse.quote(
        "count by (fabric, device) (gnmi_interfaces_interface_state_counters_in_octets)"), None)
    gnmi = None if g is None else {(r["metric"].get("fabric"), r["metric"].get("device"))
                                   for r in (g.get("data") or {}).get("result") or []}
    q = ops.quality(state, targets, hist, logs, gnmi=gnmi)
    q["collector"] = bool(state) or get(COLLECTOR, "/state", None) is not None
    q["prometheus"] = bool(targets)
    return q


def live_view(name):
    """실시간 토폴로지: 수집기 상태(30초) + gNMI 사용률(10초 수집, 30초 평균). gNMI 가 있으면 그 값을 쓴다"""
    import urllib.parse
    try:
        st = (local_get(COLLECTOR, "/state") or {}).get(name) or {}
    except (OSError, ValueError):
        st = {}
    g = {}
    for d in ("in", "out"):
        q = f'rate(gnmi_interfaces_interface_state_counters_{d}_octets{{fabric="{name}"}}[30s])*8'
        try:
            res = ((local_get(PROMETHEUS, "/api/v1/query?query=" + urllib.parse.quote(q)) or {}).get("data") or {}).get("result") or []
        except (OSError, ValueError):
            res = []
        for r in res:
            m = r["metric"]
            g.setdefault((m.get("device"), m.get("interface")), {})[d] = round(float(r["value"][1]))
    out = {}
    for dn, dv in (st.get("devices") or {}).items():
        ifs = {}
        for n, i in (dv.get("ifaces") or {}).items():
            x = g.get((dn, n))
            ifs[n] = {"up": i["up"], "kind": i["kind"], "peer": i["peer"],
                      "in": (x or {}).get("in", i.get("bps_in")), "out": (x or {}).get("out", i.get("bps_out")),
                      "src": "gnmi" if x else "api"}
        out[dn] = {"up": dv.get("up"), "cpu": dv.get("cpu"), "mem": dv.get("mem"), "error": dv.get("error"),
                   "bgp": dv.get("bgp") or {}, "evpn": dv.get("evpn") or {}, "vteps": dv.get("vteps"), "ifaces": ifs}
    return {"time": st.get("time"), "devices": out, "gnmi": bool(g), "endpoints": st.get("endpoints") or {}}


_AVAIL = {"t": 0, "images": None}


def pnet_images(fresh=False):
    """PNET 에 있는 이미지 (5분 기억). 패브릭 작업 중엔 PNET 에 로그인하지 않는다 — 같은 계정 세션이 끊긴다"""
    from .fabric import platforms, store
    from .fabric.pnet import Pnet
    from .fabric.deploy import PNET_LOCK
    if _AVAIL["images"] is not None and (PNET_LOCK.locked() or (not fresh and time.time() - _AVAIL["t"] < 300)):
        return _AVAIL["images"]
    if not PNET_LOCK.acquire(blocking=False):            # 작업이 PNET 을 쓰는 중 — 로그인하면 그 세션이 끊김
        return None
    try:
        return _pnet_images_now(store, platforms, Pnet)
    finally:
        PNET_LOCK.release()


def _pnet_images_now(store, platforms, Pnet):
    s = store.secrets().get("pnet") or {}
    if not s.get("url"):
        return None
    pn = Pnet(s["url"], s["user"], s["password"])
    pn.login()
    avail = set()
    for pf in platforms.PLATFORMS.values():
        avail |= set(pn.images(pf.template))
    _AVAIL.update(t=time.time(), images=sorted(avail))
    return _AVAIL["images"]


def _dev_state(fab, dev):
    """API 로 장비 상태 하나 (닿지 않으면 None, 콘솔로 넘어가지 않음)"""
    from .fabric import api, snapshot
    try:
        c = api.client(fab, dev)
        return snapshot.device_state(fab, dev, c) if c.reachable() else None
    except Exception:
        return None


def images_view(name):
    """장비별 지금 이미지·버전 · 바꿀 수 있는 이미지(같은 제조사) · 교체 이력"""
    from .fabric import platforms, policy, snapshot, store
    fab, _ = store.load(name)
    try:
        avail = pnet_images()
    except Exception:
        avail = None
    snaps = snapshot.snapshots(name, 1)
    last = snapshot.load(name, snaps[0]["id"]) if snaps else {"devices": {}, "time": None}
    rows = []
    for d in fab.devices:
        opts = [{"image": i, "status": platforms.status(i, d.role)}
                for i in (avail or list(platforms.COMPAT)) if i.startswith(d.platform.prefix)]
        rows.append({"name": d.name, "role": d.role, "platform": d.platform.label, "image": d.image,
                     "status": platforms.status(d.image, d.role),
                     "version": (last["devices"].get(d.name) or {}).get("version") or "", "options": opts})
    hist = [h for h in policy.history(name, 300) if h.get("action") in ("image", "rma")]
    return {"devices": rows, "pnet": avail is not None, "version_time": last.get("time"), "history": hist[:30],
            "busy": fabric_busy()}


def precheck_view(name, device, image=None, live=True):
    from concurrent.futures import ThreadPoolExecutor
    from .fabric import lifecycle, store
    fab, _ = store.load(name)
    try:
        avail = pnet_images(fresh=not live)
    except Exception:
        avail = None
    state = peers = None
    d = fab.device(device or "")
    if live and d:
        with ThreadPoolExecutor(max_workers=len(fab.devices)) as ex:
            got = dict(zip([x.name for x in fab.devices], ex.map(lambda x: _dev_state(fab, x), fab.devices)))
        state = got.pop(d.name)
        peers = {k: v for k, v in got.items() if v}
    r = lifecycle.precheck(fab, device or "", image, avail, state, peers)
    if fabric_busy(fab.name):
        r["checks"].append({"item": "다른 작업", "level": "bad", "detail": "이 패브릭에 작업이 진행 중"})
        r["ok"] = False
    return r


def pnet_kicked(url, user):
    """PNET 세션이 끊겨 다시 로그인함: 기록하고, 돌고 있는 패브릭 작업 로그에도 남긴다.
    같은 계정을 사람(웹)이나 다른 컨트롤러가 함께 쓰면 서로 끊는다 — 화면이 이 기록으로 경고한다"""
    from . import system
    f = system.root() / "pnet_kicks.json"
    try:
        ks = json.loads(f.read_text())
    except (OSError, ValueError):
        ks = []
    ks = [t for t in ks if time.time() - t < 7 * 86400][-49:] + [time.time()]
    f.write_text(json.dumps(ks))
    for j in list(JOBS.values()):
        if j.kind.startswith("fabric.") and j.state == "running":
            j.say(f"PNET 세션이 끊겨 다시 로그인함 ({user}) — 같은 계정을 다른 곳에서 쓰는 중일 수 있음")


def pnet_kicks(hours=24):
    from . import system
    try:
        ks = json.loads((system.root() / "pnet_kicks.json").read_text())
    except (OSError, ValueError):
        return 0
    return sum(1 for t in ks if time.time() - t < hours * 3600)

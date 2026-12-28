"""관제 수집기: 패브릭 장비를 관리망 API 로 주기적으로 읽어 Prometheus 지표와 포털용 상태로 낸다.

  python3 -m labkit.monitor [--listen 127.0.0.1:9108] [--interval 30]
    /metrics   Prometheus 지표 (컨트롤러 안의 Prometheus 가 긁어 감)
    /state     패브릭·장비별 마지막 상태 (포털 토폴로지 색·장비 표)
    /logs      장비 syslog (UDP 514 로 받음) ?fabric=&device=&sev=&limit=
  한 시간마다 running-config 를 읽어 바뀐 장비만 백업 (oxidized 방식)

장비마다 읽는 것: API 응답, 언더레이·EVPN BGP 이웃, 원격 VTEP, 패브릭·호스트 포트 상태와 바이트,
CPU·메모리. 준수 점검 결과는 변경 기록(changes.jsonl)의 마지막 점검에서 가져온다.
"""
import argparse
import collections
import json
import re
import socket
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import offsite, report
from .fabric import api, endpoints, policy, snapshot, store, verify
from .fabric.term import ConfigError

INTERVAL = 30
BACKUP_EVERY = 3600
CHECK_EVERY = 300           # 준수 점검 주기 (결과가 바뀔 때만 이력에 남김)
ENDPOINT_EVERY = 60         # 엔드포인트(MAC · ARP) 수집 주기
SEV = ("emerg", "alert", "crit", "err", "warning", "notice", "info", "debug")
PRI = re.compile(r"^<(\d{1,3})>\s*")
CMDS = {
    "nxos": {"bgp": "show bgp ipv4 unicast summary", "evpn": "show bgp l2vpn evpn summary",
             "vtep": "show nve peers", "ifaces": "show interface", "sys": "show system resources"},
    "eos": {"bgp": "show ip bgp summary", "evpn": "show bgp evpn summary",
            "vtep": "show vxlan vtep", "ifaces": "show interfaces", "sys": "show processes top once"},
}


def _num(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _rows(j, table, row):
    """NX-OS JSON 의 TABLE_x.ROW_x (하나면 dict, 여럿이면 list)"""
    r = ((j or {}).get(table) or {}).get(row) or []
    return r if isinstance(r, list) else [r]


def parse_ifaces(platform, j, want):
    """{이름: {"up": bool, "in": 바이트, "out": 바이트}} — want 에 있는 포트만"""
    out = {}
    if platform == "nxos":
        for r in _rows(j, "TABLE_interface", "ROW_interface"):
            n = r.get("interface", "")
            if n in want:
                out[n] = {"up": str(r.get("state", "")).lower() == "up",
                          "in": _num(r.get("eth_inbytes")), "out": _num(r.get("eth_outbytes"))}
    else:
        for n, r in ((j or {}).get("interfaces") or {}).items():
            if n in want:
                c = r.get("interfaceCounters") or {}
                out[n] = {"up": r.get("lineProtocolStatus") == "up",
                          "in": _num(c.get("inOctets")), "out": _num(c.get("outOctets"))}
    return out


def parse_sys(platform, j):
    """(CPU 사용률 %, 메모리 사용률 %)"""
    j = j or {}
    if platform == "nxos":
        cpu = 100 - _num(j.get("cpu_state_idle"), 100)
        tot, used = _num(j.get("memory_usage_total")), _num(j.get("memory_usage_used"))
    else:
        c = (j.get("cpuInfo") or {}).get("%Cpu(s)") or {}
        cpu = 100 - _num(c.get("idle"), 100)
        m = (j.get("memInfo") or {}).get("physicalMem") or {}
        tot = _num(m.get("memTotal"))
        used = tot - _num(m.get("memFree")) - _num(m.get("memBuffer"))
    return round(cpu, 1), round(100 * used / tot, 1) if tot else 0.0


def poll_device(fab, dev, timeout=20):
    """장비 하나를 읽어 상태 dict. 실패하면 up=False 와 오류"""
    t0 = time.time()
    s = {"name": dev.name, "role": dev.role, "platform": dev.platform.name, "mgmt": dev.mgmt_ip,
         "up": False, "time": t0}
    c = api.client(fab, dev)
    c.timeout = timeout
    cmd = CMDS[dev.platform.name]
    names = {p.peer_ip: p.peer for p in dev.links}
    enames = {p["ip"]: p["name"] for p in dev.evpn_peers}
    ports = {p.ifname: ("fabric", p.peer) for p in dev.links}
    ports.update({p.ifname: ("host", p.peer) for p in dev.host_ports})
    def get(fn, *a):
        """명령 하나: 장비가 그 명령을 거부하면(BGP 가 아직 없음 등) 빈 값. 접속 자체가 안 되면 예외"""
        try:
            return fn(*a)
        except ConfigError:
            return {} if fn is c.show_json else ""
    try:
        s["cpu"], s["mem"] = parse_sys(dev.platform.name, c.show_json(cmd["sys"]))
        s["up"] = True
        bgp = verify.peer_states(get(c.show_json, cmd["bgp"]))
        evpn = verify.peer_states(get(c.show_json, cmd["evpn"]))
        s["bgp"] = {ip: {"peer": names[ip], "up": str(bgp.get(ip, "")).lower() == "established",
                         "state": bgp.get(ip, "missing")} for ip in names}
        s["evpn"] = {ip: {"peer": enames[ip], "up": str(evpn.get(ip, "")).lower() == "established",
                          "state": evpn.get(ip, "missing")} for ip in enames}
        if dev.vtep:
            got = verify.vtep_peers(dev.platform.name, get(c.show, cmd["vtep"]), dev.vtep)
            s["vteps"] = {"got": got, "want": len(fab.by_role("leaf")) - 1}
        if ports:       # 필요한 포트만 (NX-OS 전체 show interface 는 100KB 넘음)
            ifs = parse_ifaces(dev.platform.name, get(c.show_json, f"{cmd['ifaces']} {', '.join(ports)}"), set(ports))
            s["ifaces"] = {n: {**ifs.get(n, {"up": False, "in": 0, "out": 0}), "kind": k, "peer": p}
                           for n, (k, p) in ports.items()}
    except Exception as e:          # 장비 하나가 안 돼도 나머지는 계속
        s["error"] = str(e)[:300]
    s["seconds"] = round(time.time() - t0, 2)
    return s


def compliance(name):
    h = policy.last_check(name)
    return {"time": h.get("time"), "devices": h.get("devices") or {}} if h else None


GNMI_PORT = {"nxos": 50051, "eos": 6030}


def gnmi_name(platform, ifname):
    """labkit 포트 이름 → gNMI(OpenConfig) 이름. NX-OS 는 Ethernet1/1 → eth1/1"""
    return "eth" + ifname[len("Ethernet"):] if platform == "nxos" and ifname.startswith("Ethernet") else ifname


def gnmi_targets(fabs):
    """gnmic 대상 목록 (file loader 형식). 의도에 있는 포트만 남기도록 ports 태그를 붙인다."""
    out = {}
    for fab in fabs:
        for d in fab.devices:
            if d.platform.name not in GNMI_PORT or not d.mgmt_ip:
                continue
            ports = [p.ifname for p in d.links] + [p.ifname for p in getattr(d, "host_ports", [])]
            t = {"name": f"{fab.name}/{d.name}", "username": fab.admin_user, "password": fab.admin_password,
                 "event-tags": {"fabric": fab.name, "device": d.name, "platform": d.platform.name,
                                "ports": ",".join(f"{gnmi_name(d.platform.name, x)}={x}" for x in ports)}}
            # NX-OS 는 장비가 만든 인증서로 TLS (검증 생략), EOS 는 실습용 평문
            t["skip-verify" if d.platform.name == "nxos" else "insecure"] = True
            if d.platform.name == "nxos":
                # NX-OS: 구독에 JSON_IETF 거부, json 은 목록을 덩어리로 보내 포트 이름이 빠짐 → proto (12/26)
                t["encoding"] = "proto"
            out[f"{d.mgmt_ip}:{GNMI_PORT[d.platform.name]}"] = t
    return out


def write_gnmi_targets(fabs, path=None):
    import yaml
    path = Path(path or "/var/lib/labkit/monitor/gnmic/targets.yml")
    body = yaml.safe_dump(gnmi_targets(fabs), allow_unicode=True, sort_keys=True)
    try:
        if not path.exists() or path.read_text() != body:
            path.write_text(body)
            return True
    except OSError:
        pass
    return False


class ApiRun:
    """policy.check 가 쓰는 Run 의 최소 모양 — 관리망 API 로만"""
    def __init__(self, fab, pool):
        self.fab, self.pool = fab, pool

    def driver(self, name, platform, console=False):
        return api.client(self.fab, self.fab.device(name))

    def each(self, items, fn):
        for f in [self.pool.submit(fn, it) for it in items]:
            f.result()

    def say(self, msg):
        pass


def parse_syslog(data):
    """(심각도 0~7, 본문)"""
    text = data.decode("utf-8", "replace").strip()
    m = PRI.match(text)
    if not m:
        return 6, text
    return int(m.group(1)) % 8, text[m.end():].lstrip(": ")     # NX-OS 는 PRI 뒤에 ': ' 가 붙음


class Collector:
    SETTLE = 180                    # 패브릭 작업이 끝난 뒤 알림을 더 보류하는 초

    def __init__(self, interval=INTERVAL, backup_every=BACKUP_EVERY, check_every=CHECK_EVERY):
        self.interval, self.backup_every, self.check_every = interval, backup_every, check_every
        self.state = {}             # 패브릭 → {"time", "devices": {이름: 상태}, "compliance"}
        self.busy_at = {}           # 패브릭 → 마지막으로 작업 중이던 때 (알림 보류)
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=16)
        self.by_ip = {}             # 관리 주소 → (패브릭, 장비) — syslog 출처
        self.logs = collections.deque(maxlen=5000)
        self.log_count = collections.Counter()
        # 서비스를 막 켰을 때 무거운 일(백업 · 준수 점검 · 엔드포인트)이 한꺼번에 장비 API 로 몰리지 않게 시간차
        self.started = time.time()
        self.last_backup = collections.defaultdict(lambda: self.started - self.backup_every + 180)
        self.last_check = collections.defaultdict(lambda: self.started - self.check_every + 90)
        self.last_ep = collections.defaultdict(lambda: self.started - ENDPOINT_EVERY + 40)
        self.ep_count = {}          # 패브릭 → {"active", "moves"} (지표용)
        self.routes = {}            # 패브릭 → {장비: {VRF: 경로 수}} (이상 감지: 경로 급감)
        self.gnmi_path = None

    # ---- syslog
    def syslog(self, port=514):
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sk.bind(("0.0.0.0", port))
        except PermissionError:
            port = 5514
            sk.bind(("0.0.0.0", port))
        print(f"labkit-monitor: syslog UDP {port}", flush=True)
        while True:
            data, (ip, _) = sk.recvfrom(8192)
            self.add_log(ip, data)

    def add_log(self, ip, data):
        fab, dev = self.by_ip.get(ip, ("", ip))
        sev, msg = parse_syslog(data)
        e = {"time": time.time(), "fabric": fab, "device": dev, "sev": sev, "msg": msg[:1000]}
        with self.lock:
            self.logs.append(e)
            self.log_count[(fab, dev, SEV[sev])] += 1
        if fab:
            try:
                p = policy.state_dir(fab) / "syslog.log"
                if p.exists() and p.stat().st_size > 5 * 2**20:
                    p.replace(p.with_suffix(".log.1"))
                with open(p, "a") as f:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def load_logs(self, fab, keep=2000):
        """서비스를 다시 켜도 최근 로그가 화면에 남게 파일 끝부분을 읽어 둔다"""
        p = policy.state_dir(fab) / "syslog.log"
        try:
            lines = p.read_text().splitlines()[-keep:] if p.exists() else []
        except OSError:
            return
        rows = []
        for l in lines:
            try:
                rows.append(json.loads(l))
            except ValueError:
                pass
        with self.lock:
            have = {(e["time"], e["device"]) for e in self.logs}
            merged = sorted([e for e in rows if (e["time"], e["device"]) not in have] + list(self.logs),
                            key=lambda e: e["time"])
            self.logs.clear()
            self.logs.extend(merged[-self.logs.maxlen:])

    def recent_logs(self, fabric=None, device=None, sev=7, limit=200):
        with self.lock:
            rows = [e for e in self.logs if (not fabric or e["fabric"] == fabric)
                    and (not device or e["device"] == device) and e["sev"] <= sev]
        return rows[-limit:][::-1]

    # ---- 주기 준수 점검 (손으로 바뀐 설정을 경보로)
    def maybe_check(self, fab, res):
        if time.time() - self.last_check[fab.name] < self.check_every:
            return
        if not all(r["up"] for r in res) or policy.is_busy(fab.name):   # 응답 없는 장비 · 포털 작업 중이면 다음 주기에
            return
        self.last_check[fab.name] = time.time()
        r = policy.check(ApiRun(fab, self.pool), fab, log="change", who="monitor")
        if not r["ok"]:
            print(f"labkit-monitor: {fab.name} 의도와 다름 {r['summary']}", flush=True)

    def maybe_endpoints(self, fab):
        if time.time() - self.last_ep[fab.name] < ENDPOINT_EVERY:
            return
        self.last_ep[fab.name] = time.time()
        found, skipped = endpoints.collect(fab)
        mv = endpoints.update(fab.name, found, skipped=skipped)
        for m in mv:
            print(f"labkit-monitor: {fab.name} 엔드포인트 이동 {m['mac']} {m['from']} → {m['to']}", flush=True)
        c = self.ep_count.setdefault(fab.name, {"active": 0, "moves": 0})
        # 조용한 호스트는 MAC 이 늙어 사라지므로 '이번에 보인 수' 가 아니라 '15분 안에 본 수' (이상 감지 흔들림 줄이기)
        c["active"], c["moves"] = sum(e["active"] for e in endpoints.view(fab.name)), c["moves"] + len(mv)

        def rt(dev):
            try:
                c = api.client(fab, dev)
                return dev.name, {k: len(v) for k, v in snapshot.parse_routes(dev.platform.name, c.show_json("show ip route vrf all")).items()}
            except Exception:
                return dev.name, None
        got = dict(self.pool.map(rt, fab.by_role("leaf")))
        self.routes[fab.name] = {k: v for k, v in got.items() if v is not None}

    @staticmethod
    def rates(prev, res):
        """앞 수집과 비교해 포트마다 bps (토폴로지 색 · 굵기)"""
        for r in res:
            p = (prev or {}).get(r["name"]) or {}
            dt = r["time"] - p.get("time", 0)
            for n, i in (r.get("ifaces") or {}).items():
                q = (p.get("ifaces") or {}).get(n)
                if q and 0 < dt < 600 and i["in"] >= q["in"] and i["out"] >= q["out"]:
                    i["bps_in"] = round((i["in"] - q["in"]) * 8 / dt)
                    i["bps_out"] = round((i["out"] - q["out"]) * 8 / dt)

    # ---- 자동 백업
    def maybe_backup(self, fab):
        if time.time() - self.last_backup[fab.name] < self.backup_every:
            return
        self.last_backup[fab.name] = time.time()

        def one(dev):
            try:
                return dev.name, api.client(fab, dev).running()
            except Exception:
                return dev.name, ""
        configs = dict(self.pool.map(one, fab.devices))
        changed, bid = policy.auto_backup(fab.name, configs)
        if changed:
            print(f"labkit-monitor: {fab.name} 설정 바뀜 → 백업 {bid} ({', '.join(changed)})", flush=True)

    def once(self):
        seen, fabs = set(), []
        for name in store.names():
            try:
                fab, _ = store.load(name)
            except Exception:
                continue
            if not fab.mgmt or not policy.built(name):
                continue
            fabs.append(fab)
            if name not in self.state and name not in seen:
                self.load_logs(name)
            seen.add(name)
            for d in fab.devices:
                self.by_ip[d.mgmt_ip] = (name, d.name)
            res = list(self.pool.map(lambda d: poll_device(fab, d), fab.devices))
            try:
                self.maybe_backup(fab)
            except Exception as e:
                print(f"labkit-monitor: 자동 백업 {name}: {e}", flush=True)
            try:
                self.maybe_check(fab, res)
            except Exception as e:
                print(f"labkit-monitor: 준수 점검 {name}: {e}", flush=True)
            try:
                self.maybe_endpoints(fab)
            except Exception as e:
                print(f"labkit-monitor: 엔드포인트 {name}: {e}", flush=True)
            with self.lock:
                prev = (self.state.get(name) or {}).get("devices")
            self.rates(prev, res)
            snap = {"time": time.time(), "devices": {r["name"]: r for r in res}, "compliance": compliance(name),
                    "endpoints": dict(self.ep_count.get(name) or {}), "routes": dict(self.routes.get(name) or {})}
            with self.lock:
                self.state[name] = snap
        with self.lock:
            for k in set(self.state) - seen:
                self.state.pop(k)
        if write_gnmi_targets(fabs, self.gnmi_path):
            print(f"labkit-monitor: gNMI 대상 {sum(len(f.devices) for f in fabs)}대", flush=True)

    def notify_alerts(self):
        """Prometheus 경보에서 새로 울린 것 · 풀린 것을 설정된 웹훅 · 메일로 (labkit.system)"""
        import urllib.request
        from . import system
        try:
            with urllib.request.urlopen("http://127.0.0.1:9090/api/v1/alerts", timeout=5) as r:
                alerts = (json.loads(r.read()).get("data") or {}).get("alerts") or []
        except (OSError, ValueError):
            return
        from .fabric import policy, store
        now = time.time()
        busy_at = self.busy_at
        for n in store.names():
            if policy.is_busy(n):
                busy_at[n] = now
        # 작업 중 + 끝난 뒤 SETTLE 초: 지표·경보가 장비 상태를 늦게 따라와서, 끝나자마자 지난 경보가 한 번 울리고 곧 풀린다 (12/26 dc2 RMA)
        muted = {n for n, t in busy_at.items() if now - t < self.SETTLE}
        n = system.alerts_tick(alerts, muted=muted)
        if n:
            print(f"labkit-monitor: 알림 {n}건", flush=True)

    def run(self):
        while True:
            t = time.time()
            try:
                self.once()
            except Exception as e:
                print(f"labkit-monitor: {e}", flush=True)
            try:
                self.notify_alerts()
            except Exception as e:
                print(f"labkit-monitor: 알림 {e}", flush=True)
            try:
                offsite.tick()
            except Exception as e:
                print(f"labkit-monitor: 바깥 보관 {e}", flush=True)
            try:
                report.tick()
            except Exception as e:
                print(f"labkit-monitor: 리포트 {e}", flush=True)
            time.sleep(max(1, self.interval - (time.time() - t)))

    def snapshot(self):
        with self.lock:
            st = json.loads(json.dumps(self.state))
            st["_syslog"] = {f"{f}|{d}|{s}": n for (f, d, s), n in self.log_count.items()}
        return st


def _esc(v):
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _lbl(**kv):
    return "{" + ",".join(f'{k}="{_esc(v)}"' for k, v in kv.items()) + "}"


def metrics(state):
    """Prometheus 텍스트 형식"""
    out = []

    def m(name, help_, typ, rows):
        out.append(f"# HELP {name} {help_}")
        out.append(f"# TYPE {name} {typ}")
        out.extend(f"{name}{_lbl(**l)} {v}" for l, v in rows)

    dev_rows, dur, bgp, vt, vtw, ifup, ifin, ifout, cpu, mem, cok, cmiss, epa, epm, vrt = ([] for _ in range(15))
    logs = state.get("_syslog") or {}
    for fname, f in state.items():
        if fname.startswith("_"):
            continue
        for dn, d in f["devices"].items():
            base = {"fabric": fname, "device": dn}
            dev_rows.append(({**base, "role": d["role"], "platform": d["platform"]}, int(d["up"])))
            dur.append((base, d.get("seconds", 0)))
            for afi in ("bgp", "evpn"):
                for ip, p in (d.get(afi) or {}).items():
                    bgp.append(({**base, "afi": "ipv4" if afi == "bgp" else "evpn", "peer": ip,
                                 "peer_name": p["peer"]}, int(p["up"])))
            if d.get("vteps"):
                vt.append((base, len(d["vteps"]["got"])))
                vtw.append((base, d["vteps"]["want"]))
            for n, i in (d.get("ifaces") or {}).items():
                l = {**base, "interface": n, "kind": i["kind"], "peer": i["peer"]}
                ifup.append((l, int(i["up"])))
                ifin.append((l, int(i["in"])))
                ifout.append((l, int(i["out"])))
            if "cpu" in d:
                cpu.append((base, d["cpu"]))
                mem.append((base, d["mem"]))
        for dn, vr in (f.get("routes") or {}).items():
            for vrf, n in vr.items():
                vrt.append(({"fabric": fname, "device": dn, "vrf": vrf}, n))
        if f.get("endpoints"):
            epa.append(({"fabric": fname}, f["endpoints"].get("active", 0)))
            epm.append(({"fabric": fname}, f["endpoints"].get("moves", 0)))
        for dn, c in ((f.get("compliance") or {}).get("devices") or {}).items():
            cok.append(({"fabric": fname, "device": dn}, int(bool(c.get("ok")))))
            cmiss.append(({"fabric": fname, "device": dn}, c.get("missing", 0)))
    m("labkit_device_up", "장비 API 응답 (1=응답)", "gauge", dev_rows)
    m("labkit_poll_duration_seconds", "장비 한 대 읽는 데 걸린 시간", "gauge", dur)
    m("labkit_bgp_session_up", "BGP 이웃 Established (afi=ipv4 언더레이, evpn 오버레이)", "gauge", bgp)
    m("labkit_vtep_peers", "원격 VTEP 수", "gauge", vt)
    m("labkit_vtep_peers_expected", "있어야 할 원격 VTEP 수", "gauge", vtw)
    m("labkit_interface_oper_up", "포트 동작 상태 (kind=fabric|host)", "gauge", ifup)
    m("labkit_interface_in_octets_total", "받은 바이트", "counter", ifin)
    m("labkit_interface_out_octets_total", "보낸 바이트", "counter", ifout)
    m("labkit_cpu_used_percent", "CPU 사용률", "gauge", cpu)
    m("labkit_memory_used_percent", "메모리 사용률", "gauge", mem)
    m("labkit_compliance_ok", "마지막 준수 점검 결과 (1=준수)", "gauge", cok)
    m("labkit_compliance_missing_lines", "마지막 준수 점검에서 장비에 없는 의도 줄 수", "gauge", cmiss)
    m("labkit_vrf_routes", "VRF 별 경로 수 (리프, 1분마다)", "gauge", vrt)
    m("labkit_endpoints_active", "지금 보이는 엔드포인트 (MAC · VLAN) 수", "gauge", epa)
    m("labkit_endpoint_moves_total", "엔드포인트 위치 이동 수 (수집기 시작 뒤)", "counter", epm)
    m("labkit_syslog_messages_total", "받은 syslog 수", "counter",
      [({"fabric": k.split("|")[0], "device": k.split("|")[1], "severity": k.split("|")[2]}, n) for k, n in logs.items()])
    return "\n".join(out) + "\n"


def make_handler(col):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            if u.path == "/metrics":
                body, ctype = metrics(col.snapshot()).encode(), "text/plain; version=0.0.4; charset=utf-8"
            elif u.path == "/state":
                st = col.snapshot()
                st.pop("_syslog", None)
                body, ctype = json.dumps(st, ensure_ascii=False).encode(), "application/json"
            elif u.path == "/logs":
                rows = col.recent_logs(q.get("fabric"), q.get("device"), int(q.get("sev", 7)), int(q.get("limit", 200)))
                body, ctype = json.dumps(rows, ensure_ascii=False).encode(), "application/json"
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return H


def main(argv=None):
    ap = argparse.ArgumentParser(prog="labkit-monitor")
    ap.add_argument("--listen", default="127.0.0.1:9108")
    ap.add_argument("--interval", type=int, default=INTERVAL)
    a = ap.parse_args(argv)
    host, port = a.listen.rsplit(":", 1)
    col = Collector(a.interval)
    threading.Thread(target=col.run, daemon=True).start()
    threading.Thread(target=col.syslog, daemon=True).start()
    srv = ThreadingHTTPServer((host, int(port)), make_handler(col))
    print(f"labkit-monitor: {a.listen} (주기 {a.interval}초)", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()

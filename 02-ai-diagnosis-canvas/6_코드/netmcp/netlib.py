"""netmcp 의 실제 동작 — MCP 와 분리해 두어 맥·서버에서 따로 시험할 수 있다.

읽기 전용 원칙
- 장비: zabbix 계정(network-operator)으로 NX-API·eAPI 접속. 설정 명령은 장비가 거부한다 (12/11 확인).
- 명령은 허용 목록(SHOW_ALLOW)에 맞는 show 만. 이어 붙이기·리다이렉트 문자는 막는다.
- Zabbix: *.get 메서드만 부른다.
- 출력에서 비밀 줄을 가리고 길이를 자른다.

"""
import ipaddress
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
import urllib3
import yaml

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)  # 실습 장비 자체 서명 인증서

def _load_env(path=Path.home() / ".config/agentops/netmcp.env"):
    """비밀은 git 밖 파일에서 읽는다 (KEY=VALUE, 권한 600)."""
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_load_env()
BASE = Path(os.environ.get("AGENTOPS_HOME", "/opt/agentops"))
DATA = BASE / "data"
MAX_OUT = int(os.environ.get("NETMCP_MAX_OUT", "6000"))  # 도구 응답 하나당 최대 글자 수

# ---------------------------------------------------------------- 허용 명령
SHOW_ALLOW = re.compile(
    r"^show\s+("
    r"hostname|version|clock|system\s+uptime|module|environment|inventory|"
    r"interfaces?(\s|$)|ip\s+interface|ipv6\s+interface|lldp|cdp|"
    r"ip\s+(route|bgp|ospf|arp|pim|mroute|igmp)|ipv6\s+route|"
    r"bgp|nve|vxlan|l2route|evpn|mac\s+address-table|vlan|spanning-tree|"
    r"vpc|mlag|port-channel|lacp|"
    r"logging(\s+(last|log|logfile)|$)|"
    r"hardware\s+access-list\s+tcam|system\s+internal\s+access-list\s+resource|"
    r"processes\s+cpu|vrf|ntp|ospf|forwarding|routing"
    r")",
    re.I,
)
FORBIDDEN_CHARS = re.compile(r"[;|><&`$\n\r]")
SECRET_LINE = re.compile(r"(password|secret|community|key\s|key-string|passphrase|tacacs|radius)", re.I)


def check_command(cmd: str) -> str:
    cmd = " ".join(cmd.strip().split())
    if FORBIDDEN_CHARS.search(cmd):
        raise ValueError("허용 안 됨: 명령에 ; | > < & ` $ 같은 문자는 쓸 수 없습니다")
    if not SHOW_ALLOW.match(cmd):
        raise ValueError(f"허용 안 됨: 허용 목록에 없는 명령입니다 ({cmd})")
    if re.search(r"running-config|startup-config|tech-support", cmd, re.I):
        raise ValueError("허용 안 됨: 설정 전체·tech-support 는 읽지 않습니다")
    return cmd


def mask_and_trim(text: str, limit: int = MAX_OUT) -> str:
    lines = [("**** (비밀 줄 가림)" if SECRET_LINE.search(l) else l) for l in text.splitlines()]
    out = "\n".join(lines)
    if len(out) > limit:
        out = out[:limit] + f"\n... (잘림: 전체 {len(out)}자 중 {limit}자)"
    return out


# ---------------------------------------------------------------- 인벤토리·토폴로지
def _yaml(name):
    with open(DATA / name, encoding="utf-8") as f:
        return yaml.safe_load(f)


def devices():
    out = list(_yaml("devices.yml")["devices"])
    if (DATA / "ios_devices.yml").exists():
        out += _yaml("ios_devices.yml")["devices"]
    return out


def find_device(name: str) -> dict:
    for d in devices():
        if d["name"].lower() == name.lower():
            return d
    raise ValueError(f"인벤토리에 없는 장비: {name} (inventory 도구로 이름 확인)")


def inventory(site: str = "", role: str = "") -> list[dict]:
    keep = ("name", "site", "role", "platform", "mgmt_ip", "overlay")
    out = []
    for d in devices():
        if site and d.get("site", "").upper() != site.upper():
            continue
        if role and d.get("role", "").lower() != role.lower():
            continue
        out.append({k: d[k] for k in keep if k in d})
    return out


def topology(device: str = "") -> list[dict]:
    links = _yaml("topology.yml")["links"]
    out = []
    for l in links:
        if device and device.lower() not in (l["a"].lower(), l["b"].lower()):
            continue
        out.append({"a": l["a"], "a_port": l.get("a_port", ""), "b": l["b"], "b_port": l.get("b_port", ""), "kind": l.get("kind", "")})
    return out


# ---------------------------------------------------------------- 장비 show
def _dev_auth():
    return (os.environ.get("DEV_USER", "zabbix"), os.environ["DEV_PASSWORD"])


def device_show(device: str, command: str) -> str:
    d = find_device(device)
    cmd = check_command(command)
    ip = d["mgmt_ip"]
    if d["platform"] == "nxos":
        body = {"ins_api": {"version": "1.0", "type": "cli_show_ascii", "chunk": "0", "sid": "1",
                            "input": cmd, "output_format": "json"}}
        r = requests.post(f"https://{ip}/ins", json=body, auth=_dev_auth(), verify=False, timeout=20)
        o = r.json()["ins_api"]["outputs"]["output"]
        if str(o.get("code")) != "200":
            return f"[장비 오류 {o.get('code')}] {o.get('msg', '')} {o.get('clierror', '')}".strip()
        text = o.get("body", "")
    elif d["platform"] == "eos":
        body = {"jsonrpc": "2.0", "method": "runCmds", "id": 1,
                "params": {"version": 1, "cmds": [cmd], "format": "text"}}
        r = requests.post(f"https://{ip}/command-api", json=body, auth=_dev_auth(), verify=False, timeout=20)
        j = r.json()
        if "error" in j:
            return f"[장비 오류] {j['error'].get('message', '')}"
        text = j["result"][0].get("output", "")
    elif d["platform"] == "ios":
        text = ios_exec(ip, cmd)
    else:
        raise ValueError(f"지원 안 하는 플랫폼: {d['platform']}")
    return mask_and_trim(text) or "(출력 없음)"


# ---------------------------------------------------------------- IOS (SSH)
# IOS 장비는 옛 SSH 키 교환(group14-sha1)만 된다. paramiko 5 는 이걸 뺐으므로 시스템 OpenSSH 를 쓴다.
# 암호는 SSH_ASKPASS 로 넘긴다 (명령줄·화면에 안 남음).
ASKPASS = Path(__file__).with_name("askpass.sh")
SSH_OPTS = ["-o", "KexAlgorithms=+diffie-hellman-group14-sha1", "-o", "HostKeyAlgorithms=+ssh-rsa",
            "-o", "PubkeyAuthentication=no", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=8"]


def ios_exec(ip: str, cmd: str) -> str:
    env = dict(os.environ, NET_SSH_PASS=os.environ["IOS_PASSWORD"], SSH_ASKPASS=str(ASKPASS),
               SSH_ASKPASS_REQUIRE="force")
    user = os.environ.get("IOS_USER", "admin")
    r = subprocess.run(["setsid", "-w", "ssh", *SSH_OPTS, f"{user}@{ip}", cmd], env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=40)
    if r.returncode != 0:
        return f"[SSH 오류 {r.returncode}] {r.stderr.strip()[:300]}"
    return r.stdout.strip()


# ---------------------------------------------------------------- ping (명령은 도구가 조립)
def device_ping(device: str, target: str, size: int = 0, df_bit: bool = False, source: str = "",
                vrf: str = "default", count: int = 3) -> str:
    d = find_device(device)
    ipaddress.ip_address(target)                      # IP 형식만
    if source and not re.fullmatch(r"[A-Za-z][A-Za-z0-9/.\-]{1,30}", source):
        raise ValueError("source 는 인터페이스 이름만 (예: loopback0)")
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,32}", vrf):
        raise ValueError("vrf 이름 형식이 아닙니다")
    size, count = int(size), max(1, min(int(count), 5))
    if size and not 36 <= size <= 9216:
        raise ValueError("size 는 36~9216")
    p = d["platform"]
    if p == "nxos":
        cmd = f"ping {target}" + (f" source-interface {source}" if source else "") + \
              (f" packet-size {size}" if size else "") + (" df-bit" if df_bit else "") + f" count {count} timeout 1 vrf {vrf}"
        return _nx_ascii(d["mgmt_ip"], cmd)
    if p == "eos":
        cmd = "ping" + (f" vrf {vrf}" if vrf != "default" else "") + f" {target}" + \
              (f" source {source}" if source else "") + (f" size {size}" if size else "") + \
              (" df-bit" if df_bit else "") + f" repeat {count} timeout 1"
        body = {"jsonrpc": "2.0", "method": "runCmds", "id": 1,
                "params": {"version": 1, "cmds": ["enable", cmd], "format": "text"}}
        j = requests.post(f"https://{d['mgmt_ip']}/command-api", json=body, auth=_dev_auth(), verify=False, timeout=30).json()
        return f"[장비 오류] {j['error'].get('message', '')}" if "error" in j else j["result"][1].get("output", "")
    if p == "ios":
        cmd = "ping" + (f" vrf {vrf}" if vrf != "default" else "") + f" {target}" + \
              (f" size {size}" if size else "") + (" df-bit" if df_bit else "") + f" repeat {count} timeout 1" + \
              (f" source {source}" if source else "")
        return ios_exec(d["mgmt_ip"], cmd)
    raise ValueError(f"지원 안 하는 플랫폼: {p}")


def _nx_ascii(ip: str, cmd: str) -> str:
    body = {"ins_api": {"version": "1.0", "type": "cli_show_ascii", "chunk": "0", "sid": "1",
                        "input": cmd, "output_format": "json"}}
    o = requests.post(f"https://{ip}/ins", json=body, auth=_dev_auth(), verify=False, timeout=30).json()["ins_api"]["outputs"]["output"]
    if str(o.get("code")) != "200":
        return f"[장비 오류 {o.get('code')}] {o.get('msg', '')} {o.get('clierror', '')}".strip()
    return o.get("body", "")


# ---------------------------------------------------------------- IP → 장비 표
# 모든 장비의 인터페이스 IP(보조 IP 포함: vPC 공용 VTEP, BGW Multi-Site VIP 등)를 모아 캐시한다.
IPMAP = DATA / "ipmap.json"
NX_HDR = re.compile(r"^(\S+), Interface status")
NX_IP = re.compile(r"IP address: (\d+\.\d+\.\d+\.\d+), IP subnet: (\S+)( secondary)?")
VRF_HDR = re.compile(r'IP Interface Status for VRF "([^"]+)"')


def _collect(d: dict) -> list[dict]:
    rows = []
    if d["platform"] == "nxos":
        vrf, intf = "default", None
        for line in _nx_ascii(d["mgmt_ip"], "show ip interface vrf all").splitlines():
            if m := VRF_HDR.search(line):
                vrf = m.group(1)
            elif m := NX_HDR.match(line):
                intf = m.group(1)
            elif (m := NX_IP.search(line)) and intf:
                rows.append({"ip": m.group(1), "device": d["name"], "intf": intf, "vrf": vrf,
                             "note": "secondary" if m.group(3) else ""})
    elif d["platform"] == "eos":
        body = {"jsonrpc": "2.0", "method": "runCmds", "id": 1,
                "params": {"version": 1, "cmds": ["show ip interface"], "format": "json"}}
        j = requests.post(f"https://{d['mgmt_ip']}/command-api", json=body, auth=_dev_auth(), verify=False, timeout=30).json()
        for name, i in j["result"][0]["interfaces"].items():
            a = i.get("interfaceAddress", {})
            if a.get("primaryIp", {}).get("address", "0.0.0.0") != "0.0.0.0":
                rows.append({"ip": a["primaryIp"]["address"], "device": d["name"], "intf": name, "vrf": i.get("vrf", "default"), "note": ""})
            for s2 in a.get("secondaryIpsOrderedList", []):
                rows.append({"ip": s2["address"], "device": d["name"], "intf": name, "vrf": i.get("vrf", "default"), "note": "secondary"})
            vip = i.get("interfaceAddress", {}).get("virtualIp", {}).get("address", "0.0.0.0")
            if vip != "0.0.0.0":
                rows.append({"ip": vip, "device": d["name"], "intf": name, "vrf": i.get("vrf", "default"), "note": "virtual"})
    elif d["platform"] == "ios":
        for line in ios_exec(d["mgmt_ip"], "show ip interface brief").splitlines():
            f = line.split()
            if len(f) >= 2 and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", f[1]):
                rows.append({"ip": f[1], "device": d["name"], "intf": f[0], "vrf": "", "note": ""})
    return rows


def ipmap_refresh() -> dict:
    rows, errors = [], []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_collect, d): d["name"] for d in devices()}
        for f, name in futs.items():
            try:
                rows += f.result()
            except Exception as e:
                errors.append(f"{name}: {e}")
    tmp = IPMAP.with_suffix(".tmp")
    tmp.write_text(json.dumps({"built": time.time(), "rows": rows}, ensure_ascii=False))
    os.replace(tmp, IPMAP)
    return {"ip_count": len(rows), "errors": errors}


def ip_owner(ip: str) -> list[dict]:
    ipaddress.ip_address(ip)
    if not IPMAP.exists() or time.time() - json.loads(IPMAP.read_text())["built"] > 86400:
        ipmap_refresh()
    m = json.loads(IPMAP.read_text())
    hits = [r for r in m["rows"] if r["ip"] == ip]
    age = round((time.time() - m["built"]) / 60)
    return hits or [{"ip": ip, "device": "(표에 없음)", "note": f"표 만든 지 {age}분 — 장비 밖 주소이거나 표가 오래됨"}]


# ---------------------------------------------------------------- Zabbix
class Zabbix:
    def __init__(self):
        self.url = os.environ.get("ZBX_URL", "http://10.99.34.111/zabbix") + "/api_jsonrpc.php"
        self.token = None

    def call(self, method: str, params: dict):
        if not (method.endswith(".get") or method == "user.login"):
            raise ValueError("Zabbix 는 조회(.get)만 씁니다")
        headers = {"Content-Type": "application/json-rpc"}
        if self.token and method != "user.login":
            headers["Authorization"] = f"Bearer {self.token}"
        r = requests.post(self.url, json={"jsonrpc": "2.0", "method": method, "params": params, "id": 1},
                          headers=headers, timeout=20)
        j = r.json()
        if "error" in j:
            raise RuntimeError(f"Zabbix 오류: {j['error'].get('data') or j['error'].get('message')}")
        return j["result"]

    def login(self):
        if not self.token:
            self.token = self.call("user.login", {"username": os.environ.get("ZBX_USER", "Admin"),
                                                  "password": os.environ["ZBX_PASSWORD"]})
        return self


_zbx = None


def zbx() -> Zabbix:
    global _zbx
    if _zbx is None:
        _zbx = Zabbix().login()
    return _zbx


SEV = ["미분류", "정보", "경고", "보통", "높음", "심각"]


def zabbix_problems(min_severity: int = 2, host: str = "") -> list[dict]:
    params = {"output": ["eventid", "name", "severity", "clock", "acknowledged", "objectid"],
              "recent": False, "sortfield": ["eventid"], "sortorder": "DESC", "limit": 50,
              "severities": list(range(min_severity, 6))}
    if host:
        h = zbx().call("host.get", {"output": ["hostid"], "filter": {"host": [host]}})
        if not h:
            raise ValueError(f"Zabbix 에 없는 호스트: {host}")
        params["hostids"] = [h[0]["hostid"]]
    probs = zbx().call("problem.get", params)
    # 장애가 걸린 호스트 이름 붙이기
    tids = list({p["objectid"] for p in probs})
    hosts = {}
    if tids:
        for t in zbx().call("trigger.get", {"output": ["triggerid"], "triggerids": tids,
                                             "selectHosts": ["host"]}):
            hosts[t["triggerid"]] = ", ".join(h["host"] for h in t["hosts"])
    return [{"eventid": p["eventid"], "host": hosts.get(p["objectid"], "?"), "name": p["name"],
             "severity": SEV[int(p["severity"])], "sev": int(p["severity"]), "clock": int(p["clock"]), "since": time.strftime("%m-%d %H:%M", time.localtime(int(p["clock"]))),
             "ack": p["acknowledged"] == "1"} for p in probs]


def zabbix_items(host: str, search: str) -> list[dict]:
    h = zbx().call("host.get", {"output": ["hostid"], "filter": {"host": [host]}})
    if not h:
        raise ValueError(f"Zabbix 에 없는 호스트: {host}")
    items = zbx().call("item.get", {"output": ["itemid", "name", "key_", "lastvalue", "lastclock", "units", "value_type"],
                                    "hostids": [h[0]["hostid"]], "search": {"name": search},
                                    "searchWildcardsEnabled": True, "limit": 30, "sortfield": "name"})
    return [{"itemid": i["itemid"], "name": i["name"], "last": (i["lastvalue"] or "")[:300], "units": i["units"],
             "at": time.strftime("%m-%d %H:%M", time.localtime(int(i["lastclock"]))) if i["lastclock"] != "0" else "-"}
            for i in items]


def zabbix_history(itemid: str, hours: float = 1.0, limit: int = 60) -> list[dict]:
    it = zbx().call("item.get", {"output": ["value_type", "name"], "itemids": [itemid]})
    if not it:
        raise ValueError(f"없는 항목: {itemid}")
    vt = int(it[0]["value_type"])
    rows = zbx().call("history.get", {"output": "extend", "history": vt, "itemids": [itemid],
                                      "time_from": int(time.time() - hours * 3600), "sortfield": "clock",
                                      "sortorder": "DESC", "limit": limit})
    return [{"at": time.strftime("%m-%d %H:%M:%S", time.localtime(int(r["clock"]))), "value": str(r["value"])[:300]}
            for r in rows]


def zabbix_item_name(itemid: str) -> dict:
    it = zbx().call("item.get", {"output": ["name", "units"], "itemids": [itemid], "selectHosts": ["host"]})
    if not it:
        raise ValueError(f"없는 항목: {itemid}")
    return {"name": it[0]["name"], "units": it[0]["units"], "host": ", ".join(h["host"] for h in it[0]["hosts"])}


# ---------------------------------------------------------------- MFO 콘솔 (lab5) — 에이전트는 읽기·계획만
class MFO:
    """MFO 콘솔 API. 에이전트 도구는 GET 과 *plan(계산만, 커밋 없음)만 쓴다.
    적용(post_apply)은 캔버스 서버가 사람의 승인 버튼을 받은 뒤에만 부른다 — MCP 도구로 내보내지 않는다."""
    PLAN_PATHS = {"/api/restore/plan", "/api/tenant/plan", "/api/reclaim/plan"}

    def __init__(self):
        self.url = os.environ.get("MFO_URL", "http://10.99.34.111:8080")
        self.s = requests.Session()
        self.s.headers["X-MFO"] = "1"
        self.ok = False

    def _login(self):
        r = self.s.post(self.url + "/api/login", json={"user": os.environ.get("MFO_USER", "agentops"),
                                                        "password": os.environ.get("MFO_PASSWORD", "")}, timeout=10)
        if r.status_code != 200:
            raise RuntimeError(f"MFO 로그인 실패 ({r.status_code})")
        self.ok = True

    def _req(self, method, path, **kw):
        for _ in range(2):
            if not self.ok:
                self._login()
            r = self.s.request(method, self.url + path, timeout=kw.pop("timeout", 60), **kw)
            if r.status_code == 401:
                self.ok = False
                continue
            j = r.json()
            if r.status_code != 200:
                raise RuntimeError(f"MFO {path}: {j.get('error', r.status_code)}")
            return j
        raise RuntimeError("MFO 로그인 실패")

    def get(self, path, **params):
        return self._req("GET", path, params=params)

    def plan(self, path, body):
        if path not in self.PLAN_PATHS:
            raise ValueError("MFO 는 계획(plan) 계산만 부를 수 있습니다")
        return self._req("POST", path, json=body)

    def post_apply(self, path, body):  # 캔버스 서버 전용 (승인 뒤)
        return self._req("POST", path, json=body, timeout=120)


_mfo = None


def mfo() -> MFO:
    global _mfo
    if _mfo is None:
        _mfo = MFO()
    return _mfo


def mfo_drift() -> dict:
    d = mfo().get("/api/drift").get("drift")
    if not d:
        return {"note": "점검 결과 없음 (MFO 가 아직 장비 설정을 읽지 않음)"}
    labels = {r["key"]: r["label"] for r in d["rows"]}
    items = []
    for name, dv in d["devices"].items():
        if dv.get("backup") is None:
            items.append({"device": name, "item": "-", "state": "설정 못 읽음"})
            continue
        for k, c in dv["cells"].items():
            if c["state"] in ("missing", "diff", "extra"):
                items.append({"device": name, "item": labels.get(k, k), "state": c["state"],
                              "detail": (c.get("detail") or [])[:4], "policy_line": c.get("want"), "device_line": c.get("have"),
                              "backup_at": dv["backup"]["date"]})
    return {"checked_at": d["time"], "policy_commit": d["commit"], "total": d["total"],
            "state_help": "missing=정책에 있는데 장비에 없음, extra=장비에만 있음, diff=값이 다름",
            "time_help": "checked_at = MFO 가 장비 설정을 마지막으로 읽고 비교한 시각 (주기 자동). "
                         "backup_at = 그 장비 설정이 마지막으로 '바뀐' 시각 — 안 바뀌면 옛 날짜 그대로라 오래된 점검이 아니다",
            "items": items[:60]}


def mfo_policy(tenant: str = "") -> dict:
    j = mfo().get("/api/policy")
    pol = j.get("policy") or {}
    hist = [f"{h['commit']} {h['date']} {h['author']}: {h['subject']}" for h in j.get("history", [])[:12]]
    ts = pol.get("tenants") or []
    if tenant:
        t = next((x for x in ts if x["name"].lower() == tenant.lower()), None)
        if not t:
            raise ValueError(f"정책에 없는 테넌트: {tenant}")
        return {"commit": j["commit"], "tenant": t}
    return {"commit": j["commit"], "errors": j.get("errors"),
            "tenants": [{"name": t["name"], "l3vni": t.get("l3vni"),
                         "networks": [f"{n['name']} VLAN {n['vlan']} VNI {n.get('vni')} sites {n.get('sites')}" for n in t.get("networks") or []]}
                        for t in ts],
            "history": hist}


def mfo_preview(device: str = "") -> list[dict]:
    j = mfo().get("/api/preview")
    out = []
    for d in j["devices"]:
        if device and d["device"].lower() != device.lower():
            continue
        if not d["adds"] and not device:
            continue
        out.append({"device": d["device"], "site": d["site"], "adds": d["adds"],
                    "backup_at": (d.get("backup") or {}).get("date"),
                    "lines": [m + " " + l for m, l in d["lines"] if m == "+"][:40]})
    return out or [{"note": "정책 대비 장비에 넣을 줄 없음 (최신 백업 기준)"}]


ACTIONS = {"deploy": "정책대로 빠진 설정 넣기 (02_tenants_deploy)",
           "restore": "정책을 이전 버전으로 원복 (회수 03 → 배포 02)",
           "read": "장비 설정 다시 읽기 · 점검 새로 (04_backup, 장비 변경 없음)"}


# ---------------------------------------------------------------- 정해진 조치 (12/13, MFO 밖 장비 조치)
# 사람이 내린(admin down) 것을 다시 켜는 두 가지만. 사전 확인은 여기서(읽기 전용 계정), 실행은 캔버스 서버만(쓰기 계정).
TRUSTED = {"if_enable": "관리자가 내린 인터페이스 다시 켜기 (no shutdown)",
           "bgp_neighbor_enable": "관리자가 내린 BGP 이웃 다시 켜기 (neighbor shutdown 해제)",
           "config_revert": "최근 바뀐 인터페이스 설정을 변경 전 백업대로 되돌리기 (MTU · OSPF 등)"}
ADMIN_DOWN = re.compile(r"administratively down|admin state is down|\(disabled\)", re.I)
BGP_SHUT = re.compile(r"Administratively shut|Shut \(Admin\)|Idle \(Admin\)", re.I)
VXLAN_IF = {"eos": "Vxlan1", "nxos": "nve1"}


def _norm_if(name: str) -> str:
    n = name.strip()
    m = re.fullmatch(r"(?i)(?:eth|ethernet|et)\s*([\d/]+)", n)
    if m:
        return "Ethernet" + m.group(1)
    if re.fullmatch(r"(?i)vxlan\s*1", n):
        return "Vxlan1"
    if re.fullmatch(r"(?i)nve\s*1", n):
        return "nve1"
    return n


def _bgp_show(d: dict, neighbor: str) -> str:
    if d["platform"] == "eos":
        return device_show(d["name"], f"show bgp neighbors {neighbor}")
    out = device_show(d["name"], f"show bgp l2vpn evpn neighbors {neighbor}")
    if "BGP neighbor is" not in out:
        out = device_show(d["name"], f"show ip bgp neighbors {neighbor}")
    return out


def trusted_check(action: str, device: str, interface: str = "", neighbor: str = "") -> dict:
    """정해진 조치의 사전 확인 (읽기 전용). 대상이 지금 '관리자가 내린 상태'일 때만 계획을 돌려준다."""
    d = find_device(device)
    if d["platform"] not in ("eos", "nxos"):
        raise ValueError("정해진 조치는 Nexus · Arista 만")
    dev, plat = d["name"], d["platform"]
    if action == "if_enable":
        ifn = _norm_if(interface)
        links = [l for l in _yaml("topology.yml")["links"] if l.get("kind") in ("underlay", "peer", "dci")
                 and ((l["a"] == dev and l.get("a_port", "").lower() == ifn.lower()) or (l["b"] == dev and l.get("b_port", "").lower() == ifn.lower()))]
        is_vx = ifn == VXLAN_IF[plat]
        if not links and not is_vx:
            raise ValueError(f"{dev} {ifn} 은 토폴로지의 패브릭 링크(underlay·peer·dci)도 VXLAN 인터페이스({VXLAN_IF[plat]})도 아님 — 정해진 조치 대상 밖")
        out = device_show(dev, f"show interface {ifn}" if plat == "nxos" else f"show interfaces {ifn}")
        head = "\n".join(out.splitlines()[:2])
        if not ADMIN_DOWN.search(head):
            raise ValueError(f"{dev} {ifn} 은 지금 관리자가 내린 상태가 아님 → 이 조치 대상 아님. 현재: {head.strip()}")
        if is_vx:
            blast = [f"{dev} 의 VXLAN 터널 전체 (NVE 피어 · 모든 VNI) 가 다시 올라옴"]
        else:
            blast = [f"{dev} {ifn} ↔ {l['b'] if l['a'] == dev else l['a']} {l['b_port'] if l['a'] == dev else l['a_port']} ({l['kind']}) 링크와 그 위 OSPF · BGP 이웃" for l in links]
        cmds = ["configure", f"interface {ifn}", "no shutdown", "end"] if plat == "eos" else [f"interface {ifn}", "no shutdown"]
        undo = ["configure", f"interface {ifn}", "shutdown", "end"] if plat == "eos" else [f"interface {ifn}", "shutdown"]
        return {"device": dev, "platform": plat, "interface": ifn, "pre_state": head.strip(), "commands": cmds, "rollback": undo,
                "blast_radius": blast, "post_check": f"{ifn} 이 up 이 되는지 (최대 90초)"}
    if action == "config_revert":
        # 읽기 전용 계정은 running-config 를 못 읽는다 → 여기선 대상 범위만 확인하고, 명령은 캔버스 서버가 변경 전 백업과 비교해 채운다
        ifn = _norm_if(interface)
        links = [l for l in _yaml("topology.yml")["links"] if l.get("kind") in ("underlay", "peer", "dci")
                 and ((l["a"] == dev and l.get("a_port", "").lower() == ifn.lower()) or (l["b"] == dev and l.get("b_port", "").lower() == ifn.lower()))]
        if not links:
            raise ValueError(f"{dev} {ifn} 은 토폴로지의 패브릭 링크(underlay·peer·dci)가 아님 — 되돌리기 조치 대상 밖")
        return {"device": dev, "platform": plat, "interface": ifn, "commands": [], "rollback": [], "pending": True,
                "pre_state": "(캔버스 서버가 변경 전 백업과 지금 설정을 비교해 채움)",
                "blast_radius": [f"{dev} {ifn} ↔ {l['b'] if l['a'] == dev else l['a']}" for l in links],
                "post_check": "설정이 백업과 같아지는지 + 포트 up + OSPF 이웃 FULL"}
    if action == "bgp_neighbor_enable":
        ip = str(ipaddress.ip_address(neighbor.strip()))
        out = _bgp_show(d, ip)
        if "BGP neighbor is" not in out:
            raise ValueError(f"{dev} 에 BGP 이웃 {ip} 이 없음")
        st = re.search(r"BGP state (?:is|=) ([^\n]+)", out)          # 상태 줄만 본다 ('Last reset … administratively shutdown' 같은 이력 줄 말고)
        if not st or not BGP_SHUT.search(st.group(1)):
            raise ValueError(f"{dev} 의 BGP 이웃 {ip} 은 관리자가 내린 상태가 아님 → 이 조치 대상 아님. 현재: {st.group(1) if st else '?'}")
        m = re.search(r"Local AS is (\d+)", out) or re.search(r"remote AS (\d+), (?:ibgp|internal)", out)
        if not m:
            raise ValueError("BGP AS 번호를 못 찾음")
        asn = m.group(1)
        desc = re.search(r"Description: (\S+)", out)
        cmds = (["configure", f"router bgp {asn}", f"default neighbor {ip} shutdown", "end"] if plat == "eos"
                else [f"router bgp {asn}", f"neighbor {ip}", "no shutdown"])
        undo = (["configure", f"router bgp {asn}", f"neighbor {ip} shutdown", "end"] if plat == "eos"
                else [f"router bgp {asn}", f"neighbor {ip}", "shutdown"])
        return {"device": dev, "platform": plat, "neighbor": ip, "asn": asn, "pre_state": f"BGP state {st.group(1) if st else '?'}",
                "commands": cmds, "rollback": undo,
                "blast_radius": [f"{dev} ↔ {ip}" + (f" ({desc.group(1)})" if desc else "") + " BGP 세션 하나와 그 세션으로 오가는 EVPN 경로"],
                "post_check": "이웃이 Established 가 되는지 (최대 120초)",
                "note": "이웃 자체에 걸린 shutdown 만 푼다 (peer-group · template 의 shutdown 이면 실행 직전 확인에서 멈춤)"}
    raise ValueError(f"정해진 조치는 {', '.join(TRUSTED)} 뿐")


def propose_action(action: str, title: str, reason: str, target_commit: str = "", sites: list | None = None,
                   device: str = "", interface: str = "", neighbor: str = "") -> dict:
    """조치안을 만든다 (계산만). 실제 실행은 사람의 승인 버튼 뒤 캔버스 서버가 한다."""
    if action not in ACTIONS and action not in TRUSTED:
        raise ValueError(f"action 은 {', '.join(list(ACTIONS) + list(TRUSTED))} 중 하나")
    sites = [s.upper() for s in (sites or []) if s.upper() in ("A", "B")]
    title, reason = " ".join(title.split())[:80], " ".join(reason.split())[:200]
    if not title or not reason:
        raise ValueError("title 과 reason 을 넣으세요")
    if action in TRUSTED:
        plan = dict(trusted_check(action, device, interface, neighbor), what=TRUSTED[action])
        return {"proposal": {"action": action, "title": title, "reason": reason, "target_commit": "", "sites": [],
                             "device": plan["device"], "interface": plan.get("interface", ""), "neighbor": plan.get("neighbor", "")},
                "plan": plan,
                "note": ("조치안을 캔버스에 올렸다. 캔버스 서버가 변경 전 백업과 지금 설정을 비교해 되돌릴 명령을 붙인다 "
                         "(허용 범위 밖이거나 차이가 없으면 조치안이 '해당 없음'으로 바뀐다). " if action == "config_revert" else "조치안을 캔버스에 올렸다. ")
                        + "사람이 승인해야 실행된다 (실행 직전에 상태를 다시 확인하고, 실행 뒤 자동 확인). 결과는 기다리지 말고 진단을 마무리하라."}
    plan: dict = {"what": ACTIONS[action]}
    if action == "deploy":
        plan["devices"] = [d for d in mfo_preview() if "device" in d and (not sites or d["site"] in sites)]
        if not plan["devices"]:
            plan["note"] = "최신 백업 기준으로 넣을 줄이 없음. 먼저 read 로 설정을 다시 읽어 보는 것을 권함"
    elif action == "restore":
        if not re.fullmatch(r"[0-9a-f]{6,40}", target_commit or ""):
            raise ValueError("restore 는 target_commit (mfo_policy 의 history 에 있는 버전) 이 필요")
        p = mfo().plan("/api/restore/plan", {"target": target_commit})
        plan["policy_diff"] = p["diff"][:4000]
        plan["reclaim"] = [{"device": d["device"], "lines": [m + " " + l for m, l in d["lines"]][:30]} for d in p["reclaim"]]
    return {"proposal": {"action": action, "title": title, "reason": reason, "target_commit": target_commit,
                         "sites": sites}, "plan": plan,
            "note": "조치안을 캔버스에 올렸다. 사람이 승인해야 실행된다. 결과는 기다리지 말고 진단을 마무리하라."}


# ---------------------------------------------------------------- 데이터 품질 (12/13)
HEALTH = DATA / "health.json"   # 캔버스 서버가 15분마다 Zabbix 를 읽어 만든다 (canvas/health.py)


def data_health(host: str = "") -> dict:
    """믿기 어려운 Zabbix 값 목록 (수집 끊김 · 미지원 · 멈춘 카운터 · 말이 안 되는 값)."""
    if not HEALTH.exists():
        return {"note": "아직 점검 결과가 없음"}
    h = json.loads(HEALTH.read_text())
    iss = [i for i in h["issues"] if not host or i["host"].lower() == host.lower()]
    return {"checked_at": h["at"], "summary": h["summary"], "issues": iss[:60],
            "more": max(0, len(iss) - 60), "note": "여기 나온 항목 값은 근거로 쓰지 말고 장비 출력으로 확인하라"}


# ---------------------------------------------------------------- 기록 (재생 모드 원본)
def record(tool: str, args: dict, result) -> None:
    path = os.environ.get("NETMCP_RUN_LOG")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": time.time(), "tool": tool, "args": args, "result": result}, ensure_ascii=False) + "\n")

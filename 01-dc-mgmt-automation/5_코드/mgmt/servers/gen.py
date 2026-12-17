#!/usr/bin/env python3
"""servers.yml → 서버별 설정 묶음 (mgmt/servers/out/<서버>/) 생성.

사용:  mgmt/servers/gen            # classroom_ip 가 비어 있으면 멈춤
       mgmt/servers/gen --preview  # 빈 주소를 10.99.34.0 자리 표시로 채워 미리 보기
생성물: netplan.yaml, ufw.sh, chrony.conf, rsyslog-mfo.conf, mfo-hosts.json(syslog 주소→장비 이름), zabbix_agent2.conf,
        (사이트) zabbix_proxy.conf, bootstrap.sh
"""
import argparse
import ipaddress
import json
import os
import re
import sys

import jinja2
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CLASSROOM = ipaddress.ip_network("10.99.34.0/24")
INTERNET = ipaddress.ip_network("203.0.113.0/24")
POOL = (ipaddress.ip_address("203.0.113.101"), ipaddress.ip_address("203.0.113.150"))
FILES = {"netplan.yaml": "netplan.yaml.j2", "ufw.sh": "ufw.sh.j2", "chrony.conf": "chrony.conf.j2",
         "rsyslog-mfo.conf": "rsyslog.conf.j2", "zabbix_agent2.conf": "zabbix_agent2.conf.j2",
         "bootstrap.sh": "bootstrap.sh.j2", "snmptrap.sh": "snmptrap.sh.j2"}


def load(path=os.path.join(HERE, "servers.yml")):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def validate(data, preview=False):
    E = []
    c, servers = data["common"], data["servers"]
    seen = set()
    for s in servers:
        n = s["name"]
        for key in ("mgmt_ip", "internet_ip", "classroom_ip"):
            v = s.get(key) or ""
            if key == "classroom_ip" and not v:
                if not preview:
                    E.append(f"{n}: classroom_ip(10.99.34.x) 비어 있음 — 배정 후 servers.yml 에 입력")
                continue
            try:
                ip = ipaddress.ip_address(v)
            except ValueError:
                E.append(f"{n}: {key} 형식 오류 {v!r}"); continue
            if ip in seen:
                E.append(f"{n}: {key} {ip} 중복")
            seen.add(ip)
            if key == "classroom_ip" and ip not in CLASSROOM:
                E.append(f"{n}: classroom_ip {ip} 가 {CLASSROOM} 밖")
            if key == "internet_ip" and not (POOL[0] <= ip <= POOL[1]):
                E.append(f"{n}: internet_ip {ip} 가 팀 공인 대역 .101~.150 밖")
            if key == "mgmt_ip":
                zone = ipaddress.ip_network(f"{s['mgmt_ip']}/{s['mgmt_prefix']}", strict=False)
                if ipaddress.ip_address(s["mgmt_gw"]) not in zone:
                    E.append(f"{n}: mgmt_gw 가 관리 존 밖")
    if c.get("classroom_routes") and ipaddress.ip_address(c["classroom_gw"]) not in CLASSROOM:
        E.append("common.classroom_gw 가 10.99.34.0/24 밖")
    if ipaddress.ip_address(c["internet_gw"]) not in INTERNET:
        E.append("common.internet_gw 가 203.0.113.0/24 밖")
    if len({s["role"] for s in servers if s["role"] == "central"}) != 1:
        E.append("central 역할 서버는 1대여야 함")
    return E


def syslog_names(data):
    """rsyslog lookup_table: 보낸 주소 → 장비 이름. 장비 목록·추가 호스트·관리 서버·관리 라우터 설정의 모든 주소"""
    root = os.path.dirname(os.path.dirname(HERE))
    names = {}

    def y(p):
        with open(p, encoding="utf-8") as f:
            return yaml.safe_load(f)
    for d in y(os.path.join(root, "mfo", "inventory", "devices.yml"))["devices"]:
        names[d["mgmt_ip"]] = d["name"]
    for h in y(os.path.join(root, "mgmt", "zabbix", "hosts_extra.yml"))["hosts"]:
        names.setdefault(h["ip"], h["name"])
    for s in data["servers"]:
        names[s["mgmt_ip"]] = s["name"]
    rdir = os.path.join(root, "mgmt", "routers")
    for fn in sorted(os.listdir(rdir)):
        if fn.startswith("MGMT-R-") and fn.endswith(".cfg"):
            with open(os.path.join(rdir, fn), encoding="utf-8") as f:
                for ip in re.findall(r"^ ip address (\S+) ", f.read(), re.M):   # 링크 주소로 와도 라우터 이름으로
                    names[ip] = fn[:-4]
    return json.dumps({"version": 1, "nomatch": "", "type": "string",
                       "table": [{"index": k, "value": v} for k, v in sorted(names.items())]}, ensure_ascii=False, indent=1) + "\n"


def render(data, preview=False, out=os.path.join(HERE, "out")):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(os.path.join(HERE, "templates")),
                             trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                             undefined=jinja2.StrictUndefined)
    c = data["common"]
    site_servers = [s["mgmt_ip"] for s in data["servers"] if s["role"] == "site"]
    result = {}
    for s in data["servers"]:
        s = dict(s)
        if not s.get("classroom_ip"):
            s["classroom_ip"] = "10.99.34.0"   # 미리 보기 자리 표시 (배포 금지)
        ctx = dict(s=s, c=c, site_servers=site_servers,
                   zone_net=str(ipaddress.ip_network(f"{s['mgmt_ip']}/{s['mgmt_prefix']}", strict=False)))
        files = dict(FILES)
        if s["role"] == "site":
            files["zabbix_proxy.conf"] = "zabbix_proxy.conf.j2"
        d = os.path.join(out, s["name"])
        os.makedirs(d, exist_ok=True)
        result[s["name"]] = {}
        for fn, tpl in files.items():
            text = env.get_template(tpl).render(**ctx)
            if preview and fn == "bootstrap.sh":
                text = text.replace("set -euo pipefail", "set -euo pipefail\necho '미리 보기용 파일 — 실행 금지 (classroom_ip 미입력)'; exit 1", 1)
            p = os.path.join(d, fn)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            if fn.endswith(".sh"):
                os.chmod(p, 0o755)
            result[s["name"]][fn] = text
        text = syslog_names(data)
        with open(os.path.join(d, "mfo-hosts.json"), "w", encoding="utf-8") as f:
            f.write(text)
        result[s["name"]]["mfo-hosts.json"] = text
    return result


def main():
    ap = argparse.ArgumentParser(description="관리 서버 설정 생성")
    ap.add_argument("--preview", action="store_true", help="강의실 주소가 비어 있어도 미리 보기 생성 (실행 금지 표시)")
    a = ap.parse_args()
    data = load()
    errs = validate(data, a.preview)
    if errs:
        print(f"[중단] 오류 {len(errs)}건")
        for e in errs:
            print("  -", e)
        return 1
    res = render(data, a.preview)
    for name, files in res.items():
        print(f"  {name:17} → mgmt/servers/out/{name}/  ({', '.join(files)})")
    if a.preview:
        print("미리 보기 — 강의실 주소가 자리 표시(10.99.34.0)라 bootstrap.sh 는 실행되지 않게 막아 둠")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""노드 한 대의 첫 부팅 설정(cloud-init)을 만든다 → VMX guestinfo 로 넣는다."""
import base64
import gzip
import json
import os
import uuid

import yaml


GROW = """#!/bin/sh
# 루트 LV 키우기 (여러 번 돌려도 됨): sda3 파티션 끝까지 + 붙은 데이터 디스크(sdb…)를 VG 에 합침
set -e
growpart /dev/sda 3 >/dev/null 2>&1 || true
pvresize /dev/sda3 >/dev/null 2>&1 || true
for d in /dev/sd[b-z]; do
  [ -b "$d" ] || continue
  pvs "$d" >/dev/null 2>&1 && continue
  blkid "$d" >/dev/null 2>&1 && continue          # 다른 용도로 쓰는 디스크는 건드리지 않음
  pvcreate -q "$d" && vgextend -q ubuntu-vg "$d"
done
lvextend -q -r -l +100%FREE /dev/ubuntu-vg/ubuntu-lv >/dev/null 2>&1 || true
"""


def _b64gz(text):
    return base64.b64encode(gzip.compress(text.encode())).decode()


def metadata(cfg, name, ip, mac):
    eth = {
        "match": {"macaddress": mac},
        "addresses": [f"{ip}/{cfg.cidr.prefixlen}"],
    }
    if cfg.gateway:
        eth["routes"] = [{"to": "default", "via": cfg.gateway}]
    if cfg.routes:
        eth.setdefault("routes", []).extend({"to": r["to"], "via": r["via"]} for r in cfg.routes)
    if cfg.dns:
        eth["nameservers"] = {"addresses": cfg.dns}
    return {
        "instance-id": f"{name}-{uuid.uuid4().hex[:8]}",
        "local-hostname": name,
        "network": {"version": 2, "ethernets": {"lk0": eth}},
    }


def _passhash(cfg):
    """콘솔 로그인 암호(선택). 해시만, 환경 변수로 받는다: openssl passwd -6"""
    env = cfg.raw.get("access", {}).get("password_hash_env")
    return os.environ.get(env, "") if env else ""


def userdata(cfg, name, ip, role, extra_keys=()):
    files = [{
        "path": "/etc/labkit/node.json", "permissions": "0644",
        "content": json.dumps({"name": name, "ip": ip, "role": role["name"]},
                              ensure_ascii=False, indent=1) + "\n",
    }]
    files.append({"path": "/usr/local/sbin/labkit-grow", "permissions": "0755", "content": GROW})
    for f in role.get("files", []):
        files.append({"path": f["path"], "permissions": str(f.get("mode", "0644")), "content": f["content"]})
    run = [["/usr/local/sbin/labkit-grow"]]
    if cfg.registry:
        files.append({"path": "/etc/docker/daemon.json", "permissions": "0644", "content": json.dumps({
            "log-driver": "json-file", "log-opts": {"max-size": "10m", "max-file": "3"},
            "insecure-registries": [cfg.registry]}) + "\n"})
        run.append("systemctl restart docker || true")
    run += role.get("run", [])
    run.append("mkdir -p /var/lib/labkit && date -u +%FT%TZ > /var/lib/labkit/ready")
    doc = {
        "hostname": name,
        "preserve_hostname": False,
        "manage_etc_hosts": True,
        "timezone": cfg.timezone,
        "ssh_pwauth": bool(cfg.raw.get("access", {}).get("password_auth", False)),
        "users": [{
            "name": cfg.ssh_user, "lock_passwd": False, "groups": ["sudo", "docker"],
            "sudo": "ALL=(ALL) NOPASSWD:ALL",          # 키로만 들어오므로 클라우드 이미지와 같게
            "shell": "/bin/bash", "ssh_authorized_keys": [*cfg.ssh_keys, *extra_keys],
            **({"passwd": _passhash(cfg)} if _passhash(cfg) else {}),
        }],
        "write_files": files,
        **({"chpasswd": {"expire": False}} if _passhash(cfg) else {}),
        **({"ntp": {"enabled": True, "ntp_client": "chrony", "servers": list(cfg.raw["ntp"])}}
           if cfg.raw.get("ntp") else {}),
        "runcmd": run,
        "final_message": "labkit: $hostname 준비 끝 ($UPTIME 초)",
    }
    return "#cloud-config\n" + yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=200)


def guestinfo(meta, user):
    return {
        "guestinfo.metadata": _b64gz(yaml.safe_dump(meta, sort_keys=False)),
        "guestinfo.metadata.encoding": "gzip+base64",
        "guestinfo.userdata": _b64gz(user),
        "guestinfo.userdata.encoding": "gzip+base64",
    }

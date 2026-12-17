#!/usr/bin/env python3
"""장비 목록(inventory/devices.yml) → Ansible 인벤토리(ansible/inventory.yml) 생성.

사용:  mfo/run inventory
그룹: nxos / eos (플랫폼), site_a / site_b (사이트), spine / leaf / border / bgw (역할)
      ztp_a / ztp_b — 장비 목록에 ztp: pending 인 증설 후보 (사이트 그룹에는 안 넣음, 12/01)
사이트 컨트롤러는 자기 사이트만 실행: ansible-playbook ... --limit site_a
"""
import os
import sys

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
import policy as P  # noqa: E402

MFO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
OUT = os.path.join(MFO, "ansible", "inventory.yml")


def build(inv):
    groups = {}

    def add(group, name, hostvars=None):
        groups.setdefault(group, {})[name] = hostvars

    for d in inv["devices"]:
        hv = {"ansible_host": d["mgmt_ip"], "mfo_site": d["site"], "mfo_role": d["role"]}
        add(d["platform"], d["name"], hv)               # 접속 정보는 플랫폼 그룹에 한 번만
        add(("ztp_" if d.get("ztp") == "pending" else "site_") + d["site"].lower(), d["name"])
        add(d["role"], d["name"])
    children = {g: {"hosts": hosts} for g, hosts in sorted(groups.items())}
    return {"all": {"children": children}}


def main():
    inv = P.load_yaml(os.path.join(MFO, "inventory", "devices.yml"))
    errs = P.validate_inventory(inv)
    if errs:
        print(f"[중단] 장비 목록 오류 {len(errs)}건")
        for e in errs[:10]:
            print("  -", e)
        return 1
    data = build(inv)
    head = ("# 자동 생성 파일 — 직접 고치지 말고 inventory/devices.yml 을 고친 뒤 'mfo/run inventory'\n")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(head)
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False, default_flow_style=False)
    n = len(inv["devices"])
    print(f"인벤토리 생성: {os.path.relpath(OUT)}  (장비 {n}대, 그룹 {len(data['all']['children'])}개)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

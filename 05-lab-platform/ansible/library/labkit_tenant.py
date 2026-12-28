#!/usr/bin/python
"""labkit 패브릭의 테넌트를 원하는 상태로 (있게 · 없게). 포털과 같은 길: 미리 보기 → 변경 요청 → (승인 → 적용 · 확인)."""

DOCUMENTATION = r"""
module: labkit_tenant
short_description: labkit 패브릭 테넌트 (VRF · L3 VNI · VLAN/VNI · 게이트웨이)
description:
  - 테넌트를 패브릭 의도에 넣거나 빼는 변경 요청을 만들고, approve 면 승인해 장비까지 적용한다.
  - 이미 원하는 상태면 아무것도 하지 않는다 (changed=false).
options:
  url: {description: 컨트롤러 주소 (https://…), required: true, type: str}
  token: {description: API 토큰 (설정 → API 토큰), required: true, type: str, no_log: true}
  fabric: {description: 패브릭 이름, required: true, type: str}
  name: {description: 테넌트 이름, required: true, type: str}
  l3vni: {type: int}
  l3vlan: {type: int}
  vlans: {description: "[{id, vni, gateway}]", type: list, elements: dict}
  state: {choices: [present, absent], default: present, type: str}
  approve: {description: 요청을 바로 승인해 적용, type: bool, default: true}
  confirm_high: {description: 영향 분석이 '높음' 인 요청도 승인 (지금 통신 중인 엔드포인트가 있는 VLAN 회수 등), type: bool, default: false}
  note: {description: 변경 요청에 남길 메모, type: str}
  validate_certs: {type: bool, default: false}
  timeout: {description: 작업 하나를 기다리는 최대 초, type: int, default: 1800}
"""

EXAMPLES = r"""
- labkit_tenant:
    url: https://10.99.34.120
    token: "{{ lookup('env', 'LABKIT_TOKEN') }}"
    fabric: pol
    name: GREEN
    l3vni: 50003
    l3vlan: 3903
    vlans: [{id: 50, vni: 10050, gateway: 192.168.50.1/24}]
"""

import json
import ssl
import time
import urllib.error
import urllib.request

from ansible.module_utils.basic import AnsibleModule


class Api:
    def __init__(self, url, token, verify):
        self.url, self.token = url.rstrip("/"), token
        self.ctx = None if verify else ssl._create_unverified_context()

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.url + path, data=data, method=method,
                                   headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, context=self.ctx, timeout=60) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error")
            except ValueError:
                msg = str(e)
            raise RuntimeError(f"{method} {path}: {e.code} {msg}")

    def wait(self, job, timeout):
        t = time.time()
        while time.time() - t < timeout:
            j = self.call("GET", f"/api/jobs/{job['id']}")
            if j["state"] != "running":
                return j
            time.sleep(5)
        raise RuntimeError(f"작업 {job['id']} 이 {timeout}초 안에 안 끝남")


def norm(t):
    return {"name": t["name"], "l3vni": int(t["l3vni"]), "l3vlan": int(t["l3vlan"]),
            "vlans": sorted(({"id": int(v["id"]), "vni": int(v["vni"]), "gateway": str(v["gateway"])} for v in t.get("vlans") or []),
                            key=lambda v: v["id"])}


def main():
    m = AnsibleModule(argument_spec=dict(
        url=dict(required=True), token=dict(required=True, no_log=True), fabric=dict(required=True), name=dict(required=True),
        l3vni=dict(type="int"), l3vlan=dict(type="int"), vlans=dict(type="list", elements="dict", default=[]),
        state=dict(choices=["present", "absent"], default="present"), approve=dict(type="bool", default=True),
        confirm_high=dict(type="bool", default=False),
        note=dict(), validate_certs=dict(type="bool", default=False), timeout=dict(type="int", default=1800)),
        required_if=[("state", "present", ("l3vni", "l3vlan"))], supports_check_mode=True)
    p = m.params
    api = Api(p["url"], p["token"], p["validate_certs"])
    try:
        cur = api.call("GET", f"/api/fabric/{p['fabric']}")["tenants"]
        others = [t for t in cur if t["name"] != p["name"]]
        have = next((t for t in cur if t["name"] == p["name"]), None)
        if p["state"] == "absent":
            if not have:
                m.exit_json(changed=False, msg="이미 없음")
            new = others
        else:
            want = norm({"name": p["name"], "l3vni": p["l3vni"], "l3vlan": p["l3vlan"], "vlans": p["vlans"]})
            if have and norm(have) == want:
                m.exit_json(changed=False, msg="이미 원하는 상태", tenant=want)
            new = others + [want]
        if m.check_mode:
            m.exit_json(changed=True, msg="바뀔 것 (check mode)", tenants=new)
        j = api.wait(api.call("POST", f"/api/fabric/{p['fabric']}/tenants/preview",
                              {"tenants": new, "note": p["note"] or f"Ansible labkit_tenant {p['name']} {p['state']}"}), p["timeout"])
        if j["state"] != "done":
            m.fail_json(msg="미리 보기 실패", log=j.get("log"))
        res = j["result"]
        out = {"request": res.get("request"), "changes": res.get("changes"), "impact": (res.get("impact") or {}).get("label"),
               "devices": {k: {"delete": len(v["delete"]), "add": len(v["add"])} for k, v in (res.get("devices") or {}).items()}}
        if not p["approve"]:
            m.exit_json(changed=True, msg="변경 요청만 만듦 — 포털에서 승인", **out)
        high = (res.get("impact") or {}).get("level") == "high"
        if high and not p["confirm_high"]:
            m.fail_json(msg="영향 높음 — 요청만 만들었습니다. 확인했으면 confirm_high: true 로 다시 돌리거나 포털에서 승인",
                        impact=res.get("impact"), **out)
        j = api.wait(api.call("POST", f"/api/fabric/{p['fabric']}/requests/{res['request']}/approve",
                              {"confirm": p["fabric"]} if high else {}), p["timeout"])
        if j["state"] != "done":
            m.fail_json(msg="적용 실패", log=j.get("log")[-20:], **out)
        r = j["result"]
        m.exit_json(changed=True, msg="적용 끝", compliant=r.get("compliant"), delta=r.get("delta"), backup=r.get("backup"), **out)
    except RuntimeError as e:
        m.fail_json(msg=str(e))


if __name__ == "__main__":
    main()

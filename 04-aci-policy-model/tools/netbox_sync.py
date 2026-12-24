#!/usr/bin/env python
"""8-10 NetBox 를 원본 데이터(SoT)로 — lab5 테넌트 정책 ↔ NetBox.

나눔: NetBox = 자원(테넌트 · VRF · RT · VLAN · VNI(L2VPN) · 서브넷 · Anycast GW · EPG 소속), git = 정책(계약)
  push   : tenants.yml(+lab8 EPG) → NetBox (있으면 맞추고 없으면 만듦, 몇 번 돌려도 같음)
  pull   : NetBox → tenants 목록 (lab5 형식) → out/tenants_from_netbox.yml
  check  : pull 결과가 tenants.yml 과 같은지 (왕복 일치)
  demo   : NetBox 에서 네트워크 하나 추가 → pull → lab5 검사 · 배치 계산(어느 장비에 들어가나) → NetBox 원복

NetBox: http://10.99.34.150:8000 (PNET 컨테이너, admin/CHANGE_ME). 토큰은 실행할 때 발급.
"""
import json
import os
import sys
import urllib.error
import urllib.request

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402

NB = os.environ.get("NETBOX_URL", "http://10.99.34.150:8000")
TENANT_CF = [("overlay", "text"), ("l3vni", "integer"), ("l3vni_vlan", "integer"), ("l3_multisite", "boolean"),
             ("external", "boolean")]
VLAN_CF = [("vni", "integer"), ("mfo_sites", "text"), ("bgw_l2", "boolean"), ("mfo_order", "integer")]
PREFIX_CF = [("epg", "text")]


class NetBox:
    def __init__(self):
        tok = os.environ.get("NETBOX_TOKEN")
        if not tok:
            r = self._raw("POST", "/api/users/tokens/provision/", {"username": "admin", "password": "CHANGE_ME",
                                                                    "description": "lab8 netbox_sync"}, auth=False)
            tok = f"nbt_{r['key']}.{r['token']}" if r.get("version") == 2 else r["key"]
            self.tid = r["id"]
        else:
            self.tid = None
        self.h = {"Authorization": ("Bearer " if tok.startswith("nbt_") else "Token ") + tok}

    def _raw(self, method, path, body=None, auth=True):
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if auth:
            h.update(self.h)
        req = urllib.request.Request(NB + path, json.dumps(body).encode() if body is not None else None, h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                txt = r.read()
                return json.loads(txt) if txt else {}
        except urllib.error.HTTPError as e:
            raise SystemExit(f"NetBox {method} {path}: {e.code} {e.read()[:300]}")

    def all(self, path, **q):
        q.setdefault("limit", 1000)
        qs = "&".join(f"{k}={v}" for k, v in q.items())
        return self._raw("GET", f"{path}?{qs}")["results"]

    def one(self, path, **q):
        r = self.all(path, **q)
        return r[0] if r else None

    def ensure(self, path, key, body):
        """key(dict) 로 찾고 없으면 만들고, 있으면 body 로 맞춤"""
        cur = self.one(path, **key)
        if cur is None:
            return self._raw("POST", path, body), "새로"
        diff = {k: v for k, v in body.items() if _val(cur.get(k)) != v}
        if diff:
            return self._raw("PATCH", f"{path}{cur['id']}/", diff), "고침"
        return cur, "같음"

    def close(self):
        if self.tid:
            self._raw("DELETE", f"/api/users/tokens/{self.tid}/")


def _val(v):
    if isinstance(v, dict) and "id" in v:
        return v["id"]
    if isinstance(v, dict) and "value" in v:
        return v["value"]
    if isinstance(v, list):
        return [_val(x) for x in v]
    return v


def slug(s):
    return s.lower().replace("_", "-")


def setup_schema(nb):
    for name, typ in TENANT_CF:
        nb.ensure("/api/extras/custom-fields/", {"name": name},
                  {"name": name, "type": typ, "object_types": ["tenancy.tenant"], "group_name": "MFO"})
    for name, typ in VLAN_CF:
        nb.ensure("/api/extras/custom-fields/", {"name": name},
                  {"name": name, "type": typ, "object_types": ["ipam.vlan"], "group_name": "MFO"})
    for name, typ in PREFIX_CF:
        nb.ensure("/api/extras/custom-fields/", {"name": name},
                  {"name": name, "type": typ, "object_types": ["ipam.prefix"], "group_name": "lab8 ACI"})
    sites = {}
    for code, label in (("A", "서울 (Site A)"), ("B", "부산 (Site B)")):
        s, _ = nb.ensure("/api/dcim/sites/", {"slug": f"site-{code.lower()}"},
                         {"name": f"Site {code}", "slug": f"site-{code.lower()}", "description": label})
        sites[code] = s["id"]
    return sites


def push(nb, m):
    sites = setup_schema(nb)
    stats = {}
    epg_of = {}
    for t, tp in m.pol.items():
        for e, nets in (tp.get("epgs") or {}).items():
            for n in nets:
                epg_of[(t, n)] = e
    for order, t in enumerate(m.base["tenants"]):
        name = t["name"]
        cf = {k: t.get(k) for k, _ in TENANT_CF}
        ten, st = nb.ensure("/api/tenancy/tenants/", {"slug": slug(name)},
                            {"name": name, "slug": slug(name), "description": t.get("description", "")[:200], "custom_fields": cf})
        stats[st] = stats.get(st, 0) + 1
        vrf_id = None
        if t.get("l3vni"):
            rt, _ = nb.ensure("/api/ipam/route-targets/", {"name": f"65000:{t['l3vni']}"},
                              {"name": f"65000:{t['l3vni']}", "tenant": ten["id"]})
            vrf, _ = nb.ensure("/api/ipam/vrfs/", {"name": name},
                               {"name": name, "tenant": ten["id"], "enforce_unique": False,
                                "import_targets": [rt["id"]], "export_targets": [rt["id"]],
                                "description": f"L3 VNI {t['l3vni']}"})
            vrf_id = vrf["id"]
        for i, n in enumerate(t.get("networks") or []):
            vl, _ = nb.ensure("/api/ipam/vlans/", {"vid": n["vlan"], "name": n["name"]},
                              {"vid": n["vlan"], "name": n["name"], "tenant": ten["id"], "status": "active",
                               "custom_fields": {"vni": n["vni"], "mfo_sites": ",".join(n["sites"]),
                                                 "bgw_l2": bool(n.get("bgw_l2")), "mfo_order": order * 100 + i}})
            l2, _ = nb.ensure("/api/vpn/l2vpns/", {"identifier": n["vni"]},
                              {"name": f"VNI {n['vni']} {n['name']}", "slug": f"vni-{n['vni']}", "type": "vxlan-evpn",
                               "identifier": n["vni"], "tenant": ten["id"]})
            nb.ensure("/api/vpn/l2vpn-terminations/", {"l2vpn_id": l2["id"]},
                      {"l2vpn": l2["id"], "assigned_object_type": "ipam.vlan", "assigned_object_id": vl["id"]})
            gw = n.get("gw")
            per = gw.items() if isinstance(gw, dict) else ([(None, gw)] if gw else [])
            for site, g in per:
                import ipaddress
                iface = ipaddress.ip_interface(g)
                body = {"prefix": str(iface.network), "vrf": vrf_id, "tenant": ten["id"], "vlan": vl["id"], "status": "active",
                        "custom_fields": {"epg": epg_of.get((name, n["name"]))}}
                if site:
                    body.update(scope_type="dcim.site", scope_id=sites[site])
                nb.ensure("/api/ipam/prefixes/", {"prefix": str(iface.network), "vrf_id": vrf_id or "null"}, body)
                nb.ensure("/api/ipam/ip-addresses/", {"address": str(iface), "vrf_id": vrf_id or "null"},
                          {"address": str(iface), "vrf": vrf_id, "tenant": ten["id"], "role": "anycast", "status": "active",
                           "description": f"Anycast GW {n['name']}" + (f" ({site})" if site else "")})
    return stats


def pull(nb):
    tenants = []
    for ten in nb.all("/api/tenancy/tenants/"):
        cf = ten.get("custom_fields") or {}
        t = {"name": ten["name"], "description": ten.get("description") or ""}
        for k, _ in TENANT_CF:
            if cf.get(k) is not None:
                t[k] = cf[k]
        nets = []
        for vl in nb.all("/api/ipam/vlans/", tenant_id=ten["id"]):
            vcf = vl.get("custom_fields") or {}
            gws = {}
            for p in nb.all("/api/ipam/prefixes/", vlan_id=vl["id"]):
                vrf_q = p["vrf"]["id"] if p.get("vrf") else "null"
                ip = next((a for a in nb.all("/api/ipam/ip-addresses/", parent=p["prefix"], vrf_id=vrf_q, role="anycast")), None)
                if not ip:
                    continue
                site = None
                if p.get("scope_type") == "dcim.site" and p.get("scope"):
                    site = p["scope"]["name"].split()[-1]
                gws[site] = ip["address"]
            gw = None if not gws else (gws[None] if list(gws) == [None] else {k: gws[k] for k in sorted(gws)})
            n = {"name": vl["name"], "vlan": vl["vid"], "vni": vcf.get("vni"), "gw": gw,
                 "sites": (vcf.get("mfo_sites") or "").split(",") if vcf.get("mfo_sites") else []}
            if vcf.get("bgw_l2"):
                n["bgw_l2"] = True
            nets.append((vcf.get("mfo_order") or 0, n))
        t["networks"] = [n for _, n in sorted(nets, key=lambda x: x[0])]
        order = min([o for o, _ in nets], default=10 ** 6)
        tenants.append((order, t))
    return [t for _, t in sorted(tenants, key=lambda x: x[0])]


def norm(ts):
    keys = ["name", "description", "overlay", "l3vni", "l3vni_vlan", "l3_multisite", "external"]
    out = []
    for t in ts:
        d = {k: t.get(k) for k in keys if t.get(k) not in (None, "")}
        d["description"] = (t.get("description") or "")[:200]
        d["networks"] = [{k: n.get(k) for k in ("name", "vlan", "vni", "gw", "sites") if n.get(k) is not None}
                         | ({"bgw_l2": True} if n.get("bgw_l2") else {}) for n in t.get("networks") or []]
        out.append(d)
    return out


def check(nb, m):
    got = pull(nb)
    a, b = norm(m.base["tenants"]), norm(got)
    os.makedirs(os.path.join(LAB8, "out"), exist_ok=True)
    yaml.safe_dump({"tenants": got}, open(os.path.join(LAB8, "out", "tenants_from_netbox.yml"), "w"),
                   allow_unicode=True, sort_keys=False, width=140)
    diffs = []
    if len(a) != len(b):
        diffs.append(f"테넌트 수 {len(a)} vs {len(b)}")
    for x, y in zip(a, b):
        if x != y:
            diffs.append(f"{x['name']}: 파일 {json.dumps(x, ensure_ascii=False)[:200]}\n   NetBox {json.dumps(y, ensure_ascii=False)[:200]}")
    return got, diffs


def demo(nb, m):
    import policy as P
    ten = nb.one("/api/tenancy/tenants/", slug="tn-daehan-pay")
    vrf = nb.one("/api/ipam/vrfs/", name="TN-DAEHAN-PAY")
    site_b = nb.one("/api/dcim/sites/", slug="site-b")
    print("NetBox 에서 TN-DAEHAN-PAY 에 PAY-API (VLAN 222, VNI 10222, 10.2.222.1/24, Site B) 추가")
    vl = nb._raw("POST", "/api/ipam/vlans/", {"vid": 222, "name": "PAY-API", "tenant": ten["id"], "status": "active",
                                              "custom_fields": {"vni": 10222, "mfo_sites": "B", "mfo_order": 699}})
    pf = nb._raw("POST", "/api/ipam/prefixes/", {"prefix": "10.2.222.0/24", "vrf": vrf["id"], "tenant": ten["id"], "vlan": vl["id"],
                                                 "status": "active", "scope_type": "dcim.site", "scope_id": site_b["id"]})
    ip = nb._raw("POST", "/api/ipam/ip-addresses/", {"address": "10.2.222.1/24", "vrf": vrf["id"], "tenant": ten["id"],
                                                     "role": "anycast", "status": "active"})
    try:
        got, diffs = check(nb, m)
        newpol = dict(m.base, tenants=got)
        E, W = P.validate(newpol)
        inv = m.inv
        placed = []
        for d in inv["devices"]:
            if d.get("ztp") == "pending":
                continue
            _, nets = P.placement(newpol, d)
            if any(n["name"] == "PAY-API" for n in nets):
                placed.append(d["name"])
        lines = ["## NetBox 변경 → 정책 파일 시연", "", "- NetBox 에 PAY-API(VLAN 222 · VNI 10222 · 10.2.222.1/24 · Site B) 추가",
                 f"- pull 결과 차이: {len(diffs)}건 (PAY-API 1건이 정상)",
                 f"- lab5 정책 검사: 오류 {len(E)} · 경고 {len(W)}" + (f" — {E[:2]}" if E else ""),
                 f"- 배치 계산: PAY-API 가 들어갈 장비 = {', '.join(placed)}",
                 "- 이 파일을 MFO 콘솔에 올리면 그 장비들에 VLAN·VNI·SVI 설정이 생성됨 (여기서는 배포 안 함)"]
        print("\n".join(lines))
        return lines
    finally:
        nb._raw("DELETE", f"/api/ipam/ip-addresses/{ip['id']}/")
        nb._raw("DELETE", f"/api/ipam/prefixes/{pf['id']}/")
        nb._raw("DELETE", f"/api/ipam/vlans/{vl['id']}/")
        print("NetBox 시연 객체 지움")


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "check"
    m = M.Model(os.path.join(LAB8, "policy", "aci.yml"))
    nb = NetBox()
    try:
        out = ["# 8-10 NetBox 를 원본 데이터로", "", f"- NetBox {NB}", ""]
        if act in ("push", "all"):
            st = push(nb, m)
            print("push:", st)
            out.append(f"- push: 테넌트 {st}")
            cnt = {p: len(nb.all(p)) for p in ("/api/tenancy/tenants/", "/api/ipam/vrfs/", "/api/ipam/route-targets/",
                                                 "/api/ipam/vlans/", "/api/vpn/l2vpns/", "/api/ipam/prefixes/", "/api/ipam/ip-addresses/")}
            out.append("- NetBox 객체 수: " + ", ".join(f"{k.split('/')[-2]} {v}" for k, v in cnt.items()))
        if act in ("check", "all"):
            _, diffs = check(nb, m)
            print("왕복 차이:", len(diffs), *diffs, sep="\n")
            out.append(f"- 왕복(파일 → NetBox → 파일): 차이 {len(diffs)}건" + (" — 일치" if not diffs else ""))
            out += [f"  - {d}" for d in diffs]
        if act in ("demo", "all"):
            out += [""] + demo(nb, m)
        open(os.path.join(LAB8, "out", "netbox.md"), "w").write("\n".join(out) + "\n")
    finally:
        nb.close()


if __name__ == "__main__":
    main()

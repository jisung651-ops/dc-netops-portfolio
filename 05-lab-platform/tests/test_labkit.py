"""ESXi 없이 도는 단위 시험:  python -m unittest discover -s tests"""
import base64
import gzip
import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_PLAT = tempfile.TemporaryDirectory()                     # 포털 상태(세션 키 · 감사 · 비밀 열쇠)를 홈 폴더에 쓰지 않게
os.environ.setdefault("LABKIT_PLATFORM", _PLAT.name)

from labkit import catalog, cloudinit, config, ipam, nodes  # noqa: E402

CFG = textwrap.dedent("""
    esxi: {host: 192.0.2.10, user: root, password_env: LK_TEST_PASS, datastore: ds1, portgroup: VM Network}
    images: {node-2404: labkit/images/node.vmdk}
    network:
      cidr: 192.0.2.0/24
      pool: 192.0.2.121-192.0.2.125, 192.0.2.130
      gateway: null
      routes: [{to: 198.51.100.0/24, via: 192.0.2.254}]
      dns: [192.0.2.53]
    access: {user: ubuntu, ssh_keys: ["ssh-ed25519 AAAATEST lk-test"]}
    roles_dir: {roles}
    apps_dir: {apps}
""")


class FakeEsx:
    dry = True

    def __init__(self, nodes=()):
        self._n = list(nodes)

    def nodes(self, everyone=False):
        return self._n


def load_cfg(roles=None, apps=None):
    d = tempfile.mkdtemp()
    p = Path(d) / "labkit.yml"
    p.write_text(CFG.replace("{roles}", str(roles or ROOT / "roles")).replace("{apps}", str(apps or ROOT / "apps")))
    os.environ["LK_TEST_PASS"] = "x"
    return config.load(str(p))


def unb64(s):
    return gzip.decompress(base64.b64decode(s)).decode()


class Config(unittest.TestCase):
    def test_pool_and_secret(self):
        c = load_cfg()
        self.assertEqual(c.pool, ["192.0.2.121", "192.0.2.122", "192.0.2.123", "192.0.2.124", "192.0.2.125",
                                  "192.0.2.130"])
        self.assertEqual(c.esxi_password, "x")
        self.assertEqual(c.govc_env["GOVC_URL"], "https://192.0.2.10/sdk")

    def test_pool_outside_cidr(self):
        with self.assertRaises(ValueError):
            config._pool("10.0.0.1-10.0.0.2", config.ipaddress.ip_network("192.0.2.0/24"))

    def test_example_has_no_secret(self):
        text = (ROOT / "labkit.example.yml").read_text()
        self.assertIn("password_env", text)
        self.assertNotRegex(text, r"(?i)password:\s*\S")


class Ipam(unittest.TestCase):
    def test_mac_is_vmware_manual_range(self):
        self.assertEqual(ipam.mac_for("10.99.34.121"), "00:50:56:3a:22:79")
        self.assertLessEqual(int(ipam.mac_for("10.99.255.255").split(":")[3], 16), 0x3F)

    def test_pick_skips_used(self):
        used = [{"labkit": {"ip": "192.0.2.121"}}, {"labkit": {"ip": "192.0.2.122"}}]
        pool = load_cfg().pool
        self.assertEqual(ipam.pick(pool, used, check_arp=False), "192.0.2.123")
        with self.assertRaises(ValueError):
            ipam.pick(pool, used, want="192.0.2.121", check_arp=False)
        with self.assertRaises(ValueError):
            ipam.pick(pool, used, want="192.0.2.200", check_arp=False)
        net = config.ipaddress.ip_network("192.0.2.0/24")
        self.assertEqual(ipam.pick(pool, used, want="192.0.2.120", check_arp=False, net=net), "192.0.2.120")
        with self.assertRaises(ValueError):
            ipam.pick(pool, used, want="198.51.100.1", check_arp=False, net=net)


class Catalog(unittest.TestCase):
    def test_roles_load(self):
        rs = catalog.roles(load_cfg())
        self.assertIn("base", rs)
        for r in rs.values():
            self.assertTrue(r.get("summary"), r["name"])
            self.assertTrue(r.get("check"), r["name"])
            self.assertGreaterEqual(r["size"]["disk"], 25, "이미지(25GB)보다 작을 수 없음")
            self.assertLessEqual(len(r["summary"]), 16, f"{r['name']}: 카드에 보이는 요약은 짧게 (자세한 건 detail)")
            self.assertTrue(r.get("detail"), r["name"])
            known = catalog.apps(load_cfg())
            for a in r.get("suggest", []):
                self.assertIn(a, known, f"{r['name']}: 추천 앱 {a} 없음")

    def test_unknown_key_rejected(self):
        d = Path(tempfile.mkdtemp())
        (d / "x.yml").write_text("name: x\nsumary: 오타\n")
        with self.assertRaises(catalog.CatalogError):
            catalog.roles(load_cfg(roles=d))

    def test_apps_load(self):
        for a in catalog.apps(load_cfg()).values():
            self.assertTrue(Path(a["dir"], "compose.yml").exists())


class CloudInit(unittest.TestCase):
    def test_render(self):
        c = load_cfg()
        p = nodes.plan(c, "sw-test", "syslog", esx=FakeEsx(), check_arp=False)
        meta = yaml.safe_load(unb64(p["guestinfo"]["guestinfo.metadata"]))
        eth = meta["network"]["ethernets"]["lk0"]
        self.assertEqual(eth["match"]["macaddress"], p["mac"])
        self.assertEqual(eth["addresses"], ["192.0.2.121/24"])
        self.assertEqual(eth["routes"], [{"to": "198.51.100.0/24", "via": "192.0.2.254"}])
        self.assertEqual(meta["local-hostname"], "sw-test")
        user = unb64(p["guestinfo"]["guestinfo.userdata"])
        self.assertTrue(user.startswith("#cloud-config\n"))
        u = yaml.safe_load(user)
        self.assertEqual(u["users"][0]["ssh_authorized_keys"], ["ssh-ed25519 AAAATEST lk-test"])
        self.assertIn("NOPASSWD", u["users"][0]["sudo"])      # 배포 이미지는 암호가 잠겨 있음
        paths = [f["path"] for f in u["write_files"]]
        self.assertIn("/etc/rsyslog.d/10-labkit-remote.conf", paths)
        self.assertIn("/usr/local/sbin/labkit-grow", paths)
        self.assertEqual(u["runcmd"][0], ["/usr/local/sbin/labkit-grow"])
        self.assertIn("/var/lib/labkit/ready", u["runcmd"][-1])
        self.assertEqual(p["guestinfo"]["guestinfo.userdata.encoding"], "gzip+base64")

    def test_ntp_optional(self):
        c = load_cfg()
        u = yaml.safe_load(cloudinit.userdata(c, "n1", "192.0.2.121", catalog.role(c, "base")))
        self.assertNotIn("ntp", u)                       # 기본: ESXi 호스트 시계
        c.raw["ntp"] = ["192.0.2.123"]
        u = yaml.safe_load(cloudinit.userdata(c, "n1", "192.0.2.121", catalog.role(c, "base")))
        self.assertEqual(u["ntp"]["servers"], ["192.0.2.123"])

    def test_size_override_and_name(self):
        c = load_cfg()
        p = nodes.plan(c, "t1", "base", cpu=8, disk=80, esx=FakeEsx(), check_arp=False)
        self.assertEqual((p["cpu"], p["mem"], p["disk"], p["vm"]), (8, 2048, 80, "lk-t1"))
        for bad in ("A", "x", "bad_name", "-x", "x" * 31):
            with self.assertRaises(ValueError):
                nodes.plan(c, bad, "base", esx=FakeEsx(), check_arp=False)

    def test_guestinfo_fits_vmx(self):
        c = load_cfg()
        for r in catalog.roles(c):
            p = nodes.plan(c, "n1", r, esx=FakeEsx(), check_arp=False)
            self.assertLess(len(p["guestinfo"]["guestinfo.userdata"]), 64 * 1024, r)



class TestAppliance(unittest.TestCase):
    """첫 설정 마법사 입력 검증 · OVA 용 OVF 정리"""

    def setUp(self):
        from labkit import setup
        self.setup = setup
        self.tmp = tempfile.TemporaryDirectory()
        setup.BUNDLE = Path(self.tmp.name)
        (setup.BUNDLE / "node-2404-v2.vmdk").write_bytes(b"x")
        self.form = {"host": "192.0.2.10", "user": "root", "password": "pw", "datastore": "ds1",
                     "portgroup": "VM Network", "folder": "labkit", "cidr": "192.0.2.0/24",
                     "pool": "192.0.2.121-192.0.2.139", "gateway": "", "dns": "192.0.2.53",
                     "routes": "10.0.0.0/8 via 192.0.2.254", "web_password": "longenough",
                     "ssh_keys": "ssh-ed25519 AAAAADMIN admin\nnot-a-key"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_setup_build(self):
        d, c = self.setup.build(self.form, "ssh-ed25519 AAAACTL labkit-controller", "192.0.2.120")
        self.assertEqual(d["images"], {"node-2404-v2": "labkit/images/node-2404-v2.vmdk"})
        self.assertEqual(d["registry"], "192.0.2.120:5000")
        self.assertEqual(d["access"]["ssh_keys"], ["ssh-ed25519 AAAACTL labkit-controller", "ssh-ed25519 AAAAADMIN admin"])
        self.assertEqual(c.routes, [{"to": "10.0.0.0/8", "via": "192.0.2.254"}])
        self.assertEqual(len(c.pool), 19)
        self.assertNotIn("pw", yaml.safe_dump(d))          # 암호는 설정 파일에 안 들어감

    def test_setup_rejects(self):
        for k, v in (("pool", "192.0.2.115-192.0.2.125"), ("web_password", "short"), ("gateway", "198.51.100.1"),
                     ("routes", "10.0.0.0/8 192.0.2.254"), ("pool", "198.51.100.1-198.51.100.5")):
            with self.assertRaises(ValueError, msg=k):
                self.setup.build({**self.form, k: v}, "ssh-ed25519 AAAACTL x", "192.0.2.120")

    def test_parse_neigh(self):
        from labkit import ipam
        out = ("192.0.2.140 dev ens34 lladdr 00:50:56:3a:02:8c DELAY\n"       # 지운 내 노드의 흔적
               "192.0.2.141 dev ens34 lladdr 00:50:56:aa:bb:cc DELAY\n"       # 모르는 장비
               "192.0.2.142 dev ens34 lladdr 00:50:56:3a:02:8e REACHABLE\n"   # 지금 응답함
               "192.0.2.143 dev ens34 INCOMPLETE\n")
        ips = ["192.0.2.140", "192.0.2.141", "192.0.2.142", "192.0.2.143"]
        self.assertEqual(ipam.parse_neigh(out, ips), {"192.0.2.141", "192.0.2.142"})

    def test_portgroup_of(self):
        """MAC 이 맞으면 IP 보다 먼저 (콘솔에서 IP 를 막 바꾼 직후) · docker 브리지 MAC 은 안 셈"""
        from labkit.esxi import Esxi
        esx = Esxi.__new__(Esxi)
        esx.vms = lambda: [
            {"vm": "other", "guest_ip": "192.0.2.118", "nics": [("00:0c:29:00:00:01", "DCI-A1")]},   # 옛 IP 를 쓰던 VM
            {"vm": "ctl", "guest_ip": "192.0.2.50", "nics": [("00:0c:29:85:f0:90", "VM Network")]},
        ]
        self.assertEqual(esx.portgroup_of("192.0.2.118", ["00:0C:29:85:F0:90"]), "VM Network")
        self.assertEqual(esx.portgroup_of("192.0.2.50", []), "VM Network")
        self.assertIsNone(esx.portgroup_of("192.0.2.99", ["00:0c:29:ff:ff:ff"]))
        net = Path(self.tmp.name) / "net"
        for dev, mac in (("lo", "00:00:00:00:00:00"), ("ens33", "00:0c:29:85:f0:90"), ("docker0", "02:42:00:00:00:01")):
            (net / dev).mkdir(parents=True)
            (net / dev / "address").write_text(mac + "\n")
        self.assertEqual(self.setup.own_macs(str(net)), ["00:0c:29:85:f0:90"])

    def test_node_owner(self):
        """같은 ESXi 를 쓰는 다른 컨트롤러의 노드는 목록에서 빠지고, 지우기 · 같은 이름 만들기는 거절. 주인 없는 예전 노드는 보임"""
        from labkit.esxi import Esxi, EsxiError
        esx = Esxi.__new__(Esxi)
        esx.cfg = type("C", (), {"folder": "labkit-ctl4"})()
        esx.dry = False
        esx.vms = lambda: [
            {"vm": "lk-a", "labkit": {"name": "a", "owner": "labkit-ctl4"}},
            {"vm": "lk-t1", "labkit": {"name": "t1", "owner": "labkit-ctl3"}},
            {"vm": "lk-old", "labkit": {"name": "old"}},
            {"vm": "esx-vm", "labkit": None},
        ]
        self.assertEqual([v["vm"] for v in esx.nodes()], ["lk-a", "lk-old"])
        self.assertEqual(len(esx.nodes(everyone=True)), 3)
        with self.assertRaisesRegex(EsxiError, "다른 컨트롤러"):
            esx.destroy("lk-t1")
        with self.assertRaisesRegex(EsxiError, "다른 컨트롤러"):
            esx.create("lk-t1", "img", 1, 512, 10, "00:50:56:00:00:01", {}, {})

    def test_local_ref(self):
        from labkit.controller import local_ref
        for src, want in (("postgres:16-alpine", "postgres:16-alpine"), ("docker.io/prom/prometheus:v3", "prom/prometheus:v3"),
                          ("ghcr.io/openconfig/gnmic:0.40.0", "openconfig/gnmic:0.40.0"), ("grafana/grafana:11", "grafana/grafana:11"),
                          ("localhost:5000/x/y:1", "x/y:1")):
            self.assertEqual(local_ref(src), want)

    def test_code_format(self):
        c = self.setup.new_code()
        self.assertRegex(c, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertFalse(set(c) & set("01IOZSB"))                          # 콘솔 글꼴에서 헷갈리는 글자 없음
        self.assertEqual(self.setup.norm_code(" laf5-z2h3 "), "LAF5-22H3")  # 사람이 Z 로 읽어 넣어도 통과
        self.assertEqual(self.setup.norm_code("LAF5-22H3"), self.setup.norm_code("LAF5-ZZH3"))

    def test_fix_ovf(self):
        from labkit import appliance
        src = textwrap.dedent("""\
            <VirtualSystem ovf:id="lk-ab">
              <Info>A virtual machine</Info>
              <Name>lk-ab</Name>
              <AnnotationSection ovf:required="false"><Info>x</Info><Annotation>labkit:{&quot;role&quot;:&quot;controller&quot;}</Annotation></AnnotationSection>
              <vssd:VirtualSystemIdentifier>lk-ab</vssd:VirtualSystemIdentifier>
              <Item><rasd:Address>00:50:56:3a:22:7f</rasd:Address><rasd:ElementName>ethernet0</rasd:ElementName></Item>
              <vmw:ExtraConfig ovf:required="false" vmw:key="guestinfo.userdata" vmw:value="H4sI"/>
              <vmw:ExtraConfig ovf:required="false" vmw:key="nvram" vmw:value="lk-ab.nvram"/>
            </VirtualSystem>""")
        out = appliance._fix_ovf(src, "9.9.9", "lk-ab")
        self.assertIn('<VirtualSystem ovf:id="labkit-controller">', out)
        self.assertIn("<Product>labkit controller</Product>", out)
        for gone in ("00:50:56", "guestinfo", "labkit:{", "lk-ab"):
            self.assertNotIn(gone, out)
        hw = "<VirtualHardwareSection>\n  <Item/>\n  </VirtualHardwareSection>"
        out = appliance._timesync(hw)
        self.assertIn('vmw:key="time.synchronize.tools.startup" vmw:value="TRUE"', out)   # 켤 때 호스트 시계로
        self.assertTrue(out.rstrip().endswith("</VirtualHardwareSection>"))
        self.assertEqual(appliance._timesync(out), out)                                   # 두 번 넣지 않음



class FakeConsole:
    """콘솔 대본 재생: (보낸 줄 수가 이만큼 되면, 내보낼 출력)"""
    def __init__(self, script):
        self.script, self.sent = list(script), []

    def read(self, wait=0.3):
        if self.script and len(self.sent) >= self.script[0][0]:
            return self.script.pop(0)[1]
        return ""

    def write(self, s):
        self.sent.append(s.rstrip("\r"))

    def close(self):
        pass


def nxos_driver(fake):
    from labkit.fabric import term
    d = term.NxosDriver.__new__(term.NxosDriver)
    d.t, d.user, d.password, d.log, d.name, d.buf, d.trace = fake, "admin", "Lab-pass-1", lambda m: None, "s1", "", None
    return d

class TestFabric(unittest.TestCase):
    """패브릭 의도 → 계획·설정 · 검증 파서 (PNET 없이)"""

    def fab(self, leaf_image="veos-4.29.2F", **over):
        from labkit.fabric import model
        d = yaml.safe_load((ROOT / "fabric.example.yml").read_text())
        d["leaf"]["image"] = leaf_image
        d.update(over)
        return model.parse(d, {"LABKIT_FABRIC_PASS": "Lab-pass-1"})

    def test_plan_addressing(self):
        f = self.fab()
        s1, l2 = f.device("spine-1"), f.device("leaf-2")
        self.assertEqual((s1.asn, s1.lo0, s1.vtep), (65000, "10.0.0.1", ""))
        self.assertEqual((l2.asn, l2.lo0, l2.vtep), (65002, "10.0.0.4", "10.0.1.2"))
        up = l2.links[0]                                   # leaf-2 ↔ spine-1: n=2 → .4/.5
        self.assertEqual((up.ifname, up.ip, up.peer, up.peer_if, up.peer_ip), ("Ethernet1", "10.0.2.5", "spine-1", "Ethernet1/2", "10.0.2.4"))
        self.assertEqual([h.ip for h in f.hosts], ["192.168.10.101/24", "192.168.20.101/24", "192.168.10.102/24", "192.168.20.102/24"])
        self.assertEqual(l2.host_ports[0].ifname, "Ethernet3")
        self.assertEqual(f.lab, "labkit-demo")

    def test_rejects(self):
        from labkit.fabric import model
        with self.assertRaises(ValueError):                # NX-OSv 첫 부팅은 8자 이상
            d = yaml.safe_load((ROOT / "fabric.example.yml").read_text())
            model.parse(d, {"LABKIT_FABRIC_PASS": "cisco"})
        with self.assertRaises(ValueError):                # 강한 암호 검사가 켜져도 통과할 형식
            model.parse(yaml.safe_load((ROOT / "fabric.example.yml").read_text()), {"LABKIT_FABRIC_PASS": "lowercase9"})
        for bad in ({"leaf": {"count": 2, "image": "junos-1"}}, {"name": "Bad Name"},
                    {"tenants": [{"name": "A", "l3vni": 1, "vlans": [{"id": 10, "vni": 1, "gateway": "10.1.1.1/24"}]}]}):
            with self.assertRaises(ValueError):
                self.fab(**bad)

    def test_render_mixed_and_cisco_only(self):
        """같은 의도로 혼합(EOS 리프)과 시스코 단일(NX-OS 리프) — RT·게이트웨이 MAC 이 제조사와 무관하게 같아야 함"""
        from labkit.fabric import render
        for img, word in (("veos-4.29.2F", "ip address virtual 192.168.10.1/24"), ("nxosv9k-10.3.8-lite", "fabric forwarding mode anycast-gateway")):
            f = self.fab(img)
            lf = render.text(f, f.device("leaf-1"), "tenant")
            self.assertIn(word, lf)
            self.assertIn("65000:10010", lf)
            self.assertIn("65000:50001", lf)
            self.assertTrue("0000.2222.3333" in lf or "00:00:22:22:33:33" in lf)
            sp = render.text(f, f.device("spine-1"), "overlay")
            self.assertIn("retain route-target all", sp)
            self.assertEqual(render.lines(f, f.device("spine-1"), "tenant"), [])
            for d in f.devices:
                for st in render.STAGES:
                    self.assertNotIn("{{", render.text(f, d, st))
        # NX-OS 리프는 ARP 를 EVPN 으로 직접 답해야 같은 VLAN 이 리프를 넘는다 (TCAM 은 Day-0, 스파인은 안 넣음)
        f = self.fab("nxosv9k-10.3.8-lite")
        self.assertIn("suppress-arp", render.text(f, f.device("leaf-1"), "tenant"))
        self.assertIn("arp-ether 256 double-wide", render.text(f, f.device("leaf-1"), "day0"))
        self.assertNotIn("arp-ether", render.text(f, f.device("spine-1"), "day0"))

    def test_peer_states(self):
        from labkit.fabric import verify
        nx = {"TABLE_vrf": {"ROW_vrf": {"TABLE_af": {"ROW_af": [{"TABLE_saf": {"ROW_saf": {"TABLE_neighbor": {"ROW_neighbor": [
            {"neighborid": "10.0.2.1", "state": "Established"}, {"neighborid": "10.0.2.5", "state": "Idle"}]}}}}]}}}}
        eos = {"vrfs": {"default": {"peers": {"10.0.2.0": {"peerState": "Established"}, "10.0.2.2": {"peerState": "Active"}}}}}
        self.assertEqual(verify.peer_states(nx), {"10.0.2.1": "Established", "10.0.2.5": "Idle"})
        self.assertEqual(verify.peer_states(eos), {"10.0.2.0": "Established", "10.0.2.2": "Active"})
        self.assertEqual(verify.ping_ok("3 packets transmitted, 3 packets received, 0.00% packet loss"), 3)
        self.assertEqual(verify.ping_ok("3 packets transmitted, 2 received, 33% packet loss, time 10ms"), 2)
        nve = "Interface Peer-IP          State LearnType Uptime   Router-Mac\nnve1      10.0.1.2         Up    CP        00:01:02 5000.0001.0007"
        self.assertEqual(verify.vtep_peers("nxos", nve, "10.0.1.1"), ["10.0.1.2"])
        self.assertEqual(verify.vtep_peers("eos", "Remote VTEPS for Vxlan1:\n\nVTEP           Tunnel Type(s)\n10.0.1.1 unicast\n10.0.1.2 flood", "10.0.1.1"), ["10.0.1.2"])

    def test_nxos_first_boot_answers_once(self):
        """POAP 를 끊은 뒤 같은 질문이 시스템 로그로 다시 찍혀도 'yes' 를 또 보내지 않는다 (12/26 콘솔 기록 재현)"""
        log = ("2026 Dec 26 04:48:58 switch %$ VDC-1 %$ %POAP-2-POAP_INFO:   - Abort Power On Auto Provisioning "
               "[yes - continue with normal setup, skip - bypass password and basic configuration, no - continue "
               "with Power On Auto Provisioning] (yes/skip/no)[no]: \n")
        fake = FakeConsole([
            (0, "Starting Auto Provisioning ...\nAbort Power On Auto Provisioning [yes - "),
            (0, "continue with normal setup, skip - bypass password and basic configuration, no - continue with "
                "Power On Auto Provisioning] (yes/skip/no)[no]: "),
            (1, "yes\nDisabling POAP.......Disabling POAP\n" + log + "poap: Rolling back, please wait...\n"),
            (1, "         ---- System Admin Account Setup ----\n\nDo you want to enforce secure password standard (yes/no) [y]: "),
            (2, "no\n\n  Enter the password for \"admin\": "),
            (3, "\n  Confirm the password for \"admin\": "),
            (4, "\nWould you like to enter the basic configuration dialog (yes/no): "),
            (5, "no\n\nUser Access Verification\nswitch login: "),
            (6, "admin\nPassword: "),
            (7, "\nswitch# "),
            (8, "terminal length 0\nswitch# "),
            (9, "terminal width 511\nswitch# "),
        ])
        self.assertTrue(nxos_driver(fake).ready(timeout=10))
        self.assertEqual(fake.sent[:7], ["yes", "no", "Lab-pass-1", "Lab-pass-1", "no", "admin", "Lab-pass-1"])
        self.assertEqual(fake.sent.count("yes"), 1)

    def test_nxos_skip_poap_when_slow(self):
        """시스템이 늦게 올라오면 나오는 'Skip POAP?' 반복 질문에 yes 한 번, 그 뒤 관리자 설정 (12/26 leaf-1·2)"""
        q = "System is not fully online. Skip POAP? (yes/no)[n]: \n"
        fake = FakeConsole([
            (0, "Waiting for system online status before starting POAP ...\n" + q + q + q),
            (1, "yes\nAbort POAP.\n\n         ---- System Admin Account Setup ----\n\n"
                "Do you want to enforce secure password standard (yes/no) [y]: "),
            (2, "no\n  Enter the password for \"admin\": "),
            (3, "\n  Confirm the password for \"admin\": "),
            (4, "\nWould you like to enter the basic configuration dialog (yes/no): "),
            (5, "no\nswitch login: "),
            (6, "admin\nPassword: "),
            (7, "\nswitch# "),
            (8, "terminal length 0\nswitch# "),
            (9, "terminal width 511\nswitch# "),
        ])
        self.assertTrue(nxos_driver(fake).ready(timeout=10))
        self.assertEqual(fake.sent[:5], ["yes", "no", "Lab-pass-1", "Lab-pass-1", "no"])

    def test_nxos_save_waits_until_ready(self):
        """첫 부팅 직후 'system not ready' 로 저장이 거부되면 기다렸다 다시 (12/26 leaf-1·2)"""
        from unittest import mock
        fake = FakeConsole([
            (1, "copy running-config startup-config\nConfiguration update aborted: system not ready\nleaf-1# "),
            (2, "copy running-config startup-config\n[########################################] 100%\nCopy complete.\nleaf-1# "),
        ])
        d = nxos_driver(fake)
        with mock.patch("labkit.fabric.term.time.sleep"):
            d.save()
        self.assertEqual(fake.sent.count("copy running-config startup-config"), 2)

    def test_nxos_bash_shell_is_boot_failure(self):
        """부팅이 리눅스 셸로 떨어지면 프롬프트로 보지 않고 실패로 (초기화 재시도 대상, 12/26 leaf-2)"""
        from labkit.fabric import term
        fake = FakeConsole([(0, "....System is coming up ... Please wait ...\n..bash-4.4# ")])
        with self.assertRaises(term.ConsoleError) as c:
            nxos_driver(fake).ready(timeout=5)
        self.assertNotIsInstance(c.exception, term.ConfigError)
        self.assertEqual(fake.sent, [])
        self.assertTrue(term.ERROR_RE.search("bash: exec-timeout: command not found"))

    def test_pnet_relogin_when_kicked(self):
        """같은 계정이 다른 곳에서 로그인해 세션이 끊기면(90001) 다시 로그인·랩 합류 후 같은 요청 (12/26)"""
        from labkit.fabric import pnet
        p = pnet.Pnet("https://192.0.2.50", "labkit", "x")
        p.path = "/labkit-demo.unl"
        calls, kicked = [], [True]

        def fake(method, path, body=None):
            calls.append(path)
            if path == "/api/labs/session/nodes" and kicked[0]:
                kicked[0] = False
                raise pnet.PnetError("GET /api/labs/session/nodes: User is not authenticated or session timed out (90001).")
            if path == "/api/auth":
                return {"data": {"username": "labkit", "lab": 7}}
            return {"data": {}}
        p._req1 = fake
        p._req("GET", "/api/labs/session/nodes")
        self.assertEqual(calls, ["/api/labs/session/nodes", "/store/public/auth/login/login", "/api/auth",
                                 "/api/labs/session/factory/create", "/api/labs/session/nodes"])

    def test_pnet_relogin_once_for_threads(self):
        """세션 만료 뒤 두 스레드가 함께 끊겨도 로그인은 한 번만 (둘이 하면 뒤 로그인이 앞을 끊음, 12/26 dc2 RMA h2)"""
        import threading
        from labkit.fabric import pnet
        p = pnet.Pnet("https://192.0.2.50", "labkit", "x")
        p.path = "/labkit-demo.unl"
        logins, sess, lk = [], {"v": 0}, threading.Lock()
        barrier = threading.Barrier(2)

        def fake(method, path, body=None):
            if path == "/store/public/auth/login/login":
                with lk:
                    logins.append(1)
                    sess["v"] += 1
                return {}
            if path in ("/api/auth", "/api/labs/session/factory/create"):
                return {"data": {"username": "labkit", "lab": 7}}
            if sess["v"] == 0:                  # 아직 만료된 세션
                barrier.wait(timeout=5)
                raise pnet.PnetError(f"GET {path}: User is not authenticated or session timed out (90001).")
            return {"data": {"ok": path}}
        p._req1 = fake
        out, errs = [], []

        def go(n):
            try:
                out.append(p._req("GET", f"/api/labs/session/nodes/{n}"))
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=go, args=(i,)) for i in (1, 2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errs, [])
        self.assertEqual(len(out), 2)
        self.assertEqual(len(logins), 1)

    def test_nxos_loader_recovery(self):
        """첫 부팅 중 리셋돼 loader 로 떨어지면 bootflash 이미지로 부팅하고, POAP 질문에 처음부터 다시 답한다 (12/26 spine-2)"""
        prompt = "\r\n\rloader >" + " " * 20 + "\x08" * 20
        fake = FakeConsole([
            (0, "Abort Power On Auto Provisioning [yes - continue with normal setup] (yes/skip/no)[no]: "),
            (1, "yes\nDisabling POAP\npoap: Rolling back, please wait...\n[  764.807722] sysrq: Resetting\n"
                "No autoboot or failed autoboot. falling to loader \n                Loader Version 5.9.3.94\n" + prompt),
            (2, "dir\r\n\r\nbootflash::  \r\n\r\n  .rpmstore\r\n  nxos64-cs-lite.10.3.8.M.bin\r\n  bootflash_sync_list\r\n" + prompt),
            (3, "boot nxos64-cs-lite.10.3.8.M.bin\nBooting...\nAbort Power On Auto Provisioning [yes - continue] (yes/skip/no)[no]: "),
            (4, "yes\nDisabling POAP\nDo you want to enforce secure password standard (yes/no) [y]: "),
            (5, "no\n  Enter the password for \"admin\": "),
            (6, "\n  Confirm the password for \"admin\": "),
            (7, "\nWould you like to enter the basic configuration dialog (yes/no): "),
            (8, "no\nswitch login: "),
            (9, "admin\nPassword: "),
            (10, "\nswitch# "),
            (11, "terminal length 0\nswitch# "),
            (12, "terminal width 511\nswitch# "),
        ])
        self.assertTrue(nxos_driver(fake).ready(timeout=10))
        self.assertEqual(fake.sent[:5], ["yes", "dir", "boot nxos64-cs-lite.10.3.8.M.bin", "yes", "no"])

    def test_platform_catalog(self):
        from labkit.fabric import platforms
        rows, missing = platforms.catalog({"nxosv9k-10.3.8-lite", "veos-4.30.0F", "csr1000v-16"})
        self.assertEqual([r["image"] for r in rows], ["nxosv9k-10.3.8-lite", "veos-4.30.0F"])
        self.assertEqual(rows[1]["leaf"], "untested")
        self.assertIn("veos-4.29.2F", missing)
        self.assertEqual(platforms.PLATFORMS["nxos"].ifname(0), "mgmt0")
        self.assertEqual(platforms.PLATFORMS["eos"].ifname(3), "Ethernet3")


NX_RUN = """!Command: show running-config
version 10.3(8) Bios:version
hostname leaf-1
vlan 10
  name BLUE-V10
  vn-segment 10010
vlan 30
  vn-segment 10030
vrf context BLUE
  vni 50001
  rd auto
vrf context OLD
  vni 59999
vrf context management
interface nve1
  no shutdown
  host-reachability protocol bgp
  member vni 10010
    suppress-arp
    ingress-replication protocol bgp
  member vni 10030
  member vni 50001 associate-vrf
interface Vlan10
  no shutdown
  vrf member BLUE
evpn
  vni 10010 l2
    rd auto
"""


class FakeDev:
    """deploy.Run.driver 대신: running-config 를 주고 configure 로 받은 줄을 모은다"""
    def __init__(self, running):
        self.rc, self.sent, self.saved = running, [], 0

    def running(self):
        return self.rc

    def configure(self, lines, timeout=120):
        self.sent.append(list(lines))

    def save(self):
        self.saved += 1


class FakeRun:
    def __init__(self, devs):
        self.devs, self.log = devs, []

    def driver(self, name, platform, console=False):
        return self.devs[name]

    def each(self, items, fn):
        for it in items:
            fn(it)

    def say(self, m):
        self.log.append(m)

    def check(self, name):
        self.log.append(f"check {name}")


class TestPolicy(unittest.TestCase):
    """관리망 · 테넌트 정책 · 설정 비교 · API 클라이언트 (장비 없이)"""

    def raw(self, **over):
        d = yaml.safe_load((ROOT / "fabric.example.yml").read_text())
        d["spine"] = {"count": 1, "image": "nxosv9k-10.3.8-lite"}
        d["leaf"] = {"count": 2, "image": "veos-4.29.2F", "images": ["nxosv9k-10.3.8-lite", "veos-4.29.2F"]}
        d["mgmt"] = {"prefix": 24, "routes": [{"to": "198.51.100.0/24", "via": "192.0.2.254"}],
                     "ips": {"spine-1": "192.0.2.31", "leaf-1": "192.0.2.32", "leaf-2": "192.0.2.33"}}
        d.update(over)
        return d

    def fab(self, d=None):
        from labkit.fabric import model
        return model.parse(d or self.raw(), {"LABKIT_FABRIC_PASS": "Lab-pass-1"})

    def test_host_pairs_isolation(self):
        from labkit.fabric import verify
        d = self.raw()
        d["tenants"] = d["tenants"] + [{"name": "RED", "l3vni": 50002, "l3vlan": 3902,
                                        "vlans": [{"id": 30, "vni": 10030, "gateway": "192.168.30.1/24"}]}]
        f = self.fab(d)
        got = [(k, a.tenant, b.tenant, a.vlan, b.vlan) for k, a, b in verify.host_pairs(f)]
        kinds = {g[0]: g for g in got}
        self.assertEqual(set(kinds), {"L2", "L3", "격리"})
        self.assertEqual(kinds["L3"][1], kinds["L3"][2])          # L3 는 같은 테넌트끼리만
        self.assertNotEqual(kinds["격리"][1], kinds["격리"][2])

    def test_mgmt_and_mixed_leaves(self):
        from labkit.fabric import model, render
        f = self.fab()
        self.assertEqual([d.platform.name for d in f.devices], ["nxos", "nxos", "eos"])
        self.assertEqual(f.device("leaf-2").mgmt_ip, "192.0.2.33")
        self.assertEqual(f.mgmt["net"], "192.0.2.0/24")
        nx = render.text(f, f.device("leaf-1"), "day0")
        self.assertIn("ip address 192.0.2.32/24", nx)
        self.assertIn("nxapi use-vrf management", nx)
        self.assertIn("ip route 198.51.100.0/24 192.0.2.254", nx)
        eos = render.text(f, f.device("leaf-2"), "day0")
        self.assertIn("ip route vrf MGMT 198.51.100.0/24 192.0.2.254", eos)
        self.assertIn("management api http-commands", eos)
        self.assertNotIn("Management1", render.text(self.fab(self.raw(mgmt=None)), f.device("leaf-2"), "day0"))
        for bad in ({"spine-1": "192.0.2.31", "leaf-1": "192.0.2.31", "leaf-2": "192.0.2.33"},
                    {"spine-1": "192.0.2.31", "leaf-1": "192.0.2.32"},
                    {"spine-1": "192.0.2.31", "leaf-1": "192.0.2.32", "leaf-2": "198.51.100.1"}):
            with self.assertRaises(ValueError):
                model.parse(self.raw(mgmt={"ips": bad}), {"LABKIT_FABRIC_PASS": "Lab-pass-1"})
        self.assertEqual(model.device_names(self.raw()), ["spine-1", "leaf-1", "leaf-2"])

    def test_allocate_mgmt(self):
        from labkit.fabric import store
        cfg = load_cfg()
        d = {"name": "x", "spine": {"count": 1}, "leaf": {"count": 2}}
        nodes = [{"labkit": {"ip": "192.0.2.121"}}]
        store.allocate_mgmt(d, cfg, nodes, check_arp=False)
        self.assertEqual(d["mgmt"]["ips"], {"spine-1": "192.0.2.122", "leaf-1": "192.0.2.123", "leaf-2": "192.0.2.124"})
        self.assertEqual(d["mgmt"]["routes"], [{"to": "198.51.100.0/24", "via": "192.0.2.254"}])
        d["leaf"]["count"] = 1                              # 줄이면 빠진 장비 주소는 놓음
        store.allocate_mgmt(d, cfg, nodes, check_arp=False)
        self.assertEqual(list(d["mgmt"]["ips"]), ["spine-1", "leaf-1"])

    def test_diff_and_delete_lines(self):
        from labkit.fabric import policy
        old = self.fab()
        t = yaml.safe_load(yaml.safe_dump(self.raw()["tenants"]))
        t[0]["vlans"] = [t[0]["vlans"][0]]                                   # VLAN 20 회수
        t.append({"name": "RED", "l3vni": 50002, "l3vlan": 3902,
                  "vlans": [{"id": 30, "vni": 10030, "gateway": "192.168.30.1/24"}]})
        new = self.fab(self.raw(tenants=t))
        d = policy.diff(old, new)
        self.assertEqual([x["name"] for x in d["new_tenants"]], ["RED"])
        self.assertEqual([(a["name"], v["id"]) for a, v in d["gone_vlans"]], [("BLUE", 20)])
        self.assertEqual(policy.summary(d)[0], "+ 테넌트 RED (L3 VNI 50002, VLAN 30)")
        nx = policy.delete_lines(old, old.device("leaf-1"), d)
        self.assertIn("  no member vni 10020", nx)
        self.assertIn("no vlan 20", nx)
        self.assertNotIn("no vrf context BLUE", nx)
        eos = policy.delete_lines(old, old.device("leaf-2"), d)
        self.assertIn("   no vxlan vlan 20 vni 10020", eos)
        self.assertEqual(policy.delete_lines(old, old.device("spine-1"), d), [])
        t2 = yaml.safe_load(yaml.safe_dump(self.raw()["tenants"]))
        t2[0]["l3vni"] = 50009
        with self.assertRaises(ValueError):                                  # L3 VNI 는 못 바꿈
            policy.diff(old, self.fab(self.raw(tenants=t2)))
        gone = policy.diff(new, old)                                         # 테넌트 통째로 회수
        nx2 = policy.delete_lines(new, new.device("leaf-1"), gone)
        for line in ("no vrf context RED", "  no vrf RED", "  no member vni 50002 associate-vrf", "no vlan 3902"):
            self.assertIn(line, nx2)

    def test_confdiff(self):
        from labkit.fabric import confdiff
        want = ["vlan 10", "  name BLUE-V10", "  vn-segment 10010", "vlan 20", "  vn-segment 10020",
                "interface nve1", "  member vni 10010", "    suppress-arp", "  member vni 10020",
                "    suppress-arp", "interface Vlan10", "  vrf member BLUE", "  no shutdown"]
        miss = confdiff.missing(want, NX_RUN, "nxos")
        self.assertEqual(miss, ["vlan 20", "  vn-segment 10020", "interface nve1", "  member vni 10020",
                                "    suppress-arp"])
        rm = confdiff.removable(["interface nve1", "  no member vni 10030", "  no member vni 10099",
                                 "evpn", "  no vni 10099 l2", "no vlan 30", "no vlan 99"], NX_RUN)
        self.assertEqual(rm, ["interface nve1", "  no member vni 10030", "no vlan 30"])
        f = self.fab()
        self.assertEqual(confdiff.extra("nxos", NX_RUN, f), ["VNI 10030", "VRF OLD"])
        eos_run = "vrf instance BLUE\nvrf instance MGMT\nvrf instance X\ninterface Vxlan1\n   vxlan vlan 10 vni 10010\n   vxlan vlan 40 vni 10040\n"
        self.assertEqual(confdiff.extra("eos", eos_run, f), ["VNI 10040", "VRF X"])
        # 새 인터페이스에는 기본값 줄(no shutdown)도 보내고, shutdown 으로 보이면 빠진 것으로
        svi = ["interface Vlan30", "  vrf member RED", "  no shutdown"]
        self.assertEqual(confdiff.missing(svi, "", "nxos"), svi)
        self.assertEqual(confdiff.missing(svi, "interface Vlan30\n  vrf member RED\n", "eos"), [])
        # NX-OS SVI 는 켜져 있으면 'no shutdown' 을 보여 준다 → 안 보이면 꺼진 것
        self.assertEqual(confdiff.missing(svi, "interface Vlan30\n  vrf member RED\n", "nxos"),
                         ["interface Vlan30", "  no shutdown"])
        self.assertEqual(confdiff.missing(svi, "interface Vlan30\n  no shutdown\n  vrf member RED\n", "nxos"), [])
        port = ["interface Ethernet1/3", "  switchport access vlan 30", "  no shutdown"]
        self.assertEqual(confdiff.missing(port, "interface Ethernet1/3\n  switchport access vlan 30\n", "nxos"), [])
        self.assertEqual(confdiff.missing(svi, "interface Vlan30\n  vrf member RED\n  shutdown\n", "nxos"),
                         ["interface Vlan30", "  no shutdown"])
        # NX-OS 는 route-target both 를 import · export 로 펼쳐 보여 준다
        vrf = ["vrf context BLUE", "  address-family ipv4 unicast", "    route-target both 65000:50001",
               "    route-target both 65000:50001 evpn"]
        run = ("vrf context BLUE\n  address-family ipv4 unicast\n    route-target import 65000:50001\n"
               "    route-target import 65000:50001 evpn\n    route-target export 65000:50001\n"
               "    route-target export 65000:50001 evpn\n")
        self.assertEqual(confdiff.missing(vrf, run, "nxos"), [])
        self.assertEqual(confdiff.missing(vrf, run.replace("    route-target export 65000:50001\n", ""), "nxos"),
                         ["vrf context BLUE", "  address-family ipv4 unicast", "    route-target both 65000:50001"])

    def test_preview_apply_with_fake_devices(self):
        from labkit.fabric import policy
        os.environ["LABKIT_STATE"] = tempfile.mkdtemp()
        old = self.fab()
        t = yaml.safe_load(yaml.safe_dump(self.raw()["tenants"]))
        t[0]["vlans"] = [t[0]["vlans"][0]]
        new = self.fab(self.raw(tenants=t))
        devs = {"spine-1": FakeDev("hostname spine-1\n"), "leaf-1": FakeDev(NX_RUN),
                "leaf-2": FakeDev("hostname leaf-2\n")}
        run = FakeRun(devs)
        pv = policy.preview(run, old, new)
        self.assertEqual(pv["changes"], ["- BLUE VLAN 20 (VNI 10020)", "~ 호스트 h2: VLAN 20 → 10", "~ 호스트 h4: VLAN 20 → 10"])
        self.assertEqual(pv["devices"]["leaf-1"]["delete"], [])              # 장비에 VLAN 20 이 없음
        self.assertIn("vlan 3901", pv["devices"]["leaf-1"]["add"])
        e = policy.apply(run, old, new, who="test", hosts=False)
        self.assertEqual(e["result"], "done")
        self.assertTrue(devs["leaf-1"].sent and devs["leaf-1"].saved == 1)
        self.assertEqual(devs["spine-1"].sent, [])                           # 스파인은 백업만
        self.assertTrue(e["backup"].endswith("before-tenant"))
        h = policy.history(new.name)
        self.assertEqual((h[0]["action"], h[0]["result"]), ("tenant.apply", "done"))
        self.assertIn("leaf-1", policy.backups(new.name)[0]["devices"])
        self.assertIn("hostname leaf-1", policy.backup_file(new.name, e["backup"], "leaf-1"))
        with self.assertRaises(ValueError):
            policy.backup_file(new.name, "../x", "leaf-1")
        c = policy.check(run, old)
        self.assertFalse(c["ok"])
        self.assertIn("VRF OLD", c["devices"]["leaf-1"]["extra"])
        n = len([x for x in policy.history(new.name) if x["action"] == "check"])
        policy.check(run, old, log="change")            # 결과가 같으면 이력에 안 남김 (관제 주기 점검)
        self.assertEqual(len([x for x in policy.history(new.name) if x["action"] == "check"]), n)
        self.assertEqual(policy.last_check(new.name)["result"], "drift")

    def test_api_clients(self):
        from labkit.fabric import api
        from labkit.fabric.term import ConfigError
        nx = api.NxApi("192.0.2.31", "admin", "Lab-pass-1", name="leaf-1")
        sent = []
        nx._post = lambda body, timeout=None: (sent.append(body), [
            {"jsonrpc": "2.0", "result": None, "id": 1},
            {"jsonrpc": "2.0", "error": {"code": -32602, "message": "Invalid params",
                                         "data": {"msg": "% Invalid command at '^' marker.\n"}}, "id": 2}])[1]
        with self.assertRaises(ConfigError) as cm:
            nx.configure(["vlan 10", "  bogus line", "! note"])
        self.assertIn("bogus line", str(cm.exception))
        self.assertEqual([c["params"]["cmd"] for c in sent[0]], ["vlan 10", "bogus line"])
        nx._post = lambda body, timeout=None: {"jsonrpc": "2.0", "result": {"msg": "hostname leaf-1\n"}, "id": 1}
        self.assertEqual(nx.running(), "hostname leaf-1\n")
        eos = api.Eapi("192.0.2.33", "admin", "Lab-pass-1", name="leaf-2")
        got = []
        eos._post = lambda body, timeout=None: (got.append(body), {"result": [{}, {}, {}, {}]})[1]
        eos.configure(["vlan 10", "   name X"])
        self.assertEqual(got[0]["params"]["cmds"], ["enable", "configure", "vlan 10", "name X", "end"])
        eos._post = lambda body, timeout=None: {"error": {"message": "CLI command 3 of 4 'x' failed",
                                                          "data": [{}, {}, {"errors": ["Invalid input"]}]}}
        with self.assertRaises(ConfigError):
            eos.configure(["x"])
        with self.assertRaises(api.ApiError):
            api.client(self.fab(self.raw(mgmt=None)), self.fab(self.raw(mgmt=None)).device("leaf-1"))


class TestMonitor(unittest.TestCase):
    """관제 수집기 파서 · 지표 · 스택 파일 (장비 없이)"""

    def test_parsers(self):
        from labkit import monitor
        eos = {"interfaces": {"Ethernet1": {"lineProtocolStatus": "up", "interfaceCounters": {"inOctets": 10, "outOctets": 20}},
                              "Ethernet9": {"lineProtocolStatus": "down", "interfaceCounters": {}}}}
        self.assertEqual(monitor.parse_ifaces("eos", eos, {"Ethernet1"}), {"Ethernet1": {"up": True, "in": 10.0, "out": 20.0}})
        nx = {"TABLE_interface": {"ROW_interface": [{"interface": "Ethernet1/1", "state": "up", "eth_inbytes": "5", "eth_outbytes": 7},
                                                     {"interface": "mgmt0", "state": "up"}]}}
        self.assertEqual(monitor.parse_ifaces("nxos", nx, {"Ethernet1/1"})["Ethernet1/1"], {"up": True, "in": 5.0, "out": 7.0})
        one = {"TABLE_interface": {"ROW_interface": {"interface": "Ethernet1/2", "state": "down"}}}
        self.assertFalse(monitor.parse_ifaces("nxos", one, {"Ethernet1/2"})["Ethernet1/2"]["up"])
        self.assertEqual(monitor.parse_sys("nxos", {"cpu_state_idle": "80.00", "memory_usage_total": 100, "memory_usage_used": 25}), (20.0, 25.0))
        top = {"cpuInfo": {"%Cpu(s)": {"idle": 87.9}}, "memInfo": {"physicalMem": {"memTotal": 1000, "memFree": 100, "memBuffer": 400}}}
        self.assertEqual(monitor.parse_sys("eos", top), (12.1, 50.0))

    def test_metrics_text(self):
        from labkit import monitor
        st = {"pol": {"time": 0, "compliance": {"devices": {"leaf-1": {"ok": False, "missing": 3}}},
                      "devices": {"leaf-1": {"name": "leaf-1", "role": "leaf", "platform": "nxos", "up": True, "seconds": 1.2,
                                             "bgp": {"10.0.2.0": {"peer": "spine-1", "up": True}},
                                             "evpn": {"10.0.0.1": {"peer": "spine-1", "up": False}},
                                             "vteps": {"got": [], "want": 1},
                                             "ifaces": {"Ethernet1/1": {"up": True, "in": 1, "out": 2, "kind": "fabric", "peer": "spine-1"}},
                                             "cpu": 10.0, "mem": 50.0},
                                  "spine-1": {"name": "spine-1", "role": "spine", "platform": "nxos", "up": False}}}}
        t = monitor.metrics(st)
        self.assertIn('labkit_device_up{fabric="pol",device="spine-1",role="spine",platform="nxos"} 0', t)
        self.assertIn('labkit_bgp_session_up{fabric="pol",device="leaf-1",afi="evpn",peer="10.0.0.1",peer_name="spine-1"} 0', t)
        self.assertIn('labkit_vtep_peers_expected{fabric="pol",device="leaf-1"} 1', t)
        self.assertIn('labkit_interface_in_octets_total{fabric="pol",device="leaf-1",interface="Ethernet1/1",kind="fabric",peer="spine-1"} 1', t)
        self.assertIn('labkit_compliance_missing_lines{fabric="pol",device="leaf-1"} 3', t)
        self.assertIn("# TYPE labkit_interface_out_octets_total counter", t)

    def test_poll_device_with_fake_api(self):
        from labkit import monitor
        from labkit.fabric import api
        from labkit.fabric.term import ConfigError
        f = TestPolicy().fab()
        dev = f.device("leaf-2")
        outs = {"show ip bgp summary": {"vrfs": {"default": {"peers": {"10.0.2.2": {"peerState": "Established"}}}}},
                "show bgp evpn summary": {"vrfs": {"default": {"peers": {"10.0.0.1": {"peerState": "Active"}}}}},
                "show interfaces Ethernet1, Ethernet2, Ethernet3": {"interfaces": {"Ethernet1": {"lineProtocolStatus": "up", "interfaceCounters": {"inOctets": 1}}}},
                "show processes top once": {"cpuInfo": {"%Cpu(s)": {"idle": 50}}}}

        class Fake(api.Eapi):
            def show_json(self, line, timeout=120):
                if line not in outs:
                    raise ConfigError(f"거부: {line}")
                return outs[line]

            def show(self, line, timeout=120):
                return "Remote VTEPS for Vxlan1:\n10.0.1.1\n"
        orig = api.CLIENTS["eos"]
        api.CLIENTS["eos"] = Fake
        try:
            st = monitor.poll_device(f, dev)
        finally:
            api.CLIENTS["eos"] = orig
        self.assertTrue(st["up"])
        self.assertTrue(st["bgp"]["10.0.2.2"]["up"])
        self.assertFalse(st["evpn"]["10.0.0.1"]["up"])
        self.assertEqual(st["vteps"], {"got": ["10.0.1.1"], "want": 1})
        self.assertTrue(st["ifaces"]["Ethernet1"]["up"])
        self.assertFalse(st["ifaces"]["Ethernet2"]["up"])           # 장비가 안 준 호스트 포트는 다운으로
        self.assertEqual(st["cpu"], 50.0)
        outs.pop("show bgp evpn summary")                          # 거부된 명령은 빈 값, 장비는 응답한 것으로
        api.CLIENTS["eos"] = Fake
        try:
            st = monitor.poll_device(f, dev)
        finally:
            api.CLIENTS["eos"] = orig
        self.assertTrue(st["up"])
        self.assertEqual(st["evpn"]["10.0.0.1"]["state"], "missing")

    def test_auto_backup_and_diff(self):
        from labkit.fabric import policy
        os.environ["LABKIT_STATE"] = tempfile.mkdtemp()
        rc1 = "!Time: Sat Dec 26 18:00:00 2026\nhostname leaf-1\nvlan 10\n"
        ch, bid1 = policy.auto_backup("ab", {"leaf-1": rc1, "leaf-2": "hostname leaf-2\n", "spine-1": ""})
        self.assertEqual(sorted(ch), ["leaf-1", "leaf-2"])                  # 빈 것(못 읽음)은 건너뜀
        time.sleep(1.1)
        ch2, _ = policy.auto_backup("ab", {"leaf-1": rc1.replace("18:00:00", "19:00:00"), "leaf-2": "hostname leaf-2\n"})
        self.assertEqual(ch2, [])                                            # 시각 줄만 다르면 그대로
        ch3, bid3 = policy.auto_backup("ab", {"leaf-1": rc1 + "vlan 20\n"})
        self.assertEqual(ch3, ["leaf-1"])
        self.assertEqual(policy.previous("ab", bid3, "leaf-1"), bid1)
        d = policy.config_diff("ab", "leaf-1", bid1, bid3)
        self.assertIn("+vlan 20", d)
        self.assertNotIn("Time:", d)
        self.assertEqual(policy.history("ab")[0]["action"], "backup.auto")

    def test_syslog_parse(self):
        from labkit import monitor
        self.assertEqual(monitor.parse_syslog(b"<187>leaf-1: %ETHPORT-5-IF_DOWN_LINK_FAILURE: down"),
                         (3, "leaf-1: %ETHPORT-5-IF_DOWN_LINK_FAILURE: down"))
        self.assertEqual(monitor.parse_syslog(b"no pri"), (6, "no pri"))
        self.assertEqual(monitor.parse_syslog(b"<189>: 2026 Dec 26 %VSHD-5-X: y"), (5, "2026 Dec 26 %VSHD-5-X: y"))
        os.environ["LABKIT_STATE"] = tempfile.mkdtemp()
        from labkit.fabric import policy
        policy.state_dir("f1").mkdir(parents=True, exist_ok=True)
        (policy.state_dir("f1") / "syslog.log").write_text(
            json.dumps({"time": 1.0, "fabric": "f1", "device": "leaf-1", "sev": 4, "msg": "old"}) + "\nbroken\n")
        c0 = monitor.Collector()
        c0.load_logs("f1")
        self.assertEqual([r["msg"] for r in c0.recent_logs("f1")], ["old"])
        c = monitor.Collector()
        c.by_ip["192.0.2.33"] = ("", "leaf-2")
        c.add_log("192.0.2.33", b"<30>Bgp: peer up")
        c.add_log("192.0.2.99", b"<11>unknown host")
        self.assertEqual([r["device"] for r in c.recent_logs()], ["192.0.2.99", "leaf-2"])
        self.assertEqual([r["device"] for r in c.recent_logs(sev=3)], ["192.0.2.99"])
        self.assertIn('labkit_syslog_messages_total{fabric="",device="leaf-2",severity="info"} 1', monitor.metrics(c.snapshot()))


    def test_stack_files(self):
        from labkit import monstack
        fs = monstack.files()
        rules = json.loads(fs["prometheus/rules.yml"].split("\n", 1)[1])
        names = [r["alert"] for r in rules["groups"][0]["rules"]]
        self.assertIn("BgpSessionDown", names)
        d = json.loads(fs["grafana/dashboards/fabric.json"])
        self.assertEqual(d["uid"], "labkit-fabric")
        self.assertTrue(all(p["datasource"]["uid"] == "labkit-prom" for p in d["panels"]))
        self.assertEqual(len({p["id"] for p in d["panels"]}), len(d["panels"]))
        c = monstack.containers()
        self.assertIn("--web.listen-address=127.0.0.1:9090", c["labkit-prometheus"])
        self.assertIn("GF_SERVER_HTTP_ADDR=127.0.0.1", c["labkit-grafana"])
        self.assertIn("127.0.0.1:9108", fs["prometheus/prometheus.yml"])


class TestPromClock(unittest.TestCase):
    """시계가 앞섰던 때 Prometheus 가 미래 데이터를 저장하면 비우고 다시 띄운다"""
    def run_heal(self, max_ms, now):
        import io
        from unittest import mock
        from labkit import monstack
        body = json.dumps({"data": {"headStats": {"maxTime": max_ms}}}).encode()
        calls = []
        with mock.patch.object(monstack.urllib.request, "urlopen", return_value=io.BytesIO(body)), \
             mock.patch.object(monstack, "_sh", side_effect=lambda *a: calls.append(a)):
            r = monstack.heal_future(log=lambda *_: None, now=now)
        return r, calls

    def test_future_data_reset(self):
        r, calls = self.run_heal((1000 + 9 * 3600) * 1000, 1000)
        self.assertTrue(r)
        self.assertIn(("docker", "volume", "rm", "labkit-prom"), calls)

    def test_normal_kept(self):
        r, calls = self.run_heal(995 * 1000, 1000)
        self.assertFalse(r)
        self.assertEqual(calls, [])


class TestTLS(unittest.TestCase):
    """포털 HTTPS: 자동 인증서 만들기·유지·다시 만들기, 사용자 인증서 유지, 포털·80 넘기기."""

    def san(self, crt):
        import subprocess
        return subprocess.run(["openssl", "x509", "-in", str(crt), "-noout", "-ext", "subjectAltName"],
                              capture_output=True, text=True).stdout

    def test_cert_lifecycle(self):
        from labkit import tls
        d = Path(tempfile.mkdtemp()) / "tls"
        self.assertTrue(tls.ensure(["192.0.2.120"], d, host="lk-test"))
        fp1 = tls.fingerprint(d / tls.CRT)
        self.assertRegex(fp1, r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")
        self.assertIn("192.0.2.120", self.san(d / tls.CRT))
        self.assertIn("lk-test", self.san(d / tls.CRT))
        self.assertEqual(oct((d / tls.KEY).stat().st_mode & 0o777), "0o640")
        self.assertFalse(tls.ensure(["192.0.2.120"], d, host="lk-test"))      # 그대로
        self.assertFalse(tls.ensure([], d, host="lk-test"))                   # 주소가 빠져도 그대로
        self.assertTrue(tls.ensure(["192.0.2.121"], d, host="lk-test"))       # 새 주소 → 새로
        self.assertNotEqual(tls.fingerprint(d / tls.CRT), fp1)
        (d / tls.AUTO).unlink()                                               # 사용자 인증서로 취급
        fp2 = tls.fingerprint(d / tls.CRT)
        self.assertFalse(tls.ensure(["198.51.100.9"], d, host="lk-test"))
        self.assertEqual(tls.fingerprint(d / tls.CRT), fp2)
        self.assertIsNone(tls.fingerprint(d / "none.crt"))

    def test_https_portal_and_redirect(self):
        import http.client
        import socket
        import ssl
        import threading
        from labkit import tls, web
        d = Path(tempfile.mkdtemp())
        tls.ensure(["127.0.0.1"], d, host="localhost")

        def free():
            s = socket.socket(); s.bind(("127.0.0.1", 0)); n = s.getsockname()[1]; s.close()
            return n
        hp, rp = free(), free()
        h = web.make_handler(web.App(load_cfg(), "Portal-pass-1"))
        srv = web.serve(h, "127.0.0.1", hp, d / tls.CRT, d / tls.KEY, rp)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        ctx = ssl.create_default_context(cafile=str(d / tls.CRT))            # 자기 인증서로 검증까지

        c = http.client.HTTPSConnection("localhost", hp, context=ctx, timeout=10)
        c.request("GET", "/api/session")
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        self.assertIn(b'"authed": false', r.read())
        c = http.client.HTTPSConnection("localhost", hp, context=ctx, timeout=10)
        c.request("POST", "/api/login", body=b'{"password": "Portal-pass-1"}',
                  headers={"Content-Type": "application/json"})
        r = c.getresponse(); r.read()
        self.assertEqual(r.status, 200)
        self.assertIn("Secure", r.getheader("Set-Cookie"))
        self.assertIn("HttpOnly", r.getheader("Set-Cookie"))
        codes = []                       # 틀린 로그인을 연달아: 잠겨도 매번 응답(본문을 읽고 답함) · 마지막은 429
        for _ in range(7):
            c = http.client.HTTPSConnection("localhost", hp, context=ctx, timeout=10)
            c.request("POST", "/api/login", body=b'{"password": "wrong-pass-0"}', headers={"Content-Type": "application/json"})
            r = c.getresponse(); r.read()
            codes.append(r.status)
        self.assertEqual(codes[:5], [403] * 5)
        self.assertEqual(codes[5:], [429, 429])
        self.assertTrue(r.getheader("Retry-After"))

        # 평문으로 HTTPS 포트에 붙어도 서버는 계속 산다
        c = http.client.HTTPConnection("127.0.0.1", hp, timeout=10)
        with self.assertRaises(Exception):
            c.request("GET", "/api/session"); c.getresponse()
        c = http.client.HTTPConnection("127.0.0.1", rp, timeout=10)
        c.request("GET", "/fabric?x=1", headers={"Host": "lk.example:80"})
        r = c.getresponse(); r.read()
        self.assertEqual(r.status, 308)
        self.assertEqual(r.getheader("Location"), f"https://lk.example:{hp}/fabric?x=1")
        c = http.client.HTTPSConnection("localhost", hp, context=ctx, timeout=10)
        c.request("GET", "/api/session")
        self.assertEqual(c.getresponse().status, 200)
        c = http.client.HTTPSConnection("localhost", hp, context=ctx, timeout=10)   # 글꼴은 하루 캐시 · 형식 맞게
        c.request("GET", "/static/fonts/PretendardVariable.woff2")
        r = c.getresponse(); r.read()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "font/woff2"))
        self.assertIn("max-age", r.getheader("Cache-Control"))

    def test_setup_static(self):
        """첫 설정 화면도 같은 모양·글꼴·아이콘을 받는다 — 그 밖의 정적 파일은 안 줌"""
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        from labkit import web
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.make_setup_handler(None))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]
        for path, code in [("/static/app.css", 200), ("/static/prefs.js", 200), ("/static/icons.js", 200),
                           ("/static/favicon.svg", 200), ("/static/fonts/PretendardVariable.woff2", 200),
                           ("/static/core.js", 404), ("/static/../web.py", 404)]:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", path)
            r = c.getresponse(); r.read()
            self.assertEqual(r.status, code, path)


class TestOps(unittest.TestCase):
    """경보 → 사건 묶기 · 데이터 상태 · 요청/바로잡기"""

    def al(self, name, sev="critical", t="2026-12-26T10:00:00.123456789Z", **lb):
        return {"labels": {"alertname": name, "severity": sev, "fabric": "f1", **lb}, "state": "firing",
                "activeAt": t, "annotations": {"summary": name}}

    def test_incident_grouping(self):
        from labkit import ops
        al = [self.al("FabricLinkDown", device="leaf-1", interface="Ethernet1/1", peer="spine-1"),
              self.al("FabricLinkDown", device="spine-1", interface="Ethernet1/1", peer="leaf-1"),
              self.al("BgpSessionDown", device="leaf-1", peer_name="spine-1", afi="ipv4"),
              self.al("BgpSessionDown", device="spine-1", peer_name="leaf-1", afi="evpn"),
              self.al("VtepPeerMissing", "warning", device="leaf-2"),
              self.al("DeviceUnreachable", device="leaf-3"),
              self.al("BgpSessionDown", device="spine-1", peer_name="leaf-3", afi="ipv4"),
              self.al("BgpSessionDown", device="spine-2", peer_name="leaf-4", afi="ipv4"),
              self.al("BgpSessionDown", device="leaf-4", peer_name="spine-2", afi="evpn"),
              self.al("ConfigDrift", "warning", device="leaf-2"), self.al("ConfigDrift", "warning", device="leaf-1"),
              self.al("HighCpu", "warning", device="leaf-1")]
        logs = [{"time": 1798279200.0 + 10, "fabric": "f1", "device": "leaf-1", "sev": 3, "msg": "link down"},
                {"time": 1798279200.0 + 11, "fabric": "f1", "device": "leaf-1", "sev": 5,
                 "msg": "%VSHD-5-VSHD_SYSLOG_CONFIG_I: Configured from vty by admin on nginx"}]
        inc = ops.incidents(al, logs, now=1798279200.0 + 60)
        kinds = {i["kind"]: i for i in inc}
        self.assertEqual(len(inc), 5)
        self.assertEqual(len(kinds["device"]["alerts"]), 3)            # leaf-3 + 스파인 쪽 BGP + VTEP 모자람(먼저 묶은 사건이 가져감)
        self.assertEqual(len(kinds["link"]["alerts"]), 4)              # 링크 양쪽 + BGP 2
        self.assertEqual(kinds["link"]["devices"], ["leaf-1", "spine-1"])
        self.assertEqual([l["msg"] for l in kinds["link"]["logs"]], ["link down"])
        self.assertEqual(len(kinds["bgp"]["alerts"]), 2)               # spine-2 ↔ leaf-4 언더레이 · EVPN
        self.assertEqual(kinds["drift"]["devices"], ["leaf-1", "leaf-2"])
        self.assertEqual(inc[0]["severity"], "critical")
        self.assertTrue(all(i["checks"] for i in inc))

    def test_quality(self):
        from labkit import ops
        now = 1000.0
        st = {"f1": {"time": 990, "devices": {
            "a": {"up": True, "time": 990, "seconds": 2},
            "b": {"up": True, "time": 800, "seconds": 2},
            "c": {"up": False, "time": 990, "error": "timeout"}}}, "_syslog": {}}
        q = ops.quality(st, [{"labels": {"job": "labkit"}, "health": "up", "scrapeUrl": "u", "lastScrapeDuration": "0.01"}],
                        {"f1": [{"action": "check", "time": "t1"}]}, [{"fabric": "f1", "device": "a", "time": 970}], now=now)
        self.assertEqual([r["status"] for r in q["devices"]], ["ok", "warn", "bad"])
        self.assertEqual(q["devices"][0]["syslog_age"], 30)
        self.assertEqual(q["fabrics"]["f1"]["last_check"], "t1")
        self.assertFalse(q["ok"])

    def test_extra_delete_and_requests(self):
        from labkit.fabric import confdiff, policy
        f = TestPolicy().fab()
        nx = ("vrf context BLUE\nvrf context OLD\nvrf context management\ninterface nve1\n  member vni 10010\n"
              "  member vni 10099\nevpn\n  vni 10099 l2\n")
        self.assertEqual(confdiff.extra_delete("nxos", nx, f),
                         ["interface nve1", "  no member vni 10099", "evpn", "  no vni 10099 l2", "no vrf context OLD"])
        eos = "vrf instance HAND\nvrf instance MGMT\ninterface Vxlan1\n   vxlan vlan 40 vni 10040\n"
        self.assertEqual(confdiff.extra_delete("eos", eos, f),
                         ["interface Vxlan1", "  no vxlan vlan 40 vni 10040", "no vrf instance HAND"])
        os.environ["LABKIT_STATE"] = tempfile.mkdtemp()
        devs = {"spine-1": FakeDev("hostname spine-1\n"), "leaf-1": FakeDev(NX_RUN),
                "leaf-2": FakeDev("hostname leaf-2\nvrf instance HAND\n")}
        run = FakeRun(devs)
        pv = policy.remediate_preview(run, f)
        self.assertEqual(pv["devices"]["leaf-2"]["delete"], ["no vrf instance HAND"])
        rq = policy.request_new(f.name, "remediate", pv, who="t")
        self.assertEqual(policy.requests(f.name)[0]["status"], "pending")
        devs["leaf-2"].rc += "vrf instance OTHER\n"           # 승인 전에 장비가 또 바뀜
        with self.assertRaises(policy.StaleRequest):
            policy.remediate(run, f, expect=rq["devices"])
        devs["leaf-2"].rc = "hostname leaf-2\nvrf instance HAND\n"
        e = policy.remediate(run, f, expect=rq["devices"])
        self.assertEqual(e["result"], "done")
        self.assertIn(["no vrf instance HAND"], devs["leaf-2"].sent)
        self.assertEqual(policy.request_set(f.name, rq["id"], status="applied")["status"], "applied")
        with self.assertRaises(ValueError):
            policy.request_get(f.name, "../x")


class TestNxApiSlowFeature(unittest.TestCase):
    def test_too_long_waits_for_running_config(self):
        from labkit.fabric import api
        from labkit.fabric.term import ConfigError
        c = api.NxApi("192.0.2.1", "u", "p", name="sw")
        sent, shows = [], iter(["feature openconfig", "feature openconfig\nfeature grpc"])

        def rpc(cmds, method="cli", timeout=None):
            sent.append(list(cmds))
            if cmds == ["feature grpc"]:
                raise ConfigError("sw: 'feature grpc' 거부: The given command took too long to execute")
            return [{}]
        c._rpc = rpc
        c.show = lambda line, timeout=120: next(shows)
        with mock.patch("labkit.fabric.api.time.sleep"):
            c.configure(["feature grpc", "logging server 10.0.0.9 6 use-vrf management"])
        self.assertEqual(sent, [["feature grpc"], ["logging server 10.0.0.9 6 use-vrf management"]])

    def test_other_errors_raise(self):
        from labkit.fabric import api
        from labkit.fabric.term import ConfigError
        c = api.NxApi("192.0.2.1", "u", "p", name="sw")

        def rpc(cmds, method="cli", timeout=None):
            raise ConfigError("sw: 'feature nope' 거부: Invalid command")
        c._rpc = rpc
        with self.assertRaises(ConfigError):
            c.configure(["feature nope"])


class TestInterfaces(unittest.TestCase):
    """포트 설정 의도 (interfaces:) → 렌더 · 차이 · 미리 보기"""
    raw, fab = TestPolicy.raw, TestPolicy.fab

    def test_parse_and_render(self):
        from labkit.fabric import model, render
        d = self.raw(interfaces=[
            {"device": "leaf-1", "name": "Ethernet1/5", "description": "srv-a", "vlan": 10},
            {"device": "leaf-2", "name": "Ethernet1", "description": "uplink-x", "shutdown": True},
            {"device": "spine-1", "name": "Ethernet1/6", "shutdown": True}])
        f = self.fab(d)
        l1 = render.text(f, f.device("leaf-1"), "tenant")
        self.assertIn("interface Ethernet1/5\n  description srv-a\n  switchport\n  switchport mode access\n  switchport access vlan 10\n  spanning-tree port type edge\n  no shutdown", l1)
        u2 = render.text(f, f.device("leaf-2"), "underlay")
        self.assertIn("description uplink-x", u2)
        self.assertIn("   shutdown", u2)
        sp = render.text(f, f.device("spine-1"), "tenant")
        self.assertIn("interface Ethernet1/6\n  shutdown", sp)
        self.assertNotIn("vrf", sp)
        bad = [[{"device": "leaf-1", "name": "Ethernet1/9"}],                      # 없는 포트
               [{"device": "leaf-1", "name": "Ethernet1/5", "vlan": 99}],          # 없는 VLAN
               [{"device": "spine-1", "name": "Ethernet1/6", "vlan": 10}],         # 스파인 VLAN
               [{"device": "leaf-1", "name": f.device("leaf-1").host_ports[0].ifname, "vlan": 10}],
               [{"device": "leaf-1", "name": "Ethernet1/5", "description": "a\nb"}]]
        for b in bad:
            with self.assertRaises(ValueError):
                model.parse(self.raw(interfaces=b), {"LABKIT_FABRIC_PASS": "Lab-pass-1"})

    def test_preview_resets_free_port(self):
        from labkit.fabric import policy, render
        old = self.fab(self.raw(interfaces=[{"device": "leaf-1", "name": "Ethernet1/5", "description": "srv-a", "vlan": 10}]))
        new = self.fab(self.raw(interfaces=[{"device": "leaf-1", "name": "Ethernet1/5", "description": "srv-b"},
                                            {"device": "spine-1", "name": "Ethernet1/1", "shutdown": True}]))
        d = policy.diff(old, new)
        self.assertEqual([x[:3] for x in d["ports"]], [("spine-1", "Ethernet1/1", "fabric"), ("leaf-1", "Ethernet1/5", "free")])
        self.assertIn("~ leaf-1 Ethernet1/5 (빈 포트): 설명 'srv-a' · VLAN 10 · 켬 → 설명 'srv-b' · 켬", policy.summary(d))
        rc = {dv.name: "\n".join(l for st in ("underlay", "tenant") for l in render.lines(old, dv, st)) for dv in old.devices}
        run = FakeRun({k: FakeDev(v) for k, v in rc.items()})
        pv = policy.preview(run, old, new)
        l1 = pv["devices"]["leaf-1"]
        self.assertEqual(l1["delete"], ["default interface Ethernet1/5"])
        self.assertEqual(l1["add"], ["interface Ethernet1/5", "  description srv-b", "  no shutdown"])
        self.assertEqual(pv["devices"]["spine-1"]["add"], ["interface Ethernet1/1", "  shutdown"])
        self.assertEqual(pv["devices"]["leaf-2"], {"delete": [], "add": [], "via": "console"})


class TestEndpoints(unittest.TestCase):
    def test_parse_and_moves(self):
        import tempfile
        from labkit.fabric import endpoints as ep
        nx = {"TABLE_mac_address": {"ROW_mac_address": [
            {"disp_mac_addr": "0050.7966.6824", "disp_type": "dynamic", "disp_vlan": "10", "disp_port": "Eth1/2"},
            {"disp_mac_addr": "5000.606f.5445", "disp_type": "static", "disp_vlan": "3901", "disp_port": "nve1(10.0.1.2)"},
            {"disp_mac_addr": "0050.7966.6899", "disp_type": "dynamic", "disp_vlan": "10", "disp_port": "nve1(10.0.1.2)"}]}}
        self.assertEqual(ep.parse_macs("nxos", nx), [("00:50:79:66:68:24", 10, "Ethernet1/2")])
        eos = {"unicastTable": {"tableEntries": [
            {"vlanId": 10, "macAddress": "00:00:22:22:33:33", "entryType": "static", "interface": "Cpu"},
            {"vlanId": 10, "macAddress": "00:50:79:66:68:24", "entryType": "dynamic", "interface": "Vxlan1"},
            {"vlanId": 30, "macAddress": "00:50:79:66:68:26", "entryType": "dynamic", "interface": "Ethernet2"}]}}
        self.assertEqual(ep.parse_macs("eos", eos), [("00:50:79:66:68:26", 30, "Ethernet2")])
        arp_nx = {"TABLE_vrf": {"ROW_vrf": {"TABLE_adj": {"ROW_adj": [
            {"intf-out": "mgmt0", "ip-addr-out": "10.99.34.113", "mac": "000c.299e.4a01"},
            {"intf-out": "Vlan10", "ip-addr-out": "192.168.10.101", "mac": "0050.7966.6824"}]}}}}
        self.assertEqual(ep.parse_arp("nxos", arp_nx), [("00:50:79:66:68:24", "192.168.10.101", 10)])
        arp_eos = {"vrfs": {"BLUE": {"ipV4Neighbors": [
            {"address": "192.168.10.101", "hwAddress": "0050.7966.6824", "interface": "Vlan10, Vxlan1"},
            {"address": "192.168.20.102", "hwAddress": "0050.7966.6827", "interface": "Vlan20, not learned"}]},
            "MGMT": {"ipV4Neighbors": [{"address": "10.99.34.1", "hwAddress": "0817.353c.8340", "interface": "Management1"}]}}}
        self.assertEqual(ep.parse_arp("eos", arp_eos), [("00:50:79:66:68:24", "192.168.10.101", 10)])
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"LABKIT_STATE": td}):
            e = {"mac": "00:50:79:66:68:24", "vlan": 10, "tenant": "BLUE", "leaf": "leaf-1", "port": "Ethernet1/2",
                 "host": "h1", "ips": ["192.168.10.101"]}
            self.assertEqual(ep.update("f", {"k": e}, now=1000), [])
            mv = ep.update("f", {"k": {**e, "leaf": "leaf-2", "port": "Ethernet3", "host": "", "ips": []}}, now=1060)
            self.assertEqual(mv[0]["from"], "leaf-1 Ethernet1/2")
            row = ep.view("f", now=1100)[0]
            self.assertEqual((row["leaf"], row["ips"], row["moves"], row["first"], row["active"]), ("leaf-2", ["192.168.10.101"], 1, 1000, True))
            self.assertFalse(ep.view("f", now=1060 + ep.STALE + 1)[0]["active"])
            self.assertEqual(len(ep.view("f", now=1100, q="0050.7966.6824")), 1)
            self.assertEqual(len(ep.view("f", now=1100, q="10.101")), 1)
            self.assertEqual(ep.view("f", now=1100, q="RED"), [])
            self.assertEqual(ep.moves("f")[0]["to"], "leaf-2 Ethernet3")


class TestLive(unittest.TestCase):
    def test_rates(self):
        from labkit.monitor import Collector
        prev = {"leaf-1": {"time": 100, "ifaces": {"Ethernet1/1": {"in": 1000, "out": 5000}}}}
        res = [{"name": "leaf-1", "time": 110, "ifaces": {"Ethernet1/1": {"in": 2250, "out": 5000, "up": True},
                                                          "Ethernet1/2": {"in": 9, "out": 9, "up": True}}}]
        Collector.rates(prev, res)
        i = res[0]["ifaces"]
        self.assertEqual((i["Ethernet1/1"]["bps_in"], i["Ethernet1/1"]["bps_out"]), (1000, 0))
        self.assertNotIn("bps_in", i["Ethernet1/2"])                     # 앞 값 없음
        res2 = [{"name": "leaf-1", "time": 120, "ifaces": {"Ethernet1/1": {"in": 10, "out": 10, "up": True}}}]
        Collector.rates({"leaf-1": res[0]}, res2)                       # 카운터 초기화(재부팅)는 건너뜀
        self.assertNotIn("bps_in", res2[0]["ifaces"]["Ethernet1/1"])


class TestSnapshot(unittest.TestCase):
    def test_parse_and_diff(self):
        from labkit.fabric import snapshot as sn
        nx = {"TABLE_vrf": {"ROW_vrf": [
            {"vrf-name-out": "default", "TABLE_addrf": {"ROW_addrf": {"TABLE_prefix": {"ROW_prefix": [{"ipprefix": "10.0.0.1/32"}]}}}},
            {"vrf-name-out": "management", "TABLE_addrf": {"ROW_addrf": {"TABLE_prefix": {"ROW_prefix": [{"ipprefix": "10.99.34.0/24"}]}}}},
            {"vrf-name-out": "BLUE", "TABLE_addrf": {"ROW_addrf": {"TABLE_prefix": {"ROW_prefix": [{"ipprefix": "192.168.10.0/24"}, {"ipprefix": "192.168.10.1/32"}]}}}}]}}
        self.assertEqual(sn.parse_routes("nxos", nx), {"default": ["10.0.0.1/32"], "BLUE": ["192.168.10.0/24", "192.168.10.1/32"]})
        eos = {"vrfs": {"default": {"routes": {"10.0.0.1/32": {}}}, "MGMT": {"routes": {"x": {}}}, "RED": {"routes": {"192.168.30.0/24": {}}}}}
        self.assertEqual(sorted(sn.parse_routes("eos", eos)), ["RED", "default"])
        self.assertEqual(sn.parse_vni("nxos", {"TABLE_nve_vni": {"ROW_nve_vni": [{"vni": 10010, "vni-state": "Up"}]}}), {"10010": "up"})
        self.assertEqual(sn.parse_vni("eos", {"vxlanIntfs": {"Vxlan1": {"vniBindings": {"10010": {}}, "vniBindingsToVrf": {"50001": {}}}}}),
                         {"10010": "up", "50001": "up"})
        a = {"devices": {"leaf-1": {"bgp": {"10.0.2.0": "Established"}, "evpn": {}, "ifaces": {"Ethernet1/1": "connected"},
                                    "routes": {"BLUE": ["192.168.10.0/24"], "RED": ["192.168.30.0/24"]}, "vni": {"10010": "up", "10030": "up"},
                                    "vteps": ["10.0.1.2"], "macs": 2}}}
        b = {"devices": {"leaf-1": {"bgp": {"10.0.2.0": "Idle"}, "evpn": {}, "ifaces": {"Ethernet1/1": "disabled"},
                                    "routes": {"BLUE": ["192.168.10.0/24", "192.168.20.0/24"]}, "vni": {"10010": "up"},
                                    "vteps": [], "macs": 2}}}
        rows = sn.diff(a, b)
        got = {(r["area"], r["item"], r["level"]) for r in rows}
        self.assertIn(("BGP IPv4", "10.0.2.0", "bad"), got)
        self.assertIn(("VRF", "RED", "warn"), got)
        self.assertIn(("경로 BLUE", "192.168.20.0/24", "info"), got)
        self.assertIn(("VNI", "10030", "warn"), got)
        self.assertIn(("원격 VTEP", "10.0.1.2", "bad"), got)
        self.assertIn(("포트", "Ethernet1/1", "warn"), got)
        self.assertEqual(sn.summary(rows)["bad"], 2)
        self.assertEqual(sn.diff(a, a), [])


class TestHostPin(unittest.TestCase):
    raw, fab = TestPolicy.raw, TestPolicy.fab

    def test_pin_keeps_vlan(self):
        f = self.fab()
        base = {h.name: h.vlan for h in f.hosts}
        t = yaml.safe_load(yaml.safe_dump(self.raw()["tenants"]))
        t.append({"name": "RED", "l3vni": 50002, "l3vlan": 3902, "vlans": [{"id": 30, "vni": 10030, "gateway": "192.168.30.1/24"}]})
        moved = {h.name: h.vlan for h in self.fab(self.raw(tenants=t)).hosts}
        self.assertNotEqual(base, moved)                                     # 고정 없으면 돌아가며 바뀜
        pinned = self.fab(self.raw(tenants=t, hosts=[{"name": k, "vlan": v} for k, v in base.items()]))
        self.assertEqual({h.name: h.vlan for h in pinned.hosts}, base)
        self.assertEqual(len({h.ip for h in pinned.hosts}), len(pinned.hosts))  # 주소 겹치지 않음
        with self.assertRaises(ValueError):
            self.fab(self.raw(hosts=[{"name": "h1", "vlan": 99}]))


class TestPath(unittest.TestCase):
    raw, fab = TestPolicy.raw, TestPolicy.fab

    def test_l3_and_isolation(self):
        from labkit.fabric import path
        d = self.raw()
        d["tenants"] = d["tenants"] + [{"name": "RED", "l3vni": 50002, "l3vlan": 3902,
                                        "vlans": [{"id": 30, "vni": 10030, "gateway": "192.168.30.1/24"}]}]
        d["hosts"] = [{"name": "h1", "vlan": 10}, {"name": "h2", "vlan": 30}, {"name": "h3", "vlan": 20}, {"name": "h4", "vlan": 30}]
        f = self.fab(d)
        h = {x.name: x for x in f.hosts}
        l1, l2, sp = f.device("leaf-1"), f.device("leaf-2"), f.device("spine-1")
        h3ip = h["h3"].ip.split("/")[0]

        class C:
            timeout = 0

            def __init__(self, dev):
                self.dev = dev

            def show_json(self, cmd):
                if "interface status" in cmd or "interfaces status" in cmd:
                    if self.dev.platform.name == "nxos":
                        return {"TABLE_interface": {"ROW_interface": [{"interface": p.ifname, "state": "connected"} for p in self.dev.host_ports]}}
                    return {"interfaceStatuses": {p.ifname: {"linkStatus": "connected"} for p in self.dev.host_ports}}
                if cmd == f"show ip route {h3ip} vrf BLUE":           # leaf-1 (NX-OS) → h3 는 leaf-2: VTEP 로
                    return {"TABLE_vrf": {"ROW_vrf": {"TABLE_addrf": {"ROW_addrf": {"TABLE_prefix": {"ROW_prefix": {
                        "ipprefix": h3ip + "/32", "attached": "false", "TABLE_path": {"ROW_path": {"ipnexthop": l2.vtep}}}}}}}}}
                if cmd == f"show ip route {l2.vtep}":
                    nh = l1.links[0].peer_ip if self.dev is l1 else sp.links[1].peer_ip
                    return {"TABLE_vrf": {"ROW_vrf": {"TABLE_addrf": {"ROW_addrf": {"TABLE_prefix": {"ROW_prefix": {
                        "ipprefix": l2.vtep + "/32", "TABLE_path": {"ROW_path": {"ipnexthop": nh}}}}}}}}}
                return {}
        with mock.patch("labkit.fabric.path.api.client", lambda fab, dev: C(dev)), \
                mock.patch("labkit.fabric.path.endpoints.view", lambda name, **k: []):
            r = path.analyze(f, "h1", "h3")
            self.assertEqual((r["kind"], r["verdict"]), ("L3", "통함"))
            self.assertIn("leaf-2", [x["device"] for x in r["hops"]])
            self.assertIn("spine-1", [x["device"] for x in r["hops"]])
            r = path.analyze(f, "h1", "h2")
            self.assertEqual((r["kind"], r["verdict"]), ("격리", "막힘 (의도대로)"))
        with self.assertRaises(ValueError):
            path.resolve(f, "10.9.9.9")


class TestAnomaly(unittest.TestCase):
    def test_rules_and_incident(self):
        from labkit import monstack, ops, monitor
        rs = json.loads(monstack.rules_yml().split("\n", 1)[1])["groups"][0]["rules"]
        by = {r["alert"]: r for r in rs}
        self.assertEqual(by["RouteDrop"]["labels"]["kind"], "anomaly")
        self.assertNotIn("kind", by["DeviceUnreachable"]["labels"])
        inc = ops.incidents([{"labels": {"alertname": "RouteDrop", "fabric": "f", "device": "leaf-1", "vrf": "BLUE",
                                         "severity": "warning", "kind": "anomaly"}, "annotations": {"summary": "leaf-1 VRF BLUE 경로 급감"},
                              "state": "firing", "activeAt": "2026-12-26T12:00:00Z"}], [])
        self.assertEqual(inc[0]["kind"], "anomaly")
        txt = monitor.metrics({"f": {"devices": {}, "routes": {"leaf-1": {"BLUE": 6}}}})
        self.assertIn('labkit_vrf_routes{fabric="f",device="leaf-1",vrf="BLUE"} 6', txt)


class TestFreeform(unittest.TestCase):
    raw, fab = TestPolicy.raw, TestPolicy.fab

    def test_freeform(self):
        from labkit.fabric import model, policy, render
        ff = {"leaf-1": "ip access-list LK-T\n  10 permit ip any any\nntp server 192.0.2.10 use-vrf management",
              "spine-1": "ip domain-name lab.example"}
        old = self.fab(self.raw(freeform=ff))
        self.assertIn("ip access-list LK-T\n  10 permit ip any any", render.text(old, old.device("leaf-1"), "tenant"))
        self.assertIn("ip domain-name lab.example", render.text(old, old.device("spine-1"), "tenant"))
        for bad in ("username admin password x", "reload", "interface mgmt0\n  shutdown", "router bgp 1", "  indented"):
            with self.assertRaises(ValueError):
                model.parse(self.raw(freeform={"leaf-1": bad}), {"LABKIT_FABRIC_PASS": "Lab-pass-1"})
        new = self.fab(self.raw(freeform={"leaf-1": "ntp server 192.0.2.10 use-vrf management"}))
        d = policy.diff(old, new)
        self.assertIn("~ leaf-1 자유 설정: +0 −2 줄", policy.summary(d))
        rc = {dv.name: "\n".join(l for st in ("tenant",) for l in render.lines(old, dv, st)) for dv in old.devices}
        run = FakeRun({k: FakeDev(v) for k, v in rc.items()})
        pv = policy.preview(run, old, new)
        self.assertEqual(pv["devices"]["leaf-1"]["delete"], ["no ip access-list LK-T"])
        self.assertEqual(pv["devices"]["spine-1"]["delete"], ["no ip domain-name lab.example"])
        self.assertEqual(pv["devices"]["leaf-1"]["add"], [])


class TestResources(unittest.TestCase):
    raw, fab = TestPolicy.raw, TestPolicy.fab

    def test_pools_and_usage(self):
        from labkit.fabric import model, resources
        f = self.fab()
        u = resources.usage(f)
        vl = next(p for p in u["pools"] if p["pool"] == "vlan")
        self.assertEqual((vl["used"], vl["next"][0]), (2, 2))
        self.assertTrue(any(n["name"].startswith("P2P") and n["used"] == 4 for n in u["nets"]))
        with self.assertRaises(ValueError):
            model.parse(self.raw(pools={"vlan": "100-200"}), {"LABKIT_FABRIC_PASS": "Lab-pass-1"})
        other = self.fab(self.raw(name="other"))
        c = resources.usage(f, [other])["clash"]
        self.assertTrue(any(x["level"] == "bad" and "관리 주소" in x["what"] for x in c))
        self.assertTrue(any(x["level"] == "info" and "VNI" in x["what"] for x in c))


class TestTechSupport(unittest.TestCase):
    raw, fab = TestPolicy.raw, TestPolicy.fab

    def test_collect_masks(self):
        import tarfile, tempfile
        from labkit.fabric import techsupport
        f = self.fab()

        class D(FakeDev):
            def show(self, cmd, timeout=120):
                return "username admin password 5 $5$abc role network-admin\nsnmp-server community lab-ro-comm ro\nsnmp-server user admin network-admin auth md5 0143F35C priv aes-128 0142AE5D localizedV2key\nLab-pass-1"
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"LABKIT_STATE": td}):
            r = techsupport.collect(FakeRun({d.name: D("") for d in f.devices}), f, [{"msg": "x"}])
            p = techsupport.path_of(f.name, r["file"])
            with tarfile.open(p) as t:
                names = t.getnames()
                txt = t.extractfile(next(n for n in names if n.endswith("leaf-1.txt"))).read().decode()
            self.assertIn("username ********", txt)
            self.assertNotIn("lab-ro-comm", txt)
            self.assertNotIn("0143F35C", txt)
            self.assertNotIn("Lab-pass-1", txt)
            self.assertTrue(any(n.endswith("controller/intent.json") for n in names))
            with self.assertRaises(ValueError):
                techsupport.path_of(f.name, "../x")


class TestLifecycle(unittest.TestCase):
    raw, fab = TestPolicy.raw, TestPolicy.fab

    def test_precheck(self):
        from labkit.fabric import lifecycle
        f = self.fab()
        avail = ["nxosv9k-10.3.8-lite", "nxosv9k-10.2.4", "nxosv9k-9.3.9", "veos-4.29.2F"]
        st = {"version": "10.3(8)", "bgp": {"10.0.2.1": "Established"}, "evpn": {"10.0.0.1": "Idle"}}
        r = lifecycle.precheck(f, "spine-1", "nxosv9k-9.3.9", avail, st)   # 호환 표에 없는 버전 = 미검증
        self.assertEqual(r["kind"], "image")
        self.assertTrue(r["ok"])
        lv = {c["item"]: c["level"] for c in r["checks"]}
        self.assertEqual(lv["호환 표"], "warn")
        self.assertEqual(lv["BGP 이웃"], "warn")          # EVPN Idle
        self.assertEqual(lv["영향"], "warn")              # 스파인 하나뿐
        r = lifecycle.precheck(f, "leaf-2", "veos-4.25.7M", avail, None)
        self.assertFalse(r["ok"])                          # PNET 에 없음
        r = lifecycle.precheck(f, "leaf-2", "nxosv9k-10.2.4", avail, None)
        self.assertFalse(r["ok"])                          # 다른 제조사
        r = lifecycle.precheck(f, "leaf-2", None, avail, None)
        self.assertEqual(r["kind"], "rma")
        self.assertTrue(r["ok"])
        self.assertEqual({c["item"]: c["level"] for c in r["checks"]}["현재 상태"], "info")

    def test_with_image(self):
        import tempfile
        from labkit.fabric import store
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"LABKIT_STATE": td, "LABKIT_FABRIC_PASS": "Lab-pass-1"}):
            d = self.raw()
            d["admin"] = {"user": "admin", "password": "Lab-pass-1"}
            with mock.patch.object(store, "raw", return_value=d), \
                    mock.patch.object(store, "load", return_value=(self.fab(d), {})), \
                    mock.patch.object(store, "_with_pnet", side_effect=lambda r: r):
                f, r = store.with_image("test", "leaf-2", "veos-4.25.7M")
                self.assertEqual(r["leaf"]["images"], ["nxosv9k-10.3.8-lite", "veos-4.25.7M"])
                self.assertEqual(f.device("leaf-2").image, "veos-4.25.7M")
                self.assertEqual(f.device("leaf-1").image, "nxosv9k-10.3.8-lite")
                with self.assertRaises(ValueError):
                    store.with_image("test", "leaf-2", "nxosv9k-10.2.4")

    def test_replace_order(self):
        from labkit.fabric import lifecycle, policy
        f = self.fab()
        calls = []

        class Pn:
            img = "veos-4.29.2F"

            cpu, ram = 2, 2048

            def node_by_name(self, n):
                return {"id": 3, "image": self.img, "cpu": self.cpu, "ram": str(self.ram)}

            def stop(self, i):
                calls.append("stop")

            def start(self, i):
                calls.append("start")

            def _req(self, m, path, body):
                calls.append(path.rsplit("/", 1)[-1])
                if path.endswith("edit"):
                    self.img = body.get("image", self.img)
                    self.cpu, self.ram = body.get("cpu", self.cpu), body.get("ram", self.ram)

        class R:
            pn, drv, apis, no_api = Pn(), {}, {}, set()

            def connect(self):
                calls.append("connect")

            def say(self, m):
                pass

            def day0(self, only):
                calls.append(f"day0 {only}")

            def stage(self, st, only):
                calls.append(f"{st} {only}")

            def hosts(self):
                calls.append("hosts")
        saved = []
        with mock.patch.object(policy, "_snap", return_value=None), mock.patch.object(policy, "backup", return_value="b"), \
                mock.patch.object(policy, "check", return_value={"ok": True, "summary": {}}), \
                mock.patch.object(policy, "log_change") as lc:
            e = lifecycle.replace(R(), f, "leaf-2", image="veos-4.25.7M", save_image=saved.append)
        self.assertEqual(e["result"], "done")
        self.assertEqual(saved, ["veos-4.25.7M"])
        self.assertEqual(calls[:6], ["connect", "stop", "edit", "edit", "wipe", "start"])   # 이미지 → 자원(램 2048 → 3072)
        self.assertEqual(e["resources"], {"before": {"cpu": 2, "ram": 2048}, "after": {"cpu": 2, "ram": 3072}})
        self.assertIn("day0 ['leaf-2']", calls)
        self.assertEqual(calls[-1], "hosts")
        self.assertEqual(lc.call_args[0][1]["action"], "image")
        calls.clear()                                                     # 자원이 이미 같으면 건드리지 않음
        R.pn.cpu, R.pn.ram = 2, 3072
        with mock.patch.object(policy, "_snap", return_value=None), mock.patch.object(policy, "backup", return_value="b"), \
                mock.patch.object(policy, "check", return_value={"ok": True, "summary": {}}), \
                mock.patch.object(policy, "log_change"):
            e = lifecycle.replace(R(), f, "leaf-2")
        self.assertEqual(calls[:4], ["connect", "stop", "wipe", "start"])
        self.assertNotIn("resources", e)


class TestBrownfield(unittest.TestCase):
    raw, fab = TestPolicy.raw, TestPolicy.fab

    def cfgs(self, f):
        from labkit.fabric import render
        return {d.name: "\n".join(render.lines(f, d, "tenant")) for d in f.by_role("leaf")}

    def test_roundtrip_and_new(self):
        from labkit.fabric import brownfield
        f = self.fab()
        r = brownfield.discover(f, self.cfgs(f))
        self.assertEqual(r["rows"], [], r)                 # 렌더한 그대로면 의도와 같음
        self.assertEqual(r["conflicts"], [])
        # 장비에 손으로 넣은 GREEN (두 리프) + leaf-1 에만 있는 VLAN
        d = self.raw()
        d["tenants"] = d["tenants"] + [{"name": "GREEN", "l3vni": 50003, "l3vlan": 3903,
                                        "vlans": [{"id": 50, "vni": 10050, "gateway": "192.168.50.1/24", "name": "web"}]}]
        g = self.fab(d)
        r = brownfield.discover(f, self.cfgs(g))
        new = [x for x in r["rows"] if x["what"] == "new"]
        self.assertEqual([x["tenant"] for x in new], ["GREEN"])
        gt = next(t for t in r["tenants"] if t["name"] == "GREEN")
        self.assertEqual((gt["l3vni"], gt["l3vlan"]), (50003, 3903))   # NX-OS 의 vn-segment · EOS 의 RD 로 L3 VLAN
        self.assertEqual(gt["vlans"], [{"id": 50, "vni": 10050, "gateway": "192.168.50.1/24", "name": "web"}])
        m = brownfield.merged(f, r["tenants"])
        self.assertEqual([t["name"] for t in m], [t["name"] for t in f.tenants] + ["GREEN"])
        from labkit.fabric import model
        model._tenants(m)                                    # 의도 형식으로 검증 통과

    def test_eos_only_and_conflict(self):
        from labkit.fabric import brownfield
        eos = """vrf instance RED
interface Vlan30
   vrf RED
   ip address virtual 192.168.30.1/24
interface Vxlan1
   vxlan vlan 30 vni 10030
   vxlan vlan 40 vni 10040
   vxlan vrf RED vni 50002
router bgp 65002
   vrf RED
      rd 10.0.0.3:3902
"""
        p = brownfield.parse("eos", eos)
        self.assertEqual(p["vrfs"]["RED"], {"l3vni": 50002, "l3vlan": 3902})
        self.assertEqual(p["vlans"][30]["gateway"], "192.168.30.1/24")
        self.assertIsNone(p["vlans"][40]["vrf"])            # VRF 없는 L2 VLAN 은 가져오지 않음
        f = self.fab()
        nx = "\n".join(self.cfgs(f)["leaf-1"].splitlines()) + "\nvrf context RED\n  vni 50009\n"
        r = brownfield.discover(f, {"leaf-1": nx, "leaf-2": eos})
        self.assertTrue(any("RED l3vni" in c for c in r["conflicts"]), r["conflicts"])


class TestOrch(unittest.TestCase):
    raw, fab = TestPolicy.raw, TestPolicy.fab

    def test_templates_status_plan(self):
        import tempfile
        from labkit.fabric import orch, store
        a = self.raw(name="dc1")
        b = self.raw(name="dc2")
        b["tenants"] = [{"name": "RED", "l3vni": 50002, "l3vlan": 3902,
                         "vlans": [{"id": 30, "vni": 10030, "gateway": "192.168.30.1/24"}]}]
        raws = {"dc1": a, "dc2": b}
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"LABKIT_STATE": td}), \
                mock.patch.object(store, "names", return_value=["dc1", "dc2"]), \
                mock.patch.object(store, "raw", side_effect=lambda n: raws[n]), \
                mock.patch.object(store, "load", side_effect=lambda n: (self.fab(raws[n]), {})):
            t = orch.from_site("dc1", "BLUE")
            self.assertEqual(t["sites"], ["dc1"])
            st = orch.status()[0]
            self.assertEqual([r["state"] for r in st["rows"]], ["synced"])
            orch.put(t["tenant"], ["dc1", "dc2"])
            st = orch.status()[0]
            self.assertEqual({r["fabric"]: r["state"] for r in st["rows"]}, {"dc1": "synced", "dc2": "missing"})
            pl = orch.plan("BLUE")
            self.assertEqual([x[0] for x in pl], ["dc2"])
            self.assertEqual([x["name"] for x in pl[0][1]], ["RED", "BLUE"])
            raws["dc2"] = {**b, "tenants": pl[0][1]}                 # 배포했다고 치고
            self.assertEqual(orch.status()[0]["pending"], 0)
            bad = dict(t["tenant"], vlans=[{"id": 30, "vni": 10099, "gateway": "10.1.1.1/24"}])
            with self.assertRaises(ValueError):                         # dc2 의 RED VLAN 30 과 겹침
                orch.put(bad, ["dc1", "dc2"])
            orch.put(t["tenant"], ["dc1"])                              # dc2 에서 빼기
            st = orch.status()[0]
            self.assertEqual({r["fabric"]: r["state"] for r in st["rows"]}["dc2"], "remove")
            pl = orch.plan("BLUE")
            self.assertEqual([x["name"] for x in pl[0][1]], ["RED"])
            with self.assertRaises(ValueError):
                orch.delete("BLUE")                                     # 사이트가 남아 있음


class TestConfdiffEos425(unittest.TestCase):
    def test_logging_default_port(self):
        from labkit.fabric import confdiff
        rc = "logging vrf MGMT host 10.99.34.120 514\n"
        self.assertEqual(confdiff.missing(["logging vrf MGMT host 10.99.34.120"], rc, "eos"), [])
        self.assertEqual(confdiff.missing(["logging vrf MGMT host 10.99.34.121"], rc, "eos"), ["logging vrf MGMT host 10.99.34.121"])


class TestRBAC(unittest.TestCase):
    """사용자 · 역할: 권한 표 · 사용자 · 세션 · 토큰 역할 · 승인 분리 · 실제 HTTP 에서 막힘"""

    def setUp(self):
        import tempfile
        self.td = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict("os.environ", {"LABKIT_PLATFORM": self.td.name})
        self.env.start()
        from labkit import rbac, system
        self.rbac, self.sys = rbac, system

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    def test_allowed_table(self):
        A = self.rbac.allowed
        self.assertTrue(A("viewer", "GET", "/api/fabric/dc1"))
        self.assertFalse(A("viewer", "POST", "/api/fabric/dc1/tenants/preview"))
        self.assertTrue(A("viewer", "POST", "/api/fabric/dc1/path"))              # 경로 분석은 읽기만
        self.assertTrue(A("viewer", "POST", "/api/fabric/dc1/run"))               # 읽기 명령 · 설정 검색
        self.assertTrue(A("viewer", "POST", "/api/search"))
        self.assertFalse(A("viewer", "POST", "/api/fabric/dc1/baselines"))        # 기준점 저장은 운영자부터
        self.assertTrue(A("viewer", "POST", "/api/system/password"))              # 내 암호
        self.assertFalse(A("viewer", "GET", "/api/system/tokens"))
        self.assertTrue(A("operator", "POST", "/api/fabric/dc1/tenants/preview"))
        self.assertTrue(A("operator", "DELETE", "/api/nodes/n1"))
        self.assertFalse(A("operator", "POST", "/api/fabric/pnet"))
        self.assertFalse(A("operator", "POST", "/api/system/upgrade/install"))
        self.assertFalse(A("operator", "POST", "/api/system/users"))
        self.assertTrue(A("admin", "POST", "/api/system/users"))
        self.assertFalse(A("nobody", "GET", "/api/overview"))

    def test_fabric_scope(self):
        R = self.rbac
        R.user_add("park", "operator", "Park-pass-1", fabrics=["dc1"])
        sc = R.scope_of("park")
        self.assertEqual(sc, {"dc1"})
        A = lambda m, p: R.allowed("operator", m, p, sc)
        self.assertTrue(A("POST", "/api/fabric/dc1/tenants/preview"))
        self.assertFalse(A("POST", "/api/fabric/dc2/tenants/preview"))        # 범위 밖
        self.assertFalse(A("GET", "/api/fabric/dc2"))
        self.assertFalse(A("DELETE", "/api/fabric/dc1/x") and False)
        self.assertTrue(A("GET", "/api/fabric/images"))                       # 패브릭 이름이 아닌 경로
        self.assertFalse(A("POST", "/api/fabric"))                            # 새 패브릭은 범위 없는 사람만
        self.assertFalse(A("POST", "/api/orch/multisite/deploy"))             # 여러 패브릭 작업
        self.assertTrue(A("GET", "/api/orch"))
        self.assertTrue(R.allowed("admin", "POST", "/api/fabric/dc2/up", {"dc1"}))
        R.user_set("park", fabrics=[])
        self.assertIsNone(R.scope_of("park"))                                 # 비우면 전부
        with self.assertRaises(ValueError):
            R.user_set("park", fabrics=["../x"])

    def test_users(self):
        R = self.rbac
        R.user_add("kim", "operator", "Kim-pass-1")
        with self.assertRaises(ValueError):
            R.user_add("kim", "viewer", "Kim-pass-2")                              # 같은 이름
        with self.assertRaises(ValueError):
            R.user_add("admin", "viewer", "Kim-pass-2")                            # 예약
        with self.assertRaises(ValueError):
            R.user_add("lee", "viewer", "short")                                   # 암호 규칙
        self.assertEqual(R.check("kim", "Kim-pass-1"), "operator")
        self.assertIsNone(R.check("kim", "wrong-pass"))
        R.user_set("kim", role="viewer")
        self.assertEqual(R.role_of("kim"), "viewer")                              # 바꾸면 바로
        R.user_set("kim", disabled=True)
        self.assertIsNone(R.role_of("kim"))
        self.assertIsNone(R.check("kim", "Kim-pass-1"))
        R.user_del("kim")
        self.assertEqual([u["name"] for u in R.users_list()], ["admin"])
        self.assertNotIn("hash", json.dumps(R.users_list()))

    def test_session_and_token_roles(self):
        from labkit import web
        a = web.App(None, "Portal-pass-1")
        t = a.token("kim")
        self.assertEqual(a.valid(t), "kim")
        self.assertIsNone(a.valid(t.replace(".kim.", ".admin.")))                  # 이름을 바꾸면 서명이 안 맞음
        b = web.App(None, "Portal-pass-1")
        self.assertEqual(b.valid(t), "kim")                                       # 다시 시작해도 세션 유지 (키 파일)
        self.assertEqual(a.valid(a.token("kim.j")), "kim.j")                      # 이름에 . 이 있어도
        self.assertNotEqual(a.token("kim"), a.token("kim"))                       # 같은 초에도 다른 쿠키
        tok = self.sys.token_new("ci", "viewer")
        self.assertEqual(self.sys.token_auth(tok["token"]), ("ci", "viewer"))
        ts = json.loads((Path(self.td.name) / "tokens.json").read_text())
        ts[0].pop("role")
        (Path(self.td.name) / "tokens.json").write_text(json.dumps(ts))
        self.assertEqual(self.sys.token_auth(tok["token"]), ("ci", "admin"))     # 1.2 전 토큰은 admin

    def test_separate_approval(self):
        R = self.rbac
        R.check_approver({"who": "kim"}, "kim")                                   # 꺼져 있으면 통과
        R.settings_set({"separate_approval": True})
        with self.assertRaises(ValueError):
            R.check_approver({"who": "kim"}, "kim")
        R.check_approver({"who": "kim"}, "lee")

    def test_http_viewer_blocked(self):
        import http.client, threading
        from http.server import ThreadingHTTPServer
        from labkit import web
        self.rbac.user_add("view1", "viewer", "View-pass-1")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(web.App(load_cfg(), "Portal-pass-1")))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]

        def req(method, path, body=None, cookie=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            h = {"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {})}
            c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"{}"), r.getheader("Set-Cookie")
        st, b, ck = req("POST", "/api/login", {"user": "view1", "password": "View-pass-1"})
        self.assertEqual((st, b["role"]), (200, "viewer"))
        ck = ck.split(";")[0]
        st, b, _ = req("GET", "/api/session", cookie=ck)
        self.assertEqual((b["user"], b["role"]), ("view1", "viewer"))
        self.assertEqual(req("GET", "/api/system/tokens", cookie=ck)[0], 403)
        st, b, _ = req("POST", "/api/system/tokens", {"name": "x"}, cookie=ck)
        self.assertEqual(st, 403)
        self.assertIn("조회", b["error"])
        self.assertEqual(req("POST", "/api/login", {"user": "view1", "password": "nope-nope"})[0], 403)
        last = self.sys.audit_list(5)
        self.assertTrue(any(e["who"] == "view1" and e["status"] == 403 for e in last))   # 막힌 요청도 감사 기록
        self.rbac.user_set("view1", disabled=True)
        self.assertEqual(req("GET", "/api/session", cookie=ck)[1]["authed"], False)       # 막으면 쿠키도 끝


class TestSystem(unittest.TestCase):
    """컨트롤러 플랫폼: 감사 · 토큰 · 알림 · 백업 · 업그레이드 (장비 없이, 임시 폴더)"""

    def setUp(self):
        import importlib, tempfile
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        for x in ("etc", "var", "opt/lib", "plat"):
            (d / x).mkdir(parents=True)
        self.env = mock.patch.dict("os.environ", {"LABKIT_ETC": str(d / "etc"), "LABKIT_VAR": str(d / "var"),
                                                  "LABKIT_LIB": str(d / "opt/lib"), "LABKIT_PLATFORM": str(d / "plat"),
                                                  "LABKIT_RELEASE_KEY": str(d / "key/rel")})
        self.env.start()
        import labkit.system
        self.sys = importlib.reload(labkit.system)
        self.d = d
        k = self.sys.release_keygen()                                    # 시험용 서명 키 + 신뢰 키
        (d / "etc/release-keys").write_text(self.sys.trust_line(Path(str(k) + ".pub").read_text()))

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    def test_audit_scrub(self):
        self.sys.audit("POST", "/api/system/notify", 200, "1.2.3.4", "portal",
                       {"webhook": "https://x", "mail": {"password": "p"}, "password": "secret1", "tenants": [1, 2]})
        e = self.sys.audit_list()[0]
        self.assertEqual(e["body"]["password"], "********")
        self.assertEqual(e["body"]["tenants"], "[2개]")
        self.assertNotIn("secret1", json.dumps(self.sys.audit_list()))
        self.assertEqual(self.sys.audit_list(q="nomatch"), [])

    def test_tokens(self):
        t = self.sys.token_new("ansible")
        self.assertTrue(t["token"].startswith("lk_"))
        self.assertEqual(self.sys.token_check(t["token"]), "ansible")
        self.assertIsNone(self.sys.token_check("lk_wrong"))
        self.assertNotIn("hash", self.sys.token_list()[0])
        self.assertNotIn(t["token"], (self.d / "plat/tokens.json").read_text())
        self.sys.token_del(t["id"])
        self.assertIsNone(self.sys.token_check(t["token"]))

    def test_notify_webhook_and_alerts(self):
        import http.server, threading
        got = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            self.sys.notify_set({"webhook": f"http://127.0.0.1:{srv.server_port}/h", "severity": "warning"})
            self.assertEqual(self.sys.notify("t", "x", "info"), [])            # 기준보다 낮음
            self.assertEqual(self.sys.notify("t", "x", "critical"), [("webhook", "ok")])
            a = [{"state": "firing", "labels": {"alertname": "BgpDown", "severity": "critical", "fabric": "pol", "device": "leaf-1"},
                  "annotations": {"summary": "BGP 끊김"}}]
            self.assertEqual(self.sys.alerts_tick(a), 1)
            self.assertEqual(self.sys.alerts_tick(a), 0)                       # 같은 경보는 한 번만
            self.assertEqual(self.sys.alerts_tick([]), 1)                      # 풀림
            self.assertIn("BgpDown", got[1]["title"])
            self.assertIn("풀림", got[2]["title"])
            self.assertEqual(self.sys.alerts_tick(a, muted={"pol"}), 0)   # 작업 중인 패브릭은 보류
            self.assertEqual(self.sys.alerts_tick(a), 1)                  # 작업 뒤에도 남아 있으면 보냄
        finally:
            srv.shutdown()
        with self.assertRaises(ValueError):
            self.sys.notify_set({"webhook": "ftp://x"})

    def test_backup_restore(self):
        (self.d / "etc/fabrics").mkdir()
        (self.d / "etc/fabrics/pol.yml").write_text("name: pol\n")
        (self.d / "etc/secret.env").write_text("LABKIT_WEB_PASS=a\n")
        self.sys.BACKUP_ITEMS = [(self.d / "etc/fabrics", "etc/fabrics"), (self.d / "etc/secret.env", "etc/secret.env")]
        fn, data = self.sys.backup_make("0.9", "Backup-pass-1")
        self.assertTrue(fn.endswith(".lkbk"))
        self.assertNotIn(b"LABKIT_WEB_PASS", data)                         # 잠겨 있음
        self.assertEqual(self.sys.backup_inspect(data, "Backup-pass-1")["version"], "0.9")
        for wrong in ("Backup-pass-2", "", None):
            with self.assertRaises(ValueError):
                self.sys.backup_inspect(data, wrong)
        broken = data[:100] + bytes([data[100] ^ 1]) + data[101:]
        with self.assertRaises(ValueError):                                # 손상 → HMAC 에서 거절
            self.sys.backup_restore(broken, "Backup-pass-1")
        with self.assertRaises(ValueError):                                # 짧은 암호로는 안 잠금
            self.sys.backup_make("0.9", "short")
        _, plain = self.sys.backup_make("0.9")                             # 잠그지 않은 것(복원 전 사본)은 복원 안 받음
        with self.assertRaises(ValueError):
            self.sys.backup_restore(plain, "Backup-pass-1")
        (self.d / "etc/fabrics/pol.yml").write_text("name: changed\n")
        self.sys.backup_restore(data, "Backup-pass-1")
        self.assertEqual((self.d / "etc/fabrics/pol.yml").read_text(), "name: pol\n")
        self.assertTrue(list((self.d / "plat").glob("restore-prev-*.tar.gz")))

    def _tar(self, files):
        import io, tarfile
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            for n, b in files.items():
                ti = tarfile.TarInfo(n)
                ti.size = len(b)
                t.addfile(ti, io.BytesIO(b))
        return buf.getvalue()

    def _release(self, ver="9.9.9", extra=None):
        src = self._tar({"labkit/__init__.py": f'__version__ = "{ver}"\n'.encode(), "labkit/web.py": b"", "labkit/monitor.py": b"",
                         "labkit/fabric/__init__.py": b"", "labkit/fabric/deploy.py": b"", "labkit/static/index.html": b"<html>",
                         **(extra or {})})
        return self.sys.release_make(src, ver)

    def test_release_inspect(self):
        info = self.sys.release_inspect(self._release())
        self.assertEqual(info["version"], "9.9.9")
        with self.assertRaises(ValueError):
            self.sys.release_inspect(self._release(extra={"../etc/passwd": b"x"}))
        with self.assertRaises(ValueError):
            self.sys.release_inspect(self._release(extra={"other/x.py": b"x"}))
        bad = self._tar({"labkit/__init__.py": b'__version__ = "1.0"', "release.json": b'{"kind":"labkit-release","version":"2.0"}',
                         "labkit/web.py": b"", "labkit/monitor.py": b"", "labkit/static/index.html": b""})
        with self.assertRaises(ValueError):                                     # 버전 불일치 · 서명 없음
            self.sys.release_inspect(bad)

    def test_release_signature(self):
        """서명 없는 · 고친 · 모르는 키로 서명한 묶음은 거절, 옛 자료 형식으로 내리기도 거절"""
        import io, tarfile
        good = self._release()
        self.assertTrue(self.sys.release_inspect(good)["signed"])
        # 파일 하나를 바꿔 다시 묶음 (서명은 그대로)
        buf = io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(good), mode="r:gz") as s, tarfile.open(fileobj=buf, mode="w:gz") as t:
            for m in s.getmembers():
                data = s.extractfile(m).read()
                if m.name == "labkit/web.py":
                    data, m.size = b"evil()", 6
                t.addfile(m, io.BytesIO(data))
        with self.assertRaises(ValueError) as c:
            self.sys.release_inspect(buf.getvalue())
        self.assertIn("다름", str(c.exception))
        # 다른 키로 서명
        other = self.sys.release_keygen(self.d / "key/other")
        with mock.patch.dict("os.environ", {"LABKIT_RELEASE_KEY": str(other)}):
            foreign = self._release()
        with self.assertRaises(ValueError):
            self.sys.release_inspect(foreign)
        # 신뢰 키가 없으면 아무것도 안 받음
        (self.d / "etc/release-keys").unlink()
        with self.assertRaises(ValueError):
            self.sys.release_inspect(good)
        # 1.0 에서 처음 올라올 때만 묶음의 공개 키를 신뢰 (그 뒤로는 그대로)
        lib = self.d / "opt/lib"
        (lib / "labkit").mkdir(parents=True, exist_ok=True)
        (lib / self.sys.PUB).write_text(Path(str(other) + ".pub").read_text())
        self.assertTrue(self.sys.trust_first_use(lib))
        self.assertFalse(self.sys.trust_first_use(lib))
        self.sys.release_inspect(foreign)
        # 자료 형식: 지금보다 옛 형식 묶음으로 내리기 거절
        with mock.patch.object(self.sys, "DATA_FORMAT", 2), mock.patch.dict("os.environ", {"LABKIT_RELEASE_KEY": str(other)}):
            old = self._release()
        with mock.patch.object(self.sys, "DATA_FORMAT", 3), self.assertRaises(ValueError):
            self.sys.upgrade_stage(old)

    def test_login_lockout(self):
        from labkit import web
        a = web.App(None, "Portal-pass-1")
        self.assertTrue(a.check_pw("Portal-pass-1"))
        for _ in range(4):
            a.failed("10.0.0.9")
        self.assertEqual(a.locked("10.0.0.9"), 0)
        a.failed("10.0.0.9")
        self.assertGreater(a.locked("10.0.0.9"), 0)                       # 5번 틀리면 그 주소만 잠김
        self.assertEqual(a.locked("10.0.0.8"), 0)
        for i in range(5):
            a.failed(f"10.2.0.{i}", "kim")                                 # 주소를 바꿔 가며 한 이름을 두드림
        self.assertGreater(a.locked("10.2.0.99", "kim"), 0)               # 그 이름은 잠김
        self.assertEqual(a.locked("10.2.0.99", "lee"), 0)                 # 다른 이름은 됨
        for i in range(30):
            a.failed(f"10.1.0.{i}")
        self.assertGreater(a.locked("10.0.0.7"), 0)                       # 전체로 30번이면 모두 잠김
        t = a.token()
        a.rotate()
        self.assertFalse(a.valid(t))                                       # 암호를 바꾸면 옛 세션은 끊김
        t = a.token("kim")
        self.assertEqual(a.valid(t), "kim")
        a.revoke(t)
        self.assertEqual(a.check(t), (None, "logout"))                    # 로그아웃한 쿠키는 사본도 못 씀
        t = a.token("kim")
        from labkit import rbac; rbac.settings_set({"idle_minutes": 15})
        self.assertEqual(a.valid(t), "kim")
        sig = t.rsplit(".", 1)[1]
        a.seen[sig] -= 10 * 60
        self.assertEqual(a.valid(t, active=False), "kim")                 # 저절로 새로 고침은 시간을 늘리지 않음
        a.seen[sig] -= 6 * 60
        self.assertEqual(a.check(t, active=False), (None, "idle"))        # 입력 없이 15분 넘음
        self.assertIsNone(a.valid(t))                                      # 한 번 끝나면 계속 끝
        with self.assertRaises(ValueError):
            rbac.settings_set({"idle_minutes": 7})
        self.sys.portal_pass_set("Changed-pass-2")
        self.assertFalse(a.check_pw("Portal-pass-1"))
        self.assertTrue(a.check_pw("Changed-pass-2"))

    def test_portal_password_and_migrate(self):
        from labkit import migrate
        self.assertIsNone(self.sys.portal_pass_check("x"))                # 바꾼 적 없으면 처음 암호로
        with self.assertRaises(ValueError):
            self.sys.portal_pass_set("short")
        self.sys.portal_pass_set("New-portal-9")
        self.assertTrue(self.sys.portal_pass_check("New-portal-9"))
        self.assertFalse(self.sys.portal_pass_check("New-portal-8"))
        self.assertNotIn("New-portal-9", (self.d / "plat/portal.pass").read_text())
        self.assertEqual(migrate.run(self.d / "plat", log=lambda m: None), migrate.DATA_FORMAT)
        (self.d / "plat/format.json").write_text('{"data_format": 99}')
        with self.assertRaises(SystemExit):
            migrate.run(self.d / "plat", log=lambda m: None)

    def test_upgrade_run_and_auto_rollback(self):
        lib = self.d / "opt/lib"
        (lib / "labkit").mkdir()
        (lib / "labkit/__init__.py").write_text('__version__ = "0.3.0"\n')
        self.sys.upgrade_stage(self._release(), "0.3.0")
        self.sys.upgrade_request("install")
        up = self.d / "plat/upgrade"
        with mock.patch.object(self.sys, "_run", return_value=(0, "ok")), mock.patch.object(self.sys, "_portal_ok", return_value="9.9.9"):
            self.sys.upgrade_run(up)
        st = json.loads((up / "status.json").read_text())
        self.assertEqual(st["state"], "done", st)
        self.assertIn("9.9.9", (lib / "labkit/__init__.py").read_text())
        self.assertEqual(self.sys.upgrade_status()["previous"], "0.3.0")
        # 새 버전 포털이 안 뜨면 자동으로 이전 버전
        self.sys.upgrade_stage(self._release("9.9.10"), "9.9.9")
        self.sys.upgrade_request("install")
        with mock.patch.object(self.sys, "_run", return_value=(0, "ok")), mock.patch.object(self.sys, "_portal_ok", return_value=None):
            self.sys.upgrade_run(up)
        st = json.loads((up / "status.json").read_text())
        self.assertEqual(st["state"], "failed")
        self.assertIn("9.9.9", (lib / "labkit/__init__.py").read_text())
        self.assertTrue(any("자동 되돌림" in x for x in st["log"]))

    def test_openapi(self):
        from labkit import apidoc
        sp = apidoc.spec("1.0.0")
        self.assertEqual(sp["openapi"], "3.0.3")
        self.assertIn("/api/fabric/{fabric}/replace", sp["paths"])
        self.assertEqual(sp["paths"]["/api/session"]["get"]["security"], [])


if __name__ == "__main__":
    unittest.main()


class TestMultiSite(unittest.TestCase):
    """사이트 연결 (데모): BGW 모델 · 설정 · 변경 요청 · 오케스트레이터 점검 (장비 없이)"""
    T = [{"name": "BLUE", "l3vni": 50001, "vlans": [{"id": 10, "vni": 10010, "gateway": "192.168.10.1/24"},
                                                 {"id": 20, "vni": 10020, "gateway": "192.168.20.1/24"}]}]

    def raw(self, name="dc1", site=1, **over):
        d = {"name": name, "spine": {"count": 1, "image": "nxosv9k-10.2.4"}, "leaf": {"count": 1, "image": "nxosv9k-10.2.4"},
             "bgw": {"count": 1, "site_id": site}, "tenants": self.T}
        d.update(over)
        return d

    def fab(self, d):
        from labkit.fabric import model
        return model.parse(d, {"LABKIT_FABRIC_PASS": "Lab-pass-1"})

    def ms(self, peer_lo0="10.1.0.201"):
        return {"prefix": 24, "ips": {"bgw-1": "10.250.0.11"},
                "peers": [{"site": 2, "name": "dc2-bgw-1", "ip": "10.250.0.21", "lo0": peer_lo0, "asn": 65111}]}

    def test_model_site_defaults(self):
        a, b = self.fab(self.raw()), self.fab(self.raw("dc2", 2))
        ba, bb = a.device("bgw-1"), b.device("bgw-1")
        self.assertEqual((ba.asn, ba.lo0, ba.vtep, ba.vip), (65011, "10.0.0.201", "10.0.1.201", "10.0.1.250"))
        self.assertEqual((bb.asn, bb.lo0, bb.vip), (65111, "10.1.0.201", "10.1.1.250"))
        self.assertEqual(b.hosts[0].ip, "192.168.10.121/24")                  # 사이트 2 호스트는 .121 부터
        self.assertEqual(a.hosts[0].ip, "192.168.10.101/24")
        sp = b.device("spine-1")
        self.assertIn("bgw-1", [p.peer for p in sp.links])
        self.assertEqual(next(p for p in sp.links if p.peer == "bgw-1").ifname, "Ethernet1/9")
        self.assertIn("10.1.0.201", [p["ip"] for p in sp.evpn_peers])
        self.assertEqual((bb.dci.ifname, bb.port_kind("Ethernet1/2")), ("Ethernet1/2", "dci"))
        with self.assertRaises(ValueError):
            self.fab(self.raw(bgw={"count": 1, "image": "veos-4.29.2F"}))      # BGW 는 NX-OS 만
        with self.assertRaises(ValueError):
            self.fab(self.raw(bgw={"count": 3}))
        with self.assertRaises(ValueError):                                     # 상대가 같은 사이트 번호
            self.fab(self.raw(multisite={**self.ms(), "peers": [{**self.ms()["peers"][0], "site": 1}]}))

    def test_render(self):
        from labkit.fabric import render
        f = self.fab(self.raw())
        b, lf = f.device("bgw-1"), f.device("leaf-1")
        u = render.lines(f, b, "underlay")
        self.assertLess(u.index("evpn multisite border-gateway 1"), u.index("  evpn multisite fabric-tracking"))   # 순서가 거꾸로면 거절됨
        self.assertIn("  multisite border-gateway interface loopback100", render.lines(f, b, "overlay"))
        t = render.lines(f, b, "tenant")
        self.assertIn("    multisite ingress-replication", t)
        self.assertNotIn("interface Vlan10", t)                                # BGW 는 게이트웨이 없음
        self.assertNotIn("    suppress-arp", t)
        self.assertIn("    suppress-arp", render.lines(f, lf, "tenant"))
        self.assertNotIn("multisite", "\n".join(render.lines(f, lf, "tenant")))
        self.assertEqual(render.lines(f, b, "dci"), [])                        # 아직 안 이음
        f2 = self.fab(self.raw(multisite=self.ms()))
        dci = render.lines(f2, f2.device("bgw-1"), "dci")
        for want in ("  ip address 10.250.0.11/24", "  evpn multisite dci-tracking", "    peer-type fabric-external",
                     "      route-map LK-MS-LOCAL out", "ip prefix-list LK-MS-LOCAL seq 30 permit 10.0.1.250/32"):
            self.assertIn(want, dci)
        self.assertNotIn("dci-advertise-pip", "\n".join(dci))

    def test_preview_connect_disconnect(self):
        from labkit.fabric import policy, render
        old, new = self.fab(self.raw()), self.fab(self.raw(multisite=self.ms()))
        full = lambda f, d: "\n".join(l for st in render.STAGES for l in render.lines(f, d, st))
        devs = {d.name: FakeDev(full(old, d)) for d in old.devices}
        pv = policy.preview(FakeRun(devs), old, new)
        self.assertIn("+ 사이트 연결 (데모): 상대 BGW 1대", pv["changes"])
        self.assertIn("    peer-type fabric-external", pv["devices"]["bgw-1"]["add"])
        self.assertEqual(pv["devices"]["leaf-1"]["add"], [])                  # 리프는 그대로
        devs = {d.name: FakeDev(full(new, d)) for d in new.devices}
        pv = policy.preview(FakeRun(devs), new, old)                         # 빼기
        dl = pv["devices"]["bgw-1"]["delete"]
        self.assertIn("  no neighbor 10.250.0.21", dl)
        self.assertIn("no route-map LK-MS-LOCAL", dl)
        self.assertEqual(dl[-1], "default interface Ethernet1/2")
        self.assertIn("- 사이트 연결 (데모)", pv["changes"])

    def test_plan_checks_blocks(self):
        import tempfile
        from labkit.fabric import multisite, store
        raws = {"dc1": self.raw(), "dc2": self.raw("dc2", 2), "dc3": self.raw("dc3", 2), "old": {**self.raw("old"), "bgw": None}}
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"LABKIT_STATE": td}), \
                mock.patch.object(store, "names", return_value=list(raws)), \
                mock.patch.object(store, "raw", side_effect=lambda n: dict(raws[n])), \
                mock.patch.object(store, "load", side_effect=lambda n: (self.fab(raws[n]), {"url": "https://pnet"})):
            multisite.save(["dc1", "dc2"])
            p = multisite.plan()
            self.assertTrue(p["ok"], p["checks"])
            self.assertEqual(p["stretched"], ["BLUE"])
            self.assertEqual(p["blocks"]["dc1"]["ips"], {"bgw-1": "10.250.0.11"})
            self.assertEqual(p["blocks"]["dc1"]["peers"][0], {"site": 2, "name": "dc2-bgw-1", "ip": "10.250.0.21",
                                                              "lo0": "10.1.0.201", "asn": 65111})
            self.fab({**raws["dc1"], "multisite": p["blocks"]["dc1"]})        # 블록이 모델을 통과
            self.assertEqual([x[0] for x in multisite.todo(p)], ["dc1", "dc2"])
            raws["dc1"]["multisite"] = p["blocks"]["dc1"]
            raws["dc2"]["multisite"] = p["blocks"]["dc2"]
            self.assertEqual(multisite.todo(), [])
            multisite.save(["dc1", "dc3"])                                      # dc3 은 dc2 와 같은 사이트 번호 · 값
            p = multisite.plan()
            self.assertTrue(p["ok"])                                            # dc1 · dc3 은 안 겹침
            self.assertIn(("dc2", {}, "사이트 연결 빼기"), multisite.todo(p))    # 목록에서 빠진 dc2 는 빼기
            multisite.save(["dc1", "dc2", "dc3"])
            p = multisite.plan()
            whats = {c["what"] for c in p["checks"] if c["level"] == "bad"}
            self.assertIn("사이트 번호", whats)
            self.assertTrue(any(w.startswith("ASN dc2") for w in whats))
            self.assertFalse(p["blocks"])                                       # 막히면 블록 없음
            multisite.save(["dc1", "old"])
            self.assertIn("old BGW", {c["what"] for c in multisite.plan()["checks"] if c["level"] == "bad"})
            with self.assertRaises(ValueError):
                multisite.save(["nope"])


class TestBuilt(unittest.TestCase):
    def test_built_marker(self):
        import tempfile
        from labkit.fabric import policy
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"LABKIT_STATE": td}):
            self.assertFalse(policy.built("new1"))                      # 저장만 한 패브릭은 관제 안 함
            policy.mark_built("new1")
            self.assertTrue(policy.built("new1"))
            policy.log_change("old1", {"action": "backup"})              # 표시가 없던 옛 패브릭도 이력이 있으면 지은 것
            self.assertTrue(policy.built("old1"))


class TestJobStore(unittest.TestCase):
    def test_saved_and_interrupted(self):
        import json, tempfile, time as _t
        from labkit import jobs
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(jobs.JOBS, clear=True), \
                mock.patch.dict(jobs.STORE, {"dir": None}):
            jobs.enable_store(td)
            j = jobs.run_job("node.create", "t1", lambda j: (j.say("하나"), {"ok": True})[1])
            for _ in range(100):                                     # 끝 표시 뒤 파일에 쓰기까지 잠깐 걸림
                saved = json.loads((Path(td) / f"{j.id}.json").read_text())
                if saved["state"] != "running":
                    break
                _t.sleep(0.05)
            self.assertEqual(saved["state"], "done")
            self.assertTrue(any("하나" in l for l in saved["log"]))
            (Path(td) / "x1.json").write_text(json.dumps({"id": "x1", "kind": "fabric.up", "target": "dc9", "state": "running",
                                                          "started": 1.0, "log": ["00:00:00  [b1] 랩"]}))
            jobs.JOBS.clear()
            jobs.enable_store(td)                                    # 포털 재시작
            self.assertEqual(jobs.JOBS[j.id].view()["state"], "done")
            x = jobs.JOBS["x1"].view(full=True)
            self.assertEqual(x["state"], "failed")                   # 돌던 중 끊긴 작업
            self.assertIn("중단됨", x["log"][-1])
            self.assertFalse(jobs.fabric_busy())


class TestOrchCatalog(unittest.TestCase):
    def test_suggest_free_values(self):
        import tempfile
        from labkit.fabric import orch, orch_catalog, store
        a = TestPolicy.raw(TestPolicy(), name="dc1")
        b = TestPolicy.raw(TestPolicy(), name="dc2")
        b["tenants"] = [{"name": "RED", "l3vni": 50100, "l3vlan": 3902,
                         "vlans": [{"id": 100, "vni": 10100, "gateway": "10.100.0.1/24"}]}]
        raws = {"dc1": a, "dc2": b}
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"LABKIT_STATE": td}), \
                mock.patch.object(store, "names", return_value=["dc1", "dc2"]), \
                mock.patch.object(store, "raw", side_effect=lambda n: raws[n]), \
                mock.patch.object(store, "load", side_effect=lambda n: (TestPolicy.fab(TestPolicy(), raws[n]), {})):
            self.assertEqual(len(orch_catalog.catalog()), 5)
            s = orch_catalog.suggest("three-tier", ["dc1", "dc2"], "SHOP")
            t = s["tenant"]
            self.assertEqual([v["id"] for v in t["vlans"]], [200, 201, 202])        # dc2 가 100 을 씀 → 200 묶음
            self.assertEqual([v["vni"] for v in t["vlans"]], [10200, 10201, 10202])
            self.assertEqual(t["l3vni"], 50200)
            self.assertNotEqual(t["l3vlan"], 3902)
            self.assertEqual(t["vlans"][0]["gateway"], "10.100.1.1/24")             # 10.100.0.0/24 는 RED
            self.assertEqual(t["vlans"][2]["gateway"], "10.100.3.1/25")
            self.assertEqual(t["vlans"][1]["name"], "SHOP-APP")
            orch.put(t, s["sites"])                                                   # 그대로 저장 가능
            s2 = orch_catalog.suggest("three-tier", ["dc1"], "SHOP")
            self.assertEqual(s2["tenant"]["name"], "SHOP-2")                         # 템플릿 이름과 안 겹침
            self.assertEqual(s2["tenant"]["vlans"][0]["id"], 100)                    # dc1 만 고르면 dc2 의 100 은 비어 있는 값
            with self.assertRaises(ValueError):
                orch_catalog.suggest("nope", ["dc1"])


class TestLocks(unittest.TestCase):
    def test_per_fabric_busy_and_pnet_lock(self):
        from labkit import jobs
        from labkit.fabric import deploy
        J = lambda kind, target: type("J", (), {"kind": kind, "target": target, "state": "running"})()
        with mock.patch.dict(jobs.JOBS, {"a": J("fabric.check", "dc1")}, clear=True):
            self.assertTrue(jobs.fabric_busy())
            self.assertTrue(jobs.fabric_busy("dc1"))
            self.assertFalse(jobs.fabric_busy("dc2"))                # 다른 패브릭은 같이 돌 수 있음
            jobs.JOBS["b"] = J("fabric.multisite.deploy", "multisite")
            self.assertTrue(jobs.fabric_busy("dc2"))                 # 여러 패브릭 작업은 모두를 막음
            self.assertEqual(jobs.busy_targets(), (["dc1", "multisite"], True))
        fab = TestPolicy.fab(TestPolicy())
        r1 = deploy.Run(fab, {"url": "https://x", "user": "u", "password": "p"}, log=lambda m: None)
        r2 = deploy.Run(fab, {"url": "https://x", "user": "u", "password": "p"}, log=lambda m: None)
        r1.pn                                                        # PNET 에 처음 손댈 때 잡음
        self.assertTrue(deploy.PNET_LOCK.locked())
        with self.assertRaises(deploy.PnetBusy):
            with deploy.pnet_brief():                                # 화면 조회는 기다리지 않음
                pass
        r2.close()                                                   # 안 잡은 작업이 닫혀도 그대로
        self.assertTrue(deploy.PNET_LOCK.locked())
        r1.close()
        self.assertFalse(deploy.PNET_LOCK.locked())
        with deploy.pnet_brief():
            self.assertTrue(deploy.PNET_LOCK.locked())
        self.assertFalse(deploy.PNET_LOCK.locked())


class TestVault(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        self.env = mock.patch.dict("os.environ", {"LABKIT_PLATFORM": str(d / "plat")})
        self.env.start()
        from labkit.fabric import store
        self.etc = mock.patch.object(store, "ETC", d / "etc")
        self.etc.start()
        (d / "etc").mkdir()
        from labkit import vault
        vault._CACHE.clear()

    def tearDown(self):
        self.etc.stop(); self.env.stop(); self.td.cleanup()

    def test_seal_roundtrip_and_tamper(self):
        from labkit import vault
        v = vault.seal("Labkit2026")
        self.assertTrue(v.startswith("lk1:"))
        self.assertNotIn("Labkit2026", v)
        vault._CACHE.clear()
        self.assertEqual(vault.unseal(v), "Labkit2026")
        self.assertEqual(vault.unseal("plain"), "plain")         # 옛 평문은 그대로
        self.assertEqual(oct(vault.key_path().stat().st_mode & 0o777), "0o600")
        vault._CACHE.clear()
        vault.key_path().write_text(os.urandom(32).hex())        # 열쇠가 바뀌면 못 품
        with self.assertRaises(ValueError):
            vault.unseal(v)

    def test_store_seals_and_migrates_plaintext(self):
        from labkit.fabric import store
        from labkit import vault
        store.save_secrets("https://pnet/", "u", "Pnet-pw1", "Admin-pw1")
        raw = (store.ETC / "fabric.json").read_text()
        self.assertNotIn("Pnet-pw1", raw); self.assertNotIn("Admin-pw1", raw)
        vault._CACHE.clear()
        s = store.secrets()
        self.assertEqual((s["pnet"]["password"], s["admin_password"]), ("Pnet-pw1", "Admin-pw1"))
        self.assertEqual(s["pnet"]["url"], "https://pnet")
        (store.ETC / "fabric.json").write_text(json.dumps({"pnet": {"url": "https://p", "user": "u", "password": "old1"},
                                                           "admin_password": "old2"}))
        self.assertEqual(store.secrets()["admin_password"], "old2")
        raw = (store.ETC / "fabric.json").read_text()
        self.assertNotIn("old1", raw); self.assertNotIn("old2", raw)  # 처음 읽을 때 잠가 다시 씀
        vault.key_path().unlink()                                   # 열쇠를 잃으면: 화면이 죽지 않고 암호만 빈 값
        vault._CACHE.clear()
        self.assertFalse(store.pnet_public()["configured"])


class FakeFlash(FakeDev):
    """기준점 시험용: 장비 파일 시스템 + checkpoint · rollback · dir · diff · delete 흉내"""
    def __init__(self, running):
        super().__init__(running)
        self.files = {}

    def show(self, line, timeout=120):
        import re as _re
        m = _re.match(r"^(checkpoint file|copy running-config) (\S+)$", line)
        if m:
            self.files[m.group(2)] = self.rc
            return "Done"
        m = _re.match(r"^(rollback running-config file|configure replace) (\S+)$", line)
        if m:
            self.rc = self.files[m.group(2)]
            return "Rollback completed successfully."
        m = _re.match(r"^(show diff rollback-patch running-config file|diff running-config) (\S+)$", line)
        if m:
            return "Rollback Patch is Empty" if self.files.get(m.group(2)) == self.rc else "Generating Rollback Patch\nno interface loopback99"
        m = _re.match(r"^dir (\S+)$", line)
        if m:
            return "  100  lk  " + m.group(1).split(":", 1)[1] if m.group(1) in self.files else "No such file"
        m = _re.match(r"^delete (\S+)", line)
        if m:
            self.files.pop(m.group(1), None)
            return ""
        raise AssertionError(f"모르는 명령: {line}")


class TestBaseline(unittest.TestCase):
    def test_save_preview_reset_delete(self):
        import tempfile
        from labkit.fabric import baseline, policy
        tp = TestPolicy()
        raw = tp.raw()
        fab = tp.fab(raw)
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"LABKIT_STATE": td}):
            devs = {d.name: FakeFlash(f"hostname {d.name}\n") for d in fab.devices}
            run = FakeRun(devs)
            m = baseline.save(run, fab, raw, label="수업 시작", who="kim")
            self.assertEqual(m["devices"], sorted(devs))
            self.assertIn("bootflash:lk-base-", next(iter(devs["spine-1"].files)))    # NX-OS 는 bootflash
            self.assertIn("flash:lk-base-", next(iter(devs["leaf-2"].files)))         # EOS 는 flash
            self.assertEqual([b["label"] for b in baseline.listing(fab.name)], ["수업 시작"])
            self.assertTrue(all(x["lines"] == 0 for x in baseline.preview(run, fab, m["id"]).values()))
            devs["leaf-1"].rc += "interface loopback99\n"                             # 실습하며 바뀜
            pv = baseline.preview(run, fab, m["id"])
            self.assertEqual(pv["leaf-1"]["lines"], 1)
            saved = []
            res = baseline.reset_quick(run, fab, m["id"], saved.append, who="kim")
            self.assertNotIn("loopback99", devs["leaf-1"].rc)                         # 되돌림
            self.assertTrue(all(d.saved for d in devs.values()))                        # 저장까지
            self.assertEqual(saved[0]["name"], raw["name"])                             # 의도도 기준점 것으로
            self.assertTrue(res["backup"].endswith("before-reset"))
            self.assertEqual(baseline.get(fab.name, m["id"])["resets"], 1)
            self.assertIn("baseline.reset", [h["action"] for h in policy.history(fab.name)])
            devs["leaf-2"].files.clear()                                                 # 장비를 갈아 파일이 없음
            with self.assertRaises(RuntimeError) as cm:
                baseline.reset_quick(run, fab, m["id"], saved.append)
            self.assertIn("완전 초기화", str(cm.exception))
            baseline.delete(run, fab, m["id"])
            self.assertEqual(baseline.listing(fab.name), [])
            self.assertEqual(devs["spine-1"].files, {})
            with self.assertRaises(ValueError):
                baseline.get(fab.name, "../x")


class TestRunCmd(unittest.TestCase):
    def test_read_only_guard(self):
        from labkit.fabric import runcmd
        ok = runcmd.check_cmds(["show nve peers", " show ip route vrf all | include 10.", "ping 10.0.0.1 vrf MGMT", ""])
        self.assertEqual(len(ok), 3)
        for bad in ["configure terminal", "show run ; conf t", "show run > bootflash:x", "show run | redirect bootflash:x",
                    "show tech | tee x", "reload", "copy run start", "show run | bash rm x"]:
            with self.assertRaises(ValueError, msg=bad):
                runcmd.check_cmds([bad])
        with self.assertRaises(ValueError):
            runcmd.check_cmds(["show version"] * 11)

    def test_grep_sections(self):
        from labkit.fabric import runcmd
        rc = "!Time: Sun Dec 27\nhostname leaf-1\nvlan 10\n  vn-segment 10010\nvlan 20\n  vn-segment 10020\ninterface nve1\n  member vni 10010\n"
        h = runcmd.grep(rc, "vn-segment")
        self.assertEqual([x["section"] for x in h], ["vlan 10", "vlan 20"])
        self.assertEqual(runcmd.grep(rc, r"^vlan \d+$", regex=True)[1]["text"], "vlan 20")
        self.assertEqual(runcmd.grep(rc, "Sun Dec"), [])                       # 시각 줄은 찾지 않음
        with self.assertRaises(ValueError):
            runcmd.grep(rc, "(", regex=True)

    def test_run_and_search(self):
        import tempfile
        from labkit.fabric import runcmd, policy
        fab = TestPolicy().fab()

        class C:
            def __init__(self, name):
                self.name = name

            def show(self, cmd, timeout=40):
                if "bad" in cmd:
                    raise RuntimeError("% Invalid command")
                return f"{self.name}: {cmd}"

            def running(self):
                return f"hostname {self.name}\nvlan 10\n  vn-segment 10010\n"
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"LABKIT_STATE": td}), \
                mock.patch("labkit.fabric.api.client", lambda f, d, log=None: C(d.name)):
            rec = runcmd.run(fab, ["leaf-1", "leaf-2"], ["show version", "show bad"], who="lee")
            self.assertEqual(sorted(rec["devices"]), ["leaf-1", "leaf-2"])
            self.assertEqual(rec["devices"]["leaf-1"][0]["out"], "leaf-1: show version")
            self.assertFalse(rec["devices"]["leaf-2"][1]["ok"])                      # 장비가 거절해도 결과로
            self.assertEqual(runcmd.runs(fab.name)[0]["who"], "lee")
            self.assertIn("===== leaf-1 : show version", runcmd.as_text(runcmd.run_get(fab.name, rec["id"])))
            with self.assertRaises(ValueError):
                runcmd.run(fab, ["nope"], ["show version"])
            policy.auto_backup(fab.name, {"leaf-1": "vlan 10\n  vn-segment 10010\n", "spine-1": "hostname spine-1\n"})
            r = runcmd.search(fab, "vn-segment")                                     # 마지막 백업에서
            self.assertEqual([x["device"] for x in r["devices"] if x["hits"]], ["leaf-1"])
            r = runcmd.search(fab, "vn-segment", live=True)                         # 지금 설정에서
            self.assertEqual(r["total"], 3)


class TestOffsite(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict("os.environ", {"LABKIT_PLATFORM": self.td.name + "/plat"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    def test_settings_validate_and_mask(self):
        from labkit import offsite
        with self.assertRaises(ValueError):
            offsite.put({"git": {"enabled": True, "url": ""}})
        with self.assertRaises(ValueError):
            offsite.put({"git": {"url": "http://x; rm -rf /"}})
        with self.assertRaises(ValueError):
            offsite.put({"sftp": {"host": "nas", "user": "bk", "path": "../etc"}})
        c = offsite.put({"git": {"enabled": True, "url": "git@nas.lab:net/configs.git"},
                         "sftp": {"enabled": True, "host": "192.0.2.5", "user": "bk", "passphrase": "Long-pass-9"}})
        self.assertEqual(c["sftp"]["passphrase"], "********")
        raw = offsite.get(masked=False)["sftp"]["passphrase"]
        self.assertTrue(raw.startswith("lk1:"))                             # 잠가서 저장
        offsite.put({"git": c["git"], "sftp": {**c["sftp"], "passphrase": "********"}})
        self.assertEqual(offsite.get(masked=False)["sftp"]["passphrase"], raw)   # 가린 값을 보내면 그대로 둠

    def test_due(self):
        from labkit import offsite
        offsite.put({"git": {"enabled": True, "url": "git@nas:c.git"}, "sftp": {"enabled": True, "host": "nas", "user": "bk", "hour": 2}})
        now = time.mktime((2026, 12, 27, 3, 0, 0, 0, 0, -1))
        self.assertEqual(offsite.due(now), ["git", "sftp"])                  # 한 번도 안 보냄
        offsite._set_state("git", ok=True, try_ts=now - 60)
        offsite._set_state("sftp", ok=True, try_ts=now - 60, ok_day="2026-12-27")
        self.assertEqual(offsite.due(now), [])
        offsite.kick()
        self.assertEqual(offsite.due(now), ["git"])                          # 새 백업
        offsite._set_state("git", ok=False, try_ts=now - 60)
        self.assertEqual(offsite.due(now), [])                               # 실패 직후엔 15분 기다림
        early = time.mktime((2026, 12, 28, 1, 0, 0, 0, 0, -1))
        offsite._set_state("git", ok=True, try_ts=early - 60)
        Path(self.td.name, "plat", "offsite.dirty").unlink()
        self.assertEqual(offsite.due(early), [])                             # 정한 시각(2시) 전

    @unittest.skipUnless(__import__("shutil").which("git"), "git 없음")
    def test_git_sync_to_bare_repo(self):
        import subprocess
        from labkit import offsite
        bare = Path(self.td.name, "remote.git")
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        cfg = {"enabled": True, "url": f"file://{bare}", "branch": "main"}
        data = {"dc1": {"intent": "name: dc1\n", "configs": {"leaf-1": ("b1", "hostname leaf-1\n"), "spine-1": ("b1", "hostname spine-1\n")}}}
        self.assertIn("연결됨", offsite.git_test(cfg))
        self.assertIn("push", offsite.git_sync(cfg, data))
        self.assertIn("바뀐 것 없음", offsite.git_sync(cfg, data))
        data["dc1"]["configs"]["leaf-1"] = ("b2", "hostname leaf-1\nvlan 30\n")
        del data["dc1"]["configs"]["spine-1"]
        offsite.git_sync(cfg, data)
        log = subprocess.run(["git", "-C", str(bare), "log", "--format=%an %s", "main"], capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(len(log), 2)
        self.assertTrue(log[0].startswith("labkit labkit: dc1"))
        files = subprocess.run(["git", "-C", str(bare), "ls-tree", "-r", "--name-only", "main"], capture_output=True, text=True).stdout.split()
        self.assertEqual(sorted(files), ["README.md", "dc1/intent.yml", "dc1/leaf-1.cfg"])
        self.assertIn("vlan 30", subprocess.run(["git", "-C", str(bare), "show", "main:dc1/leaf-1.cfg"], capture_output=True, text=True).stdout)

    def test_sftp_send_and_prune(self):
        import io
        import tarfile
        from labkit import offsite
        calls = []

        def fake(cfg, batch, timeout=0):
            calls.append(batch)
            if batch.startswith("put") or "\nput" in batch:
                src = batch.split('put "')[1].split('"')[0]
                calls.append(Path(src).read_bytes())
            if batch.startswith("ls -1"):
                return "\n".join(f"sftp> ls\nlabkit-backup/configs-202612{d:02d}-020000.tar.gz" for d in range(1, 6))
            return ""
        cfg = {"host": "nas", "port": 22, "user": "bk", "path": "labkit-backup", "keep": 3, "passphrase": ""}
        data = {"dc1": {"intent": "name: dc1\n", "configs": {"leaf-1": ("b1", "hostname leaf-1\n")}}}
        with mock.patch.object(offsite, "_sftp", fake), mock.patch("shutil.which", lambda n: "/usr/bin/" + n):
            msg = offsite.sftp_send(cfg, data)
        self.assertIn("옛것 2개 지움", msg)
        t = tarfile.open(fileobj=io.BytesIO(calls[1]))
        self.assertEqual(sorted(t.getnames()), ["dc1/intent.yml", "dc1/leaf-1.cfg"])
        self.assertIn('rm "labkit-backup/configs-20261201-020000.tar.gz"', calls[-1])
        self.assertNotIn("20261203", calls[-1])

    def test_failure_notifies_once(self):
        from labkit import offsite
        sent = []
        with mock.patch("labkit.system.notify", lambda *a, **k: sent.append(a)):
            def boom():
                raise RuntimeError("fatal: repository not found")
            offsite._do("git", boom)
            offsite._do("git", boom)
            self.assertEqual(len(sent), 1)                                    # 실패가 시작될 때만
            self.assertEqual(offsite.state()["git"]["fails"], 2)
            offsite._do("git", lambda: "push ok")
            self.assertEqual(offsite.state()["git"]["fails"], 0)
            offsite._do("git", boom)
            self.assertEqual(len(sent), 2)                                    # 다시 실패하기 시작하면 또 한 번

    def test_skip_workdir_in_controller_backup(self):
        from labkit import system
        self.assertTrue(system.SKIP_IN_BACKUP.search("var/platform/offsite"))
        self.assertTrue(system.SKIP_IN_BACKUP.search("var/platform/offsite/git/dc1/leaf-1.cfg"))
        self.assertFalse(system.SKIP_IN_BACKUP.search("var/platform/offsite.json"))


class TestNxapiSave(unittest.TestCase):
    def test_retry_when_not_ready(self):
        from labkit.fabric import api
        from labkit.fabric.term import ConfigError
        c = api.NxApi("192.0.2.1", "admin", "x", name="spine-1")
        calls = []

        def rpc(cmds, method="cli", timeout=None):
            calls.append(cmds[0])
            if len(calls) < 3:
                raise ConfigError("spine-1: 'copy running-config startup-config' 거부: Configuration update aborted: system not ready")
            return [{}]
        with mock.patch.object(c, "_rpc", rpc), mock.patch("time.sleep"):
            c.save()
        self.assertEqual(len(calls), 3)
        with mock.patch.object(c, "_rpc", side_effect=ConfigError("x: 거부: % Invalid")), mock.patch("time.sleep"):
            with self.assertRaises(ConfigError):
                c.save()

    def test_batch_resent_after_timeout(self):
        from labkit.fabric import api
        from labkit.fabric.term import ConfigError
        c = api.NxApi("192.0.2.1", "admin", "x", name="leaf-1")
        sent = []

        def rpc(cmds, method="cli", timeout=None):
            if cmds == ["show clock"]:
                return [{"msg": "ok"}]
            sent.append((tuple(cmds), timeout))
            if len(sent) == 1:
                raise api.ApiError("leaf-1: API 접속 실패 (192.0.2.1): The read operation timed out")
            return [{}] * len(cmds)
        with mock.patch.object(c, "_rpc", rpc), mock.patch("time.sleep"):
            c.configure(["interface loopback0", "  ip address 10.0.0.2/32", "router bgp 65001"])
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0][0], sent[1][0])
        self.assertEqual(sent[1][1], 300)
        # 명령 거절은 다시 보내지 않음, 접속 거부도 그대로 실패
        with mock.patch.object(c, "_rpc", side_effect=ConfigError("x: 거부: % Invalid")), mock.patch("time.sleep"):
            with self.assertRaises(ConfigError):
                c.configure(["bogus"])
        with mock.patch.object(c, "_rpc", side_effect=api.ApiError("x: API 접속 실패: Connection refused")), mock.patch("time.sleep"):
            with self.assertRaises(api.ApiError):
                c.configure(["interface loopback0"])


class TestReport(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict("os.environ", {"LABKIT_PLATFORM": self.td.name + "/plat", "LABKIT_STATE": self.td.name + "/st"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    def test_build_render_make(self):
        from labkit import report, system
        from labkit.fabric import policy
        fab = TestPolicy().fab()
        now = time.time()
        policy.log_change(fab.name, {"action": "tenant.apply", "who": "kim", "result": "done"})
        policy.log_change(fab.name, {"action": "check", "result": "drift", "devices": {"leaf-1": {"ok": False, "missing": 3, "extra": 0}}})
        policy.auto_backup(fab.name, {"leaf-1": "hostname leaf-1\n"})
        jd = system.root() / "jobs"
        jd.mkdir()
        (jd / "a.json").write_text(json.dumps({"id": "a", "kind": "fabric.up", "target": fab.name, "state": "failed", "started": now - 60,
                                               "result": {"ok": False, "error": "<b>PNET 응답 없음</b>"}}))
        (jd / "b.json").write_text(json.dumps({"id": "b", "kind": "fabric.check", "target": fab.name, "state": "done", "started": now - 9 * 86400}))
        system.audit("POST", "/api/login", 200, who="kim")
        system.audit("POST", "/api/login", 401, who="x")

        def prom(q, p=None):
            if "device_up" in q:
                return [{"metric": {"device": "leaf-1"}, "value": [0, "0.98"]}, {"metric": {"device": "spine-1"}, "value": [0, "1"]}]
            if "cpu" in q:
                return [{"metric": {"device": "leaf-1"}, "value": [0, "71.4"]}]
            return [{"metric": {"alertname": "DeviceDown", "severity": "critical", "device": "leaf-1"}}]
        with mock.patch("labkit.fabric.store.names", lambda: [fab.name]), \
                mock.patch("labkit.fabric.store.load", lambda n: (fab, {})), mock.patch.object(report, "_prom", prom):
            r = report.build("daily", now)
            f = r["fabrics"][0]
            self.assertEqual(f["device_rows"]["leaf-1"], {"up": 98.0, "cpu": 71})
            self.assertEqual(f["alerts"], [("DeviceDown", "critical", "leaf-1")])
            self.assertEqual([c["action"] for c in f["changes"]], ["tenant.apply"])     # 점검 · 자동 백업은 따로 셈
            self.assertEqual((f["auto_backups"], f["compliance"]["ok"], f["compliance"]["drift"]), (1, False, ["leaf-1"]))
            self.assertEqual(r["platform"]["jobs"], 1)                                     # 9일 전 작업은 일간에서 빠짐
            self.assertEqual(r["platform"]["logins"], {"ok": 1, "fail": 1})
            self.assertEqual(r["grade"], "warn")
            page = report.render(r)
            self.assertIn("테넌트 적용", page)
            self.assertIn("&lt;b&gt;PNET", page)                                           # 까닭 글자는 HTML 로 풀지 않음
            self.assertNotIn("<script", page)
            sent = []
            with mock.patch("labkit.system.notify", lambda *a, **k: sent.append((a, k))):
                m = report.make("weekly", send=True, now=now)
            self.assertEqual(m["period"], "weekly")
            self.assertIn("<html", sent[0][1]["html"])
            self.assertIn(fab.name, sent[0][0][1])
            self.assertEqual(report.listing()[0]["id"], m["id"])
            self.assertIn("주간 운영 리포트", report.page(m["id"]))
            with self.assertRaises(ValueError):
                report.page("../../etc/passwd")
            report.put({"daily": True, "weekly": False, "hour": 7, "keep": 1})
            report.make("daily", now=now + 2)
            self.assertEqual(len(report.listing()), 1)                                     # keep 1

    def test_due(self):
        from labkit import report
        report.put({"daily": True, "weekly": True, "hour": 7, "weekday": 0})
        mon_6 = time.mktime((2026, 12, 28, 6, 0, 0, 0, 0, -1))           # 월요일
        self.assertEqual(report.due(mon_6), [])
        self.assertEqual(report.due(mon_6 + 3600), ["daily", "weekly"])
        with mock.patch.object(report, "listing", lambda: [{"id": "20261228-070001-daily", "period": "daily"}]):
            self.assertEqual(report.due(mon_6 + 3600), ["weekly"])
        self.assertEqual(report.due(mon_6 + 86400 + 3600), ["daily"])    # 화요일은 주간 없음

    def test_rbac(self):
        from labkit import rbac
        self.assertTrue(rbac.allowed("viewer", "GET", "/api/reports/20261227-070000-daily"))
        self.assertFalse(rbac.allowed("viewer", "POST", "/api/reports"))
        self.assertTrue(rbac.allowed("operator", "POST", "/api/reports"))
        self.assertFalse(rbac.allowed("operator", "POST", "/api/reports/config"))
        self.assertFalse(rbac.allowed("operator", "GET", "/api/system/offsite"))
        self.assertFalse(rbac.allowed("operator", "GET", "/api/reports", scope={"dc1"}))


class TestImpact(unittest.TestCase):
    def fabs(self, edit):
        import copy
        from labkit.fabric import model
        d = yaml.safe_load((ROOT / "fabric.example.yml").read_text())
        old = model.parse(d, {"LABKIT_FABRIC_PASS": "Lab-pass-1"})
        d2 = copy.deepcopy(d)
        edit(d2)
        return old, model.parse(d2, {"LABKIT_FABRIC_PASS": "Lab-pass-1"})

    def run_(self, edit, table=None):
        from labkit.fabric import impact, policy
        old, new = self.fabs(edit)
        d = policy.diff(old, new)
        pv = {"devices": {"leaf-1": {"delete": ["no vlan 20"], "add": []}}}
        return impact.analyze(old, new, d, pv, table or {}, now=1000)

    def ep(self, vlan, leaf="leaf-1", port="Ethernet1/3", last=990):
        return {f"m{vlan}{port}": {"mac": f"aabb.cc00.{vlan:04d}", "vlan": vlan, "leaf": leaf, "port": port, "host": "h1",
                                    "ips": ["192.168.20.101"], "last": last}}

    def test_add_vlan(self):
        r = self.run_(lambda d: d["tenants"][0]["vlans"].append({"id": 30, "vni": 10030, "gateway": "192.168.30.1/24"}))
        whats = [i["what"] for i in r["items"]]
        self.assertIn("BLUE VLAN 30 추가", whats)
        self.assertIn("호스트 h3 VLAN 10 → 30", whats)          # VLAN 을 고정하지 않은 호스트는 다시 나눠지며 옮겨 감
        self.assertEqual(r["level"], "mid")

        def pinned(d):
            d["tenants"][0]["vlans"].append({"id": 30, "vni": 10030, "gateway": "192.168.30.1/24"})
            d["hosts"] = [{"name": "h1", "vlan": 10}, {"name": "h2", "vlan": 20}, {"name": "h3", "vlan": 10}, {"name": "h4", "vlan": 20}]

        def pin_only(d):
            d["hosts"] = [{"name": "h1", "vlan": 10}, {"name": "h2", "vlan": 20}, {"name": "h3", "vlan": 10}, {"name": "h4", "vlan": 20}]
        from labkit.fabric import impact, policy
        _, base = self.fabs(pin_only)
        _, new = self.fabs(pinned)
        r = impact.analyze(base, new, policy.diff(base, new), {"devices": {}}, {}, now=1000)
        self.assertEqual((r["level"], [i["what"] for i in r["items"]]), ("low", ["BLUE VLAN 30 추가"]))

    def test_remove_vlan_with_live_endpoint_is_high(self):
        def rm(d):
            d["tenants"][0]["vlans"] = d["tenants"][0]["vlans"][:1]
        r = self.run_(rm, self.ep(20))
        self.assertEqual((r["level"], r["endpoints"]), ("high", 1))
        self.assertIn("통신 끊김", r["items"][0]["path"]["after"])
        self.assertIn("h1 (192.168.20.101) · leaf-1 Ethernet1/3", r["items"][0]["endpoints"])
        r = self.run_(rm, self.ep(20, last=10))                   # 오래전에 본 것은 지금 통신 중이 아님
        self.assertEqual(r["level"], "mid")

    def test_gateway_change_is_mid(self):
        def gw(d):
            d["tenants"][0]["vlans"][1]["gateway"] = "192.168.20.254/24"
        r = self.run_(gw)
        self.assertEqual(r["level"], "mid")
        self.assertIn("게이트웨이 192.168.20.1/24 → 192.168.20.254/24", r["items"][0]["what"])

    def test_uplink_shutdown(self):
        def one(d):
            d["interfaces"] = [{"device": "leaf-1", "name": "Ethernet1", "shutdown": True}]
        r = self.run_(one)
        self.assertEqual(r["level"], "mid")                       # 스파인 2대 → 업링크 하나 남음
        self.assertIn("이중화 줄어듦", r["items"][0]["what"])

        def both(d):
            d["interfaces"] = [{"device": "leaf-1", "name": "Ethernet1", "shutdown": True},
                               {"device": "leaf-1", "name": "Ethernet2", "shutdown": True}]
        r = self.run_(both)
        self.assertEqual(r["level"], "high")
        self.assertTrue(any("마지막 업링크" in i["what"] for i in r["items"]))

    def test_confirm_rule(self):
        from labkit.fabric import impact
        self.assertTrue(impact.needs_confirm({"impact": {"level": "high"}}))
        self.assertFalse(impact.needs_confirm({"impact": {"level": "mid"}}))
        self.assertFalse(impact.needs_confirm({}))                 # 예전 요청


class TestCapture(unittest.TestCase):
    @staticmethod
    def pcap(pkts):
        import struct
        out = struct.pack("<IHHiIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 1)
        for i, p in enumerate(pkts):
            out += struct.pack("<IIII", 1000 + i, 0, len(p), len(p)) + p
        return out

    @staticmethod
    def udp(src, dst, dport):
        import struct
        eth = b"\x00\x11" * 3 + b"\x00\x22" * 3 + b"\x08\x00"
        ip = bytes([0x45, 0]) + struct.pack("!H", 28) + b"\x00" * 4 + bytes([64, 17]) + b"\x00\x00" + \
            bytes(map(int, src.split("."))) + bytes(map(int, dst.split(".")))
        return eth + ip + struct.pack("!HHHH", 50000, dport, 8, 0)

    def test_trim_and_summary(self):
        from labkit.fabric import capture
        vx = self.udp("10.0.1.1", "10.0.1.2", 4789)
        arp = b"\xff" * 6 + b"\x00\x22" * 3 + b"\x08\x06" + b"\x00" * 28
        blob = self.pcap([vx, vx, arp])
        cut, n = capture.trim(blob + b"\x01\x02\x03")              # 끝이 잘린 조각은 버림
        self.assertEqual((cut, n), (blob, 3))
        cut, n = capture.trim(blob[:-5])
        self.assertEqual(n, 2)
        s = capture.summarize(blob)
        self.assertEqual((s["packets"], s["seconds_seen"]), (3, 2))
        self.assertEqual(s["protocols"][0], ("VXLAN", 2))
        self.assertEqual(s["talkers"], [["10.0.1.1 → 10.0.1.2", 2]])

    def test_ports_and_filter(self):
        from labkit.fabric import capture
        fab = TestFabric().fab(leaf_image="nxosv9k-10.2.4")
        leaf = fab.device("leaf-1")
        self.assertEqual(capture.iface_index(leaf, "mgmt0"), 0)
        self.assertEqual(capture.iface_index(leaf, "Ethernet1/3"), 3)
        with self.assertRaises(ValueError):
            capture.iface_index(leaf, "Ethernet9/9")
        t = {x["device"]: x for x in capture.targets(fab)}
        self.assertEqual(t["leaf-1"]["ports"][1], {"name": "Ethernet1/1", "peer": "spine-1"})
        self.assertTrue(t["h1"]["host"])
        for ok in ["", "udp port 4789", "host 192.168.10.101 and (icmp or arp)", "not port 22", "ether[12:2] = 0x8100"]:
            self.assertTrue(capture.FILTER_RE.match(ok), ok)
        for bad in ["port 22; reboot", "$(id)", "`id`", "a' b", 'x"', "a\nb"]:
            self.assertFalse(capture.FILTER_RE.match(bad), bad)

    def test_run_with_fake_ssh(self):
        import io
        from labkit.fabric import capture
        fab = TestFabric().fab(leaf_image="nxosv9k-10.2.4")
        blob = self.pcap([self.udp("10.0.0.1", "10.0.0.2", 179)])
        sent = {}

        class P:
            returncode = 0

            def __init__(self, remote):
                sent["remote"] = remote
                self.stdout = io.BufferedReader(io.BytesIO(blob + b"\x09"))

            def communicate(self, timeout=None):
                return b"", b""

            def kill(self):
                pass

        class R:
            def close(self):
                sent["closed"] = True
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"LABKIT_STATE": td, "LABKIT_PLATFORM": td + "/p"}), \
                mock.patch.object(capture, "settings", lambda masked=True: {"host": "192.0.2.30", "port": 22, "user": "root", "password": ""}), \
                mock.patch.object(capture, "_tap", lambda r, f, d, p: "vunl6_3"), \
                mock.patch.object(capture, "_ssh", lambda cfg, remote, t: P(remote)):
            m = capture.run(R(), fab, "leaf-1", "Ethernet1/3", 10, "tcp port 179", who="kim", say=lambda s: None)
            self.assertIn("timeout 10 tcpdump -i vunl6_3", sent["remote"])
            self.assertIn("'tcp port 179'", sent["remote"])                          # 필터는 따옴표로
            self.assertTrue(sent["closed"])                                          # PNET 잠금을 캡처 전에 놓음
            self.assertEqual((m["packets"], m["seconds"], m["bytes"]), (1, 10, len(blob)))
            self.assertEqual(capture.pcap(fab.name, m["id"]), blob)
            self.assertEqual(capture.listing(fab.name)[0]["protocols"], [["UDP", 1]])           # UDP 179 는 BGP 가 아님
            with self.assertRaises(ValueError):
                capture.run(R(), fab, "leaf-1", "Ethernet1/3", 61)
            with self.assertRaises(ValueError):
                capture.run(R(), fab, "leaf-1", "Ethernet1/3", 10, "x; reboot")
            with self.assertRaises(ValueError):
                capture.pcap(fab.name, "../../x")

    def test_rbac(self):
        from labkit import rbac
        self.assertFalse(rbac.allowed("viewer", "POST", "/api/fabric/dc1/capture"))
        self.assertTrue(rbac.allowed("operator", "POST", "/api/fabric/dc1/capture"))
        self.assertTrue(rbac.allowed("viewer", "GET", "/api/fabric/dc1/captures/20261227-120000.pcap"))
        self.assertFalse(rbac.allowed("operator", "POST", "/api/system/capture"))

    def test_runtime_id_from_console_port(self):
        """랩을 다시 지으면 랩 파일 id(1)와 PNET 실행 번호(5)가 달라진다 — 탭은 실행 번호 (12/27 실측)"""
        from labkit.fabric import capture
        self.assertEqual(capture.runtime_id({"id": 1, "port": 30005}), 5)
        self.assertEqual(capture.runtime_id({"id": "2", "port": "30006"}), 6)
        self.assertEqual(capture.runtime_id({"id": 3, "port": 0}), 3)          # 꺼져 있으면 id


class TestDeployStages(unittest.TestCase):
    def test_every_stage_has_tag_and_dci_skips_without_bgw(self):
        """1.2.0 에서 dci 단계를 더하며 표를 안 고쳐 짓기가 마지막에 KeyError 'dci' 로 멈췄다 (1.3 완전 초기화 실측으로 찾음)"""
        from labkit.fabric import deploy
        fab = TestFabric().fab(leaf_image="nxosv9k-10.2.4")
        r = deploy.Run.__new__(deploy.Run)
        r.fab, said = fab, []
        r.say = said.append
        r.pick = lambda only: []
        r.each = lambda devs, fn: None
        r.check = lambda name: True
        for st in deploy.STAGES:
            r.stage(st)
        self.assertEqual([s.split()[1] for s in said if s.startswith("[") and s.endswith("설정")],
                         ["mgmt", "underlay", "overlay", "tenant"])


class TestNoUndefinedNames(unittest.TestCase):
    """함수 안에서만 import 하는 곳이 많아 빠뜨리기 쉽다 (12/27 capture_job 의 store) — 모듈 · 내장에 없는 전역 이름을 찾는다"""

    def test_labkit_sources(self):
        import builtins
        import pathlib
        import symtable
        root = pathlib.Path(__file__).resolve().parent.parent
        known = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__spec__", "__builtins__"}
        bad = []
        for path in sorted([*root.joinpath("labkit").rglob("*.py"), *root.joinpath("ansible", "library").glob("*.py")]):
            top = symtable.symtable(path.read_text(encoding="utf-8"), str(path), "exec")
            mod = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_global()}

            def walk(t):
                for ch in t.get_children():
                    for s in ch.get_symbols():
                        n = s.get_name()
                        if s.is_referenced() and s.is_global() and not s.is_declared_global() and n not in mod and n not in known:
                            bad.append(f"{path.relative_to(root)}: {ch.get_name()}(): {n}")
                    walk(ch)
            walk(top)
        self.assertEqual(bad, [])


class TestSetupProbeMaintenance(unittest.TestCase):
    """유지보수 모드 ESXi 는 마법사 끝(가져오기)에서 InvalidState 로만 실패했다 → ESXi 단계에서 알려 줌 (12/27 1.3.0 OVA 새 배포)"""

    def test_maintenance_parse_and_probe(self):
        from labkit import esxi, setup
        e = esxi.Esxi.__new__(esxi.Esxi)
        with mock.patch.object(esxi.Esxi, "run", return_value={"hostSystems": [{"runtime": {"inMaintenanceMode": True}}]}):
            self.assertTrue(e.maintenance())
        with mock.patch.object(esxi.Esxi, "run", return_value={"HostSystems": [{"Runtime": {"InMaintenanceMode": False}}]}):
            self.assertFalse(e.maintenance())
        with mock.patch.object(esxi.Esxi, "run", return_value={}):
            self.assertFalse(e.maintenance())
        with mock.patch.object(esxi.Esxi, "__init__", lambda self, cfg: None), \
                mock.patch.object(esxi.Esxi, "about", return_value="VMware ESXi 8.0.3"), \
                mock.patch.object(esxi.Esxi, "maintenance", return_value=True), \
                mock.patch.object(setup, "Esxi", esxi.Esxi):
            with self.assertRaises(ValueError) as cm:
                setup.probe({"host": "192.0.2.10", "password": "x"})
            self.assertIn("유지보수 모드", str(cm.exception))


class TestUpgradeBadFile(unittest.TestCase):
    def test_broken_bundle_is_input_error(self):
        """망가진 업그레이드 파일이 500 으로 나갔다 (12/27 1.3.0 새 배포 점검) → ValueError(400)"""
        from labkit import system
        for blob in (b"\x1f\x8b not a bundle", b"plain text", b""):
            with self.assertRaises(ValueError):
                system.upgrade_stage(blob, "1.3.0")


class TestWebTerm(unittest.TestCase):
    def test_ws_frames_roundtrip(self):
        import io
        import struct
        from labkit import webterm
        for n in (5, 300, 70000):
            data = bytes(range(256)) * (n // 256 + 1)
            data = data[:n]
            mask = b"\x01\x02\x03\x04"
            masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            head = bytes([0x82]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536
                                    else bytes([0x80 | 127]) + struct.pack(">Q", n))
            self.assertEqual(webterm.ws_read(io.BytesIO(head + mask + masked)), (2, data))
            self.assertEqual(webterm.ws_frame(2, data)[-n:], data)
        self.assertEqual(webterm.ws_read(io.BytesIO(b"")), (8, b""))
        self.assertEqual(webterm.accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")   # RFC 6455 예

    def test_telnet_clean_and_banner(self):
        from labkit import webterm
        sent = []

        class Sk:
            def sendall(self, b):
                sent.append(b)
        out = webterm.telnet_clean(bytes([255, 253, 24, 65, 255, 251, 1, 66, 255, 255, 67]), Sk())
        self.assertEqual(out, b"AB\xffC")
        self.assertEqual(sent, [bytes([255, 252, 24]), bytes([255, 253, 1])])
        carry, sent[:] = bytearray(), []                  # 두 번 읽기에 걸쳐 잘린 IAC
        self.assertEqual(webterm.telnet_clean(bytes([65, 255]), Sk(), carry), b"A")
        self.assertEqual(webterm.telnet_clean(bytes([251, 3, 66]), Sk(), carry), b"B")
        self.assertEqual(webterm.telnet_clean(bytes([255, 250, 24]), Sk(), carry), b"")
        self.assertEqual(webterm.telnet_clean(bytes([1, 255, 240, 67]), Sk(), carry), b"C")
        self.assertEqual(sent, [bytes([255, 253, 3])])
        b = webterm.banner({"label": "dc1 · leaf-1", "how": "ssh", "user": "admin", "host": "192.0.2.1", "fabric": "dc1"}).decode()
        self.assertIn("드리프트", b)
        self.assertNotIn("드리프트", webterm.banner({"label": "노드 t1", "how": "ssh", "user": "ubuntu", "host": "192.0.2.9"}).decode())

    def test_access_and_names(self):
        from labkit import rbac, webterm
        self.assertFalse(rbac.allowed("viewer", "POST", "/api/fabric/dc1/terminal"))
        self.assertTrue(rbac.allowed("operator", "POST", "/api/fabric/dc1/terminal"))
        self.assertFalse(rbac.allowed("operator", "POST", "/api/fabric/dc1/terminal", {"dc2"}))   # 맡지 않은 패브릭
        self.assertFalse(rbac.allowed("operator", "GET", "/api/system/terminals"))
        for bad in ("../x", "a b", "", "x;reboot"):
            with self.assertRaises(ValueError):
                webterm.resolve(None, "node", "", bad)
        with self.assertRaises(ValueError):
            webterm.transcript("../../etc/passwd")


class TestImageImportSafety(unittest.TestCase):
    """12/29 새 배포 시험: 가져오는 중 꺼지면 반쪽 이미지가 남고, 다시 적용하면 그대로 써서 노드가 깨졌다"""

    def esx(self, files, nodes_=()):
        from labkit.esxi import Esxi
        e = Esxi.__new__(Esxi)
        e.cfg = mock.Mock(folder="labkit-x", datastore="ds1", govc_env={})
        e.govc, e.dry = "govc", False
        e._image_files = lambda name: list(files)
        e.nodes = lambda everyone=False: list(nodes_)
        e.calls = []
        e.stale = None

        def run(*a, **k):
            e.calls.append(a)
            if a[0] == "vm.info":
                return {"virtualMachines": [{"config": {"files": {"vmPathName": e.stale}}}]} if e.stale else {}
        e.run = run
        return e

    def test_state(self):
        n = "node-2404-v2"
        self.assertEqual(self.esx([]).image_state(n), "missing")
        self.assertEqual(self.esx([f"{n}.vmdk", f"{n}-flat.vmdk", f"{n}.ok"]).image_state(n), "ok")
        self.assertEqual(self.esx([f"{n}.vmdk", f"{n}-flat.vmdk"]).image_state(n), "partial")      # 표시 없음
        self.assertEqual(self.esx([f"{n}-flat.vmdk", f"{n}.vmx"]).image_state(n), "partial")        # 설명 파일만 지워진 채
        self.assertFalse(self.esx([f"{n}.vmdk"]).image_exists(n))

    def test_clear_descriptor_first_and_refuses_with_nodes(self):
        n = "node-2404-v2"
        e = self.esx([f"{n}-flat.vmdk", f"{n}.vmx", f"{n}.vmdk"])
        e.stale = f"[ds1] labkit-x/images/{n}.vmx"           # 끊긴 import.vmdk 가 남긴 임시 VM 등록
        e.image_clear(n)
        rm = [c for c in e.calls if c[0] == "datastore.rm"]
        self.assertEqual([c[0] for c in e.calls[:2]], ["vm.info", "vm.unregister"])
        self.assertEqual(rm[0][-1], f"labkit-x/images/{n}.vmdk")
        self.assertTrue(all("-t=false" in c for c in rm))
        locked = self.esx([f"{n}.vmdk"])
        locked.stale = f"[ds1] labkit-x/images/{n}.vmx"
        from labkit.esxi import EsxiError as _EE
        base = locked.run

        def run2(*a, **k):
            if a[0] == "vm.unregister":
                raise _EE("govc vm.unregister: ServerFaultCode: The attempted operation cannot be performed in the current state (Powered off).")
            return base(*a, **k)
        locked.run = run2
        with self.assertRaises(_EE) as cm:
            locked.image_clear(n)
        self.assertIn("작업을 취소", str(cm.exception))
        other = self.esx([f"{n}.vmdk"])
        other.stale = f"[ds1] someone/{n}/{n}.vmx"           # 같은 이름의 남의 VM 은 건드리지 않음
        other.image_clear(n)
        self.assertNotIn("vm.unregister", [c[0] for c in other.calls])
        busy = self.esx([f"{n}.vmdk"], [{"vm": "lk-a", "labkit": {"image": n, "owner": "labkit-x"}}])
        from labkit.esxi import EsxiError
        with self.assertRaises(EsxiError):
            busy.image_clear(n)
        self.assertEqual(busy.calls, [])

    def test_friendly(self):
        from labkit.esxi import friendly
        soap = ('govc about: { "Fault": { "Code": "ServerFaultCode", "String": "Cannot complete login due to an '
                'incorrect user name or password.", "Detail": {} } }')
        self.assertIn("계정 또는 암호", friendly(soap, "192.0.2.10"))
        self.assertIn("닿지 않습니다", friendly('Post "https://192.0.2.99/sdk": dial tcp 192.0.2.99:443: connect: no route to host'))
        self.assertEqual(friendly('x { "String": "Some fault" }'), "ESXi 오류: Some fault")
        self.assertLessEqual(len(friendly("z" * 1000)), 310)

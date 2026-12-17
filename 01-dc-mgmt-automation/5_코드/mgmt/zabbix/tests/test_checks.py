"""mfo_checks.py · js/*.js 시험 (12/02) — 장비 없이: 계획 계산, 트리거가 있는 키만 쓰는지,
JS 를 node 로 돌려 실제 장비 출력(12/02 수집 형식)을 제대로 읽는지. node 가 없으면 JS 시험은 건너뜀
"""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ZBX = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, ZBX)
import mfo_checks as M   # noqa: E402

CHK = M.load(os.path.join(ZBX, "checks.yml"))
NODE = shutil.which("node")

# node 에서 Zabbix 의 value·HttpRequest·btoa 흉내 — 응답은 명령 글자로 고름
RUNNER = r"""
const fs = require('fs');
const a = process.argv.slice(-3), [src, value, answers] = [fs.readFileSync(a[0], 'utf8'), a[1], JSON.parse(a[2])];
function HttpRequest() { this.st = 200; }
HttpRequest.prototype.addHeader = function () {};
HttpRequest.prototype.getStatus = function () { return this.st; };
HttpRequest.prototype.post = function (url, body) {
  const b = JSON.parse(body), cmd = b.ins_api ? b.ins_api.input : b.params.cmds[b.params.cmds.length - 1];
  for (const k of Object.keys(answers)) if (cmd.indexOf(k) === 0) {
    const a = answers[k];
    if (a === 401) { this.st = 401; return '<html>401</html>'; }
    if (b.ins_api) return JSON.stringify({ins_api: {outputs: {output: a === null ? {code: '400', msg: 'x'} : {code: '200', body: a === '' ? {} : a}}}});
    return JSON.stringify(a === null ? {error: {message: 'x', data: [{}, {output: ''}]}} : {result: [{}, typeof a === 'string' ? {output: a} : a]});
  }
  return JSON.stringify(b.ins_api ? {ins_api: {outputs: {output: {code: '400', msg: 'no'}}}} : {error: {message: 'no', data: [{}, {output: ''}]}});
};
const btoa = s => Buffer.from(s).toString('base64');
console.log(new Function('value', 'HttpRequest', 'btoa', src)(value, HttpRequest, btoa));
"""


def run_js(name, params, answers):
    out = subprocess.run([NODE, "-e", RUNNER, "--", os.path.join(ZBX, "js", name), json.dumps(params), json.dumps(answers)],
                         capture_output=True, text=True, timeout=30)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout)


P = {"ip": "x", "user": "mfo", "password": "CHANGE_ME"}
REQ = ";;".join(f"{k}=>{v}" for k, v in CHK["baseline_required"].items())


class Plan(unittest.TestCase):
    def test_plan(self):
        p = M.plan(CHK)
        self.assertEqual(len(p["templates"]), 2)
        self.assertEqual(len(p["paths"]), 0)                     # 12/02 호스트 경로 감시 뺌
        self.assertIn("  사이트 간 연결 (Multi-Site)", p["services"])

    def test_triggers_use_existing_keys(self):
        """트리거 식의 키가 모두 템플릿 항목 키에 있음 (오타면 Zabbix 가 거부)"""
        keys = {k for k, *_ in M.OVERLAY_ITEMS + M.COMPLIANCE_ITEMS}
        for desc, expr, *_ in M.template_triggers("T"):
            for k in re.findall(r"/T/([^,)]+)", expr):
                self.assertIn(k, keys, desc)

    def test_automation_excluded(self):
        """'변경:' 트리거는 MFO 자동화(mfo 계정·사이트 컨트롤러 SSH) 변경을 뺌 — Zabbix 식 문자열은 \\\\ → \\ 로 풀림"""
        r = re.compile(M.AUTOMATION_RE.replace("\\\\", "\\"))
        self.assertTrue(r.search("Dec 2 09:35:27 mfo@nginx: 저장 (copy running-config startup-config)"))
        self.assertTrue(r.search("Dec 2 08:37:40 admin@10.255.1.10@pts/3: ntp server 10.255.1.1 use-vrf management"))
        self.assertTrue(r.search("Dec 1 13:30:22 mfo@command-api: 설정 세션 커밋"))
        self.assertFalse(r.search("Dec 2 01:36:40 admin@console0: ip prefix-list EVPN-SITE-B seq 10 permit 10.3.2.0/24"))
        self.assertFalse(r.search("Dec 2 08:52:12 admin@10.255.0.10@ssh.24747: interface Ethernet1/1"))   # 중앙에서 사람이 SSH

    def test_change_trigger_ignores_empty_previous(self):
        """12/04 A-SSP-2 오경보: 장비 API 가 한 번 빈 값을 주고 같은 값이 돌아오면 '변경' 으로 잡던 것 — 직전 값이 비면 안 침"""
        expr = next(t[1] for t in M.template_triggers("T") if t[0].startswith("변경:"))
        self.assertIn("#2))>0", expr)
        self.assertIn("change(", expr)

    def test_mail_names(self):
        """메일 조건 글자가 트리거 이름에 실제로 들어 있음"""
        names = [t[0] for t in M.template_triggers("T")]
        for word in ("부팅 실패 위험",):
            self.assertTrue(any(word in n for n in names), word)


@unittest.skipUnless(NODE, "node 없음")
class Js(unittest.TestCase):
    def test_nxos_overlay_bgw(self):
        d = run_js("nxos_overlay.js", P, {
            "show bgp l2vpn evpn summary": {"TABLE_vrf": {"ROW_vrf": {"TABLE_af": {"ROW_af": {"TABLE_saf": {"ROW_saf": {"TABLE_neighbor": {"ROW_neighbor": [
                {"neighborid": "172.16.1.25", "state": "Established"}, {"neighborid": "172.16.2.61", "state": "Idle"}]}}}}}}}},
            "show nve peers": {"TABLE_nve_peers": {"ROW_nve_peers": [{"peer-ip": "172.17.1.42", "peer-state": "Up"},
                                                                   {"peer-ip": "172.17.1.41", "peer-state": "Up"}]}},
            "show nve vni": {"TABLE_nve_vni": {"ROW_nve_vni": {"vni": 50301, "vni-state": "Up"}}},   # 한 줄이면 객체
            "show nve multisite dci-links": {"TABLE_multisite_dci_link": {"ROW_multisite_dci_link": [
                {"if-name": "Ethernet1/3", "if-state": "Up"}, {"if-name": "Ethernet1/4", "if-state": "Down"}]}},
            "show nve multisite fabric-links": {},
        })
        self.assertEqual((d["evpn_cfg"], d["evpn_up"], d["evpn_down"]), (2, 1, "172.16.2.61(Idle)"))
        self.assertEqual((d["nve_peers"], d["nve_list"]), (2, "172.17.1.41, 172.17.1.42"))
        self.assertEqual((d["vni_total"], d["vni_down"]), (1, 0))
        self.assertEqual((d["ms_dci_total"], d["ms_dci_down"], d["ms_fab_total"]), (2, 1, 0))

    def test_nxos_overlay_no_nve(self):
        """1세대 스파인: nve 명령 오류 → -1 (트리거 안 걸림)"""
        d = run_js("nxos_overlay.js", P, {"show bgp l2vpn evpn summary": None, "show nve peers": None})
        self.assertEqual((d["api_ok"], d["nve_peers"], d["ms_dci_down"]), (1, -1, -1))

    def test_nxos_underlay(self):
        """12/02 언더레이: A-SSP-1 실제 출력 형식 — OSPF FULL 2 + 하나 INIT, PIM 이웃 2 / PIM 없는 장비는 -1"""
        d = run_js("nxos_overlay.js", P, {
            "show ip ospf neighbors": {"TABLE_ctx": {"ROW_ctx": {"ptag": "UNDERLAY", "cname": "default", "TABLE_nbr": {"ROW_nbr": [
                {"rid": "172.16.1.21", "state": "FULL", "intf": "Eth1/1"}, {"rid": "172.16.1.23", "state": "FULL", "intf": "Eth1/3"},
                {"rid": "172.16.1.25", "state": "INIT", "intf": "Eth1/5"}]}}}},
            "show ip pim neighbor": {"TABLE_vrf": {"ROW_vrf": {"out-context": "default", "TABLE_neighbor": {"ROW_neighbor": [
                {"nbr-addr": "172.18.1.1", "if-name": "Ethernet1/1"}, {"nbr-addr": "172.18.1.5", "if-name": "Ethernet1/3"}]}}}},
        })
        self.assertEqual((d["ospf_seen"], d["ospf_full"], d["ospf_down"], d["pim_nbr"]), (3, 2, "172.16.1.25(INIT Eth1/5)", 2))
        d = run_js("nxos_overlay.js", P, {"show ip ospf neighbors": {"TABLE_ctx": {"ROW_ctx": {"TABLE_nbr": {"ROW_nbr":
                   {"rid": "172.16.2.41", "state": "FULL"}}}}}, "show ip pim neighbor": None})   # 한 줄이면 객체, PIM 없음
        self.assertEqual((d["ospf_full"], d["pim_nbr"]), (1, -1))

    def test_auth_fail(self):
        d = run_js("nxos_overlay.js", P, {"show bgp": 401})
        self.assertEqual(d["api_ok"], 0)

    def test_nxos_compliance(self):
        """12/02 B-BGW-1 상황: boot 변수 없음, 관리 설정 빠짐, 저장 안 한 줄, 콘솔 변경 기록"""
        acc = ("1971:Wed Dec  2 01:36:40 2026:update:console0:admin:configure terminal ; ip prefix-list EVPN-SITE-B seq 10 permit 10.3.2.0/24 (SUCCESS)\n"
               "1972:Wed Dec  2 01:36:40 2026:update:console0:admin:configure terminal ; ip prefix-list EVPN-SITE-B seq 10 permit 10.3.2.0/24 (REDIRECT)\n"
               "1973:Wed Dec  2 01:37:21 2026:update:console0:admin:copy running-config startup-config (SUCCESS)\n"
               "1974:Wed Dec  2 09:11:53 2026:update:nginx:mfo:dir bootflash:/ | include x (SUCCESS)\n")
        d = run_js("nxos_compliance.js", dict(P, required=REQ), {
            "show boot": "Current Boot Variables:\nsup-1\nNXOS variable not set\n\nBoot Variables on next reload:\nsup-1\nNXOS variable not set\n",
            "show running-config diff": "*******************\n*** Startup-config\n--- Running-config\n***************\n*** 1,3 ****\n--- 1,4 ----\n+ ip access-list DBG\n! interface Ethernet1/1\n",
            "show running-config | include": "username admin password 5 x role network-admin\nlogging server 10.255.2.10 6 use-vrf management\n",
            "show accounting log": acc,
        })
        self.assertEqual(d["boot_ok"], 0)
        self.assertIn("boot 변수 없음", d["boot_detail"])
        self.assertEqual(d["unsaved"], 2)
        self.assertEqual(d["missing_list"], "username mfo, username zabbix, SNMP 커뮤니티, 중앙 로그 서버, NTP")
        self.assertEqual(d["last_change"], "Dec 2 01:37:21 admin@console0: 저장 (copy running-config startup-config)")
        self.assertEqual(d["recent"].splitlines()[0], "Dec 2 01:36:40 admin@console0: ip prefix-list EVPN-SITE-B seq 10 permit 10.3.2.0/24")
        self.assertNotIn("dir", d["recent"])                # 실행 명령(dir·ping)은 변경이 아님

    def test_nxos_boot_ok(self):
        d = run_js("nxos_compliance.js", dict(P, required=""), {
            "show boot": "Boot Variables on next reload:\nsup-1\nNXOS variable = bootflash:/nxos64-cs.10.2.4.M.bin\n",
            "dir bootflash:": " 2032344064    Jun 27 01:33:20 2025  nxos64-cs.10.2.4.M.bin\n",
            "show running-config diff": "", "show running-config | include": "", "show accounting log": ""})
        self.assertEqual((d["boot_ok"], d["boot_detail"], d["unsaved"], d["missing"]), (1, "bootflash:/nxos64-cs.10.2.4.M.bin", 0, 0))

    def test_eos_compliance(self):
        d = run_js("eos_compliance.js", dict(P, required=REQ), {
            "show boot-config": {"softwareImage": "flash:/vEOS-lab.swi"},
            "dir flash:": "Directory of flash:/\n -rw- 1 Dec 1 vEOS-lab.swi\n",
            "show running-config diffs": "--- flash:/startup-config\n+++ system:/running-config\n@@ -1 +1,2 @@\n+ntp server 1.1.1.1\n",
            "show running-config | include": "username mfo privilege 15\nusername zabbix role network-operator\nlogging vrf MGMT host 10.255.0.10\n"
                                             "snmp-server community CHANGE_ME_SNMP ro ACL-SNMP\nntp server vrf MGMT 10.255.2.1\n",
            "show logging": "Dec  1 14:44:22 B-LF-1 ConfigAgent: %SYS-5-CONFIG_I: Configured from console by admin on con0 (0.0.0.0)\n"
                            "Dec  1 13:30:22 B-BL-1 ConfigAgent: %SYS-5-CONFIG_SESSION_COMMIT_SUCCESS: User mfo committed configuration session ansible_1 successfully on command-api (10.255.2.10)\n",
        })
        self.assertEqual((d["boot_ok"], d["unsaved"], d["missing"]), (1, 1, 0))   # Arista 로그 서버 형식도 통과
        self.assertEqual(d["last_change"], "Dec 1 13:30:22 mfo@command-api: 설정 세션 커밋")

    def test_eos_overlay(self):
        d = run_js("eos_overlay.js", P, {
            "show bgp evpn summary": {"vrfs": {"default": {"peers": {"172.16.2.21": {"peerState": "Established"},
                                                                       "172.16.2.22": {"peerState": "Active"}}}}},
            "show vxlan vtep": {"interfaces": {"Vxlan1": {"vteps": ["172.17.2.52", "172.17.2.51"]}}},
            "show interfaces Vxlan1": {"interfaces": {"Vxlan1": {"lineProtocolStatus": "up"}}},
            "show vxlan vni": {"vxlanIntfs": {"Vxlan1": {"vniBindings": {"10310": {}}, "vniBindingsToVrf": {"50301": {}}}}},
        })
        self.assertEqual((d["evpn_cfg"], d["evpn_up"], d["nve_peers"], d["vni_total"], d["vni_down"], d["ms_dci_down"]),
                         (2, 1, 2, 2, 0, -1))
        self.assertEqual((d["ospf_seen"], d["pim_nbr"]), (-1, -1))                 # 명령 답이 없으면 해당 없음
        d = run_js("eos_overlay.js", P, {"show ip ospf neighbor": {"vrfs": {"default": {"instList": {"1": {"ospfNeighborEntries": [
            {"routerId": "172.16.2.21", "adjacencyState": "full", "interfaceName": "Ethernet1"},
            {"routerId": "172.16.2.22", "adjacencyState": "init", "interfaceName": "Ethernet2"}]}}}}}})   # B-LF-1 실제 형식
        self.assertEqual((d["ospf_seen"], d["ospf_full"], d["ospf_down"]), (2, 1, "172.16.2.22(init Ethernet2)"))

    def test_path_ping(self):
        nx = run_js("path_ping.js", dict(P, platform="nxos", vrf="V", target="10.3.2.11", source="10.3.1.1"), {
            "ping": "3 packets transmitted, 3 packets received, 0.00% packet loss\nround-trip min/avg/max = 1.1/2.5/3.9 ms\n"})
        self.assertEqual(nx, {"loss": 0, "rtt": 2.5})
        eo = run_js("path_ping.js", dict(P, platform="eos", vrf="V", target="10.3.2.11"), {
            "ping": "3 packets transmitted, 2 received, 33% packet loss, time 13ms\nrtt min/avg/max/mdev = 48.154/52.096/56.038/3.942 ms\n"})
        self.assertEqual(eo, {"loss": 33, "rtt": 52.096})
        un = run_js("path_ping.js", dict(P, platform="eos", vrf="V", target="10.3.1.11"), {"ping": "connect: Network is unreachable\n"})
        self.assertEqual(un, {"loss": 100, "rtt": -1})

    def test_dci_preprocessing(self):
        """IOS-XE 차이에서 자체 서명 인증서 줄은 빼고 셈 (12/02 DCI-R1 실제 출력 형식)"""
        raw = ("\n!Contextual Config Diffs:\ncrypto pki certificate chain TP-self-signed-1\n +certificate self-signed 01\n"
               "  +30820330 30820218 A0030201\n  +\tquit\ninterface GigabitEthernet1\n +ip access-group DBG-VXLAN in\n"
               "+ip access-list extended DBG-VXLAN\n +permit ip any any\ncrypto pki certificate chain TP-self-signed-1\n"
               " -certificate self-signed 01 nvram:IOS-Self-Sig#1.cer\n")
        def count(acls, text):
            js = M.DCI_PP.replace("MODE", "n.length").replace("ACCEPT", json.dumps(acls))
            out = subprocess.run([NODE, "-e", "const f=new Function('value', process.argv.slice(-2)[0]); console.log(f(process.argv.slice(-1)[0]))", "--", js, text],
                                 capture_output=True, text=True)
            return out.stdout.strip()
        self.assertEqual(count([], raw), "3")
        # 팀이 두기로 한 ACL(accepted_acls)은 본문·access-group 모두 안 셈, 다른 미저장 줄은 그대로 셈 (12/02)
        self.assertEqual(count(["DBG-VXLAN"], raw), "0")
        self.assertEqual(count(["DBG-VXLAN"], raw + "router bgp 65100\n +neighbor 1.1.1.1 remote-as 1\n"), "1")
        self.assertEqual(count(["OTHER"], raw), "3")


if __name__ == "__main__":
    unittest.main()

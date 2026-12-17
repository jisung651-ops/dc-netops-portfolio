// Arista 오버레이 상태 (eAPI) — Zabbix Script 항목, 1분마다 (12/02). 출력 키는 nxos_overlay.js 와 같음
// Arista 는 VTEP 목록에 상태가 없음 → 보이는 VTEP 수 = 피어 수. Vxlan1 이 내려가면 VNI 전부 down 으로 셈
// Multi-Site 는 Nexus BGW 만 → -1
var p = JSON.parse(value);

function ea(cmd) {
    var r = new HttpRequest();
    r.addHeader('Content-Type: application/json');
    r.addHeader('Authorization: Basic ' + btoa(p.user + ':' + p.password));
    var body = r.post('https://' + p.ip + '/command-api', JSON.stringify({jsonrpc: '2.0', method: 'runCmds', id: 1,
        params: {version: 1, format: 'json', cmds: ['enable', cmd]}}));
    if (r.getStatus() == 401) throw 'AUTH';
    var o = JSON.parse(body);
    return o.result ? o.result[1] : null;
}

var out = {api_ok: 1, evpn_cfg: -1, evpn_up: -1, evpn_down: '', nve_peers: -1, nve_list: '',
           vni_total: -1, vni_down: -1, vni_down_list: '', ms_dci_total: -1, ms_dci_down: -1, ms_fab_total: -1, ms_fab_down: -1,
           ospf_seen: -1, ospf_full: -1, ospf_down: '', pim_nbr: -1};   // 12/02 언더레이 OSPF (Site B Arista 는 PIM 안 씀 → -1)
try {
    var e = ea('show bgp evpn summary');
    if (e && e.vrfs) {
        var bad = [];
        out.evpn_cfg = 0;
        out.evpn_up = 0;
        for (var vrf in e.vrfs) {
            var peers = e.vrfs[vrf].peers || {};
            for (var ip in peers) {
                out.evpn_cfg++;
                if (peers[ip].peerState == 'Established') out.evpn_up++;
                else bad.push(ip + '(' + peers[ip].peerState + ')');
            }
        }
        out.evpn_down = bad.join(', ');
    }
    var t = ea('show vxlan vtep');
    if (t) {
        var list = [];
        var ifs = t.interfaces || {};
        for (var k in ifs) list = list.concat(ifs[k].vteps || []);
        list.sort();
        out.nve_peers = list.length;
        out.nve_list = list.join(', ');
    }
    var i1 = ea('show interfaces Vxlan1'), up = true;
    if (i1 && i1.interfaces && i1.interfaces.Vxlan1) up = i1.interfaces.Vxlan1.lineProtocolStatus == 'up';
    var v = ea('show vxlan vni');
    if (v && v.vxlanIntfs && v.vxlanIntfs.Vxlan1) {
        var b = v.vxlanIntfs.Vxlan1, names = [];
        for (var a in (b.vniBindings || {})) names.push(a);
        for (a in (b.vniBindingsToVrf || {})) names.push(a);
        out.vni_total = names.length;
        out.vni_down = up ? 0 : names.length;
        out.vni_down_list = up ? '' : 'Vxlan1 down: ' + names.join(', ');
    }
    var of = ea('show ip ospf neighbor');
    if (of && of.vrfs) {
        var nf = [];
        out.ospf_seen = 0;
        out.ospf_full = 0;
        for (var vr in of.vrfs) {
            var inst = of.vrfs[vr].instList || {};
            for (var n in inst) {
                var ent = inst[n].ospfNeighborEntries || [];
                for (var j = 0; j < ent.length; j++) {
                    out.ospf_seen++;
                    if (String(ent[j].adjacencyState).toLowerCase() == 'full') out.ospf_full++;
                    else nf.push(ent[j].routerId + '(' + ent[j].adjacencyState + ' ' + (ent[j].interfaceName || '') + ')');
                }
            }
        }
        out.ospf_down = nf.join(', ');
    }
} catch (x) {
    if (x !== 'AUTH') throw x;
    out.api_ok = 0;
}
return JSON.stringify(out);

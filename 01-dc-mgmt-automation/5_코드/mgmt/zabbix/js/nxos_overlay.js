// Nexus 오버레이 상태 (NX-API) — Zabbix Script 항목, 1분마다, 사이트 프록시가 실행 (12/02)
// 입력 value = {"ip","user","password"}  출력 = JSON 한 줄 → 종속 항목이 JSONPath 로 나눠 가짐
// 명령마다 따로 보냄: NX-API 묶음은 앞 명령이 실패하면 뒤를 안 돌림 (예: 1세대 스파인은 nve 기능 없음)
// 값 -1 = 그 장비에 해당 없음 (트리거는 0 이상일 때만 봄)
var p = JSON.parse(value);

function nx(cmd, ascii) {
    // NX-API 조회 전용(ins_api cli_show) — JSON-RPC 는 부를 때마다 "Configured from vty" syslog 를 남김 (12/02 시험: 20번에 26건 vs 0건)
    var r = new HttpRequest();
    r.addHeader('Content-Type: application/json');
    r.addHeader('Authorization: Basic ' + btoa(p.user + ':' + p.password));
    var body = r.post('https://' + p.ip + '/ins', JSON.stringify({ins_api: {version: '1.0', type: ascii ? 'cli_show_ascii' : 'cli_show',
        chunk: '0', sid: '1', input: cmd, output_format: 'json'}}));
    if (r.getStatus() == 401) throw 'AUTH';
    var o = JSON.parse(body), out = o.ins_api && o.ins_api.outputs && o.ins_api.outputs.output;
    if (out instanceof Array) out = out[0];
    if (!out || out.code != '200') return null;
    if (ascii) return typeof out.body == 'string' ? out.body : '';     // 출력이 없으면 {} 로 옴
    return (out.body && typeof out.body == 'object') ? out.body : {};
}

// NX-API 표(TABLE_x/ROW_x)는 한 줄이면 객체, 여러 줄이면 배열 → key 를 가진 객체를 모두 모음
function find(x, key, acc) {
    acc = acc || [];
    if (x && typeof x == 'object') {
        if (x instanceof Array) {
            for (var i = 0; i < x.length; i++) find(x[i], key, acc);
        } else {
            if (x.hasOwnProperty(key)) acc.push(x);
            for (var k in x) if (x.hasOwnProperty(k) && typeof x[k] == 'object') find(x[k], key, acc);
        }
    }
    return acc;
}

var out = {api_ok: 1, evpn_cfg: -1, evpn_up: -1, evpn_down: '', nve_peers: -1, nve_list: '',
           vni_total: -1, vni_down: -1, vni_down_list: '', ms_dci_total: -1, ms_dci_down: -1, ms_fab_total: -1, ms_fab_down: -1,
           ospf_seen: -1, ospf_full: -1, ospf_down: '', pim_nbr: -1};   // 12/02 언더레이 OSPF·PIM (PIM 은 1세대 F&L 만 → 없으면 -1)
try {
    var e = nx('show bgp l2vpn evpn summary');
    if (e) {
        var nb = find(e, 'neighborid'), bad = [];
        out.evpn_cfg = nb.length;
        out.evpn_up = 0;
        for (var i = 0; i < nb.length; i++) {
            if (nb[i].state == 'Established') out.evpn_up++;
            else bad.push(nb[i].neighborid + '(' + nb[i].state + ')');
        }
        out.evpn_down = bad.join(', ');
    }
    var v = nx('show nve peers');
    if (v) {
        var pe = find(v, 'peer-ip'), up = [];
        for (i = 0; i < pe.length; i++) if (pe[i]['peer-state'] == 'Up') up.push(pe[i]['peer-ip']);
        up.sort();
        out.nve_peers = up.length;
        out.nve_list = up.join(', ');
    }
    var n = nx('show nve vni');
    if (n) {
        var vn = find(n, 'vni'), dn = [];
        for (i = 0; i < vn.length; i++) if (vn[i]['vni-state'] != 'Up') dn.push(vn[i].vni + '(' + vn[i]['vni-state'] + ')');
        out.vni_total = vn.length;
        out.vni_down = dn.length;
        out.vni_down_list = dn.join(', ');
    }
    // Multi-Site 링크 — BGW 만 값이 있음 (리프·스파인은 빈 표 = 0 또는 명령 오류 = -1)
    var links = [['ms_dci', 'show nve multisite dci-links'], ['ms_fab', 'show nve multisite fabric-links']];
    for (i = 0; i < links.length; i++) {
        var m = nx(links[i][1]);
        if (!m) continue;
        var l = find(m, 'if-state'), d = 0;
        for (var j = 0; j < l.length; j++) if (l[j]['if-state'] != 'Up') d++;
        out[links[i][0] + '_total'] = l.length;
        out[links[i][0] + '_down'] = d;
    }
    // 언더레이 (12/02): OSPF 이웃 — FULL 수·FULL 아닌 이웃, PIM 이웃 수 (feature pim 없으면 명령 오류 → -1)
    var of = nx('show ip ospf neighbors');
    if (of) {
        var nbr = find(of, 'rid'), nf = [];
        out.ospf_seen = nbr.length;
        out.ospf_full = 0;
        for (i = 0; i < nbr.length; i++) {
            if (String(nbr[i].state).toUpperCase() == 'FULL') out.ospf_full++;
            else nf.push(nbr[i].rid + '(' + nbr[i].state + ' ' + (nbr[i].intf || '') + ')');
        }
        out.ospf_down = nf.join(', ');
    }
    var pm = nx('show ip pim neighbor');
    if (pm) out.pim_nbr = find(pm, 'nbr-addr').length;
} catch (x) {
    if (x !== 'AUTH') throw x;
    out.api_ok = 0;
}
return JSON.stringify(out);

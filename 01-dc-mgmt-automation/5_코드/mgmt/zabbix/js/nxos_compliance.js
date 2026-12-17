// Nexus 구성 준수 점검 (NX-API) — Zabbix Script 항목, 5분마다 (12/02)
// 12/02 밤 실제 장애에서 나옴: ① boot 변수 빠진 채 재부팅 → 부트로더 ② 콘솔 재구성 때 관리 설정 통째로 빠짐
//                              ③ 누가 언제 무엇을 바꿨는지 몰라 장비마다 로그를 뒤짐
// 입력 value = {"ip","user","password","required"}  required = "이름=>정규식" 들을 ";;" 로 이음 (관리 기본 설정에 꼭 있어야 하는 줄)
// 출력: boot_ok(1/0)·boot_detail / unsaved(줄 수)·unsaved_detail / missing(개수)·missing_list / last_change·recent
// show running-config diff 는 저장본(startup)과 다른 줄만 보여 줌 (context diff: "+ ", "- ", "! " 로 시작)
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

// dup_mac: Nexus 9000v(10.2·10.3-lite)는 중복 MAC 감지 설정이 running-config all 에도 없어 -1(확인 안 함) (12/02)
var out = {dup_mac: -1, api_ok: 1, boot_ok: 1, boot_detail: '', unsaved: 0, unsaved_detail: '',
           missing: 0, missing_list: '', last_change: '', recent: ''};
try {
    // ① 다음 재부팅 때 쓸 이미지 — 변수가 있고, 그 파일이 bootflash 에 있어야 함
    var boot = nx('show boot', true) || '';
    var next = boot.split('Boot Variables on next reload')[1] || '';
    var m = /NXOS variable = (\S+)/.exec(next);
    if (!m) {
        out.boot_ok = 0;
        out.boot_detail = 'boot 변수 없음 (재부팅하면 loader> 에서 멈춤)';
    } else {
        var file = m[1].replace(/^bootflash:\/*/, '');
        // 지금 돌고 있는 이미지와 같으면 파일은 당연히 있음 → dir 생략 (dir 은 실행 명령이라 accounting 로그에 쌓임)
        var run = /NXOS image file is: bootflash:\/*(\S+)/.exec(nx('show version', true) || '');
        var dir = (run && run[1] == file) ? file : (nx('dir bootflash: | include ' + file, true) || '');
        if (dir.indexOf(file) < 0) {
            out.boot_ok = 0;
            out.boot_detail = '이미지 파일 없음: ' + m[1];
        } else {
            out.boot_detail = m[1];
        }
    }
    // ② 저장 안 한 변경
    var diff = (nx('show running-config diff', true) || '').split('\n'), ch = [];
    for (var i = 0; i < diff.length; i++) {
        if (/^[+\-!] /.test(diff[i]) && !/^(\*\*\*|---) /.test(diff[i])) ch.push(diff[i]);
    }
    out.unsaved = ch.length;
    out.unsaved_detail = ch.slice(0, 15).join('\n');
    // ③ 관리 기본 설정 (MFO 01_mgmt_baseline 이 넣는 줄 중 핵심)
    var run = (nx('show running-config | include username|snmp-server|logging|ntp|feature', true) || '').split('\n');
    var req = (p.required || '').split(';;'), miss = [];
    for (i = 0; i < req.length; i++) {
        var lr = req[i].split('=>');                       // "이름=>정규식"
        if (lr.length < 2) continue;
        var re = new RegExp(lr[1]), hit = false;
        for (var j = 0; j < run.length && !hit; j++) hit = re.test(run[j]);
        if (!hit) miss.push(lr[0]);
    }
    out.missing = miss.length;
    out.missing_list = miss.join(', ');
    // ④ 마지막 설정 변경 — accounting 로그 (누가·어디서·무엇을). 이 점검의 dir 같은 실행 명령도 로그에 쌓이므로
    //    끝에서 N줄이 아니라 로그 전체에서 설정·저장 줄만 거름 (12/02)
    var lines = (nx('show accounting log | include configure.terminal|copy.running-config', true) || '').split('\n'), ev = [];
    var re2 = /^(?:\d+:)?\w{3} (\w{3})\s+(\d+) (\d\d:\d\d:\d\d) \d{4}:(?:type=)?update:(?:id=)?([^:]+):(?:user=)?([^:]+):(?:cmd=)?(.*) \(SUCCESS\)\s*$/;
    for (i = 0; i < lines.length; i++) {
        var a = re2.exec(lines[i]);
        if (!a) continue;
        var cmd;                                       // 설정 명령·저장만
        if (/^configure terminal ; /.test(a[6])) cmd = a[6].replace(/^configure terminal ; /, '');
        else if (/^copy running-config startup-config/.test(a[6])) cmd = '저장 (copy running-config startup-config)';
        else continue;
        ev.push(a[1] + ' ' + a[2] + ' ' + a[3] + ' ' + a[5] + '@' + a[4] + ': ' + cmd);
    }
    out.last_change = ev.length ? ev[ev.length - 1] : '';
    out.recent = ev.slice(-10).join('\n');
} catch (x) {
    if (x !== 'AUTH') throw x;
    out.api_ok = 0;
}
return JSON.stringify(out);

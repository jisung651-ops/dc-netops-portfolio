// Arista 구성 준수 점검 (eAPI) — Zabbix Script 항목, 5분마다 (12/02). 출력 키는 nxos_compliance.js 와 같음
// boot: show boot-config 의 softwareImage 가 flash 에 있어야 함 / 저장 안 한 변경: show running-config diffs (unified diff)
// 마지막 변경: 로그의 CONFIG_I(콘솔·SSH)·CONFIG_SESSION_COMMIT_SUCCESS(eAPI·MFO) 줄
var p = JSON.parse(value);

function ea(cmd, fmt) {
    var r = new HttpRequest();
    r.addHeader('Content-Type: application/json');
    r.addHeader('Authorization: Basic ' + btoa(p.user + ':' + p.password));
    var body = r.post('https://' + p.ip + '/command-api', JSON.stringify({jsonrpc: '2.0', method: 'runCmds', id: 1,
        params: {version: 1, format: fmt || 'text', cmds: ['enable', cmd]}}));
    if (r.getStatus() == 401) throw 'AUTH';
    var o = JSON.parse(body);
    if (!o.result) return null;
    return fmt == 'json' ? o.result[1] : (o.result[1].output || '');
}

var out = {api_ok: 1, boot_ok: 1, boot_detail: '', unsaved: 0, unsaved_detail: '',
           missing: 0, missing_list: '', last_change: '', recent: '', dup_mac: -1};
try {
    var bc = ea('show boot-config', 'json') || {};
    var img = bc.softwareImage || '';
    if (!img) {
        out.boot_ok = 0;
        out.boot_detail = 'boot 이미지 설정 없음';
    } else {
        var file = img.replace(/^flash:\/*/, '');
        if ((ea('dir flash:') || '').indexOf(file) < 0) {
            out.boot_ok = 0;
            out.boot_detail = '이미지 파일 없음: ' + img;
        } else {
            out.boot_detail = img;
        }
    }
    var diff = (ea('show running-config diffs') || '').split('\n'), ch = [];
    for (var i = 0; i < diff.length; i++) {
        if (/^[+\-]/.test(diff[i]) && !/^(\+\+\+|---)/.test(diff[i])) ch.push(diff[i]);
    }
    out.unsaved = ch.length;
    out.unsaved_detail = ch.slice(0, 15).join('\n');
    var run = (ea('show running-config | include username|snmp-server|logging|ntp') || '').split('\n');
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
    // ⑤ EVPN 중복 MAC 감지(host-flap) — 기본값이라 running-config 에 안 보여 'all' 에서 확인 (12/02, 정책 protect 절 참고)
    //    evpn 주소 체계 아래 들여쓴 줄만 (맨 앞 mac address-table notification host-flap 은 다른 기능)
    var hf = ea('show running-config all | include host-flap detection') || '';
    if (/^\s+(no )?host-flap detection/m.test(hf)) out.dup_mac = /^\s+no host-flap detection/m.test(hf) ? 0 : 1;
    var log = (ea('show logging last 7 days | include CONFIG_I|CONFIG_SESSION_COMMIT_SUCCESS') || '').split('\n'), ev = [];
    var re2 = /^(\w{3})\s+(\d+) (\d\d:\d\d:\d\d) \S+ ConfigAgent: %SYS-5-CONFIG_(?:I: Configured from (\S+) by (\S+) on (\S+)|SESSION_COMMIT_SUCCESS: User (\S+) committed configuration session \S+ successfully on (\S+))/;
    for (i = 0; i < log.length; i++) {
        var a = re2.exec(log[i]);
        if (!a) continue;
        ev.push(a[1] + ' ' + a[2] + ' ' + a[3] + ' ' + (a[5] || a[7]) + '@' + (a[6] || a[8]) + ': ' + (a[4] ? '설정 (' + a[4] + ')' : '설정 세션 커밋'));
    }
    out.last_change = ev.length ? ev[ev.length - 1] : '';
    out.recent = ev.slice(-10).join('\n');
} catch (x) {
    if (x !== 'AUTH') throw x;
    out.api_ok = 0;
}
return JSON.stringify(out);

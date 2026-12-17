// 서비스 경로 감시 — 리프의 테넌트 VRF 안에서 상대 호스트로 ping (12/02)
// 왜: 12/02 밤 BGP·Multi-Site 는 모두 Up 인데 사이트 간 ping 만 실패 — 컨트롤 플레인 감시로는 못 잡음
// 입력 value = {"ip","user","password","platform"(nxos|eos),"vrf","target","source"(Nexus 만, 비우면 생략),"count"}
// 출력 {"loss": 0~100, "rtt": 평균 ms (응답 없으면 -1)}
// ICMP 는 왕복이라 한 방향 시험으로 양방향 데이터 경로를 함께 봄
var p = JSON.parse(value);
var n = parseInt(p.count || '3', 10), r = new HttpRequest(), txt = '';
r.addHeader('Authorization: Basic ' + btoa(p.user + ':' + p.password));
if (p.platform == 'eos') {
    r.addHeader('Content-Type: application/json');
    var body = r.post('https://' + p.ip + '/command-api', JSON.stringify({jsonrpc: '2.0', method: 'runCmds', id: 1,
        params: {version: 1, format: 'text', cmds: ['enable', 'ping vrf ' + p.vrf + ' ' + p.target + ' repeat ' + n + ' timeout 1']}}));
    if (r.getStatus() == 401) throw 'API 로그인 실패';
    var o = JSON.parse(body);
    if (o.result) txt = o.result[1].output || '';
    else if (o.error && o.error.data) txt = (o.error.data[1] || {}).output || '';
} else {
    r.addHeader('Content-Type: application/json');                  // 조회 전용 ins_api (JSON-RPC 는 syslog 를 남김)
    var cmd = 'ping ' + p.target + (p.source ? ' source ' + p.source : '') + ' vrf ' + p.vrf + ' count ' + n + ' timeout 1';
    var raw = r.post('https://' + p.ip + '/ins', JSON.stringify({ins_api: {version: '1.0', type: 'cli_show_ascii',
        chunk: '0', sid: '1', input: cmd, output_format: 'json'}}));
    if (r.getStatus() == 401) throw 'API 로그인 실패';
    var b = (JSON.parse(raw).ins_api || {}).outputs || {};
    b = b.output instanceof Array ? b.output[0] : (b.output || {});
    txt = typeof b.body == 'string' ? b.body : '';
}
var loss = /([\d.]+)% packet loss/.exec(txt);
var rtt = /(?:round-trip|rtt) min\/avg\/max(?:\/mdev)? = [\d.]+\/([\d.]+)\//.exec(txt);
// 경로가 아예 없으면 (Network is unreachable 등) 출력에 손실률이 없음 → 100%
return JSON.stringify({loss: loss ? parseFloat(loss[1]) : 100, rtt: rtt ? parseFloat(rtt[1]) : -1});

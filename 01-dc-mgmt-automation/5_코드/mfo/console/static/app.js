// MFO 콘솔 화면
'use strict';
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const S = { ov: null, jobId: null, jobTimer: null, pol: null, newForm: { name: '', description: '', scope: 'AB', external: false, l2ext: false, networks: [{ name: '', gw: '' }] } };
const TITLES = { overview: '개요', tenants: '테넌트', new: '새 테넌트', policy: '정책 편집', deploy: '배포', drift: '점검·가져오기', backups: '백업·원복', history: '작업 기록', ztp: '장비 증설(ZTP)', guide: '사용 설명서' };
const ROLE_ORDER = ['spine', 'bgw', 'vtep', 'leaf', 'border'];
const ROLE_KO = { spine: '스파인', bgw: 'BGW', vtep: 'VTEP', leaf: '리프', border: '보더 리프' };
const STATE_KO = { ok: '일치', missing: '없음', diff: '다름', extra: '정책에 없음' };
const PB_KO = { '00_precheck': '사전 점검', '01_mgmt_baseline': '관리 기본 설정', '02_tenants_deploy': '테넌트 배포', '03_tenants_reclaim': '테넌트 회수', '04_backup': '설정 읽기(백업)' };

// ------------------------------------------------------------ 통신
async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-MFO': '1' }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  if (r.status === 401 && path !== '/api/login') { showLogin(); throw new Error('로그인 필요'); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || r.statusText);
  return d;
}
function toast(msg, err) {
  const t = $('#toast'); t.textContent = msg; t.className = 'toast' + (err ? ' err' : '');
  clearTimeout(t._t); t._t = setTimeout(() => t.classList.add('hidden'), err ? 6000 : 3000);
}
async function act(fn, btn) {
  if (btn) btn.disabled = true;
  try { return await fn(); } catch (e) { toast(e.message, true); } finally { if (btn) btn.disabled = false; }
}
function modal(html) { $('#modalBody').innerHTML = html; $('#modal').classList.remove('hidden'); return $('#modalBody'); }
function closeModal() { $('#modal').classList.add('hidden'); }
function diffHtml(t) {
  if (!t || !t.trim()) return '<div class="empty">차이 없음</div>';
  return '<pre class="diff">' + t.split('\n').map(l => {
    const c = l.startsWith('+++') || l.startsWith('---') || l.startsWith('@@') ? 'h' : l.startsWith('+') ? 'a' : l.startsWith('-') ? 'd' : 'c';
    return `<span class="${c}">${esc(l) || ' '}</span>`;
  }).join('') + '</pre>';
}
function sideHtml(lines, mark, cls) {   // 드리프트 줄 비교 한쪽 (12/01)
  if (!lines || !lines.length) return '<div class="empty">관련 줄 없음</div>';
  return '<pre class="diff">' + lines.map(([m, l]) => `<span class="${m === mark ? cls : 'c'}">${m === mark ? mark + ' ' : '  '}${esc(l)}</span>`).join('') + '</pre>';
}
const ddId = (d, k) => 'dd-' + (d + '-' + k).replace(/[^\w-]/g, '_');
function linesHtml(lines) {
  return '<pre class="diff">' + lines.map(([m, l]) => `<span class="${m === '+' ? 'a' : 'c'}">${m === '+' ? '+ ' : '  '}${esc(l)}</span>`).join('') + '</pre>';
}
const gwText = g => g && typeof g === 'object' ? Object.entries(g).map(([k, v]) => `${k} ${v}`).join(' · ') : (g || '');
const scopeOf = sites => (sites || []).length > 1 ? 'AB' : (sites || [])[0];
// 12/03: Site A 는 1세대(F&L 범용 서비스, 12/03 인트라에서 변경)·2세대(EVPN 퍼블릭) 를 나눔 — 테넌트 overlay 로 구분, 1·2세대는 서로 연결 안 함
const tScope = t => { const s = new Set(); (t.networks || []).forEach(n => n.sites.forEach(x => s.add(x)));
  if (s.size > 1) return 'AB'; const x = [...s][0]; if (x !== 'A') return x || '-';
  return t.overlay === 'flood-learn' ? 'A1' : t.overlay === 'evpn' ? 'A2' : 'A'; };
const SCOPE_KO = { A1: 'A 1세대 로컬', A2: 'A 2세대 로컬', B: 'B 로컬', AB: 'A 2세대–B 연동', A: 'A (1·2세대 모두 — overlay 없음)' };
const SCOPE_HELP = { A1: '1세대 리프만 · L2 전용 · 서비스 하나 = VLAN 하나 (이름도 같음, 예: NTP-SVC · SYSLOG-SVC)', A2: '2세대 리프만 · VRF + 게이트웨이 (퍼블릭)', B: 'Site B 리프만', AB: 'A 2세대 + B · BGW 사이트 간 L3 (1세대 제외)' };
const SCOPES = ['A1', 'A2', 'B', 'AB'];

// ------------------------------------------------------------ 로그인
function showLogin() { $('#app').classList.add('hidden'); $('#login').classList.remove('hidden'); }
$('#loginForm').addEventListener('submit', async e => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    await api('/api/login', { user: f.get('user'), password: f.get('password') });
    $('#loginErr').textContent = ''; e.target.reset(); start();
  } catch (err) { $('#loginErr').textContent = err.message; }
});
$('#logout').onclick = async () => { await api('/api/logout', {}).catch(() => {}); showLogin(); };
$('#modalX').onclick = closeModal;
$('#modal').addEventListener('click', e => { if (e.target.id === 'modal') closeModal(); });

// ------------------------------------------------------------ 머리줄·이동
async function refreshTop() {
  const ov = S.ov = await api('/api/overview');
  $('#who').textContent = ov.user;
  $('#zbxLink').href = ov.zabbix_url; $('#zbxTop').href = ov.zabbix_url;
  $('#polChip').innerHTML = `정책 <b class="mono">${esc(ov.policy.commit)}</b>`;
  $('#siteChip').innerHTML = Object.keys(ov.site_info).map(s => {
    const st = ov.sites[s];
    return `<span title="${esc(st ? (st.ok ? '연결됨 ' + st.checked : st.error) : '확인 중')}"><span class="dot ${st ? (st.ok ? 'ok' : 'bad') : ''}"></span> ${s}</span>`;
  }).join(' ');
  if (ov.active && ov.active.id !== S.jobId) watchJob(ov.active.id);
  return ov;
}
function go() {
  if (typeof conClose === 'function') conClose();
  const p = (location.hash || '#overview').slice(1);
  const page = PAGES[p] ? p : 'overview';
  $$('#nav a').forEach(a => a.classList.toggle('on', a.dataset.p === page));
  $('#title').textContent = TITLES[page];
  $('#view').innerHTML = '<div class="muted">불러오는 중…</div>';
  PAGES[page]().catch(e => { $('#view').innerHTML = `<div class="card"><b>불러오지 못함</b><p class="muted">${esc(e.message)}</p></div>`; });
}
window.addEventListener('hashchange', go);
async function start() {
  try { await refreshTop(); } catch (e) { return; }
  $('#login').classList.add('hidden'); $('#app').classList.remove('hidden');
  go();
  clearInterval(S.topTimer); S.topTimer = setInterval(() => refreshTop().catch(() => {}), 15000);
}

// ------------------------------------------------------------ 변경 사유 (12/02) — 장비 적용 · 정책 변경은 필수
function askReason(what) {
  const r = prompt(`${what}\n변경 사유 (티켓 번호 · 이유 한 줄, 작업 기록과 git 에 남음)`, '');
  if (r === null) return null;
  if (!r.trim()) throw new Error('변경 사유가 비어 있어 진행하지 않음');
  return r.trim();
}
// ------------------------------------------------------------ 작업 시작·진행
async function runJob(body, label) {
  const tenant = ['deploy', 'reclaim', 'restore'].includes(body.action);
  if (!body.check && body.action !== 'read') {
    if (!confirm(`${label} — 실제 장비에 적용합니다.\n대상: ${tenant ? '두 사이트 리프·보더·BGW 중 바뀌는 장비' : '전체'}\n계속할까요?`)) return;
    const reason = askReason(label); if (reason === null) return;
    body = { ...body, reason };
  }
  const r = await api('/api/jobs', body);
  watchJob(r.id); toast(`${label} 지시함`);
}
function watchJob(id) {
  S.jobId = id; clearInterval(S.jobTimer);
  const tick = async () => {
    const { job } = await api('/api/job?id=' + id).catch(() => ({}));
    if (!job) return;
    drawJob(job);
    if (job.state !== 'running') {
      clearInterval(S.jobTimer);
      $('#jobChip').classList.add('hidden');
      refreshTop().catch(() => {});
      const p = (location.hash || '#overview').slice(1);
      if (['overview', 'drift', 'deploy', 'history', 'backups'].includes(p) && !S.keepView) go();
    }
  };
  tick(); S.jobTimer = setInterval(tick, 2000);
}
function stateBadge(st) {
  const m = { running: ['run', '실행 중'], done: ['ok', '끝'], failed: ['bad', '실패'], timeout: ['bad', '시간 초과'], wait: ['', '대기'], skipped: ['', '건너뜀'] }[st] || ['', st];
  return `<span class="badge ${m[0]}">${m[1]}</span>`;
}
// 배포 전 · 후 상태 확인 (12/02) — OSPF FULL · EVPN 세션 · VTEP 수가 줄었는지
function healthRow(h) {
  const tot = (snap, w) => Object.values(snap || {}).reduce((a, v) => a + (typeof v[w] === 'number' ? v[w] : 0), 0);
  const nums = h.pre ? ['ospf', 'evpn', 'nve'].map(w => `${({ ospf: 'OSPF FULL', evpn: 'EVPN 세션', nve: 'VTEP' })[w]} ${tot(h.pre, w)}${h.post ? '→' + tot(h.post, w) : ''}`).join(' · ') : '';
  const st = { pre: '<span class="badge run">배포 전 상태 재는 중</span>', post: '<span class="badge run">배포 뒤 상태 재는 중</span>',
    ok: '<span class="badge ok">배포 전 · 후 상태 이상 없음</span>', drop: `<span class="badge bad">배포 뒤 줄어듦 ${h.drops.length}건</span>`,
    error: `<span class="badge warn">상태 확인 못 함</span>` }[h.state] || '';
  return `<div class="row small">${st}<span class="muted">${nums}</span></div>${h.state === 'drop' ? `<div class="msgs"><span class="e">${esc(h.summary)} — 원복 여부 판단 (백업 · 원복 화면)</span></div>` : ''}${h.error ? `<div class="msgs"><span class="w">${esc(h.error)}</span></div>` : ''}`;
}
function drawJob(job) {
  (job.steps || []).forEach((s, i) => s._i = i);
  const d = $('#drawer'); d.classList.remove('hidden');
  const chip = $('#jobChip');
  if (job.state === 'running') { chip.classList.remove('hidden'); chip.innerHTML = `<span class="dot run"></span>${esc(job.title)}`; chip.onclick = () => d.classList.remove('hidden'); }
  d.innerHTML = `<div class="dhd"><b>${esc(job.title)}</b>${stateBadge(job.state)}<span class="sp"></span><span class="muted small">${esc(job.operator)} · ${esc(job.started.slice(11))}</span><button class="link" id="drawerX">닫기</button></div>
  <div class="dbd">${job.steps.map((st, i) => `
    <div class="step"><div class="sh">${i + 1}. ${esc(PB_KO[st.playbook] || st.playbook)} ${st.check ? '<span class="badge">미리보기</span>' : '<span class="badge warn">적용</span>'} ${stateBadge(st.state)}<span class="sp"></span><span class="muted small">${st.elapsed ? st.elapsed + '초' : ''} · 정책 <span class="mono">${esc(st.commit)}</span></span></div>
    ${st.state === 'running' ? '<div class="lanebar"><i></i></div>' : ''}
    ${Object.entries(st.site || {}).map(([s, v]) => siteRes(s, v, st)).join('')}
    </div>`).join('')}
    ${job.health ? healthRow(job.health) : ''}
    ${job.state !== 'running' && job.drift !== undefined ? `<div class="row small">점검 결과: ${job.drift ? `<span class="badge bad">정책과 다른 곳 ${job.drift}건</span>` : '<span class="badge ok">정책과 일치</span>'}<a href="#drift" class="link">점검 화면</a></div>` : ''}
    ${job.error ? `<div class="msgs"><span class="e">${esc(job.error)}</span></div>` : ''}
  </div>`;
  $('#drawerX').onclick = () => d.classList.add('hidden');
  clearTimeout(S.drawerFold);
  if (job.state === 'done') S.drawerFold = setTimeout(() => d.classList.add('hidden'), 8000);   // 끝나면 8초 뒤 접음 (실패는 그대로, 다시 보기는 작업 기록)
  $$('[data-cmds]', d).forEach(b => b.onclick = () => {
    const [s, dev] = b.dataset.cmds.split('|');
    const st = job.steps[+b.dataset.step];
    const cmds = ((st.site[s] || {}).commands || {})[dev] || [];
    modal(`<h2>${esc(dev)} — ${st.check ? '보낼' : '보낸'} 명령 (${cmds.length}줄)</h2>${cmds.length ? `<pre>${esc(cmds.join('\n'))}</pre>` : '<div class="empty">보낼 명령 없음 (이미 정책과 같음)</div>'}`);
  });
  $$('[data-log]', d).forEach(b => b.onclick = () => showLog(...b.dataset.log.split('|')));
}
function siteRes(s, v, st) {
  const res = v.result || {};
  const idx = st._i;
  const devs = Object.entries(res).sort().map(([dev, r]) => {
    const bad = r.failed || r.unreachable;
    const cls = bad ? 'bad' : r.changed ? 'warn' : 'ok';
    const txt = bad ? '실패' : r.changed ? (st.check ? '바뀔 예정' : '변경함') : '변경 없음';
    const n = ((v.commands || {})[dev] || []).length;
    return `<button class="badge ${cls}" style="border:0;cursor:pointer" data-step="${idx}" data-cmds="${s}|${dev}" title="명령 보기">${esc(dev)} · ${txt}${n ? ' · ' + n + '줄' : ''}</button>`;
  }).join('');
  return `<div style="margin-top:6px"><div class="row small"><span class="badge ${s}">사이트 ${s}</span>${stateBadge(v.state)}<span class="mono muted">${esc(v.id || '')}</span>${v.id ? `<button class="link small" data-log="${s}|${esc(v.id)}">로그</button>` : ''}</div>
    ${v.error ? `<div class="msgs"><span class="e">${esc(v.error)}</span></div>` : ''}
    ${devs ? `<div class="devres">${devs}</div>` : ''}
    ${v.state === 'running' && v.tail ? `<div class="tail">${esc(v.tail.split('\n').slice(-8).join('\n'))}</div>` : ''}
    ${v.backup ? `<div class="muted small">백업: ${esc(v.backup)}</div>` : ''}</div>`;
}
async function showLog(site, id) {
  const m = modal(`<h2>사이트 ${esc(site)} 작업 ${esc(id)} 로그</h2><div class="muted">불러오는 중…</div>`);
  const r = await api(`/api/sitelog?site=${site}&id=${encodeURIComponent(id)}`).catch(e => ({ log: e.message }));
  m.innerHTML = `<h2>사이트 ${esc(site)} 작업 ${esc(id)} 로그</h2><pre style="max-height:70vh">${esc(r.log)}</pre>`;
}

// ------------------------------------------------------------ 개요
// ------------------------------------------------------------ 장비 SSH 터미널 (12/04)
// 구성 그림의 장비 박스를 누르면 중앙이 관리망으로 장비에 SSH 접속한 화면을 연다 (서버 /ws/ssh, 로그인 계정 이름으로 기록)
function openSsh(name, ip) {
  if (typeof Terminal === 'undefined') return toast('터미널 부품을 못 불러옴');
  closeSsh();
  const w = document.createElement('div');
  w.id = 'termWin'; w.className = 'termwin';
  w.innerHTML = `<div class="termbar"><b>${esc(name)}</b><span class="muted small mono">${esc(ip || '')} · SSH ${/^MGMT-SRV/.test(name) ? 'ubuntu' : 'admin'}</span><span class="sp"></span><span class="muted small" id="termSt">연결 중…</span><button class="btn sm" id="termX">닫기</button></div><div class="termbox" id="termBox"></div>`;
  document.body.appendChild(w);
  const term = new Terminal({ cursorBlink: true, fontSize: 13, fontFamily: 'Menlo, Consolas, monospace', theme: { background: '#0d1117' }, scrollback: 5000 });
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit); term.open($('#termBox')); fit.fit(); term.focus();
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/ssh?dev=${encodeURIComponent(name)}&cols=${term.cols}&rows=${term.rows}`);
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => { $('#termSt').textContent = '접속됨'; };
  ws.onmessage = e => term.write(typeof e.data === 'string' ? e.data : new Uint8Array(e.data));
  ws.onclose = () => { const st = $('#termSt'); if (st) st.textContent = '연결 종료'; term.write('\r\n\x1b[33m[연결 종료 — 닫기를 누르세요]\x1b[0m\r\n'); };
  term.onData(d => { if (ws.readyState === 1) ws.send('i' + d); });
  const resize = () => { fit.fit(); if (ws.readyState === 1) ws.send(`r${term.cols},${term.rows}`); };
  const ro = new ResizeObserver(resize); ro.observe($('#termBox'));
  S.term = { ws, term, ro, w };
  $('#termX').onclick = closeSsh;
}
function closeSsh() {
  const t = S.term; if (!t) return;
  t.ro.disconnect(); t.ws.close(); t.term.dispose(); t.w.parentNode.removeChild(t.w); S.term = null;
}
function bindSsh(root) {
  $$('.topo g.ssh', root).forEach(g => {
    const d = (S.ov.devices || []).find(x => x.name === g.dataset.dev);
    g.onclick = ev => ev.shiftKey ? conOpen(g.dataset.dev) : openSsh(g.dataset.dev, g.dataset.ip || (d && d.mgmt_ip));
  });
}
// ------------------------------------------------------------ 콘솔 서버 모의 (12/04)
// 개요 우측 패널. 관리망이 끊긴 장비에도 들어가는 별도 경로(OOB)를 PNET 콘솔 포트로 모의. 포트·주소는 서버만 알고 화면에는 이름·표시 번호만
async function bindConsole(root) {
  const pane = $('#conPane', root); if (!pane) return;
  conClose();
  pane.innerHTML = `<div class="conbar"><b>콘솔 서버</b><span class="muted small">(OOB)</span><select id="conSel" class="sm"></select><button class="btn sm primary" id="conGo">접속</button><button class="btn sm" id="conOff" disabled>끊기</button><span class="sp"></span><span class="muted small" id="conSt">장비를 고르세요</span></div><div class="conbox" id="conBox"><div class="conhint muted small">관리망(SSH)과 별개의 콘솔 경로입니다.<br>관리 IP 가 막힌 장비·부팅 중인 장비도 여기서 들어갑니다.</div></div>`;
  try {
    const r = await api('/api/console/list');
    S.conList = r.devices || [];
    $('#conSel').innerHTML = S.conList.map(d => `<option value="${esc(d.name)}">${esc(d.name)} · port ${esc(d.label)}</option>`).join('');
  } catch (e) { $('#conSt').textContent = '목록 실패'; }
  $('#conGo').onclick = () => conOpen($('#conSel').value);
  $('#conOff').onclick = conClose;
}
function conClose() {
  const c = S.con; if (!c) return;
  c.ro.disconnect(); try { c.ws.close(); } catch (e) {} c.term.dispose(); S.con = null;
  const b = $('#conBox'); if (b) b.innerHTML = '<div class="conhint muted small">끊김. 장비를 골라 다시 접속하세요.</div>';
  const o = $('#conOff'); if (o) o.disabled = true;
  const st = $('#conSt'); if (st) st.textContent = '끊김';
}
function conOpen(name) {
  if (typeof Terminal === 'undefined') return toast('터미널 부품을 못 불러옴');
  if (!$('#conBox')) return;
  if (!(S.conList || []).some(d => d.name === name)) return toast(name + ' 은(는) 콘솔 서버에 연결돼 있지 않음');
  conClose();
  const sel = $('#conSel'); if (sel) sel.value = name;
  const ent = S.conList.find(d => d.name === name);
  $('#conBox').innerHTML = '';
  const term = new Terminal({ cursorBlink: true, fontSize: 12, fontFamily: 'Menlo, Consolas, monospace', theme: { background: '#0d1117' }, scrollback: 5000 });
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit); term.open($('#conBox')); fit.fit(); term.focus();
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/console?dev=${encodeURIComponent(name)}`);
  ws.binaryType = 'arraybuffer';
  $('#conSt').textContent = `${name} · port ${ent.label} 연결 중…`;
  $('#conOff').disabled = false;
  ws.onopen = () => { $('#conSt').textContent = `${name} · port ${ent.label} 접속됨`; };
  ws.onmessage = e => term.write(typeof e.data === 'string' ? e.data : new Uint8Array(e.data));
  ws.onclose = () => { const st = $('#conSt'); if (st) st.textContent = '연결 종료'; term.write('\r\n\x1b[33m[연결 종료]\x1b[0m\r\n'); };
  term.onData(d => { if (ws.readyState === 1) ws.send('i' + d); });
  const ro = new ResizeObserver(() => fit.fit()); ro.observe($('#conBox'));
  S.con = { ws, term, ro };
}
function topoSvg(ov) {
  const W = 1000, sites = Object.keys(ov.site_info);
  const devBy = s => ov.devices.filter(d => d.site === s).sort((a, b) => ROLE_ORDER.indexOf(a.role) - ROLE_ORDER.indexOf(b.role) || a.name.localeCompare(b.name));
  const cols = 3, cw = 128, ch = 30, gap = 8, gh = 20;
  // 12/02 Site A = 2세대 EVPN(퍼블릭 DC) + 1세대 F&L(범용 서비스) 공존 → 세대별 묶음으로 그림
  const groupsOf = s => {
    const fl = ov.site_info[s].overlay === 'flood-learn', all = devBy(s);
    const gen2 = all.filter(d => (d.overlay || ov.site_info[s].overlay) === 'evpn'), gen1 = all.filter(d => !gen2.includes(d));
    if (!fl || !gen2.length) return [{ label: '', devs: all }];
    return [{ label: '2세대 EVPN · 퍼블릭 DC (Site B 와 Multi-Site)', devs: gen2 }, { label: '1세대 F&L · 범용 서비스 NTP · Syslog (사이트 간 통신 없음)', devs: gen1 }];
  };
  const hOf = s => groupsOf(s).reduce((a, gr) => a + (gr.label ? gh : 0) + Math.ceil(gr.devs.length / cols) * (ch + gap), 0);
  const H = 250 + Math.max(...sites.map(hOf)) + 30;
  const cx = W / 2;
  let g = `<svg class="topo" viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">`;
  g += `<rect class="zone" x="${cx - 190}" y="10" width="380" height="92" rx="14"/><text class="sub" x="${cx - 180}" y="28">NOC 존 (본사 운영센터)</text>`;
  g += `<g class="ssh" data-dev="MGMT-SRV-CENTRAL" data-ip="${esc(ov.central)}"><title>MGMT-SRV-CENTRAL ${esc(ov.central)} · 클릭하면 SSH 터미널 (ubuntu)</title><rect class="box ctr" x="${cx - 150}" y="36" width="300" height="56" rx="10"/><text x="${cx}" y="58" text-anchor="middle" font-weight="700">중앙 MGMT-SRV-CENTRAL</text><text class="sub" x="${cx}" y="78" text-anchor="middle">${esc(ov.central)} · MFO 콘솔 · 정책 원본 · 백업 git</text></g>`;
  sites.forEach((s, i) => {
    const sx = W * (i + 0.5) / sites.length;
    const st = ov.sites[s] || {}, info = ov.site_info[s];
    const fl = info.overlay === 'flood-learn';
    g += `<path class="lnk ${st.ok ? '' : 'bad'}" d="M${cx} 92 C ${cx} 130, ${sx} 120, ${sx} 160"/>`;
    g += `<text class="sub" x="${sx + (i ? 16 : -16)}" y="136" text-anchor="${i ? 'start' : 'end'}">HTTPS 8443 ${st.ok ? '연결' : '끊김'}</text>`;
    const zw = cols * (cw + gap) + 24, zx = sx - zw / 2;
    g += `<rect class="zone" x="${zx}" y="150" width="${zw}" height="${H - 160}" rx="14"/>`;
    g += `<g class="ssh" data-dev="MGMT-SRV-${s}" data-ip="${esc(info.ip || '')}"><title>MGMT-SRV-${s} ${esc(info.ip || '')} · 클릭하면 SSH 터미널 (ubuntu)</title><rect class="box" x="${sx - 140}" y="160" width="280" height="54" rx="10" style="stroke:var(--site${s})"/><text x="${sx}" y="182" text-anchor="middle" font-weight="700">사이트 ${s} 컨트롤러</text><text class="sub" x="${sx}" y="200" text-anchor="middle">${esc(info.ip || '')} · AS ${info.asn} · ${fl ? '1세대 F&L + 2세대 EVPN' : 'BGP EVPN'}</text></g>`;
    let gy = 232;
    groupsOf(s).forEach(gr => {
    if (gr.label) { g += `<text class="sub" x="${zx + 14}" y="${gy + 13}">${esc(gr.label)}</text>`; gy += gh; }
    gr.devs.forEach((d, k) => {
      const x = zx + 12 + (k % cols) * (cw + gap), y = gy + Math.floor(k / cols) * (ch + gap);
      const dr = ov.drift ? ov.drift.devices[d.name] : undefined;
      const cls = dr === undefined || dr === null ? 'unk' : dr ? 'bad' : 'ok';      // 12/01 F&L 사이트도 점검 대상
      const tip = `${d.name} (${ROLE_KO[d.role]}, ${d.platform === 'eos' ? 'Arista' : 'Nexus'}) ${d.mgmt_ip}` + (dr === undefined || dr === null ? ' — 점검 대상 아님·점검 전' : dr ? ` — 정책과 다른 곳 ${dr}건` : ' — 정책과 일치');
      g += `<g class="ssh" data-dev="${esc(d.name)}"><title>${esc(tip)} · 클릭하면 SSH 터미널</title><rect class="dev ${cls}" x="${x}" y="${y}" width="${cw}" height="${ch}" rx="7"/><text x="${x + 8}" y="${y + 19}" font-size="12" font-weight="600">${esc(d.name)}</text><text class="sub" x="${x + cw - 8}" y="${y + 19}" text-anchor="end" font-size="11">${d.platform === 'eos' ? 'EOS' : 'NX'}${dr ? ' ⚠' + dr : ''}</text></g>`;
    });
    gy += Math.ceil(gr.devs.length / cols) * (ch + gap);
    });
  });
  return g + '</svg>';
}
async function pageOverview() {
  const ov = await refreshTop();
  const dr = ov.drift;
  const sitesOk = Object.keys(ov.site_info).filter(s => (ov.sites[s] || {}).ok).length;
  $('#view').innerHTML = `
  <div class="stats">
    <div class="card stat"><div class="k">정책 버전 (중앙 원본)</div><div class="v mono">${esc(ov.policy.commit)}</div><div class="s">${esc(ov.policy.date || '')} · ${esc(ov.policy.author || '')}</div></div>
    <div class="card stat"><div class="k">테넌트 / 네트워크</div><div class="v">${ov.tenants} / ${ov.networks}</div><div class="s"><a class="link" href="#tenants">테넌트 보기</a></div></div>
    <div class="card stat"><div class="k">사이트 컨트롤러</div><div class="v">${sitesOk} / ${Object.keys(ov.site_info).length}</div><div class="s">${Object.keys(ov.site_info).map(s => `<span class="dot ${(ov.sites[s] || {}).ok ? 'ok' : 'bad'}"></span> ${s}`).join(' &nbsp; ')}</div></div>
    <div class="card stat"><div class="k">점검 (정책 ↔ 장비)</div><div class="v" style="color:var(--${dr ? (dr.total ? 'bad' : 'ok') : 'muted'})">${dr ? (dr.total ? dr.total + '건 다름' : '일치') : '점검 전'}</div><div class="s">${dr ? esc(dr.time.slice(5, 16)) + ' · Zabbix ' + esc((dr.zabbix || '-').split(' (')[0]) : '<a class="link" href="#drift">점검하기</a>'}</div></div>
  </div>
  <div class="card"><div class="row"><h2>관리 구성</h2><span class="sp"></span><span class="legend" style="margin:0"><span><span class="cell ok"></span>일치</span><span><span class="cell missing"></span>다름</span><span><span class="cell"></span>점검 전</span><span><span class="cell off"></span>제외</span></span></div><p class="muted small" style="margin:0 0 6px">장비·서버 박스를 누르면 SSH 터미널이 열립니다 (중앙 서버가 관리망으로 접속, 계정 자동 로그인: 장비 admin · 서버 ubuntu). 관리망이 끊긴 장비는 <b>Shift + 클릭</b> 또는 오른쪽 콘솔 서버로 들어갑니다.</p>
    <div class="split"><div class="split-l">${topoSvg(ov)}</div><div class="split-r" id="conPane"></div></div></div>
  <div class="grid2">
    <div class="card"><div class="row"><h2>서버별 주요 파일</h2><span class="sp"></span><span class="muted small">서버 박스를 눌러 들어가서 확인</span></div>
      <table class="paths">
        <tr><th colspan="2"><span class="badge ctr">중앙</span> MGMT-SRV-CENTRAL</th></tr>
        <tr><td class="mono">/opt/mfo/policy/tenants.yml</td><td>정책 파일 (콘솔이 고치는 작업 사본)</td></tr>
        <tr><td class="mono">/srv/mfo/mfo.git</td><td>정책 원본 저장소 — 사이트가 여기서 받아 감</td></tr>
        <tr><td class="mono">/srv/mfo/backups.git</td><td>장비 설정 백업 (브랜치 site-A · site-B)</td></tr>
        <tr><td class="mono">/opt/mfo/logs/central_jobs.tsv</td><td>중앙 작업 기록</td></tr>
        <tr><td class="mono">/etc/mfo/console_users.json</td><td>콘솔 로그인 계정</td></tr>
        <tr><td class="mono">/etc/zabbix/zabbix_server.conf</td><td>Zabbix 서버 설정</td></tr>
        <tr><th colspan="2"><span class="badge A">A</span><span class="badge B">B</span> MGMT-SRV-A · MGMT-SRV-B (사이트 컨트롤러)</th></tr>
        <tr><td class="mono">/opt/mfo/policy/tenants.yml</td><td>정책 사본 (중앙 원본에서 받음)</td></tr>
        <tr><td class="mono">/opt/mfo-backups</td><td>이 사이트 장비의 설정 백업</td></tr>
        <tr><td class="mono">/opt/mfo/logs/change_log.tsv</td><td>사이트 변경 기록 (누가 · 언제 · 무엇)</td></tr>
        <tr><td class="mono">/opt/mfo/logs/jobs/</td><td>작업별 실행 로그</td></tr>
        <tr><td class="mono">/etc/zabbix/zabbix_proxy.conf</td><td>Zabbix 프록시 설정</td></tr>
        <tr><td class="mono">/etc/dnsmasq.d/mfo-ztp.conf</td><td>ZTP(새 장비 자동 설정) 설정 — MGMT-SRV-B 에만 있음</td></tr>
      </table>
    </div>
    <div class="card"><div class="row"><h2>최근 작업</h2><span class="sp"></span><a class="link" href="#history">전체</a></div>${histTable(ov.recent, true)}</div>
  </div>`;
  bindSsh($('#view'));
  bindConsole($('#view'));
  bindHist($('#view'));
}
function histTable(rows, short) {
  if (!rows.length) return '<div class="empty">기록 없음</div>';
  return `<div class="scroll" style="max-height:${short ? 280 : 600}px"><table><tr><th>시각</th><th>실행자</th><th>작업</th><th>구분</th><th>사이트</th><th>결과</th>${short ? '' : '<th>정책</th><th>바뀐 장비</th><th>변경 사유</th><th>작업 ID</th>'}</tr>
  ${rows.map(r => `<tr class="click" data-log="${esc(r.site)}|${esc(r.id)}"><td class="mono small">${esc(r.time.slice(5, 16))}</td><td>${esc(r.operator)}</td><td>${esc(PB_KO[r.playbook] || r.playbook)}</td><td>${r.mode === '적용' ? '<span class="badge warn">적용</span>' : '<span class="badge">미리보기</span>'}</td><td><span class="badge ${esc(r.site)}">${esc(r.site)}</span></td><td>${stateBadge(r.state)}</td>${short ? '' : `<td class="mono">${esc(r.commit)}</td><td class="small">${esc(r.changed)}</td><td class="small">${esc(r.reason && r.reason !== '-' ? r.reason : '')}</td><td class="mono small">${esc(r.id)}</td>`}</tr>`).join('')}</table></div>`;
}
function bindHist(el) { $$('tr[data-log]', el).forEach(tr => tr.onclick = () => { const [s, id] = tr.dataset.log.split('|'); if (id && id !== '-') showLog(s, id); }); }

// ------------------------------------------------------------ 테넌트
async function pageTenants() {
  const d = S.pol = await api('/api/policy');
  const pol = d.policy;
  if (!pol) { $('#view').innerHTML = `<div class="card"><b>정책 파일 오류</b>${msgs(d.errors, [])}</div>`; return; }
  const lanes = [...SCOPES, ...(pol.tenants.some(t => tScope(t) === 'A') ? ['A'] : [])].map(sc => {
    const ts = pol.tenants.filter(t => tScope(t) === sc);
    const nx = d.next[sc] || d.next.A2;
    const LANE = { A1: '1세대 리프 · L2 만 (VLAN 1xx · 멀티캐스트) — L3 VNI · VRF · 게이트웨이 없음',
                   A2: '2세대 리프 · L3 VNI 501xx · VLAN 1xx · 게이트웨이 10.1.x',
                   B: 'B 리프 · L3 VNI 502xx · VLAN 2xx · 게이트웨이 10.2.x',
                   AB: 'A 2세대 + B · BGW · L3 VNI 503xx · VLAN 3xx',
                   A: '1·2세대 모두 — overlay 를 적어 나눌 것' };
    return `<div class="lane"><div class="lh"><b><span class="badge ${sc}">${SCOPE_KO[sc]}</span></b><span class="muted">${LANE[sc]}</span></div>
    <div class="chips">${ts.map(t => `<span class="nchip ${sc}" title="${esc(t.description)}"><b>${esc(t.name)}</b> ${t.l3vni || 'L2'} · ${t.networks.map(n => 'VLAN ' + n.vlan).join(', ')}</span>`).join('')}
    <span class="nchip next" title="새 테넌트 양식이 자동으로 고를 번호">다음 ${nx.l3vni || 'L2'} · VLAN ${nx.networks[0] ? nx.networks[0].vlan : '-'}</span></div></div>`;
  }).join('');
  const cards = pol.tenants.map(t => {
    const sc = tScope(t);
    return `<div class="tcard ${sc}"><div class="row"><span class="name">${esc(t.name)}</span><span class="badge ${sc}">${SCOPE_KO[sc] || sc}</span><span class="sp"></span><button class="btn sm ghost" data-reclaim="${esc(t.name)}">회수</button></div>
      <div class="muted small">${esc(t.description || '')}</div>
      <div class="kv"><b>L3 VNI</b><span class="mono">${t.l3vni ? `${t.l3vni} (VLAN ${t.l3vni_vlan})` : '없음 (L2 전용)'}</span><b>RT</b><span class="mono">${t.l3vni ? `${pol.defaults.rt_asn}:${t.l3vni}` : '-'}</span></div>
      <div class="flags">${t.overlay ? `<span class="badge">${t.overlay === 'flood-learn' ? '1세대 F&L (범용)' : 'EVPN (퍼블릭 DC)'}</span>` : ''}${t.l3_multisite ? '<span class="badge AB">사이트 간 L3 (BGW)</span>' : ''}${t.external ? '<span class="badge warn">외부 연결 (보더 리프)</span>' : ''}</div>
      ${(t.networks || []).map(n => `<div class="net"><b>${esc(n.name)}</b><span class="mono">VLAN ${n.vlan} · VNI ${n.vni}</span><span class="mono ${n.gw ? '' : 'muted'}">${esc(gwText(n.gw) || 'gw 비어 있음')}</span>${n.sites.map(s => `<span class="badge ${s}">${s}</span>`).join('')}${n.bgw_l2 ? '<span class="badge warn" title="BGW 에도 L2 VNI 를 둠 (사이트 간 복제 없음). 9000v BGW 는 패브릭 쪽으로 PIP 출발지로 보내서, 리프가 BGW PIP 를 피어로 알려면 BGW 에 L2 VNI 가 하나는 있어야 함 (12/02)">BGW L2</span>' : ''}</div>`).join('')}
    </div>`;
  }).join('');
  $('#view').innerHTML = `
  <div class="card"><div class="row"><h2>번호 지도</h2><span class="sp"></span><span class="muted small">A 1세대 · 2세대는 VLAN 1xx 번호를 나눠 써서 서로 겹치지 않음 · 규칙: L2 VNI = 10000 + VLAN · L3 VNI VLAN = 3000 + 끝 세 자리 · RT = ${pol.defaults.rt_asn}:VNI · Anycast MAC ${esc(pol.defaults.anycast_gw_mac)}</span></div><div class="lanes">${lanes}</div></div>
  <div class="card"><div class="row"><h2>테넌트 ${pol.tenants.length}개</h2><span class="sp"></span><a class="btn primary sm" href="#new">새 테넌트</a></div><div class="tgrid">${cards}</div></div>
  <div class="card"><div class="row"><h2>장비 배치표</h2><span class="sp"></span><span class="muted small">배치 규칙: EVPN 리프(Site B·A 2세대) = VRF+네트워크+Anycast 게이트웨이, A 1세대 리프 = 네트워크(L2)만, 보더 리프 = 외부 연결 테넌트 VRF, BGW = 사이트 간 연동 VRF + L2 확장 네트워크·<b>BGW L2</b> 표시 네트워크의 L2 VNI (사이트 간 복제는 L2 확장만). 테넌트는 같은 세대 장비에만 (1세대 = 범용 서비스, 2세대·B = 퍼블릭)</span></div>
    ${matrix(d.placement, (row, dev) => { const v = row.cells[dev.name]; if (!dev.active) return `<div class="cell off" title="F&L 사이트 — 제외"></div>`; return v ? `<div class="cell on" title="${esc(dev.name)}: ${row.kind === 'vrf' ? 'VRF' : v === 'gw' ? '네트워크 + 게이트웨이' : '네트워크(L2)'}">${row.kind === 'vrf' ? '●' : v === 'gw' ? '◆' : '○'}</div>` : '<div class="cell"></div>'; })}
    <div class="legend"><span><span class="cell on">●</span>VRF</span><span><span class="cell on">◆</span>네트워크 + 게이트웨이</span><span><span class="cell on">○</span>네트워크(L2만)</span></div></div>`;
  $$('[data-reclaim]').forEach(b => b.onclick = () => reclaimDialog(b.dataset.reclaim));
}
function matrix(pl, cellFn) {
  const devs = [...pl.devices].sort((a, b) => a.site.localeCompare(b.site) || ROLE_ORDER.indexOf(a.role) - ROLE_ORDER.indexOf(b.role) || a.name.localeCompare(b.name));
  const sites = [...new Set(devs.map(d => d.site))];
  return `<div style="overflow:auto"><table class="mx"><tr><th></th>${sites.map(s => `<th class="site" colspan="${devs.filter(d => d.site === s).length}"><span class="badge ${s}">사이트 ${s}</span></th>`).join('')}</tr>
  <tr><th></th>${devs.map(d => `<th class="dev ${d.active === false ? 'off' : ''}" title="${esc(ROLE_KO[d.role] || d.role)}">${esc(d.name)}</th>`).join('')}</tr>
  ${pl.rows.map(r => `<tr><td class="lab ${r.kind}">${r.extra ? '<span class="badge extra">장비에만</span> ' : ''}${esc(r.label)}</td>${devs.map(d => `<td>${cellFn(r, d)}</td>`).join('')}</tr>`).join('')}</table></div>`;
}
function msgs(e, w, okText, info) {
  return `<div class="msgs">${(e || []).map(x => `<span class="e"><b>오류</b> ${esc(x)}</span>`).join('')}${(w || []).map(x => `<span class="w"><b>주의</b> ${esc(x)}</span>`).join('')}${(info || []).map(x => `<span class="i"><b>정보</b> ${esc(x)}</span>`).join('')}${!(e || []).length && okText ? `<span class="o">${okText}</span>` : ''}</div>`;
}

// ------------------------------------------------------------ 회수
async function reclaimDialog(name) {
  const m = modal(`<h2>테넌트 ${esc(name)} 회수</h2><div class="muted">계산 중…</div>`);
  const p = await api('/api/reclaim/plan', { name }).catch(e => ({ errors: [e.message] }));
  const touched = (p.devices || []).filter(d => d.lines.length);
  m.innerHTML = `<h2>테넌트 ${esc(name)} 회수</h2>
  <div class="steps"><div class="on" id="rs1"><b class="n">1</b>지울 설정 확인</div><div id="rs2"><b class="n">2</b>정책에서 빼기 (커밋)</div><div id="rs3"><b class="n">3</b>장비 미리보기</div><div id="rs4"><b class="n">4</b>회수 적용</div></div>
  ${msgs(p.errors, [])}
  <h3>정책 변경</h3>${diffHtml(p.diff)}
  <h3>장비별 지울 설정 (${touched.length}대)</h3>
  <div class="dgrid">${touched.map(d => `<div class="dcard"><div class="dh"><b>${esc(d.device)}</b><span class="badge ${d.site}">${d.site}</span><span class="muted small">${esc(ROLE_KO[d.role])}</span></div><pre>${esc(d.config)}</pre></div>`).join('') || '<div class="empty">지울 장비 없음</div>'}</div>
  <div class="row end" style="margin-top:14px"><span class="muted small" id="rsInfo"></span><button class="btn" id="rsCommit" ${p.errors && p.errors.length ? 'disabled' : ''}>정책에서 빼기 (커밋)</button><button class="btn" id="rsCheck" disabled>장비에서 미리보기</button><button class="btn danger" id="rsApply" disabled>회수 적용</button></div>`;
  let old = null;
  $('#rsCommit').onclick = e => act(async () => {
    const reason = askReason(`테넌트 ${name} 회수 (정책에서 빼기)`); if (reason === null) return;
    const r = await api('/api/reclaim', { name, reason });
    old = r.old_commit;
    $('#rsInfo').textContent = `정책 ${r.old_commit} → ${r.commit}`;
    $('#rs1').className = 'done'; $('#rs2').className = 'done'; $('#rs3').className = 'on';
    e.target.disabled = true; $('#rsCheck').disabled = false; $('#rsApply').disabled = false;
    refreshTop();
  }, e.target);
  $('#rsCheck').onclick = e => act(async () => { await runJob({ action: 'reclaim', check: true, old_commit: old }, `${name} 회수 미리보기`); $('#rs3').className = 'done'; $('#rs4').className = 'on'; }, e.target);
  $('#rsApply').onclick = e => act(async () => { await runJob({ action: 'reclaim', check: false, old_commit: old }, `${name} 회수`); closeModal(); }, e.target);
}

// ------------------------------------------------------------ 새 테넌트 (입력 양식)
async function pageNew() {
  const f = S.newForm;
  $('#view').innerHTML = `
  <div class="steps card" style="padding:6px 16px"><div class="on"><b class="n">1</b>입력</div><div><b class="n">2</b>정책에 추가 (커밋)</div><div><b class="n">3</b>배포 미리보기</div><div><b class="n">4</b>배포 적용</div></div>
  <div class="grid-35">
    <div class="card form">
      <h2>새 테넌트 입력</h2>
      <label><span id="fNameLbl">${f.scope === 'A1' ? '서비스 이름 = VLAN 이름 (예: SYSLOG-SVC)' : '테넌트 이름 (대문자·숫자·하이픈)'}</span><input id="fName" value="${esc(f.name)}" placeholder="${f.scope === 'A1' ? 'SYSLOG-SVC' : 'TN-DEMO'}"></label>
      <label>설명<input id="fDesc" value="${esc(f.description)}" placeholder="MFO 추가 시연"></label>
      <label>범위<div class="seg" id="fScope">${SCOPES.map(s => `<button type="button" data-s="${s}" class="${f.scope === s ? 'on' : ''}" title="${SCOPE_HELP[s]}">${SCOPE_KO[s]}</button>`).join('')}</div><span class="muted small" id="fScopeHelp">${SCOPE_HELP[f.scope] || ''}</span></label>
      <div class="row" style="gap:20px"><label class="inline"><input type="checkbox" id="fExt" ${f.external && f.scope !== 'A1' ? 'checked' : ''} ${f.scope === 'A1' ? 'disabled' : ''}> 외부 연결 (보더 리프에 VRF 넣기)</label>
      <label class="inline" id="fL2Wrap" ${f.scope === 'AB' ? '' : 'hidden'} title="양 사이트 같은 서브넷 · 게이트웨이 하나. 끄면 L3 연동 (사이트별 서브넷)"><input type="checkbox" id="fL2" ${f.l2ext ? 'checked' : ''}> L2 확장 (끄면 L3 연동)</label></div>
      <label>L3 VNI (비우면 자동)<input id="fL3" value="${esc(f.l3vni || '')}" placeholder="${f.scope === 'A1' ? 'A 1세대는 L2 전용 — 없음' : '자동'}" inputmode="numeric" ${f.scope === 'A1' ? 'disabled' : ''}></label>
      <div><div class="row"><b class="small">네트워크</b><span class="sp"></span><button class="btn sm" id="fAddNet" type="button" ${f.scope === 'A1' ? 'hidden' : ''}>네트워크 추가</button></div>
        <div id="fNets" style="display:grid;gap:6px;margin-top:6px"></div>
        <p class="muted small">빈 칸은 자동: VLAN 은 범위에 맞는 다음 번호, VNI = 10000 + VLAN, 게이트웨이는 번호 규칙 (A 2세대–B 연동은 사이트별 서브넷 10.3.&lt;VLAN 끝 두 자리 + 사이트&gt;.1 — L2 는 사이트 안, 사이트 간은 L3.). Site A 1세대(범용 서비스)와 2세대(퍼블릭)는 서로 연결하지 않습니다. 사이트 간 연동은 A 2세대–B 만. A 1세대 로컬은 L2 전용 (1세대에 게이트웨이 장비 없음).</p></div>
      <div class="row end"><button class="btn primary" id="fAdd">정책에 추가 (커밋)</button></div>
    </div>
    <div class="card" id="fOut"><div class="muted">입력하면 번호와 설정이 바로 계산됩니다.</div></div>
  </div>`;
  // 12/03: A 1세대는 서비스 하나 = VLAN 하나 — 네트워크 이름은 위 이름을 그대로 따라감 (한 줄 고정, 추가·삭제 없음)
  const a1sync = () => { if (f.scope !== 'A1') return; f.networks = [{ ...(f.networks[0] || {}), name: f.name }]; const x = $('#fNets input[data-k=name]'); if (x) x.value = f.name.toUpperCase(); };
  const drawNets = () => {
    a1sync();
    const a1 = f.scope === 'A1';
    const gwIn = (n, i) => f.scope === 'A1' ? `<input disabled placeholder="L2 전용 — 게이트웨이 없음">` : f.scope === 'AB' && !f.l2ext
      ? `<input data-i="${i}" data-k="gw_A" value="${esc(n.gw_A || '')}" placeholder="게이트웨이 A (자동)"><input data-i="${i}" data-k="gw_B" value="${esc(n.gw_B || '')}" placeholder="게이트웨이 B (자동)">`
      : `<input data-i="${i}" data-k="gw" value="${esc(n.gw || '')}" placeholder="게이트웨이 (자동)">`;
    $('#fNets').innerHTML = f.networks.map((n, i) => `<div class="netrow" style="grid-template-columns:2fr .8fr ${f.scope === 'AB' && !f.l2ext ? '1.5fr 1.5fr' : '2fr'} auto"><input data-i="${i}" data-k="name" value="${esc(a1 ? n.name.toUpperCase() : n.name)}" placeholder="${a1 ? '위 이름을 따라감' : 'DEMO-SVC'}" ${a1 ? 'disabled title="A 1세대는 서비스 이름 = VLAN 이름"' : ''}><input data-i="${i}" data-k="vlan" value="${esc(n.vlan || '')}" placeholder="VLAN" inputmode="numeric">${gwIn(n, i)}${a1 ? '' : `<button class="btn sm ghost" data-del="${i}" type="button">×</button>`}</div>`).join('');
    $$('#fNets input').forEach(inp => inp.oninput = () => { f.networks[inp.dataset.i][inp.dataset.k] = inp.value; plan(); });
    $$('#fNets [data-del]').forEach(b => b.onclick = () => { f.networks.splice(+b.dataset.del, 1); if (!f.networks.length) f.networks.push({ name: '', gw: '' }); drawNets(); plan(); });
  };
  let tmr;
  const plan = () => { clearTimeout(tmr); tmr = setTimeout(doPlan, 250); };
  const doPlan = async () => {
    const r = await api('/api/tenant/plan', f).catch(e => ({ errors: [e.message] }));
    S.newPlan = r;
    const t = r.tenant;
    $('#fOut').innerHTML = !t ? msgs(r.errors, []) : `
      <div class="row"><h2>계산 결과</h2><span class="sp"></span><span class="badge ${f.scope}">${SCOPE_KO[f.scope]}</span></div>
      <div class="calc"><div><small>L3 VNI</small><b>${t.l3vni || '없음 (L2 전용)'}</b></div><div><small>L3 VNI VLAN</small><b>${t.l3vni_vlan || '-'}</b></div><div><small>RT (L3)</small><b>${esc(r.rt.l3)}</b></div><div><small>사이트 간</small><b>${!t.l3_multisite ? '아니오' : f.l2ext ? 'L2 확장' : 'L3 연동'}</b></div></div>
      <h3>네트워크</h3>${t.networks.length ? `<table><tr><th>이름</th><th>VLAN</th><th>L2 VNI</th><th>RT</th><th>게이트웨이</th><th>사이트</th></tr>${t.networks.map(n => `<tr><td class="mono">${esc(n.name)}</td><td class="mono">${n.vlan}</td><td class="mono">${n.vni}</td><td class="mono">65000:${n.vni}</td><td class="mono">${esc(gwText(n.gw))}</td><td>${n.sites.map(s => `<span class="badge ${s}">${s}</span>`).join(' ')}</td></tr>`).join('')}</table>` : '<div class="muted small">네트워크 없음 — VRF 만 만들어짐</div>'}
      ${msgs(r.errors, r.warnings, '정책 검사 통과', r.info)}
      <h3>들어갈 장비 (${(r.devices || []).length}대)</h3>
      <div class="row">${(r.devices || []).map(d => `<button class="badge ${d.active ? d.site : ''}" style="border:0;cursor:pointer" data-dev="${esc(d.device)}" title="${d.active ? '설정 보기' : 'F&L 사이트 — 배포 제외'}">${esc(d.device)} · ${esc(ROLE_KO[d.role])}${d.active ? '' : ' (제외)'}</button>`).join('')}</div>
      <h3>정책 파일에 들어갈 내용</h3><pre>${esc(r.yaml)}</pre>`;
    $$('#fOut [data-dev]').forEach(b => b.onclick = () => { const d = r.devices.find(x => x.device === b.dataset.dev); modal(`<h2>${esc(d.device)} — 생성 설정 (${d.platform === 'eos' ? 'Arista EOS' : 'Nexus NX-OS'})</h2><pre>${esc(d.config)}</pre>`); });
  };
  $('#fName').oninput = e => { f.name = e.target.value; a1sync(); plan(); };
  $('#fDesc').oninput = e => { f.description = e.target.value; plan(); };
  $('#fExt').onchange = e => { f.external = e.target.checked; plan(); };
  $('#fL2').onchange = e => { f.l2ext = e.target.checked; drawNets(); plan(); };
  $('#fL3').oninput = e => { f.l3vni = e.target.value; plan(); };
  $$('#fScope button').forEach(b => b.onclick = () => { f.scope = b.dataset.s; $$('#fScope button').forEach(x => x.classList.toggle('on', x === b)); $('#fScopeHelp').textContent = SCOPE_HELP[f.scope]; $('#fL3').disabled = f.scope === 'A1'; $('#fL3').placeholder = f.scope === 'A1' ? 'A 1세대는 L2 전용 — 없음' : '자동';
    const a1 = f.scope === 'A1'; $('#fNameLbl').textContent = a1 ? '서비스 이름 = VLAN 이름 (예: SYSLOG-SVC)' : '테넌트 이름 (대문자·숫자·하이픈)'; $('#fName').placeholder = a1 ? 'SYSLOG-SVC' : 'TN-DEMO';
    $('#fL2Wrap').hidden = f.scope !== 'AB'; if (f.scope !== 'AB') { $('#fL2').checked = false; f.l2ext = false; }
    $('#fAddNet').hidden = a1; $('#fExt').disabled = a1; if (a1) { $('#fExt').checked = false; f.external = false; }
    drawNets(); plan(); });
  $('#fAddNet').onclick = () => { f.networks.push({ name: '', gw: '' }); drawNets(); };
  $('#fAdd').onclick = e => act(async () => {
    const reason = askReason(`테넌트 ${f.name} 추가 (정책 커밋)`); if (reason === null) return;
    const r = await api('/api/tenant/add', { ...f, reason });
    toast(`정책에 ${r.tenant} 추가 — 버전 ${r.commit}`);
    S.newForm = { name: '', description: '', scope: 'AB', external: false, l2ext: false, networks: [{ name: '', gw: '' }] };
    await refreshTop(); location.hash = '#deploy';
  }, e.target);
  drawNets(); doPlan();
}

// ------------------------------------------------------------ 정책 편집
async function pagePolicy() {
  const d = S.pol = await api('/api/policy');
  $('#view').innerHTML = `
  <div class="grid-35" style="grid-template-columns: minmax(0, 3fr) minmax(0, 2fr)">
    <div class="card"><div class="row"><h2>policy/tenants.yml</h2><span class="badge mono">${esc(d.commit)}</span><span class="sp"></span><button class="btn" id="pCheck">검사</button><button class="btn" id="pReset">되돌리기</button><button class="btn primary" id="pSave">저장 (커밋)</button></div>
      <textarea class="editor" id="pText" spellcheck="false"></textarea></div>
    <div style="display:grid;gap:16px;align-content:start">
      <div class="card"><h2>검사 결과</h2><div id="pMsgs">${msgs(d.errors, d.warnings, '오류 없음')}</div><div id="pDiff"></div></div>
      <div class="card"><h2>정책 버전 이력</h2><div class="scroll" style="max-height:380px"><table><tr><th>버전</th><th>시각</th><th>작성</th><th>내용</th></tr>
      ${d.history.map((h, i) => `<tr class="click" data-c="${esc(h.commit)}"><td class="mono">${esc(h.commit)}${i === 0 ? ' <span class="badge ok">현재</span>' : ''}</td><td class="small">${esc(h.date)}</td><td class="small">${esc(h.author)}</td><td class="small">${esc(h.subject)}</td></tr>`).join('')}</table></div>
      <p class="muted small">줄을 누르면 그 버전과 현재의 차이를 봅니다. 예전 버전으로 되돌리려면 <a class="link" href="#backups">백업·원복</a>.</p></div>
    </div>
  </div>`;
  const ta = $('#pText'); ta.value = d.text;
  ta.addEventListener('keydown', e => { if (e.key === 'Tab') { e.preventDefault(); const s = ta.selectionStart; ta.setRangeText('  ', s, ta.selectionEnd, 'end'); } });
  const check = async () => {
    const r = await api('/api/policy/validate', { text: ta.value });
    $('#pMsgs').innerHTML = msgs(r.errors, r.warnings, '오류 없음');
    $('#pDiff').innerHTML = '<h3>현재 정책과 차이</h3>' + diffHtml(r.diff);
    return r;
  };
  $('#pCheck').onclick = e => act(check, e.target);
  $('#pReset').onclick = () => { ta.value = d.text; $('#pDiff').innerHTML = ''; };
  $('#pSave').onclick = e => act(async () => {
    const r = await check();
    if (r.errors.length) throw new Error('검사 오류가 있어 저장하지 않음');
    const msg = prompt('변경 내용 한 줄 (기록에 남음)', '정책 편집');
    if (msg === null) return;
    const reason = askReason('정책 저장'); if (reason === null) return;
    const s = await api('/api/policy/save', { text: ta.value, message: msg, reason });
    toast(`저장 — 버전 ${s.commit}`); await refreshTop(); go();
  }, e.target);
  $$('tr[data-c]').forEach(tr => tr.onclick = async () => {
    const r = await api(`/api/policy/diff?a=${tr.dataset.c}&b=HEAD`);
    modal(`<h2>버전 ${esc(tr.dataset.c)} → 현재</h2>${diffHtml(r.diff)}`);
  });
}

// ------------------------------------------------------------ 배포
async function pageDeploy() {
  const [pv, ov] = await Promise.all([api('/api/preview'), refreshTop()]);
  const devs = pv.devices;
  const changed = devs.filter(d => d.adds);
  $('#view').innerHTML = `
  <div class="card"><div class="row"><h2>테넌트 배포</h2><span class="badge mono">정책 ${esc(pv.commit)}</span><span class="sp"></span>
    <button class="btn" id="dRe">다시 계산</button><button class="btn" id="dCheck">장비에서 미리보기</button><button class="btn danger" id="dApply">배포 적용</button></div>
    <div class="steps"><div class="done"><b class="n">1</b>중앙 계산 (최신 백업 기준)</div><div class="on"><b class="n">2</b>장비에서 미리보기 (check)</div><div><b class="n">3</b>적용 (배포 직전 자동 백업)</div></div>
    <div class="row small"><span class="badge ${changed.length ? 'warn' : 'ok'}">${changed.length ? `${changed.length}대 바뀔 예정 · ${changed.reduce((a, d) => a + d.adds, 0)}줄` : '모든 장비가 정책과 같음'}</span>
    <span class="muted">대상: EVPN 사이트 ${[...new Set(devs.map(d => d.site))].join(', ')} 의 리프·보더·BGW ${devs.length}대 (Site A 1세대 = F&L 템플릿, 2세대 = EVPN 템플릿). 장비 설정은 마지막 백업 기준이라, 정확한 결과는 "장비에서 미리보기"로 확인하세요.</span></div>
  </div>
  <div class="dgrid">${devs.map(d => `<div class="dcard"><div class="dh"><b>${esc(d.device)}</b><span class="badge ${d.site}">${d.site}</span><span class="muted small">${esc(ROLE_KO[d.role])} · ${d.platform === 'eos' ? 'EOS' : 'NX-OS'}</span><span class="sp"></span>${d.adds ? `<span class="badge warn">+${d.adds}줄</span>` : '<span class="badge ok">같음</span>'}</div>
    ${d.adds ? linesHtml(d.lines) : `<div class="none">바뀔 줄 없음${d.config ? '' : ' (이 장비에 들어갈 테넌트 없음)'}</div>`}
    <div class="muted small" style="padding:6px 12px;border-top:1px solid var(--line)">기준 백업 ${d.backup ? esc(d.backup.date) + ' <span class="mono">' + esc(d.backup.rev) + '</span>' : '없음 — 전체 줄 표시'}</div></div>`).join('')}</div>`;
  $('#dRe').onclick = () => go();
  $('#dCheck').onclick = e => act(() => runJob({ action: 'deploy', check: true }, '배포 미리보기'), e.target);
  $('#dApply').onclick = e => act(() => runJob({ action: 'deploy', check: false }, '테넌트 배포'), e.target);
}

// ------------------------------------------------------------ 점검·가져오기
async function pageDrift() {
  const [{ drift }, imp] = await Promise.all([api('/api/drift'), api('/api/import')]);
  const pl = drift ? { devices: Object.entries(drift.devices).map(([name, v]) => ({ name, ...v, active: true })), rows: drift.rows } : null;
  $('#view').innerHTML = `
  <div class="card"><div class="row"><h2>정책 ↔ 장비 점검</h2>${drift ? `<span class="badge ${drift.total ? 'bad' : 'ok'}">${drift.total ? drift.total + '건 다름' : '일치'}</span><span class="muted small">${esc(drift.time)} · 정책 ${esc(drift.commit)} · Zabbix ${esc(drift.zabbix || '-')}</span>` : ''}<span class="sp"></span>
    <button class="btn" id="xCheck">백업 기준 다시 비교</button><button class="btn primary" id="xRead">장비 설정 읽기 (04_backup)</button></div>
    <p class="muted small">장비에 직접 붙지 않고 중앙 백업 git 의 최신 running-config 를 정책과 비교합니다. 최신 상태가 필요하면 "장비 설정 읽기"(장비는 바꾸지 않음). ${drift && drift.skipped_sites.length ? `사이트 ${drift.skipped_sites.join(',')} 는 F&L 이라 제외.` : ''}</p>
    ${pl ? matrix(pl, (row, dev) => {
      if (!dev.backup) return '<div class="cell" title="백업 없음">?</div>';
      const c = dev.cells[row.key];
      if (!c) return '<div class="cell"></div>';
      const mark = { ok: '✓', missing: '✕', diff: '≠', extra: '+' }[c.state];
      return `<div class="cell pick ${c.state} ${c.note ? 'note' : ''}" data-d="${esc(dev.name)}" data-k="${esc(row.key)}">${mark}</div>`;
    }) + `<div class="legend"><span><span class="cell ok">✓</span>일치</span><span><span class="cell missing">✕</span>정책엔 있는데 장비에 없음</span><span><span class="cell diff">≠</span>값 다름</span><span><span class="cell extra">+</span>장비에만 있음</span><span><span class="cell note"></span>참고 (RD 가 규칙과 다름 등)</span><span><span class="cell"></span>해당 없음</span></div>
    <h3>장비별</h3><div class="row">${Object.entries(drift.devices).map(([n, v]) => `<span class="badge ${v.drift === null ? '' : v.drift ? 'bad' : 'ok'}">${esc(n)} ${v.drift === null ? '백업 없음' : v.drift ? v.drift + '건' : '일치'}${v.backup ? ' · ' + esc(v.backup.date) : ''}</span>`).join('')}</div>
    ${(() => {
      const ds = Object.entries(drift.devices).flatMap(([n, v]) => Object.entries(v.cells || {}).filter(([, c]) => c.state !== 'ok' && (c.want || c.have)).map(([k, c]) => ({ n, k, c, v, row: drift.rows.find(r => r.key === k) })));
      if (!ds.length) return '';
      return `<h3>다른 곳 — 줄 비교 (${ds.length}건)</h3>
      <p class="muted small">왼쪽 = 정책으로 만든 이 장비의 관련 줄 (<span class="diff"><span class="a" style="display:inline;padding:0 4px">+ 초록</span></span> = 장비에 없음 → 배포하면 들어감). 오른쪽 = 장비 마지막 백업의 같은 항목 줄 (<span class="diff"><span class="w" style="display:inline;padding:0 4px">- 노랑</span></span> = 정책에 없는 줄 → 손으로 넣었거나 정책이 다루지 않는 줄). 표의 칸을 누르면 여기로 옵니다.</p>
      ${ds.map(({ n, k, c, v, row }) => `<div class="dcard" id="${ddId(n, k)}"><div class="row"><b class="mono">${esc(n)}</b><span>· ${esc(row ? row.label : k)}</span><span class="badge ${({ missing: 'bad', diff: 'warn', extra: 'extra' })[c.state]}">${STATE_KO[c.state]}</span><span class="muted small">${c.detail.map(esc).join(' · ')}</span></div>
        <div class="cmp"><div><div class="muted small">정책 (있어야 할 줄)</div>${sideHtml(c.want, '+', 'a')}</div><div><div class="muted small">장비 (백업 ${esc(v.backup ? v.backup.date + ' · ' + v.backup.rev : '-')})</div>${sideHtml(c.have, '-', 'w')}</div></div></div>`).join('')}`;
    })()}`
    : '<div class="empty">아직 점검하지 않았습니다. "백업 기준 다시 비교"를 누르세요.</div>'}
  </div>
  <div class="card"><div class="row"><h2>가져오기 — 장비 값을 정책에 반영</h2><span class="sp"></span><button class="btn" id="iDry">반영 미리보기</button><button class="btn primary" id="iApply">정책에 반영 (커밋)</button></div>
    <p class="muted small">팀원이 수동으로 넣은 설정(게이트웨이, 정책에 없는 테넌트·네트워크)을 장비 백업에서 읽어 정책 파일에 채웁니다. 장비는 바꾸지 않습니다.</p>
    ${imp.conflicts.length ? msgs(imp.conflicts.map(c => '맞지 않음: ' + c), []) : ''}
    <div style="display:grid;gap:6px">${imp.items.map(it => `<label class="check"><input type="checkbox" value="${esc(it.id)}" checked><div><b>${esc(it.title)}</b><small>${esc(it.detail)}</small></div><span class="sp"></span><span class="badge ${it.kind === 'gw' ? '' : 'extra'}">${{ gw: '게이트웨이', net: '네트워크', tenant: '테넌트' }[it.kind]}</span></label>`).join('') || '<div class="empty">가져올 것 없음 — 정책이 장비 값을 모두 담고 있음</div>'}</div>
    <div id="iOut"></div></div>`;
  $('#xRead').onclick = e => act(() => runJob({ action: 'read' }, '장비 설정 읽기'), e.target);
  $('#xCheck').onclick = e => act(async () => { await api('/api/drift/check', {}); toast('다시 비교함'); go(); }, e.target);
  $$('.cell.pick').forEach(c => c.onclick = ev => {
    const el = document.getElementById(ddId(c.dataset.d, c.dataset.k));
    if (el) { el.scrollIntoView({ behavior: 'smooth', block: 'center' }); el.classList.toggle('flash', true); setTimeout(() => el.classList.toggle('flash', false), 1500); return; }
    const v = drift.devices[c.dataset.d].cells[c.dataset.k];
    const row = drift.rows.find(r => r.key === c.dataset.k);
    pop(ev, `<b>${esc(c.dataset.d)} · ${esc(row.label)}</b><div><span class="badge ${({ ok: 'ok', missing: 'bad', diff: 'warn', extra: 'extra' })[v.state]}">${STATE_KO[v.state]}</span></div>${v.detail.map(x => `<div>· ${esc(x)}</div>`).join('')}${v.note ? `<div class="muted">참고: ${esc(v.note)}</div>` : ''}`);
  });
  const ids = () => $$('.check input:checked').map(i => i.value);
  $('#iDry').onclick = e => act(async () => { const r = await api('/api/import', { ids: ids(), dry: true }); $('#iOut').innerHTML = '<h3>정책 변경</h3>' + msgs(r.errors, []) + diffHtml(r.diff); }, e.target);
  $('#iApply').onclick = e => act(async () => { if (!ids().length) throw new Error('고른 항목 없음'); const r = await api('/api/import', { ids: ids() }); toast(`정책에 반영 — 버전 ${r.commit}`); await api('/api/drift/check', {}); await refreshTop(); go(); }, e.target);
}
function pop(ev, html) {
  $$('.pop').forEach(p => p.remove());
  const p = document.createElement('div'); p.className = 'pop'; p.innerHTML = html;
  document.body.appendChild(p);
  const x = Math.min(ev.clientX + 12, innerWidth - p.offsetWidth - 10), y = Math.min(ev.clientY + 12, innerHeight - p.offsetHeight - 10);
  p.style.left = x + 'px'; p.style.top = y + 'px';
  setTimeout(() => document.addEventListener('click', () => p.remove(), { once: true }), 0);
}

// ------------------------------------------------------------ 백업·원복
async function pageBackups() {
  const [{ devices }, pol] = await Promise.all([api('/api/backups'), api('/api/policy')]);
  const sites = [...new Set(devices.map(d => d.site))];
  $('#view').innerHTML = `
  <div class="grid-35" style="grid-template-columns: 280px minmax(0, 1fr)">
    <div class="card"><h2>장비 설정 백업</h2>${sites.map(s => `<h3><span class="badge ${s}">사이트 ${s}</span></h3><div class="list">${devices.filter(d => d.site === s).map(d => `<div class="li" data-dev="${esc(d.name)}"><span class="mono">${esc(d.name)}</span><span class="sp"></span><span class="muted small">${d.count ? d.count + '개 · ' + esc(d.last) : '없음'}</span></div>`).join('')}</div>`).join('')}</div>
    <div class="card" id="bOut"><div class="empty">왼쪽에서 장비를 고르면 백업 이력이 나옵니다. 두 시점을 골라 비교할 수 있습니다.</div></div>
  </div>
  <div class="card"><div class="row"><h2>정책 원복 — 예전 정책 버전으로 되돌리기</h2></div>
    <p class="muted small">고른 버전의 정책을 새 커밋으로 만든 뒤 <b class="n">1</b>새 정책에 없는 테넌트를 회수(03) <b class="n">2</b>정책대로 배포(02) 합니다. 이력은 지워지지 않습니다.</p>
    <div class="scroll" style="max-height:320px"><table><tr><th>버전</th><th>시각</th><th>작성</th><th>내용</th><th></th></tr>
    ${pol.history.map((h, i) => `<tr><td class="mono">${esc(h.commit)}${i === 0 ? ' <span class="badge ok">현재</span>' : ''}</td><td class="small">${esc(h.date)}</td><td class="small">${esc(h.author)}</td><td class="small">${esc(h.subject)}</td><td>${i ? `<button class="btn sm" data-restore="${esc(h.commit)}">이 버전으로 원복</button>` : ''}</td></tr>`).join('')}</table></div></div>`;
  $$('[data-dev]').forEach(li => li.onclick = () => { $$('.li').forEach(x => x.classList.toggle('on', x === li)); showDev(li.dataset.dev); });
  $$('[data-restore]').forEach(b => b.onclick = () => restoreDialog(b.dataset.restore));
}
async function showDev(dev, sel = []) {
  const r = await api(`/api/backups?device=${encodeURIComponent(dev)}${sel[0] ? '&a=' + sel[0] : ''}${sel[1] ? '&b=' + sel[1] : ''}`);
  $('#bOut').innerHTML = `<div class="row"><h2>${esc(dev)}</h2><span class="muted small">${r.history.length}개 · 위가 최신</span><span class="sp"></span><span class="muted small">점을 누르면 내용, 두 개를 고르면 비교</span></div>
  <div class="tl">${r.history.map(h => `<div class="ti ${sel.includes(h.rev) ? 'sel' : ''}" data-rev="${esc(h.rev)}" style="cursor:pointer"><span></span><span class="mono">${esc(h.date)}</span><span class="small">${esc(h.subject)}</span><span class="mono muted small">${esc(h.rev)}</span></div>`).join('') || '<div class="empty">백업 없음</div>'}</div>
  ${r.diff !== undefined ? `<h3>${esc(sel[0])} → ${esc(sel[1])} 차이</h3>${diffHtml(r.diff)}` : r.text !== undefined ? `<h3>${esc(sel[0])} 내용</h3><pre>${esc(r.text)}</pre>` : ''}`;
  $$('.ti').forEach(t => t.onclick = () => {
    const rev = t.dataset.rev;
    let s = sel.includes(rev) ? sel.filter(x => x !== rev) : [...sel, rev].slice(-2);
    // 비교는 오래된 것 → 최신 순서로
    const order = r.history.map(h => h.rev);
    s.sort((a, b) => order.indexOf(b) - order.indexOf(a));
    showDev(dev, s);
  });
}
async function restoreDialog(target) {
  const m = modal(`<h2>정책 원복 → ${esc(target)}</h2><div class="muted">계산 중…</div>`);
  const p = await api('/api/restore/plan', { target }).catch(e => ({ diff: '', reclaim: [], err: e.message }));
  m.innerHTML = `<h2>정책 원복 → ${esc(target)}</h2>
  <div class="steps"><div class="on" id="os1"><b class="n">1</b>차이 확인</div><div id="os2"><b class="n">2</b>원복 커밋</div><div id="os3"><b class="n">3</b>장비 미리보기</div><div id="os4"><b class="n">4</b>적용 (회수 → 배포)</div></div>
  ${p.err ? msgs([p.err], []) : ''}
  <h3>정책 변경</h3>${diffHtml(p.diff)}
  <h3>회수될 설정 (${p.reclaim.length}대)</h3><div class="dgrid">${p.reclaim.map(d => `<div class="dcard"><div class="dh"><b>${esc(d.device)}</b><span class="badge ${d.site}">${d.site}</span></div><pre>${esc(d.config)}</pre></div>`).join('') || '<div class="empty">회수할 것 없음 (추가·변경만 배포)</div>'}</div>
  <div class="row end" style="margin-top:14px"><span class="muted small" id="osInfo"></span><button class="btn" id="osCommit">원복 커밋</button><button class="btn" id="osCheck" disabled>장비에서 미리보기</button><button class="btn danger" id="osApply" disabled>원복 적용</button></div>`;
  let old = null;
  $('#osCommit').onclick = e => act(async () => {
    const reason = askReason(`정책 원복 → ${target}`); if (reason === null) return;
    const r = await api('/api/restore', { target, reason });
    old = r.old_commit; $('#osInfo').textContent = `정책 ${r.old_commit} → ${r.commit} (${target} 내용)`;
    $('#os1').className = 'done'; $('#os2').className = 'done'; $('#os3').className = 'on';
    e.target.disabled = true; $('#osCheck').disabled = false; $('#osApply').disabled = false; refreshTop();
  }, e.target);
  $('#osCheck').onclick = e => act(async () => { await runJob({ action: 'restore', check: true, old_commit: old }, '원복 미리보기'); $('#os3').className = 'done'; $('#os4').className = 'on'; }, e.target);
  $('#osApply').onclick = e => act(async () => { await runJob({ action: 'restore', check: false, old_commit: old }, '정책 원복'); closeModal(); }, e.target);
}

// ------------------------------------------------------------ 작업 기록
async function pageHistory() {
  const r = await api('/api/history');
  $('#view').innerHTML = `
  <div class="card"><h2>콘솔 작업</h2>${r.console.length ? `<table><tr><th>작업 ID</th><th>내용</th><th>실행자</th><th>변경 사유</th><th>시작</th><th>끝</th><th>결과</th><th>점검</th></tr>${r.console.map(j => `<tr class="click" data-job="${esc(j.id)}"><td class="mono small">${esc(j.id)}</td><td>${esc(j.title)}</td><td>${esc(j.operator)}</td><td class="small">${esc(j.reason || '')}</td><td class="small">${esc((j.started || '').slice(5))}</td><td class="small">${esc((j.finished || '').slice(11))}</td><td>${stateBadge(j.state)}</td><td>${j.drift === undefined || j.drift === null ? '' : j.drift ? `<span class="badge bad">${j.drift}건</span>` : '<span class="badge ok">일치</span>'}</td></tr>`).join('')}</table>` : '<div class="empty">아직 없음</div>'}</div>
  <div class="card"><div class="row"><h2>사이트 작업 기록</h2><span class="sp"></span><span class="muted small">콘솔·mfo-central 공용 (central_jobs.tsv) · 줄을 누르면 사이트 로그</span></div>${histTable(r.rows)}</div>`;
  bindHist($('#view'));
  $$('tr[data-job]').forEach(tr => tr.onclick = () => watchJob(tr.dataset.job));
}

// ------------------------------------------------------------ 시작
// ------------------------------------------------------------ 장비 증설 (ZTP, 12/01)
const ZTP_STEPS = [['waiting', '승인 대기'], ['approved', '승인'], ['config_sent', '설정 전달'], ['rebooting', '재부팅'], ['online', '관리 연결'], ['day1', 'Day-1 적용'], ['zabbix', 'Zabbix 등록'], ['joined', '합류']];
function ztpStage(e) {
  const f = e.follow || {};
  if (e.state === 'joined') return { i: 8, bad: false };
  if (e.state === 'online') return { i: f.step === 'zabbix' ? 6 : f.step === 'done' ? 7 : 5, bad: f.step === 'failed' };
  if (e.state === 'no_response') return { i: 3, bad: true };
  return { i: Math.max(0, ZTP_STEPS.findIndex(s => s[0] === e.state)), bad: false };
}
const cfgPre = text => '<pre class="diff">' + text.split('\n').map(l => `<span class="c">${esc(l) || ' '}</span>`).join('') + '</pre>';
function ztpSchedule() {   // 12/02: 5초 갱신은 go()(화면 비움) 대신 조용히 — 바뀐 것 없으면 안 그림 → 깜빡임 없음
  clearTimeout(S.ztpTimer);
  S.ztpTimer = setTimeout(() => { if ((location.hash || '').slice(1) === 'ztp' && $('#modal').classList.contains('hidden')) pageZtp(true).catch(() => ztpSchedule()); }, 5000);
}
function ztpTop(devs) {    // 위쪽 5단계 = 가장 많이 진행된 장비 기준 (12/02: 전에는 3단계에 고정)
  const i = Math.max(-1, ...devs.map(e => ztpStage(e).i));
  const at = i < 0 ? 0 : i === 0 ? 2 : i <= 3 ? 3 : i < 8 ? 4 : 5;   // 0 요청 없음·1 DHCP / 2 승인 대기 / 3 재부팅까지 / 4 Day-1·Zabbix / 5 합류 끝
  const names = ['전원 ON → DHCP (사이트 서버)', 'ZTP 스크립트 → 승인 대기', '콘솔에서 이름 골라 승인', '설정 받고 재부팅', 'Day-1 · Zabbix 자동 → 합류'];
  return '<div class="steps">' + names.map((n, k) => `<div class="${k < at ? 'done' : k === at ? 'on' : ''}"><b class="n">${k + 1}</b>${n}</div>`).join('') + '</div>';
}
async function pageZtp(quiet) {
  const r = await api('/api/ztp');
  const sig = JSON.stringify(r);
  if (quiet && sig === S.ztpSig) return ztpSchedule();
  S.ztpSig = sig;
  const keep = quiet ? (document.scrollingElement || document.documentElement).scrollTop : null;
  const sites = Object.entries(r.sites);
  if (!sites.length) { $('#view').innerHTML = '<div class="card"><h2>장비 증설(ZTP)</h2><div class="empty">장비 목록에 ZTP 후보(ztp: pending)가 없음</div></div>'; return; }
  $('#view').innerHTML = sites.map(([s, d]) => {
    if (d.error) return `<div class="card"><h2>Site ${esc(s)} ZTP</h2><div class="empty">사이트 서버 연결 안 됨: ${esc(d.error)}</div></div>`;
    const srv = r.server[s];
    return `<div class="card"><div class="row"><h2>Site ${esc(s)} 새 장비 자동 합류</h2><span class="badge ${esc(s)}">${esc(s)}</span><span class="sp"></span><span class="muted small">5초마다 갱신</span></div>
      ${ztpTop(d.devices || [])}
      <div class="row small muted">DHCP·ZTP 서버 <span class="mono">${esc(srv)}</span> · 부트 파일 <span class="mono">http://${esc(srv)}:${esc(d.port)}/ztp/bootstrap</span> · 임시 IP 풀 .200~.209</div>
      <h3 style="margin:14px 0 6px">예약된 이름 (설계값, 장비 아님)</h3><div class="muted small" style="margin:-2px 0 6px">IP 배정표에서 정해 둔 이름·관리 IP. 실제 켜진 장비는 아래 "요청한 장비"에 MAC 으로 뜨고, 승인할 때 여기서 이름을 고릅니다</div>
      <table><tr><th>이름</th><th>관리 IP</th><th>배정</th><th></th></tr>${d.candidates.map(c => `<tr><td><b>${esc(c.name)}</b></td><td class="mono">${esc(c.mgmt_ip)}</td><td>${c.used ? '<span class="badge run">장비 배정됨</span>' : '<span class="badge">미배정</span>'}</td><td><button class="btn sm" data-cfg="${esc(c.name)}">설정 보기</button></td></tr>`).join('')}</table>
      <h3 style="margin:16px 0 6px">요청한 장비</h3>
      ${d.devices.length ? d.devices.map(e => {
        const st = ztpStage(e), f = e.follow || {};
        const log = [...(e.log || []), ...((f.log || []).map(l => l.slice(0, 9) + '[중앙] ' + l.slice(9)))].sort((a, b) => a.slice(0, 8).localeCompare(b.slice(0, 8)));
        return `<div class="dcard ztp-dev"><div class="dh"><b class="mono">${esc(e.mac)}</b>${e.name ? `<b>→ ${esc(e.name)}</b><span class="mono small">${esc(e.mgmt_ip)}</span>` : ''}<span class="muted small">${esc(e.model || '?')} ${esc(e.version || '')}${e.lease ? ' · 임시 IP ' + esc(e.lease.ip) : e.ip ? ' · ' + esc(e.ip) : ''}</span><span class="sp"></span>
          ${e.state === 'waiting' ? `<button class="btn sm primary" data-ok="${esc(s)}|${esc(e.mac)}">승인</button>` : ''}
          ${f.step === 'failed' ? `<button class="btn sm" data-retry="${esc(s)}|${esc(e.mac)}">다시 시도</button>` : ''}
          <button class="btn sm ghost" data-del="${esc(s)}|${esc(e.mac)}" title="목록에서 지우기 (장비가 다시 요청하면 새로 뜸)">지우기</button></div>
          <div style="padding:6px 12px"><div class="steps">${ZTP_STEPS.map((x, i) => `<div class="${i < st.i ? 'done' : i === st.i ? (st.bad ? 'bad' : 'on') : ''}">${esc(x[1])}</div>`).join('')}</div>
          ${f.error ? `<div class="small" style="color:var(--bad)">${esc(f.error)}</div>` : ''}
          <div class="ztp-log">${esc(log.join('\n'))}</div></div></div>`;
      }).join('') : '<div class="empty">아직 요청 없음 — 새 장비를 설정 없이 켜면 1~3분 안에 여기 뜹니다</div>'}
    </div>`;
  }).join('');
  $$('[data-cfg]').forEach(b => b.onclick = () => act(async () => {
    const c = await api('/api/ztp/config?name=' + encodeURIComponent(b.dataset.cfg));
    modal(`<h2>${esc(c.name)} 에 줄 설정</h2><p class="muted small">관리 IP ${esc(c.mgmt_ip)} · 언더레이 ${c.underlay ? '포함' : '아직 없음 (Site B 구축 뒤 추가)'} · 승인 때 다시 만듦</p>${cfgPre(c.config)}`);
  }, b));
  $$('[data-ok]').forEach(b => b.onclick = () => act(async () => {
    const [s, mac] = b.dataset.ok.split('|');
    const free = r.sites[s].candidates.filter(c => !c.used);
    if (!free.length) throw new Error('남은 후보 없음 — 장비 목록에 ztp: pending 장비를 추가하세요');
    const m = modal(`<h2>새 장비 승인</h2><p class="muted small">MAC <span class="mono">${esc(mac)}</span> 에 이름을 정해 주면, 그 장비의 설정을 만들어 내려 줍니다.</p>
      <label>장비 이름 <select id="zName">${free.map(c => `<option value="${esc(c.name)}">${esc(c.name)} (${esc(c.mgmt_ip)})</option>`).join('')}</select></label>
      <div id="zCfg" class="muted small" style="margin-top:8px">설정 불러오는 중…</div>
      <div class="row end" style="margin-top:12px"><button class="btn" id="zNo">취소</button><button class="btn primary" id="zYes">승인 — 설정 내려 주기</button></div>`);
    const show = async () => { const c = await api('/api/ztp/config?name=' + encodeURIComponent($('#zName', m).value)); $('#zCfg', m).innerHTML = cfgPre(c.config); };
    $('#zName', m).onchange = () => act(show);
    await show();
    $('#zNo', m).onclick = closeModal;
    $('#zYes', m).onclick = e => act(async () => { await api('/api/ztp/approve', { site: s, mac, name: $('#zName', m).value }); closeModal(); toast('승인 — 장비가 10초 안에 설정을 받아 갑니다'); go(); }, e.target);
  }, b));
  $$('[data-retry]').forEach(b => b.onclick = () => act(async () => { const [site, mac] = b.dataset.retry.split('|'); await api('/api/ztp/retry', { site, mac }); toast('다시 시도'); go(); }, b));
  $$('[data-del]').forEach(b => b.onclick = () => act(async () => {
    const [site, mac] = b.dataset.del.split('|');
    if (!confirm(`${mac} 를 목록에서 지울까요?`)) return;
    await api('/api/ztp/forget', { site, mac }); go();
  }, b));
  if (keep !== null) (document.scrollingElement || document.documentElement).scrollTop = keep;
  ztpSchedule();
}

// ------------------------------------------------------------ 사용 설명서 (12/04) — 위임받은 담당자용
async function pageGuide() {
  const L = (h, t) => `<a class="link" href="#${h}">${t}</a>`;
  $('#view').innerHTML = `<div class="guide">
  <div class="card"><h2>이 콘솔은 무엇인가요?</h2>
    <p>두 사이트(Site A 서울 · Site B 부산)의 네트워크 장비 설정을 <b>정책 파일 하나</b>로 관리하는 화면입니다. 장비에 직접 들어가 명령을 치지 않고, 여기서 <b>무엇을(정책)</b> 정하면 → 장비에 <b>어떻게 들어가는지 미리 보고</b> → <b>적용</b>합니다. 장비 설정이 정책과 달라지면 <b>점검</b>이 찾아 줍니다.</p>
    <div class="steps"><div class="done"><b class="n">1</b>정책에 넣기</div><div class="done"><b class="n">2</b>미리보기</div><div class="done"><b class="n">3</b>적용</div><div class="done"><b class="n">4</b>점검(일치 확인)</div></div>
    <p class="muted small">모든 변경은 로그인한 계정 이름·시각·변경 사유와 함께 ${L('history', '작업 기록')}에 남고, 적용 직전에 장비 설정이 자동 백업됩니다. 잘못 넣어도 되돌릴 수 있습니다.</p>
  </div>

  <div class="card"><h2>먼저 알아 둘 말</h2>
    <table>
      <tr><th style="width:150px">말</th><th>뜻</th></tr>
      <tr><td><b>정책</b></td><td>"어느 테넌트가 어느 번호(VLAN·VNI·게이트웨이)로 어느 사이트에 있어야 하는지" 적은 파일 하나(tenants.yml). 콘솔이 원본이고 저장할 때마다 버전(짧은 영문·숫자 코드)이 생깁니다.</td></tr>
      <tr><td><b>테넌트</b></td><td>고객(회사) 하나의 네트워크 묶음. 예: 대한전자. 그 안에 서비스 네트워크(VLAN)가 여러 개 들어갑니다.</td></tr>
      <tr><td><b>범위</b></td><td>테넌트가 들어갈 곳: <b>A 1세대</b>(본사 인트라) · <b>A 2세대</b>(퍼블릭 DC) · <b>B</b>(부산) · <b>A 2세대–B</b>(두 사이트 연동). 번호는 범위에 맞게 자동 계산됩니다.</td></tr>
      <tr><td><b>미리보기</b></td><td>장비에 넣지 않고 "이렇게 바뀔 것"만 보여 주는 단계. 안전하게 몇 번이든 눌러도 됩니다.</td></tr>
      <tr><td><b>적용</b></td><td>실제로 장비에 설정을 넣는 단계. 반드시 <b>변경 사유</b>(티켓 번호나 이유 한 줄)를 적어야 합니다.</td></tr>
      <tr><td><b>점검(드리프트)</b></td><td>정책과 장비 실제 설정을 줄 단위로 비교. "일치"면 정상, 건수가 나오면 누군가 장비를 손으로 바꿨거나 아직 배포 전입니다.</td></tr>
      <tr><td><b>회수</b></td><td>테넌트를 정책에서 빼고 장비에서도 그 설정만 지우는 일. 다른 설정은 건드리지 않습니다.</td></tr>
      <tr><td><b>원복</b></td><td>정책을 예전 버전으로 되돌리는 일(되돌린 뒤 회수 → 배포가 이어짐).</td></tr>
      <tr><td><b>ZTP</b></td><td>새 장비를 승인만 하면 설정이 자동으로 내려가 패브릭에 합류하는 기능.</td></tr>
    </table>
  </div>

  <div class="card"><h2>자주 하는 일 — 순서대로 따라 하기</h2>
    <h3>① 새 고객(테넌트) 네트워크를 만들고 장비에 넣기</h3>
    <ol>
      <li>${L('new', '새 테넌트')} 에서 이름·설명을 쓰고 <b>범위</b>를 고릅니다. 네트워크 이름(과 필요하면 게이트웨이)을 넣으면 VLAN·VNI·RT 번호가 자동으로 계산됩니다.</li>
      <li>번호가 겹치면 저장 전에 막힙니다(정책 검사). 빨간 글을 읽고 고칩니다.</li>
      <li><b>정책에 추가 (커밋)</b> → 변경 사유 입력. 정책에만 들어간 상태이고 <u>장비는 아직 그대로</u>입니다.</li>
      <li>${L('deploy', '배포')} 에서 장비별로 <b>바뀔 줄</b>(초록)을 확인 → <b>장비에서 미리보기</b>(실제 장비에 물어보기만 함) → 이상 없으면 <b>배포 적용</b> + 변경 사유.</li>
      <li>끝나면 장비별 성공 여부가 표로 나옵니다. ${L('drift', '점검·가져오기')} 에서 <b>일치</b>인지 확인합니다.</li>
    </ol>
    <h3>② 장비 설정이 정책과 같은지 확인하기 (점검)</h3>
    <ol>
      <li>${L('drift', '점검·가져오기')} 의 <b>장비 설정 읽기 (04_backup)</b> 를 한 번 누릅니다(장비는 바꾸지 않고 읽기만). 읽기가 끝나면 자동으로 정책과 비교합니다.</li>
      <li>같은 화면의 표에서 ✓ 일치 · ✕ 장비에 없음 · ≠ 값 다름 · + 장비에만 있음. 다른 칸을 누르면 정책과 장비의 줄을 나란히 보여 줍니다.</li>
      <li>정책이 맞고 장비가 틀리면 → ${L('deploy', '배포')} 로 빠진 줄만 다시 넣습니다. 장비가 맞고 정책이 낡았다면 → 아래 <b>가져오기</b>로 정책에 반영합니다.</li>
    </ol>
    <h3>③ 팀원이 장비에 손으로 넣은 설정을 정책에 맞추기 (가져오기)</h3>
    <p>${L('drift', '점검·가져오기')} 아래쪽 <b>가져오기</b>에서 항목을 고르고 <b>반영 미리보기</b> → <b>정책에 반영 (커밋)</b>. 장비는 바뀌지 않고 정책 파일만 채워집니다.</p>
    <h3>④ 테넌트 빼기 (회수)</h3>
    <ol><li>${L('tenants', '테넌트')} 카드의 <b>회수</b> → 무엇이 지워지는지 계획이 먼저 나옵니다.</li><li>확인한 뒤 <b>회수 적용</b> + 변경 사유. 그 테넌트 설정만 빠지고 나머지는 그대로입니다.</li></ol>
    <h3>⑤ 잘못 넣었을 때 되돌리기 (원복)</h3>
    <ol><li>${L('backups', '백업·원복')} 의 정책 버전 이력에서 되돌릴 버전의 <b>이 버전으로 원복</b>.</li><li>빠질 것·들어올 것이 먼저 나옵니다. 확인 후 <b>원복 적용</b> + 사유.</li><li>장비 백업은 장비별로 쌓여 있어 바뀐 줄을 비교해 볼 수 있습니다.</li></ol>
    <h3>⑥ 새 스위치(Arista) 늘리기 (ZTP)</h3>
    <ol>
      <li>새 장비를 관리망에 연결하고 전원을 켭니다(사이트 서버에 설정을 요청함).</li>
      <li>${L('ztp', '장비 증설(ZTP)')} 의 <b>승인 대기</b> 목록에 MAC 주소가 뜹니다.</li>
      <li><b>승인</b> → 장비 이름을 고르고 만들어질 설정을 확인 → <b>승인 — 설정 내려 주기</b>. 장비가 설정을 받고 재부팅합니다.</li>
      <li>약 3분 30초 뒤 관리 연결이 되면 자동으로 기본 설정(Day-1) → Zabbix 등록 → 합류 표시까지 진행됩니다. 합류한 뒤 ① 방법으로 테넌트를 배포하면 됩니다.</li>
    </ol>
    <h3>⑦ 장비·서버에 들어가서 직접 보기 (SSH)</h3>
    <p>${L('overview', '개요')} 의 <b>관리 구성</b> 그림에서 장비 박스(또는 중앙·사이트 서버 박스)를 누르면 터미널 창이 열리고 자동 로그인됩니다. <code>show</code> 명령으로 상태만 볼 때 쓰세요. 설정 변경은 가능하면 콘솔로 해야 기록과 점검이 맞습니다. 창은 <b>닫기</b> 버튼으로 닫습니다.</p>
  </div>

  <div class="card"><h2>화면별 한 줄 설명</h2>
    <table>
      <tr><th style="width:150px">메뉴</th><th>하는 일</th><th style="width:130px">장비가 바뀌나요?</th></tr>
      <tr><td>${L('overview', '개요')}</td><td>사이트 연결, 정책 버전, 점검 결과, 최근 작업, 관리 구성 그림(박스 클릭 = SSH)</td><td>아니오</td></tr>
      <tr><td>${L('tenants', '테넌트')}</td><td>테넌트 카드, 번호 지도, 어느 장비에 무엇이 들어가는 배치표, 회수</td><td>회수 적용 때만</td></tr>
      <tr><td>${L('new', '새 테넌트')}</td><td>입력 양식으로 정책에 추가 (번호 자동 계산·검사)</td><td>아니오 (정책만)</td></tr>
      <tr><td>${L('policy', '정책 편집')}</td><td>정책 파일을 직접 고침. <b>검사</b> → <b>저장(커밋)</b>. 버전 이력·비교</td><td>아니오 (정책만)</td></tr>
      <tr><td>${L('deploy', '배포')}</td><td>장비별 바뀔 줄 → 장비에서 미리보기 → 적용</td><td><b>적용 때</b></td></tr>
      <tr><td>${L('drift', '점검·가져오기')}</td><td>정책 ↔ 장비 비교, 장비에 있는 값을 정책에 채우기</td><td>아니오</td></tr>
      <tr><td>${L('backups', '백업·원복')}</td><td>장비별 설정 백업 이력·비교, 정책 예전 버전으로 원복</td><td>원복 적용 때만</td></tr>
      <tr><td>${L('ztp', '장비 증설(ZTP)')}</td><td>새 장비 승인, 설정 미리보기, 합류 상태</td><td>승인한 새 장비만</td></tr>
      <tr><td>${L('history', '작업 기록')}</td><td>누가·언제·무엇을·왜 했는지. 한 줄을 누르면 사이트 로그가 열림</td><td>아니오</td></tr>
    </table>
    <p class="muted small">위 "장비가 바뀌나요?"가 <b>아니오</b>인 화면은 마음 놓고 눌러 보셔도 됩니다.</p>
  </div>

  <div class="grid2">
    <div class="card"><h2>꼭 지켜 주세요</h2>
      <ul>
        <li><b>미리보기 → 적용</b> 순서를 지킵니다. 미리보기 결과가 이상하면 적용하지 말고 담당자에게 알립니다.</li>
        <li><b>변경 사유</b>는 티켓 번호나 이유 한 줄로 꼭 적습니다(나중에 누가 봐도 알 수 있게).</li>
        <li>적용이 진행 중일 때는 다른 적용을 누르지 않습니다. 오른쪽 아래 진행 창이 끝날 때까지 기다립니다.</li>
        <li>장비 SSH 로 설정을 직접 바꾸면 <b>점검에서 "다름"</b>으로 잡힙니다. 바꿨다면 가져오기로 정책에 맞춰 두세요.</li>
        <li>계정·암호는 다른 사람과 나누지 않습니다. 모든 작업이 계정 이름으로 남습니다.</li>
      </ul>
    </div>
    <div class="card"><h2>문제가 생기면</h2>
      <table>
        <tr><th style="width:170px">이런 때</th><th>이렇게</th></tr>
        <tr><td>"로그인 필요"가 뜸</td><td>로그인이 12시간 뒤 끊깁니다. 새로고침 후 다시 로그인</td></tr>
        <tr><td>사이트 점이 빨강(A/B)</td><td>그 사이트 컨트롤러와 연결이 끊김. 잠시 뒤에도 같으면 Zabbix 관제 화면에서 서버 상태 확인</td></tr>
        <tr><td>정책 저장이 막힘</td><td>검사 오류 문구대로 번호 겹침·빈 값을 고침</td></tr>
        <tr><td>적용이 "실패"로 끝남</td><td>${L('history', '작업 기록')} 에서 그 줄을 눌러 로그 확인. 장비는 적용 직전 백업이 있어 ${L('backups', '백업·원복')} 에서 비교 가능</td></tr>
        <tr><td>점검 결과가 "백업 없음(?)"</td><td>${L('drift', '점검·가져오기')}의 <b>장비 설정 읽기 (04_backup)</b>를 한 번 누름</td></tr>
        <tr><td>터미널이 안 열림</td><td>새로고침(Cmd/Ctrl + Shift + R) 후 다시 클릭. 그래도 안 되면 담당자에게</td></tr>
      </table>
    </div>
  </div>
  <p class="muted small">관제(장애 알림·맵)는 위쪽 <b>Zabbix 관제</b> 버튼으로 엽니다. 이 설명서는 콘솔 화면 기준입니다.</p>
  </div>`;
}

const PAGES = { overview: pageOverview, tenants: pageTenants, new: pageNew, policy: pagePolicy, deploy: pageDeploy, drift: pageDrift, backups: pageBackups, history: pageHistory, ztp: pageZtp, guide: pageGuide };
start();

// 오른쪽 위 현재 시각
(function tick() {
  const n = new Date(), p = v => String(v).padStart(2, '0');
  const el = document.getElementById('clock');
  if (el) el.textContent = `${n.getMonth() + 1}/${p(n.getDate())} ${p(n.getHours())}:${p(n.getMinutes())}:${p(n.getSeconds())}`;
  setTimeout(tick, 1000 - n.getMilliseconds());
})();

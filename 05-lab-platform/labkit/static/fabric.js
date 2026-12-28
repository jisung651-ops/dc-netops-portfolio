// labkit 포털 — 패브릭: 목록 · 상세(대시보드·구성·변경·분석·수명주기·설정)
"use strict";
// ---- 패브릭 목록
const COMPAT = {verified: ["ok", "검증됨"], untested: ["warn", "미검증"], unsupported: ["bad", "지원 안 함"]};
const vendor = img => img.startsWith("nxosv9k") ? "nxos" : img.startsWith("veos") ? "eos" : "host";
const roleImgs = r => !r ? [] : (r.images && r.images.length ? r.images : Array(r.count).fill(r.image));

async function fabricsPage(quiet) {
  const m = $("#main");
  crumb([["패브릭", "#/fabrics"], ["목록"]]);
  if (!quiet) m.innerHTML = page("패브릭", "불러오는 중");
  try {
    const [d, mon, al] = await Promise.all([api("GET", "/api/fabric"), api("GET", "/api/monitor/state").catch(() => ({})),
                                            api("GET", "/api/monitor/alerts").catch(() => [])]);
    if (!stillOn("fabrics")) return;
    S.fabs = d;
    const firing = (al || []).filter(a => a.state === "firing");
    if (!quiet && d.pnet.configured && !S.images) S.images = await api("GET", "/api/fabric/images").catch(e => ({error: e.message}));
    const img = S.images && !S.images.error ? S.images : null;
    m.innerHTML = page("패브릭", "PNETLab 위 스파인·리프 EVPN/VXLAN",
        `<button class="btn adm-only" onclick="pnetForm()">${ic("plug")}PNETLab 연결</button>` +
        (d.pnet.configured && !(S.me && S.me.fabrics) ? `<button class="btn primary" onclick="newFabric()">${ic("plus")}패브릭 만들기</button>` : "")) +
      (S.me && S.me.fabrics ? `<div class="banner info"><span>맡은 패브릭만 보입니다: <b class="mono">${esc(S.me.fabrics.join(", "))}</b>. 새 패브릭 · 멀티 사이트 배포는 관리자나 범위 없는 운영자가 합니다.</span></div>` : "") +
      (d.pnet_kicks ? `<div class="banner warn adm-only"><span>최근 24시간에 PNETLab 세션이 ${d.pnet_kicks}번 끊겨 다시 로그인했습니다. 계정 <b class="mono">${esc(d.pnet.user)}</b> 을 사람(웹)이나 다른 컨트롤러가 함께 쓰면 서로 끊고, 긴 작업이 실패할 수 있습니다. 컨트롤러 전용 계정을 쓰세요.</span><div class="acts"><button class="btn sm" onclick="pnetForm()">계정 바꾸기</button></div></div>` : "") +
      (!d.pnet.configured ? `<div class="banner info"><span>PNETLab 연결이 필요합니다${S.me && S.me.role !== "admin" ? " — 관리자가 설정합니다" : ""}.</span><div class="acts adm-only"><button class="btn sm" onclick="pnetForm()">연결</button></div></div>` : "") +
      `<div class="sec"><h2>패브릭 <span class="muted">${d.fabrics.length}</span></h2>${d.busy ? pill("info", `작업 진행 중 · ${esc((d.busy_fabrics || []).join(", "))}`) : ""}</div>
      <div class="tiles">${d.fabrics.map(f => fabTile(f, mon, firing)).join("")}${S.me && S.me.fabrics ? "" : d.pnet.configured
        ? addTile("새 패브릭", "스파인 · 리프 수와 이미지 고르기", "newFabric()")
        : S.me && S.me.role !== "admin" ? "" : addTile("PNETLab 연결", "주소와 계정 넣기", "pnetForm()")}</div>
      <div class="cols">
        <div class="card"><header><h2>${ic("cloud")}PNETLab</h2></header>${d.pnet.configured ? `<dl class="kv">
            <dt>주소</dt><dd class="mono">${esc(d.pnet.url)}</dd><dt>계정</dt><dd class="mono">${esc(d.pnet.user)}</dd>
            <dt>장비 관리자 암호</dt><dd>${d.pnet.admin_set ? pill("ok", "설정됨") : pill("bad", "없음")}</dd></dl>` : `<div class="empty">연결 안 됨</div>`}</div>
        <div class="card"><header><h2>${ic("disc")}이미지 호환성</h2><span class="muted">PNETLab 에 있는 이미지</span></header>
          ${img ? `<table><thead><tr><th>이미지</th><th>스파인</th><th>리프</th></tr></thead><tbody>${img.images.map(r =>
            `<tr><td class="mono">${esc(r.image)}</td><td>${pill(...COMPAT[r.spine])}</td><td>${pill(...COMPAT[r.leaf])}</td></tr>`).join("")}</tbody></table>
            ${img.missing.length ? `<div class="hint" style="padding:8px 14px">PNETLab 에 없는 검증 이미지 ${img.missing.length}개${tip(img.missing.map(esc).join("<br>"))}</div>` : ""}`
          : `<div class="empty">${S.images && S.images.error ? esc(S.images.error) : "연결 후 표시"}</div>`}</div>
      </div>`;
  } catch (e) { if (!quiet) fail(m, e, "패브릭"); }
}

function pnetForm() {
  drawer("PNETLab 연결", "컨트롤러 전용 계정을 권장합니다 (계정마다 열린 랩 하나)", `<form id="pf">
    <label>주소</label><input name="url" placeholder="https://192.0.2.50" required>
    <label>계정</label><input name="user" required autocomplete="off">
    <label>암호</label><input name="password" type="password" placeholder="비우면 그대로" autocomplete="new-password">
    <label>장비 관리자 암호</label><input name="admin_password" type="password" placeholder="비우면 그대로" autocomplete="new-password">
    <div class="hint">8자 이상 · 대문자 · 소문자 · 숫자 포함${tip("NX-OSv 첫 부팅 때 암호 규칙입니다.")}</div>
    <div class="hint warnline">${ic("triangle-alert")}컨트롤러 전용 PNETLab 계정을 쓰세요${tip("PNETLab 은 계정마다 세션이 하나라, 같은 계정으로 웹에 로그인하면 컨트롤러 세션이 끊깁니다.")}</div>
    <div class="err" id="pe"></div></form>`,
    `<button class="btn" onclick="closeDrawer()">취소</button><button class="btn primary" form="pf">연결 확인 후 저장</button>`);
  api("GET", "/api/fabric").then(x => { const f = $("#pf"); f.url.value = x.pnet.url; f.user.value = x.pnet.user; });
  $("#pf").onsubmit = async e => {
    e.preventDefault();
    const f = e.target;
    try { await api("POST", "/api/fabric/pnet", {url: f.url.value.trim(), user: f.user.value.trim(), password: f.password.value, admin_password: f.admin_password.value});
          S.images = null; closeDrawer(); route(); }
    catch (x) { $("#pe").textContent = x.message; }
  };
}

function imgOptions(role, pick) {
  const rows = (S.images && S.images.images) || [];
  const order = {verified: 0, untested: 1, unsupported: 2};
  return rows.slice().sort((a, b) => order[a[role]] - order[b[role]]).map(r =>
    `<option value="${esc(r.image)}" ${r.image === pick ? "selected" : ""}>${esc(r.image)} · ${COMPAT[r[role]][1]}</option>`).join("");
}

function newFabric() {
  drawer("패브릭 만들기", "주소 · AS 는 자동 계산 · 관리 주소는 노드 IP 풀에서", `<form id="ff">
    <label>이름${tip("PNETLab 랩 이름은 labkit-이름.unl 이 됩니다.")}</label><input name="name" placeholder="dc1" pattern="[a-z][a-z0-9-]{0,23}" required>
    <div class="row"><div><label>스파인 이미지</label><select name="spine_image">${imgOptions("spine", "nxosv9k-10.3.8-lite")}</select></div>
      <div><label>스파인 수</label><input name="spine_count" type="number" min="1" max="4" value="2"></div><div></div></div>
    <div class="row"><div><label>리프 이미지</label><select name="leaf_image">${imgOptions("leaf", "veos-4.29.2F")}</select></div>
      <div><label>리프 수</label><input name="leaf_count" type="number" min="1" max="8" value="2"></div>
      <div><label>리프마다 호스트</label><input name="hosts_per_leaf" type="number" min="0" max="4" value="2"></div></div>
    <div class="checks"><label><input type="checkbox" id="mix"><span>리프마다 이미지 따로 정하기</span></label></div>
    <div id="mixbox"></div>
    <div class="row"><div><label>BGW ${pill("info", "데모")}${tip("EVPN Multi-Site 경계 게이트웨이입니다. 스파인에 리프처럼 붙고, DCI 포트는 PNET 클라우드에 붙어 다른 사이트 BGW 와 이어집니다. NX-OS 만 됩니다.<br>멀티 사이트 화면의 사이트 연결에서 잇습니다.")}</label>
        <select name="bgw_count"><option value="0">없음</option><option value="1">1대</option><option value="2">2대</option></select></div>
      <div class="bgw-x"><label>BGW 이미지</label><select name="bgw_image">${bgwOptions()}</select></div>
      <div class="bgw-x"><label>사이트 번호${tip("패브릭마다 달라야 합니다. 2 이상이면 AS · 루프백 · 호스트 주소가 사이트 1 과 겹치지 않게 자동으로 정해집니다 (사이트 2 → AS 65100대 · 10.1.x · 호스트 .121부터).")}</label><input name="bgw_site" type="number" min="1" max="50" value="${nextSite()}"></div>
      <div class="bgw-x"><label>DCI 클라우드${tip("모든 사이트의 BGW 가 같은 PNET 클라우드(브리지)에 붙어야 이어집니다.")}</label><select name="bgw_dci">${[1, 2, 3, 4, 5, 6, 7, 8, 9].map(i => `<option ${i === 9 ? "selected" : ""}>pnet${i}</option>`).join("")}</select></div></div>
    <div class="checks"><label><input type="checkbox" name="mgmt" checked><span>관리망 연결${tip("장비 0번 포트를 PNETLab Cloud0 에 붙여 API 로 운영합니다.")}</span></label></div>
    <label>초기 테넌트 · YAML${tip("테넌트는 만든 뒤 테넌트 탭에서 바꿀 수 있습니다.")}</label><textarea name="tenants_yaml">${esc(TENANT_DEFAULT)}</textarea>
    <div class="err" id="fe"></div></form>`,
    `<button class="btn" onclick="closeDrawer()">취소</button><button class="btn primary" form="ff">저장하고 계획 보기</button>`, true);
  const f = $("#ff");
  const mix = () => {
    const n = +f.leaf_count.value || 0;
    $("#mixbox").innerHTML = $("#mix").checked ? `<div class="row">${Array.from({length: n}, (_, i) =>
      `<div><label>leaf-${i + 1}</label><select class="li">${imgOptions("leaf", f.leaf_image.value)}</select></div>`).join("")}</div>` : "";
  };
  $("#mix").onchange = mix; f.leaf_count.oninput = mix;
  const bg = () => $$(".bgw-x", f).forEach(x => x.style.visibility = +f.bgw_count.value ? "visible" : "hidden");
  f.bgw_count.onchange = bg; bg();
  f.onsubmit = async e => {
    e.preventDefault();
    const b = Object.fromEntries(new FormData(f).entries());
    b.mgmt = f.mgmt.checked;
    if ($("#mix").checked) b.leaf_images = $$(".li", f).map(x => x.value);
    try { const r = await api("POST", "/api/fabric", b); closeDrawer(); location.hash = `#/fabrics/${r.name}/config`; }   // 계획을 보고 짓기
    catch (x) { $("#fe").textContent = x.message; }
  };
}
const ROLE_KO = {spine: "스파인", leaf: "리프", bgw: "BGW (데모)"};
function bgwOptions() {
  const rows = ((S.images && S.images.images) || []).filter(r => r.image.startsWith("nxosv9k-"));
  return rows.map(r => `<option value="${esc(r.image)}">${esc(r.image)} · 검증 전</option>`).join("") || `<option value="">NX-OS 이미지 없음</option>`;
}
function nextSite() {           // 이미 쓰는 사이트 번호 다음
  const used = ((S.fabs && S.fabs.fabrics) || []).map(f => f.site_id || 0);
  return Math.max(0, ...used) + 1;
}
const TENANT_DEFAULT = `- name: BLUE
  l3vni: 50001
  l3vlan: 3901
  vlans:
    - {id: 10, vni: 10010, gateway: 192.168.10.1/24}
    - {id: 20, vni: 10020, gateway: 192.168.20.1/24}`;

// ---- 패브릭 상세
// 1단은 일의 흐름으로 묶고(Juniper Apstra 블루프린트: 대시보드 → 구성 → 변경 대기 → 분석 → 이력), 2단은 보조 탭(PatternFly secondary tabs).
// 장비를 누르면 오른쪽 서랍(PatternFly primary-detail), 지우기 같은 동작은 설정 탭의 위험 구역(GitHub 저장소 설정)
const FGROUPS = [
  ["dash", "대시보드", [["overview", "대시보드"]]],
  ["build", "구성", [["tenants", "테넌트"], ["interfaces", "인터페이스"], ["freeform", "자유 설정"], ["resources", "자원"]]],
  ["change", "변경", [["requests", "변경 요청"], ["history", "변경 이력"], ["delta", "전후 비교"], ["backups", "백업"]]],
  ["analyze", "분석", [["endpoints", "엔드포인트"], ["path", "경로 분석"], ["cli", "명령 · 검색"], ["capture", "패킷 캡처"], ["compliance", "준수"], ["logs", "로그"]]],
  ["life", "수명주기", [["images", "이미지 · 교체"], ["baseline", "랩 초기화"]]],
  ["settings", "설정", [["config", "설정"]]],
];
const TABS = FGROUPS.flatMap(g => g[2]);
const GICON = {dash: "layout-dashboard", build: "layers", change: "git-compare", analyze: "scan-search", life: "disc", settings: "settings"};
const groupOf = tab => FGROUPS.find(g => g[2].some(t => t[0] === tab)) || FGROUPS[0];
const QUIET_SKIP = new Set(["tenants", "config", "logs", "requests", "interfaces", "endpoints", "delta", "path", "freeform", "images"]);   // 편집 · 선택 중에는 다시 그리지 않음
S.ftab = S.ftab || {};

function fabStatus(name, f, mon, alerts) {
  // 머리글 상태 줄: 장비 · 준수 · 경보 · 대기 요청 (Apstra 의 Uncommitted 색 표시처럼 할 일이 있으면 색)
  const ds = (mon && mon.devices) || {}, comp = (mon && mon.compliance && mon.compliance.devices) || {};
  const n = f.devices.length, okN = f.devices.filter(d => devHealth(ds[d.name])[0] === "ok").length;
  const cN = Object.values(comp).filter(c => c.ok).length, cAll = Object.keys(comp).length;
  const fire = (alerts || []).filter(a => a.state === "firing" && (a.labels || {}).fabric === name).length;
  const out = [];
  if (f.built === false) out.push(pill("info plain", "짓기 전"));
  else if (f.mgmt && mon) out.push(pill(okN === n ? "ok" : "bad", `장비 ${okN}/${n} 정상`));
  if (cAll) out.push(`<a href="#/fabrics/${esc(name)}/compliance">${pill(cN === cAll ? "ok" : "warn", cN === cAll ? "준수" : `차이 ${cAll - cN}대`)}</a>`);
  if (alerts) out.push(`<a href="#/alerts">${pill(fire ? "bad" : "ok", `경보 ${fire}`)}</a>`);
  if (f.pending_requests) out.push(`<a href="#/fabrics/${esc(name)}/requests">${pill("warn", `승인 대기 ${f.pending_requests}`)}</a>`);
  return out.join(" ");
}

function menuToggle(btn) {
  const m = btn.closest(".menu"), open = m.classList.contains("open");
  $$(".menu.open").forEach(x => x.classList.remove("open"));
  if (!open) m.classList.add("open");
}
document.addEventListener("click", e => { if (!e.target.closest(".menu")) $$(".menu.open").forEach(x => x.classList.remove("open")); });

async function fabricPage(name, tab, quiet) {
  const m = $("#main");
  crumb([["패브릭", "#/fabrics"], [name]]);
  if (quiet === true && QUIET_SKIP.has(tab)) return;
  // 늦게 끝난 앞 화면(예: 장비가 느린 대시보드 /live)이 새 탭을 오류로 덮지 않게 그릴 때마다 세대 번호
  const gen = S.fgen = (S.fgen || 0) + 1, stale = () => gen !== S.fgen;
  if (!quiet) m.innerHTML = page(name, "불러오는 중");
  try {
    const [f, list, monAll, alerts] = await Promise.all([api("GET", `/api/fabric/${name}`), api("GET", "/api/fabric"),
      api("GET", "/api/monitor/state").catch(() => ({})), api("GET", "/api/monitor/alerts").catch(() => null)]);
    if (stale()) return;
    S.fab[name] = f;
    if (!S.staged[name]) S.staged[name] = clone(f.tenants);
    const busy = (list.busy_fabrics || []).includes(name) || !!list.busy_multi, pend = pendingCount(name), g = groupOf(tab), q = `'${esc(name)}'`;
    (S.ftab[name] = S.ftab[name] || {})[g[0]] = tab;
    const dis = c => c || f.built === false ? "disabled" : "";        // 짓기 전에는 장비에 붙는 단추를 끔
    const acts = `<button class="btn primary" onclick="fabJob(${q},'verify')" ${dis(busy)} title="언더레이 · 오버레이 · 테넌트 · 호스트 ping 확인">${ic("circle-check")}검증</button>
      <button class="btn" onclick="fabJob(${q},'check')" ${dis(busy || !f.mgmt)} title="의도와 running-config 줄 단위 비교">${ic("file-check")}준수 점검</button>
      <div class="menu"><button class="btn" onclick="menuToggle(this)" ${busy ? "disabled" : ""}>작업${ic("chevron-down")}</button><div class="menu-pop">
        <button onclick="fabJob(${q},'backup')" ${dis(!f.mgmt)}>설정 백업<span>지금 running-config 저장</span></button>
        <button onclick="fabTech(${q})" ${dis(!f.mgmt)}>기술 지원 묶음<span>show 결과 · 기록을 한 파일로</span></button>
        <button onclick="fabPush(${q})" ${dis(false)}>설정 다시 적용<span>랩 · Day-0 는 두고 언더레이부터</span></button>
        <hr><a href="#/fabrics/${esc(name)}/config">다시 만들기 · 삭제 …</a></div></div>`;
    const meta = `<span class="status">${fabStatus(name, f, monAll[name], alerts)}${busy ? " " + pill("info", "작업 진행 중") : ""}</span>
      <span class="faint">labkit-${esc(name)}.unl · 장비 ${f.devices.length} · 호스트 ${f.hosts.length} · ${f.mgmt ? `관리망 <span class="mono">${esc(f.mgmt.net)}</span>` : "관리망 없음 (콘솔만)"}</span>`;
    const badge = k => k === "build" && pend ? ` ${pill("warn plain", `변경 ${pend}`)}` : k === "change" && f.pending_requests ? ` ${pill("warn plain", f.pending_requests)}` : "";
    const first = gr => (S.ftab[name] || {})[gr[0]] || gr[2][0][0];
    const tabs = `<div class="tabs">${FGROUPS.map(gr => `<a href="#/fabrics/${esc(name)}/${first(gr)}" class="${gr[0] === g[0] ? "on" : ""}${gr[0] === "settings" ? " end" : ""}">${ic(GICON[gr[0]])}${gr[1]}${badge(gr[0])}</a>`).join("")}</div>` +
      (g[2].length > 1 ? `<div class="subtabs">${g[2].map(([k, t]) => `<a href="#/fabrics/${esc(name)}/${k}" class="${k === tab ? "on" : ""}">${t}${
        k === "tenants" ? `<span class="n">${f.tenants.length}</span>` : ""}${k === "requests" && f.pending_requests ? `<span class="n warn">${f.pending_requests}</span>` : ""}</a>`).join("")}</div>` : "");
    const body = {overview: fabOverview, tenants: fabTenants, interfaces: fabInterfaces, endpoints: fabEndpoints, path: fabPath, cli: fabCli, capture: fabCapture, freeform: fabFreeform, resources: fabResources, images: fabImages, baseline: fabBaseline, delta: fabDelta, requests: fabRequests, compliance: fabCompliance, logs: fabLogs, backups: fabBackups, history: fabHistory, config: fabConfig}[tab] || fabOverview;
    const fl = list.fabrics.find(x => x.name === name), [bg, bi] = fl ? fabBadge(fl) : ["g-nx", "router"];
    m.innerHTML = page(name, meta, acts).replace('<div class="ph"><div>', `<div class="ph"><div style="display:flex;gap:1rem;align-items:center"><div class="badge ${bg}">${ic(bi)}</div><div>`).replace("</div><div class=\"acts\">", "</div></div><div class=\"acts\">") + tabs + `<div id="tab"></div>`;
    await body(name, f, busy, {mon: monAll[name] || null, alerts, stale});
  } catch (e) { if (!quiet && !stale()) fail(m, e, name); }
}

function fmtBps(v) { if (v == null) return "-"; return v >= 1e9 ? (v / 1e9).toFixed(1) + "G" : v >= 1e6 ? (v / 1e6).toFixed(1) + "M" : v >= 1e3 ? Math.round(v / 1e3) + "k" : Math.round(v) + ""; }
function topoSvg(f, mon, live) {
  const ds = (mon && mon.devices) || {};
  const sp = f.devices.filter(d => d.role === "spine"), lf = f.devices.filter(d => d.role === "leaf" || d.role === "bgw");   // BGW 는 리프 줄 오른쪽
  const W = Math.max(720, Math.max(lf.length, sp.length) * 200, f.hosts.length * 96), bw = 168, bh = 60;
  const xs = (n, i, w) => (W / n) * (i + .5) - w / 2;
  const pos = {};
  sp.forEach((d, i) => pos[d.name] = [xs(sp.length, i, bw), 20]);
  lf.forEach((d, i) => pos[d.name] = [xs(lf.length, i, bw), 165]);
  // 호스트는 자기 리프 아래에 모아서 (BGW 처럼 호스트 없는 장비 아래로 줄이 건너가지 않게)
  const byLeaf = {};
  f.hosts.forEach(h => (byLeaf[h.leaf] = byLeaf[h.leaf] || []).push(h));
  Object.entries(byLeaf).forEach(([ln, hs]) => { const c = pos[ln] ? pos[ln][0] + bw / 2 : W / 2, step = Math.min(96, (W / lf.length) / hs.length);
    hs.forEach((h, i) => pos[h.name] = [c + (i - (hs.length - 1) / 2) * step - 40, 300]); });
  const kind = d => d.platform.startsWith("Cisco") ? "nxos" : d.platform.startsWith("Arista") ? "eos" : "host";
  let s = "";
  const lv = (live && live.devices) || {};
  lf.forEach(d => d.links.forEach(l => { const a = pos[d.name], b = pos[l.peer];
    const li = ((lv[d.name] || {}).ifaces || {})[l.if], i = li || ((ds[d.name] || {}).ifaces || {})[l.if];
    if (!b) return;
    const bps = li && li.in != null && li.out != null ? Math.max(li.in, li.out) : null;
    const cls = !i ? "" : !i.up ? "down" : bps == null ? "up" : bps > 5e8 ? "up hot" : bps < 1e4 ? "up idle" : "up";
    const w = i && i.up && bps != null ? (1.4 + Math.min(4.5, Math.log10(Math.max(bps, 1)) / 1.8)).toFixed(1) : "";
    const x1 = a[0] + bw/2, y1 = a[1], x2 = b[0] + bw/2, y2 = b[1] + bh, mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    s += `<line class="${cls}" ${w ? `style="stroke-width:${w}"` : ""} x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"><title>${esc(d.name)} ${esc(l.if)} ↔ ${esc(l.peer)} ${esc(l.peer_if)}${i ? (i.up ? " · up" : " · down") : ""}${bps != null ? ` · 받음 ${fmtBps(i.in)} 보냄 ${fmtBps(i.out)} (${i.src === "gnmi" ? "gNMI" : "API"})` : ""}</title></line>`;
    if (bps != null && i.up) s += `<rect class="rbg" x="${mx - 34}" y="${my - 7}" width="68" height="13" rx="3"/><text class="rate" x="${mx}" y="${my + 3}" text-anchor="middle">↓${fmtBps(i.in)} ↑${fmtBps(i.out)}</text>`;
  }));
  f.hosts.forEach(h => { const a = pos[h.name], b = pos[h.leaf]; s += `<line class="h" x1="${a[0] + 40}" y1="${a[1]}" x2="${b[0] + bw/2}" y2="${b[1] + bh}"/>`; });
  f.devices.forEach(d => { const [x, y] = pos[d.name], k = kind(d), h = devHealth(ds[d.name])[0];
    s += `<g class="dev" tabindex="0" role="button" aria-label="${esc(d.name)} 상세" onclick="devDrawer('${esc(f.name)}','${esc(d.name)}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.onclick()}"><title>${esc(d.name)} · 눌러서 상세</title><rect class="node ${k} h-${h}" x="${x}" y="${y}" width="${bw}" height="${bh}" rx="4"/>${h ? `<circle class="hd h-${h}" cx="${x + bw - 12}" cy="${y + 12}" r="4"/>` : ""}<rect class="bar ${k}" x="${x}" y="${y}" width="4" height="${bh}" rx="1"/>
      <text class="lbl" x="${x + 12}" y="${y + 18}">${esc(d.name)}${d.role === "bgw" ? ` <tspan class="k">BGW 데모</tspan>` : ""}</text><text class="sm" x="${x + 12}" y="${y + 34}"><tspan class="k">lo0</tspan> ${esc(d.lo0)} · AS${d.asn}</text>${d.mgmt ? `<text class="sm" x="${x + 12}" y="${y + 49}"><tspan class="k">관리</tspan> ${esc(d.mgmt)}</text>` : ""}</g>`; });
  f.hosts.forEach(h => { const [x, y] = pos[h.name];
    s += `<g><rect class="node host" x="${x}" y="${y}" width="80" height="38" rx="4"/><text class="lbl" x="${x + 8}" y="${y + 15}">${esc(h.name)}</text>
      <text class="sm" x="${x + 8}" y="${y + 29}">VLAN ${h.vlan}</text></g>`; });
  const v = S.topoView[f.name], vb = v && v.full === W ? v.box.join(" ") : `0 0 ${W} 350`;
  requestAnimationFrame(() => topoInit(f.name));
  return `<svg class="topo" tabindex="0" aria-label="토폴로지 · + − 확대 축소, 0 맞춤, 화살표 이동" data-fab="${esc(f.name)}" data-w="${W}" viewBox="${vb}" preserveAspectRatio="xMidYMin meet">${s}</svg>`;
}

// 토폴로지 확대 · 이동 · 맞춤. 보기 상태는 패브릭마다 기억해 저절로 새로 고쳐도 그대로.
// 끌어서 이동, Ctrl(⌘)+휠 확대 (그냥 휠은 화면 스크롤), 그림에 초점이 있을 때 + − 0 · 화살표
S.topoView = {};
function topoSvgOf(name) { return $$("svg.topo").find(x => x.dataset.fab === name); }
function topoSet(name, x, y, w) {
  const svg = topoSvgOf(name); if (!svg) return;
  const W = +svg.dataset.w, H = 350;
  w = Math.min(Math.max(w, W / 5), W * 1.6);
  const h = w * H / W;
  x = Math.min(Math.max(x, -w * .6), W - w * .4); y = Math.min(Math.max(y, -h * .6), H - h * .4);
  svg.setAttribute("viewBox", `${x} ${y} ${w} ${h}`);
  S.topoView[name] = {full: W, box: [x, y, w, h]};
  const zl = svg.parentElement.querySelector(".topo-zoom"); if (zl) zl.textContent = `${Math.round(W / w * 100)}%`;
}
function topoZoom(name, k, cx, cy) {
  const svg = topoSvgOf(name); if (!svg) return;
  const b = svg.viewBox.baseVal, px = cx ?? b.x + b.width / 2, py = cy ?? b.y + b.height / 2;
  topoSet(name, px - (px - b.x) / k, py - (py - b.y) / k, b.width / k);
}
function topoFit(name) {
  const svg = topoSvgOf(name); if (!svg) return;
  delete S.topoView[name];
  svg.setAttribute("viewBox", `0 0 ${svg.dataset.w} 350`);
  const zl = svg.parentElement.querySelector(".topo-zoom"); if (zl) zl.textContent = "100%";
}
function topoInit(name) {
  const svg = topoSvgOf(name);
  if (!svg || svg._lk) return;
  svg._lk = true;
  const zl = svg.parentElement.querySelector(".topo-zoom"), b0 = svg.viewBox.baseVal;
  if (zl) zl.textContent = `${Math.round(+svg.dataset.w / b0.width * 100)}%`;
  const pt = e => { const r = svg.getBoundingClientRect(), b = svg.viewBox.baseVal, k = b.width / r.width;
    return [b.x + (e.clientX - r.left) * k, b.y + (e.clientY - r.top) * k, k]; };
  svg.addEventListener("wheel", e => {
    if (!e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    const [x, y] = pt(e); topoZoom(name, e.deltaY < 0 ? 1.15 : 1 / 1.15, x, y);
  }, {passive: false});
  let drag = null;
  svg.addEventListener("pointerdown", e => {
    if (e.button !== 0) return;
    const b = svg.viewBox.baseVal;
    drag = {x: e.clientX, y: e.clientY, bx: b.x, by: b.y, k: pt(e)[2], moved: false, id: e.pointerId};
  });
  svg.addEventListener("pointermove", e => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 5) return;
    if (!drag.moved) { drag.moved = true; svg.setPointerCapture(drag.id); svg.classList.add("panning"); }
    const b = svg.viewBox.baseVal;
    topoSet(name, drag.bx - dx * drag.k, drag.by - dy * drag.k, b.width);
  });
  const end = () => { if (drag && drag.moved) { svg._dragged = true; setTimeout(() => { svg._dragged = false; }, 0); } drag = null; svg.classList.remove("panning"); };
  svg.addEventListener("pointerup", end);
  svg.addEventListener("pointercancel", end);
  svg.addEventListener("click", e => { if (svg._dragged) { e.stopPropagation(); e.preventDefault(); } }, true);   // 끌기 끝을 장비 누름으로 치지 않음
  svg.addEventListener("keydown", e => {
    if (e.target !== svg) return;                           // 장비에 초점이 있으면 장비 쪽 (Enter · Space)
    const b = svg.viewBox.baseVal, st = b.width / 8;
    const act = {"+": () => topoZoom(name, 1.2), "=": () => topoZoom(name, 1.2), "-": () => topoZoom(name, 1 / 1.2), "0": () => topoFit(name),
                 ArrowLeft: () => topoSet(name, b.x - st, b.y, b.width), ArrowRight: () => topoSet(name, b.x + st, b.y, b.width),
                 ArrowUp: () => topoSet(name, b.x, b.y - st, b.width), ArrowDown: () => topoSet(name, b.x, b.y + st, b.width)}[e.key];
    if (act) { e.preventDefault(); act(); }
  });
}
const topoTools = name => { const q = `'${esc(name)}'`;
  return `<div class="topo-tools"><button class="btn sm ghost" title="축소 (−)" aria-label="축소" onclick="topoZoom(${q},1/1.2)">${ic("minus")}</button><span class="topo-zoom mono">100%</span><button class="btn sm ghost" title="확대 (+)" aria-label="확대" onclick="topoZoom(${q},1.2)">${ic("plus")}</button><button class="btn sm ghost" title="맞춤 (0)" aria-label="맞춤" onclick="topoFit(${q})">${ic("maximize")}</button></div>`; };

async function fabOverview(name, f, busy, ctx = {}) {
  const [live, hist] = await Promise.all([f.mgmt ? api("GET", `/api/fabric/${name}/live`).catch(() => null) : null,
                                          api("GET", `/api/fabric/${name}/history`).catch(() => [])]);
  if (ctx.stale && ctx.stale()) return;                 // 장비가 느려 /live 가 늦는 사이 다른 탭으로 옮겼음
  const mon = ctx.mon || null, ds = (mon && mon.devices) || {};
  const comp = (mon && mon.compliance && mon.compliance.devices) || {};
  const sum = (fn) => f.devices.reduce((a, d) => { const v = fn(ds[d.name] || {}); return [a[0] + v[0], a[1] + v[1]]; }, [0, 0]);
  const cnt = o => { const v = Object.values(o || {}); return [v.filter(x => x === true || x === "Established" || (x && x.up)).length, v.length]; };
  const bgp = sum(st => { const a = cnt(st.bgp), b = cnt(st.evpn); return [a[0] + b[0], a[1] + b[1]]; });
  const vt = sum(st => st.vteps ? [st.vteps.got.length, st.vteps.want] : [0, 0]);
  const eps = live && live.endpoints && live.endpoints.active != null ? live.endpoints.active : null;
  const okN = f.devices.filter(d => devHealth(ds[d.name])[0] === "ok").length, cN = Object.values(comp).filter(c => c.ok).length;
  const fire = (ctx.alerts || []).filter(a => a.state === "firing" && (a.labels || {}).fabric === name);
  const kpi = (k, v, sub, bad) => `<div class="kpi"><div class="k">${k}</div><div class="v" ${bad ? 'style="color:var(--bad)"' : ""}>${v}${sub ? ` <small>${sub}</small>` : ""}</div></div>`;
  const ACT = {"tenant.apply": "의도 적용", check: "준수 점검", backup: "백업", "backup.auto": "설정 변경 감지", remediate: "의도대로 맞춤", image: "이미지 바꾸기", rma: "장비 교체", "baseline.save": "기준점 저장", "baseline.reset": "랩 초기화", "baseline.delete": "기준점 지우기"};
  const recent = (hist || []).filter(h => h.action !== "check").slice(0, 6);
  const unbuilt = f.built === false ? `<div class="banner info"><span>${ic("circle-help")} 아직 PNETLab 에 짓지 않은 패브릭입니다. 계획을 확인하고 짓기를 누르면 장비가 켜지고 관제가 시작됩니다.</span>
      <span class="acts"><a class="btn sm primary" href="#/fabrics/${esc(name)}/config">${ic("play")}계획 보고 짓기</a></span></div>` : "";
  $("#tab").innerHTML = unbuilt + (f.mgmt && mon ? `<div class="kpis">
      ${kpi("장비", `${okN}<small>/${f.devices.length}</small>`, "정상", okN < f.devices.length)}
      ${kpi("BGP 세션", `${bgp[0]}<small>/${bgp[1]}</small>`, "IPv4 + EVPN", bgp[0] < bgp[1])}
      ${kpi("원격 VTEP", `${vt[0]}<small>/${vt[1]}</small>`, "", vt[0] < vt[1])}
      ${kpi("엔드포인트", eps == null ? "-" : eps, "보이는 MAC")}
      ${kpi("준수", `${cN}<small>/${Object.keys(comp).length || "-"}</small>`, "5분마다", Object.keys(comp).length && cN < Object.keys(comp).length)}
      ${kpi("경보", fire.length, "발생 중", fire.length > 0)}</div>` : "") +
    `<div class="dash">
      <div class="card"><header><h2>토폴로지${tip("<b>lo0</b> 패브릭 안 루프백, 라우터 ID 입니다.<br><b>관리</b> 장비 관리 포트입니다. PNET 클라우드 pnet0 으로 컨트롤러와 같은 망에 붙어 API · 수집 · syslog 가 이 주소로 갑니다.<br>장비를 누르면 상세가 열립니다.<br><b>보기</b> 끌어서 이동 · Ctrl(⌘)+휠 확대 · 오른쪽 위 단추. 그림을 고른 뒤 + − 0 · 화살표, Tab 으로 장비를 고르고 Enter.")} ${mon ? `<span class="muted">${ago(mon.time)} 수집</span>` : ""}</h2><div class="legend">${live && live.time ? `<span class="muted">링크 굵기 사용률 · ${live.gnmi ? "gNMI 10초" : "API 30초"}</span>` : ""}<span><i style="background:#3b82c4"></i>Cisco NX-OS</span><span><i style="background:#2f9e6e"></i>Arista EOS</span><span><i style="background:var(--faint)"></i>호스트</span></div></header>
        <div class="topo-box">${topoTools(name)}${topoSvg(f, mon, live)}</div></div>
      <div class="side">
        <div class="card"><header><h2>경보</h2><a href="#/alerts">전체</a></header>${fire.length ? `<table><tbody>${fire.map(a => `<tr><td>${sevPill((a.labels || {}).severity)}</td><td>${esc(ALERT[(a.labels || {}).alertname] || (a.labels || {}).alertname)}<div class="faint mono">${esc([(a.labels || {}).device, (a.labels || {}).ifname].filter(Boolean).join(" "))}</div></td></tr>`).join("")}</tbody></table>` : `<div class="empty">발생 중인 경보 없음</div>`}</div>
        <div class="card"><header><h2>최근 변경</h2><a href="#/fabrics/${esc(name)}/history">이력</a></header>${recent.length ? `<table><tbody>${recent.map(h => `<tr><td class="mono faint" style="white-space:nowrap">${esc((h.time || "").slice(5, 16))}</td><td>${esc(ACT[h.action] || h.action)}${h.who ? `<div class="faint">${esc(h.who)}</div>` : ""}</td><td class="r">${h.result === "failed" ? pill("bad", "실패") : h.delta && h.delta.bad ? pill("warn", "전후 ⚠") : pill("ok", "완료")}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">기록 없음</div>`}</div>
      </div></div>
    <div class="card"><header><h2>인벤토리</h2><span class="muted">${f.devices.length}대</span></header><table><thead><tr><th>장비</th><th>상태</th><th>역할</th><th>플랫폼 · 이미지</th><th>ASN</th><th>Loopback0</th><th>VTEP</th><th>관리 주소</th><th class="r">BGP</th><th class="r">EVPN</th><th class="r">VTEP</th><th class="r">CPU</th><th class="r">메모리</th><th>준수</th><th></th></tr></thead><tbody>
      ${f.devices.map(d => { const st = ds[d.name], h = devHealth(st), c = comp[d.name];
        return `<tr class="click" onclick="devDrawer('${esc(name)}','${esc(d.name)}')"><td><b>${esc(d.name)}</b></td><td>${f.mgmt ? pill(...h) : `<span class="faint">-</span>`}${st && st.error ? `<div class="faint" title="${esc(st.error)}" style="max-width:160px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(st.error)}</div>` : ""}</td>
        <td style="white-space:nowrap">${ROLE_KO[d.role] || d.role}</td><td style="white-space:nowrap">${esc(d.platform)}<div class="faint mono">${esc(d.image)}</div></td>
        <td class="mono">${d.asn}</td><td class="mono">${esc(d.lo0)}</td><td class="mono">${esc(d.vtep || "-")}</td>
        <td class="mono">${d.mgmt ? `<a href="https://${esc(d.mgmt)}/" target="_blank" rel="noopener" onclick="event.stopPropagation()">${esc(d.mgmt)}</a>` : `<span class="faint">-</span>`}</td>
        <td class="r mono">${st ? upOf(st.bgp) : ""}</td><td class="r mono">${st ? upOf(st.evpn) : ""}</td>
        <td class="r mono">${st && st.vteps ? `${st.vteps.got.length}/${st.vteps.want}` : ""}</td>
        <td class="r mono">${st && st.cpu != null ? st.cpu + "%" : ""}</td><td class="r mono">${st && st.mem != null ? st.mem + "%" : ""}</td>
        <td>${c ? (c.ok ? pill("ok", "준수") : pill("warn", "차이")) : `<span class="faint">-</span>`}</td>
        <td class="r">${f.built !== false ? termBtn("dev", d.name, name) : ""}</td></tr>`; }).join("")}</tbody></table></div>
    <div class="cols">
      <div class="card"><header><h2>패브릭 링크</h2></header><table><thead><tr><th>리프</th><th>주소</th><th>스파인</th></tr></thead><tbody>
        ${f.devices.filter(d => d.role !== "spine").flatMap(d => d.links.map(l => `<tr><td class="mono">${esc(d.name)} ${esc(l.if)}</td><td class="mono">${esc(l.ip)}/31</td><td class="mono">${esc(l.peer)} ${esc(l.peer_if)}</td></tr>`)).join("")}</tbody></table></div>
      <div class="card"><header><h2>호스트</h2></header>${f.hosts.length ? `<table><thead><tr><th>호스트</th><th>리프 포트</th><th>테넌트</th><th>VLAN</th><th>주소</th><th></th></tr></thead><tbody>
        ${f.hosts.map(h => `<tr><td>${esc(h.name)}</td><td class="mono">${esc(h.leaf)} ${esc(h.if)}</td><td>${esc(h.tenant)}</td><td class="mono">${h.vlan}</td><td class="mono">${esc(h.ip)}</td><td class="r">${f.built !== false ? termBtn("dev", h.name, name) : ""}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">없음</div>`}</div>
    </div>`;
}

async function devDrawer(name, dn) {
  const f = S.fab[name], d = f.devices.find(x => x.name === dn);
  const [live, logs, eps] = await Promise.all([api("GET", `/api/fabric/${name}/live`).catch(() => ({devices: {}})),
    api("GET", `/api/monitor/logs?fabric=${encodeURIComponent(name)}&device=${encodeURIComponent(dn)}&sev=6&limit=40`).catch(() => []),
    d.role === "leaf" ? api("GET", `/api/fabric/${name}/endpoints?q=${encodeURIComponent(dn)}`).catch(() => ({endpoints: []})) : {endpoints: []}]);
  const x = live.devices[dn] || {}, peers = [...Object.entries(x.bgp || {}).map(([ip, p]) => ["IPv4", ip, p]), ...Object.entries(x.evpn || {}).map(([ip, p]) => ["EVPN", ip, p])];
  const myEps = (eps.endpoints || []).filter(e => e.leaf === dn);
  drawer(dn, `${esc(d.platform)} · ${esc(d.image)} · AS${d.asn} · ${esc(d.mgmt || "")}`,
    `<div class="cols"><div class="card"><header><h2>상태</h2></header><table><tbody>
      <tr><td>API</td><td>${x.up ? pill("ok", "응답") : pill("bad", "응답 없음")}${x.error ? `<div class="faint">${esc(x.error)}</div>` : ""}</td></tr>
      <tr><td>CPU · 메모리</td><td class="mono">${x.cpu ?? "-"}% · ${x.mem ?? "-"}%</td></tr>
      ${x.vteps ? `<tr><td>원격 VTEP</td><td class="mono">${x.vteps.got.length}/${x.vteps.want} ${esc(x.vteps.got.join(", "))}</td></tr>` : ""}
      ${d.role === "leaf" ? `<tr><td>엔드포인트</td><td class="mono">${myEps.filter(e => e.active).length}</td></tr>` : ""}</tbody></table></div>
      <div class="card"><header><h2>BGP</h2></header><table><thead><tr><th>종류</th><th>이웃</th><th>장비</th><th>상태</th></tr></thead><tbody>
      ${peers.map(([k, ip, p]) => `<tr><td>${k}</td><td class="mono">${esc(ip)}</td><td>${esc(p.peer)}</td><td>${p.up ? pill("ok", "Established") : pill("bad", esc(p.state))}</td></tr>`).join("") || `<tr><td colspan="4" class="faint">없음</td></tr>`}</tbody></table></div></div>
    <div class="card"><header><h2>포트</h2><span class="muted">${live.gnmi ? "gNMI" : "API"} 사용률</span></header><table><thead><tr><th>포트</th><th>연결</th><th>상태</th><th class="r">받음</th><th class="r">보냄</th></tr></thead><tbody>
      ${Object.entries(x.ifaces || {}).map(([n, i]) => `<tr><td class="mono">${esc(n)}</td><td>${esc(i.kind === "fabric" ? i.peer : "host " + i.peer)}</td><td>${i.up ? pill("ok", "up") : pill("bad", "down")}</td><td class="r mono">${fmtBps(i.in)}</td><td class="r mono">${fmtBps(i.out)}</td></tr>`).join("")}</tbody></table></div>
    ${myEps.length ? `<div class="card"><header><h2>엔드포인트</h2></header><table><tbody>${myEps.map(e => `<tr><td class="mono">${esc(e.port)}</td><td class="mono">${esc(e.mac)}</td><td class="mono">${esc(e.ips.join(", "))}</td><td>${esc(e.tenant)} · VLAN ${e.vlan}</td><td>${e.active ? pill("ok", "보임") : pill("", "안 보임")}</td></tr>`).join("")}</tbody></table></div>` : ""}
    <div class="card"><header><h2>최근 로그</h2></header>${(lg => lg.length ? `<pre class="code" style="max-height:220px">${lg.map(l => esc(`${tsOf(l.time)}  ${(l.msg || "").replace(/^\d{4} \w{3} +\d+ [\d:.]+ \w+: /, "")}`)).join("\n")}</pre>` : `<div class="empty">없음</div>`)(logs.filter(l => !/on nginx|VSHD_SYSLOG_CONFIG/.test(l.msg || "")))}</div>`,
    `<a class="btn" href="#/fabrics/${esc(name)}/interfaces" onclick="S.ifDev['${esc(name)}']='${esc(dn)}';closeDrawer()">인터페이스</a><button class="btn" onclick="closeDrawer()">닫기</button>`, true);
}

// 테넌트: 변경을 모아 두고(staged) 미리 보기 → 적용
function pendingCount(name) {
  const f = S.fab[name], st = S.staged[name];
  if (!f || !st) return 0;
  return tenantChanges(f.tenants, st).length;
}
function tenantChanges(cur, st) {
  const out = [], o = Object.fromEntries(cur.map(t => [t.name, t])), n = Object.fromEntries(st.map(t => [t.name, t]));
  for (const k in n) if (!o[k]) out.push(["add", k]);
  for (const k in o) if (!n[k]) out.push(["del", k]);
  for (const k in n) if (o[k]) {
    const ov = Object.fromEntries((o[k].vlans || []).map(v => [v.id, v])), nv = Object.fromEntries((n[k].vlans || []).map(v => [v.id, v]));
    for (const i in nv) if (!ov[i]) out.push(["add", `${k} VLAN ${i}`]); else if (ov[i].vni != nv[i].vni || ov[i].gateway !== nv[i].gateway) out.push(["mod", `${k} VLAN ${i}`]);
    for (const i in ov) if (!nv[i]) out.push(["del", `${k} VLAN ${i}`]);
  }
  return out;
}
function vlanState(name, t, v) {
  const cur = (S.fab[name].tenants.find(x => x.name === t.name) || {vlans: []}).vlans.find(x => x.id === v.id);
  if (!cur) return pill("info", "추가 예정");
  if (cur.vni != v.vni || cur.gateway !== v.gateway) return pill("warn", "변경 예정");
  return pill("ok", "적용됨");
}

async function fabTenants(name, f, busy) {
  const st = S.staged[name], ch = tenantChanges(f.tenants, st);
  const gone = f.tenants.filter(t => !st.find(x => x.name === t.name));
  const hostsOf = (vid) => f.hosts.filter(h => h.vlan === vid).length;
  $("#tab").innerHTML = (ch.length ? `<div class="banner warn"><span>적용 안 된 변경 ${ch.length}건 · ${ch.map(([k, t]) => `${{add: "+", del: "−", mod: "~"}[k]} ${esc(t)}`).join(", ")}</span>
      <div class="acts"><button class="btn sm" onclick="discardTenants('${esc(name)}')">버리기</button>
      <button class="btn sm primary" onclick="previewTenants('${esc(name)}')" ${busy || !f.mgmt ? "disabled" : ""}>변경 미리 보기</button></div></div>` : "") +
    (!f.mgmt ? `<div class="banner info"><span>관리망이 없는 패브릭은 테넌트 정책을 쓸 수 없습니다. 관리망을 켜고 다시 만드세요.</span></div>` : "") +
    `<div class="card"><header><h2>테넌트${tip("VNI · 게이트웨이를 바꾼 VLAN 은 지우고 다시 넣습니다.<br>L3 VNI 를 바꾸려면 테넌트를 지우고 새로 만듭니다.<br>호스트는 VLAN 순서대로 다시 배치됩니다.")} <span class="muted">${st.length}</span></h2><span><button class="btn sm" onclick="importScan('${esc(name)}')" ${busy || !f.mgmt ? "disabled" : ""} title="리프에 이미 있는 VRF · VNI 를 읽어 의도로 가져오기">장비에서 가져오기</button> <button class="btn sm primary" onclick="tenantForm('${esc(name)}')">테넌트 추가</button></span></header>
      <table><thead><tr><th>테넌트 / VLAN</th><th>VNI</th><th>게이트웨이</th><th>L3 VNI</th><th>호스트</th><th>상태</th><th></th></tr></thead><tbody>
      ${st.map(t => {
        const isNew = !f.tenants.find(x => x.name === t.name);
        return `<tr><td><b>${esc(t.name)}</b></td><td></td><td></td><td class="mono">${t.l3vni} <span class="faint">VLAN ${t.l3vlan ?? "-"}</span></td><td></td>
          <td>${isNew ? pill("info", "추가 예정") : ""}</td>
          <td class="r" style="white-space:nowrap"><button class="btn sm" onclick="tenantForm('${esc(name)}','${esc(t.name)}')">편집</button>
            <button class="btn sm danger" onclick="tenantDel('${esc(name)}','${esc(t.name)}')">삭제</button></td></tr>` +
          (t.vlans || []).map(v => `<tr class="sub-row"><td>VLAN ${v.id}${v.name ? ` · ${esc(v.name)}` : ""}</td><td class="mono">${v.vni}</td><td class="mono">${esc(v.gateway)}</td><td></td>
            <td class="mono">${hostsOf(v.id) || ""}</td><td>${vlanState(name, t, v)}</td><td></td></tr>`).join("");
      }).join("")}
      ${gone.map(t => `<tr><td><s>${esc(t.name)}</s></td><td></td><td></td><td class="mono faint">${t.l3vni}</td><td></td><td>${pill("bad", "삭제 예정")}</td>
          <td class="r"><button class="btn sm" onclick="tenantUndo('${esc(name)}','${esc(t.name)}')">되돌리기</button></td></tr>`).join("")}
      </tbody></table></div>`;
}

function discardTenants(name) { S.staged[name] = clone(S.fab[name].tenants); route(); }
function tenantDel(name, t) { S.staged[name] = S.staged[name].filter(x => x.name !== t); route(); }
function tenantUndo(name, t) { S.staged[name].push(clone(S.fab[name].tenants.find(x => x.name === t))); route(); }

function nextFree(name) {
  const st = S.staged[name], all = st.concat(S.fab[name].tenants);
  const l3 = Math.max(50000, ...all.map(t => +t.l3vni)) + 1;
  const l3v = Math.max(3900, ...all.map(t => +t.l3vlan || 0)) + 1;
  const vid = Math.max(0, ...all.flatMap(t => (t.vlans || []).map(v => +v.id))) + 10;
  return {l3, l3v, vid};
}

function tenantForm(name, tname) {
  const cur = tname ? S.staged[name].find(t => t.name === tname) : null;
  const nf = nextFree(name);
  const t = cur ? clone(cur) : {name: "", l3vni: nf.l3, l3vlan: nf.l3v, vlans: [{id: nf.vid, vni: 10000 + nf.vid, gateway: `192.168.${nf.vid % 250}.1/24`}]};
  const vrow = (v, i) => `<div class="vl" data-i="${i}"><input class="vid" type="number" min="2" max="3967" value="${v.id}" placeholder="VLAN">
      <input class="vni" type="number" value="${v.vni}" placeholder="VNI"><input class="gw" value="${esc(v.gateway)}" placeholder="192.168.10.1/24">
      <button type="button" class="x" onclick="this.parentElement.remove()" aria-label="VLAN 빼기">×</button></div>`;
  drawer(cur ? `테넌트 ${tname} 편집` : "테넌트 추가", "저장하면 적용 대기 목록에 들어갑니다", `<form id="tf">
    <label>이름 · VRF</label><input name="name" value="${esc(t.name)}" pattern="[A-Za-z][A-Za-z0-9_-]{0,31}" required ${cur ? "readonly" : ""}>
    <div class="row2"><div><label>L3 VNI</label><input name="l3vni" type="number" value="${t.l3vni}" ${cur ? "readonly" : ""} required></div>
      <div><label>L3 VLAN · NX-OS 리프</label><input name="l3vlan" type="number" value="${t.l3vlan ?? ""}" ${cur ? "readonly" : ""}></div></div>
    <label>VLAN · VNI · 게이트웨이</label><div id="vls">${t.vlans.map(vrow).join("")}</div>
    <button type="button" class="btn sm" id="addv">VLAN 추가</button>
    <div class="err" id="te"></div></form>`,
    `<button class="btn" onclick="closeDrawer()">취소</button><button class="btn primary" form="tf">저장</button>`);
  $("#addv").onclick = () => {
    const ids = $$(".vid").map(x => +x.value), id = Math.max(nf.vid - 10, ...ids) + 10;
    $("#vls").insertAdjacentHTML("beforeend", vrow({id, vni: 10000 + id, gateway: `192.168.${id % 250}.1/24`}, ids.length));
  };
  $("#tf").onsubmit = e => {
    e.preventDefault();
    const f = e.target;
    const nt = {name: f.name.value.trim(), l3vni: +f.l3vni.value, l3vlan: f.l3vlan.value ? +f.l3vlan.value : undefined,
      vlans: $$(".vl", f).map(r => ({id: +$(".vid", r).value, vni: +$(".vni", r).value, gateway: $(".gw", r).value.trim()}))};
    const prev = cur ? (cur.vlans || []) : [];
    nt.vlans.forEach(v => { const p = prev.find(x => x.id === v.id); if (p && p.name) v.name = p.name; });
    if (!nt.vlans.length) return $("#te").textContent = "VLAN 이 하나는 있어야 합니다";
    const others = S.staged[name].filter(x => x.name !== nt.name);
    if (!cur && S.staged[name].find(x => x.name === nt.name)) return $("#te").textContent = "같은 이름이 있습니다";
    const used = others.flatMap(x => (x.vlans || []).map(v => v.id).concat([x.l3vlan]));
    const dup = nt.vlans.find(v => used.includes(v.id));
    if (dup) return $("#te").textContent = `VLAN ${dup.id} 은(는) 다른 테넌트가 씁니다`;
    S.staged[name] = cur ? S.staged[name].map(x => x.name === nt.name ? nt : x) : S.staged[name].concat([nt]);
    closeDrawer(); route();
  };
}

async function previewTenants(name) {
  try {
    const j = await api("POST", `/api/fabric/${name}/tenants/preview`, {tenants: S.staged[name]});
    showJob(j.id, jj => { if (jj.state === "done") showPreview(name, jj.result); });
  } catch (x) { alert(x.message); }
}

// 브라운필드: 리프 running-config 의 VRF · VLAN · VNI · 게이트웨이 → 의도 (장비는 그대로, 보통의 변경 요청으로 들어감)
async function importScan(name) {
  try {
    const j = await api("POST", `/api/fabric/${name}/import`, {});
    showJob(j.id, jj => { if (jj.state === "done") importShow(name, jj.result); });
  } catch (x) { alert(x.message); }
}
function importShow(name, r) {
  const W = {new: ["info", "새로 찾음"], diff: ["warn", "의도와 다름"], missing: ["", "장비에 없음"]};
  S.imported = S.imported || {};
  S.imported[name] = r.merged;
  const can = r.rows.some(x => x.what !== "missing");
  drawer("장비에서 가져오기", `${esc(name)} · 리프 ${r.leaves.length}대 running-config 읽기 · 장비는 그대로`,
    `<div class="card"><header><h2>찾은 테넌트 <span class="muted">${r.tenants.length}</span></h2></header><table><thead><tr><th>테넌트</th><th class="r">L3 VNI</th><th>VLAN</th></tr></thead><tbody>
      ${r.tenants.map(t => `<tr><td><b>${esc(t.name)}</b></td><td class="r mono">${t.l3vni}</td><td class="mono">${t.vlans.map(v => `${v.id}/${v.vni} ${esc(v.gateway)}`).join(" · ")}</td></tr>`).join("")}</tbody></table></div>
    <div class="card"><header><h2>의도와 비교${tip("가져오면 지금 의도에 장비에서 찾은 테넌트를 더합니다. 이름이 같으면 장비 값을 씁니다.<br>보통 변경처럼 미리 보기와 승인을 거칩니다. 넣을 줄은 설정이 빠진 리프에만 생기고, 장비에 없음 항목은 지우지 않습니다.")}</h2></header>${r.rows.length ? `<table><tbody>${r.rows.map(x => `<tr><td style="width:110px">${pill(...W[x.what])}</td><td><b>${esc(x.tenant)}</b>${x.vlan ? ` VLAN ${x.vlan}` : ""}</td><td class="mono">${esc(x.detail)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">장비의 테넌트가 의도와 같습니다</div>`}</div>
    ${r.conflicts.length ? `<div class="banner warn">${r.conflicts.map(esc).join("<br>")}</div>` : ""}`,
    `<button class="btn" onclick="closeDrawer()">닫기</button><button class="btn ${can ? "primary" : ""}" ${can ? "" : "disabled"} onclick="importApply('${esc(name)}')">의도로 가져오기 (미리 보기)</button>`, true);
}
async function importApply(name) {
  try {
    const j = await api("POST", `/api/fabric/${name}/tenants/preview`, {tenants: S.imported[name], note: "장비에서 가져오기 (브라운필드)"});
    S.staged[name] = null;
    showJob(j.id, jj => { if (jj.state === "done") showPreview(name, jj.result, "가져오기 · 변경 미리 보기"); });
  } catch (x) { alert(x.message); }
}

function diffBlock(x) {
  const lines = (x.delete || []).map(l => `<span class="${/^(no|default) /.test(l.trim()) ? "del" : "ctx"}">${esc(l)}</span>`)
    .concat((x.add || []).map(l => `<span class="add">${esc(l)}</span>`));
  return lines.length ? `<pre class="code diff">${lines.join("\n")}</pre>` : `<div class="empty" style="padding:14px">바꿀 줄 없음</div>`;
}

function showPreview(name, r, title = "변경 미리 보기") {
  S.preview[name] = r;
  const devs = Object.entries(r.devices);
  const tot = devs.reduce((a, [, x]) => [a[0] + x.delete.length, a[1] + x.add.length], [0, 0]);
  drawer(title, `${esc(name)} · 지울 줄 ${tot[0]} · 넣을 줄 ${tot[1]} · 장비 running-config 와 비교` + (r.request ? ` · 요청 <span class="mono">${esc(r.request)}</span>` : ""),
    impactCard(r.impact) + `<div class="card"><header><h2>바뀌는 것${tip("이 미리 보기는 변경 요청으로 남습니다. 승인하면 줄을 다시 계산해 이 화면과 같을 때만 적용하고, 그 사이 장비가 바뀌었으면 거부합니다.<br>적용 순서: 전체 백업 → 지울 줄 → 넣을 줄 → 저장 → 원격 VTEP · 호스트 ping → 준수 점검")}</h2></header>${r.changes.length ? `<table><tbody>${r.changes.map(c =>
      `<tr><td class="mono">${esc(c)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty" style="padding:14px">의도는 그대로, 장비 차이만 맞춤</div>`}</div>
    ${devs.map(([dn, x]) => `<div class="card"><header><h2>${esc(dn)}</h2><span class="muted">−${x.delete.length} +${x.add.length} · ${x.via === "api" ? "API" : "콘솔"}</span></header>${diffBlock(x)}</div>`).join("")}`,
    reqFoot(name, r), true);
}
// 승인 단추: 조회 역할은 없음, 승인 분리가 켜져 있고 내가 만든 요청이면 막고 까닭을 보임
function reqFoot(name, r) {
  const me = (S.me || {}).user, role = (S.me || {}).role;
  if (!r.request || role === "viewer") return `<button class="btn" onclick="closeDrawer()">닫기</button>`;
  const mine = (S.me || {}).sep && (r.who || me) === me;
  return `${mine ? `<span class="hint warnline" style="margin-right:auto">${ic("shield-check")}승인 분리: 다른 사람이 승인해야 합니다</span>` : ""}
    <button class="btn" onclick="closeDrawer()">나중에</button><button class="btn danger" onclick="reqDecide('${esc(name)}','${esc(r.request)}','reject')">거절</button>
    <button class="btn primary${(r.impact || {}).level === "high" ? " danger" : ""}" ${mine ? "disabled" : ""} onclick="reqDecide('${esc(name)}','${esc(r.request)}','approve','${esc((r.impact || {}).level || "")}')">승인 · 적용</button>`;
}
const IMP = {low: ["ok", "낮음"], mid: ["warn", "보통"], high: ["bad", "높음"]};
function impactCard(im) {
  if (!im) return "";
  const [cls, lab] = IMP[im.level] || ["", im.level];
  return `<div class="card imp imp-${esc(im.level)}"><header><h2>영향 분석 ${pill(cls, lab)}${tip("의도의 차이 · 지금 보이는 엔드포인트(15분 안) · 업링크 수 · 호스트 포트를 함께 보고 항목마다 등급을 매깁니다.<br><b>낮음</b> 추가만 · <b>보통</b> 회수 · 변경 · 이중화 줄어듦 · <b>높음</b> 통신 중인 엔드포인트가 끊기거나 리프 · 사이트가 떨어짐.<br>높음은 승인할 때 패브릭 이름을 한 번 더 넣습니다.")}</h2>
    <span class="muted">${Object.keys(im.devices || {}).length}대${im.endpoints ? ` · 끊기는 엔드포인트 ${im.endpoints}` : ""}</span></header>
    ${(im.items || []).length ? `<ul class="imp-list">${im.items.map(i => `<li class="lv-${esc(i.level)}"><div class="imp-h">${pill((IMP[i.level] || [""])[0] + " plain", (IMP[i.level] || ["", i.level])[1])} <b>${esc(i.what)}</b></div>
      ${i.detail ? `<div class="faint">${esc(i.detail)}</div>` : ""}
      ${i.path ? `<div class="imp-path mono"><span>${esc(i.path.before)}</span>${ic("chevron-right")}<span>${esc(i.path.after)}</span></div>` : ""}
      ${i.endpoints ? `<div class="imp-eps mono">${i.endpoints.map(esc).join("<br>")}${i.endpoint_count > i.endpoints.length ? `<br>… 외 ${i.endpoint_count - i.endpoints.length}개` : ""}</div>` : ""}</li>`).join("")}</ul>`
      : `<div class="empty" style="padding:12px">영향 받는 것 없음 (장비 차이만 맞춤)</div>`}</div>`;
}

async function reqDecide(name, id, act, level) {
  const body = {};
  if (act === "approve" && level === "high") {
    const v = prompt(`영향 높음 요청입니다. 끊기는 것을 확인했으면 패브릭 이름 ${name} 을(를) 그대로 넣으세요.`);
    if (v === null) return;
    if (v.trim() !== name) { alert("패브릭 이름이 다릅니다 — 승인하지 않았습니다"); return; }
    body.confirm = name;
  } else if (act === "approve" && !confirm(`요청 ${id} 를 승인하고 장비에 적용합니다.`)) return;
  try {
    const j = await api("POST", `/api/fabric/${name}/requests/${id}/${act}`, body);
    if (act === "reject") { closeDrawer(); location.hash = `#/fabrics/${name}/requests`; route(); return; }
    showJob(j.id, jj => { if (jj.state === "done") delete S.staged[name]; });
  } catch (x) { alert(x.message); }
}

async function fabRequests(name, f, busy) {
  const rs = await api("GET", `/api/fabric/${name}/requests`).catch(() => []);
  const RS = {pending: ["info", "검토 대기"], applying: ["info", "적용 중"], applied: ["ok", "적용됨"], rejected: ["", "거절"], stale: ["warn", "만료 (장비 바뀜)"], failed: ["bad", "적용 실패"]};
  const KND = {tenant: "의도 변경", remediate: "의도대로 맞추기"};
  $("#tab").innerHTML = `<div class="card"><header><h2>변경 요청 <span class="muted">${rs.length}</span></h2></header>
    ${rs.length ? `<table><thead><tr><th>요청</th><th>요청한 사람</th><th>종류</th><th>내용</th><th>영향</th><th class="r">줄</th><th>상태</th><th></th></tr></thead><tbody>${rs.map(r => {
      const n = Object.values(r.devices).reduce((a, x) => [a[0] + x.delete.length, a[1] + x.add.length], [0, 0]);
      return `<tr><td class="mono" style="white-space:nowrap">${esc(r.time)}</td><td>${esc(r.who || "-")}${r.by ? `<div class="faint">처리 ${esc(r.by)}</div>` : ""}</td><td>${esc(KND[r.kind] || r.kind)}${r.note ? `<div class="faint">${esc(r.note)}</div>` : ""}</td>
        <td class="mono" style="font-size:11.5px">${esc((r.changes || []).join(", ") || "장비 차이 맞춤")}${r.error ? `<div style="color:var(--bad)">${esc(r.error)}</div>` : ""}</td>
        <td>${r.impact ? pill((IMP[r.impact.level] || [""])[0] + " plain", (IMP[r.impact.level] || ["", r.impact.level])[1]) : `<span class="faint">-</span>`}</td>
        <td class="r mono">−${n[0]} +${n[1]}</td><td>${pill(...(RS[r.status] || ["", r.status]))}</td>
        <td class="r" style="white-space:nowrap"><button class="btn sm" onclick="reqShow('${esc(name)}','${esc(r.id)}')">보기</button></td></tr>`;
    }).join("")}</tbody></table>` : emptyCta("git-branch", "변경 요청이 없습니다", "테넌트를 고친 뒤 미리 보기를 하거나, 준수 탭에서 의도대로 맞추기를 누르면 요청이 생깁니다.", `<a class="btn" href="#/fabrics/${esc(name)}/tenants">${ic("layers")}테넌트로</a>`)}</div>`;
}
async function reqShow(name, id) {
  const r = (await api("GET", `/api/fabric/${name}/requests`)).find(x => x.id === id);
  if (!r) return;
  const devs = Object.fromEntries(Object.entries(r.devices).map(([k, v]) => [k, {...v, via: "api"}]));
  if (r.status === "pending") return showPreview(name, {changes: r.changes, devices: devs, request: r.id, who: r.who, impact: r.impact}, r.kind === "remediate" ? "의도대로 맞추기" : "변경 요청");
  drawer(`변경 요청 ${r.id}`, `${esc(r.status)} · ${esc(r.decided || "")}`, (r.delta ? `<div class="banner info" style="display:flex;align-items:center;gap:10px">적용 전후: 나빠짐 ${r.delta.bad} · 줄어듦 ${r.delta.warn} · 늘어남 ${r.delta.info}<span style="flex:1"></span><button class="btn sm" onclick='deltaDrawer(${JSON.stringify(name)}, ${JSON.stringify(r.delta)})'>전후 비교</button></div>` : "") + Object.entries(r.devices).map(([dn, x]) =>
    `<div class="card"><header><h2>${esc(dn)}</h2><span class="muted">−${x.delete.length} +${x.add.length}</span></header>${diffBlock(x)}</div>`).join(""),
    `<button class="btn" onclick="closeDrawer()">닫기</button>`, true);
}
async function remediate(name) {
  try {
    const j = await api("POST", `/api/fabric/${name}/remediate/preview`, {});
    showJob(j.id, jj => { if (jj.state === "done") showPreview(name, jj.result, "의도대로 맞추기"); });
  } catch (x) { alert(x.message); }
}
async function rollback(name, time) {
  if (!confirm(`${time} 에 적용한 테넌트 변경을 되돌리는 요청을 만듭니다 (미리 보기 → 승인).`)) return;
  try {
    const j = await api("POST", `/api/fabric/${name}/rollback`, {time});
    showJob(j.id, jj => { if (jj.state === "done") showPreview(name, jj.result, "되돌리기"); });
  } catch (x) { alert(x.message); }
}


// 인터페이스: 장비별 포트 = 의도(종류 · 연결 · 포트 설정) + 장비 상태. 설정은 모아 두고(ifStaged) 미리 보기 → 요청
const OPER = {connected: ["ok", "연결"], notconnect: ["", "연결 안 됨"], disabled: ["warn", "꺼짐"], errdisabled: ["bad", "오류로 꺼짐"], sfpAbsent: ["", "모듈 없음"], xcvrAbsen: ["", "모듈 없음"]};
const PKIND = {fabric: "패브릭", host: "호스트", free: "빈 포트"};
function ifKey(d, n) { return `${d}|${n}`; }
function ifMap(list) { return Object.fromEntries((list || []).map(x => [ifKey(x.device, x.name), x])); }
function hostChanges(name) {
  const r = S.ifData[name], st = S.hostStaged[name] || {};
  if (!r) return [];
  const cur = {};
  Object.values(r.devices).flat().filter(p => p.kind === "host").forEach(p => cur[p.peer] = p.host_vlan);
  return Object.keys(st).filter(h => +st[h] !== +cur[h]).map(h => `${h}|VLAN ${st[h]}`);
}
function ifChanges(name) {
  return ifChanges0(name).concat(hostChanges(name));
}
function ifChanges0(name) {
  const a = ifMap((S.ifData[name] || {}).intent), b = ifMap(S.ifStaged[name]);
  const norm = x => x ? JSON.stringify({d: x.description || "", s: !!x.shutdown, v: +x.vlan || 0}) : JSON.stringify({d: "", s: false, v: 0});
  return [...new Set([...Object.keys(a), ...Object.keys(b)])].filter(k => norm(a[k]) !== norm(b[k]));
}
async function fabInterfaces(name, f, busy) {
  $("#tab").innerHTML = `<div class="card"><div class="empty">장비에서 포트 상태를 읽는 중…</div></div>`;
  let r;
  try { r = await api("GET", `/api/fabric/${name}/interfaces`); } catch (x) { $("#tab").innerHTML = `<div class="banner warn">${esc(x.message)}</div>`; return; }
  S.ifData[name] = r;
  if (!S.ifStaged[name]) S.ifStaged[name] = clone(r.intent);
  const devs = Object.keys(r.devices);
  if (!S.ifDev[name] || !r.devices[S.ifDev[name]]) S.ifDev[name] = devs.find(d => d.startsWith("leaf")) || devs[0];
  ifRender(name, busy);
}
function ifRender(name, busy) {
  const r = S.ifData[name], dn = S.ifDev[name], st = ifMap(S.ifStaged[name]), ch = ifChanges(name);
  const rows = r.devices[dn] || [];
  const cnt = k => rows.filter(p => (p.oper || "") === k).length;
  $("#tab").innerHTML = `${ch.length ? `<div class="banner info" style="display:flex;align-items:center;gap:10px"><span>저장 안 한 포트 변경 ${ch.length}건: ${ch.map(k => esc(k.replace("|", " "))).join(", ")}</span><span style="flex:1"></span>
      <button class="btn sm" onclick="S.ifStaged['${esc(name)}']=null;S.hostStaged['${esc(name)}']=null;fabInterfaces('${esc(name)}')">버리기</button><button class="btn sm primary" onclick="ifPreview('${esc(name)}')" ${busy ? "disabled" : ""}>변경 미리 보기</button></div>` : ""}
    <div class="card"><header><h2>인터페이스${tip("포트 설정은 의도 파일 interfaces 에 남고 준수 점검 대상이 됩니다.<br>VLAN 은 리프의 빈 포트에만 붙이고, 호스트 포트의 VLAN 은 호스트가 정합니다.<br>패브릭 링크를 끄면 그 링크의 BGP 가 끊깁니다.")}</h2><div class="seg">${Object.keys(r.devices).map(d => `<button class="${d === dn ? "on" : ""}" onclick="S.ifDev['${esc(name)}']='${esc(d)}';ifRender('${esc(name)}',${busy})">${esc(d)}${r.errors[d] ? " ⚠" : ""}</button>`).join("")}</div>
      <span class="muted">연결 ${cnt("connected")} · 꺼짐 ${cnt("disabled")} · 포트 ${rows.length}</span></header>
      ${r.errors[dn] ? `<div class="banner warn" style="margin:10px 14px">장비 상태를 못 읽어 의도만 보여 줍니다. ${esc(r.errors[dn])}</div>` : ""}
      <table><thead><tr><th>포트</th><th>종류</th><th>연결</th><th>상태</th><th>장비 설명</th><th>VLAN</th><th>의도 설정</th><th></th></tr></thead><tbody>
      ${rows.map(p => { const s2 = st[ifKey(dn, p.name)], changed = ch.includes(ifKey(dn, p.name));
        const want = s2 ? [s2.description ? `설명 '${esc(s2.description)}'` : "", s2.vlan ? `VLAN ${s2.vlan}` : "", s2.shutdown ? "끔" : ""].filter(Boolean).join(" · ") : "";
        return `<tr><td class="mono"><b>${esc(p.name)}</b></td><td>${PKIND[p.kind]}</td>
          <td class="mono">${esc(p.peer || "")}${p.host_vlan ? ` <span class="faint">VLAN ${p.host_vlan}</span>${p.kind === "host" && (S.hostStaged[name] || {})[p.peer] && +(S.hostStaged[name] || {})[p.peer] !== +p.host_vlan ? ` → <b>VLAN ${(S.hostStaged[name] || {})[p.peer]}</b>` : ""}` : ""}</td>
          <td>${p.oper ? pill(...(OPER[p.oper] || ["", p.oper])) : `<span class="faint">-</span>`}</td>
          <td class="mono">${esc(p.desc || "")}</td><td class="mono">${esc(p.vlan || "")}</td>
          <td>${want ? `<span class="mono">${want}</span>` : `<span class="faint">기본</span>`}${changed ? " " + pill("warn plain", "변경") : ""}</td>
          <td class="r"><button class="btn sm" onclick="ifEdit('${esc(name)}','${esc(dn)}','${esc(p.name)}')">설정</button></td></tr>`; }).join("")}</tbody></table></div>`;
}
function ifEdit(name, dn, port) {
  const r = S.ifData[name], p = r.devices[dn].find(x => x.name === port), cur = ifMap(S.ifStaged[name])[ifKey(dn, port)] || {};
  const vlanOk = p.kind === "free" && dn.startsWith("leaf"), hostV = p.kind === "host" ? ((S.hostStaged[name] || {})[p.peer] ?? p.host_vlan) : null;
  drawer(`${dn} ${port}`, `${PKIND[p.kind]}${p.peer ? " · " + esc(p.peer) : ""}`,
    `<div>
      <label>설명</label><input id="if-desc" maxlength="64" value="${esc(cur.description || "")}" placeholder="${p.kind === "fabric" ? "기본: to " + esc(p.peer || "") : p.kind === "host" ? "기본: host " + esc(p.peer || "") : "없음"}">
      <label>VLAN${p.kind === "host" ? tip(`호스트 ${esc(p.peer)} 의 네트워크입니다. 바꾸면 호스트 주소도 그 대역으로 바뀝니다.`) : ""}</label>${p.kind === "host"
        ? `<select id="if-hvlan">${r.vlans.map(v => `<option value="${v.id}" ${+hostV === v.id ? "selected" : ""}>${v.id} · ${esc(v.tenant)}</option>`).join("")}</select>`
        : `<select id="if-vlan" ${vlanOk ? "" : "disabled"}><option value="">${vlanOk ? "없음" : "붙일 수 없음"}</option>${vlanOk ? r.vlans.map(v => `<option value="${v.id}" ${+cur.vlan === v.id ? "selected" : ""}>${v.id} · ${esc(v.tenant)}</option>`).join("") : ""}</select>`}
      <label>관리 상태</label><div style="display:flex;gap:8px;align-items:center;font-size:13px"><input type="checkbox" id="if-shut" ${cur.shutdown ? "checked" : ""} style="width:auto"> 포트 끄기 (shutdown)</div>
      ${p.kind === "fabric" ? `<div class="banner warn" style="margin-top:14px">패브릭 링크입니다. 끄면 ${esc(p.peer || "")} 쪽 BGP 이웃이 끊기고 경로가 다른 스파인으로 갑니다.</div>` : ""}
    </div>`,
    `<button class="btn" onclick="closeDrawer()">취소</button>${Object.keys(cur).length ? `<button class="btn" onclick="ifSet('${esc(name)}','${esc(dn)}','${esc(port)}',true)">기본값으로</button>` : ""}<button class="btn primary" onclick="ifSet('${esc(name)}','${esc(dn)}','${esc(port)}')">담기</button>`);
}
function ifSet(name, dn, port, reset) {
  const list = (S.ifStaged[name] || []).filter(x => !(x.device === dn && x.name === port));
  const hv = $("#if-hvlan"), pp = S.ifData[name].devices[dn].find(x => x.name === port);
  if (hv) { S.hostStaged[name] = {...(S.hostStaged[name] || {}), [pp.peer]: reset ? pp.host_vlan : +hv.value}; }
  if (!reset) {
    const e = {device: dn, name: port}, d = $("#if-desc").value.trim(), v = hv ? "" : $("#if-vlan").value, sh = $("#if-shut").checked;
    if (d) e.description = d;
    if (v) e.vlan = +v;
    if (sh) e.shutdown = true;
    if (Object.keys(e).length > 2) list.push(e);
  }
  S.ifStaged[name] = list;
  closeDrawer();
  ifRender(name, false);
}
async function ifPreview(name) {
  try {
    const body = {interfaces: S.ifStaged[name]};
    if (hostChanges(name).length) {
      const cur = {};
      Object.values(S.ifData[name].devices).flat().filter(p => p.kind === "host").forEach(p => cur[p.peer] = p.host_vlan);
      body.hosts = Object.entries({...cur, ...(S.hostStaged[name] || {})}).map(([h, v]) => ({name: h, vlan: +v}));
    }
    const j = await api("POST", `/api/fabric/${name}/interfaces/preview`, body);
    showJob(j.id, jj => { if (jj.state === "done") { S.ifStaged[name] = null; S.hostStaged[name] = null; showPreview(name, jj.result, "인터페이스 변경 미리 보기"); } });
  } catch (x) { alert(x.message); }
}

// 엔드포인트: 수집기가 1분마다 리프 MAC 표 + ARP 로 만든 표. 검색은 MAC · IP · 호스트 · 리프 · 포트 · 테넌트 · VLAN
async function fabEndpoints(name) {
  if (!$("#ep-q")) $("#tab").innerHTML = `<div class="card"><header><h2>엔드포인트${tip("리프가 이더넷 포트에서 직접 배운 MAC 만 그 리프의 엔드포인트로 봅니다.<br>조용한 호스트는 MAC 이 늙어 사라지므로 한동안 안 보이면 안 보임으로 남기고, 7일 뒤 지웁니다.")}</h2><input id="ep-q" placeholder="MAC · IP · 호스트 · 포트 검색" style="max-width:320px" oninput="clearTimeout(S.epT);S.epT=setTimeout(()=>epLoad('${esc(name)}'),250)"><span class="muted" id="ep-n"></span></header><div id="ep-body"><div class="empty">불러오는 중…</div></div></div><div id="ep-moves"></div>`;
  await epLoad(name);
}
async function epLoad(name) {
  const q = ($("#ep-q") || {}).value || "";
  let r;
  try { r = await api("GET", `/api/fabric/${name}/endpoints?q=${encodeURIComponent(q)}`); } catch (x) { $("#ep-body").innerHTML = `<div class="banner warn">${esc(x.message)}</div>`; return; }
  const es = r.endpoints, act = es.filter(e => e.active).length;
  $("#ep-n").textContent = `보임 ${act} · 안 보임 ${es.length - act}`;
  $("#ep-body").innerHTML = es.length ? `<table><thead><tr><th>상태</th><th>MAC</th><th>IP</th><th>호스트</th><th>테넌트</th><th class="r">VLAN</th><th>리프</th><th>포트</th><th>처음 본</th><th>마지막 본</th><th class="r">이동</th></tr></thead><tbody>
    ${es.map(e => `<tr><td>${e.active ? pill("ok", "보임") : pill("", "안 보임")}</td><td class="mono">${esc(e.mac)}</td><td class="mono">${esc(e.ips.join(", ") || "-")}</td>
      <td>${esc(e.host || "")}</td><td>${esc(e.tenant)}</td><td class="r mono">${e.vlan}</td><td class="mono">${esc(e.leaf)}</td><td class="mono">${esc(e.port)}</td>
      <td class="mono faint">${tsOf(e.first)}</td><td class="mono">${ago(e.last)}</td><td class="r mono">${e.moves || ""}</td></tr>`).join("")}</tbody></table>`
    : `<div class="empty">${q ? "찾는 엔드포인트가 없습니다" : "아직 수집한 엔드포인트가 없습니다"}</div>`;
  $("#ep-moves").innerHTML = `<div class="card"><header><h2>이동 기록</h2><span class="muted">같은 MAC 이 다른 리프 · 포트에 나타난 때</span></header>${r.moves.length ? `<table><thead><tr><th>시각</th><th>MAC</th><th>IP</th><th class="r">VLAN</th><th>전</th><th>후</th></tr></thead><tbody>
    ${r.moves.map(m => `<tr><td class="mono">${tsOf(m.time)}</td><td class="mono">${esc(m.mac)}</td><td class="mono">${esc((m.ips || []).join(", "))}</td><td class="r mono">${m.vlan}</td><td class="mono">${esc(m.from)}</td><td class="mono">${esc(m.to)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">이동 없음</div>`}</div>`;
}
function tsOf(sec) { const d = new Date(sec * 1000), p = n => String(n).padStart(2, "0"); return `${d.getMonth() + 1}/${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`; }

// 전후 비교: 스냅숏(BGP · 경로 · VNI · VTEP · 포트 · MAC 수) 두 개의 차이. 적용 · 맞추기는 자동으로 전후를 찍음
const LVL = {bad: ["bad", "나빠짐"], warn: ["warn", "줄어듦"], info: ["info", "늘어남"]};
const STAG = {before: "적용 전", after: "적용 후", manual: "손으로"};
async function fabDelta(name, f, busy) {
  const ss = await api("GET", `/api/fabric/${name}/snapshots`).catch(() => []);
  const sel = S.dsel[name] || (S.dsel[name] = {a: (ss[1] || {}).id, b: (ss[0] || {}).id});
  $("#tab").innerHTML = `<div class="cols" style="grid-template-columns:minmax(300px,1fr) 2.2fr;align-items:start">
    <div class="card"><header><h2>스냅숏 <span class="muted">${ss.length}</span></h2><button class="btn sm" onclick="snapTake('${esc(name)}')" ${busy ? "disabled" : ""}>지금 찍기</button></header>
      ${ss.length ? `<table><thead><tr><th>전</th><th>후</th><th>시각</th><th>종류</th></tr></thead><tbody>${ss.map(x => `<tr>
        <td><input type="radio" name="da" ${x.id === sel.a ? "checked" : ""} onclick="S.dsel['${esc(name)}'].a='${x.id}';deltaShow('${esc(name)}')" style="width:auto"></td>
        <td><input type="radio" name="db" ${x.id === sel.b ? "checked" : ""} onclick="S.dsel['${esc(name)}'].b='${x.id}';deltaShow('${esc(name)}')" style="width:auto"></td>
        <td class="mono">${esc(x.time.slice(5))}</td><td>${esc(STAG[x.tag] || x.tag)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">스냅숏 없음${tip("변경을 적용하면 전후 스냅숏이 자동으로 찍힙니다.")}</div>`}</div>
    <div id="delta-body"></div></div>`;
  if (sel.a && sel.b) deltaShow(name);
}
async function deltaShow(name, a, b, target) {
  const sel = S.dsel[name] || {};
  a = a || sel.a; b = b || sel.b;
  const box = target || $("#delta-body");
  if (!a || !b || !box) return;
  box.innerHTML = `<div class="card"><div class="empty">비교하는 중…</div></div>`;
  let r;
  try { r = await api("GET", `/api/fabric/${name}/snapshots/diff?a=${a}&b=${b}`); } catch (x) { box.innerHTML = `<div class="banner warn">${esc(x.message)}</div>`; return; }
  const s2 = r.summary;
  box.innerHTML = `<div class="card"><header><h2>${esc(r.a.time.slice(5))} → ${esc(r.b.time.slice(5))}${tip("BGP 이웃 상태 · VRF 별 경로 · VNI · 원격 VTEP · 포트 상태 · 리프의 로컬 MAC 수를 비교합니다.<br><b>나빠짐</b> Established 가 끊기거나 원격 VTEP 이 사라짐<br><b>줄어듦</b> 경로나 VRF 가 빠짐")}</h2><span>${pill(s2.bad ? "bad" : "", `나빠짐 ${s2.bad}`)} ${pill(s2.warn ? "warn" : "", `줄어듦 ${s2.warn}`)} ${pill(s2.info ? "info" : "", `늘어남 ${s2.info}`)}</span></header>
    ${r.rows.length ? `<table><thead><tr><th>장비</th><th>영역</th><th>항목</th><th>전</th><th>후</th><th></th></tr></thead><tbody>${r.rows.map(x => `<tr>
      <td class="mono">${esc(x.device)}</td><td>${esc(x.area)}</td><td class="mono">${esc(x.item)}</td><td class="mono faint">${esc(x.before)}</td><td class="mono">${esc(x.after)}</td><td>${pill(...LVL[x.level])}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">차이 없음</div>`}</div>`;
}
function deltaDrawer(name, d) {
  drawer("전후 비교", `${esc(name)} · ${esc(d.before)} → ${esc(d.after)}`, `<div id="dd-body"></div>`, `<button class="btn" onclick="closeDrawer()">닫기</button>`, true);
  deltaShow(name, d.before, d.after, $("#dd-body"));
}
async function snapTake(name) {
  try { const j = await api("POST", `/api/fabric/${name}/snapshot`, {}); showJob(j.id, () => { S.dsel[name] = null; }); } catch (x) { alert(x.message); }
}

// 경로 분석: 두 엔드포인트 사이를 장비의 MAC · 경로 표로 따라감 (읽기 명령만)
async function fabPath(name, f) {
  const eps = await api("GET", `/api/fabric/${name}/endpoints`).catch(() => ({endpoints: []}));
  const opts = [...new Set([...f.hosts.map(h => h.name), ...eps.endpoints.flatMap(e => [e.host, ...e.ips]).filter(Boolean)])];
  const sel = S.psel[name] || (S.psel[name] = {src: (f.hosts[0] || {}).name || "", dst: (f.hosts[f.hosts.length - 1] || {}).name || ""});
  $("#tab").innerHTML = `<div class="card"><header><h2>경로 분석</h2><span class="muted">MAC 표 · 경로 표 따라가기 · 읽기만</span></header>
    <div style="display:flex;gap:10px;align-items:end;padding:14px 18px;flex-wrap:wrap">
      <div><label>출발지</label><input id="p-src" list="p-eps" value="${esc(sel.src)}" placeholder="호스트 · IP · MAC" style="width:220px"></div>
      <div><label>목적지</label><input id="p-dst" list="p-eps" value="${esc(sel.dst)}" placeholder="호스트 · IP · MAC" style="width:220px"></div>
      <button class="btn primary" onclick="pathRun('${esc(name)}')">분석</button>
      <button class="btn" onclick="const a=$('#p-src').value;$('#p-src').value=$('#p-dst').value;$('#p-dst').value=a">↔</button>
      <datalist id="p-eps">${opts.map(o => `<option value="${esc(o)}">`).join("")}</datalist></div></div><div id="p-out"></div>`;
  if (S.pres[name]) pathShow(S.pres[name]);
}
async function pathRun(name) {
  const src = $("#p-src").value.trim(), dst = $("#p-dst").value.trim();
  S.psel[name] = {src, dst};
  $("#p-out").innerHTML = `<div class="card"><div class="empty">장비에 묻는 중…</div></div>`;
  try { S.pres[name] = await api("POST", `/api/fabric/${name}/path`, {src, dst}); pathShow(S.pres[name]); }
  catch (x) { $("#p-out").innerHTML = `<div class="banner warn">${esc(x.message)}</div>`; }
}
function pathShow(r) {
  const V = {"통함": "ok", "막힘 (의도대로)": "ok", "확인 필요": "warn", "문제": "bad"};
  const K = {L2: "같은 VLAN · L2 VNI 브리지", L3: "같은 테넌트 다른 VLAN · 대칭 IRB", "격리": "다른 테넌트 · 막혀야 정상"};
  const ep = e => `<b>${esc(e.name)}</b> <span class="mono faint">${esc(e.ip || "")}${e.mac ? " · " + esc(e.mac) : ""}</span><div class="faint">${esc(e.tenant)} · VLAN ${e.vlan}${e.leaf ? ` · ${esc(e.leaf)} ${esc(e.port)}` : ""}${e.seen === false ? " · 엔드포인트 표에 없음(의도 기준)" : ""}</div>`;
  $("#p-out").innerHTML = `<div class="cols" style="grid-template-columns:1fr 1fr 1fr">
      <div class="card"><header><h2>출발지</h2></header><div style="padding:12px 18px">${ep(r.src)}</div></div>
      <div class="card"><header><h2>목적지</h2></header><div style="padding:12px 18px">${ep(r.dst)}</div></div>
      <div class="card"><header><h2>판정</h2></header><div style="padding:12px 18px">${pill(V[r.verdict] || "", r.verdict)}<div class="faint" style="margin-top:6px">${K[r.kind]} · 기대: ${esc(r.expect)}</div></div></div></div>
    <div class="card"><header><h2>홉</h2><span class="muted">${r.hops.length}단계</span></header><ol class="hops">${r.hops.map(h => `<li class="${h.ok === true ? "ok" : h.ok === false ? "bad" : "unk"}">
      <span class="dv">${esc(h.device)}</span><span class="wh">${esc(h.what)}</span><div class="dt">${esc(h.detail)}</div></li>`).join("")}</ol></div>`;
}

// 자유 설정: 템플릿 밖 설정을 장비별 의도로 (준수 점검 · 요청 · 되돌리기에 같이). 빼면 그 줄의 'no …' 로 지움
function fabFreeform(name, f, busy) {
  const ff = (f.raw && f.raw.freeform) || {};
  const dn = S.ffDev[name] || (S.ffDev[name] = f.devices[0].name);
  const cur = S.ffStaged[name] || (S.ffStaged[name] = {...ff});
  const changed = f.devices.filter(d => (cur[d.name] || "").trim() !== (ff[d.name] || "").trim()).map(d => d.name);
  $("#tab").innerHTML = `<div class="card"><header><h2>자유 설정${tip("장비 설정 문법 그대로 쓰고, 블록은 들여쓰기로 씁니다.<br>넣은 줄은 준수 점검 대상이 되고, 빼면 미리 보기에서 <span class=\"mono\">no …</span> 를 만들어 지웁니다. 블록 머리를 빼면 블록 통째로 지웁니다.<br>관리 접속 · 관리자 계정 · hostname · BGP · NVE 처럼 labkit 이 관리하는 설정은 넣을 수 없습니다.")}</h2><div class="seg">${f.devices.map(d => `<button class="${d.name === dn ? "on" : ""}" onclick="ffSave('${esc(name)}');S.ffDev['${esc(name)}']='${esc(d.name)}';route()">${esc(d.name)}${(ff[d.name] || "").trim() ? " ·" : ""}</button>`).join("")}</div>
      <span class="muted">${changed.length ? `바뀐 장비 ${changed.map(esc).join(", ")}` : "의도와 같음"}</span></header>
    <div style="padding:12px 18px"><textarea id="ff-text" spellcheck="false" style="width:100%;min-height:300px;font:12.5px var(--mono)" placeholder="${f.devices.find(d => d.name === dn).platform.startsWith("Cisco") ? "ntp server 192.0.2.10 use-vrf management\nip access-list LAB-TEST\n  10 permit ip any any" : "ntp server vrf MGMT 192.0.2.10\nip access-list LAB-TEST\n   10 permit ip any any"}">${esc(cur[dn] || "")}</textarea>
      <div style="display:flex;gap:8px;margin-top:10px"><span style="flex:1"></span><button class="btn" onclick="S.ffStaged['${esc(name)}']=null;route()">되돌리기</button><button class="btn primary" onclick="ffPreview('${esc(name)}')" ${busy ? "disabled" : ""}>변경 미리 보기</button></div></div></div>`;
}
function ffSave(name) { const t = $("#ff-text"); if (t && S.ffStaged[name]) S.ffStaged[name][S.ffDev[name]] = t.value; }
async function ffPreview(name) {
  ffSave(name);
  try {
    const j = await api("POST", `/api/fabric/${name}/freeform/preview`, {freeform: S.ffStaged[name]});
    showJob(j.id, jj => { if (jj.state === "done") { S.ffStaged[name] = null; showPreview(name, jj.result, "자유 설정 미리 보기"); } });
  } catch (x) { alert(x.message); }
}

// 자원: VLAN · VNI 풀 사용량 · 다음 빈 값, 주소 대역, 다른 패브릭과 겹침
async function fabResources(name) {
  let r;
  try { r = await api("GET", `/api/fabric/${name}/resources`); } catch (x) { $("#tab").innerHTML = `<div class="banner warn">${esc(x.message)}</div>`; return; }
  const bar = (u, t) => `<div class="meter" title="${u}/${t}"><i style="width:${Math.max(1, Math.min(100, 100 * u / t)).toFixed(1)}%"></i></div>`;
  const CL = {bad: ["bad", "충돌"], warn: ["warn", "주의"], info: ["info", "정상(공유)"]};
  $("#tab").innerHTML = `<div class="card"><header><h2>번호 풀</h2><span class="muted">의도 pools 로 바꿈 · 풀 밖 값은 거절</span></header>
    <table><thead><tr><th>풀</th><th>범위</th><th class="r">사용</th><th>사용률</th><th>쓰는 곳</th><th>다음 빈 값</th></tr></thead><tbody>${r.pools.map(p => `<tr>
      <td><b>${esc(p.label)}</b></td><td class="mono">${esc(p.range)}</td><td class="r mono">${p.used} / ${p.total}</td><td>${bar(p.used, p.total)}</td>
      <td class="mono" style="font-size:11.5px">${p.items.map(i => `${i.value} <span class="faint">${esc(i.by)}</span>`).join("<br>")}</td><td class="mono">${p.next.join(", ")}</td></tr>`).join("")}</tbody></table></div>
    <div class="card"><header><h2>주소 대역</h2></header><table><thead><tr><th>용도</th><th>대역</th><th class="r">사용</th><th>사용률</th><th>쓰는 주소</th></tr></thead><tbody>${r.nets.map(n => `<tr>
      <td>${esc(n.name)}</td><td class="mono">${esc(n.net)}</td><td class="r mono">${n.used} / ${n.total}</td><td>${bar(n.used, n.total)}</td><td class="mono" style="font-size:11.5px">${n.items.map(esc).join(", ")}</td></tr>`).join("")}</tbody></table></div>
    <div class="cols"><div class="card"><header><h2>AS 번호</h2></header><table><tbody>${r.asn.map(a => `<tr><td class="mono">${esc(a.device)}</td><td class="mono">AS${a.asn}</td></tr>`).join("")}</tbody></table></div>
      <div class="card"><header><h2>다른 패브릭과 겹침</h2></header>${r.clash.length ? `<table><tbody>${r.clash.map(c => `<tr><td>${pill(...CL[c.level])}</td><td class="mono">${esc(c.fabric)}</td><td class="mono">${esc(c.what)}</td><td>${esc(c.detail)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">겹치는 것 없음</div>`}</div></div>`;
}

async function fabTech(name) {
  const bs = await api("GET", `/api/fabric/${name}/techsupport`).catch(() => []);
  drawer("기술 지원 묶음", `${esc(name)} · show 결과와 컨트롤러 기록을 tar.gz 하나로`,
    `<div class="card"><header><h2>만든 묶음${tip("장비마다 버전 · 모듈 · running-config · 인터페이스 · BGP · NVE · 경로 · MAC · ARP · 로그 300줄을 담습니다.<br>컨트롤러의 의도 · 변경 이력 · 요청 · 엔드포인트 · 최근 스냅숏 · syslog 도 넣고, 암호는 가립니다.")}</h2></header>${bs.length ? `<table><tbody>${bs.map(b => `<tr><td class="mono">${esc(b.time)}</td><td class="r mono">${Math.round(b.size / 1024)} KB</td>
      <td class="r"><a class="btn sm" href="/api/fabric/${esc(name)}/techsupport/${esc(b.file)}">받기</a></td></tr>`).join("")}</tbody></table>` : `<div class="empty">없음</div>`}</div>`,
    `<button class="btn" onclick="closeDrawer()">닫기</button><button class="btn primary" onclick="closeDrawer();fabJob('${esc(name)}','techsupport')">새로 만들기</button>`);
}

// 이미지 관리 · 장비 교체(RMA): 노드를 지우고 같은(또는 다른) 이미지로 다시 세운 뒤 의도를 다시 넣는다
const CMP = {verified: ["ok", "검증됨"], untested: ["warn", "미검증"], unsupported: ["bad", "지원 안 함"]};
async function fabImages(name, f, busy) {
  const r = await api("GET", `/api/fabric/${name}/images`);
  const sel = S.imgSel || (S.imgSel = {});
  $("#tab").innerHTML = `<div class="card"><header><h2>장비 이미지${tip("교체와 이미지 바꾸기는 같은 순서로 갑니다.<br>스냅숏 · 백업 → 노드 끄기 → 이미지 바꾸기 → 디스크 지우기 → Day-0 → 그 장비만 의도 적용 → 호스트 ping → 전후 비교 · 준수 점검<br>설정은 늘 의도에서 다시 만들므로 버전을 내려도 같은 방법으로 됩니다.")}</h2><span class="muted">${r.pnet ? "PNET 에 있는 같은 제조사 이미지" : "PNET 목록 없음 · 호환 표 기준"}${r.version_time ? ` · 버전은 ${esc(r.version_time.slice(5))} 스냅숏` : ""}</span></header>
    <table><thead><tr><th>장비</th><th>역할</th><th>플랫폼</th><th>지금 이미지</th><th>OS 버전</th><th>바꿀 이미지</th><th></th></tr></thead><tbody>
    ${r.devices.map(d => { const cur = sel[`${name}/${d.name}`] || d.image;
      return `<tr><td><b>${esc(d.name)}</b></td><td>${ROLE_KO[d.role] || d.role}</td><td>${esc(d.platform)}</td>
      <td class="mono">${esc(d.image)} ${pill(...(CMP[d.status] || ["", d.status]))}</td><td class="mono">${esc(d.version) || `<span class="faint">-</span>`}</td>
      <td><select onchange="S.imgSel['${esc(name)}/${esc(d.name)}']=this.value" style="min-width:200px">${d.options.map(o => `<option value="${esc(o.image)}" ${o.image === cur ? "selected" : ""}>${esc(o.image)}${o.image === d.image ? " (지금)" : ""} · ${(CMP[o.status] || ["", o.status])[1]}</option>`).join("")}</select></td>
      <td class="r" style="white-space:nowrap"><button class="btn sm" ${busy || r.busy ? "disabled" : ""} onclick="imgCheck('${esc(name)}','${esc(d.name)}',S.imgSel['${esc(name)}/${esc(d.name)}']||'${esc(d.image)}')">사전 점검</button>
        <button class="btn sm" ${busy || r.busy ? "disabled" : ""} onclick="imgCheck('${esc(name)}','${esc(d.name)}','')" title="같은 이미지로 지우고 다시 세움">교체 (RMA)</button></td></tr>`; }).join("")}</tbody></table></div>
    <div class="card"><header><h2>교체 · 이미지 이력</h2></header>${r.history.length ? `<table><thead><tr><th>시각</th><th>작업</th><th>장비</th><th>이미지</th><th>버전</th><th>결과</th><th class="r">걸린 시간</th><th></th></tr></thead><tbody>
      ${r.history.map(h => `<tr><td class="mono">${esc(h.time.slice(5))}</td><td>${h.action === "image" ? "이미지 바꾸기" : "장비 교체"}</td><td><b>${esc(h.device)}</b></td>
        <td class="mono">${h.action === "image" ? `${esc(h.image_before)} → ${esc(h.image_after)}` : esc(h.image_after)}</td><td class="mono">${esc(h.version || "")}</td>
        <td>${h.result === "done" ? pill("ok", h.compliant === false ? "끝 · 준수 차이" : "끝") : pill("bad", `실패 (${esc(h.stage || "")})`)}${h.error ? `<div class="faint" style="max-width:260px;white-space:normal">${esc(h.error)}</div>` : ""}</td>
        <td class="r mono">${h.seconds != null ? `${Math.round(h.seconds / 60)}분` : ""}</td>
        <td class="r">${h.delta ? `<button class="btn sm" onclick='deltaDrawer("${esc(name)}", ${JSON.stringify(h.delta)})'>전후</button>` : ""}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">없음</div>`}</div>`;
}
// 명령 · 검색: 여러 장비에 읽기 명령, 마지막 백업(또는 지금 설정)에서 줄 찾기
S.cli = {};
async function fabCli(name, f) {
  const st = S.cli[name] = S.cli[name] || {devs: f.devices.map(d => d.name), cmds: "show nve peers\nshow bgp l2vpn evpn summary", res: null, srch: null, q: "", regex: false, live: false, all: false};
  const r = await api("GET", `/api/fabric/${name}/runs`);
  const q = `'${esc(name)}'`;
  $("#tab").innerHTML = `<div class="card"><header><h2>명령 실행${tip("고른 장비에 읽기 명령(show · ping · traceroute · dir)을 동시에 보내고 결과를 장비별로 나란히 봅니다.<br>설정 명령은 받지 않습니다. 설정은 변경 요청(미리 보기 → 승인)으로만 바꿉니다.<br>실행한 명령은 감사 기록에 남고, 결과는 30번까지 보관합니다.")}</h2>
      <div style="display:flex;gap:6px;align-items:center"><select id="cli-pre" style="width:auto" onchange="cliPreset(${q},this.value)"><option value="">명령 묶음…</option>${r.presets.map(p => `<option value="${esc(p.key)}">${esc(p.name)}</option>`).join("")}</select>
      <select id="cli-old" style="width:auto" onchange="cliOld(${q},this.value)"><option value="">지난 실행…</option>${r.runs.map(x => `<option value="${esc(x.id)}">${esc(x.time.slice(5, 16))} · ${esc(x.cmds[0])}${x.cmds.length > 1 ? ` 외 ${x.cmds.length - 1}` : ""}</option>`).join("")}</select></div></header>
    <div style="padding:12px 18px">
      <div class="chk-grid" id="cli-devs">${f.devices.map(d => `<label class="chk"><input type="checkbox" value="${esc(d.name)}" ${st.devs.includes(d.name) ? "checked" : ""} onchange="cliDevs(${q})"><span class="mono">${esc(d.name)}</span></label>`).join("")}</div>
      <textarea id="cli-cmds" class="mono" rows="3" spellcheck="false" placeholder="한 줄에 명령 하나 (10개까지)" oninput="S.cli[${q}].cmds=this.value">${esc(st.cmds)}</textarea>
      <div style="display:flex;gap:8px;align-items:center;margin-top:8px"><button class="btn primary" id="cli-go" onclick="cliRun(${q})">${ic("play")}실행</button><span class="faint" id="cli-st"></span></div>
    </div><div id="cli-res">${st.res ? cliRes(name, st.res) : ""}</div></div>
    <div class="card"><header><h2>설정 검색${tip("기본은 마지막 백업(1시간마다 자동, 바뀐 장비만)에서 찾아 장비를 건드리지 않습니다.<br><b>지금 설정에서</b>를 고르면 장비에 running-config 를 물어 찾습니다.<br><b>모든 패브릭</b>은 맡은 패브릭 전체의 백업에서 찾습니다.")}</h2></header>
    <div style="padding:12px 18px"><form id="srch-f" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center" onsubmit="event.preventDefault();cliSearch(${q})">
      <input id="srch-q" class="mono" style="flex:1;min-width:220px" placeholder="예: vn-segment 10010 · ^interface Ethernet1/[0-9]+$" value="${esc(st.q)}">
      <label class="chk"><input type="checkbox" id="srch-re" ${st.regex ? "checked" : ""}><span>정규식</span></label>
      <label class="chk"><input type="checkbox" id="srch-live" ${st.live ? "checked" : ""}><span>지금 설정에서</span></label>
      <label class="chk"><input type="checkbox" id="srch-all" ${st.all ? "checked" : ""}><span>모든 패브릭</span></label>
      <button class="btn primary">${ic("search")}찾기</button></form></div>
    <div id="srch-res">${st.srch ? srchRes(st.srch) : ""}</div></div>`;
}
function cliDevs(name) { S.cli[name].devs = $$("#cli-devs input:checked").map(x => x.value); }
async function cliPreset(name, key) {
  const r = await api("GET", `/api/fabric/${name}/runs`), p = r.presets.find(x => x.key === key);
  if (p) { S.cli[name].cmds = p.cmds.join("\n"); $("#cli-cmds").value = S.cli[name].cmds; }
}
async function cliOld(name, id) {
  if (!id) return;
  const rec = await api("GET", `/api/fabric/${name}/runs/${id}`);
  S.cli[name].res = rec; S.cli[name].cmds = rec.cmds.join("\n"); $("#cli-cmds").value = S.cli[name].cmds;
  $("#cli-res").innerHTML = cliRes(name, rec);
}
async function cliRun(name) {
  const st = S.cli[name], cmds = $("#cli-cmds").value.split("\n").map(x => x.trim()).filter(Boolean);
  $("#cli-go").disabled = true; $("#cli-st").textContent = `장비 ${st.devs.length}대에 명령 ${cmds.length}개 보내는 중…`;
  try { st.res = await api("POST", `/api/fabric/${name}/run`, {devices: st.devs, commands: cmds}); $("#cli-res").innerHTML = cliRes(name, st.res); $("#cli-st").textContent = ""; }
  catch (x) { $("#cli-st").innerHTML = `<span class="err">${esc(x.message)}</span>`; }
  finally { const b = $("#cli-go"); if (b) b.disabled = false; }
}
function cliRes(name, rec) {
  const devs = Object.keys(rec.devices);
  return `<div class="cli-head"><span class="faint">${esc(rec.time)} · ${esc(rec.who || "")} · 장비 ${devs.length}</span><a class="btn sm" href="/api/fabric/${esc(name)}/runs/${esc(rec.id)}.txt">${ic("download")}내려받기</a></div>` +
    rec.cmds.map((c, i) => `<div class="cli-cmd"><div class="cli-c mono">${esc(c)}</div><div class="cli-grid">${devs.map(dn => { const x = rec.devices[dn][i] || {};
      return `<div class="cli-out ${x.ok ? "" : "bad"}"><div class="cli-dn"><b>${esc(dn)}</b><span class="faint mono">${x.ms != null ? `${x.ms} ms` : ""}</span></div><pre class="code">${esc(x.out || "")}</pre></div>`; }).join("")}</div></div>`).join("");
}
async function cliSearch(name) {
  const st = S.cli[name];
  st.q = $("#srch-q").value; st.regex = $("#srch-re").checked; st.live = $("#srch-live").checked; st.all = $("#srch-all").checked;
  $("#srch-res").innerHTML = `<div class="empty">찾는 중…</div>`;
  try {
    st.srch = st.all ? await api("POST", "/api/search", {q: st.q, regex: st.regex})
                     : await api("POST", `/api/fabric/${name}/search`, {q: st.q, regex: st.regex, live: st.live});
    $("#srch-res").innerHTML = srchRes(st.srch);
  } catch (x) { $("#srch-res").innerHTML = `<div class="banner warn">${esc(x.message)}</div>`; }
}
function srchRes(r) {
  if (!r.devices.length) return `<div class="empty">'${esc(r.pattern)}' 이(가) 있는 장비가 없습니다 (${r.source === "live" ? "지금 설정" : "마지막 백업"})</div>`;
  return `<div class="cli-head"><span class="faint">${r.source === "live" ? "지금 설정" : "마지막 백업"} · 장비 ${r.devices.filter(x => x.hits.length).length} · ${r.total}줄</span></div>` +
    r.devices.map(x => `<div class="srch-dev"><div class="cli-dn"><b>${x.fabric ? `${esc(x.fabric)} / ` : ""}${esc(x.device)}</b><span class="faint mono">${esc(x.when || "")}</span>${x.error ? pill("warn", x.error) : ""}</div>
      ${x.hits.map(h => `<div class="srch-hit">${h.section ? `<div class="faint mono srch-sec">${esc(h.section)}</div>` : ""}<pre class="code">${h.before.map(l => `<span class="ctx">${esc(l)}</span>`).join("\n")}${h.before.length ? "\n" : ""}<span class="hit"><span class="ln">${h.line}</span>${esc(h.text)}</span>${h.after.length ? "\n" : ""}${h.after.map(l => `<span class="ctx">${esc(l)}</span>`).join("\n")}</pre></div>`).join("")}</div>`).join("");
}

// 랩 초기화: 기준점 저장 → 미리 보기 → 빠른(장비 rollback) · 완전(다시 짓기) 초기화
async function fabBaseline(name, f, busy) {
  const {baselines: bs} = await api("GET", `/api/fabric/${name}/baselines`);
  const q = `'${esc(name)}'`, dis = busy || !f.mgmt ? "disabled" : "";
  $("#tab").innerHTML = `<div class="card"><header><h2>기준점${tip("<b>기준점</b> 지금 의도와 장비마다 running-config 를 이름 붙여 저장합니다. 장비에는 체크포인트 파일(bootflash:lk-base-…)로, 컨트롤러에도 사본을 둡니다.<br><b>빠른 초기화</b> 장비가 그 파일로 rollback 해 차이만 되돌리고 저장합니다. 의도도 기준점 것으로 돌아가고, 끝나면 준수 점검을 합니다. 1~2분.<br><b>완전 초기화</b> 장비가 망가져 접속이 안 될 때. 의도를 기준점으로 되돌리고 PNET 랩을 지워 다시 짓습니다 (NX-OSv 20분 안팎).<br>되돌리기 전 상태는 백업에 남습니다.")} <span class="muted">${bs.length}</span></h2>
      <button class="btn sm primary" onclick="baseSave(${q})" ${dis}>${ic("plus")}지금 상태를 기준점으로</button></header>
    ${bs.length ? `<table><thead><tr><th>이름</th><th>저장</th><th>장비</th><th>초기화</th><th></th></tr></thead><tbody>${bs.map(b => `<tr>
      <td><b>${esc(b.label)}</b><div class="faint mono">${esc(b.id)}</div></td>
      <td class="mono">${esc((b.time || "").slice(5, 16))}${b.who ? `<div class="faint">${esc(b.who)}</div>` : ""}</td>
      <td>${(b.devices || []).map(d => `<span class="tag">${esc(d)}</span>`).join("")}</td>
      <td>${b.resets ? `${b.resets}번 · <span class="mono">${esc((b.last_reset || "").slice(5, 16))}</span>` : `<span class="faint">-</span>`}${b.rebuilt ? `<div class="faint">다시 지음 ${esc(b.rebuilt.slice(5, 16))}</div>` : ""}</td>
      <td class="r" style="white-space:nowrap"><button class="btn sm" onclick="basePreview(${q},'${esc(b.id)}')" ${dis}>미리 보기</button>
        <button class="btn sm primary" onclick="baseReset(${q},'${esc(b.id)}','${esc(b.label)}','quick')" ${dis}>${ic("rotate-ccw")}빠른 초기화</button>
        <button class="btn sm danger" onclick="baseReset(${q},'${esc(b.id)}','${esc(b.label)}','full')" ${busy ? "disabled" : ""}>완전 초기화</button>
        <button class="btn sm ghost" title="기준점 지우기" aria-label="기준점 지우기" onclick="baseDel(${q},'${esc(b.id)}','${esc(b.label)}')" ${busy ? "disabled" : ""}>${ic("x")}</button></td></tr>`).join("")}</tbody></table>`
      : emptyCta("rotate-ccw", "기준점이 없습니다", "수업 시작 전처럼 깨끗한 상태에서 기준점을 저장해 두면, 실습 뒤 한 번에 그 상태로 되돌릴 수 있습니다.", `<button class="btn primary" onclick="baseSave(${q})" ${dis}>${ic("plus")}지금 상태를 기준점으로</button>`)}</div>`;
}
async function baseSave(name) {
  const label = prompt("기준점 이름 (예: 수업 시작)", "수업 시작");
  if (label === null) return;
  try { const j = await api("POST", `/api/fabric/${name}/baselines`, {label}); showJob(j.id, () => fabricPage(name, "baseline")); } catch (x) { alert(x.message); }
}
async function basePreview(name, id) {
  try {
    const j = await api("POST", `/api/fabric/${name}/baselines/${id}/preview`, {});
    showJob(j.id, jj => {
      if (jj.state !== "done") return;
      const ds = (jj.result || {}).devices || {};
      drawer("초기화 미리 보기", `${esc(name)} · <span class="mono">${esc(id)}</span>`,
        Object.entries(ds).map(([dn, x]) => `<h3 class="sect">${esc(dn)} ${x.ok ? (x.lines ? pill("warn", `되돌릴 줄 ${x.lines}`) : pill("ok", "차이 없음")) : pill("bad", "확인 못 함")}</h3>
          ${x.text ? `<pre class="code" style="max-height:40vh">${esc(x.text)}</pre>` : ""}`).join("") || `<div class="empty">없음</div>`,
        `<button class="btn" onclick="closeDrawer()">닫기</button>`, true);
    });
  } catch (x) { alert(x.message); }
}
async function baseReset(name, id, label, mode) {
  const msg = mode === "full"
    ? `완전 초기화: 의도를 기준점 '${label}' 으로 되돌리고 PNET 랩 labkit-${name}.unl 을 지워 다시 짓습니다. NX-OSv 는 20분 안팎 걸리고, 그동안 패브릭을 쓸 수 없습니다.`
    : `빠른 초기화: 장비마다 기준점 '${label}' 으로 되돌리고(rollback) 저장합니다. 의도도 기준점 것으로 돌아갑니다. 지금 상태는 백업에 남습니다.`;
  if (!confirm(msg)) return;
  try { const j = await api("POST", `/api/fabric/${name}/baselines/${id}/reset`, {mode}); showJob(j.id, () => fabricPage(name, "baseline")); } catch (x) { alert(x.message); }
}
async function baseDel(name, id, label) {
  if (!confirm(`기준점 '${label}' 을 지웁니다 (장비의 파일과 컨트롤러 사본).`)) return;
  try { const j = await api("POST", `/api/fabric/${name}/baselines/${id}/delete`, {}); showJob(j.id, () => fabricPage(name, "baseline")); } catch (x) { alert(x.message); }
}
async function imgCheck(name, dev, image) {
  drawer(image ? "이미지 바꾸기 · 사전 점검" : "장비 교체 · 사전 점검", `${esc(name)} · ${esc(dev)}`, `<div class="empty">장비에 묻는 중…</div>`);
  let r;
  try { r = await api("POST", `/api/fabric/${name}/images/precheck`, {device: dev, image}); }
  catch (x) { drawer("사전 점검", esc(dev), `<div class="banner warn">${esc(x.message)}</div>`, `<button class="btn" onclick="closeDrawer()">닫기</button>`); return; }
  const L = {ok: ["ok", "통과"], warn: ["warn", "주의"], bad: ["bad", "막힘"], info: ["", "정보"]};
  const nw = r.checks.filter(c => c.level === "warn").length, nb = r.checks.filter(c => c.level === "bad").length;
  const title = r.kind === "image" ? "이미지 바꾸기 · 사전 점검" : "장비 교체 · 사전 점검";
  drawer(title, `${esc(name)} · ${esc(dev)} · 예상 ${r.minutes}분`,
    `<div class="card"><table><tbody>${r.checks.map(c => `<tr><td style="width:130px"><b>${esc(c.item)}</b></td><td>${pill(...L[c.level])}</td><td>${esc(c.detail)}</td></tr>`).join("")}</tbody></table></div>
    ${nb ? `<div class="banner warn">막힌 항목 ${nb}개. 실행할 수 없습니다</div>` : nw ? `<div class="banner">주의 ${nw}개. 내용을 보고 실행하세요</div>` : ""}
    <div class="hint">실행하면 ${esc(dev)} 를 끄고 디스크를 지운 뒤 ${r.kind === "image" ? `<b>${esc(r.image)}</b> 로` : "같은 이미지로"} 다시 세웁니다. 끝나면 변경 이력 · 이 탭의 이력에 전후 비교가 남습니다.</div>`,
    `<button class="btn" onclick="closeDrawer()">닫기</button><button class="btn ${nb ? "" : "primary"}" ${nb ? "disabled" : ""} onclick="imgRun('${esc(name)}','${esc(dev)}','${r.kind === "image" ? esc(r.image) : ""}')">실행</button>`);
}
async function imgRun(name, dev, image) {
  if (!confirm(`${dev} 를 ${image ? image + " 로 " : ""}다시 세웁니다. 작업 동안 이 장비를 지나는 통신은 끊깁니다. 진행할까요?`)) return;
  try { const j = await api("POST", `/api/fabric/${name}/replace`, {device: dev, image}); showJob(j.id, () => { location.hash = `#/fabrics/${name}/images`; route(); }); }
  catch (x) { alert(x.message); }
}

// 준수
async function fabCompliance(name, f, busy) {
  const hist = await api("GET", `/api/fabric/${name}/history`).catch(() => []);
  const last = S.lastCheck[name], lastLog = hist.find(h => h.action === "check");
  const STG = {mgmt: "관리망", underlay: "언더레이", overlay: "오버레이", tenant: "테넌트"};
  let body;
  if (last) {
    body = `<table><thead><tr><th>장비</th><th>상태</th>${Object.values(STG).map(s => `<th class="r">${s} 빠진 줄</th>`).join("")}<th>의도에 없는 것</th><th>접속</th><th></th></tr></thead><tbody>
      ${Object.entries(last.devices).map(([dn, x]) => `<tr><td><b>${esc(dn)}</b></td><td>${x.ok ? pill("ok", "준수") : pill("bad", "차이 있음")}</td>
        ${Object.keys(STG).map(s => `<td class="r mono">${(x.stages[s] || []).length || ""}</td>`).join("")}
        <td>${x.extra.map(e => `<span class="tag">${esc(e)}</span>`).join("") || ""}</td><td class="muted">${x.via === "api" ? "API" : "콘솔"}</td>
        <td class="r">${x.ok ? "" : `<button class="btn sm" onclick="showDrift('${esc(name)}','${esc(dn)}')">차이</button>`}</td></tr>`).join("")}</tbody></table>`;
  } else if (lastLog) {
    body = `<table><thead><tr><th>장비</th><th>상태</th><th class="r">빠진 줄</th><th class="r">의도에 없는 것</th></tr></thead><tbody>
      ${Object.entries(lastLog.devices || {}).map(([dn, x]) => `<tr><td><b>${esc(dn)}</b></td><td>${x.ok ? pill("ok", "준수") : pill("bad", "차이 있음")}</td>
        <td class="r mono">${x.missing || ""}</td><td class="r mono">${x.extra || ""}</td></tr>`).join("")}</tbody></table>`;
  } else body = `<div class="empty">아직 점검하지 않았습니다</div>`;
  $("#tab").innerHTML = `<div class="card"><header><h2>준수 점검${tip("장비 running-config 에 의도한 관리망 · 언더레이 · 오버레이 · 테넌트 줄이 모두 있는지, 의도에 없는 VRF · VNI 가 있는지 봅니다. 수집기가 5분마다 같은 점검을 합니다.<br><b>의도대로 맞추기</b> 빠진 줄을 넣고 의도에 없는 VRF · VNI 를 지우는 변경 요청을 만듭니다.")} ${lastLog ? `<span class="muted">${esc(lastLog.time)} · ${lastLog.result === "ok" ? "모두 준수" : "차이 있음"}</span>` : ""}</h2>
      <div style="display:flex;gap:6px"><button class="btn sm" onclick="remediate('${esc(name)}')" ${busy || !f.mgmt || !lastLog || lastLog.result === "ok" ? "disabled" : ""}>의도대로 맞추기</button>
      <button class="btn sm primary" onclick="fabJob('${esc(name)}','check')" ${busy || !f.mgmt ? "disabled" : ""}>지금 점검</button></div></header>${body}</div>`;
}
function showDrift(name, dn) {
  const x = S.lastCheck[name].devices[dn];
  drawer(`${dn} · 의도와 차이`, "장비에 없는 의도 줄 (넣어야 할 줄)", Object.entries(x.stages).filter(([, l]) => l.length).map(([s, l]) =>
    `<div class="card"><header><h2>${esc(s)}</h2><span class="muted">${l.length}줄</span></header><pre class="code diff">${l.map(z => `<span class="add">${esc(z)}</span>`).join("\n")}</pre></div>`).join("") +
    (x.extra.length ? `<div class="card"><header><h2>의도에 없는 것</h2></header><div style="padding:10px 14px">${x.extra.map(e => `<span class="tag">${esc(e)}</span>`).join("")}</div></div>` : ""),
    `<button class="btn" onclick="closeDrawer()">닫기</button>`, true);
}

// 백업 · 이력 · 설정
async function fabBackups(name, f, busy) {
  const bs = await api("GET", `/api/fabric/${name}/backups`).catch(() => []);
  $("#tab").innerHTML = `<div class="card"><header><h2>백업 <span class="muted">${bs.length}</span></h2>
      <button class="btn sm primary" onclick="fabJob('${esc(name)}','backup')" ${busy || !f.mgmt ? "disabled" : ""}>지금 백업</button></header>
    ${bs.length ? `<table><thead><tr><th>시각</th><th>종류</th><th>장비</th></tr></thead><tbody>${bs.map(b => {
      const [d, t, ...k] = b.id.split("-");
      return `<tr><td class="mono">${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)} ${t.slice(0, 2)}:${t.slice(2, 4)}:${t.slice(4)}</td>
        <td>${{"before-tenant": "테넌트 적용 전", "before-remediate": "맞추기 전", auto: "변경 감지 (자동)", manual: "수동"}[k.join("-")] || esc(k.join("-"))}</td>
        <td>${b.devices.map(dn => `<button class="btn sm ghost" onclick="showBackup('${esc(name)}','${esc(b.id)}','${esc(dn)}')">${esc(dn)}</button>`).join("")}</td></tr>`;
    }).join("")}</tbody></table>` : `<div class="empty">백업이 없습니다</div>`}</div>`;
}
async function showBackup(name, id, dn, mode) {
  const dl = `<a href="/api/fabric/${esc(name)}/backups/${esc(id)}/${esc(dn)}" download="${esc(dn)}-${esc(id)}.cfg">내려받기</a>`;
  const sw = m => `<button class="btn sm ${mode === m ? "primary" : ""}" onclick="showBackup('${esc(name)}','${esc(id)}','${esc(dn)}','${m}')">${m === "diff" ? "이전 백업과 비교" : "전체"}</button>`;
  let body;
  if (mode === "diff") {
    const d = await api("GET", `/api/fabric/${name}/diff?device=${encodeURIComponent(dn)}&b=${encodeURIComponent(id)}`);
    body = !d.a ? `<div class="empty">이전 백업이 없습니다</div>` : !d.diff ? `<div class="empty">${esc(d.a)} 와 같습니다</div>` :
      `<pre class="code diff" style="max-height:none">${d.diff.split("\n").map(l => `<span class="${l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : "ctx"}">${esc(l)}</span>`).join("\n")}</pre>`;
  } else body = `<pre class="code" style="max-height:none">${esc(await api("GET", `/api/fabric/${name}/backups/${id}/${dn}`))}</pre>`;
  drawer(`${dn} · running-config`, `<span class="mono">${esc(id)}</span> · ${dl}`, `<div style="display:flex;gap:6px;margin-bottom:10px">${sw("full")}${sw("diff")}</div>` + body,
    `<button class="btn" onclick="closeDrawer()">닫기</button>`, true);
}

// 로그 (장비 syslog → 컨트롤러)
async function fabLogs(name, f) {
  const sel = S.logSel || (S.logSel = {device: "", sev: 6, quiet: true});
  const all = await api("GET", `/api/monitor/logs?fabric=${encodeURIComponent(name)}&device=${encodeURIComponent(sel.device)}&sev=${sel.sev}&limit=500`).catch(() => []);
  const self = /VSHD_SYSLOG_CONFIG_I: Configured from vty by \S+ on nginx/;      // 수집기 NX-API 호출마다 찍힘
  const rows = (sel.quiet ? all.filter(r => !self.test(r.msg)) : all).slice(0, 300);
  const SV = ["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"];
  const sp = v => v <= 3 ? pill("bad plain", SV[v]) : v === 4 ? pill("warn plain", SV[v]) : pill("plain", SV[v]);
  $("#tab").innerHTML = `<div class="card"><header><h2>syslog <span class="muted">${rows.length}건 · 최근 순</span></h2>
      <div style="display:flex;gap:8px"><select id="ld" style="width:auto"><option value="">모든 장비</option>${f.devices.map(d => `<option ${d.name === sel.device ? "selected" : ""}>${esc(d.name)}</option>`).join("")}</select>
      <select id="ls" style="width:auto">${[[3, "err 이상"], [4, "warning 이상"], [5, "notice 이상"], [6, "info 이상"], [7, "전부"]].map(([v, t]) => `<option value="${v}" ${v == sel.sev ? "selected" : ""}>${t}</option>`).join("")}</select>
      <label class="muted" style="display:flex;align-items:center;gap:4px;font-size:12.5px;white-space:nowrap"><input type="checkbox" id="lq" ${sel.quiet ? "checked" : ""} style="width:auto"> API 호출 기록 숨김</label></div></header>
    ${rows.length ? `<table><thead><tr><th>시각</th><th>장비</th><th>등급</th><th>내용</th></tr></thead><tbody>${rows.map(r =>
      `<tr><td class="mono" style="white-space:nowrap">${new Date(r.time * 1000).toLocaleString("sv-SE")}</td><td class="mono">${esc(r.device)}</td><td>${sp(r.sev)}</td><td class="mono" style="font-size:11.5px;word-break:break-all">${esc(r.msg)}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">${f.mgmt ? "받은 로그가 없습니다 (장비는 관리 기본 설정 단계에서 컨트롤러로 보내게 됩니다)" : "관리망이 없는 패브릭"}</div>`}</div>`;
  $("#ld").onchange = e => { sel.device = e.target.value; fabLogs(name, f); };
  $("#ls").onchange = e => { sel.sev = +e.target.value; fabLogs(name, f); };
  $("#lq").onchange = e => { sel.quiet = e.target.checked; fabLogs(name, f); };
}

async function fabHistory(name) {
  const hs = await api("GET", `/api/fabric/${name}/history`).catch(() => []);
  const ACT = {"tenant.apply": "의도 적용", check: "준수 점검", backup: "백업", "backup.auto": "설정 변경 감지", remediate: "의도대로 맞춤", image: "이미지 바꾸기", rma: "장비 교체", "baseline.save": "기준점 저장", "baseline.reset": "랩 초기화", "baseline.delete": "기준점 지우기"};
  const RES = {done: ["ok", "완료"], ok: ["ok", "준수"], drift: ["warn", "차이 있음"], failed: ["bad", "실패"]};
  $("#tab").innerHTML = `<div class="card"><header><h2>변경 이력 <span class="muted">${hs.length}</span></h2></header>
    ${hs.length ? `<table><thead><tr><th>시각</th><th>작업</th><th>결과</th><th>실행</th><th>내용</th><th>백업</th><th></th></tr></thead><tbody>${hs.map(h => {
      const det = (h.action === "tenant.apply" || h.action === "remediate") ? (h.note ? h.note + " · " : "") + ((h.changes || []).join(", ") || "장비 차이 맞춤") :
        h.action === "check" ? Object.entries(h.devices || {}).filter(([, x]) => !x.ok).map(([d, x]) => `${d} −${x.missing} ?${x.extra}`).join(", ") || "모든 장비 준수" :
        h.action === "backup.auto" ? `바뀐 장비: ${Object.keys(h.devices || {}).join(", ")}` : "";
      return `<tr><td class="mono" style="white-space:nowrap">${esc(h.time)}</td><td>${esc(ACT[h.action] || h.action)}</td><td>${pill(...(RES[h.result] || ["", h.result]))}</td>
        <td class="muted">${esc(h.who || "")}</td><td class="mono" style="font-size:11.5px">${esc(det)}${h.error ? `<div style="color:var(--bad)">${esc(h.error)}</div>` : ""}</td>
        <td class="mono">${h.backup ? `<a href="#/fabrics/${esc(name)}/backups">${esc(h.backup.slice(0, 15))}</a>` : ""}</td>
        <td class="r" style="white-space:nowrap">${h.delta ? `<button class="btn sm" title="나빠짐 ${h.delta.bad} · 줄어듦 ${h.delta.warn} · 늘어남 ${h.delta.info}" onclick='deltaDrawer(${JSON.stringify(name)}, ${JSON.stringify(h.delta)})'>전후${h.delta.bad ? " ⚠" : ""}</button> ` : ""}${h.action === "tenant.apply" && h.tenants_before && (h.changes || []).length ? `<button class="btn sm" onclick="rollback('${esc(name)}','${esc(h.time)}')">되돌리기</button>` : ""}</td></tr>`;
    }).join("")}</tbody></table>` : `<div class="empty">기록이 없습니다</div>`}</div>`;
}

async function fabConfig(name, f, busy) {
  const q = `'${esc(name)}'`;
  $("#tab").innerHTML = `<div class="cols" style="grid-template-columns:minmax(0,1.3fr) minmax(0,1fr);align-items:start">
    <div class="card"><header><h2>주소 계획</h2><button class="btn primary sm" onclick="fabUp(${q}, true)" ${busy ? "disabled" : ""} title="이 계획대로 PNETLab 에 랩을 만들고 Day-0 부터 호스트 ping 까지">PNET 에 짓기</button></header><pre class="code" style="max-height:70vh">${esc(f.plan)}</pre></div>
    <div class="card"><header><h2>생성 설정</h2><select id="cs" style="width:auto">${Object.keys(f.configs).map(n => `<option>${esc(n)}</option>`).join("")}</select></header><pre class="code" id="cfg" style="max-height:70vh"></pre></div></div>
    <div class="card dz"><header><h2>위험 구역</h2></header>
      <div class="dz-row"><div><b>다시 만들기</b><div class="faint">PNET 랩을 지우고 처음부터 다시 짓습니다. 장비 설정은 의도에서 다시 만들어집니다. NX-OSv 가 있으면 20분 넘게 걸립니다.</div></div>
        <button class="btn danger" onclick="fabUp(${q})" ${busy ? "disabled" : ""}>다시 만들기</button></div>
      <div class="dz-row"><div><b>패브릭 삭제</b><div class="faint">PNET 랩 labkit-${esc(name)}.unl 을 노드째 지우고, 의도 · 이력 · 백업도 지웁니다. 되돌릴 수 없습니다.</div></div>
        <button class="btn danger" onclick="fabRm(${q})" ${busy ? "disabled" : ""}>삭제</button></div></div>`;
  const show = () => $("#cfg").textContent = f.configs[$("#cs").value];
  $("#cs").onchange = show; show();
}

async function fabJob(name, act) {
  try {
    const j = await api("POST", `/api/fabric/${name}/${act}`, {});
    showJob(j.id, jj => {
      if (act === "check" && jj.state === "done") { S.lastCheck[name] = jj.result; location.hash = `#/fabrics/${name}/compliance`; }
      if (act === "backup" && jj.state === "done") location.hash = `#/fabrics/${name}/backups`;
      if (act === "techsupport" && jj.state === "done") setTimeout(() => fabTech(name), 600);
    });
  } catch (x) { alert(x.message); }
}
async function fabPush(name) {
  if (!confirm(`labkit-${name}.unl 의 장비에 관리망·언더레이·오버레이·테넌트 설정을 다시 넣고 호스트까지 확인합니다. 랩과 Day-0 는 그대로 둡니다.`)) return;
  try { const j = await api("POST", `/api/fabric/${name}/push`, {}); showJob(j.id); } catch (x) { alert(x.message); }
}
async function fabUp(name, first) {
  if (!confirm(first ? `이 계획대로 PNETLab 에 labkit-${name}.unl 을 만듭니다 (같은 이름의 랩이 있으면 지우고 새로). NX-OSv 가 있으면 20분 넘게 걸립니다.`
                     : `PNETLab 의 labkit-${name}.unl 을 지우고 처음부터 다시 만듭니다. NX-OSv 가 있으면 20분 넘게 걸립니다.`)) return;
  try { const j = await api("POST", `/api/fabric/${name}/up`, {replace: true}); showJob(j.id); } catch (x) { alert(x.message); }
}
async function fabRm(name) {
  if (prompt(`패브릭을 지웁니다 (PNET 랩 labkit-${name}.unl 과 노드 · 의도). 확인하려면 이름 ${name} 을 입력하세요.`) !== name) return;
  try { const j = await api("DELETE", `/api/fabric/${name}`); showJob(j.id, () => { location.hash = "#/fabrics"; }); } catch (x) { alert(x.message); }
}

// ---- 패킷 캡처: PNET 호스트의 탭에서 tcpdump → pcap
async function fabCapture(name, f) {
  S.cap = S.cap || {};
  const d = await api("GET", `/api/fabric/${name}/captures`);
  const st = S.cap[name] = S.cap[name] || {dev: (d.targets.find(t => !t.host) || d.targets[0] || {}).device, port: "", secs: 30, flt: ""};
  const t = d.targets.find(x => x.device === st.dev) || d.targets[0] || {ports: []};
  if (!t.ports.some(p => p.name === st.port)) st.port = (t.ports.find(p => p.peer && p.peer !== "관리망") || t.ports[0] || {}).name || "";
  const q = `'${esc(name)}'`, isAdmin = !S.me || S.me.role === "admin", canRun = !S.me || S.me.role !== "viewer";
  const kb = b => b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : b >= 1024 ? `${Math.round(b / 1024)} KB` : `${b} B`;
  $("#tab").innerHTML = (d.ready ? "" : `<div class="banner warn">PNET 호스트 SSH 설정이 없습니다.${isAdmin ? " 아래 <b>PNET 호스트 SSH</b> 에 넣으세요." : " 관리자에게 설정을 부탁하세요."}</div>`) +
    `<div class="card"><header><h2>캡처${tip(`가상 장비의 포트는 PNET 호스트에서 탭(vunl<노드>_<포트>)으로 보입니다. 컨트롤러가 PNET 호스트에 SSH 로 붙어 그 탭에서 tcpdump 를 돌립니다.<br>한 번에 하나 · 최대 ${d.limits.seconds}초 · 최대 ${d.limits.bytes / 1048576} MB. 받은 pcap 은 Wireshark 로 엽니다. 최근 10개를 남깁니다.<br>VXLAN 은 스파인 쪽 포트에서 보면 바깥 머리(UDP 4789)와 안쪽 프레임을 함께 볼 수 있습니다.`)}</h2></header>
    <div style="padding:12px 18px"><div class="cap-form">
      <div><label>장비</label><select id="cap-dev" onchange="capPick(${q},this.value)">${d.targets.map(x => `<option value="${esc(x.device)}" ${x.device === st.dev ? "selected" : ""}>${esc(x.device)}${x.host ? " (호스트)" : ""}</option>`).join("")}</select></div>
      <div><label>포트</label><select id="cap-port" onchange="S.cap[${q}].port=this.value">${t.ports.map(p => `<option value="${esc(p.name)}" ${p.name === st.port ? "selected" : ""}>${esc(p.name)}${p.peer ? ` → ${esc(p.peer)}` : ""}</option>`).join("")}</select></div>
      <div><label>시간</label><select id="cap-secs" onchange="S.cap[${q}].secs=+this.value">${[10, 30, 60].filter(s => s <= d.limits.seconds).map(s => `<option value="${s}" ${s === st.secs ? "selected" : ""}>${s}초</option>`).join("")}</select></div>
      <div class="grow"><label>필터 (tcpdump 식, 비우면 전부)</label><input id="cap-flt" class="mono" placeholder="예: udp port 4789 · tcp port 179 · icmp · host 192.168.10.101" value="${esc(st.flt)}" oninput="S.cap[${q}].flt=this.value"></div>
    </div>
    <div style="display:flex;gap:8px;align-items:center;margin-top:10px">${canRun ? `<button class="btn primary" id="cap-go" ${d.ready && !d.busy ? "" : "disabled"} onclick="capGo(${q})">${ic("radio-tower")}캡처 시작</button>` : ""}
      <span class="faint" id="cap-st">${d.busy ? "다른 캡처가 진행 중" : ""}</span></div></div></div>
    <div class="card"><header><h2>받은 캡처 <span class="muted">${d.captures.length}</span></h2></header>${d.captures.length ? `<table><thead><tr><th>시각</th><th>어디</th><th>필터</th><th class="r">패킷</th><th class="r">크기</th><th>많이 보인 것</th><th></th></tr></thead><tbody>
      ${d.captures.map(c => `<tr><td class="mono">${esc(c.time.slice(5, 16))}</td><td class="mono"><b>${esc(c.device)}</b> ${esc(c.port)}<div class="faint">${c.seconds}초 · ${esc(c.who || "")}</div></td>
        <td class="mono">${esc(c.filter || "-")}</td><td class="r mono">${c.packets}</td><td class="r mono">${kb(c.bytes)}${c.cut ? ` ${pill("warn plain", "잘림")}` : ""}</td>
        <td class="cap-proto">${(c.protocols || []).slice(0, 5).map(([p, n]) => `<span class="mono">${esc(p)} <b>${n}</b></span>`).join("")}</td>
        <td class="r" style="white-space:nowrap"><button class="btn sm" onclick='capShow(${JSON.stringify(c)})'>요약</button>
          <a class="btn sm" href="/api/fabric/${esc(name)}/captures/${esc(c.id)}.pcap">${ic("download")}pcap</a></td></tr>`).join("")}</tbody></table>`
      : emptyBox("아직 받은 캡처가 없습니다", "radio-tower")}</div>` +
    (isAdmin ? `<div class="card"><header><h2>PNET 호스트 SSH${tip("탭을 보려면 PNET 호스트의 root(또는 tcpdump 권한이 있는 계정)가 필요합니다. 암호는 컨트롤러 안에 잠가 둡니다.<br>암호를 비우면 컨트롤러 SSH 키로 붙습니다 (PNET 호스트의 authorized_keys 에 키를 넣은 경우). 처음 붙는 호스트 키는 기억해 두고 바뀌면 거부합니다.")}</h2></header>
      <div style="padding:12px 18px;max-width:640px" id="cap-cfg">불러오는 중…</div></div>` : "");
  if (isAdmin) capCfg();
}
async function capCfg() {
  const c = await api("GET", "/api/system/capture").catch(() => null), el = $("#cap-cfg");
  if (!el || !c) return;
  el.innerHTML = `<div class="row2"><div><label>호스트${c.host_default ? ` <span class="faint">(PNET 연결 주소)</span>` : ""}</label><input class="mono" id="cc-host" value="${esc(c.host)}"></div>
      <div><label>포트</label><input class="mono" id="cc-port" value="${esc(c.port)}"></div>
      <div><label>계정</label><input class="mono" id="cc-user" value="${esc(c.user)}"></div>
      <div><label>암호</label><input type="password" id="cc-pw" autocomplete="new-password" placeholder="${c.password ? "설정됨 · 바꿀 때만" : "비우면 컨트롤러 키"}"></div></div>
    <div class="err" id="cc-err"></div>
    <div style="display:flex;gap:8px"><button class="btn primary" onclick="capCfgSave()">저장</button><button class="btn" onclick="capCfgSave(true)">${ic("plug")}연결 시험</button></div>`;
}
async function capCfgSave(test) {
  const pw = $("#cc-pw").value, e = $("#cc-err");
  try {
    await api("POST", "/api/system/capture", {host: $("#cc-host").value.trim(), port: $("#cc-port").value.trim(), user: $("#cc-user").value.trim(), password: pw || "********"});
    if (!test) { route(); return; }
    e.innerHTML = `<span class="faint">시험 중…</span>`;
    const r = await api("POST", "/api/system/capture/test", {});
    e.innerHTML = r.ok ? `<span class="okline">${ic("circle-check")}${esc(r.message)}</span>` : esc(r.message);
  } catch (x) { e.textContent = x.message; }
}
function capPick(name, dev) { S.cap[name].dev = dev; S.cap[name].port = ""; route(); }
async function capGo(name) {
  const st = S.cap[name];
  st.port = $("#cap-port").value; st.flt = $("#cap-flt").value.trim();
  try {
    const j = await api("POST", `/api/fabric/${name}/capture`, {device: st.dev, port: st.port, seconds: st.secs, filter: st.flt});
    $("#cap-go").disabled = true;
    $("#cap-st").textContent = `${st.secs}초 동안 받는 중…`;
    showJob(j.id, jj => { if (jj.state === "done") { route(); capShow(jj.result); } });
  } catch (x) { alert(x.message); }
}
function capShow(c) {
  const bar = (n, tot) => `<span class="cap-bar"><i style="width:${Math.max(2, Math.round(n * 100 / Math.max(1, tot)))}%"></i></span>`;
  drawer(`캡처 ${c.device} ${c.port}`, `${esc(c.time)} · ${c.seconds}초${c.filter ? ` · ${esc(c.filter)}` : ""} · 탭 <span class="mono">${esc(c.tap)}</span>`,
    `<div class="kpis"><div class="kpi"><div class="k">패킷</div><div class="v">${c.packets}</div><div class="d">${c.cut ? "10 MB 에서 자름" : "온전히 받음"}</div></div>
      <div class="kpi"><div class="k">보인 시간</div><div class="v">${c.seconds_seen ?? c.seconds}<small>초</small></div><div class="d">첫 패킷 ~ 마지막 패킷</div></div></div>
    <div class="card"><header><h2>프로토콜</h2></header>${(c.protocols || []).length ? `<table><tbody>${c.protocols.map(([p, n]) => `<tr><td class="mono" style="width:120px">${esc(p)}</td><td>${bar(n, c.packets)}</td><td class="r mono" style="width:70px">${n}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">없음</div>`}</div>
    <div class="card"><header><h2>많이 주고받은 쌍 (IPv4)</h2></header>${(c.talkers || []).length ? `<table><tbody>${c.talkers.map(([p, n]) => `<tr><td class="mono">${esc(p)}</td><td class="r mono">${n}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">없음</div>`}</div>`,
    `<a class="btn primary" href="/api/fabric/${esc(location.hash.split("/")[2] || "")}/captures/${esc(c.id)}.pcap">${ic("download")}pcap 받기</a><button class="btn" onclick="closeDrawer()">닫기</button>`, true);
}

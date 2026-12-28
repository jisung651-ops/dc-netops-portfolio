// labkit 포털 — 공통: 도우미 · 로그인 · 틀(메뉴·머리글·빠른 찾기) · 환경 설정 · 서랍 · 작업 로그 · 첫 화면
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
// 사람이 마지막으로 만진 때 — 요청마다 X-LK-Idle 로 보낸다. 저절로 새로 고침만 도는 화면은 서버가 정한 시간 뒤 로그아웃
let LAST_INPUT = Date.now();
["pointerdown", "keydown", "wheel", "touchstart"].forEach(ev => addEventListener(ev, () => { LAST_INPUT = Date.now(); }, {passive: true, capture: true}));
const api = async (method, path, body) => {
  const r = await fetch(path, {method, headers: {"Content-Type": "application/json", "X-LK-Idle": String(Math.floor((Date.now() - LAST_INPUT) / 1000))},
                               body: body ? JSON.stringify(body) : undefined});
  const ct = r.headers.get("Content-Type") || "";
  const d = ct.includes("json") ? await r.json().catch(() => ({})) : await r.text();
  if (r.status === 401) { showLogin(d && d.why ? d.error : ""); throw new Error((d && d.error) || "로그인이 필요합니다"); }
  if (!r.ok) throw new Error((d && d.error) || r.statusText);
  return d;
};
const S = {version: "", timer: null, drawerJob: null, fab: {}, staged: {}, lastCheck: {}, preview: {}, images: null, ifData: {}, ifStaged: {}, ifDev: {}, dsel: {}, hostStaged: {}, psel: {}, pres: {}, ffDev: {}, ffStaged: {}, fabList: null};

const JOB = {"node.create": "노드 만들기", "node.rm": "노드 지우기", "app.up": "앱 켜기", "app.down": "앱 내리기",
  "fabric.up": "패브릭 만들기", "fabric.down": "패브릭 지우기", "fabric.verify": "패브릭 검증", "fabric.push": "설정 다시 적용", "fabric.check": "준수 점검",
  "fabric.backup": "설정 백업", "fabric.tenant.preview": "테넌트 변경 미리 보기", "fabric.tenant.apply": "테넌트 변경 적용",
  "fabric.remediate.preview": "의도대로 맞추기 미리 보기", "fabric.request.approve": "변경 요청 승인·적용",
  "fabric.replace": "장비 교체 · 이미지", "fabric.import": "장비에서 가져오기", "fabric.orch.deploy": "멀티 사이트 배포", "fabric.snapshot": "스냅숏", "fabric.techsupport": "기술 지원 묶음",
  "fabric.baseline.save": "기준점 저장", "fabric.baseline.preview": "초기화 미리 보기", "fabric.baseline.reset": "랩 초기화", "fabric.baseline.delete": "기준점 지우기",
  "capture.run": "패킷 캡처"};
const STATE = {running: ["info", "진행 중"], done: ["ok", "완료"], failed: ["bad", "실패"]};
const pill = (cls, text) => `<span class="pill ${cls}">${esc(text)}</span>`;
const jobPill = s => pill(...(STATE[s] || ["", s]));
const p2 = n => String(n).padStart(2, "0");
// 시간: 환경 설정에 따라 "3분 전" 또는 "17:02:11" (오늘이 아니면 "12/27 17:02")
const ago = t => {
  if (P.time === "abs") {
    const d = new Date(t * 1000), now = new Date();
    return d.toDateString() === now.toDateString() ? `${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}`
      : `${d.getMonth() + 1}/${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
  }
  const s = Math.max(0, Math.round(Date.now()/1000 - t));
  return s < 60 ? `${s}초 전` : s < 3600 ? `${Math.round(s/60)}분 전` : s < 86400 ? `${Math.round(s/3600)}시간 전` : `${Math.round(s/86400)}일 전`;
};
const dur = j => { const s = Math.round((j.ended || Date.now()/1000) - j.started); return s < 120 ? `${s}초` : `${Math.floor(s/60)}분 ${s % 60}초`; };
const clone = x => JSON.parse(JSON.stringify(x));
const emptyBox = (text, icon = "box") => `<div class="empty">${ic(icon)}${text}</div>`;
// 빈 화면: 무엇이 없는지 · 왜 · 다음에 할 일 (단추)
const emptyCta = (icon, title, text, action = "") => `<div class="empty-cta">${ic(icon)}<b>${title}</b><span>${text}</span>${action}</div>`;
// ---- 도움말 말풍선: tip(html) = 제목 옆 ⓘ (밑에 띄움). 카드는 data-tip 속성 + 바로 밑 자식 .tip-b (카드 옆에 띄움). 올리거나 포커스하면 보임
const tip = html => `<span class="tip" tabindex="0" role="note" aria-label="설명">${ic("circle-help")}<span class="tip-b">${html}</span></span>`;
(() => {
  let pop = null, cur = null;
  const show = t => {
    const b = t.querySelector(":scope > .tip-b");
    if (!b && !t.dataset.tip) return;
    pop = pop || Object.assign(document.createElement("div"), {className: "tip-pop", role: "tooltip"});
    if (b) pop.innerHTML = b.innerHTML; else pop.textContent = t.dataset.tip;
    if (!pop.isConnected) document.body.appendChild(pop);
    const card = t.hasAttribute("data-tip"), r = t.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight;
    let x, y;
    if (card) {                       // 카드: 옆에 띄워 카드 안 단추를 가리지 않음. 오른쪽 → 왼쪽 → 카드 아래
      x = r.right + 12 + w <= innerWidth - 8 ? r.right + 12 : r.left - 12 - w >= 8 ? r.left - 12 - w : null;
      y = Math.max(8, Math.min(r.top, innerHeight - h - 8));
      if (x == null) { x = Math.max(8, Math.min(r.left, innerWidth - w - 8)); y = r.bottom + 8 + h <= innerHeight - 8 ? r.bottom + 8 : Math.max(8, r.top - h - 8); }
    } else {                          // ⓘ: 바로 밑 가운데
      x = Math.max(8, Math.min(r.left + r.width / 2 - w / 2, innerWidth - w - 8));
      y = r.bottom + 8 + h <= innerHeight - 8 ? r.bottom + 8 : Math.max(8, r.top - h - 8);
    }
    pop.style.left = x + "px"; pop.style.top = y + "px";
    pop.classList.add("on"); cur = t;
  };
  let wait = null;
  const hide = () => { clearTimeout(wait); if (pop) pop.classList.remove("on"); cur = null; };
  const find = e => e.target.closest && e.target.closest(".tip,[data-tip]");
  document.addEventListener("mouseover", e => {      // 카드는 0.3초 머물 때만 (지나가며 깜빡이지 않게)
    const t = find(e); if (!t || t === cur) return;
    clearTimeout(wait); cur = t;
    if (t.hasAttribute("data-tip")) wait = setTimeout(() => cur === t && show(t), 300); else show(t);
  });
  document.addEventListener("mouseout", e => { const t = find(e); if (t && !t.contains(e.relatedTarget)) hide(); });
  document.addEventListener("focusin", e => { const t = find(e); if (t) show(t); });
  document.addEventListener("focusout", e => { if (find(e)) hide(); });
  addEventListener("scroll", hide, true);
  addEventListener("hashchange", hide);
  document.addEventListener("click", e => { if (!find(e)) hide(); });
})();

// 스파인 · 리프 그림 (개요 배너 · 로그인)
const ART = (w = 380, h = 150) => `<svg class="art" width="${w}" height="${h}" viewBox="0 0 380 150" fill="none" stroke="currentColor" stroke-width="1.4">
  <circle cx="150" cy="26" r="9"/><circle cx="250" cy="26" r="9"/><circle cx="70" cy="112" r="8"/><circle cx="160" cy="112" r="8"/><circle cx="240" cy="112" r="8"/><circle cx="330" cy="112" r="8"/>
  <path d="M150 35 70 104M150 35 160 104M150 35 240 104M150 35 330 104M250 35 70 104M250 35 160 104M250 35 240 104M250 35 330 104" opacity=".75"/>
  <path d="M70 120v16M160 120v16M240 120v16M330 120v16" stroke-dasharray="2 3" opacity=".6"/></svg>`;

// ---- 로그인
function showLogin(note) {
  clearInterval(S.timer);
  if ($("#lf")) { if (note) $("#le").textContent = note; return; }   // 이미 로그인 화면이면 입력 중인 값을 지우지 않는다
  $("#root").innerHTML = `<div class="login-wrap">
    <section class="login-art"><div class="logo"><div class="mark">${ic("waypoints")}</div><div>labkit<span>Controller</span></div></div>
      <div style="position:relative"><h1>실습 노드부터 EVPN 패브릭까지, 한 화면에서</h1>
        <p>ESXi 노드 · PNETLab 스파인/리프 · 테넌트 변경 승인 · 관제를 한 컨트롤러로 운영합니다.</p></div>
      ${ART(560, 220)}
      <div class="feat"><span>${ic("server")}노드</span><span>${ic("network")}패브릭</span><span>${ic("shield-check")}변경 승인</span><span>${ic("chart-line")}관제</span></div></section>
    <section class="login-side"><form class="login" id="lf">
      <h2>로그인</h2><p class="d">관리자는 admin 과 첫 설정 때 정한 포털 암호로 들어옵니다.</p>
      <label>사용자</label><input id="lu" value="${esc(localStorage.getItem("labkit.user") || "admin")}" autocomplete="username" autocapitalize="off" spellcheck="false">
      <label>암호</label><input type="password" id="pw" autofocus autocomplete="current-password">
      <div class="err" id="le">${esc(note || "")}</div>
      <button class="btn primary" style="width:100%">${ic("lock")}로그인</button></form></section></div>`;
  $("#lf").onsubmit = async e => {
    e.preventDefault();
    const user = ($("#lu").value || "admin").trim().toLowerCase();
    try { await api("POST", "/api/login", {user, password: $("#pw").value}); localStorage.setItem("labkit.user", user); shell(); }
    catch (x) { $("#le").textContent = x.message; }
  };
}

// ---- 틀
const NAV = [
  ["", [["overview", "개요", "layout-dashboard"]]],
  ["인프라", [["nodes", "노드", "server"], ["catalog", "카탈로그", "package"]]],
  ["패브릭", [["fabrics", "패브릭", "network"], ["orch", "멀티 사이트", "globe"]]],
  ["관제", [["monitor", "대시보드", "chart-line"], ["alerts", "사건 · 경보", "bell"], ["quality", "데이터 상태", "gauge"], ["reports", "리포트", "file-check"]]],
  ["운영", [["jobs", "작업", "list-checks"], ["audit", "감사 기록", "scroll-text"]]],
  ["관리", [["system", "시스템 상태", "heart-pulse"], ["admin", "설정", "settings"], ["apidoc", "API", "code-xml"]]],
];
const LANDING = NAV.flatMap(([, it]) => it).filter(([k]) => !["admin", "apidoc"].includes(k));

function shell() {
  $("#root").innerHTML = `<header class="top">
      <a class="logo" href="#/overview"><div class="mark">${ic("waypoints")}</div><div>labkit<span id="ver"></span></div></a>
      <div class="crumb" id="crumb"></div><div class="sp"></div>
      <div class="qs" id="qs"><div class="box">${ic("search")}<input id="qsi" placeholder="메뉴 · 패브릭 · 장비 · 주소 찾기" autocomplete="off"><kbd>/</kbd></div><div class="res" id="qsr"></div></div>
      <a href="#/jobs" class="jobs-ind" id="jobind"></a><a href="#/alerts" class="jobs-ind" id="alind"></a>
      <a class="tbtn" href="#/alerts" title="사건 · 경보" id="bell">${ic("bell")}</a>
      <button class="tbtn" id="pfbtn" title="환경 설정" onclick="prefsDrawer()">${ic("sliders-horizontal")}</button>
      <div class="who" id="who"><div class="av">${ic("user")}</div><span></span></div>
      <button class="tbtn lnk" id="lo" title="로그아웃">${ic("log-out")}</button></header>
    <div class="app"><nav>${NAV.map(([g, items]) => (g ? `<div class="grp">${g}</div>` : "") +
      items.map(([k, t, i]) => `<a href="#/${k}" data-k="${k}" title="${t}">${ic(i)}<span class="t">${t}</span>${k === "alerts" ? `<span class="n" id="naval" hidden></span>` : ""}</a>` +
        (k === "fabrics" ? `<div id="navfab"></div>` : "")).join("")).join("")}</nav>
    <main id="main"></main></div>`;
  $("#lo").onclick = async () => { await api("POST", "/api/logout"); showLogin(); };
  qsInit();
  api("GET", "/api/session").catch(() => ({})).then(s => {      // 역할을 알고 나서 첫 화면을 그린다 (메뉴 · 단추가 역할 따라 다름)
    S.version = s.version || ""; $("#ver").textContent = "Controller " + S.version;
    S.me = {user: s.user || "admin", role: s.role || "admin", roleName: s.role_name || "관리자", sep: !!s.separate_approval,
            fabrics: s.fabrics || null};                                // 패브릭 범위 (null = 전부)
    document.documentElement.dataset.role = S.me.role;
    $("#who").title = `${S.me.user} · ${S.me.roleName}`;
    $("#who span").innerHTML = `${esc(S.me.user)}<small>${esc(S.me.roleName)}</small>`;
    if (!location.hash && P.landing && P.landing !== "overview") location.hash = "#/" + P.landing;
    window.onhashchange = route;                                   // 세션을 받기 전 해시 변경으로 화면이 두 번 그려지지 않게
    route();
  });
}

function crumb(parts) {
  $("#crumb").innerHTML = parts.map((p, i) => i === parts.length - 1 ? `<b>${esc(p[0])}</b>` :
    p[1] ? `<a href="${p[1]}" style="color:inherit">${esc(p[0])}</a>` : esc(p[0])).join(" <span class=\"faint\">/</span> ");
}

function stillOn(top) { return ((location.hash || "#/overview").slice(2).split("/")[0] || "overview") === top; }

function route() {
  const h = (location.hash || "#/overview").slice(2).split("/");
  const top = h[0] || "overview";
  $$("nav a").forEach(a => a.classList.toggle("on", a.dataset.f ? (top === "fabrics" && h[1] === a.dataset.f) : (a.dataset.k === top && !(top === "fabrics" && h[1]))));
  clearInterval(S.timer);
  const pages = {overview: overview, nodes: nodesPage, catalog: catalogPage, jobs: jobsPage, monitor: monitorPage, alerts: alertsPage, quality: qualityPage, reports: reportsPage,
                 orch: orchPage, system: systemPage, audit: auditPage, admin: adminPage, apidoc: apiPage, fabrics: q => h[1] ? fabricPage(h[1], h[2] || "overview", q) : fabricsPage(q)};
  const f = pages[top] || overview;
  f(false);
  const every = (+P.refresh || 0) * 1000;
  S.timer = setInterval(() => {
    if (every && !$("#drawer").classList.contains("open") && !document.hidden && !$(".menu.open") && !$("#qs.open")) f(true);
    jobInd();
  }, every || 5000);
  jobInd();
}

// 위쪽 막대: 진행 중 작업 · 발생 중 경보. 왼쪽 메뉴: 패브릭 이름
async function jobInd() {
  try {
    const [js, al, fb] = await Promise.all([api("GET", "/api/jobs"), api("GET", "/api/monitor/alerts").catch(() => null),
                                            api("GET", "/api/fabric").catch(() => null)]);
    const n = js.filter(j => j.state === "running").length;
    $("#jobind").innerHTML = n ? pill("info", `작업 ${n}개 진행 중`) : "";
    const fire = (al || []).filter(a => a.state === "firing");
    const crit = fire.some(a => (a.labels || {}).severity === "critical");
    $("#alind").innerHTML = fire.length ? pill(crit ? "bad" : "warn", `경보 ${fire.length}`) : "";
    $("#bell").innerHTML = ic("bell") + (fire.length ? `<span class="dot"></span>` : "");
    const na = $("#naval"); if (na) { na.hidden = !fire.length; na.textContent = fire.length; }
    if (fb) {
      S.fabList = fb.fabrics;
      const h = (location.hash || "").slice(2).split("/");
      const bad = new Set(fire.map(a => (a.labels || {}).fabric));
      const html = fb.fabrics.map(f => `<a href="#/fabrics/${esc(f.name)}" data-f="${esc(f.name)}" class="fsub ${bad.has(f.name) ? "bad" : "ok"}${h[0] === "fabrics" && h[1] === f.name ? " on" : ""}">${esc(f.name)}</a>`).join("");
      const nf = $("#navfab");
      if (nf && nf.innerHTML !== html) nf.innerHTML = html;
    }
  } catch (e) {}
}

function page(title, meta, acts = "") {
  // meta 는 세로 줄 묶음(패브릭: 상태 알약 + 설명 줄). 글과 ⓘ 가 따로 줄 바뀌지 않게 한 줄짜리는 span 으로 감쌈
  const mt = meta && !/^\s*<span class="status"/.test(meta) ? `<span>${meta}</span>` : meta;
  return `<div class="ph"><div><h1>${esc(title)}</h1>${meta ? `<div class="meta">${mt}</div>` : ""}</div><div class="acts">${acts}</div></div>`;
}
function fail(m, e, title) { m.innerHTML = page(title, "") + `<div class="banner warn">${esc(e.message)}</div>`; }

// ---- 빠른 찾기 (/): 메뉴 · 패브릭 · 장비 이름 · 관리 주소
function qsItems(q) {
  q = q.trim().toLowerCase();
  const out = [];
  NAV.forEach(([g, it]) => it.forEach(([k, t, i]) => out.push({icon: i, text: t, sub: g || "", href: `#/${k}`})));
  (S.fabList || []).forEach(f => {
    out.push({icon: "network", text: f.name, sub: "패브릭", href: `#/fabrics/${f.name}`});
    Object.entries(f.mgmt || {}).forEach(([d, ip]) => out.push({icon: "router", text: `${f.name} · ${d}`, sub: ip, href: `#/fabrics/${f.name}`, dev: [f.name, d]}));
    (f.tenants || []).forEach(t => out.push({icon: "layers", text: `${f.name} · ${t}`, sub: "테넌트", href: `#/fabrics/${f.name}/tenants`}));
  });
  return (q ? out.filter(x => (x.text + " " + x.sub).toLowerCase().includes(q)) : out.slice(0, 8)).slice(0, 12);
}
function qsInit() {
  const box = $("#qs"), inp = $("#qsi"), res = $("#qsr");
  let items = [], sel = 0;
  const draw = () => {
    items = qsItems(inp.value);
    res.innerHTML = items.length ? items.map((x, i) => `<a href="${x.href}" data-i="${i}" class="${i === sel ? "on" : ""}">${ic(x.icon)}${esc(x.text)}<small>${esc(x.sub)}</small></a>`).join("")
      : `<div class="none">찾은 것이 없습니다</div>`;
  };
  const go = i => { const x = items[i]; if (!x) return; box.classList.remove("open"); inp.value = ""; inp.blur(); location.hash = x.href;
    if (x.dev) setTimeout(() => typeof devDrawer === "function" && devDrawer(...x.dev), 900); };
  inp.onfocus = () => { sel = 0; draw(); box.classList.add("open"); };
  inp.oninput = () => { sel = 0; draw(); };
  inp.onkeydown = e => {
    if (e.key === "ArrowDown") { sel = Math.min(sel + 1, items.length - 1); draw(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { sel = Math.max(sel - 1, 0); draw(); e.preventDefault(); }
    else if (e.key === "Enter") { go(sel); e.preventDefault(); }
    else if (e.key === "Escape") { box.classList.remove("open"); inp.blur(); }
  };
  res.onmousedown = e => { const a = e.target.closest("a"); if (a) { e.preventDefault(); go(+a.dataset.i); } };
  inp.onblur = () => setTimeout(() => box.classList.remove("open"), 120);
}
document.addEventListener("keydown", e => {
  if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test((e.target.tagName || "")) && $("#qsi")) { e.preventDefault(); $("#qsi").focus(); }
});

// ---- 환경 설정 (브라우저마다)
function prefsDrawer() {
  const theme = (v, label, cls) => `<button type="button" data-v="${v}" class="${P.theme === v ? "on" : ""}"><div class="pv ${cls}"><i></i><div><em></em><em></em></div></div>${label}</button>`;
  const seg = (k, opts) => `<div class="seg" data-k="${k}">${opts.map(([v, t]) => `<button type="button" data-v="${v}" class="${String(P[k]) === String(v) ? "on" : ""}">${t}</button>`).join("")}</div>`;
  const sel = (k, opts) => `<select data-k="${k}">${opts.map(([v, t]) => `<option value="${v}" ${String(P[k]) === String(v) ? "selected" : ""}>${t}</option>`).join("")}</select>`;
  const tog = k => `<input type="checkbox" class="tg" data-k="${k}" ${P[k] ? "checked" : ""}>`;
  drawer("환경 설정", "이 브라우저에만 저장됩니다", `<div class="pf" id="pf">
    <h4>테마</h4><div class="themes" id="pf-theme">${theme("dark", "다크", "dk")}${theme("light", "라이트", "lt")}${theme("system", "시스템 따름", "sy")}</div>
    <h4>강조색</h4><div class="swatch" id="pf-acc">${Object.entries(ACCENTS).map(([k, [name, d]]) =>
      `<button type="button" data-v="${k}" title="${name}" style="background:${d[0]};--sw:${d[0]}" class="${P.accent === k ? "on" : ""}">${P.accent === k ? ic("circle-check") : ""}</button>`).join("")}</div>
    <h4>글자 크기</h4>${seg("size", [["sm", "작게"], ["md", "보통"], ["lg", "크게"]])}
    <h4>밀도</h4>${seg("density", [["roomy", "넓게"], ["normal", "보통"], ["compact", "촘촘하게"]])}
    <h4>화면</h4>
    <div class="fld"><div>첫 화면<small>로그인하면 여는 곳</small></div>${sel("landing", LANDING.map(([k, t]) => [k, t]))}</div>
    <div class="fld"><div>왼쪽 메뉴 접기<small>아이콘만 보이게</small></div>${tog("navmin")}</div>
    <div class="fld"><div>시간 표시<small>"3분 전" 또는 "17:02:11"</small></div>${sel("time", [["rel", "상대 시간"], ["abs", "시각"]])}</div>
    <div class="fld"><div>자동 새로 고침<small>목록 · 상태를 다시 읽는 주기</small></div>${sel("refresh", [[5, "5초"], [10, "10초"], [30, "30초"], [0, "끔"]])}</div>
    <div class="fld"><div>움직임 줄이기<small>서랍 · 전환 효과 끔</small></div>${tog("calm")}</div>
    <div class="fld"><div>Grafana 테마 맞추기<small>관제 대시보드를 지금 테마로</small></div>${tog("grafana")}</div></div>`,
    `<button class="btn" style="margin-right:auto" onclick="savePrefs(PREF_DEFAULT);prefsDrawer();route()">${ic("rotate-ccw")}기본값으로</button><button class="btn primary" onclick="closeDrawer()">닫기</button>`);
  $(".drawer>header h2").insertAdjacentHTML("afterbegin", ic("sliders-horizontal"));
  const pf = $("#pf");
  const redraw = (patch, reroute) => { savePrefs(patch); prefsDrawer(); if (reroute) route(); };
  $$("#pf-theme button", pf).forEach(b => b.onclick = () => redraw({theme: b.dataset.v}, location.hash.startsWith("#/monitor")));
  $$("#pf-acc button", pf).forEach(b => b.onclick = () => redraw({accent: b.dataset.v}));
  $$(".seg", pf).forEach(s => $$("button", s).forEach(b => b.onclick = () => redraw({[s.dataset.k]: b.dataset.v})));
  $$("select", pf).forEach(s => s.onchange = () => redraw({[s.dataset.k]: s.dataset.k === "refresh" ? +s.value : s.value}, s.dataset.k !== "landing"));
  $$(".tg", pf).forEach(t => t.onchange = () => redraw({[t.dataset.k]: t.checked}, t.dataset.k === "grafana"));
}

// ---- 서랍
function drawer(title, meta, body, foot = "", wide = false) {
  const d = $("#drawer");
  d.classList.toggle("wide", wide);
  d.innerHTML = `<header><div><h2>${esc(title)}</h2>${meta ? `<div class="meta">${meta}</div>` : ""}</div><button class="x" onclick="closeDrawer()" aria-label="닫기">${ic("x")}</button></header>
    <div class="body">${body}</div>${foot ? `<footer>${foot}</footer>` : ""}`;
  d.classList.add("open"); $("#scrim").classList.add("on");
  return d;
}
function closeDrawer() { $("#drawer").classList.remove("open"); $("#scrim").classList.remove("on"); S.drawerJob = null; }
$("#scrim").onclick = closeDrawer;
document.addEventListener("keydown", e => { if (e.key === "Escape") closeDrawer(); });

// 작업 로그. done(job) 은 끝났을 때 한 번
function showJob(id, done) {
  S.drawerJob = id;
  let fired = false;
  const draw = async () => {
    if (S.drawerJob !== id) return;
    const j = await api("GET", `/api/jobs/${id}`);
    const d = drawer(`${JOB[j.kind] || j.kind}`, `${esc(j.target)} · ${jobPill(j.state)} · ${dur(j)}`,
      `<pre class="code wrap" id="jl" style="max-height:none;min-height:60vh">${esc(j.log.join("\n"))}</pre>`,
      `<button class="btn" onclick="closeDrawer()">닫기</button>`, true);
    const pre = $("#jl", d); pre.scrollTop = pre.scrollHeight;
    if (j.state === "running") setTimeout(draw, 2000);
    else if (done && !fired) { fired = true; done(j); }
  };
  draw();
}

// ---- 패브릭 카드 (개요 · 패브릭 목록이 같이 씀)
const vendorOf = img => /^(veos|ceos|eos)/i.test(img || "") ? "eos" : /^nx/i.test(img || "") ? "nx" : "other";
function fabBadge(f) {
  const imgs = [...roleImgs(f.spine), ...roleImgs(f.leaf)], v = new Set(imgs.map(vendorOf));
  return v.size > 1 ? ["g-mix", "waypoints", "혼합"] : v.has("eos") ? ["g-eos", "network", "Arista"] : ["g-nx", "router", "Cisco"];
}
function fabTile(f, mon = {}, firing = []) {
  const st = mon[f.name] || {}, ds = st.devices || {}, comp = (st.compliance && st.compliance.devices) || {};
  const names = Object.keys(ds), ok = names.filter(n => devHealth(ds[n])[0] === "ok").length;
  const cAll = Object.keys(comp).length, cOk = Object.values(comp).filter(c => c.ok).length;
  const fire = firing.filter(a => (a.labels || {}).fabric === f.name).length;
  const sum = r => Object.entries(roleImgs(r).reduce((o, i) => (o[i] = (o[i] || 0) + 1, o), {})).map(([i, c]) => `${c} × ${i}`).join(" · ") || "-";
  const [g, icon] = fabBadge(f);
  return `<a class="tile" href="#/fabrics/${esc(f.name)}"><div class="hd"><div class="badge ${g}">${ic(icon)}</div>
      <div style="min-width:0"><h3>${esc(f.name)}</h3><div class="sub2">labkit-${esc(f.name)}.unl</div></div></div>
    <div class="chips">${f.built === false ? pill("info plain", "짓기 전") : names.length ? pill(ok === names.length ? "ok" : "bad", `${ok}/${names.length} 정상`) : pill("plain", "수집 전")}${f.bgw ? pill("plain", `BGW ${f.bgw.count} · 사이트 ${f.bgw.site_id}`) : ""}
      ${cAll ? pill(cOk === cAll ? "ok" : "warn", cOk === cAll ? "준수" : `차이 ${cAll - cOk}`) : ""}
      ${fire ? pill("bad", `경보 ${fire}`) : ""}${pill("plain", `테넌트 ${(f.tenants || []).length}`)}</div>
    <div class="meta"><span>스파인</span><b>${esc(sum(f.spine))}</b><span>리프</span><b>${esc(sum(f.leaf))}</b>${f.bgw ? `<span>BGW</span><b>${f.bgw.count} × ${esc(f.bgw.image || "-")}</b>` : ""}
      <span>관리망</span><b>${Object.keys(f.mgmt || {}).length ? `API ${Object.keys(f.mgmt).length}대` : "콘솔만"}</b>${st.time ? `<span>수집</span><b>${ago(st.time)}</b>` : ""}</div></a>`;
}
const addTile = (text, sub, onclick) => `<div class="tile add" onclick="${onclick}"><div class="badge g-add">${ic("plus")}</div><b>${text}</b><span style="font-size:.88rem">${sub}</span></div>`;

// ---- 개요: 배너 → 요약 숫자 → 패브릭 카드 · 최근 작업 | 경보 · 환경
async function overview(quiet) {
  const m = $("#main");
  crumb([["개요"]]);
  if (!quiet) m.innerHTML = page("개요", "불러오는 중");
  try {
    const [d, f, al, mon] = await Promise.all([api("GET", "/api/overview"), api("GET", "/api/fabric").catch(() => null),
                                               api("GET", "/api/monitor/alerts").catch(() => null), api("GET", "/api/monitor/state").catch(() => ({}))]);
    if (!stillOn("overview")) return;          // 늦게 온 응답이 그 사이 옮겨 간 화면을 덮지 않게
    const firing = (al || []).filter(a => a.state === "firing");
    const crit = firing.filter(a => (a.labels || {}).severity === "critical").length;
    const fabs = f ? f.fabrics : [];
    const devs = fabs.reduce((n, x) => n + (x.spine ? x.spine.count : 0) + (x.leaf ? x.leaf.count : 0), 0);
    const kpi = (cls, icon, k, v, small, dd, color) => `<div class="kpi"><div class="ib ${cls}">${ic(icon)}</div><div class="k">${k}</div>
      <div class="v"${color ? ` style="color:${color}"` : ""}>${v}<small>${small}</small></div><div class="d">${dd}</div></div>`;
    m.innerHTML = `<div class="hero"><div><h1>개요</h1><p>${esc(d.esxi.about)} · ${esc(d.esxi.host)}${f && f.pnet.configured ? ` · PNETLab ${esc(f.pnet.url.replace(/^https?:\/\//, ""))}` : ""}</p></div>${ART()}
        <div class="acts"><button class="btn" onclick="route()">${ic("refresh-cw")}새로 고침</button>${f && f.pnet.configured ? `<a class="btn primary" href="#/fabrics">${ic("plus")}패브릭 만들기</a>` : ""}</div></div>` +
      (d.esxi.error ? `<div class="banner warn"><span>ESXi ${esc(d.esxi.host)} 에 닿지 않아 노드 · 데이터스토어 칸은 비어 있습니다. 패브릭 · 관제는 그대로 씁니다.<div class="faint mono">${esc(d.esxi.error)}</div></span></div>` : "") + `
      <div class="kpis">
        ${kpi("t-blue", "network", "패브릭", fabs.length, `장비 ${devs}`, f && f.pnet.configured ? "PNETLab 연결됨" : "PNETLab 연결 안 됨")}
        ${kpi("t-red", "bell", "경보", al ? firing.length : "-", al ? "발생 중" : "관제 꺼짐", firing.length ? `심각 ${crit} · 주의 ${firing.length - crit}` : `<a href="#/alerts">사건 · 경보</a>`, firing.length ? "var(--bad)" : "")}
        ${kpi("t-teal", "server", "노드", d.nodes.total, `켜짐 ${d.nodes.on}`, esc(d.esxi.portgroup))}
        ${kpi("t-violet", "layers", "IP 풀 남음", d.pool.size - d.pool.used, `/ ${d.pool.size}`, `${esc(d.pool.first)} – ${esc(d.pool.last.split(".").pop())}`)}
        ${kpi("t-amber", "hard-drive", "데이터스토어", d.esxi.free_gib === null ? "-" : d.esxi.free_gib, "GiB 남음", esc(d.esxi.datastore))}
      </div>
      <div class="dash"><div>
        <div class="sec"><h2>패브릭</h2><a href="#/fabrics">전체 보기</a></div>
        <div class="tiles">${fabs.map(x => fabTile(x, mon, firing)).join("")}${addTile("새 패브릭", f && f.pnet.configured ? "스파인 · 리프 수와 이미지 고르기" : "PNETLab 연결 필요", "location.hash='#/fabrics'")}</div>
        <div class="card"><header><h2>${ic("list-checks")}최근 작업</h2><a href="#/jobs">전체</a></header>${jobTable(d.jobs)}</div>
      </div><div class="side">
        <div class="card"><header><h2>${ic("bell")}경보</h2><a href="#/alerts">전체</a></header>${firing.length ? firing.slice(0, 8).map(a => {
          const l = a.labels || {}, c = l.severity === "critical";
          return `<div class="al"><div class="ib ${c ? "t-red" : "t-amber"}">${ic(c ? "triangle-alert" : "file-check")}</div><div><b>${esc(ALERT[l.alertname] || l.alertname)}</b><span>${esc([l.fabric, l.device].filter(Boolean).join(" · "))}</span></div></div>`;
        }).join("") : emptyBox(al ? "발생 중인 경보 없음" : "관제가 꺼져 있음", "circle-check")}</div>
        <div class="card"><header><h2>${ic("cloud")}환경</h2></header><dl class="kv kv-narrow">
          <dt>ESXi</dt><dd class="mono">${esc(d.esxi.host)}</dd>
          <dt>포트 그룹</dt><dd class="mono">${esc(d.esxi.portgroup)}</dd>
          <dt>앱 저장소</dt><dd class="mono">${esc(d.registry || "공개 저장소")}</dd>
          <dt>노드 이미지</dt><dd class="mono">${Object.keys(d.images).map(k => esc(k) + (k === d.default_image ? ' <span class="faint">(기본)</span>' : "")).join("<br>")}</dd>
        </dl></div>
      </div></div>`;
  } catch (e) { if (!quiet && stillOn("overview")) fail(m, e, "개요"); }
}

function jobTable(js) {
  if (!js.length) return emptyBox("작업 기록이 없습니다", "list-checks");
  return `<table><thead><tr><th>상태</th><th>작업</th><th>대상</th><th>시작</th><th>걸린 시간</th><th>마지막 기록</th><th></th></tr></thead><tbody>
    ${js.map(j => `<tr><td>${jobPill(j.state)}</td><td>${esc(JOB[j.kind] || j.kind)}</td><td class="mono">${esc(j.target)}</td>
      <td class="muted">${ago(j.started)}</td><td class="muted">${dur(j)}</td>
      <td class="muted" style="max-width:26rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc((j.log || []).slice(-1)[0] || "")}</td>
      <td class="r"><button class="btn sm" onclick="showJob('${j.id}')">로그</button></td></tr>`).join("")}</tbody></table>`;
}

// 웹 터미널 (xterm.js, MIT): 패브릭 장비 · 호스트 · 노드. 서버 /ws/term 이 SSH 또는 PNET 콘솔로 잇는다
let _xtermP = null;
const canTerm = () => !S.me || S.me.role !== "viewer";

function loadXterm() {
  if (_xtermP) return _xtermP;
  const add = (tag, attrs) => new Promise((res, rej) => document.head.appendChild(Object.assign(document.createElement(tag), attrs, {onload: res, onerror: rej})));
  _xtermP = add("link", {rel: "stylesheet", href: "/static/vendor/xterm.css"})
    .then(() => add("script", {src: "/static/vendor/xterm.js"}))
    .then(() => add("script", {src: "/static/vendor/xterm-addon-fit.js"}))
    .catch(e => { _xtermP = null; throw new Error("터미널 화면을 불러오지 못함"); });
  return _xtermP;
}

function termBtn(kind, name, fabric) {
  if (!canTerm()) return "";
  return `<button class="btn sm" title="웹 터미널" onclick="event.stopPropagation();openTerm('${kind}','${esc(name)}','${esc(fabric || "")}')">${ic("terminal")}터미널</button>`;
}

let TERM = null;
async function openTerm(kind, name, fabric) {
  try { await loadXterm(); } catch (e) { return alert(e.message); }
  closeTerm();
  const title = fabric ? `${fabric} · ${name}` : `노드 ${name}`;
  const box = Object.assign(document.createElement("div"), {className: "term-wrap", id: "termWrap"});
  box.innerHTML = `<div class="term-box" role="dialog" aria-label="웹 터미널 ${esc(title)}">
    <header><span class="term-title">${ic("terminal")}<b>${esc(title)}</b><span class="faint" id="termSt">연결 중…</span></span>
      <span class="acts"><button class="btn sm" onclick="termMax()" title="크게 · 작게">${ic("maximize")}</button>
      <button class="btn sm" onclick="closeTerm()" aria-label="닫기">${ic("x")}</button></span></header>
    <div class="term-body"><div class="term-in" id="termBody"></div></div></div>`;
  document.body.appendChild(box);
  const cs = getComputedStyle(document.documentElement), v = n => cs.getPropertyValue(n).trim();
  const term = new Terminal({cursorBlink: true, fontSize: 13, scrollback: 5000, fontFamily: v("--mono") || "monospace",
    theme: {background: v("--term-bg") || "#0b1218", foreground: v("--term-fg") || "#d7e2ea", cursor: v("--accent") || "#2dd4bf"}});
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open($("#termBody"));
  fit.fit();
  const q = new URLSearchParams({kind, name, fabric: fabric || "", cols: term.cols, rows: term.rows});
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/term?${q}`);
  ws.binaryType = "arraybuffer";
  let opened = false;
  const st = t => { const e = $("#termSt"); if (e) e.textContent = t; };
  ws.onopen = () => { opened = true; st("연결됨 · 기록 중"); term.focus(); };
  ws.onmessage = e => term.write(typeof e.data === "string" ? e.data : new Uint8Array(e.data));
  ws.onclose = () => {
    st(opened ? "끊김" : "열지 못함");
    if (!opened) term.write("\r\n\x1b[31m열지 못했습니다 — 권한(운영자 이상 · 맡은 패브릭), 장비 전원 · 관리망, PNET 작업 중인지 확인하세요.\x1b[0m\r\n");
  };
  term.onData(d => { if (ws.readyState === 1) ws.send("i" + d); });
  term.onResize(({cols, rows}) => { if (ws.readyState === 1) ws.send(`r${cols},${rows}`); });
  const onResize = () => fit.fit();
  window.addEventListener("resize", onResize);
  TERM = {term, ws, fit, onResize};
}

function termMax() {
  const b = $("#termWrap .term-box");
  if (!b || !TERM) return;
  b.classList.toggle("max");
  setTimeout(() => TERM && TERM.fit.fit(), 50);
}

function closeTerm() {
  if (TERM) {
    try { TERM.ws.close(); } catch (e) { /* 이미 닫힘 */ }
    TERM.term.dispose();
    window.removeEventListener("resize", TERM.onResize);
    TERM = null;
  }
  const w = $("#termWrap");
  if (w) w.remove();
}

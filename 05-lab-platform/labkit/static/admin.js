// labkit 포털 — 관리: 시스템 상태 · 감사 기록 · 설정 · API 문서
"use strict";
// ---- 관리: 시스템 상태 · 감사 기록 · 설정(알림 · API 토큰 · 백업/복원 · 업그레이드) · API 문서
const fmtB = v => v == null ? "-" : v >= 2**40 ? (v / 2**40).toFixed(1) + " TB" : v >= 2**30 ? (v / 2**30).toFixed(1) + " GB" : Math.round(v / 2**20) + " MB";
const fmtUp = s => s == null ? "-" : s >= 86400 ? `${Math.floor(s / 86400)}일 ${Math.floor(s % 86400 / 3600)}시간` : `${Math.floor(s / 3600)}시간 ${Math.floor(s % 3600 / 60)}분`;
const meter = pct => `<div class="meter"><i style="width:${Math.min(100, pct)}%;${pct >= 90 ? "background:var(--bad,#d64545)" : pct >= 75 ? "background:var(--warn,#d99a2b)" : ""}"></i></div>`;
async function systemPage(quiet) {
  const m = $("#main");
  crumb([["관리"], ["시스템 상태"]]);
  if (!quiet) m.innerHTML = page("시스템 상태", "불러오는 중");
  try {
    const r = await api("GET", "/api/system/status");
    const memPct = r.mem.total ? Math.round((r.mem.total - r.mem.avail) * 100 / r.mem.total) : 0;
    const svc = x => x.state === "active" ? pill("ok", "동작") : x.state === "inactive" ? pill("", "꺼짐") : pill("bad", x.state);
    const cert = r.cert.days == null ? pill("", "알 수 없음") : r.cert.days < 14 ? pill("bad", `${r.cert.days}일 남음`) : r.cert.days < 60 ? pill("warn", `${r.cert.days}일 남음`) : pill("ok", `${r.cert.days}일 남음`);
    const up = r.upgrade && r.upgrade.status;
    m.innerHTML = page("시스템 상태", `${esc(r.host)} · labkit ${esc(r.version)} · Python ${esc(r.python)} · 켜진 지 ${fmtUp(r.uptime)}`) +
      `<div class="grid2"><div class="card"><header><h2>자원</h2></header><table><tbody>
        <tr><td style="width:180px">CPU 부하 (1·5·15분)</td><td class="mono">${r.load.join(" · ")} <span class="faint">/ ${r.cpus} 코어</span></td><td style="width:160px">${meter(Math.round((+r.load[0] || 0) * 100 / (r.cpus || 1)))}</td></tr>
        <tr><td>메모리</td><td class="mono">${fmtB(r.mem.total - r.mem.avail)} / ${fmtB(r.mem.total)}</td><td>${meter(memPct)}</td></tr>
        ${r.disks.map(d => `<tr><td>${esc(d.name)}</td><td class="mono">${fmtB(d.used)} / ${fmtB(d.total)} (${d.pct}%)</td><td>${meter(d.pct)}</td></tr>`).join("")}
        <tr><td>포털 인증서</td><td class="mono">${esc(r.cert.end || "-")}</td><td>${cert}</td></tr></tbody></table></div>
      <div class="card"><header><h2>연결</h2></header><table><tbody>${r.links.map(l => `<tr><td>${esc(l.name)}</td><td class="r">${l.ms == null ? pill("bad", "닿지 않음") : pill("ok", `${l.ms} ms`)}</td></tr>`).join("")}</tbody></table></div></div>
      <div class="grid2"><div class="card"><header><h2>서비스</h2></header><table><tbody>${r.services.map(x => `<tr><td class="mono">${esc(x.name)}</td><td class="r">${svc(x)}</td></tr>`).join("")}</tbody></table></div>
      <div class="card"><header><h2>컨테이너</h2><span class="muted">${r.containers.length}</span></header><table><tbody>${r.containers.map(c => `<tr><td class="mono">${esc(c.name)}</td><td class="faint mono">${esc(c.image)}</td><td class="r">${/^Up/.test(c.status) ? pill("ok", esc(c.status)) : pill("bad", esc(c.status))}</td></tr>`).join("") || `<tr><td class="empty">없음 (docker 권한 없음?)</td></tr>`}</tbody></table></div></div>
      ${up ? `<div class="card"><header><h2>마지막 업그레이드</h2><span>${pill(up.state === "done" ? "ok" : up.state === "failed" ? "bad" : "info", up.state)}</span></header><pre class="code wrap">${esc((up.log || []).join("\n"))}</pre></div>` : ""}`;
  } catch (e) { if (!quiet) fail(m, e, "시스템 상태"); }
}
async function auditPage(quiet) {
  const m = $("#main");
  crumb([["운영"], ["감사 기록"]]);
  if (quiet === true) return;
  const q = S.auditQ || "";
  m.innerHTML = page("감사 기록", "불러오는 중");
  try {
    const rows = await api("GET", `/api/system/audit?limit=300&q=${encodeURIComponent(q)}`);
    m.innerHTML = page("감사 기록", `포털 · API 요청 ${rows.length}건${tip("비밀번호 · 토큰 · 키 값은 기록하지 않습니다. 기록 파일은 5 MB 마다 새로 엽니다.")}`, `<input id="aq" placeholder="경로 · 토큰 · 주소로 찾기" value="${esc(q)}" style="width:240px" onkeydown="if(event.key==='Enter'){S.auditQ=this.value;auditPage()}">`) +
      `<div class="card"><table><thead><tr><th>시각</th><th>누가</th><th>주소</th><th>요청</th><th>결과</th><th>내용</th></tr></thead><tbody>
      ${rows.map(r => `<tr><td class="mono">${esc(r.time.slice(5))}</td><td>${r.who.startsWith("token:") ? pill("info plain", r.who.slice(6)) : esc(r.who)}</td><td class="mono faint">${esc(r.ip)}</td>
        <td class="mono"><b>${esc(r.method)}</b> ${esc(r.path)}</td><td>${r.status >= 400 || !r.status ? pill("bad", r.status || "오류") : pill("ok plain", r.status)}</td>
        <td class="mono faint" style="max-width:420px;white-space:normal">${esc(r.note || "")}${r.body ? esc(Object.entries(r.body).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join(" ")) : ""}</td></tr>`).join("") || `<tr><td colspan="6" class="empty">없음</td></tr>`}</tbody></table></div>
`;
  } catch (e) { fail(m, e, "감사 기록"); }
}
const ADMIN_ALL = [["account", "내 암호"], ["users", "사용자 · 역할"], ["notify", "알림"], ["tokens", "API 토큰"], ["backup", "백업 · 복원"], ["upgrade", "업그레이드"]];
const ROLE_PILL = {admin: ["info", "관리자"], operator: ["ok", "운영자"], viewer: ["", "조회"]};
async function adminPage(quiet) {
  const m = $("#main");
  const isAdmin = !S.me || S.me.role === "admin";
  const ADMIN = isAdmin ? ADMIN_ALL : ADMIN_ALL.slice(0, 1);          // 관리자가 아니면 내 암호만
  const sec0 = (location.hash.split("/")[2]) || "account", sec = ADMIN.some(x => x[0] === sec0) ? sec0 : "account";
  crumb([["관리"], ["설정"], [(ADMIN.find(x => x[0] === sec) || ADMIN[0])[1]]]);
  if (quiet === true) return;
  m.innerHTML = page("설정", "불러오는 중");
  try {
    const no = () => null;
    const [n, toks, up, pw, us, off] = await Promise.all([isAdmin ? api("GET", "/api/system/notify") : {config: {mail: {}}, log: []},
                                                     isAdmin ? api("GET", "/api/system/tokens") : [], api("GET", "/api/system/upgrade"),
                                                     api("GET", "/api/system/password").catch(() => ({})),
                                                     isAdmin ? api("GET", "/api/system/users").catch(no) : null,
                                                     isAdmin && sec === "backup" ? api("GET", "/api/system/offsite").catch(no) : null]);
    if (!stillOn("admin")) return;                                   // 기다리는 동안 다른 화면으로 옮겼으면 덮지 않는다
    const c = n.config, ml = c.mail, st = up.status, stg = up.staged;
    const body = {
      account: `<div class="card"><header><h2>내 암호 <span class="muted">${esc((S.me || {}).user || "admin")}</span>${tip(isAdmin ? "admin 암호를 바꾸면 다른 곳에 열린 포털 세션이 모두 끊깁니다. API 토큰은 그대로 씁니다.<br>로그인을 5분 안에 5번 틀리면 그 주소는 5분 동안 막힙니다.<br>암호를 잊으면 컨트롤러 콘솔에서 <span class=\"mono\">sudo rm /var/lib/labkit/platform/portal.pass</span> 로 첫 설정 암호로 되돌립니다." : "로그인을 5분 안에 5번 틀리면 그 주소는 5분 동안 막힙니다.<br>암호를 잊으면 관리자에게 재설정을 부탁합니다.")}</h2><span class="muted">${pw.changed ? `마지막 변경 ${esc(pw.changed)}` : isAdmin ? "첫 설정 암호 사용 중" : "관리자가 정한 암호"}</span></header><form id="pwf" style="padding:14px 18px;max-width:420px" autocomplete="off">
          <label>지금 암호</label><input type="password" name="current_password" autocomplete="current-password">
          <label>새 암호 · 8자 이상</label><input type="password" name="new_password" autocomplete="new-password">
          <label>새 암호 한 번 더</label><input type="password" name="new_password2" autocomplete="new-password">
          <div class="err" id="pw-err"></div><button class="btn primary">암호 바꾸기</button></form>
</div>`,
      users: us ? `<div class="card"><header><h2>사용자 · 역할${tip("<b>관리자</b> 전부<br><b>운영자</b> 노드 · 패브릭 · 테넌트 · 변경 요청 · 멀티 사이트<br><b>조회</b> 보기만<br>admin 은 첫 설정 암호를 쓰는 기본 관리자이고 지울 수 없습니다. 역할을 바꾸거나 막으면 열린 세션에도 바로 적용됩니다.")} <span class="muted">${us.users.length}</span></h2>
          <button class="btn sm primary" onclick="userNew()">${ic("plus")}사용자 추가</button></header>
        <table><thead><tr><th>사용자</th><th>역할</th><th>패브릭 범위${tip("비워 두면 모든 패브릭. 정하면 그 패브릭만 보이고 다룰 수 있으며, 새 패브릭 만들기와 멀티 사이트 배포는 못 합니다.")}</th><th>상태</th><th>마지막 로그인</th><th></th></tr></thead><tbody>${us.users.map(u => `<tr>
          <td><b>${esc(u.name)}</b>${u.builtin ? ` <span class="faint">기본</span>` : ""}</td>
          <td>${u.builtin ? pill(...ROLE_PILL.admin) : `<select onchange="userSet('${esc(u.name)}',{role:this.value})" style="width:auto">${Object.entries(us.roles).map(([k, t]) => `<option value="${k}" ${k === u.role ? "selected" : ""}>${t}</option>`).join("")}</select>`}</td>
          <td>${u.builtin || u.role === "admin" ? `<span class="faint">전부</span>` : `<button class="btn sm ghost" onclick="userScope('${esc(u.name)}')">${(u.fabrics || []).length ? `<span class="mono">${esc(u.fabrics.join(", "))}</span>` : `<span class="faint">전부</span>`} ${ic("pencil")}</button>`}</td>
          <td>${u.disabled ? pill("bad plain", "막힘") : pill("ok plain", "사용")}</td><td class="mono">${esc(u.last_login || "-")}</td>
          <td class="r" style="white-space:nowrap">${u.builtin ? "" : `<button class="btn sm" onclick="userPw('${esc(u.name)}')">${ic("key-round")}암호 재설정</button>
            <button class="btn sm" onclick="userSet('${esc(u.name)}',{disabled:${!u.disabled}})">${u.disabled ? "풀기" : "막기"}</button>
            <button class="btn sm danger" onclick="userDel('${esc(u.name)}')">지우기</button>`}</td></tr>`).join("")}</tbody></table></div>
        <div class="card"><header><h2>승인 분리${tip("켜면 변경 요청을 만든 사람은 그 요청을 승인할 수 없습니다. 바로 적용과 멀티 사이트 바로 배포도 막히고, 요청을 거쳐 다른 사람이 승인해야 합니다.")}</h2>
          <label class="tgl"><input type="checkbox" class="tg" ${us.settings.separate_approval ? "checked" : ""} onchange="rbacSet({separate_approval:this.checked})"><span>${us.settings.separate_approval ? "켜짐" : "꺼짐"}</span></label></header></div>
        <div class="card"><header><h2>입력 없으면 로그아웃${tip("마우스 · 키보드 입력 없이 이 시간이 지나면 포털 세션이 끝납니다. 화면이 저절로 새로 고쳐도 입력으로 치지 않습니다.<br>로그인은 12시간마다 다시 해야 합니다. 로그아웃한 쿠키는 사본이 남아 있어도 쓰지 못합니다.<br>로그인을 5분 안에 5번 틀리면 그 주소와 그 사용자 이름이 각각 5분 동안 막힙니다.")}</h2>
          <select style="width:auto" onchange="rbacSet({idle_minutes:+this.value})">${[[15, "15분"], [30, "30분"], [60, "1시간"], [120, "2시간"], [480, "8시간"], [0, "끔"]].map(([v, t]) => `<option value="${v}" ${v === us.settings.idle_minutes ? "selected" : ""}>${t}</option>`).join("")}</select></header></div>` : "",
      notify: `<div class="card"><header><h2>알림${tip("Prometheus 경보와 작업 실패를 웹훅 · 메일로 보냅니다.<br>패브릭 작업 중과 끝난 뒤 3분은 그 패브릭 경보를 보류합니다.")}</h2></header><div class="form" style="padding:14px 18px">
        <label>웹훅 주소${tip("Slack 호환 JSON 으로 보냅니다. 키는 text · title · level 입니다.")}</label><input id="n-wh" value="${esc(c.webhook)}" placeholder="https://…">
        <div class="row2"><div><label>메일 서버</label><input id="n-host" value="${esc(ml.host)}" placeholder="smtp.example.com"></div><div><label>포트</label><input id="n-port" value="${esc(ml.port)}"></div></div>
        <div class="row2"><div><label>계정</label><input id="n-user" value="${esc(ml.user)}"></div><div><label>암호</label><input id="n-pw" type="password" value="${esc(ml.password)}"></div></div>
        <div class="row2"><div><label>보내는 주소</label><input id="n-from" value="${esc(ml.from)}"></div><div><label>받는 주소</label><input id="n-to" value="${esc(ml.to)}"></div></div>
        <div class="row2"><div><label>기준 등급</label><select id="n-sev">${["info", "warning", "critical"].map(x => `<option ${x === c.severity ? "selected" : ""}>${x}</option>`).join("")}</select></div>
          <div><label>작업 실패도</label><select id="n-jobs"><option value="1" ${c.jobs ? "selected" : ""}>보냄</option><option value="0" ${c.jobs ? "" : "selected"}>안 보냄</option></select></div></div>
        <div class="err" id="n-err"></div>
        <div style="display:flex;gap:8px;margin-top:6px"><button class="btn primary" onclick="notifySave()">저장</button><button class="btn" onclick="notifyTest()">${ic("mail")}시험 보내기</button></div></div></div>
        <div class="card"><header><h2>보낸 기록</h2></header>${n.log.length ? `<table><thead><tr><th>시각</th><th>제목</th><th>등급</th><th>결과</th></tr></thead><tbody>${n.log.slice(0, 12).map(x => `<tr><td class="mono">${esc(x.time.slice(5))}</td><td>${esc(x.title)}</td><td>${esc(x.level)}</td><td class="mono faint">${esc(x.sent.map(s => s.join(" ")).join(" · ") || "보낼 곳 없음")}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">없음</div>`}</div>`,
      tokens: `<div class="card"><header><h2>API 토큰${tip("Ansible · 스크립트에서 <span class=\"mono\">Authorization: Bearer lk_…</span> 헤더로 씁니다. 토큰 원문은 만들 때 한 번만 보입니다.")}</h2><button class="btn sm primary" onclick="tokenNew()">${ic("key-round")}토큰 만들기</button></header>
        <table><thead><tr><th>이름</th><th>역할</th><th>만든 때</th><th>마지막 사용</th><th></th></tr></thead><tbody>${toks.map(t => `<tr><td><b>${esc(t.name)}</b></td><td>${pill(...(ROLE_PILL[t.role || "admin"] || ["", t.role]))}</td><td class="mono">${esc(t.created)}</td><td class="mono">${esc(t.used || "-")}</td><td class="r"><button class="btn sm danger" onclick="tokenDel('${esc(t.id)}','${esc(t.name)}')">지우기</button></td></tr>`).join("") || `<tr><td colspan="5" class="empty">없음</td></tr>`}</tbody></table></div>`,
      backup: `<div class="card"><header><h2>백업 받기${tip("설정 · 패브릭 의도 · 이력 · 요청 · 스냅숏 · 감사 기록 · 토큰 · 비밀 값을 AES-256 으로 잠근 .lkbk 파일 하나로 받습니다.<br>이미지 저장소와 관제 데이터는 빠집니다.")}</h2></header><form id="bkf" style="padding:14px 18px;max-width:420px" autocomplete="off">
          <label>백업 암호 · 8자 이상</label><input type="password" name="passphrase" autocomplete="new-password">
          <label>한 번 더</label><input type="password" name="passphrase2" autocomplete="new-password">
          <div class="err" id="bk-err"></div><button class="btn primary">${ic("download")}암호로 잠가 받기</button></form>
          <div class="hint warnline" style="padding:0 18px 14px">${ic("triangle-alert")}암호를 잃으면 백업을 풀 수 없습니다</div></div>
        <div class="card"><header><h2>복원${tip("복원 전 지금 상태를 컨트롤러 안에 한 벌 남깁니다.<br>감사 · 알림 기록은 되돌리지 않습니다. 더 새 버전에서 만든 백업은 받지 않습니다.")}</h2></header><div style="padding:14px 18px;max-width:520px">
          <label>백업 파일 (.lkbk)</label><input type="file" id="rs-f" accept=".lkbk">
          <label>백업 암호</label><input type="password" id="rs-p" autocomplete="off">
          <div class="err" id="rs-err"></div><button class="btn" onclick="restoreGo()">${ic("rotate-ccw")}내용 보고 복원</button></div></div>
        ${off ? offsiteCard(off) : ""}`,
      upgrade: `<div class="card"><header><h2>업그레이드${tip("<b>서명된 묶음만 설치합니다.</b> 묶음은 빌드하는 곳에서 <span class=\"mono\">labkit release</span> 로 만들고 서명합니다.<br>서명과 파일 해시를 맞춰 보고, 새 코드를 불러 본 뒤 바꿔 끼웁니다. 포털이 90초 안에 안 뜨면 자동으로 되돌립니다.<br>자료 형식이 더 옛것인 묶음은 받지 않습니다.")}</h2><span class="muted">지금 ${esc(up.version)}${up.previous ? ` · 이전 ${esc(up.previous)}` : ""}</span></header><div style="padding:14px 18px;display:flex;gap:10px;align-items:center;flex-wrap:wrap">
        <input type="file" id="up-f" accept=".gz,.tgz" style="width:auto"><button class="btn" onclick="upUpload()">${ic("upload")}올리고 검사</button>
        ${stg ? `<span>${pill("ok", `서명 확인 · ${esc(stg.version)}`)} <span class="faint mono">${esc(stg.sha256.slice(0, 16))}… · ${stg.files}개</span></span><button class="btn primary" onclick="upGo('install')">설치</button>` : ""}
        ${up.previous ? `<button class="btn" onclick="upGo('rollback')">이전 버전으로</button>` : ""}</div>
        ${st ? `<pre class="code wrap" style="margin:0 18px 12px">${esc(`[${st.action} · ${st.state}] ${st.time}\n` + (st.log || []).join("\n"))}</pre>` : ""}</div>`,
    }[sec] || "";
    m.innerHTML = page("설정", `labkit ${esc(up.version)}`) + `<div class="settings"><nav class="vnav">${ADMIN.map(([k, t]) => `<a href="#/admin/${k}" class="${k === sec ? "on" : ""}">${t}</a>`).join("")}</nav><div>${body}</div></div>`;
    const pf = $("#pwf");
    if (pf) pf.onsubmit = async e => {
      e.preventDefault();
      try { await api("POST", "/api/system/password", Object.fromEntries(new FormData(pf).entries())); pf.reset(); adminPage(); alert("암호를 바꿨습니다. 다른 세션은 모두 끊겼습니다."); }
      catch (x) { $("#pw-err").textContent = x.message; }
    };
    const bf = $("#bkf");
    if (bf) bf.onsubmit = async e => {
      e.preventDefault();
      const p = bf.passphrase.value;
      if (p !== bf.passphrase2.value) { $("#bk-err").textContent = "두 칸이 다름"; return; }
      try {
        const r = await fetch("/api/system/backup", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({passphrase: p}), credentials: "same-origin"});
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
        const fn = ((r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/) || [])[1] || "labkit-backup.lkbk";
        const url = URL.createObjectURL(await r.blob()), a = document.createElement("a");
        a.href = url; a.download = fn; a.click(); setTimeout(() => URL.revokeObjectURL(url), 2000);
        bf.reset(); $("#bk-err").textContent = "";
      } catch (x) { $("#bk-err").textContent = x.message; }
    };
  } catch (e) { fail(m, e, "설정"); }
}
async function notifySave() {
  const b = {webhook: $("#n-wh").value.trim(), severity: $("#n-sev").value, jobs: $("#n-jobs").value === "1",
             mail: {host: $("#n-host").value.trim(), port: $("#n-port").value.trim(), user: $("#n-user").value.trim(), password: $("#n-pw").value,
                    from: $("#n-from").value.trim(), to: $("#n-to").value.trim(), tls: true}};
  try { await api("POST", "/api/system/notify", b); adminPage(); } catch (x) { $("#n-err").textContent = x.message; }
}
async function notifyTest() {
  try { const r = await api("POST", "/api/system/notify/test", {}); alert(r.sent.map(s => s.join(": ")).join("\n")); adminPage(); } catch (x) { alert(x.message); }
}
function tokenNew() {
  drawer("API 토큰 만들기", "스크립트 · Ansible 이 쓸 토큰", `<form id="tkf">
    <label>이름</label><input name="name" placeholder="ansible" required>
    <label>역할${tip("토큰도 사용자처럼 역할을 가집니다. 자동화에는 보통 운영자면 충분합니다.")}</label>
    <select name="role"><option value="operator">운영자</option><option value="viewer">조회</option><option value="admin">관리자</option></select>
    <div class="err" id="tke"></div></form>`,
    `<button class="btn" onclick="closeDrawer()">취소</button><button class="btn primary" form="tkf">${ic("key-round")}만들기</button>`);
  $("#tkf").onsubmit = e => { e.preventDefault(); tokenMake(e.target.name.value, e.target.role.value); };
}
async function tokenMake(name, role) {
  try {
    const r = await api("POST", "/api/system/tokens", {name, role});
    drawer("새 API 토큰", esc(r.name), `<div class="banner">이 창을 닫으면 다시 볼 수 없습니다. 지금 복사해 두세요.</div><pre class="code wrap">${esc(r.token)}</pre>
      <div class="hint">curl -sk -H "Authorization: Bearer ${esc(r.token)}" https://${esc(location.host)}/api/fabric</div>`, `<button class="btn primary" onclick="closeDrawer();adminPage()">닫기</button>`);
  } catch (x) { alert(x.message); }
}
// ---- 사용자 · 역할
function userNew() {
  drawer("사용자 추가", "로컬 계정", `<form id="usf" autocomplete="off">
    <label>사용자 이름${tip("영문 소문자로 시작, 소문자 · 숫자 · . _ - 2~32자")}</label><input name="name" placeholder="kim" required autocapitalize="off" spellcheck="false">
    <label>역할</label><select name="role"><option value="operator">운영자</option><option value="viewer">조회</option><option value="admin">관리자</option></select>
    <label>처음 암호 · 8자 이상</label><input name="password" type="password" autocomplete="new-password" required>
    <label>패브릭 범위${tip("고르지 않으면 모든 패브릭. 관리자 역할에는 쓰지 않습니다.")}</label>${scopeBoxes([])}
    <div class="err" id="use"></div></form>`,
    `<button class="btn" onclick="closeDrawer()">취소</button><button class="btn primary" form="usf">${ic("plus")}추가</button>`);
  $("#usf").onsubmit = async e => {
    e.preventDefault();
    const f = e.target;
    try { await api("POST", "/api/system/users", {name: f.name.value, role: f.role.value, password: f.password.value, fabrics: scopePicked(f)}); closeDrawer(); adminPage(); }
    catch (x) { $("#use").textContent = x.message; }
  };
}
// 패브릭 범위 고르기 (이름 목록은 왼쪽 메뉴가 받아 둔 S.fabList)
function scopeBoxes(sel) {
  const names = (S.fabList || []).map(f => f.name);
  return names.length ? `<div class="chk-grid">${names.map(n => `<label class="chk"><input type="checkbox" name="fab" value="${esc(n)}" ${sel.includes(n) ? "checked" : ""}><span class="mono">${esc(n)}</span></label>`).join("")}</div>`
    : `<div class="faint">아직 패브릭이 없습니다</div>`;
}
const scopePicked = f => $$('input[name="fab"]:checked', f).map(x => x.value);
async function userScope(name) {
  const us = await api("GET", "/api/system/users"), u = us.users.find(x => x.name === name) || {};
  drawer(`패브릭 범위 · ${name}`, "고르지 않으면 모든 패브릭", `<form id="scf">${scopeBoxes(u.fabrics || [])}<div class="err" id="sce"></div></form>`,
    `<button class="btn" onclick="closeDrawer()">취소</button><button class="btn primary" form="scf">저장</button>`);
  $("#scf").onsubmit = async e => {
    e.preventDefault();
    try { await api("POST", `/api/system/users/${encodeURIComponent(name)}/set`, {fabrics: scopePicked(e.target)}); closeDrawer(); adminPage(); }
    catch (x) { $("#sce").textContent = x.message; }
  };
}
async function userSet(name, patch) {
  try { await api("POST", `/api/system/users/${encodeURIComponent(name)}/set`, patch); adminPage(); } catch (x) { alert(x.message); adminPage(); }
}
function userPw(name) {
  const pw = prompt(`${name} 의 새 암호 (8자 이상)`);
  if (pw) userSet(name, {password: pw});
}
async function userDel(name) {
  if (!confirm(`사용자 ${name} 을(를) 지웁니다. 열린 세션도 바로 끊깁니다.`)) return;
  try { await api("POST", `/api/system/users/${encodeURIComponent(name)}/delete`, {}); adminPage(); } catch (x) { alert(x.message); }
}
async function rbacSet(patch) {
  try { const s = await api("POST", "/api/system/rbac", patch); if (S.me) S.me.sep = s.separate_approval; adminPage(); } catch (x) { alert(x.message); }
}
async function tokenDel(id, name) {
  if (!confirm(`토큰 ${name} 을(를) 지웁니다. 이 토큰을 쓰던 스크립트는 바로 막힙니다.`)) return;
  try { await api("POST", `/api/system/tokens/${id}/delete`, {}); adminPage(); } catch (x) { alert(x.message); }
}
async function upload(path, f, pass) {
  const h = {"Content-Type": "application/octet-stream"};
  if (pass != null) h["X-Labkit-Passphrase"] = encodeURIComponent(pass);
  const r = await fetch(path, {method: "POST", headers: h, body: f, credentials: "same-origin"});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
async function restoreGo() {
  const f = $("#rs-f").files[0], p = $("#rs-p").value;
  if (!f) { $("#rs-err").textContent = "백업 파일을 고르세요"; return; }
  try {
    const man = await upload("/api/system/restore/inspect", f, p);
    if (!confirm(`${man.time} 에 ${man.host} 에서 만든 백업 (labkit ${man.version}) 으로 복원합니다. 지금 설정 · 의도 · 이력이 바뀌고 포털이 다시 뜹니다. 진행할까요?`)) return;
    await upload("/api/system/restore", f, p);
    alert("복원했습니다. 포털이 다시 뜨면 다시 로그인하세요.");
    setTimeout(() => location.reload(), 4000);
  } catch (x) { $("#rs-err").textContent = x.message; }
}
async function upUpload() {
  const f = $("#up-f").files[0];
  if (!f) return alert("꾸러미 파일을 고르세요");
  try { const r = await upload("/api/system/upgrade/upload", f); alert(`검사 통과: ${r.current} → ${r.version} (${r.files}개 항목)`); adminPage(); } catch (x) { alert(x.message); }
}
async function upGo(act) {
  if (!confirm(act === "install" ? "올린 꾸러미를 설치합니다. 포털 · 관제 서비스가 다시 뜹니다 (진행 중인 작업은 끊김). 진행할까요?" : "이전 버전으로 되돌립니다. 서비스가 다시 뜹니다. 진행할까요?")) return;
  try {
    await api("POST", `/api/system/upgrade/${act}`, {});
    const t0 = Date.now();
    const poll = async () => {
      let st = null;
      try { st = (await api("GET", "/api/system/upgrade")).status; } catch (e) {}
      if (st && (st.state === "done" || st.state === "failed")) { alert(st.state === "done" ? `업그레이드했습니다. 지금 ${st.version}` : `실패: ${st.error}`); location.reload(); return; }
      if (Date.now() - t0 < 300000) setTimeout(poll, 3000);
    };
    setTimeout(poll, 3000);
    $("#main").insertAdjacentHTML("afterbegin", `<div class="banner">업그레이드 중입니다. 서비스가 다시 뜨는 동안 잠깐 끊깁니다</div>`);
  } catch (x) { alert(x.message); }
}
async function apiPage(quiet) {
  const m = $("#main");
  crumb([["관리"], ["API"]]);
  if (quiet === true) return;
  try {
    const sp = await api("GET", "/api/openapi.json");
    const groups = {};
    Object.entries(sp.paths).forEach(([p, ops]) => Object.entries(ops).forEach(([mt, op]) => (groups[op.tags[0]] = groups[op.tags[0]] || []).push([mt.toUpperCase(), p, op])));
    const MC = {GET: "info", POST: "ok", DELETE: "bad"};
    m.innerHTML = page("API", `${esc(sp.info.title)} ${esc(sp.info.version)} · OpenAPI 3.0`, `<a class="btn" href="/api/openapi.json" target="_blank">${ic("code-xml")}openapi.json</a>`) +
      `<div class="banner">${esc(sp.info.description)} 인증: 로그인 쿠키 또는 <span class="mono">Authorization: Bearer lk_…</span> (설정 → API 토큰).</div>` +
      Object.entries(groups).map(([g, rows]) => `<div class="card"><header><h2>${esc(g)}</h2><span class="muted">${rows.length}</span></header><table><tbody>
        ${rows.map(([mt, p, op]) => `<tr><td style="width:80px">${pill(MC[mt] || "", mt)}</td><td class="mono" style="width:420px">${esc(p)}</td><td>${esc(op.summary)}${Object.keys(op.responses)[0] === "202" ? ` ${pill("plain", "작업")}` : ""}
          ${op.requestBody ? `<details><summary class="faint">본문 예시</summary><pre class="code">${esc(JSON.stringify(op.requestBody.content["application/json"].example, null, 1))}</pre></details>` : ""}</td></tr>`).join("")}</tbody></table></div>`).join("");
  } catch (e) { fail(m, e, "API"); }
}

// ---- 백업 바깥 보관 (Git · SFTP)
function offState(s) {
  if (!s || !s.last_try) return `<span class="faint">아직 보낸 적 없음</span>`;
  return s.ok ? `${pill("ok plain", "성공")} <span class="mono faint">${esc(s.last_ok)}</span> <span class="faint">${esc(s.result || "")}</span>`
              : `${pill("bad plain", `실패 ${s.fails || 1}번`)} <span class="mono faint">${esc(s.last_try)}</span><div class="err" style="margin:4px 0 0;white-space:pre-wrap">${esc(s.error || "")}</div>`;
}
function offsiteCard(o) {
  const g = o.config.git, s = o.config.sftp, st = o.state || {};
  const hours = Array.from({length: 24}, (_, h) => `<option value="${h}" ${h === s.hour ? "selected" : ""}>${String(h).padStart(2, "0")}:00</option>`).join("");
  const miss = ["git", "sftp"].filter(k => !o.tools[k]);
  return `<div class="card"><header><h2>바깥 보관${tip("컨트롤러가 망가져도 설정이 남게, 장비 설정을 컨트롤러 밖으로 보냅니다.<br><b>Git</b> 자동 백업이 바뀐 것을 찾으면 패브릭 · 장비별 파일로 커밋해 push 합니다 (시각 줄 제외, 패브릭 의도의 암호는 가림).<br><b>SFTP</b> 하루 한 번 정한 시각에 모든 패브릭의 최근 설정을 tar.gz 로 보냅니다. 암호를 넣으면 컨트롤러 전체 백업(.lkbk)도 함께 보냅니다.<br>장비 설정에는 암호 해시 · SNMP 커뮤니티가 들어 있으니 접근이 제한된 저장소를 쓰세요.")}</h2>
      ${o.pending ? `<span class="muted">보낼 새 백업 있음</span>` : ""}</header>
    <div style="padding:14px 18px;max-width:640px">
      ${miss.length ? `<div class="hint warnline">${ic("triangle-alert")}컨트롤러에 ${miss.join(" · ")} 이(가) 없습니다 — <span class="mono">sudo apt install ${miss.join(" ")}</span></div>` : ""}
      <label>컨트롤러 공개 키${tip("받는 쪽(Git 서버의 배포 키, SFTP 계정의 authorized_keys)에 이 키를 넣습니다. 처음 붙는 서버의 호스트 키는 기억해 두고, 다음에 바뀌면 거부합니다.")}</label>
      <div style="display:flex;gap:8px;align-items:center"><input class="mono" id="of-pub" readonly value="${esc(o.public_key || "(키 없음)")}"><button class="btn sm" onclick="copyField('of-pub')">${ic("copy")}복사</button></div>
      <h3 class="sect">${ic("git-branch")}Git</h3>
      <label class="chk"><input type="checkbox" id="of-g-on" ${g.enabled ? "checked" : ""}> 바뀔 때마다 커밋 · push</label>
      <div class="row2"><div><label>저장소 주소</label><input class="mono" id="of-g-url" placeholder="git@git.example.lab:net/configs.git" value="${esc(g.url)}"></div>
        <div><label>브랜치</label><input class="mono" id="of-g-br" value="${esc(g.branch)}"></div></div>
      <div class="kv-line">${offState(st.git)}</div>
      <h3 class="sect">${ic("server")}SFTP</h3>
      <label class="chk"><input type="checkbox" id="of-s-on" ${s.enabled ? "checked" : ""}> 하루 한 번 보내기</label>
      <div class="row2"><div><label>서버</label><input class="mono" id="of-s-host" placeholder="192.0.2.5" value="${esc(s.host)}"></div>
        <div><label>포트</label><input class="mono" id="of-s-port" value="${esc(s.port)}"></div>
        <div><label>계정</label><input class="mono" id="of-s-user" value="${esc(s.user)}"></div>
        <div><label>폴더</label><input class="mono" id="of-s-path" value="${esc(s.path)}"></div>
        <div><label>보내는 시각</label><select id="of-s-hour">${hours}</select></div>
        <div><label>남길 개수 (종류별)</label><input class="mono" id="of-s-keep" value="${esc(s.keep)}"></div></div>
      <label>컨트롤러 백업 암호${tip("넣으면 컨트롤러 전체 백업(.lkbk)을 이 암호로 잠가 같이 보냅니다. 비우면 장비 설정만 보냅니다. 암호는 컨트롤러 안에 잠가 둡니다.")}</label>
      <input type="password" id="of-s-pw" autocomplete="new-password" placeholder="${s.passphrase ? "설정됨 · 바꿀 때만 입력" : "비우면 장비 설정만"}">
      ${s.passphrase ? `<label class="chk"><input type="checkbox" id="of-s-pwclr"> 컨트롤러 백업은 보내지 않음 (암호 지우기)</label>` : ""}
      <div class="kv-line">${offState(st.sftp)}</div>
      <div class="err" id="of-err"></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:6px"><button class="btn primary" onclick="offSave()">저장</button>
        <button class="btn" onclick="offTest('git')">${ic("plug")}Git 시험</button><button class="btn" onclick="offTest('sftp')">${ic("plug")}SFTP 시험</button>
        <button class="btn" onclick="offRun()">${ic("upload")}지금 보내기</button></div>
    </div></div>`;
}
function copyField(id) {
  const el = $("#" + id);
  el.select();
  (navigator.clipboard ? navigator.clipboard.writeText(el.value) : Promise.reject()).catch(() => document.execCommand("copy"));
}
function offBody() {
  const pw = $("#of-s-pw").value, clr = $("#of-s-pwclr") && $("#of-s-pwclr").checked;
  return {git: {enabled: $("#of-g-on").checked, url: $("#of-g-url").value.trim(), branch: $("#of-g-br").value.trim() || "main"},
          sftp: {enabled: $("#of-s-on").checked, host: $("#of-s-host").value.trim(), port: $("#of-s-port").value.trim(), user: $("#of-s-user").value.trim(),
                 path: $("#of-s-path").value.trim(), hour: $("#of-s-hour").value, keep: $("#of-s-keep").value.trim(),
                 passphrase: clr ? "" : (pw || "********")}};
}
async function offSave() {
  try { await api("POST", "/api/system/offsite", offBody()); adminPage(); }
  catch (x) { $("#of-err").textContent = x.message; }
}
async function offTest(kind) {
  const e = $("#of-err");
  e.textContent = "";
  try {
    await api("POST", "/api/system/offsite", offBody());
    e.innerHTML = `<span class="faint">${kind === "git" ? "Git" : "SFTP"} 연결 시험 중…</span>`;
    const r = await api("POST", "/api/system/offsite/test", {kind});
    e.innerHTML = r.ok ? `<span class="okline">${ic("circle-check")}${esc(r.message)}</span>` : esc(r.message);
  } catch (x) { e.textContent = x.message; }
}
async function offRun() {
  const e = $("#of-err");
  try {
    await api("POST", "/api/system/offsite", offBody());
    e.innerHTML = `<span class="faint">보내는 중…</span>`;
    const r = await api("POST", "/api/system/offsite/run", {kind: "all"});
    await adminPage();
    const bad = Object.entries(r.result).filter(([, v]) => !v.ok);
    $("#of-err").innerHTML = bad.length ? esc(bad.map(([k, v]) => `${k}: ${v.message}`).join("\n"))
      : `<span class="okline">${ic("circle-check")}${esc(Object.entries(r.result).map(([k, v]) => `${k} ${v.message}`).join(" · "))}</span>`;
  } catch (x) { e.textContent = x.message; }
}

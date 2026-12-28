// labkit 포털 — 관제: Grafana · 사건·경보 · 데이터 상태
"use strict";
// ---- 관제
const ALERT = {DeviceUnreachable: "장비 응답 없음", BgpSessionDown: "BGP 세션 끊김", FabricLinkDown: "패브릭 링크 다운",
  HostPortDown: "호스트 포트 다운", VtepPeerMissing: "원격 VTEP 모자람", ConfigDrift: "설정이 의도와 다름", HighCpu: "CPU 높음",
  RouteDrop: "경로 급감", EndpointDrop: "엔드포인트 급감", EndpointFlap: "엔드포인트 잦은 이동", InterfaceErrors: "포트 에러 증가",
  SyslogErrorBurst: "오류 로그 몰림", CpuSpike: "CPU 급등", HighMemory: "메모리 높음", SlowPoll: "API 응답 느림"};

function monitorPage(quiet) {
  if (quiet) return;
  crumb([["관제", "#/monitor"], ["대시보드"]]);
  $("#main").innerHTML = page("대시보드", "Prometheus 30초 수집 · Grafana", `<a class="btn" href="/grafana/d/labkit-fabric/?orgId=1" target="_blank" rel="noopener">${ic("external-link")}새 창으로</a>`) +
    `<div class="card" style="overflow:hidden"><iframe src="/grafana/d/labkit-fabric/?orgId=1&kiosk${P.grafana ? "&theme=" + (dark() ? "dark" : "light") : ""}" title="Grafana" style="display:block;width:100%;height:calc(100vh - 150px);border:0;background:var(--panel)"></iframe></div>`;
}

async function alertsPage(quiet) {
  const m = $("#main"), view = S.alertView || "inc";
  crumb([["관제", "#/monitor"], ["사건 · 경보"]]);
  if (!quiet) m.innerHTML = page("사건 · 경보", "불러오는 중");
  try {
    const [inc, al] = await Promise.all([api("GET", "/api/monitor/incidents"), api("GET", "/api/monitor/alerts").catch(() => [])]);
    const fir = al.filter(a => a.state === "firing").length;
    const sw = `<div class="seg"><button class="${view === "inc" ? "on" : ""}" onclick="S.alertView='inc';alertsPage()">사건 ${inc.length}</button><button class="${view === "raw" ? "on" : ""}" onclick="S.alertView='raw';alertsPage()">경보 ${al.length}</button></div>`;
    let body;
    if (view === "inc") {
      body = inc.length ? inc.map(x => incidentCard(x)).join("") : `<div class="card">${emptyCta("circle-check", "열린 사건이 없습니다", "경보 · 설정 드리프트 · 장비 로그가 같은 장비에서 겹치면 사건 하나로 묶여 여기에 뜹니다.")}</div>`;
    } else {
      al.sort((a, b) => (a.labels.severity === "critical" ? 0 : 1) - (b.labels.severity === "critical" ? 0 : 1) || (a.activeAt < b.activeAt ? 1 : -1));
      body = `<div class="card">${al.length ? `<table><thead><tr><th>등급</th><th>경보</th><th>내용</th><th>패브릭</th><th>장비</th><th>상태</th><th>시작</th></tr></thead><tbody>
        ${al.map(a => `<tr><td>${sevPill(a.labels.severity)}</td>
          <td>${esc(ALERT[a.labels.alertname] || a.labels.alertname)}</td><td>${esc((a.annotations || {}).summary || "")}</td>
          <td class="mono"><a href="#/fabrics/${esc(a.labels.fabric)}">${esc(a.labels.fabric)}</a></td><td class="mono">${esc(a.labels.device)}</td>
          <td>${a.state === "firing" ? pill("bad plain", "발생") : pill("plain", "대기")}</td>
          <td class="muted mono">${esc((a.activeAt || "").replace("T", " ").slice(0, 19))}</td></tr>`).join("")}</tbody></table>`
        : `<div class="empty">발생한 경보가 없습니다</div>`}</div>`;
    }
    m.innerHTML = page("사건 · 경보", `열린 사건 ${inc.length} · 발생 경보 ${fir}${tip("사건은 같은 원인에서 나온 경보를 묶은 것입니다.<br>장비 응답 없음 → 링크 다운 → BGP 끊김 순으로 원인을 정하고, 그 결과로 보이는 이웃의 BGP · 원격 VTEP 경보를 아래에 붙입니다.<br>관련 로그는 사건 시작 5분 전부터 보여 줍니다.")}`, sw) + body;
  } catch (e) { if (!quiet) fail(m, e, "사건 · 경보"); }
}
const sevPill = s => s === "critical" ? pill("bad", "심각") : pill("warn", "주의");
const KIND = {device: "장비", link: "링크", bgp: "BGP", drift: "설정", anomaly: "이상 징후", other: "기타"};
function incidentCard(x) {
  const open = (S.incOpen || (S.incOpen = {}))[x.id];
  return `<div class="card inc"><header onclick="S.incOpen['${x.id}']=!S.incOpen['${x.id}'];alertsPage(true)" style="cursor:pointer">
      <h2>${sevPill(x.severity)} <span class="tag">${KIND[x.kind]}</span> ${esc(x.title)}</h2>
      <span class="muted">${esc(x.fabric)} · 경보 ${x.alerts.length} · ${ago(x.started)} 시작 ${open ? "▾" : "▸"}</span></header>
    ${open ? `<div class="cols" style="grid-template-columns:1.2fr 1fr;gap:0">
      <div style="border-right:1px solid var(--line)"><dl class="kv"><dt>원인 후보</dt><dd><b>${esc(x.root)}</b></dd><dt>장비</dt><dd>${x.devices.map(d => `<span class="tag">${esc(d)}</span>`).join("")}</dd></dl>
        <table><thead><tr><th>경보</th><th>장비</th><th>내용</th><th>시작</th></tr></thead><tbody>${x.alerts.map((a, i) =>
          `<tr><td>${i === 0 ? "<b>" : ""}${esc(ALERT[a.name] || a.name)}${i === 0 ? "</b>" : ""}</td><td class="mono">${esc(a.device)}</td><td>${esc(a.summary)}</td><td class="muted mono">${new Date(a.since * 1000).toLocaleTimeString("sv-SE")}</td></tr>`).join("")}</tbody></table></div>
      <div><div class="sub">확인 순서</div><ol class="steps">${x.checks.map(c => `<li>${esc(c)}</li>`).join("")}</ol>
        <div style="padding:0 14px 12px"><a class="btn sm" href="#/fabrics/${esc(x.fabric)}/${x.kind === "drift" ? "compliance" : "logs"}">${x.kind === "drift" ? "준수 탭" : "패브릭 로그"}</a></div></div></div>
      <div class="sub">관련 로그 <span class="muted">${x.logs.length}</span></div>
      ${x.logs.length ? `<table><tbody>${x.logs.map(l => `<tr><td class="mono" style="white-space:nowrap">${new Date(l.time * 1000).toLocaleTimeString("sv-SE")}</td><td class="mono">${esc(l.device)}</td><td class="mono" style="font-size:11.5px;word-break:break-all">${esc(l.msg)}</td></tr>`).join("")}</tbody></table>`
        : `<div class="empty" style="padding:12px">이 장비들에서 받은 로그가 없습니다</div>`}` : ""}</div>`;
}

async function qualityPage(quiet) {
  const m = $("#main");
  crumb([["관제", "#/monitor"], ["데이터 상태"]]);
  try {
    const q = await api("GET", "/api/monitor/quality");
    const ST = {ok: ["ok", "정상"], warn: ["warn", "늦음"], bad: ["bad", "실패"]};
    const age = s => s == null ? "-" : s < 60 ? `${s}초` : s < 3600 ? `${Math.round(s / 60)}분` : `${Math.round(s / 3600)}시간`;
    const tgOk = q.targets.length && q.targets.every(t => t.health === "up");
    m.innerHTML = page("데이터 상태", `수집 · 저장 · 로그 · 백업 · 점검${tip("상태 · BGP · CPU 는 수집기가 장비 API 로 30초마다 묻고, 포트 카운터는 장비가 gNMI 로 10초마다 보냅니다. 한쪽이 끊겨도 다른 쪽으로 봅니다.<br>준수 점검은 5분마다 하고 결과가 바뀔 때만 이력에 남깁니다. 설정 백업은 1시간마다 바뀐 장비만 합니다.")}`) +
      `<div class="kpis">
        <div class="kpi"><div class="k">수집기</div><div class="v">${q.collector ? pill("ok", "동작") : pill("bad", "멈춤")}</div><div class="d">30초마다 장비 API</div></div>
        <div class="kpi"><div class="k">Prometheus</div><div class="v">${q.prometheus ? pill(tgOk ? "ok" : "bad", tgOk ? "수집 중" : "오류") : pill("bad", "응답 없음")}</div><div class="d">${q.targets.map(t => `${esc(t.job)} ${t.duration}s`).join(" · ") || "-"}</div></div>
        <div class="kpi"><div class="k">장비 수집</div><div class="v">${q.devices.filter(d => d.status === "ok").length}<small>/${q.devices.length} 정상</small></div><div class="d">늦음 기준 90초${tip("90초 넘게 못 읽었거나 한 번에 30초 넘게 걸리면 늦음입니다.")}</div></div>
      </div>
      <div class="card"><header><h2>장비별</h2></header>${q.devices.length ? `<table><thead><tr><th>패브릭</th><th>장비</th><th>관리 주소</th><th>상태</th><th class="r">마지막 수집</th><th class="r">걸린 시간</th><th class="r">마지막 syslog</th><th>gNMI</th><th>오류</th></tr></thead><tbody>
        ${q.devices.map(d => `<tr><td class="mono"><a href="#/fabrics/${esc(d.fabric)}">${esc(d.fabric)}</a></td><td class="mono"><b>${esc(d.device)}</b></td><td class="mono">${esc(d.mgmt || "")}</td>
          <td>${pill(...ST[d.status])}</td><td class="r mono">${age(d.age)} 전</td><td class="r mono">${d.seconds ?? "-"}s</td><td class="r mono">${d.syslog_age == null ? "-" : age(d.syslog_age) + " 전"}</td><td>${d.gnmi == null ? "-" : d.gnmi ? pill("ok plain", "수신") : pill("warn plain", "없음")}</td>
          <td class="mono" style="font-size:11.5px;color:var(--bad)">${esc(d.error || "")}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">관리망이 있는 패브릭이 없습니다</div>`}</div>
      <div class="card"><header><h2>패브릭별</h2></header><table><thead><tr><th>패브릭</th><th class="r">상태 스냅숏</th><th>마지막 준수 점검</th><th>마지막 백업</th></tr></thead><tbody>
        ${Object.entries(q.fabrics).map(([f, x]) => `<tr><td class="mono"><a href="#/fabrics/${esc(f)}">${esc(f)}</a></td><td class="r mono">${age(x.snapshot_age)} 전</td><td class="mono">${esc(x.last_check || "-")}</td><td class="mono">${esc(x.last_backup || "-")}</td></tr>`).join("")}</tbody></table></div>`;
  } catch (e) { if (!quiet) fail(m, e, "데이터 상태"); }
}

// 장비 실시간 상태 (수집기) → 상태 배지 · 색
function devHealth(st) {
  if (!st) return ["", "수집 전"];
  if (!st.up) return ["bad", "응답 없음"];
  const peers = Object.values(st.bgp || {}).concat(Object.values(st.evpn || {}));
  const links = Object.values(st.ifaces || {}).filter(i => i.kind === "fabric");
  if (peers.some(p => !p.up) || links.some(i => !i.up)) return ["bad", "장애"];
  if (st.vteps && st.vteps.got.length < st.vteps.want) return ["warn", "주의"];
  return ["ok", "정상"];
}
const upOf = o => { const v = Object.values(o || {}); return v.length ? `${v.filter(x => x.up).length}/${v.length}` : "-"; };

// ---- 정기 리포트
const RPT = {daily: "일간", weekly: "주간"};
const WDAY = ["월", "화", "수", "목", "금", "토", "일"];
async function reportsPage(quiet) {
  const m = $("#main");
  crumb([["관제", "#/monitor"], ["리포트"]]);
  if (quiet === true) return;
  const isAdmin = !S.me || S.me.role === "admin", canMake = !S.me || S.me.role !== "viewer";
  if (S.me && (S.me.fabrics || []).length) {
    m.innerHTML = page("리포트", "") + `<div class="banner warn">리포트는 모든 패브릭을 담기 때문에 패브릭 범위가 정해진 사용자는 볼 수 없습니다.</div>`;
    return;
  }
  try {
    const d = await api("GET", "/api/reports");
    if (!stillOn("reports")) return;
    const c = d.config, hours = Array.from({length: 24}, (_, h) => `<option value="${h}" ${h === c.hour ? "selected" : ""}>${String(h).padStart(2, "0")}:00</option>`).join("");
    const acts = canMake ? `<button class="btn" onclick="rptMake('daily')">${ic("plus")}일간 지금 만들기</button><button class="btn" onclick="rptMake('weekly')">${ic("plus")}주간 지금 만들기</button>` : "";
    m.innerHTML = page("리포트", `하루 · 한 주 운영 요약${tip("패브릭마다 장비 가용률 · 최고 CPU · 울린 경보 · 준수 · 변경 · 요청 · 초기화 · 자동 백업 · 엔드포인트, 컨트롤러의 작업 · 로그인 · 바깥 보관 · 디스크를 HTML 한 장으로 남깁니다.<br>새 탭에서 열어 인쇄하면 PDF 로 저장됩니다.")}`, acts) +
      `<div class="card"><header><h2>남긴 리포트 <span class="muted">${d.reports.length}</span></h2></header>${d.reports.length ? `<table><thead><tr><th>종류</th><th>기간</th><th>판정</th><th class="r">패브릭</th><th class="r">경보</th><th class="r">변경</th><th class="r">실패 작업</th><th></th></tr></thead><tbody>
        ${d.reports.map(r => `<tr><td>${pill(r.period === "weekly" ? "info plain" : "plain", RPT[r.period] || r.period)}</td><td class="mono">${esc(r.from)} ~ ${esc(r.to)}</td>
          <td>${r.grade === "ok" ? pill("ok plain", "문제 없음") : pill("warn plain", "확인할 것")}</td><td class="r">${r.fabrics}</td><td class="r">${r.alerts}</td><td class="r">${r.changes}</td><td class="r">${r.failed}</td>
          <td class="r" style="white-space:nowrap"><a class="btn sm" href="/api/reports/${esc(r.id)}" target="_blank" rel="noopener">${ic("external-link")}열기</a>
            ${isAdmin ? `<button class="btn sm danger" onclick="rptDel('${esc(r.id)}')">지우기</button>` : ""}</td></tr>`).join("")}</tbody></table>`
        : emptyBox("아직 만든 리포트가 없습니다", "file-check")}</div>` +
      (isAdmin ? `<div class="card"><header><h2>만들기 · 보내기${tip("감시 서비스가 정한 시각이 지나면 그날 리포트를 만듭니다. 보내기를 켜면 설정 → 알림의 웹훅 · 메일로 요약을 보내고, 메일에는 리포트 전체를 본문으로 넣습니다.")}</h2></header>
        <div style="padding:14px 18px;max-width:560px">
          <label class="chk"><input type="checkbox" id="rp-d" ${c.daily ? "checked" : ""}> 일간 (지난 24시간)</label>
          <label class="chk"><input type="checkbox" id="rp-w" ${c.weekly ? "checked" : ""}> 주간 (지난 7일)</label>
          <div class="row2"><div><label>만드는 시각</label><select id="rp-h">${hours}</select></div>
            <div><label>주간 요일</label><select id="rp-wd">${WDAY.map((w, i) => `<option value="${i}" ${i === c.weekday ? "selected" : ""}>${w}요일</option>`).join("")}</select></div>
            <div><label>남길 개수</label><input class="mono" id="rp-k" value="${esc(c.keep)}"></div>
            <div><label>알림으로 보내기</label><select id="rp-s"><option value="1" ${c.send ? "selected" : ""}>보냄</option><option value="0" ${c.send ? "" : "selected"}>안 보냄</option></select></div></div>
          <div class="err" id="rp-err"></div><button class="btn primary" onclick="rptSave()">저장</button></div></div>` : "");
  } catch (e) { fail(m, e, "리포트"); }
}
async function rptMake(period) {
  try {
    const r = await api("POST", "/api/reports", {period});
    await reportsPage();
    window.open(`/api/reports/${r.id}`, "_blank", "noopener");
  } catch (x) { alert(x.message); }
}
async function rptDel(id) {
  if (!confirm(`리포트 ${id} 를 지울까요?`)) return;
  try { await api("POST", `/api/reports/${id}/delete`, {}); reportsPage(); } catch (x) { alert(x.message); }
}
async function rptSave() {
  const b = {daily: $("#rp-d").checked, weekly: $("#rp-w").checked, hour: $("#rp-h").value, weekday: $("#rp-wd").value,
             keep: $("#rp-k").value.trim(), send: $("#rp-s").value === "1"};
  try { await api("POST", "/api/reports/config", b); reportsPage(); } catch (x) { $("#rp-err").textContent = x.message; }
}

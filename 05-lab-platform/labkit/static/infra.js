// labkit 포털 — 인프라: 노드 · 카탈로그 · 작업
"use strict";
// ---- 노드
const power = p => p === "poweredOn" ? pill("ok", "켜짐") : pill("", "꺼짐");
async function nodesPage(quiet) {
  const m = $("#main");
  crumb([["인프라", "#/nodes"], ["노드"]]);
  if (!quiet) m.innerHTML = page("노드", "불러오는 중");
  try {
    const ns = await api("GET", "/api/nodes");
    m.innerHTML = page("노드", `${ns.length}대${tip("ESXi VM 주석에 labkit 표시가 있는 VM 만 노드로 봅니다.")}`, `<button class="btn primary" onclick="newNode()">${ic("plus")}노드 만들기</button>`) +
      `<div class="card">${ns.length ? `<table><thead><tr><th>이름</th><th>역할</th><th>IP</th><th>전원</th><th>크기</th><th>앱</th><th></th></tr></thead><tbody>
        ${ns.map(n => `<tr><td><div style="display:flex;align-items:center;gap:.7rem">${roleBadge(n.role, true)}<div><b>${esc(n.name)}</b><div class="faint mono">${esc(n.vm)}</div></div></div></td>
          <td>${esc(n.role)}</td><td class="mono">${esc(n.ip)}</td><td>${power(n.power)}</td>
          <td class="mono">${n.cpu} vCPU · ${Math.round(n.mem/1024)} GB · ${n.disk} GB</td>
          <td>${(n.apps || []).map(a => `<span class="tag">${esc(a)}</span>`).join("") || `<span class="faint">-</span>`}</td>
          <td class="r" style="white-space:nowrap">
            ${n.power === "poweredOn" && n.ip ? termBtn("node", n.name) : ""}
            <button class="btn sm" onclick="nodeApps('${esc(n.name)}','${esc(n.ip)}')">${ic("boxes")}앱</button>
            <button class="btn sm" onclick="nodePower('${esc(n.name)}','${n.power === "poweredOn" ? "off" : "on"}')">${n.power === "poweredOn" ? "끄기" : "켜기"}</button>
            <button class="btn sm danger" onclick="nodeRm('${esc(n.name)}')">삭제</button></td></tr>`).join("")}</tbody></table>`
        : emptyCta("server", "노드가 없습니다", "카탈로그에서 역할을 고르면 첫 부팅에 설정까지 끝난 VM 이 만들어집니다.", `<button class="btn primary" onclick="newNode()">${ic("plus")}노드 만들기</button>`)}</div>`;
  } catch (e) {
    if (quiet) return;
    if (/govc|ESXi|sdk/.test(e.message)) {                 // ESXi 가 안 닿음: 화면은 살리고 까닭과 할 일을 보여 줌
      m.innerHTML = page("노드", "ESXi 연결 안 됨") + `<div class="banner warn"><span>ESXi 에 닿지 않아 노드 목록을 읽지 못했습니다. 패브릭 · 관제는 그대로 씁니다.<div class="mono faint" style="margin-top:.3rem">${esc(e.message.slice(0, 220))}</div></span><div class="acts"><a class="btn sm" href="#/system">시스템 상태</a></div></div>` +
        `<div class="card">${emptyCta("server", "노드 목록을 읽지 못했습니다", "ESXi 주소 · 계정 · 방화벽을 확인하세요. 다시 닿으면 이 화면이 저절로 채워집니다.", "")}</div>`;
    } else fail(m, e, "노드");
  }
}

let catalogCache = null;
const catalog = async () => catalogCache ||= await api("GET", "/api/catalog");

async function newNode(pick) {
  const c = await catalog();
  drawer("노드 만들기", "역할 기본값으로 크기를 채웁니다", `<form id="nf">
    <label>이름</label><input name="name" placeholder="syslog-1" pattern="[a-z0-9][a-z0-9-]{0,28}[a-z0-9]" required>
    <label>역할</label><select name="role">${c.roles.map(r => `<option value="${esc(r.name)}" ${r.name === pick ? "selected" : ""}>${esc(r.name)} · ${esc(r.summary)}</option>`).join("")}</select>
    <div class="row"><div><label>vCPU</label><input name="cpu" type="number" min="1" max="32"></div>
      <div><label>메모리 (MB)</label><input name="mem" type="number" min="1024" step="1024"></div>
      <div><label>디스크 (GB)</label><input name="disk" type="number" min="25"></div></div>
    <div class="hint" id="sz"></div>
    <label>IP</label><input name="ip" placeholder="자동 (풀에서)">
    <label>첫 부팅 뒤 켤 앱${tip("앱은 Docker 위에서 돕니다. docker 역할이 아니면 앱을 올릴 때 Docker 를 켭니다.<br><b>추천</b> 표시는 이 역할과 잘 맞는 앱입니다.")}</label><div class="checks" id="nf-apps"></div>
    <div class="err" id="ne"></div></form>`,
    `<button class="btn" onclick="closeDrawer()">취소</button><button class="btn primary" form="nf">${ic("plus")}만들기</button>`);
  const f = $("#nf"), sz = () => {
    const r = c.roles.find(x => x.name === f.role.value), sug = r.suggest || [];
    $("#sz").textContent = `기본값 ${r.size.cpu} vCPU · ${r.size.mem} MB · ${r.size.disk} GB`;
    const on = new Set([...f.querySelectorAll("input[name=apps]:checked")].map(x => x.value));
    const order = [...c.apps].sort((a, b) => sug.includes(b.name) - sug.includes(a.name));
    $("#nf-apps").innerHTML = order.map(a => `<label><input type="checkbox" name="apps" value="${esc(a.name)}" ${on.has(a.name) ? "checked" : ""}><span data-tip><span class="tip-b">${esc(a.detail || a.summary)}</span><b>${esc(a.name)}</b> <span class="muted">${esc(a.summary)}</span>${sug.includes(a.name) ? ` ${pill("ok plain", "추천")}` : ""}</span></label>`).join("") || `<span class="faint">없음</span>`;
  };
  f.role.onchange = sz; sz();
  f.onsubmit = async e => {
    e.preventDefault();
    const b = {name: f.name.value.trim(), role: f.role.value, ip: f.ip.value.trim(),
      cpu: +f.cpu.value || null, mem: +f.mem.value || null, disk: +f.disk.value || null,
      apps: $$("input[name=apps]:checked", f).map(x => x.value)};
    try { const j = await api("POST", "/api/nodes", b); showJob(j.id, () => route()); }
    catch (x) { $("#ne").textContent = x.message; }
  };
}

async function nodeApps(name, ip) {
  const c = await catalog();
  drawer(`${name} · 앱`, `<span class="mono">${esc(ip)}</span>`, `<div id="as" class="muted">상태 확인 중</div>`, `<button class="btn" onclick="closeDrawer()">닫기</button>`);
  const st = await api("GET", `/api/nodes/${name}/apps`).catch(() => ({}));
  $("#as").outerHTML = `<table><tbody>${c.apps.map(a => {
      const cs = st[a.name], on = cs && cs.length && cs.every(x => x.state === "running");
      return `<tr><td><b>${esc(a.name)}</b><div class="muted">${esc(a.summary)}</div>
        ${cs ? `<div style="margin-top:3px">${cs.map(x => pill(x.state === "running" ? "ok" : "bad", x.service)).join(" ")}</div>` : ""}</td>
        <td class="r" style="white-space:nowrap">${on && a.url ? `<a href="${esc(a.url.replace("{ip}", ip))}" target="_blank" rel="noopener">열기</a> ` : ""}
        ${cs ? `<button class="btn sm danger" onclick="appAct('${esc(name)}','${esc(a.name)}','DELETE')">내리기</button>`
             : `<button class="btn sm" onclick="appAct('${esc(name)}','${esc(a.name)}','POST')">켜기</button>`}</td></tr>`;
    }).join("")}</tbody></table>`;
}
async function appAct(name, app, method) {
  try { const j = await api(method, `/api/nodes/${name}/apps/${app}`); showJob(j.id); } catch (x) { alert(x.message); }
}
async function nodePower(name, s) { try { await api("POST", `/api/nodes/${name}/${s}`); setTimeout(route, 800); } catch (x) { alert(x.message); } }
async function nodeRm(name) {
  if (!confirm(`${name} 을(를) 끄고 디스크까지 삭제합니다.`)) return;
  try { const j = await api("DELETE", `/api/nodes/${name}`); showJob(j.id, () => route()); } catch (x) { alert(x.message); }
}

// ---- 카탈로그 · 작업
const ROLE_ICON = {base: ["box", "g-sea"], controller: ["waypoints", "g-nx"], docker: ["container", "g-vio"], "snmp-poller": ["radio-tower", "g-amb"],
                   syslog: ["scroll-text", "g-eos"], traffic: ["activity", "g-mix"]};
const APP_ICON = {gnmic: ["activity", "g-sea"], monitoring: ["chart-line", "g-nx"], netbox: ["database", "g-vio"], oxidized: ["archive", "g-amb"],
                  "uptime-kuma": ["heart-pulse", "g-eos"]};
const roleBadge = (name, sm) => { const [i, g] = ROLE_ICON[name] || ["box", "g-sea"]; return `<div class="badge ${g}${sm ? " sm" : ""}">${ic(i)}</div>`; };
async function catalogPage(quiet) {
  if (quiet) return;
  crumb([["인프라", "#/nodes"], ["카탈로그"]]);
  if (!catalogCache) $("#main").innerHTML = page("카탈로그", "불러오는 중");
  let c;
  try { c = await catalog(); } catch (e) { return fail($("#main"), e, "카탈로그"); }
  $("#main").innerHTML = page("카탈로그", `역할 ${c.roles.length} · 앱 ${c.apps.length}${tip("<b>역할</b> 노드 첫 부팅 설정 묶음입니다. roles 폴더에 있습니다.<br><b>앱</b> 노드 위에 올리는 compose 묶음입니다. apps 폴더에 있습니다.<br>카드에 마우스를 올리면 자세한 설명이 보입니다.")}`) + `
    <div class="sec"><h2>역할 <span class="muted">${c.roles.length}</span></h2></div>
    <div class="tiles">${c.roles.map(r => `<div class="tile" data-tip tabindex="0"><span class="tip-b">${esc(r.detail || r.summary)}${(r.suggest || []).length ? `<br><br><b>추천 앱</b> ${r.suggest.map(esc).join(" · ")}` : ""}</span><div class="hd">${roleBadge(r.name)}<div><h3>${esc(r.name)}</h3>
        <div class="sub2">${r.size.cpu} vCPU · ${r.size.mem / 1024} GB · ${r.size.disk} GB</div></div></div>
      <p>${esc(r.summary)}</p>
      <div class="foot2"><button class="btn sm" onclick="newNode('${esc(r.name)}')">${ic("plus")}이 역할로 노드 만들기</button></div></div>`).join("")}</div>
    <div class="sec"><h2>앱 <span class="muted">${c.apps.length}</span></h2></div>
    <div class="tiles">${c.apps.map(a => { const [i, g] = APP_ICON[a.name] || ["package", "g-sea"];
      return `<div class="tile" data-tip tabindex="0"><span class="tip-b">${esc(a.detail || a.summary)}${(a.images || []).length ? `<br><br>${(a.images || []).map(x => `<span class="mono">${esc(x)}</span>`).join("<br>")}` : ""}</span><div class="hd"><div class="badge ${g}">${ic(i)}</div><div><h3>${esc(a.name)}</h3>
        <div class="sub2">${(a.ports || []).length ? "포트 " + (a.ports || []).join(", ") : "포트 없음"}</div></div></div>
      <p>${esc(a.summary)}</p></div>`; }).join("")}</div>`;
}

async function jobsPage(quiet) {
  crumb([["운영", "#/jobs"], ["작업"]]);
  const js = await api("GET", "/api/jobs").catch(() => []);
  $("#main").innerHTML = page("작업", `실행한 작업 ${js.length}건${tip("컨트롤러가 다시 시작되면 이 목록은 비워집니다. 패브릭 변경은 패브릭의 변경 이력에 남습니다.")}`) +
    `<div class="card">${jobTable(js)}</div>`;
}

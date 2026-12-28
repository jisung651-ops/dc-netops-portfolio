// labkit 포털 — 멀티 사이트 (템플릿 하나를 여러 패브릭에)
"use strict";
// 멀티 사이트 오케스트레이터: 같은 테넌트(템플릿)를 여러 패브릭에 같은 값으로
const OST = {synced: ["ok", "배포됨"], diff: ["warn", "다름"], missing: ["info", "배포 필요"], remove: ["warn", "지울 예정"], gone: ["bad", "패브릭 없음"]};
async function orchPage(quiet) {
  const m = $("#main");
  crumb([["패브릭", "#/fabrics"], ["멀티 사이트"]]);
  if (quiet === true) return;
  m.innerHTML = page("멀티 사이트", "불러오는 중");
  try {
    const [r, ms, cat] = await Promise.all([api("GET", "/api/orch"), api("GET", "/api/orch/multisite").catch(() => null),
                                            api("GET", "/api/orch/catalog").catch(() => [])]);
    if (!stillOn("orch")) return;
    S.orch = r; S.ms = ms; S.ocat = cat;
    const acts = `<button class="btn" onclick="orchImport()" ${r.fabrics.length ? "" : "disabled"}>${ic("download")}패브릭에서 가져오기</button><button class="btn primary" onclick="orchForm()" ${r.fabrics.length ? "" : "disabled"}>${ic("plus")}템플릿 만들기</button>`;
    m.innerHTML = page("멀티 사이트", `템플릿 ${r.templates.length} · 패브릭 ${r.fabrics.length}${tip("템플릿 하나가 테넌트 하나입니다. 배포하면 사이트마다 그 테넌트를 넣은 변경 요청을 만들고 차례로 적용합니다. 각 패브릭의 이력에는 오케스트레이터로 남습니다.<br>사이트를 빼고 배포하면 그 패브릭에서 지웁니다.<br>패브릭 사이를 BGW 로 잇는 것은 아래 사이트 연결(데모)에서 합니다.")}${r.busy ? " · " + pill("info", "작업 진행 중") : ""}`, acts) +
      (ms ? msCard(ms, r.busy) : "") +
      orchCatalog(cat, r) +
      (r.templates.length ? `<h3 class="sect">템플릿 <span class="muted">${r.templates.length}</span></h3>` + r.templates.map(t => orchCard(t, r.busy)).join("")
        : `<div class="card">${emptyCta("layers", "템플릿이 없습니다", "위 카탈로그에서 모양을 고르거나, 이미 있는 패브릭의 테넌트를 가져와 시작합니다.", r.fabrics.length ? `<button class="btn" onclick="orchImport()">${ic("download")}패브릭에서 가져오기</button>` : "")}</div>`);
  } catch (e) { fail(m, e, "멀티 사이트"); }
}
// ---- 사이트 연결 (데모): BGW · EVPN Multi-Site
const MS_LV = {bad: "x", warn: "triangle-alert", info: "circle-help", ok: "circle-check"};
function msTopo(ms) {
  const sites = ms.sites.filter(s => s.bgws.length);
  if (!sites.length) return "";
  const W = 220, gap = 40, w = sites.length * W + (sites.length - 1) * gap, H = 150;
  const box = (s, i) => {
    const x = i * (W + gap), bw = 64, n = s.bgws.length, bx0 = x + (W - (n * bw + (n - 1) * 12)) / 2;
    return `<rect x="${x}" y="58" width="${W}" height="84" rx="12" class="ms-site ${s.connected ? "on" : ""}"/>
      <text x="${x + 14}" y="128" class="ms-lbl">${esc(s.fabric)}</text><text x="${x + W - 14}" y="128" text-anchor="end" class="ms-sub">사이트 ${s.site_id} · 리프 ${s.leaves}</text>` +
      s.bgws.map((b, k) => {
        const bx = bx0 + k * (bw + 12);
        return `<line x1="${bx + bw / 2}" y1="22" x2="${bx + bw / 2}" y2="70" class="ms-dci ${s.connected ? "on" : ""}"/>
        <rect x="${bx}" y="70" width="${bw}" height="30" rx="8" class="ms-bgw"/><text x="${bx + bw / 2}" y="89" text-anchor="middle" class="ms-bt">${esc(b.name)}</text>`;
      }).join("");
  };
  return `<div class="ms-topo"><svg viewBox="-10 0 ${w + 20} ${H}" style="max-width:${w + 20}px">
    <line x1="0" y1="22" x2="${w}" y2="22" class="ms-bus"/><text x="${w / 2}" y="14" text-anchor="middle" class="ms-sub">DCI ${esc(ms.settings.dci.subnet)} · MTU ${ms.settings.dci.mtu}</text>
    ${sites.map(box).join("")}</svg></div>`;
}
function msCard(ms, busy) {
  const bad = ms.checks.filter(c => c.level === "bad").length, todo = (ms.todo || []).length, lv = ms.last_verify;
  const rows = ms.sites.map(s => `<tr><td><a href="#/fabrics/${esc(s.fabric)}/overview"><b>${esc(s.fabric)}</b></a></td><td>${s.site_id ?? "-"}</td>
    <td class="mono">${s.bgws.length ? s.bgws.map(b => `${esc(b.name)} <span class="faint">AS${b.asn}</span> ${esc(b.dci_ip)}`).join("<br>") : `<span class="faint">BGW 없음</span>`}</td>
    <td class="mono">${s.bgws[0] ? esc(s.bgws[0].vip) : "-"}</td>
    <td>${!s.bgws.length ? pill("bad plain", "BGW 없음") : s.connected ? pill("ok plain", "이어짐") : pill("info plain", "연결 전")}</td></tr>`).join("");
  const li = c => `<li class="ms-ck ${c.level}">${ic(MS_LV[c.level])}<b>${esc(c.what)}</b><span>${esc(c.detail)}</span></li>`;
  const hot = ms.checks.filter(c => c.level === "bad" || c.level === "warn"), calm = ms.checks.filter(c => !hot.includes(c));
  // 막힌 것 · 주의는 늘 보이고, 정보는 접어 둔다
  const checks = (hot.length ? `<ul class="ms-cks">${hot.map(li).join("")}</ul>` : `<div class="ms-ck ok" style="padding:6px 18px">${ic("circle-check")}<b>점검 통과</b><span>사이트 번호 · ASN · 루프백 · RT · 호스트 주소가 겹치지 않음</span></div>`) +
    (calm.length ? `<details class="ms-more"><summary>${ic("chevron-right")} 참고 ${calm.length}개</summary><ul class="ms-cks">${calm.map(li).join("")}</ul></details>` : "");
  const ver = lv ? `<div class="ms-ver"><b>마지막 확인</b> <span class="faint">${esc(lv.time)}</span> ${lv.ok ? pill("ok", "통과") : pill("bad", "실패")}
      ${Object.entries(lv.sites).map(([s, x]) => Object.entries(x).filter(([k]) => k !== "error").map(([b, v]) => `<span class="mono">${esc(s)}/${esc(b)} DCI ${esc(v.dci)}</span>`).join(" ") + (x.error ? ` <span class="bad">${esc(s)}: ${esc(x.error)}</span>` : "")).join(" · ")}
      ${(lv.pings || []).map(p => `<span class="mono">${esc(p.kind)} ${esc(p.from)} → ${esc(p.to)} ${p.ok ? "✓" : "✗"}</span>`).join(" · ")}</div>` : "";
  return `<div class="card"><header><h2>사이트 연결 ${pill("info", "데모")}${tip("BGW 가 있는 패브릭들을 DCI 로 잇습니다 (EVPN Multi-Site). 사이트마다 BGW 설정을 넣은 변경 요청을 만들고, 승인하면 적용합니다.<br>모든 사이트에 같은 이름으로 있는 테넌트는 같은 VLAN 이면 사이트를 넘어 L2 로, 다른 VLAN 이면 L3 로 오갑니다.<br>BGW 는 패브릭을 만들 때 넣습니다. 사이트 번호를 정하면 AS · 루프백 · 호스트 주소가 사이트끼리 겹치지 않게 정해집니다.<br>실제 장비로 두 사이트를 끝까지 이어 보기 전이라 데모로 둡니다. 설정 줄은 NX-OSv 10.2.4 에서 확인했습니다.")}
      <span class="muted">${ms.sites.length}개 사이트 · 늘인 테넌트 ${ms.stretched.length ? esc(ms.stretched.join(", ")) : "없음"}</span></h2>
    <span><button class="btn sm" onclick="msForm()">${ic("settings")}설정</button>
      <button class="btn sm" onclick="msDeploy(false)" ${busy || !todo ? "disabled" : ""}>요청만 만들기</button>
      <button class="btn sm primary" onclick="msDeploy(true)" ${busy || !todo || bad ? "disabled" : ""}>${ic("play")}연결</button>
      <button class="btn sm" onclick="msVerify()" ${busy || ms.sites.filter(s => s.connected).length < 2 ? "disabled" : ""}>${ic("activity")}확인</button></span></header>
    ${msTopo(ms)}
    <table><thead><tr><th>사이트</th><th>번호</th><th>BGW · DCI 주소</th><th>VIP</th><th>상태</th></tr></thead><tbody>${rows || `<tr><td colspan="5" class="empty">사이트 없음 · 설정에서 패브릭을 고르세요</td></tr>`}</tbody></table>
    ${checks}${todo ? `<div class="warnline">${ic("git-branch")}배포할 사이트 ${todo}곳: ${ms.todo.map(t => esc(t.fabric) + " " + esc(t.what)).join(" · ")}</div>` : ""}${ver}</div>`;
}
function msForm() {
  const ms = S.ms, cur = new Set(ms.settings.sites);
  drawer("사이트 연결 설정", "데모 · 이을 패브릭과 DCI 대역",
    `<div class="form"><label>이을 패브릭 ${tip("BGW 가 있는 패브릭만 이어집니다. 목록에서 빼면 그 패브릭의 사이트 연결을 지우는 요청이 생깁니다.")}</label>
      <div class="checks">${S.orch.fabrics.map(f => `<label><input type="checkbox" class="ms-f" value="${esc(f.name)}" ${cur.has(f.name) ? "checked" : ""}><span>${esc(f.name)}</span></label>`).join("")}</div>
      <label>DCI 대역</label><input id="ms-sub" value="${esc(ms.settings.dci.subnet)}" class="mono">
      <label>DCI MTU ${tip("PNET 노드 링크가 MTU 9000 이라 기본값도 9000 입니다. lab5 에서 1500 으로 두었다가 큰 패킷이 사이트를 넘지 못한 적이 있습니다.")}</label><input id="ms-mtu" value="${esc(ms.settings.dci.mtu)}" class="mono" style="width:120px">
      <div class="err" id="ms-err"></div></div>`,
    `<button class="btn" onclick="closeDrawer()">닫기</button><button class="btn primary" onclick="msSave()">저장</button>`);
}
async function msSave() {
  const sites = $$(".ms-f").filter(x => x.checked).map(x => x.value);
  try { await api("POST", "/api/orch/multisite", {sites, subnet: $("#ms-sub").value.trim(), mtu: +$("#ms-mtu").value}); closeDrawer(); orchPage(); }
  catch (x) { $("#ms-err").textContent = x.message; }
}
async function msDeploy(apply) {
  if (apply && !confirm("사이트마다 BGW 연결 변경 요청을 만들고 차례로 적용합니다 (데모). 진행할까요?")) return;
  try { const j = await api("POST", "/api/orch/multisite/deploy", {apply}); showJob(j.id, () => orchPage()); } catch (x) { alert(x.message); }
}
async function msVerify() {
  try { const j = await api("POST", "/api/orch/multisite/verify", {}); showJob(j.id, () => orchPage()); } catch (x) { alert(x.message); }
}
// ---- 템플릿 카탈로그: 모양 고르기 → 사이트 · 이름 → 비어 있는 값으로 채운 폼
function orchCatalog(cat, r) {
  if (!cat || !cat.length) return "";
  return `<h3 class="sect">카탈로그${tip("자주 쓰는 테넌트 모양입니다. 고른 사이트들에서 모두 비어 있는 VLAN · VNI · 게이트웨이로 채워 주고, 저장 전에 값을 고칠 수 있습니다.")}</h3>
    <div class="tiles">${cat.map(p => `<div class="tile" data-tip onclick="${r.fabrics.length ? `ocatPick('${esc(p.key)}')` : ""}" style="cursor:${r.fabrics.length ? "pointer" : "default"}">
      <div class="hd"><div class="badge g-nx">${ic(p.icon)}</div><div style="min-width:0"><h3>${esc(p.title)}</h3><div class="sub2 txt">${esc(p.summary)}</div></div></div>
      <div class="chips">${p.vlans.map(v => pill("plain", `${esc(v.role)} /${v.prefix}`)).join("")}</div>
      <span class="tip-b">${esc(p.detail)}</span></div>`).join("")}</div>`;
}
function ocatPick(key) {
  const p = S.ocat.find(x => x.key === key), r = S.orch;
  drawer(`카탈로그 · ${p.title}`, p.summary,
    `<div class="form"><p class="muted" style="margin-top:0">${esc(p.detail)}</p>
      <label>테넌트 이름</label><input id="oc-name" value="${esc(p.name)}" class="mono">
      <label>배포할 사이트${tip("고른 사이트들 모두에서 비어 있는 값으로 채웁니다.")}</label>
      <div class="checks">${r.fabrics.map(f => `<label><input type="checkbox" class="oc-site" value="${esc(f.name)}" checked><span>${esc(f.name)} <span class="faint">${esc(f.tenants.join(", ") || "테넌트 없음")}</span></span></label>`).join("")}</div>
      <div class="err" id="oc-err"></div></div>`,
    `<button class="btn" onclick="closeDrawer()">닫기</button><button class="btn primary" onclick="ocatGo('${esc(key)}')">값 채우기</button>`);
}
async function ocatGo(key) {
  const sites = $$(".oc-site").filter(x => x.checked).map(x => x.value);
  try { const s = await api("POST", "/api/orch/catalog/suggest", {preset: key, sites, name: $("#oc-name").value.trim()}); orchForm(null, s); }
  catch (x) { $("#oc-err").textContent = x.message; }
}
function orchCard(t, busy) {
  const n = esc(t.name);
  const rows = t.rows.map(x => `<tr><td><a href="#/fabrics/${esc(x.fabric)}/tenants"><b>${esc(x.fabric)}</b></a></td><td>${pill(...(OST[x.state] || ["", x.state]))}</td><td class="mono">${esc(x.detail)}</td>
    <td>${x.compliant == null ? `<span class="faint">-</span>` : x.compliant ? pill("ok plain", "준수") : pill("bad plain", "차이 있음")} <span class="faint">${esc((x.checked || "").slice(5))}</span></td></tr>`).join("");
  return `<div class="card"><header><h2>${n} <span class="muted mono">L3 VNI ${t.tenant.l3vni} · VLAN ${t.tenant.vlans.map(v => `${v.id}/${v.vni}`).join(", ")}</span></h2>
    <span>${t.pending ? pill("warn", `배포할 사이트 ${t.pending}`) : pill("ok", "모두 같음")} <button class="btn sm" onclick="orchForm('${n}')">편집</button>
    <button class="btn sm" onclick="orchDeploy('${n}', false)" ${busy || !t.pending ? "disabled" : ""}>요청만 만들기</button>
    <button class="btn sm primary" onclick="orchDeploy('${n}', true)" ${busy || !t.pending ? "disabled" : ""}>${ic("play")}배포</button>
    ${t.sites.length ? "" : `<button class="btn sm danger" onclick="orchDel('${n}')">삭제</button>`}</span></header>
    <table><thead><tr><th>사이트</th><th>상태</th><th>내용</th><th>마지막 준수 점검</th></tr></thead><tbody>${rows || `<tr><td colspan="4" class="empty">사이트 없음</td></tr>`}</tbody></table>
    <div class="hint" style="padding:0 18px 12px">게이트웨이 ${t.tenant.vlans.map(v => `${v.id} ${esc(v.gateway)}`).join(" · ")} · 마지막 수정 ${esc(t.updated)}</div></div>`;
}
function orchVlanRow(v) {
  return `<tr data-name="${esc(v.name || "")}"><td><input class="v-id" value="${esc(v.id)}" style="width:70px"></td><td><input class="v-vni" value="${esc(v.vni)}" style="width:90px"></td><td><input class="v-gw" value="${esc(v.gateway)}" placeholder="192.168.50.1/24"></td></tr>`;
}
function orchAddVlan() { $("#o-vl tbody").insertAdjacentHTML("beforeend", orchVlanRow({id: "", vni: "", gateway: ""})); }
function orchForm(name, pre) {
  const r = S.orch, t = name ? r.templates.find(x => x.name === name) : null;
  const ten = t ? t.tenant : pre ? pre.tenant : {name: "", l3vni: "", l3vlan: "", vlans: [{id: "", vni: "", gateway: ""}]};
  const on = s => t ? t.sites.includes(s) : pre ? pre.sites.includes(s) : false;
  drawer(t ? `템플릿 ${t.name}` : "템플릿 만들기", pre ? "카탈로그에서 채운 값 · 고쳐도 됩니다" : "테넌트 하나 + 배포할 사이트",
    `<div class="form"><label>테넌트 이름</label><input id="o-name" value="${esc(ten.name)}" ${t ? "readonly" : ""}>
      <div style="display:flex;gap:10px"><div><label>L3 VNI</label><input id="o-l3vni" value="${esc(ten.l3vni)}"></div><div><label>L3 VLAN · NX-OS</label><input id="o-l3vlan" value="${esc(ten.l3vlan)}"></div></div>
      <label>VLAN</label><table id="o-vl"><thead><tr><th>VLAN</th><th>VNI</th><th>게이트웨이</th></tr></thead><tbody>${ten.vlans.map(orchVlanRow).join("")}</tbody></table>
      <button class="btn sm" onclick="orchAddVlan()">${ic("plus")}VLAN 추가</button>
      <label style="margin-top:14px">사이트</label>${r.fabrics.map(f => `<div><label style="display:inline-flex;gap:8px;align-items:center;font-weight:normal"><input type="checkbox" class="o-site" value="${esc(f.name)}" ${on(f.name) ? "checked" : ""} style="width:auto"> ${esc(f.name)} <span class="faint">${esc(f.tenants.join(", "))}</span></label></div>`).join("")}
      <div class="err" id="o-err"></div></div>`,
    `<button class="btn" onclick="closeDrawer()">닫기</button><button class="btn primary" onclick="orchSave()">저장</button>`);
}
async function orchSave() {
  const vlans = [...$$("#o-vl tbody tr")].map(tr => ({id: tr.querySelector(".v-id").value.trim(), vni: tr.querySelector(".v-vni").value.trim(), gateway: tr.querySelector(".v-gw").value.trim(),
    ...(tr.dataset.name ? {name: tr.dataset.name} : {})})).filter(v => v.id);
  const b = {tenant: {name: $("#o-name").value.trim(), l3vni: $("#o-l3vni").value.trim(), l3vlan: $("#o-l3vlan").value.trim(), vlans},
             sites: [...$$(".o-site")].filter(x => x.checked).map(x => x.value)};
  try { await api("POST", "/api/orch/templates", b); closeDrawer(); orchPage(); } catch (x) { $("#o-err").textContent = x.message; }
}
function orchImport() {
  const r = S.orch;
  drawer("패브릭에서 가져오기", "패브릭의 테넌트 하나를 템플릿으로 (그 패브릭이 첫 사이트)",
    `<div class="form"><label>테넌트</label><select id="o-imp">${r.fabrics.flatMap(f => f.tenants.map(t => `<option value="${esc(f.name)}|${esc(t)}">${esc(f.name)} · ${esc(t)}</option>`)).join("")}</select><div class="err" id="o-err"></div></div>`,
    `<button class="btn" onclick="closeDrawer()">닫기</button><button class="btn primary" onclick="orchImportGo()">가져오기</button>`);
}
async function orchImportGo() {
  const [fabric, tenant] = $("#o-imp").value.split("|");
  try { await api("POST", "/api/orch/import", {fabric, tenant}); closeDrawer(); orchPage(); } catch (x) { $("#o-err").textContent = x.message; }
}
async function orchDeploy(name, apply) {
  if (apply && !confirm(`템플릿 ${name} 을(를) 다른 사이트마다 변경 요청으로 만들고 차례로 적용합니다. 진행할까요?`)) return;
  try { const j = await api("POST", `/api/orch/templates/${name}/deploy`, {apply}); showJob(j.id, () => orchPage()); } catch (x) { alert(x.message); }
}
async function orchDel(name) {
  if (!confirm(`템플릿 ${name} 을(를) 지웁니다 (패브릭은 그대로).`)) return;
  try { await api("POST", `/api/orch/templates/${name}/delete`, {}); orchPage(); } catch (x) { alert(x.message); }
}

/* IAN workspace UI. Presentation only: every action is an /api call to the same
   application services the MCP tools and the CLI use. Routing is hash based so
   back/forward work and a task can be reopened from a link:
     #/            composer for a new task      #/t/<id>   one task
     #/obs         observability                 */
"use strict";

const TOKEN = document.querySelector('meta[name="ian-token"]').content;
const S = { providers: [], workspaces: [], ws: null, tasks: [], task: null, poll: null,
  archived: false, filter: "", obsHours: 24, obsFilter: { provider: "", status: "" } };
const $ = (sel, el = document) => el.querySelector(sel);
const view = $("#view");

const PRESETS = [
  ["Analista crítico", "Busca fallos, riesgos y supuestos débiles."],
  ["Implementador", "Propón pasos concretos y ejecutables."],
  ["Investigador", "Aporta evidencia, datos y fuentes verificables."],
  ["Abogado del diablo", "Defiende con rigor la alternativa contraria."],
  ["Simplificador", "La solución más simple que realmente funcione."],
];
const TOOLS = [["web_search", "Web"], ["image_generation", "Imagen"], ["deep_research", "Investigación"]];
const STATUS = { done: "completada", running: "en curso", failed: "falló", partial: "parcial",
  pending: "pendiente", interrupted: "interrumpida", draft: "borrador", started: "sin cerrar",
  cached: "caché" };
const HEALTH = { ok: "operativo", degraded: "degradado", down: "caído", unknown: "sin datos" };
const VERDICTS = [["preferred", "★", "Preferida"], ["useful", "✓", "Útil"], ["wrong", "✗", "Incorrecta"]];
const st = s => STATUS[s] || s;
const IS_MAC = /Mac/.test(navigator.platform);
const MOD = IS_MAC ? "⌘" : "Ctrl";

// ---------- helpers ----------
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function h(html) { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; }
function toast(msg, kind = "") {
  const t = $("#toast"); t.textContent = msg; t.className = `toast show ${kind}`;
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 4200);
}
async function api(path, opts = {}) {
  const r = await fetch(path, {
    method: opts.method || "GET",
    headers: { "x-ian-token": TOKEN, ...(opts.body ? { "content-type": "application/json" } : {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = data.error || {};
    throw new Error([e.message || e.code || r.status, e.hint].filter(Boolean).join(" — "));
  }
  return data;
}
function ago(ts) {
  if (!ts) return "";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "ahora";
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 86400) return `${Math.round(s / 3600)} h`;
  return new Date(ts * 1000).toLocaleDateString();
}
function dur(sec) {
  if (sec == null || isNaN(sec)) return "–";
  if (sec < 60) return `${sec < 10 ? sec.toFixed(1) : Math.round(sec)} s`;
  const m = Math.floor(sec / 60), s = Math.round(sec % 60);
  return `${m} min ${String(s).padStart(2, "0")} s`;
}
const pct = v => v == null ? "–" : `${Math.round(v * 100)} %`;
function providerName(id) { return (S.providers.find(p => p.id === id) || {}).name || id; }
function healthOf(id) { return ((S.providers.find(p => p.id === id) || {}).health) || { health: "unknown" }; }
function words(text) { return (String(text || "").match(/\S+/g) || []).length; }

// Minimal, safe markdown: escape first, then a few block/inline rules.
function md(src) {
  const blocks = [];
  let text = esc(src || "").replace(/```([\s\S]*?)```/g, (_, code) => {
    blocks.push(`<pre><code>${code.replace(/^\w*\n/, "")}</code></pre>`);
    return `\u0000${blocks.length - 1}\u0000`;
  });
  const inline = s => s
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  const out = [];
  let list = null;
  for (const line of text.split("\n")) {
    const m = line.match(/^(#{1,4})\s+(.*)$/), li = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (li) {
      const tag = /^\s*\d/.test(line) ? "ol" : "ul";
      if (!list || list.tag !== tag) { if (list) out.push(`</${list.tag}>`); list = { tag }; out.push(`<${tag}>`); }
      out.push(`<li>${inline(li[1])}</li>`); continue;
    }
    if (list) { out.push(`</${list.tag}>`); list = null; }
    if (m) out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`);
    else if (/^\u0000\d+\u0000$/.test(line.trim())) out.push(line.trim());
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  if (list) out.push(`</${list.tag}>`);
  return out.join("").replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[+i]);
}

// What the person can do about an error — by typed code, never by provider wording.
function errorHelp(err, provider) {
  const code = (err || {}).code || "";
  const login = `ian login ${provider || ""}`.trim();
  const map = {
    not_logged_in: { title: "Sin sesión", act: "Inicia sesión una vez en una terminal:", cmd: login },
    needs_user: { title: "La sesión necesita tu intervención", act: "Vuelve a iniciar sesión:", cmd: login },
    session_stale: { title: "Sesión caducada", act: "IAN intentó renovarla. Si persiste:", cmd: login },
    needs_mint: { title: "Sesión caducada", act: "Si persiste, vuelve a iniciar sesión:", cmd: login },
    challenge: { title: "El sitio pide una verificación humana", act: "Abre el servicio en tu navegador, completa la verificación y reintenta." },
    quota_exhausted: { title: "Cuota agotada", act: "Reintenta más tarde o asigna esta línea a otra IA." },
    protocol_drift: { title: "El servicio cambió su formato", act: "IAN necesita una actualización para este proveedor. Prueba con otra IA." },
    upstream_error: { title: "Error del servicio", act: "Suele ser transitorio: reintenta." },
    timeout: { title: "Tiempo agotado", act: "Reintenta; si se repite, revisa Observabilidad." },
    interrupted: { title: "Interrumpida", act: "El proceso que la ejecutaba terminó. Reintenta." },
    capability_unsupported: { title: "Opción no disponible", act: "Quita la herramienta o el modelo no soportado y reintenta." },
  };
  return map[code] || { title: "Error", act: "Reintenta o prueba con otra IA." };
}
function errorBox(err, provider, retryAttr = "") {
  const help = errorHelp(err, provider);
  return `<div class="error-box">
    <div class="error-title">${esc(help.title)} <span class="mono-chip">${esc(err.code || "error")}</span></div>
    <div class="error-msg">${esc(err.message || "")}</div>
    <div class="error-act">${esc(help.act)}${help.cmd ? ` <code class="copy" data-copy="${esc(help.cmd)}" title="Copiar">${esc(help.cmd)}</code>` : ""}</div>
    ${err.hint && !help.cmd ? `<div class="error-hint">${esc(err.hint)}</div>` : ""}
    ${retryAttr ? `<div style="margin-top:8px"><button class="btn small" ${retryAttr}>↻ Reintentar</button></div>` : ""}
  </div>`;
}

// ---------- data ----------
async function loadState() {
  const data = await api("/api/state");
  S.providers = data.providers; S.workspaces = data.workspaces;
  if (!S.ws || !S.workspaces.some(w => w.id === S.ws)) S.ws = (S.workspaces[0] || {}).id || null;
  renderProviders();
  await loadTasks();
}
async function loadTasks() {
  S.tasks = S.ws ? (await api(`/api/workspaces/${S.ws}/tasks${S.archived ? "?archived=1" : ""}`)).tasks : [];
  renderSidebar();
}

// ---------- sidebar ----------
function healthDot(hh) { return `<span class="dot h-${esc(hh.health)}"></span>`; }
function renderProviders() {
  $("#providers").innerHTML = S.providers.map(p => {
    const hh = p.health || { health: "unknown" };
    const tip = !p.logged_in ? `sin sesión: ian login ${p.id}`
      : hh.paused_for_s ? `IAN no envía durante ~${Math.ceil(hh.paused_for_s / 60)} min: el servicio limitó la cuenta`
      : `${HEALTH[hh.health]} · ${hh.turns || 0} turnos en 24 h${hh.p50_s ? ` · p50 ${dur(hh.p50_s)}` : ""}`;
    return `<a class="prov ${p.logged_in ? "" : "off"}" href="#/obs" title="${esc(tip)}">
      ${p.logged_in ? healthDot(hh) : `<span class="dot pending"></span>`}
      <span class="grow">${esc(p.name)}</span>
      <span class="meta">${!p.logged_in ? "sin sesión" : hh.paused_for_s ? "en pausa"
        : hh.health === "down" ? "caído" : hh.p50_s ? dur(hh.p50_s) : "–"}</span></a>`;
  }).join("");
  const worst = S.providers.filter(p => p.logged_in).map(p => (p.health || {}).health);
  $("#nav-health").innerHTML = worst.includes("down") ? `<span class="dot h-down"></span>`
    : worst.includes("degraded") ? `<span class="dot h-degraded"></span>` : "";
}
function renderSidebar() {
  $("#ws-list").innerHTML = S.workspaces.length ? S.workspaces.map(w =>
    `<button class="side-item ${w.id === S.ws ? "selected" : ""}" data-ws="${w.id}">
       <span class="label">${esc(w.name)}</span></button>`).join("")
    : `<div class="empty small">Sin workspaces</div>`;
  const f = S.filter.toLowerCase();
  const list = S.tasks.filter(t => !f || t.title.toLowerCase().includes(f));
  $("#task-list").innerHTML = list.length ? list.map(t =>
    `<a class="side-item ${S.task && S.task.id === t.id ? "selected" : ""}" href="#/t/${t.id}">
       <span class="dot ${t.status}" title="${esc(st(t.status))}"></span><span class="label">${esc(t.title)}</span>
       <span class="meta">${ago(t.updated_at)}</span></a>`).join("")
    : `<div class="empty small">${!S.ws ? "" : f ? "Sin coincidencias" : S.archived ? "Nada archivado" : "Aún no hay tareas"}</div>`;
  $("#toggle-archived").textContent = S.archived ? "← Volver a activas" : "Ver archivadas";
  document.querySelectorAll("[data-nav]").forEach(a => a.classList.toggle("active",
    a.dataset.nav === (location.hash.startsWith("#/obs") ? "obs"
      : location.hash.startsWith("#/review") ? "review" : "tasks")));
}
document.addEventListener("click", e => {
  const ws = e.target.closest("[data-ws]");
  if (ws) { S.ws = ws.dataset.ws; S.task = null; loadTasks().then(() => go("#/")); }
  if (!e.target.closest(".menu")) document.querySelectorAll(".menu-pop").forEach(p => { p.hidden = true; });
  const cp = e.target.closest("[data-copy]");
  if (cp) navigator.clipboard.writeText(cp.dataset.copy).then(() => toast("Copiado"));
});
$("#new-ws").onclick = () => newWorkspace();
$("#cmdk").onclick = () => openPalette();
// Mobile: the sidebar becomes a drawer behind ☰ (it used to be hidden with no way back).
function setNav(open) {
  document.body.classList.toggle("nav-open", open);
  $("#nav-toggle").setAttribute("aria-expanded", String(open));
}
$("#nav-toggle").onclick = () => setNav(!document.body.classList.contains("nav-open"));
$("#nav-scrim").onclick = () => setNav(false);
$("#cmdk-m").onclick = () => openPalette();
window.addEventListener("hashchange", () => setNav(false));
document.addEventListener("click", e => { if (e.target.closest(".sidebar [data-ws], .sidebar a")) setNav(false); });
if (IS_MAC) $("#cmdk kbd").textContent = "⌘K";
$("#new-task").onclick = () => S.ws ? go("#/") : newWorkspace();
$("#task-filter").oninput = e => { S.filter = e.target.value; renderSidebar(); };
$("#toggle-archived").onclick = () => { S.archived = !S.archived; loadTasks(); };

function modal(inner, onReady) {
  const scrim = h(`<div class="modal-scrim"><div class="card modal"><div class="card-inner stack">${inner}</div></div></div>`);
  document.body.appendChild(scrim);
  const close = () => scrim.remove();
  scrim.addEventListener("click", e => { if (e.target === scrim) close(); });
  scrim.addEventListener("keydown", e => { if (e.key === "Escape") close(); });
  onReady(scrim, close);
  return scrim;
}
function newWorkspace() {
  modal(`<span class="mono-label">Nuevo workspace</span>
      <input class="input" id="ws-name" placeholder="Nombre (p. ej. Tesis, Proyecto X)" />
      <textarea class="textarea" id="ws-desc" style="min-height:70px" placeholder="Descripción (opcional)"></textarea>
      <div class="row" style="justify-content:flex-end">
        <button class="btn ghost" data-close>Cancelar</button>
        <button class="btn primary" id="ws-ok">Crear</button></div>`, (scrim, close) => {
    $("#ws-name", scrim).focus();
    $("[data-close]", scrim).onclick = close;
    const ok = async () => {
      try {
        const ws = await api("/api/workspaces", { method: "POST", body: { name: $("#ws-name", scrim).value, description: $("#ws-desc", scrim).value } });
        close(); S.ws = ws.id; await loadState(); go("#/");
      } catch (err) { toast(err.message, "bad"); }
    };
    $("#ws-ok", scrim).onclick = ok;
    $("#ws-name", scrim).onkeydown = e => { if (e.key === "Enter") ok(); };
  });
}
function confirmBox(title, text, okLabel, onOk) {
  modal(`<span class="mono-label">${esc(title)}</span><p class="body-copy" style="margin:0">${esc(text)}</p>
    <div class="row" style="justify-content:flex-end"><button class="btn ghost" data-close>Cancelar</button>
    <button class="btn danger" data-ok>${esc(okLabel)}</button></div>`, (scrim, close) => {
    $("[data-close]", scrim).onclick = close;
    const ok = $("[data-ok]", scrim); ok.focus();
    ok.onclick = async () => { close(); await onOk(); };
  });
}

// ---------- routing ----------
function go(hash) { if (location.hash === hash) route(); else location.hash = hash; }
function route() {
  stopPoll();
  const hsh = location.hash || "#/";
  const m = hsh.match(/^#\/t\/([\w-]+)/);
  if (m) openTask(m[1]);
  else if (hsh.startsWith("#/obs")) { S.task = null; renderSidebar(); showObservability(); }
  else if (hsh.startsWith("#/review")) { S.task = null; renderSidebar(); showReview(); }
  else { S.task = null; renderSidebar(); showComposer(); }
}
window.addEventListener("hashchange", route);

// ---------- composer ----------
const draft = { assignments: [], context: new Map() };

function showComposer() {
  if (!S.ws) { view.innerHTML = welcome(); $("#start").onclick = newWorkspace; return; }
  const logged = S.providers.filter(p => p.logged_in);
  if (!draft.assignments.length) draft.assignments = logged.filter(p => healthOf(p.id).health !== "down")
    .slice(0, 3).map((p, i) => ({ provider: p.id, approach: PRESETS[i % PRESETS.length][0], model: "", tools: [] }));
  const ws = S.workspaces.find(w => w.id === S.ws);
  view.innerHTML = `
    <div class="page-head"><div><span class="mono-label">${esc(ws ? ws.name : "")} · Nueva tarea</span>
      <h1>Coordina varias IA sobre una tarea</h1></div></div>
    ${logged.length ? "" : `<div class="notice">Ninguna IA tiene sesión. Ejecuta <code class="copy" data-copy="ian login gemini">ian login gemini</code> (o chatgpt, claude) en una terminal y recarga.</div>`}
    <div class="stack">
      <div class="card"><div class="card-inner stack">
        <span class="mono-label">Tarea</span>
        <input class="input" id="t-title" placeholder="Título breve" />
        <textarea class="textarea" id="t-brief" placeholder="Describe la tarea de forma neutral: contexto, objetivo y criterios. Evita sugerir la respuesta que esperas."></textarea>
      </div></div>
      <div class="card"><div class="card-inner stack">
        <div class="row"><span class="mono-label grow">Enfoques · una IA por fila</span>
          <button class="btn small" id="add-asg">+ Añadir</button></div>
        <div class="stack" id="asg-rows"></div>
        <datalist id="approach-presets">${PRESETS.map(([n, d]) => `<option value="${esc(n)}">${esc(d)}</option>`).join("")}</datalist>
      </div></div>
      <div class="card"><div class="card-inner stack">
        <span class="mono-label">Contexto de conversaciones anteriores (opcional)</span>
        <div class="row"><input class="input grow" id="ctx-q" placeholder="Busca en tus chats de todas las IA…" />
          <button class="btn" id="ctx-go">Buscar</button></div>
        <div class="row" id="ctx-chips"></div>
        <div class="ctx-results" id="ctx-results"></div>
      </div></div>
      <div class="row" style="justify-content:flex-end">
        <span class="subtle grow" id="estimate"></span>
        <button class="btn primary" id="t-run">Ejecutar <kbd class="on-dark">${MOD}+↵</kbd></button>
      </div>
    </div>`;
  renderAssignments(); renderCtxChips();
  $("#add-asg").onclick = () => {
    const p = logged[draft.assignments.length % Math.max(1, logged.length)];
    draft.assignments.push({ provider: p ? p.id : "", approach: PRESETS[draft.assignments.length % PRESETS.length][0], model: "", tools: [] });
    renderAssignments();
  };
  $("#ctx-go").onclick = searchContext;
  $("#ctx-q").onkeydown = e => { if (e.key === "Enter") searchContext(); };
  $("#t-run").onclick = runDraft;
  $("#t-brief").focus();
}
// First run: what to do, in order, with the real state of each step.
function welcome() {
  const real = S.providers.filter(p => p.id !== "fake");
  const logged = real.filter(p => p.logged_in);
  const step = (done, title, body) => `<div class="onb-step ${done ? "done" : ""}">
    <span class="onb-mark">${done ? "✓" : ""}</span><div class="grow"><strong>${title}</strong><div class="subtle">${body}</div></div></div>`;
  return `<div class="page-head"><div><span class="mono-label">Primeros pasos</span><h1>Pon a trabajar a varias IA juntas</h1></div></div>
    <div class="card"><div class="card-inner stack">
      <p class="body-copy" style="margin:0">IAN usa tus cuentas web de ChatGPT, Gemini y Claude.ai, sin claves de API. Cada tarea se envía a varias IA con enfoques distintos;
      comparas resultados, marcas la mejor y continúas el trabajo — aquí o desde tu agente CLI.</p>
      ${step(logged.length > 0, "1 · Inicia sesión en al menos una IA",
        logged.length ? `Con sesión: ${logged.map(p => esc(p.name)).join(", ")}.`
          : `En una terminal: <code class="copy" data-copy="ian login gemini">ian login gemini</code> (o <code>chatgpt</code>, <code>claude</code>). Se abre una ventana una sola vez.`)}
      ${step(false, "2 · Crea un workspace", "Agrupa las tareas de un proyecto. <button class=\"btn primary small\" id=\"start\" style=\"margin-left:8px\">Crear workspace</button>")}
      ${step(false, "3 · Conecta tu agente (opcional)", `Claude Code: <code class="copy" data-copy="ian install claude">ian install claude</code> · Codex: <code class="copy" data-copy="ian install codex">ian install codex</code>. El agente verá las mismas tareas.`)}
    </div></div>`;
}
function capsOf(pid) { return (S.providers.find(p => p.id === pid) || {}).capabilities || {}; }
const catalogs = {};
async function modelsOf(pid) {
  if (!catalogs[pid]) catalogs[pid] = api(`/api/catalog/${pid}`).then(c => c.models || []).catch(() => []);
  return catalogs[pid];
}
function providerOption(p, selected) {
  const hh = p.health || {};
  const tag = hh.paused_for_s ? " · en pausa" : hh.health === "down" ? " · caído" : hh.health === "degraded" ? " · degradado" : hh.p50_s ? ` · ~${dur(hh.p50_s)}` : "";
  return `<option value="${p.id}" ${selected ? "selected" : ""}>${esc(p.name)}${tag}</option>`;
}
function renderEstimate() {
  const el = $("#estimate"); if (!el) return;
  const p50s = draft.assignments.map(a => healthOf(a.provider).p50_s).filter(Boolean);
  const down = draft.assignments.filter(a => healthOf(a.provider).health === "down").map(a => providerName(a.provider));
  el.innerHTML = [
    `Cada IA trabaja en una conversación nueva e independiente.`,
    p50s.length ? `Tiempo típico ≈ ${dur(Math.max(...p50s))} <span class="subtle-2">(p50 de las últimas 24 h, en paralelo)</span>` : "",
    down.length ? `<span class="warn-text">${esc(down.join(", "))}: fallos recientes</span>` : "",
  ].filter(Boolean).join(" · ");
}
function renderAssignments() {
  const box = $("#asg-rows"); if (!box) return;
  const logged = S.providers.filter(p => p.logged_in);
  box.innerHTML = "";
  draft.assignments.forEach((a, i) => {
    const caps = capsOf(a.provider);
    const row = h(`<div class="asg-row">
      <span class="asg-n">${i + 1}</span>
      <select class="select" data-k="provider" aria-label="IA">${logged.map(p => providerOption(p, p.id === a.provider)).join("")}</select>
      <input class="input" data-k="approach" list="approach-presets" value="${esc(a.approach)}" placeholder="Enfoque o rol (elige o escribe)" aria-label="Enfoque" />
      <select class="select" data-k="model" aria-label="Modelo"><option value="">Modelo por defecto</option></select>
      <div class="row tight">${TOOLS.filter(([t]) => caps[t] && caps[t] !== "unsupported").map(([t, label]) =>
        `<button class="pill chip-btn ${a.tools.includes(t) ? "on" : ""}" data-tool="${t}" aria-pressed="${a.tools.includes(t)}">${label}</button>`).join("")}</div>
      <button class="icon-btn" data-rm title="Quitar" aria-label="Quitar">×</button></div>`);
    row.querySelector('[data-k="provider"]').onchange = e => { a.provider = e.target.value; a.model = ""; a.tools = []; renderAssignments(); };
    row.querySelector('[data-k="approach"]').oninput = e => { a.approach = e.target.value; };
    const sel = row.querySelector('[data-k="model"]');
    sel.onchange = e => { a.model = e.target.value; };
    modelsOf(a.provider).then(models => {
      sel.innerHTML = `<option value="">Modelo por defecto</option>` + models.map(m =>
        `<option value="${esc(m.id)}" ${m.id === a.model ? "selected" : ""}>${esc(m.label || m.id)}${m.label && m.label !== m.id ? " · " + esc(m.id) : ""}</option>`).join("");
    });
    row.querySelectorAll("[data-tool]").forEach(c => c.onclick = () => {
      const t = c.dataset.tool; a.tools = a.tools.includes(t) ? a.tools.filter(x => x !== t) : [...a.tools, t]; renderAssignments();
    });
    row.querySelector("[data-rm]").onclick = () => { draft.assignments.splice(i, 1); renderAssignments(); };
    box.appendChild(row);
  });
  const run = $("#t-run");
  if (run) { run.innerHTML = `Ejecutar con ${draft.assignments.length} IA <kbd class="on-dark">${MOD}+↵</kbd>`; run.disabled = !draft.assignments.length; }
  renderEstimate();
}
async function searchContext() {
  const q = $("#ctx-q").value.trim(); if (!q) return;
  const box = $("#ctx-results"); box.innerHTML = `<div class="skeleton"></div><div class="skeleton" style="width:70%"></div>`;
  try {
    const { results } = await api(`/api/context?q=${encodeURIComponent(q)}`);
    box.innerHTML = results.length ? "" : `<div class="empty">Nada relevante en tus conversaciones.</div>`;
    results.forEach(r => {
      const el = h(`<button class="ctx-item ${draft.context.has(r.conversation_id) ? "on" : ""}">
        <span class="dot ${r.origin === "ian" ? "done" : "pending"}" title="${r.origin === "ian" ? "creada por IAN" : "chat tuyo"}"></span>
        <div class="grow"><strong>${esc(r.title)}</strong> <span class="pill">${esc(providerName(r.provider))} · ${esc(r.updated)}</span>
        <small>${esc((r.snippets[0] || {}).text || "")}</small></div></button>`);
      el.onclick = () => {
        draft.context.has(r.conversation_id) ? draft.context.delete(r.conversation_id) : draft.context.set(r.conversation_id, r.title);
        el.classList.toggle("on"); renderCtxChips();
      };
      box.appendChild(el);
    });
  } catch (err) { box.innerHTML = ""; toast(err.message, "bad"); }
}
function renderCtxChips() {
  const box = $("#ctx-chips"); if (!box) return;
  box.innerHTML = [...draft.context].map(([id, t]) => `<span class="pill dark" title="${esc(id)}">${esc(t)}</span>`).join("");
}
async function runDraft() {
  const brief = $("#t-brief").value.trim();
  if (!brief) { $("#t-brief").focus(); return toast("Describe la tarea primero."); }
  if (!draft.assignments.length) return toast("Añade al menos una IA.");
  $("#t-run").disabled = true;
  try {
    const task = await api("/api/tasks", { method: "POST", body: {
      workspace_id: S.ws, title: $("#t-title").value, brief, run: true,
      context_from: [...draft.context.keys()],
      assignments: draft.assignments.map(a => ({ provider: a.provider, approach: a.approach, model: a.model || null, tools: a.tools })),
    }});
    draft.assignments = []; draft.context.clear();
    S.archived = false; await loadTasks(); go(`#/t/${task.id}`);
  } catch (err) { toast(err.message, "bad"); $("#t-run").disabled = false; }
}

// ---------- task view ----------
const prefs = { layout: (() => { try { return localStorage.getItem("ian.layout") || "grid"; } catch { return "grid"; } })() };
function stopPoll() { clearTimeout(S.poll); S.poll = null; }
async function openTask(id, { keepScroll = false } = {}) {
  stopPoll();
  const y = document.querySelector(".main").scrollTop;
  try { S.task = await api(`/api/tasks/${id}`); }
  catch (err) { view.innerHTML = `<div class="empty">No se encontró la tarea.<br><a href="#/">Volver</a></div>`; return toast(err.message, "bad"); }
  if (S.task.workspace_id !== S.ws) { S.ws = S.task.workspace_id; await loadTasks(); }
  if (S.task.archived !== S.archived) { S.archived = S.task.archived; await loadTasks(); }
  renderSidebar(); renderTask();
  if (keepScroll) document.querySelector(".main").scrollTop = y;
  const busy = S.task.status === "running" || (S.task.synthesis || {}).status === "running";
  if (busy) S.poll = setTimeout(() => openTask(id, { keepScroll: true }), 2500);
  else loadTasks();
}
function badge(k, v) {
  if (v === true) return `<span class="pill blue">${esc(k)} ✓</span>`;
  if (v === false) return `<span class="pill" title="pedido, no observado">${esc(k)} —</span>`;
  if (Array.isArray(v)) return `<span class="pill">${esc(k)}: ${esc(v.join(", "))}</span>`;
  return `<span class="pill">${esc(k)}: ${esc(v)}</span>`;
}
function timer(a) {
  if (a.status === "running" && a.started_at) return `<span class="timer live" data-since="${a.started_at}">${dur(Date.now() / 1000 - a.started_at)}</span>`;
  if (a.started_at && a.finished_at) return `<span class="timer">${dur(a.finished_at - a.started_at)}</span>`;
  return "";
}
function renderTask() {
  const t = S.task, done = t.assignments.filter(a => a.status === "done");
  const pending = t.assignments.filter(a => !["done", "running"].includes(a.status));
  const logged = S.providers.filter(p => p.logged_in);
  const running = t.assignments.filter(a => a.status === "running").length;
  const preferred = t.assignments.find(a => a.verdict === "preferred");
  view.innerHTML = `
    <div class="page-head"><div>
      <span class="mono-label">Tarea · ${esc(t.id)}${t.archived ? " · archivada" : ""}</span><h1 class="${t.title.length > 48 ? "long" : ""}">${esc(t.title)}</h1></div>
      <div class="row"><span class="pill ${t.status === "running" ? "blue" : ""}"><span class="dot ${t.status}"></span>${esc(st(t.status))}${running ? ` · ${running}/${t.assignments.length}` : ""}</span>
        <span class="pill" title="${new Date(t.created_at * 1000).toLocaleString()}">${t.assignments.length} IA · creada hace ${ago(t.created_at)}</span>
        <div class="menu"><button class="icon-btn" id="more" aria-haspopup="true" aria-label="Más acciones">⋯</button>
          <div class="menu-pop" id="more-pop" hidden>
            <button data-act="dup">Duplicar como borrador</button>
            <button data-act="archive">${t.archived ? "Restaurar" : "Archivar"}</button>
            <button data-act="delete" class="danger-text">Eliminar…</button></div></div></div></div>
    ${t.archived ? `<div class="notice row" style="justify-content:space-between">Esta tarea está archivada: no aparece en la lista de activas. <button class="btn small" id="unarchive">Restaurar</button></div>` : ""}
    <div class="stack">
      <div class="card"><div class="card-inner">
        <details><summary class="mono-label" style="cursor:pointer">Brief${t.context_from.length ? ` · ${t.context_from.length} contexto(s)` : ""}</summary>
          <div class="md" style="margin-top:10px">${md(t.brief)}</div>
          ${t.context_from.map(c => `<span class="pill">${esc(c)}</span>`).join(" ")}</details></div></div>
      <div class="toolbar">
        ${pending.length ? `<button class="btn" id="re-run">↻ Ejecutar pendientes (${pending.length})</button>` : ""}
        <button class="btn" id="review" ${done.length < 2 || t.status === "running" ? "disabled" : ""} title="Cada IA revisa críticamente el trabajo de las demás (anónimo por enfoque) y mejora el suyo">Revisión cruzada</button>
        <span class="row tight"><select class="select" id="syn-p" style="width:auto" aria-label="IA que sintetiza">${logged.map(p => providerOption(p, preferred && p.id === preferred.provider)).join("")}</select>
        <button class="btn primary" id="synth" ${!done.length || t.status === "running" ? "disabled" : ""}>Sintetizar</button></span>
        <span class="grow"></span>
        <div class="seg" role="group" aria-label="Disposición">
          <button class="${prefs.layout === "grid" ? "on" : ""}" data-layout="grid" title="Columnas para comparar">▥</button>
          <button class="${prefs.layout === "list" ? "on" : ""}" data-layout="list" title="Una debajo de otra">☰</button></div>
      </div>
      ${compareTable(t)}
      ${synthesisCard(t.synthesis)}
      <div class="results ${prefs.layout}">${t.assignments.map(resultCard).join("")}</div>
      ${done.length >= 2 && !preferred ? `<p class="subtle center">¿Cuál respuesta te sirvió más? Márcala con ★: IAN usa estas valoraciones para medir qué IA rinde mejor para ti.</p>` : ""}
      <div class="card"><div class="card-inner"><details><summary class="mono-label" style="cursor:pointer">Trazabilidad · ${t.trace.length} turnos</summary>
        <table class="trace" style="margin-top:10px"><thead><tr><th>Hora</th><th>IA</th><th>Propósito</th><th>Origen</th><th>Estado</th><th>Duración</th><th>Conversación</th><th>Prompt #</th></tr></thead>
        <tbody>${t.trace.map(r => `<tr><td>${new Date(r.started_at * 1000).toLocaleTimeString()}</td><td>${esc(providerName(r.provider))}</td>
          <td>${esc(r.purpose)}</td><td>${esc(r.origin)}</td><td><span class="dot ${r.status}"></span> ${esc(st(r.status))}${r.error_code ? " · " + esc(r.error_code) : ""}</td>
          <td>${r.finished_at ? dur(r.finished_at - r.started_at) : "–"}</td>
          <td>${esc((r.conversation_id || "").slice(0, 28))}</td><td>${esc(r.prompt_digest.slice(0, 8))}</td></tr>`).join("")}</tbody></table>
        <p class="subtle" style="font-size:12px">Cada fila es un turno enviado por IAN con su motivo. Dos filas con el mismo <em>prompt #</em> y propósito indicarían una duplicación.</p>
      </details></div></div>
    </div>`;
  bindTask();
}
function synthesisCard(s) {
  if (!s) return "";
  const body = s.status === "running" ? `<div class="skeleton"></div><div class="skeleton" style="width:80%"></div><div class="skeleton" style="width:60%"></div>`
    : s.status === "failed" ? errorBox(s.error || {}, s.provider) : `<div class="md">${md(s.text)}</div>`;
  const t = s.status === "running" && s.started_at ? `<span class="timer live" data-since="${s.started_at}"></span>`
    : s.started_at && s.finished_at ? `<span class="timer">${dur(s.finished_at - s.started_at)}</span>` : "";
  return `<div class="card synth"><div class="card-inner"><div class="result-head"><span class="dot ${s.status}"></span>
    <span class="approach">Síntesis</span><span class="pill">${esc(providerName(s.provider))}</span>${t}
    <span class="grow"></span>
    ${s.text ? `<button class="icon-btn" data-copy="${esc(s.text)}" title="Copiar" aria-label="Copiar">⧉</button>` : ""}
    ${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">abrir ↗</a>` : ""}</div>${body}</div></div>`;
}
// One row per assignment with what can be compared objectively; the reading is in the cards.
function compareTable(t) {
  const rows = t.assignments.filter(a => a.status === "done" || a.status === "failed");
  if (rows.length < 2) return "";
  const durs = rows.filter(a => a.status === "done" && a.started_at && a.finished_at).map(a => a.finished_at - a.started_at);
  const fastest = durs.length ? Math.min(...durs) : null;
  const toolsOf = a => Object.entries(a.applied || {}).filter(([k, v]) => v === true && k !== "model").map(([k]) => k);
  return `<div class="card"><div class="card-inner"><div class="table-wrap"><table class="trace data compare">
    <thead><tr><th>Enfoque</th><th>IA · modelo usado</th><th class="num">Duración</th><th class="num">Palabras</th><th>Herramientas</th><th>Estado</th><th>Valoración</th></tr></thead>
    <tbody>${rows.map(a => { const d = a.started_at && a.finished_at ? a.finished_at - a.started_at : null;
      const v = VERDICTS.find(([x]) => x === a.verdict);
      return `<tr data-jump="${a.id}" class="${a.verdict === "preferred" ? "pref" : ""}">
        <td><strong>${esc(a.approach)}</strong></td>
        <td>${esc(providerName(a.provider))} · <span class="subtle-2">${esc(a.applied && a.applied.model || a.model || "por defecto")}</span></td>
        <td class="num">${a.status === "done" && d != null ? dur(d) + (d === fastest ? ' <span class="tag">más rápida</span>' : "") : "–"}</td>
        <td class="num">${a.status === "done" ? words(a.result) : "–"}</td>
        <td>${toolsOf(a).map(x => `<span class="pill">${esc(x)}</span>`).join(" ") || "–"}</td>
        <td><span class="dot ${a.status}"></span> ${esc(st(a.status))}${a.error ? ` · <span class="bad-text">${esc(a.error.code || "")}</span>` : ""}</td>
        <td>${v ? `${v[1]} ${v[2]}` : `<span class="subtle-2">sin valorar</span>`}</td></tr>`; }).join("")}</tbody></table></div>
    <p class="subtle footnote">“Modelo usado” es el que el servicio informó, no el pedido. Haz clic en una fila para ir a su respuesta.</p></div></div>`;
}
function resultCard(a) {
  const badges = Object.entries(a.applied || {}).map(([k, v]) => badge(k, v)).join("");
  const arts = (a.artifacts || []).filter(x => x.path).map(x =>
    `<img alt="artefacto" src="/artifact?path=${encodeURIComponent(x.path)}&t=${encodeURIComponent(TOKEN)}" />`).join("");
  let body;
  if (a.status === "running") body = `<div class="skeleton"></div><div class="skeleton" style="width:85%"></div><div class="skeleton" style="width:65%"></div>`;
  else if (a.error) body = errorBox(a.error, a.provider, `data-rerun="${a.id}"`);
  else if (a.status === "pending") body = `<div class="empty small">Pendiente de ejecutar.</div>`;
  else body = `<div class="md">${md(a.result)}${arts}</div>`;
  const older = (a.history || []).slice(0, -1);
  const finished = a.status === "done";
  return `<div class="card result ${a.verdict ? "v-" + a.verdict : ""}" data-asg="${a.id}"><div class="card-inner">
    <div class="result-head"><span class="dot ${a.status}" title="${esc(st(a.status))}"></span><span class="approach">${esc(a.approach)}</span>
      <span class="pill">${esc(providerName(a.provider))}${a.model ? " · " + esc(a.model) : ""}</span>${timer(a)}
      <span class="grow"></span>
      ${finished ? `<button class="icon-btn" data-copy="${esc(a.result || "")}" title="Copiar respuesta" aria-label="Copiar">⧉</button>
        <button class="icon-btn" data-rerun="${a.id}" title="Regenerar en una conversación nueva" aria-label="Regenerar">↻</button>` : ""}
      ${finished && (a.history || []).length >= 2 ? `<button class="icon-btn" data-diff="${a.id}" title="Qué cambió respecto a la versión anterior (p. ej. tras la revisión cruzada)" aria-label="Ver cambios">±</button>` : ""}
      ${a.url ? `<a href="${esc(a.url)}" target="_blank" rel="noopener" title="Abrir la conversación en el servicio">abrir ↗</a>` : ""}</div>
    ${badges ? `<div class="badges">${badges}</div>` : ""}
    ${body}
    ${finished ? `<div class="result-foot"><span class="subtle-2">${words(a.result)} palabras${a.turns > 1 ? ` · ${a.turns} turnos` : ""}</span><span class="grow"></span>
      <div class="verdicts" role="group" aria-label="Valoración">${VERDICTS.map(([v, ico, label]) =>
        `<button class="vbtn ${a.verdict === v ? "on" : ""} ${v}" data-verdict="${v}" title="${label}" aria-pressed="${a.verdict === v}">${ico} <span>${label}</span></button>`).join("")}</div></div>` : ""}
    ${older.length ? `<div class="history">${older.map((x, i) => `<details><summary>Turno ${i + 1} · ${esc(x.kind)}${x.prompt ? " — " + esc(String(x.prompt).slice(0, 60)) : ""}${x.elapsed_s ? " · " + dur(x.elapsed_s) : ""}</summary><div class="md">${md(x.result)}</div></details>`).join("")}</div>` : ""}
    ${a.conversation_id && a.status !== "running" ? `<div class="continue"><input class="input grow" data-cont placeholder="Continuar esta línea de trabajo…  (Enter)" />
      <button class="btn" data-send>Enviar</button></div>` : ""}
  </div></div>`;
}
function bindTask() {
  const t = S.task;
  const act = async (fn, msg) => { try { await fn(); if (msg) toast(msg); openTask(t.id, { keepScroll: true }); } catch (err) { toast(err.message, "bad"); } };
  const rr = $("#re-run"); if (rr) rr.onclick = () => act(() => api(`/api/tasks/${t.id}/run`, { method: "POST" }), "Ejecutando…");
  $("#review").onclick = () => act(() => api(`/api/tasks/${t.id}/review`, { method: "POST" }), "Revisión cruzada en curso");
  $("#synth").onclick = () => act(() => api(`/api/tasks/${t.id}/synthesize`, { method: "POST", body: { provider: $("#syn-p").value } }), "Sintetizando…");
  document.querySelectorAll("[data-layout]").forEach(b => b.onclick = () => {
    prefs.layout = b.dataset.layout; try { localStorage.setItem("ian.layout", prefs.layout); } catch { /* optional */ }
    renderTask();
  });
  const ua = $("#unarchive");
  if (ua) ua.onclick = () => act(() => api(`/api/tasks/${t.id}/archive`, { method: "POST", body: { archived: false } }), "Tarea restaurada");
  const pop = $("#more-pop");
  $("#more").onclick = () => { pop.hidden = !pop.hidden; };
  pop.querySelector('[data-act="dup"]').onclick = () => {
    draft.assignments = t.assignments.map(a => ({ provider: a.provider, approach: a.approach, model: a.model || "", tools: [...a.tools] }));
    go("#/"); setTimeout(() => { $("#t-title").value = t.title + " (v2)"; $("#t-brief").value = t.brief; }, 0);
  };
  pop.querySelector('[data-act="archive"]').onclick = () => act(
    () => api(`/api/tasks/${t.id}/archive`, { method: "POST", body: { archived: !t.archived } }),
    t.archived ? "Tarea restaurada" : "Tarea archivada");
  pop.querySelector('[data-act="delete"]').onclick = () => confirmBox("Eliminar tarea",
    "Se borran la tarea y sus resultados de IAN. Las conversaciones siguen en cada servicio y el registro de turnos se conserva.",
    "Eliminar", async () => {
      try { await api(`/api/tasks/${t.id}`, { method: "DELETE" }); toast("Tarea eliminada"); await loadTasks(); go("#/"); }
      catch (err) { toast(err.message, "bad"); }
    });
  document.querySelectorAll("[data-diff]").forEach(b => b.onclick = () => {
    const a = t.assignments.find(x => x.id === b.dataset.diff), h = a.history || [];
    showDiff(h[h.length - 2], h[h.length - 1], a);
  });
  document.querySelectorAll("[data-jump]").forEach(r => r.onclick = () => {
    const card = document.querySelector(`[data-asg="${r.dataset.jump}"]`);
    if (card) { card.scrollIntoView({ behavior: "smooth", block: "start" }); card.classList.add("flash"); setTimeout(() => card.classList.remove("flash"), 1200); }
  });
  document.querySelectorAll("[data-rerun]").forEach(b => b.onclick = () =>
    act(() => api(`/api/tasks/${t.id}/assignments/${b.dataset.rerun}/rerun`, { method: "POST" }), "Ejecutando de nuevo…"));
  document.querySelectorAll("[data-asg]").forEach(card => {
    const id = card.dataset.asg, a = t.assignments.find(x => x.id === id);
    card.querySelectorAll("[data-verdict]").forEach(b => b.onclick = () => {
      const v = b.dataset.verdict === a.verdict ? null : b.dataset.verdict;
      act(() => api(`/api/tasks/${t.id}/assignments/${id}/verdict`, { method: "POST", body: { verdict: v } }));
    });
    const send = card.querySelector("[data-send]"); if (!send) return;
    const input = card.querySelector("[data-cont]");
    const goSend = () => { const prompt = input.value.trim(); if (!prompt) return;
      act(() => api(`/api/tasks/${t.id}/assignments/${id}/continue`, { method: "POST", body: { prompt } })); };
    send.onclick = goSend; input.onkeydown = e => { if (e.key === "Enter") goSend(); };
  });
}

function showShortcuts() {
  const rows = [["Ctrl/⌘ K", "Buscar o ejecutar cualquier acción o tarea"], ["N", "Nueva tarea"], ["/", "Filtrar tareas"],
    ["O", "Observabilidad (en Valorar: abrir la tarea)"], ["Ctrl/⌘ Enter", "Ejecutar la tarea del formulario"],
    ["Enter", "Enviar continuación"], ["1 · 2 · 3", "Valorar: Preferida · Útil · Incorrecta"], ["S", "Valorar: saltar"],
    ["← →", "Valorar: anterior / siguiente"], ["Esc", "Cerrar diálogos"], ["?", "Esta ayuda"]];
  modal(`<span class="mono-label">Atajos de teclado</span><table class="trace data">${rows.map(([k, v]) =>
    `<tr><td style="width:130px"><kbd>${k}</kbd></td><td>${v}</td></tr>`).join("")}</table>
    <div class="row" style="justify-content:flex-end"><button class="btn" data-close>Cerrar</button></div>`,
    (scrim, close) => { $("[data-close]", scrim).onclick = close; $("[data-close]", scrim).focus(); });
}

// ---------- version diff ----------
// Word-level LCS diff. Only offered between versions of the SAME answer (before/after a
// cross-review, a regeneration or a follow-up): across different AIs a diff is noise.
function wordDiff(a, b) {
  const x = String(a || "").split(/(\s+)/), y = String(b || "").split(/(\s+)/);
  if (x.length * y.length > 6e6) return null;  // too long to diff in the page
  const n = x.length, m = y.length, L = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = []; let i = 0, j = 0;
  while (i < n && j < m) {
    if (x[i] === y[j]) { out.push(["=", x[i]]); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) out.push(["-", x[i++]]);
    else out.push(["+", y[j++]]);
  }
  while (i < n) out.push(["-", x[i++]]);
  while (j < m) out.push(["+", y[j++]]);
  return out;
}
function showDiff(prev, cur, a) {
  const d = wordDiff(prev.result, cur.result);
  const added = d ? d.filter(([k, w]) => k === "+" && w.trim()).length : 0;
  const removed = d ? d.filter(([k, w]) => k === "-" && w.trim()).length : 0;
  const body = !d ? `<p class="subtle">Las versiones son demasiado largas para compararlas aquí.</p>`
    : `<div class="diff">${d.map(([k, w]) => k === "=" ? esc(w) : `<span class="d${k === "+" ? "ins" : "del"}">${esc(w)}</span>`).join("")}</div>`;
  modal(`<div class="row"><span class="mono-label grow">${esc(a.approach)} · ${esc(prev.kind)} → ${esc(cur.kind)}</span>
      <span class="pill" style="color:var(--ok-text)">+${added}</span><span class="pill bad">−${removed}</span></div>
    ${body}<div class="row" style="justify-content:flex-end"><button class="btn" data-close>Cerrar</button></div>`,
    (scrim, close) => { scrim.querySelector(".modal").classList.add("wide", "xl"); $("[data-close]", scrim).onclick = close; $("[data-close]", scrim).focus(); });
}

// ---------- review queue (LangSmith-style annotation queue) ----------
// Human verdicts are IAN's quality signal; rating task by task kept it sparse. Here unrated
// results come one at a time: 1 Preferida · 2 Útil · 3 Incorrecta · S saltar · O abrir tarea.
const RQ = { items: [], i: 0 };
async function refreshReviewCount() {
  try { const r = await api("/api/review"); RQ.items = r.items;
    $("#nav-review").textContent = r.total ? String(r.total) : ""; } catch { /* optional */ }
}
async function showReview() {
  await refreshReviewCount(); RQ.i = Math.min(RQ.i, Math.max(0, RQ.items.length - 1));
  renderReview();
}
function renderReview() {
  const it = RQ.items[RQ.i];
  if (!it) {
    view.innerHTML = `<div class="page-head"><div><span class="mono-label">Valorar</span><h1>Todo valorado</h1></div></div>
      <div class="card"><div class="card-inner"><p class="body-copy" style="margin:0">No quedan respuestas sin valorar en tareas activas.
      Tus valoraciones aparecen en Observabilidad → Valoración humana.</p></div></div>`;
    return;
  }
  view.innerHTML = `<div class="page-head"><div><span class="mono-label">Valorar · ${RQ.i + 1} de ${RQ.items.length}</span>
      <h1 class="${it.task.length > 48 ? "long" : ""}">${esc(it.task)}</h1></div>
      <div class="row"><a class="btn small" href="#/t/${esc(it.task_id)}">Abrir tarea <kbd>O</kbd></a></div></div>
    <div class="card result"><div class="card-inner">
      <div class="result-head"><span class="approach">${esc(it.approach || "")}</span>
        <span class="pill">${esc(providerName(it.provider))}${it.model ? " · " + esc(it.model) : ""}</span>
        <span class="timer">${ago(it.finished_at)}</span></div>
      <div class="md">${md(it.result)}</div>
      <div class="result-foot"><span class="subtle-2">${words(it.result)} palabras · ¿Te sirvió? · <kbd>←</kbd><kbd>→</kbd> navegar · <kbd>?</kbd> atajos</span><span class="grow"></span>
        <div class="verdicts">${VERDICTS.map(([v, ico, label], n) =>
          `<button class="vbtn ${v}" data-rq="${v}">${ico} ${label} <kbd>${n + 1}</kbd></button>`).join("")}
          <button class="vbtn" data-rq="skip">Saltar <kbd>S</kbd></button></div></div>
    </div></div>
    <p class="subtle footnote">“Preferida” es la mejor respuesta de su tarea (solo una por tarea). Solo cuentan tus valoraciones, no las de agentes.</p>`;
  view.querySelectorAll("[data-rq]").forEach(b => b.onclick = () => rate(b.dataset.rq));
}
async function rate(v) {
  const it = RQ.items[RQ.i]; if (!it) return;
  if (v !== "skip") {
    try { await api(`/api/tasks/${it.task_id}/assignments/${it.assignment_id}/verdict`, { method: "POST", body: { verdict: v } });
      RQ.items.splice(RQ.i, 1); }
    catch (err) { return toast(err.message, "bad"); }
  } else RQ.i = (RQ.i + 1) % Math.max(1, RQ.items.length);
  $("#nav-review").textContent = RQ.items.length ? String(RQ.items.length) : "";
  if (RQ.i >= RQ.items.length) RQ.i = 0;
  renderReview();
}

// ---------- observability ----------
async function showObservability() {
  view.innerHTML = `<div class="page-head"><div><span class="mono-label">Observabilidad</span><h1>Rendimiento medido</h1></div></div>
    <div class="stack"><div class="skeleton" style="height:70px"></div><div class="skeleton" style="height:180px"></div></div>`;
  let r;
  try { r = await api(`/api/metrics?hours=${S.obsHours}`); }
  catch (err) { view.innerHTML = `<div class="empty">No se pudieron leer las métricas.</div>`; return toast(err.message, "bad"); }
  if (!location.hash.startsWith("#/obs")) return;
  const t = r.totals, win = S.obsHours;
  const winLabel = { 24: "24 h", 168: "7 días", 720: "30 días" }[win];
  const kpi = (label, value, sub = "") => `<div class="kpi"><span class="mono-label">${label}</span><div class="kpi-v">${value}</div><div class="subtle-2">${sub}</div></div>`;
  const rec = r.recent.filter(x => (!S.obsFilter.provider || x.provider === S.obsFilter.provider) &&
    (!S.obsFilter.status || x.status === S.obsFilter.status));
  const judg = Object.entries(r.judgements || {});
  view.innerHTML = `
    <div class="page-head"><div><span class="mono-label">Observabilidad · últimas ${winLabel}</span><h1>Rendimiento medido</h1></div>
      <div class="row"><div class="seg" role="group" aria-label="Ventana">${[[24, "24 h"], [168, "7 d"], [720, "30 d"]].map(([hh, l]) =>
        `<button class="${hh === win ? "on" : ""}" data-win="${hh}">${l}</button>`).join("")}</div>
        <button class="btn small" id="obs-refresh">↻ Actualizar</button></div></div>
    ${t.turns ? "" : `<div class="notice">No hay turnos registrados en esta ventana. Las cifras aparecen cuando IAN envía preguntas (UI, CLI o MCP).</div>`}
    <div class="stack">
      <div class="kpis">
        ${kpi("Turnos enviados", t.sent, `${t.failed} con error`)}
        ${kpi("Tasa de éxito", pct(t.success_rate), "enviados que terminaron bien")}
        ${kpi("Desde caché", t.cached, "preguntas repetidas sin coste")}
        ${kpi("IA con datos", r.providers.length, `${r.providers.filter(p => p.health === "ok").length} operativas`)}
      </div>
      <div class="card"><div class="card-inner">
        <div class="row" style="margin-bottom:8px"><span class="mono-label grow">Por proveedor y modelo</span></div>
        <div class="table-wrap"><table class="trace data">
          <thead><tr><th>IA / modelo</th><th>Salud</th><th class="num">Turnos</th><th class="num">Éxito</th><th class="num">p50</th><th class="num">p95</th><th class="num">Media</th><th>Errores</th><th>Herramientas</th><th>Último OK</th></tr></thead>
          <tbody>${r.providers.map(p => `
            <tr class="prow"><td><strong>${esc(providerName(p.provider))}</strong></td>
              <td><span class="health h-${p.health}">${healthDot({ health: p.health })} ${HEALTH[p.health]}</span>${p.consecutive_failures ? ` <span class="subtle-2">${p.consecutive_failures} seguidos</span>` : ""}
                ${p.cooldown_until ? `<div class="pause-note" title="Tras un límite de cuota IAN no envía a este servicio durante 10 min para no alargar la restricción.">⏸ en pausa hasta ${new Date(p.cooldown_until * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>` : ""}</td>
              <td class="num">${p.done + p.failed}${p.cached ? ` <span class="subtle-2">+${p.cached}c</span>` : ""}</td>
              <td class="num">${pct(p.success_rate)}</td><td class="num">${dur(p.latency.p50)}</td>
              <td class="num">${p.latency.p95 == null ? `<span class="subtle-2" title="se necesitan ≥ 5 muestras">n<5</span>` : dur(p.latency.p95)}</td>
              <td class="num">${dur(p.latency.mean)}</td>
              <td>${Object.entries(p.errors).map(([k, v]) => `<span class="pill bad">${esc(k)} ×${v}</span>`).join(" ") || "–"}</td>
              <td>${Object.entries(p.tools).map(([k, v]) => `<span class="pill">${esc(k)} ×${v}</span>`).join(" ") || "–"}</td>
              <td>${p.last_ok_at ? ago(p.last_ok_at) : "–"}</td></tr>
            ${Object.entries(p.models).filter(([m]) => Object.keys(p.models).length > 1 || m !== "(default)").map(([m, ls]) => `<tr class="mrow"><td>↳ ${esc(m)}</td><td></td><td class="num">${ls.n}</td><td></td>
              <td class="num">${dur(ls.p50)}</td><td class="num">${ls.p95 == null ? "–" : dur(ls.p95)}</td><td class="num">${dur(ls.mean)}</td><td colspan="3"></td></tr>`).join("")}`).join("")
            || `<tr><td colspan="10" class="empty small">Sin datos.</td></tr>`}</tbody></table></div>
        <p class="subtle footnote">Latencia = desde el envío hasta la respuesta completa, solo turnos enviados (la caché se cuenta aparte). p95 se muestra con ≥ 5 muestras. Salud: <em>caído</em> = 3 fallos seguidos; <em>degradado</em> = el último falló o éxito &lt; 80 %.</p>
      </div></div>
      <div class="card"><div class="card-inner">
        <span class="mono-label">Valoración humana de resultados · 30 días</span>
        ${judg.length ? `<div class="table-wrap"><table class="trace data" style="margin-top:8px"><thead><tr><th>IA</th><th class="num">★ Preferida</th><th class="num">✓ Útil</th><th class="num">✗ Incorrecta</th><th class="num">Sin valorar</th><th class="num">% preferida</th></tr></thead>
          <tbody>${judg.map(([pid, c]) => { const rated = (c.preferred || 0) + (c.useful || 0) + (c.wrong || 0);
            return `<tr><td><strong>${esc(providerName(pid))}</strong></td><td class="num">${c.preferred || 0}</td><td class="num">${c.useful || 0}</td><td class="num">${c.wrong || 0}</td><td class="num">${c.unrated || 0}</td>
            <td class="num">${rated ? pct((c.preferred || 0) / rated) : "–"}</td></tr>`; }).join("")}</tbody></table></div>
          <p class="subtle footnote">Solo cuenta lo que marcaste en las tareas. Con pocas valoraciones, no saques conclusiones.</p>`
          : `<p class="subtle">Aún no hay valoraciones. Marca ★ la mejor respuesta de una tarea para empezar a medir calidad, no solo velocidad.</p>`}
      </div></div>
      <div class="card"><div class="card-inner">
        <div class="row" style="margin-bottom:8px"><span class="mono-label grow">Turnos recientes</span>
          <select class="select small" id="f-prov" aria-label="Filtrar IA"><option value="">Todas las IA</option>${r.providers.map(p => `<option value="${p.provider}" ${S.obsFilter.provider === p.provider ? "selected" : ""}>${esc(providerName(p.provider))}</option>`).join("")}</select>
          <select class="select small" id="f-status" aria-label="Filtrar estado"><option value="">Todos</option>${["done", "failed", "cached", "started"].map(s => `<option value="${s}" ${S.obsFilter.status === s ? "selected" : ""}>${st(s)}</option>`).join("")}</select></div>
        <div class="table-wrap"><table class="trace data sortable" id="recent"><thead><tr><th data-sort="t">Hora</th><th data-sort="s">IA</th><th data-sort="s">Modelo</th><th data-sort="s">Propósito</th><th data-sort="s">Origen</th><th data-sort="s">Estado</th><th class="num" data-sort="n">Duración</th><th>Vía</th><th>Tarea</th></tr></thead>
          <tbody>${rec.map(x => `<tr data-t="${x.started_at}" data-n="${x.elapsed_s ?? -1}"><td title="${new Date(x.started_at * 1000).toLocaleString()}">${new Date(x.started_at * 1000).toLocaleTimeString()}</td>
            <td>${esc(providerName(x.provider))}</td><td>${esc(x.model || "–")}</td><td>${esc(x.purpose)}</td><td>${esc(x.origin)}</td>
            <td><span class="dot ${x.status}"></span> ${esc(st(x.status))}${x.error_code ? ` · <span class="bad-text" title="${esc(x.error_message || "")}">${esc(x.error_code)}</span>${x.error_message ? `<div class="subtle-2 err-line">${esc(x.error_message)}</div>` : ""}` : ""}</td>
            <td class="num">${x.elapsed_s == null ? "–" : dur(x.elapsed_s)}</td><td>${esc(x.rung || "–")}${x.tools ? " · " + esc(x.tools) : ""}</td>
            <td>${x.task_id ? `<a href="#/t/${esc(x.task_id)}">abrir</a>` : "–"}</td></tr>`).join("")
            || `<tr><td colspan="9" class="empty small">Sin turnos con este filtro.</td></tr>`}</tbody></table></div>
      </div></div>
    </div>`;
  document.querySelectorAll("[data-win]").forEach(b => b.onclick = () => { S.obsHours = +b.dataset.win; showObservability(); });
  makeSortable($("#recent"));
  $("#obs-refresh").onclick = async () => { await loadState(); showObservability(); };
  $("#f-prov").onchange = e => { S.obsFilter.provider = e.target.value; showObservability(); };
  $("#f-status").onchange = e => { S.obsFilter.status = e.target.value; showObservability(); };
}

function makeSortable(table) {
  if (!table) return;
  table.querySelectorAll("th[data-sort]").forEach((th, col) => {
    const idx = [...th.parentNode.children].indexOf(th);
    th.onclick = () => {
      const asc = th.dataset.dir !== "asc";
      table.querySelectorAll("th").forEach(x => { delete x.dataset.dir; });
      th.dataset.dir = asc ? "asc" : "desc";
      const body = table.tBodies[0], rows = [...body.rows].filter(r => r.cells.length > 1);
      const key = r => th.dataset.sort === "n" ? +r.dataset.n : th.dataset.sort === "t" ? +r.dataset.t
        : r.cells[idx].textContent.trim().toLowerCase();
      rows.sort((a, b) => (key(a) > key(b) ? 1 : key(a) < key(b) ? -1 : 0) * (asc ? 1 : -1));
      rows.forEach(r => body.appendChild(r));
    };
    void col;
  });
}

// ---------- command menu (Ctrl/⌘+K): every action and task by name ----------
function commands() {
  const items = [
    { label: "Nueva tarea", hint: "N", run: () => S.ws ? go("#/") : newWorkspace() },
    { label: "Observabilidad", hint: "O", run: () => go("#/obs") },
    { label: "Valorar respuestas pendientes", run: () => go("#/review") },
    { label: "Nuevo workspace", run: newWorkspace },
    { label: S.archived ? "Ver tareas activas" : "Ver tareas archivadas", run: () => { S.archived = !S.archived; loadTasks(); } },
    ...S.workspaces.filter(w => w.id !== S.ws).map(w => ({ label: `Cambiar a workspace: ${w.name}`, run: () => { S.ws = w.id; S.task = null; loadTasks().then(() => go("#/")); } })),
    ...S.tasks.map(t => ({ label: t.title, kind: "tarea", status: t.status, run: () => go(`#/t/${t.id}`) })),
  ];
  if (S.task) {
    const t = S.task;
    items.unshift(
      { label: "Revisión cruzada de esta tarea", run: () => $("#review") && !$("#review").disabled && $("#review").click() },
      { label: "Sintetizar esta tarea", run: () => $("#synth") && !$("#synth").disabled && $("#synth").click() },
      { label: t.archived ? "Restaurar esta tarea" : "Archivar esta tarea", run: () => api(`/api/tasks/${t.id}/archive`, { method: "POST", body: { archived: !t.archived } }).then(() => openTask(t.id)) });
  }
  return items;
}
function openPalette() {
  if (document.querySelector(".modal-scrim")) return;
  const all = commands();
  let sel = 0, shown = all;
  modal(`<input class="input palette-q" id="pq" placeholder="Escribe una acción o el nombre de una tarea…" aria-label="Buscar comando" />
    <div class="palette" id="pl" role="listbox"></div>
    <div class="subtle-2">↑↓ navegar · Enter ejecutar · Esc cerrar</div>`, (scrim, close) => {
    scrim.querySelector(".modal").classList.add("wide");
    const q = $("#pq", scrim), list = $("#pl", scrim);
    const render = () => {
      const f = q.value.trim().toLowerCase();
      shown = all.filter(i => !f || i.label.toLowerCase().includes(f)).slice(0, 12);
      sel = Math.min(sel, Math.max(0, shown.length - 1));
      list.innerHTML = shown.map((i, n) => `<div class="pal-item ${n === sel ? "on" : ""}" data-n="${n}" role="option">
        ${i.kind ? `<span class="dot ${i.status}"></span>` : `<span class="pal-ico">›</span>`}<span class="grow">${esc(i.label)}</span>
        ${i.kind ? `<span class="subtle-2">${i.kind}</span>` : i.hint ? `<kbd>${i.hint}</kbd>` : ""}</div>`).join("")
        || `<div class="empty small">Sin resultados</div>`;
      list.querySelectorAll("[data-n]").forEach(el => el.onclick = () => { close(); shown[+el.dataset.n].run(); });
    };
    q.oninput = () => { sel = 0; render(); };
    q.onkeydown = e => {
      if (e.key === "ArrowDown") { sel = Math.min(sel + 1, shown.length - 1); render(); e.preventDefault(); }
      else if (e.key === "ArrowUp") { sel = Math.max(sel - 1, 0); render(); e.preventDefault(); }
      else if (e.key === "Enter" && shown[sel]) { close(); shown[sel].run(); }
    };
    render(); q.focus();
  });
}

// ---------- live timers & shortcuts ----------
setInterval(() => {
  document.querySelectorAll(".timer.live[data-since]").forEach(el => {
    el.textContent = dur(Date.now() / 1000 - parseFloat(el.dataset.since));
  });
}, 1000);
document.addEventListener("keydown", e => {
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && $("#t-run")) { e.preventDefault(); runDraft(); return; }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); return; }
  if (typing || e.ctrlKey || e.metaKey || e.altKey || document.querySelector(".modal-scrim")) return;
  if (location.hash.startsWith("#/review") && RQ.items.length) {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault(); const n = RQ.items.length;
      RQ.i = (RQ.i + (e.key === "ArrowRight" ? 1 : n - 1)) % n; renderReview(); return;
    }
    const map = { "1": "preferred", "2": "useful", "3": "wrong", s: "skip" };
    if (map[e.key]) { e.preventDefault(); rate(map[e.key]); return; }
    if (e.key === "o") { e.preventDefault(); go(`#/t/${RQ.items[RQ.i].task_id}`); return; }
  }
  if (e.key === "n") { e.preventDefault(); S.ws ? go("#/") : newWorkspace(); }
  else if (e.key === "/") { e.preventDefault(); $("#task-filter").focus(); }
  else if (e.key === "o") go("#/obs");
  else if (e.key === "?") { e.preventDefault(); showShortcuts(); }
});

// ---------- boot ----------
loadState().then(route).then(refreshReviewCount).catch(err => toast(err.message, "bad"));
setInterval(() => { if (!document.hidden) api("/api/state").then(d => { S.providers = d.providers; renderProviders(); }).catch(() => {}); }, 60000);

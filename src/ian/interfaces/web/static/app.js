/* IAN workspace UI. Presentation only: every action is an /api call to the same
   application services the MCP tools and the CLI use. */
"use strict";

const TOKEN = document.querySelector('meta[name="ian-token"]').content;
const S = { providers: [], workspaces: [], ws: null, tasks: [], task: null, poll: null };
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
  pending: "pendiente", interrupted: "interrumpida", draft: "borrador" };
const st = s => STATUS[s] || s;

// ---------- helpers ----------
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function h(html) { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; }
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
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
  if (s < 60) return `${Math.round(s)} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 86400) return `${Math.round(s / 3600)} h`;
  return new Date(ts * 1000).toLocaleDateString();
}
function providerName(id) { return (S.providers.find(p => p.id === id) || {}).name || id; }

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

// ---------- data ----------
async function loadState() {
  const st = await api("/api/state");
  S.providers = st.providers; S.workspaces = st.workspaces;
  if (!S.ws && S.workspaces.length) S.ws = S.workspaces[0].id;
  renderProviders();
  await loadTasks();
}
async function loadTasks() {
  S.tasks = S.ws ? (await api(`/api/workspaces/${S.ws}/tasks`)).tasks : [];
  renderSidebar();
}

// ---------- sidebar ----------
function renderProviders() {
  $("#providers").innerHTML = S.providers.map(p =>
    `<span class="pill ${p.logged_in ? "blue" : ""}" title="${p.logged_in ? "sesión activa" : "sin sesión: ian login " + esc(p.id)}">
       <span class="dot ${p.logged_in ? "done" : "pending"}"></span>${esc(p.name)}</span>`).join("");
}
function renderSidebar() {
  $("#ws-list").innerHTML = S.workspaces.length ? S.workspaces.map(w =>
    `<button class="side-item ${w.id === S.ws ? "selected" : ""}" data-ws="${w.id}">
       <span class="label">${esc(w.name)}</span></button>`).join("")
    : `<div class="empty">Sin workspaces</div>`;
  $("#task-list").innerHTML = S.tasks.length ? S.tasks.map(t =>
    `<button class="side-item ${S.task && S.task.id === t.id ? "selected" : ""}" data-task="${t.id}">
       <span class="dot ${t.status}"></span><span class="label">${esc(t.title)}</span>
       <span class="meta">${ago(t.updated_at)}</span></button>`).join("")
    : `<div class="empty">${S.ws ? "Aún no hay tareas" : ""}</div>`;
}
document.addEventListener("click", e => {
  const ws = e.target.closest("[data-ws]"), tk = e.target.closest("[data-task]");
  if (ws) { S.ws = ws.dataset.ws; S.task = null; loadTasks().then(showComposer); }
  if (tk) openTask(tk.dataset.task);
});
$("#new-ws").onclick = () => newWorkspace();
$("#new-task").onclick = () => S.ws ? showComposer() : newWorkspace();

function newWorkspace() {
  const scrim = h(`<div class="modal-scrim"><div class="card modal"><div class="card-inner stack">
      <span class="mono-label">Nuevo workspace</span>
      <input class="input" id="ws-name" placeholder="Nombre (p. ej. Tesis, Proyecto X)" />
      <textarea class="textarea" id="ws-desc" style="min-height:70px" placeholder="Descripción (opcional)"></textarea>
      <div class="row" style="justify-content:flex-end">
        <button class="btn ghost" id="ws-cancel">Cancelar</button>
        <button class="btn primary" id="ws-ok">Crear</button></div></div></div></div>`);
  document.body.appendChild(scrim);
  $("#ws-name", scrim).focus();
  $("#ws-cancel", scrim).onclick = () => scrim.remove();
  $("#ws-ok", scrim).onclick = async () => {
    try {
      const ws = await api("/api/workspaces", { method: "POST", body: { name: $("#ws-name", scrim).value, description: $("#ws-desc", scrim).value } });
      scrim.remove(); S.ws = ws.id; await loadState(); showComposer();
    } catch (err) { toast(err.message); }
  };
}

// ---------- composer ----------
const draft = { assignments: [], context: new Map() };

function showComposer() {
  stopPoll(); S.task = null; renderSidebar();
  if (!S.ws) { view.innerHTML = welcome(); $("#start").onclick = newWorkspace; return; }
  const logged = S.providers.filter(p => p.logged_in);
  if (!draft.assignments.length) draft.assignments = logged.slice(0, 3).map((p, i) =>
    ({ provider: p.id, approach: PRESETS[i % PRESETS.length][0], model: "", tools: [] }));
  const ws = S.workspaces.find(w => w.id === S.ws);
  view.innerHTML = `
    <div class="page-head"><div><span class="mono-label">${esc(ws ? ws.name : "")} · Nueva tarea</span>
      <h1>Coordina varias IA sobre una tarea</h1></div></div>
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
        <span class="subtle" style="margin-right:auto">Cada IA trabaja en una conversación nueva e independiente.</span>
        <button class="btn primary" id="t-run">Ejecutar con ${draft.assignments.length} IA</button>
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
}
function welcome() {
  return `<div class="page-head"><div><span class="mono-label">Bienvenido</span><h1>Workspaces de colaboración entre IA</h1></div></div>
    <div class="card"><div class="card-inner stack">
      <p class="body-copy">Crea un workspace para agrupar tareas. Cada tarea se envía a varias IA con enfoques distintos;
      puedes supervisarlas, comparar resultados, pedir una revisión cruzada o una síntesis, y continuar el trabajo más tarde —
      también desde agentes CLI vía MCP.</p>
      <div><button class="btn primary" id="start">Crear workspace</button></div></div></div>`;
}
function capsOf(pid) { return (S.providers.find(p => p.id === pid) || {}).capabilities || {}; }
const catalogs = {};
async function modelsOf(pid) {
  if (!catalogs[pid]) catalogs[pid] = api(`/api/catalog/${pid}`).then(c => c.models || []).catch(() => []);
  return catalogs[pid];
}
function renderAssignments() {
  const box = $("#asg-rows"); if (!box) return;
  const logged = S.providers.filter(p => p.logged_in);
  box.innerHTML = "";
  draft.assignments.forEach((a, i) => {
    const caps = capsOf(a.provider);
    const row = h(`<div class="stack" style="gap:6px"><div class="asg-row">
      <select class="select" data-k="provider">${logged.map(p => `<option value="${p.id}" ${p.id === a.provider ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select>
      <input class="input" data-k="approach" list="approach-presets" value="${esc(a.approach)}" placeholder="Enfoque o rol (elige o escribe)" />
      <select class="select" data-k="model"><option value="">Modelo por defecto</option></select>
      <div class="row">${TOOLS.filter(([t]) => caps[t] && caps[t] !== "unsupported").map(([t, label]) =>
        `<span class="pill chip-btn ${a.tools.includes(t) ? "on" : ""}" data-tool="${t}">${label}</span>`).join("")}</div>
      <button class="icon-btn" data-rm title="Quitar">×</button></div></div>`);
    row.querySelector('[data-k="provider"]').onchange = e => { a.provider = e.target.value; a.model = ""; a.tools = []; renderAssignments(); };
    row.querySelector('[data-k="approach"]').oninput = e => { a.approach = e.target.value; };
    const sel = row.querySelector('[data-k="model"]');
    sel.onchange = e => { a.model = e.target.value; };
    modelsOf(a.provider).then(models => {
      sel.innerHTML = `<option value="">Modelo por defecto</option>` + models.map(m =>
        `<option value="${esc(m.id)}" ${m.id === a.model ? "selected" : ""}>${esc(m.label)}${m.label !== m.id ? " · " + esc(m.id) : ""}</option>`).join("");
    });
    row.querySelectorAll("[data-tool]").forEach(c => c.onclick = () => {
      const t = c.dataset.tool; a.tools = a.tools.includes(t) ? a.tools.filter(x => x !== t) : [...a.tools, t]; renderAssignments();
    });
    row.querySelector("[data-rm]").onclick = () => { draft.assignments.splice(i, 1); renderAssignments(); };
    box.appendChild(row);
  });
  const run = $("#t-run"); if (run) run.textContent = `Ejecutar con ${draft.assignments.length} IA`;
}
async function searchContext() {
  const q = $("#ctx-q").value.trim(); if (!q) return;
  const box = $("#ctx-results"); box.innerHTML = `<div class="skeleton"></div><div class="skeleton" style="width:70%"></div>`;
  try {
    const { results } = await api(`/api/context?q=${encodeURIComponent(q)}`);
    box.innerHTML = results.length ? "" : `<div class="empty">Nada relevante en tus conversaciones.</div>`;
    results.forEach(r => {
      const el = h(`<div class="ctx-item ${draft.context.has(r.conversation_id) ? "on" : ""}">
        <span class="dot ${r.origin === "ian" ? "done" : "pending"}"></span>
        <div class="grow"><strong>${esc(r.title)}</strong> <span class="pill">${esc(providerName(r.provider))} · ${esc(r.updated)}</span>
        <small>${esc((r.snippets[0] || {}).text || "")}</small></div></div>`);
      el.onclick = () => {
        draft.context.has(r.conversation_id) ? draft.context.delete(r.conversation_id) : draft.context.set(r.conversation_id, r.title);
        el.classList.toggle("on"); renderCtxChips();
      };
      box.appendChild(el);
    });
  } catch (err) { box.innerHTML = ""; toast(err.message); }
}
function renderCtxChips() {
  const box = $("#ctx-chips"); if (!box) return;
  box.innerHTML = [...draft.context].map(([id, t]) => `<span class="pill dark" title="${esc(id)}">${esc(t)}</span>`).join("");
}
async function runDraft() {
  const brief = $("#t-brief").value.trim();
  if (!brief) return toast("Describe la tarea primero.");
  if (!draft.assignments.length) return toast("Añade al menos una IA.");
  $("#t-run").disabled = true;
  try {
    const task = await api("/api/tasks", { method: "POST", body: {
      workspace_id: S.ws, title: $("#t-title").value, brief, run: true,
      context_from: [...draft.context.keys()],
      assignments: draft.assignments.map(a => ({ provider: a.provider, approach: a.approach, model: a.model || null, tools: a.tools })),
    }});
    draft.assignments = []; draft.context.clear();
    await loadTasks(); openTask(task.id);
  } catch (err) { toast(err.message); $("#t-run").disabled = false; }
}

// ---------- task view ----------
function stopPoll() { clearTimeout(S.poll); S.poll = null; }
async function openTask(id) {
  stopPoll();
  try { S.task = await api(`/api/tasks/${id}`); } catch (err) { return toast(err.message); }
  renderSidebar(); renderTask();
  const busy = S.task.status === "running" || (S.task.synthesis || {}).status === "running";
  if (busy) S.poll = setTimeout(() => openTask(id), 2500);
  else loadTasks();
}
function badge(k, v) {
  if (v === true) return `<span class="pill blue">${esc(k)} ✓</span>`;
  if (v === false) return `<span class="pill" title="pedido, no observado">${esc(k)} —</span>`;
  if (Array.isArray(v)) return `<span class="pill">${esc(k)}: ${esc(v.join(", "))}</span>`;
  return `<span class="pill">${esc(k)}: ${esc(v)}</span>`;
}
function renderTask() {
  const t = S.task, done = t.assignments.filter(a => a.status === "done");
  const pending = t.assignments.filter(a => !["done", "running"].includes(a.status));
  const logged = S.providers.filter(p => p.logged_in);
  view.innerHTML = `
    <div class="page-head"><div>
      <span class="mono-label">Tarea · ${esc(t.id)}</span><h1>${esc(t.title)}</h1></div>
      <div class="row"><span class="pill ${t.status === "running" ? "blue" : ""}"><span class="dot ${t.status}"></span>${esc(st(t.status))}</span>
        <span class="pill">${t.assignments.length} IA · ${ago(t.created_at)}</span></div></div>
    <div class="stack">
      <div class="card"><div class="card-inner">
        <details ${t.status === "running" ? "" : ""}><summary class="mono-label" style="cursor:pointer">Brief${t.context_from.length ? ` · ${t.context_from.length} contexto(s)` : ""}</summary>
          <div class="md" style="margin-top:10px">${md(t.brief)}</div>
          ${t.context_from.map(c => `<span class="pill">${esc(c)}</span>`).join(" ")}</details></div></div>
      <div class="toolbar">
        ${pending.length ? `<button class="btn" id="re-run">Ejecutar pendientes (${pending.length})</button>` : ""}
        <button class="btn" id="review" ${done.length < 2 || t.status === "running" ? "disabled" : ""} title="Cada IA revisa críticamente el trabajo de las demás (anónimo por enfoque) y mejora el suyo">Revisión cruzada</button>
        <span class="row" style="gap:6px"><select class="select" id="syn-p" style="width:auto">${logged.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</select>
        <button class="btn primary" id="synth" ${!done.length || t.status === "running" ? "disabled" : ""}>Sintetizar</button></span>
        <button class="btn ghost" id="dup" title="Nueva tarea con el mismo brief">Duplicar como borrador</button>
      </div>
      ${synthesisCard(t.synthesis)}
      <div class="results">${t.assignments.map(resultCard).join("")}</div>
      <div class="card"><div class="card-inner"><details><summary class="mono-label" style="cursor:pointer">Trazabilidad · ${t.trace.length} turnos</summary>
        <table class="trace" style="margin-top:10px"><thead><tr><th>Hora</th><th>IA</th><th>Propósito</th><th>Origen</th><th>Estado</th><th>Conversación</th><th>Prompt #</th></tr></thead>
        <tbody>${t.trace.map(r => `<tr><td>${new Date(r.started_at * 1000).toLocaleTimeString()}</td><td>${esc(providerName(r.provider))}</td>
          <td>${esc(r.purpose)}</td><td>${esc(r.origin)}</td><td>${esc(st(r.status))}${r.error_code ? " · " + esc(r.error_code) : ""}</td>
          <td>${esc((r.conversation_id || "").slice(0, 28))}</td><td>${esc(r.prompt_digest.slice(0, 8))}</td></tr>`).join("")}</tbody></table>
        <p class="subtle" style="font-size:12px">Cada fila es un turno enviado por IAN con su motivo. Dos filas con el mismo <em>prompt #</em> y propósito indicarían una duplicación.</p>
      </details></div></div>
    </div>`;
  bindTask();
}
function synthesisCard(s) {
  if (!s) return "";
  const body = s.status === "running" ? `<div class="skeleton"></div><div class="skeleton" style="width:80%"></div><div class="skeleton" style="width:60%"></div>`
    : s.status === "failed" ? `<div class="error-box">${esc((s.error || {}).message || "falló")}</div>` : `<div class="md">${md(s.text)}</div>`;
  return `<div class="card"><div class="card-inner"><div class="result-head"><span class="dot ${s.status}"></span>
    <span class="approach">Síntesis</span><span class="pill">${esc(providerName(s.provider))}</span>
    ${s.url ? `<a style="margin-left:auto" href="${esc(s.url)}" target="_blank" rel="noopener">abrir ↗</a>` : ""}</div>${body}</div></div>`;
}
function resultCard(a) {
  const badges = Object.entries(a.applied || {}).map(([k, v]) => badge(k, v)).join("");
  const arts = (a.artifacts || []).filter(x => x.path).map(x =>
    `<img alt="artefacto" src="/artifact?path=${encodeURIComponent(x.path)}&t=${encodeURIComponent(TOKEN)}" />`).join("");
  let body;
  if (a.status === "running") body = `<div class="skeleton"></div><div class="skeleton" style="width:85%"></div><div class="skeleton" style="width:65%"></div>`;
  else if (a.error) body = `<div class="error-box">${esc(a.error.message || a.error.code)}${a.error.hint ? `<br><small>${esc(a.error.hint)}</small>` : ""}</div>`;
  else body = `<div class="md">${md(a.result)}${arts}</div>`;
  const older = (a.history || []).slice(0, -1);
  return `<div class="card" data-asg="${a.id}"><div class="card-inner">
    <div class="result-head"><span class="dot ${a.status}" title="${esc(st(a.status))}"></span><span class="approach">${esc(a.approach)}</span>
      <span class="pill">${esc(providerName(a.provider))}${a.model ? " · " + esc(a.model) : ""}</span>
      ${a.url ? `<a style="margin-left:auto" href="${esc(a.url)}" target="_blank" rel="noopener" title="Abrir la conversación en el servicio">abrir ↗</a>` : ""}</div>
    ${badges ? `<div class="badges">${badges}</div>` : ""}
    ${body}
    ${older.length ? `<div class="history">${older.map((x, i) => `<details><summary>Turno ${i + 1} · ${esc(x.kind)}${x.prompt ? " — " + esc(String(x.prompt).slice(0, 60)) : ""}</summary><div class="md">${md(x.result)}</div></details>`).join("")}</div>` : ""}
    ${a.conversation_id && a.status !== "running" ? `<div class="continue"><input class="input grow" data-cont placeholder="Continuar esta línea de trabajo…" />
      <button class="btn" data-send>Enviar</button></div>` : ""}
  </div></div>`;
}
function bindTask() {
  const t = S.task;
  const act = async (fn, msg) => { try { await fn(); if (msg) toast(msg); openTask(t.id); } catch (err) { toast(err.message); } };
  const rr = $("#re-run"); if (rr) rr.onclick = () => act(() => api(`/api/tasks/${t.id}/run`, { method: "POST" }), "Ejecutando…");
  $("#review").onclick = () => act(() => api(`/api/tasks/${t.id}/review`, { method: "POST" }), "Revisión cruzada en curso");
  $("#synth").onclick = () => act(() => api(`/api/tasks/${t.id}/synthesize`, { method: "POST", body: { provider: $("#syn-p").value } }), "Sintetizando…");
  $("#dup").onclick = () => {
    draft.assignments = t.assignments.map(a => ({ provider: a.provider, approach: a.approach, model: a.model || "", tools: [...a.tools] }));
    showComposer(); $("#t-title").value = t.title + " (v2)"; $("#t-brief").value = t.brief;
  };
  document.querySelectorAll("[data-asg]").forEach(card => {
    const send = card.querySelector("[data-send]"); if (!send) return;
    const input = card.querySelector("[data-cont]");
    const go = () => { const prompt = input.value.trim(); if (!prompt) return;
      act(() => api(`/api/tasks/${t.id}/assignments/${card.dataset.asg}/continue`, { method: "POST", body: { prompt } })); };
    send.onclick = go; input.onkeydown = e => { if (e.key === "Enter") go(); };
  });
}

// ---------- boot ----------
loadState().then(() => showComposer()).catch(err => toast(err.message));

// HypoGen single-page UI. No build step, no dependencies.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = {
  hyps: [], rounds: [], steering: [], tags: [],
  expanded: new Set(), drafts: {}, lastStats: "", tab: "feed",
};

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!res.ok) {
    const t = await res.text();
    toast(`Error ${res.status}: ${t.slice(0, 200)}`, true);
    throw new Error(t);
  }
  return res.json();
}

function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "show" + (err ? " err" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.className = ""), 2500);
}

function fmtDate(s) {
  if (!s) return "";
  const d = new Date(s);
  return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

// Light markdown: **bold**, *italic*, `code`, line breaks. Input is escaped first.
function md(s) {
  return esc(s)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*]+?)\*/g, "$1<em>$2</em>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\n/g, "<br>");
}

// ------------------------------------------------------------------ loading
async function loadAll() {
  const [hyps, rounds, steering, tags, sources] = await Promise.all([
    api("/api/hypotheses"), api("/api/rounds"), api("/api/steering"), api("/api/tags"), api("/api/sources"),
  ]);
  Object.assign(state, { hyps, rounds, steering, tags, sources });
  renderAll();
  if (state.tab === "local") loadLocal();
}

function renderAll() {
  // Don't clobber a textarea the user is typing in; render again on blur.
  const active = document.activeElement;
  if (active && active.matches(".fb-input") && $("#feed").contains(active)) {
    state.pendingRender = true;
    return;
  }
  renderTags();
  renderFeed();
  renderRounds();
  renderSteering();
  renderSources();
  renderPending();
}

// ------------------------------------------------------------------ feed
function renderTags() {
  const sel = $("#f-tag"), cur = sel.value;
  sel.innerHTML = `<option value="">All tags</option>` +
    state.tags.map((t) => `<option ${t === cur ? "selected" : ""}>${esc(t)}</option>`).join("");
}

function filteredHyps() {
  const q = $("#f-q").value.trim().toLowerCase();
  const status = $("#f-status").value;
  const tag = $("#f-tag").value;
  return state.hyps.filter((h) => {
    if (status ? h.status !== status : h.status === "archived") return false;
    if (tag && !(h.tags || []).includes(tag)) return false;
    if (q && !(h.title + " " + h.statement + " " + h.rationale).toLowerCase().includes(q)) return false;
    return true;
  });
}

function renderFeed() {
  const hyps = filteredHyps();
  const feed = $("#feed");
  if (!state.hyps.length) {
    feed.innerHTML = `<div class="empty">
      <h3>No hypotheses yet</h3>
      <p>Edit the research brief and add steering directives on the right, request a round,
      then ask Claude Code to run <code>/hypothesis-round</code>. New hypotheses appear here automatically.</p></div>`;
    return;
  }
  if (!hyps.length) { feed.innerHTML = `<div class="empty">No hypotheses match these filters.</div>`; return; }

  const rinfo = Object.fromEntries(state.rounds.map((r) => [r.id, r]));
  const groups = new Map();
  for (const h of hyps) {
    const k = h.round_id ?? 0;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(h);
  }
  let html = "";
  for (const [rid, list] of groups) {
    const r = rinfo[rid];
    html += `<div class="round-head">
      <h3>${rid ? `Round ${rid}` : "Unassigned"}</h3>
      ${r ? `<span class="muted small">${fmtDate(r.finished_at || r.created_at)}</span>` : ""}
      ${r && r.note ? `<span class="note">“${esc(r.note)}”</span>` : ""}
    </div>`;
    html += list.map(cardHtml).join("");
  }
  feed.innerHTML = html;
  for (const [id, txt] of Object.entries(state.drafts)) {
    const ta = $(`.card[data-id="${id}"] .fb-input`);
    if (ta) ta.value = txt;
  }
}

const DESIGN = [
  ["paradigm", "Paradigm"], ["subjects", "Subjects / model"], ["manipulations", "Manipulations"],
  ["recordings", "Recordings"], ["analysis", "Analysis"], ["controls", "Controls"],
  ["expected_results", "Expected results"], ["falsification", "Falsified if"],
];

function citeHtml(p) {
  const authors = p.authors || [];
  const first = authors.length ? authors[0].split(" ").slice(-1)[0] : "Anon";
  const link = p.url || (p.doi ? `https://doi.org/${p.doi}` : "");
  const label = p.source === "local" ? "📁 Your file:"
    : `${esc(first)}${authors.length > 1 ? " et al." : ""} (${p.year ?? "n.d."})`;
  return `<li>${link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${label}</a>` : label}
    ${esc(p.title)}${p.relevance ? `<div class="muted small">${esc(p.relevance)}</div>` : ""}</li>`;
}

function cardHtml(h) {
  const open = state.expanded.has(h.id);
  const d = h.experimental_design || {};
  const design = DESIGN.filter(([k]) => d[k]).map(([k, l]) => `<dt>${l}</dt><dd>${md(d[k])}</dd>`).join("");
  const conf = h.confidence != null ? `<span class="badge conf" title="Agent's confidence">${Math.round(h.confidence * 100)}%</span>` : "";
  const fb = (h.feedback || []).map((f) => `<div class="fb">
      <span class="fb-r">${f.rating === 1 ? "👍" : f.rating === -1 ? "👎" : "💬"}</span>
      <span>${md(f.text || (f.rating === 1 ? "Liked" : "Disliked"))}</span>
      <span class="muted small">${fmtDate(f.created_at)}</span></div>`).join("");
  return `<article class="card status-${h.status}" data-id="${h.id}">
    <div class="card-top">
      <div class="meta">
        <span class="muted small">#${h.id}</span>
        <span class="badge kind-${h.kind}">${h.kind}</span>${conf}
        ${h.parent_id ? `<span class="badge">refines #${h.parent_id}</span>` : ""}
        ${(h.tags || []).map((t) => `<span class="tag" data-tag="${esc(t)}">${esc(t)}</span>`).join("")}
      </div>
      <div class="vote">
        <button class="icon ${h.status === "liked" ? "on" : ""}" data-act="like" title="Good">👍</button>
        <button class="icon ${h.status === "disliked" ? "on" : ""}" data-act="dislike" title="Bad">👎</button>
      </div>
    </div>
    <h4 data-act="toggle">${esc(h.title)}</h4>
    <p class="statement">${md(h.statement)}</p>
    <button class="link" data-act="toggle">${open ? "Hide details ▲" : "Details, design & references ▼"}</button>
    ${open ? `<div class="details">
      ${h.rationale ? `<h5>Rationale</h5><p>${md(h.rationale)}</p>` : ""}
      ${(h.predictions || []).length ? `<h5>Predictions</h5><ul>${h.predictions.map((p) => `<li>${md(p)}</li>`).join("")}</ul>` : ""}
      ${design ? `<h5>Experimental design</h5><dl>${design}</dl>` : ""}
      ${h.computational_angle ? `<h5>Computational angle</h5><p>${md(h.computational_angle)}</p>` : ""}
      ${h.novelty_check ? `<h5>Novelty check</h5><p>${md(h.novelty_check)}</p>` : ""}
      ${h.risks ? `<h5>Risks & caveats</h5><p>${md(h.risks)}</p>` : ""}
      ${(h.citations || []).length ? `<h5>References</h5><ul class="cites">${h.citations.map(citeHtml).join("")}</ul>` : ""}
      ${(h.children || []).length ? `<p class="muted small">Refined by: ${h.children.map((c) => "#" + c).join(", ")}</p>` : ""}
    </div>` : ""}
    <div class="feedback">
      ${fb}
      <div class="fb-new">
        <textarea class="fb-input" rows="2" placeholder="Feedback: what's good or bad, what to change, where to look next…"></textarea>
        <div class="fb-actions">
          <button class="btn small" data-act="comment">Send</button>
          <button class="btn small ghost" data-act="explore" title="Ask the next round to refine and extend this idea">Explore further</button>
          ${h.status === "archived"
            ? `<button class="btn small ghost" data-act="unarchive">Unarchive</button>`
            : `<button class="btn small ghost" data-act="archive">Archive</button>`}
        </div>
      </div>
    </div>
  </article>`;
}

async function onFeedClick(e) {
  const tagEl = e.target.closest(".tag");
  if (tagEl) { $("#f-tag").value = tagEl.dataset.tag; renderFeed(); return; }
  const btn = e.target.closest("[data-act]");
  if (!btn) return;
  const card = btn.closest(".card");
  const id = Number(card.dataset.id);
  const h = state.hyps.find((x) => x.id === id);
  const act = btn.dataset.act;
  const replace = (nh) => { state.hyps = state.hyps.map((x) => (x.id === id ? nh : x)); renderFeed(); };

  if (act === "toggle") {
    state.expanded.has(id) ? state.expanded.delete(id) : state.expanded.add(id);
    renderFeed();
  } else if (act === "like" || act === "dislike") {
    const rating = act === "like" ? 1 : -1;
    const already = (rating === 1 && h.status === "liked") || (rating === -1 && h.status === "disliked");
    const ta = $(".fb-input", card);
    const text = ta.value.trim();
    if (already && !text) {
      replace(await api(`/api/hypotheses/${id}`, { method: "PATCH", body: { status: "new" } }));
      toast("Rating cleared");
    } else {
      delete state.drafts[id];
      replace(await api(`/api/hypotheses/${id}/feedback`, { method: "POST", body: { rating, text } }));
      toast(rating === 1 ? "Marked good" : "Marked bad");
    }
  } else if (act === "comment") {
    const text = $(".fb-input", card).value.trim();
    if (!text) return toast("Write some feedback first", true);
    delete state.drafts[id];
    replace(await api(`/api/hypotheses/${id}/feedback`, { method: "POST", body: { text } }));
    toast("Feedback saved");
  } else if (act === "explore") {
    await api(`/api/hypotheses/${id}/explore`, { method: "POST" });
    state.steering = await api("/api/steering");
    renderSteering();
    toast("Added an 'explore' directive for the next round");
  } else if (act === "archive" || act === "unarchive") {
    replace(await api(`/api/hypotheses/${id}`, { method: "PATCH", body: { status: act === "archive" ? "archived" : "new" } }));
  }
}

// ------------------------------------------------------------------ rounds
function renderRounds() {
  const el = $("#rounds");
  if (!state.rounds.length) { el.innerHTML = `<div class="empty">No rounds yet.</div>`; return; }
  el.innerHTML = state.rounds.map((r) => `<div class="round-card">
    <div class="row between">
      <h3>Round ${r.id} <span class="badge st-${r.status}">${r.status}</span></h3>
      <span class="muted small">requested ${fmtDate(r.created_at)}${r.finished_at ? ` · finished ${fmtDate(r.finished_at)}` : ""}</span>
    </div>
    <div class="small">${r.n_hypotheses} / ${r.n_requested} hypotheses · ${Math.round(r.exploratory_fraction * 100)}% exploratory</div>
    ${r.note ? `<p class="note">“${esc(r.note)}”</p>` : ""}
    ${r.agent_summary ? `<details open><summary>Agent summary</summary><div class="summary">${md(r.agent_summary)}</div></details>` : ""}
    ${["requested", "running"].includes(r.status) ? `<button class="btn small ghost" data-cancel="${r.id}">Cancel</button>` : ""}
  </div>`).join("");
}

// Stages the round procedure reports (see SKILL.md); unknown stage names still display.
const STAGES = ["Starting", "Researching", "Synthesising", "Novelty check", "Writing"];
const STALE_MIN = 15;

function fmtDuration(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${m}m` : m ? `${m}m ${String(s % 60).padStart(2, "0")}s` : `${s}s`;
}

function progressCard(r) {
  if (r.status === "requested") {
    return `<div class="progress-card queued">
      <div class="row between"><b>Round ${r.id} queued</b><span class="muted small">${r.n_requested} hypotheses</span></div>
      <div class="small">Waiting for Claude Code: type <code>/hypothesis-round</code> to run it.</div>
    </div>`;
  }
  const pct = r.progress || 0;
  const cur = STAGES.findIndex((s) => s.toLowerCase() === (r.stage || "").toLowerCase());
  return `<div class="progress-card running">
    <div class="row between">
      <b><span class="spin">◌</span> Round ${r.id} running · ${r.n_hypotheses || 0}/${r.n_requested} hypotheses</b>
      <span class="muted small"><span data-elapsed="${esc(r.started_at || r.created_at)}"></span> elapsed</span>
    </div>
    <div class="pbar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100">
      <div class="pfill" style="width:${Math.max(pct, 3)}%"></div>
    </div>
    <div class="row between small">
      <span><b>${esc(r.stage || "Working")}</b>${r.stage_message ? ` · ${esc(r.stage_message)}` : ""}</span>
      <span class="muted">${pct}%</span>
    </div>
    <div class="stages">${STAGES.map((s, i) =>
      `<span class="${i < cur ? "done" : i === cur ? "cur" : ""}">${s}</span>`).join("")}</div>
    <div class="stale small" data-progress-at="${esc(r.progress_at || r.started_at || "")}"></div>
  </div>`;
}

function renderPending() {
  const p = state.rounds.filter((r) => ["requested", "running"].includes(r.status))
    .sort((a, b) => (a.status === "running" ? -1 : 1) - (b.status === "running" ? -1 : 1) || a.id - b.id);
  $("#round-progress").innerHTML = p.map(progressCard).join("");
  $("#r-pending").innerHTML = p.length
    ? p.map((r) => `<div class="pending ${r.status}">Round ${r.id}: <b>${r.status}</b>${r.status === "running"
        ? ` · ${r.progress || 0}% · ${esc(r.stage || "")}` : " · waiting for Claude Code"}</div>`).join("")
    : "";
  tickProgress();
}

// Updates elapsed time and staleness warnings every second without re-rendering.
function tickProgress() {
  const now = Date.now();
  $$("[data-elapsed]").forEach((el) => (el.textContent = fmtDuration(now - new Date(el.dataset.elapsed))));
  $$("[data-progress-at]").forEach((el) => {
    const idle = (now - new Date(el.dataset.progressAt)) / 60000;
    el.textContent = idle > STALE_MIN
      ? `⚠ No progress update for ${Math.floor(idle)} min. Check that Claude Code is still running the round.` : "";
  });
}

// ------------------------------------------------------------------ steering
const KIND_ICON = { explore: "🧭", avoid: "⛔", pin: "📌", method: "🔬" };
function renderSteering() {
  $("#steering").innerHTML = state.steering.length ? state.steering.map((s) => `<li class="${s.active ? "" : "inactive"}" data-sid="${s.id}">
      <span title="${s.kind}">${KIND_ICON[s.kind] || "•"}</span>
      <span class="s-text">${esc(s.text)}</span>
      <input type="checkbox" ${s.active ? "checked" : ""} title="Active" data-sact="toggle">
      <button class="icon small" data-sact="del" title="Delete">✕</button>
    </li>`).join("") : `<li class="muted small">No directives yet. Add one to steer the next rounds.</li>`;
}

// ------------------------------------------------------------------ papers
async function loadPapers() {
  const q = $("#p-q").value.trim();
  const papers = await api(`/api/papers?q=${encodeURIComponent(q)}`);
  $("#papers").innerHTML = papers.length ? `<ul class="paper-list">${papers.map((p) => {
    const link = p.url || (p.doi ? `https://doi.org/${p.doi}` : "");
    return `<li><div>${link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${esc(p.title)}</a>` : esc(p.title)}</div>
      <div class="muted small">${esc((p.authors || []).slice(0, 4).join(", "))}${(p.authors || []).length > 4 ? " et al." : ""}
      · ${p.year ?? "n.d."}${p.venue ? " · " + esc(p.venue) : ""} · via ${esc(p.source || "?")}
      ${p.n_cited ? ` · <b>cited by ${p.n_cited} hypothes${p.n_cited > 1 ? "es" : "is"}</b>` : ""}</div></li>`;
  }).join("")}</ul>` : `<div class="empty">No papers recorded yet.</div>`;
}

// ------------------------------------------------------------------ local sources
const ROLE_ICON = { instructions: "📋", context: "🗒️", reference: "📚", data: "📊" };
const ROLE_LABEL = {
  instructions: "Instructions: always followed",
  context: "Context: background each round",
  reference: "Reference: searchable & citable",
  data: "Data: your datasets",
};

function renderSources() {
  const el = $("#sources");
  const list = state.sources || [];
  el.innerHTML = list.length ? list.map((s) => `<li class="src ${s.active ? "" : "inactive"}" data-src="${s.id}">
      <div class="row between">
        <span title="${esc(ROLE_LABEL[s.role])}">${ROLE_ICON[s.role] || "•"} <b>${esc(s.role)}</b></span>
        <span class="row">
          <input type="checkbox" ${s.active ? "checked" : ""} title="Use in rounds" data-srcact="toggle">
          <button class="icon small" data-srcact="index" title="Re-scan folder">↻</button>
          <button class="icon small" data-srcact="del" title="Remove (files are not touched)">✕</button>
        </span>
      </div>
      <div class="src-path" title="${esc(s.path)}">${esc(s.path)}</div>
      <div class="muted small">
        ${s.status === "indexing" || s.status === "new" ? "<span class='spin'>◌</span> indexing…"
          : s.status === "error" ? `<span class="err-text">⚠ ${esc(s.message)}</span>`
          : `${s.n_files} files · ${s.n_text} readable${s.glob ? ` · ${esc(s.glob)}` : ""}`}
        ${s.status === "ok" && s.message ? `<div class="err-text">⚠ ${esc(s.message)}</div>` : ""}
        ${s.note ? `<div>“${esc(s.note)}”</div>` : ""}
      </div>
    </li>`).join("")
    : `<li class="muted small">No folders yet. Add papers, notes, lab guidelines or datasets.</li>`;
}

async function loadLocal() {
  const q = $("#l-q").value.trim();
  const role = $("#l-role").value;
  const el = $("#local-files");
  if (!(state.sources || []).length) {
    el.innerHTML = `<div class="empty">No local sources yet. Add a folder in the sidebar under <b>Local sources</b>.</div>`;
    return;
  }
  const link = (key, label) => `<a href="/api/local/file?key=${encodeURIComponent(key)}" target="_blank" rel="noopener">${esc(label)}</a>`;
  if (q) {
    const hits = await api(`/api/local/search?q=${encodeURIComponent(q)}&role=${role}`);
    el.innerHTML = hits.length ? `<ul class="paper-list">${hits.map((h) => `<li>
        <div>${ROLE_ICON[h.role] || ""} ${link(h.key, h.title)}</div>
        <div class="small">… ${esc(h.snippet).replace(/\u0002/g, "<mark>").replace(/\u0003/g, "</mark>")} …</div>
        <div class="muted small"><code>${esc(h.key)}</code></div></li>`).join("")}</ul>`
      : `<div class="empty">No matches in your local files.</div>`;
    return;
  }
  const files = (await api("/api/local/files")).filter((f) => !role || f.role === role);
  el.innerHTML = `<ul class="paper-list">${files.map((f) => `<li>
      <div>${ROLE_ICON[f.role] || ""} ${link(f.key, f.title || f.relpath)}</div>
      <div class="muted small"><code>${esc(f.key)}</code> · ${f.n_chars ? `${f.n_chars.toLocaleString()} chars` : "no text"}
      ${f.error ? ` · <span class="err-text">⚠ ${esc(f.error)}</span>` : ""}</div></li>`).join("")}</ul>`;
}

// ------------------------------------------------------------------ polling
async function poll() {
  try {
    const s = await api("/api/stats");
    const by = s.by_status || {};
    const total = Object.values(by).reduce((a, b) => a + b, 0);
    $("#stats").textContent = `${total} hypotheses · 👍 ${by.liked || 0} · 👎 ${by.disliked || 0} · ${s.papers} papers`;
    const sig = JSON.stringify(s);
    if (sig !== state.lastStats) {
      const first = !state.lastStats;
      const prevLast = first ? 0 : JSON.parse(state.lastStats).last_hypothesis_id;
      state.lastStats = sig;
      await loadAll();
      if (!first && s.last_hypothesis_id > prevLast) toast("New hypotheses arrived");
    }
  } catch (e) { /* server restarting; try again next tick */ }
}

// ------------------------------------------------------------------ wiring
function init() {
  $$("#tabs button").forEach((b) => b.addEventListener("click", () => {
    $$("#tabs button").forEach((x) => x.classList.toggle("active", x === b));
    $$(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + b.dataset.tab));
    state.tab = b.dataset.tab;
    if (state.tab === "papers") loadPapers();
    if (state.tab === "local") loadLocal();
  }));

  $("#src-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const path = $("#src-path").value.trim();
    if (!path) return toast("Paste a folder or file path first", true);
    await api("/api/sources", { method: "POST", body: {
      path, role: $("#src-role").value, note: $("#src-note").value.trim(), glob: $("#src-glob").value.trim(),
    } });
    ["#src-path", "#src-note", "#src-glob"].forEach((s) => ($(s).value = ""));
    toast("Added. Indexing in the background…");
    loadAll();
  });
  $("#sources").addEventListener("click", async (e) => {
    const el = e.target.closest("[data-srcact]");
    if (!el) return;
    const sid = el.closest("li").dataset.src;
    const act = el.dataset.srcact;
    if (act === "del") {
      if (!confirm("Remove this source from HypoGen? Your files are not touched.")) return;
      await api(`/api/sources/${sid}`, { method: "DELETE" });
    } else if (act === "index") {
      await api(`/api/sources/${sid}/index`, { method: "POST" });
      toast("Re-scanning…");
    } else {
      await api(`/api/sources/${sid}`, { method: "PATCH", body: { active: el.checked } });
    }
    loadAll();
  });
  $("#l-q").addEventListener("input", () => { clearTimeout(loadLocal._t); loadLocal._t = setTimeout(loadLocal, 250); });
  $("#l-role").addEventListener("input", loadLocal);

  $("#feed").addEventListener("click", (e) => onFeedClick(e).catch(() => {}));
  $("#feed").addEventListener("input", (e) => {
    if (e.target.matches(".fb-input")) state.drafts[e.target.closest(".card").dataset.id] = e.target.value;
  });
  $("#feed").addEventListener("focusout", () => {
    if (state.pendingRender) { state.pendingRender = false; setTimeout(renderAll, 200); }
  });
  ["#f-q", "#f-status", "#f-tag"].forEach((s) => $(s).addEventListener("input", renderFeed));
  $("#p-q").addEventListener("input", () => { clearTimeout(loadPapers._t); loadPapers._t = setTimeout(loadPapers, 250); });

  $("#rounds").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-cancel]");
    if (!b) return;
    await api(`/api/rounds/${b.dataset.cancel}/cancel`, { method: "POST" });
    loadAll();
  });

  $("#r-expl").addEventListener("input", (e) => ($("#r-expl-v").textContent = e.target.value + "%"));
  $("#r-submit").addEventListener("click", async () => {
    const r = await api("/api/rounds", { method: "POST", body: {
      n_requested: Number($("#r-n").value) || 5,
      note: $("#r-note").value.trim(),
      exploratory_fraction: Number($("#r-expl").value) / 100,
    } });
    $("#r-note").value = "";
    toast(`Round ${r.id} requested. Run /hypothesis-round in Claude Code.`);
    loadAll();
  });

  $("#s-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("#s-text").value.trim();
    if (!text) return;
    await api("/api/steering", { method: "POST", body: { kind: $("#s-kind").value, text } });
    $("#s-text").value = "";
    state.steering = await api("/api/steering");
    renderSteering();
  });
  $("#steering").addEventListener("click", async (e) => {
    const el = e.target.closest("[data-sact]");
    if (!el) return;
    const sid = el.closest("li").dataset.sid;
    if (el.dataset.sact === "del") await api(`/api/steering/${sid}`, { method: "DELETE" });
    else await api(`/api/steering/${sid}`, { method: "PATCH", body: { active: el.checked } });
    state.steering = await api("/api/steering");
    renderSteering();
  });

  api("/api/brief").then((b) => ($("#brief").value = b.text));
  $("#brief-save").addEventListener("click", async () => {
    const b = await api("/api/brief", { method: "PUT", body: { text: $("#brief").value } });
    $("#brief-status").textContent = "Saved " + fmtDate(b.updated_at);
  });

  poll();
  setInterval(poll, 4000);
  setInterval(tickProgress, 1000);
}

init();

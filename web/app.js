/* IPOLens reviewer workbench. Vanilla JS, no external dependencies (runs air-gapped).
   All rules are enforced by the API; this page only presents state and collects decisions. */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const S = { token: sessionStorage.getItem("ipolens_token"), user: JSON.parse(sessionStorage.getItem("ipolens_user") || "null"), health: null, data: null, tab: "exceptions", caseId: null, version: null, poll: null };

  // ------------------------------------------------------------------ api
  async function api(path, opts = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    if (S.token) headers.Authorization = "Bearer " + S.token;
    if (opts.body instanceof FormData) delete headers["Content-Type"];
    const r = await fetch(path, Object.assign({}, opts, { headers }));
    if (r.status === 401 && path !== "/api/auth/login") { logout(); throw new Error("Session expired: sign in again"); }
    const ct = r.headers.get("content-type") || "";
    const body = ct.includes("json") ? await r.json() : await r.text();
    if (!r.ok) throw new Error((body && body.detail) ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : "HTTP " + r.status);
    return body;
  }
  async function blob(path) {
    const r = await fetch(path, { headers: { Authorization: "Bearer " + S.token } });
    if (!r.ok) throw new Error("HTTP " + r.status);
    return { blob: await r.blob(), name: (r.headers.get("content-disposition") || "").split('filename="')[1]?.replace('"', "") || "download", highlights: r.headers.get("X-Highlights") };
  }
  function toast(msg, err) { const t = $("#toast"); t.className = "toast" + (err ? " err" : ""); t.hidden = false; t.textContent = msg; clearTimeout(toast.t); toast.t = setTimeout(() => t.hidden = true, err ? 6000 : 3500); }
  const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };

  // ------------------------------------------------------------------ formatting
  function inr(v, dp = 2) {
    if (v == null || v === "") return "—";
    const n = Number(v); if (!isFinite(n)) return String(v);
    return (n < 0 ? "−" : "") + Math.abs(n).toLocaleString("en-IN", { minimumFractionDigits: dp, maximumFractionDigits: dp });
  }
  function withUnit(v, unit) {
    if (v == null) return "—";
    if (unit === "text" || unit === "date") return String(v);
    if (typeof v === "string" && isNaN(Number(v))) return v;
    switch (unit) {
      case "INR Cr": return "₹" + inr(v) + " Cr"; case "INR mn": return "₹" + inr(v) + " mn"; case "INR": return "₹" + inr(v);
      case "%": return inr(v) + "%"; case "x": return inr(v) + "×"; case "shares": case "lots": case "count": case "days": return inr(v, 0);
      default: return inr(v);
    }
  }
  const PILL = { verified: "ok", accepted: "ok", corrected: "hu", review: "warn", missing: "bad", conflict: "bad", not_applicable: "mute", pass: "ok", fail: "bad", manual_review: "hu",
    pending: "warn", monitor: "ok", conditional: "warn", open: "bad", resolved: "ok", ok: "ok", provisional: "warn", flagged: "warn", blocked: "bad", not_meaningful: "warn",
    division_by_zero: "bad", non_comparable: "warn", unit_mismatch: "bad", reviewer_override: "hu", skipped: "mute", agree: "ok", high: "bad", medium: "warn", low: "mute",
    withheld: "hu", ready_for_recommendation: "ok", ready_with_breaches: "warn", approved: "ok", in_review: "hu", ready: "ok", changed_since_approval: "warn", fresh: "ok", stale: "bad",
    red: "bad", amber: "warn", done: "ok", running: "warn", error: "bad", queued: "mute" };
  const badge = (tone, label) => `<span class="pill ${tone}">${esc((label || "").replace(/_/g, " "))}</span>`;  // tone: ok | warn | bad | hu | mute
  const pill = (status, label) => badge(PILL[status] || "mute", label || status);
  const words = k => { const t = k.replace(/_/g, " ").replace(/\b(ipo|cme)\b/g, m => m.toUpperCase()); return t[0].toUpperCase() + t.slice(1); };
  const field = (label, control) => `<label class="fld"><span>${esc(label)}</span>${control}</label>`;
  const can = p => !!(S.user && (S.user.permissions || []).includes(p));
  const llm = () => (S.health && S.health.llm) || {};     // health fields may be absent (older API, or moved behind login)
  // Who can act on what. The API enforces it; the page only hides controls a role cannot use.
  const ROLE_OF = { "exception.resolve": "analyst or reviewer", "judgement.record": "reviewer", "breach.acknowledge": "reviewer or approver", "field.challenge": "reviewer",
    "input.edit": "analyst", "section.approve": "reviewer", "case.approve": "approver" };
  const needs = x => x.requires || "exception.resolve";
  const mine = x => x.state === "open" && can(needs(x));
  const commentsFor = t => ((S.data && S.data.comments) || []).filter(c => c.target === t);
  const OUTCOME = { subscribe: "Subscribe", subscribe_conditions: "Subscribe with conditions", do_not_subscribe: "Do not subscribe", defer: "Defer" };
  function fmtDur(ms) {
    if (ms == null || !isFinite(ms)) return "—";
    const s = Math.max(0, Math.round(ms / 1000)), d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60), r = s % 60;
    return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : m ? `${m} min ${r} s` : `${r} s`;
  }

  // ------------------------------------------------------------------ auth
  function logout() { S.token = null; S.user = null; sessionStorage.clear(); location.hash = "#/login"; renderUser(); route(); }
  function renderUser() {
    $("#userbox").innerHTML = S.user ? `<span>${esc(S.user.name)}</span>${badge("hu", S.user.role)}<button class="btn ghost sm" id="logout">Sign out</button>` : "";
    const b = $("#logout"); if (b) b.onclick = logout;
  }
  async function viewLogin() {
    const d = await api("/api/auth/demo-users");
    const roleText = { analyst: "Runs the appraisal, resolves data exceptions, sets the bank position. Cannot approve sections.", reviewer: "Makes judgement calls, challenges values, approves note sections.",
      approver: "Writes the recommendation and gives final approval (maker-checker).", auditor: "Reads the audit trail and verifies the hash chain.",
      viewer: "Read-only, internal clearance: bank-internal inputs and limits are masked.", observer: "Read-only, internal clearance: bank-internal inputs and limits are masked." };
    $("#app").innerHTML = `<div class="login"><div class="hero"><div class="small">AUreka · Use case 2 · IPO note and investment working automation</div>
      <h1>From a 554-page RHP to a reviewed IC note, <span class="hl">with every number traced to its page.</span></h1>
      <div class="steps"><span class="step ai">AI reads & writes</span><span class="step code">Code computes & checks</span><span class="step hu">Humans decide</span></div></div>
      <div class="card"><h2 style="margin-top:0">Sign in</h2><p class="muted small">${d.users.length ? "Demo accounts (development only; disabled when IPOLENS_ENV=production, where the bank's identity provider is used). Pick a role:" : "Use your bank credentials."}</p>
      <div class="users">${d.users.map(u => `<button class="ucard" data-u="${esc(u.username)}" data-p="${esc(u.password)}"><div class="r">${esc(u.role)}</div><b>${esc(u.name)}</b><div class="small muted">${esc(roleText[u.role] || "")}</div></button>`).join("")}</div>
      <form id="lf" class="row fields" style="margin-top:14px">${field("Username", `<input class="inp" name="u" autocomplete="username" required>`)}${field("Password", `<input class="inp" name="p" type="password" autocomplete="current-password" required>`)}<button class="btn">Sign in</button></form></div></div>`;
    const go = guard(async (u, p) => { const r = await api("/api/auth/login", { method: "POST", body: JSON.stringify({ username: u, password: p }) }); S.token = r.token; S.user = r.user; sessionStorage.setItem("ipolens_token", r.token); sessionStorage.setItem("ipolens_user", JSON.stringify(r.user)); renderUser(); location.hash = "#/cases"; });
    $$(".ucard").forEach(b => b.onclick = () => go(b.dataset.u, b.dataset.p));
    $("#lf").onsubmit = e => { e.preventDefault(); go(e.target.u.value, e.target.p.value); };
  }

  // ------------------------------------------------------------------ cases
  async function viewCases() {
    const [cases, health, me] = await Promise.all([api("/api/cases"), api("/api/health"), api("/api/me").catch(() => null)]);
    S.health = health;
    if (me && me.permissions) { S.user = Object.assign({}, S.user, me); sessionStorage.setItem("ipolens_user", JSON.stringify(S.user)); renderUser(); }  // permissions may change between releases
    const L = llm();
    const llmText = L.configured ? esc(L.name) + " (" + esc(L.locality) + ")" : L.replay_available ? "recorded on-prem run available for replay" : "off (deterministic reader only)";
    $("#app").innerHTML = `<div class="hero"><div class="small">Treasury · DCM Investments · IPO appraisal</div><h1>Appraisals</h1>
      <div class="small">${health.db ? "Database: " + esc(health.db) + " · " : ""}${"ocr" in health ? "OCR: " + esc(health.ocr || "not installed") + " · " : ""}LLM: ${llmText}</div></div>
      <div class="grid g3">${cases.map(c => {
        const s = c.summary || {};
        return `<div class="card casecard"><div class="row" style="justify-content:space-between"><a class="cardlink" href="#/case/${encodeURIComponent(c.case_id)}">${esc(c.issuer)}</a>${pill(s.case_state || "pending", s.case_state || "not run")}</div>
        <div class="small muted">${esc(c.board || "").toUpperCase()} · ${esc(c.case_id)}${c.version ? " · v" + c.version : ""}</div>
        ${s.fields_total ? `<div class="small" style="margin-top:8px">${s.fields_verified}/${s.fields_total} fields verified · ${s.metrics_computed}/${s.metrics_total} metrics · ${s.exceptions_open} open exceptions</div>` : `<div class="small" style="margin-top:8px">Not run yet</div>`}</div>`;
      }).join("")}
      ${health.public_demo ? `<div class="card" style="background:var(--warnbg)"><b>Public demo</b><p class="small">Runs on a free serverless instance in Mumbai with the public Tonbo RHP. Visitors share this instance, so you may find a review already in progress: sign in as the analyst and press <b>Run</b> to start a fresh cycle. State may reset when the instance sleeps; nothing here is bank data. For the full, persistent setup run it locally or with Docker (see the GitHub README).</p></div>` : ""}
      ${can("case.create") && health.uploads ? `<div class="card"><b>New appraisal</b><p class="small muted">Upload a Red Herring Prospectus. Periods are detected from the restated summary; market inputs are entered with source and timestamp.</p>
        <form id="up" class="grid">${field("RHP (PDF)", `<input type="file" name="file" accept="application/pdf" required>`)}${field("Issuer name (optional)", `<input class="inp" name="issuer">`)}
        ${field("Board", `<select name="board"><option value="mainboard">Mainboard</option><option value="sme">SME</option></select>`)}<button class="btn">Upload and register</button></form></div>` : ""}</div>`;
    const up = $("#up");
    if (up) up.onsubmit = guard(async e => {
      e.preventDefault(); const fd = new FormData(up); toast("Uploading and reading the document…");
      const r = await api("/api/cases", { method: "POST", body: fd });
      toast(r.existing ? "This document is already registered" : `Registered · periods detected: ${(r.periods || []).map(p => p.id).join(", ")}`);
      location.hash = "#/case/" + r.case_id;
    });
  }

  // ------------------------------------------------------------------ case workspace
  async function loadCase(id, version) {
    S.data = await api(`/api/cases/${encodeURIComponent(id)}${version ? "?version=" + version : ""}`);
    S.caseId = id;
    if (!S.health) S.health = await api("/api/health");
  }
  async function viewCase(id) {
    await loadCase(id, S.version);
    renderCase();
  }
  function renderCase() {
    const D = S.data, s = D.snapshot, doc = D.document;
    const latest = D.versions.length ? D.versions[D.versions.length - 1].version : null;
    const viewingOld = s && latest && s.version !== latest;
    const L = llm();
    const modes = [["pattern", "Deterministic reader (code only)"]];
    if (L.configured) modes.push(["pattern+llm", `Code + LLM, two readers (live: ${L.name || "configured model"})`]);
    const replayHere = !!L.replay_available && (!Array.isArray(L.replay_cases) || L.replay_cases.includes(D.case_id));
    if (replayHere) modes.push(["pattern+llm|replay", "Code + LLM (recorded on-prem run)"]);
    modes.push(["gold", "Verified gold dataset (demo)"]);
    const llmNote = L.configured ? esc(L.name) + " · " + esc(L.locality) : replayHere ? "live model not configured · recorded on-prem run available" : "not configured";
    const sum = s ? s.summary : null;
    $("#app").innerHTML = `
      <div class="row" style="justify-content:space-between;align-items:flex-end">
        <div><a href="#/cases" class="small">← Appraisals</a><h1>${esc(D.config.issuer)}</h1>
          <div class="small muted">${esc(D.config.board.toUpperCase())} · ${esc(doc.file_name)} · ${doc.pages} pages · sha256 <span class="mono">${esc(doc.sha256.slice(0, 16))}…</span> · page offset ${doc.page_offset} · periods ${D.config.periods.map(p => esc(p.id)).join(", ")} · policy ${esc(D.config.versions.policy)}</div></div>
        <div class="row">${s && s.gate && s.gate.draft_policy ? `<span class="pill warn" title="The Investment Policy version in use is not approved">draft policy</span>` : ""}${s ? pill(sum.case_state, { in_review: "in review", ready: "ready for recommendation", approved: "approved" }[sum.case_state]) : ""}
          <select id="ver" aria-label="Appraisal version">${D.versions.map(v => `<option value="${v.version}" ${s && v.version === s.version ? "selected" : ""}>v${v.version} · ${esc(v.trigger || "").slice(0, 40)}</option>`).join("")}</select></div>
      </div>
      ${viewingOld ? `<div class="card" style="margin-top:10px;background:var(--warnbg)">Viewing historical version v${s.version} (read-only). <a href="#" id="golatest">Go to latest (v${latest})</a></div>` : ""}
      ${s ? banners(s) : ""}
      ${s && s.approval && s.approval.valid ? decisionBox(s) : ""}
      <div class="card" style="margin-top:12px"><div class="row" style="justify-content:space-between">
        <div class="row"><b>Run appraisal</b><select id="mode" aria-label="Reader mode">${modes.map(([m, l]) => `<option value="${m}">${esc(l)}</option>`).join("")}</select>
        <button class="btn" id="run" ${can("case.run") ? "" : "disabled title='your role cannot run'"}>Run</button>
        <span class="small muted">LLM: ${llmNote}</span></div>
        <div class="steps"><span class="step code">M1 ingest</span><span class="step ai">M2 read (code + AI)</span><span class="step code">M3 validate</span><span class="step code">M4 calculate</span><span class="step code">M5 policy</span><span class="step ai">M6 draft</span><span class="step hu">M7 review</span></div></div>
        <div id="job" class="small"></div></div>
      ${s ? kpis(s) + tabs(s) + `<div id="pane" role="tabpanel" tabindex="0" aria-labelledby="tab-${S.tab}"></div>` : `<div class="card" style="margin-top:14px">No version yet. Choose a reader and press <b>Run</b>. The deterministic reader takes seconds.</div>`}`;
    $("#ver") && ($("#ver").onchange = guard(async e => { S.version = Number(e.target.value); await viewCase(S.caseId); }));
    $("#golatest") && ($("#golatest").onclick = guard(async e => { e.preventDefault(); S.version = null; await viewCase(S.caseId); }));
    $("#run").onclick = guard(runCase);
    const tabEls = $$(".tab");
    const select = t => {
      S.tab = t.dataset.tab;
      tabEls.forEach(x => { const on = x === t; x.classList.toggle("on", on); x.setAttribute("aria-selected", on); x.tabIndex = on ? 0 : -1; });
      $("#pane").setAttribute("aria-labelledby", t.id);
      renderPane();
    };
    tabEls.forEach((t, i) => {
      t.onclick = () => select(t);
      t.onkeydown = e => {
        const n = tabEls.length, to = { ArrowRight: (i + 1) % n, ArrowLeft: (i - 1 + n) % n, Home: 0, End: n - 1 }[e.key];
        if (to === undefined) return;
        e.preventDefault(); tabEls[to].focus(); select(tabEls[to]);
      };
    });
    if (s) renderPane();
  }
  function kpis(s) {
    const m = s.summary, g = m.gold;
    const gate = s.gate.state;
    return `<div class="kpis">
      <div class="kpi"><div class="k">${m.fields_verified}/${m.fields_total}</div><div class="l">fields verified · critical ${m.critical_verified}/${m.critical_total}</div></div>
      <div class="kpi ${g ? (g.accuracy_pct >= 95 ? "ok" : "bad") : ""}"><div class="k">${g ? g.accuracy_pct + "%" : "—"}</div><div class="l">${g ? `accuracy vs hand-labelled gold (${g.matched}/${g.fields})` : "gold comparison n/a in gold mode"}</div></div>
      <div class="kpi"><div class="k">${m.metrics_computed}/${m.metrics_total}</div><div class="l">metrics computed by code</div></div>
      <div class="kpi ${m.tie_outs.fail ? "bad" : "ok"}"><div class="k">${m.tie_outs.pass}/${m.tie_outs.pass + m.tie_outs.fail}</div><div class="l">tie-outs pass</div></div>
      <div class="kpi"><div class="k">${m.policy_cleared}/${m.policy_total}</div><div class="l">policy checks cleared</div></div>
      <div class="kpi ${m.exceptions_open ? "bad" : "ok"}"><div class="k">${m.exceptions_open}</div><div class="l">open exceptions (${m.exceptions_open_high} high)</div></div>
      <div class="kpi ${gate === "withheld" ? "hu" : "ok"}"><div class="k">${{ withheld: "Withheld", ready_for_recommendation: "Ready", ready_with_breaches: "Ready*" }[gate]}${s.approval && s.approval.valid ? " ✓" : ""}</div><div class="l">${s.approval && s.approval.valid ? "approved by " + esc(s.approval.actor) : gate === "withheld" ? "conclusion blocked until resolved" : "for the approver's recommendation"}</div></div></div>`;
  }
  function tabs(s) {
    const open = s.exceptions.filter(x => x.state === "open").length;
    const T = [["exceptions", `Exceptions <span class="count">${open}<span class="sr"> open</span></span>`], ["fields", "Extracted fields"], ["calcs", "Calculations"], ["policy", "Policy & limits"], ["note", "IC note"], ["outputs", "Outputs"], ["audit", "Audit & versions"], ["pipeline", "Pipeline"]];
    return `<div class="tabs" role="tablist" aria-label="Appraisal sections">${T.map(([k, l]) => `<button class="tab ${S.tab === k ? "on" : ""}" role="tab" id="tab-${k}" aria-controls="pane" aria-selected="${S.tab === k}" tabindex="${S.tab === k ? 0 : -1}" data-tab="${k}">${l}</button>`).join("")}</div>`;
  }
  function banners(s) {
    const out = [], ls = s.llm_status;
    if (ls && ls.state === "degraded") out.push(`<div class="card banner warnbox" role="status"><b>LLM reader degraded.</b> ${esc(ls.detail || "Some LLM calls failed.")} Fields from the failed groups were handled by the code reader alone; they are not cross-checked by a second reader.</div>`);
    if (s.masked) out.push(`<div class="card banner" role="status"><b>Masked view.</b> Bank-internal inputs, limits and values derived from them are shown as ■■■ for your clearance (${esc((S.user && S.user.clearance) || "")}).</div>`);
    return out.join("");
  }
  function decisionBox(s) {
    const a = s.approval || {}, v = a.value || {}, d = (s.note && s.note.decision) || {};
    const pick = k => d[k] != null && d[k] !== "" ? d[k] : v[k];
    const tally = d.policy_tally || (s.summary && s.summary.policy) || {};
    const tallyText = typeof tally === "string" ? tally : Object.entries(tally).map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`).join(" · ");
    const amt = pick("amount"), dev = pick("deviation_ref"), cond = pick("conditions");
    return `<section class="card decision" aria-labelledby="dec-h" style="margin-top:12px"><div class="row" style="justify-content:space-between"><h2 id="dec-h" style="margin:0">Decision · approved</h2>
      <div class="row">${s.gate && s.gate.draft_policy ? `<span class="pill warn">approved under draft policy</span>` : ""}${s.gate && s.gate.state === "ready_with_breaches" ? `<span class="pill warn">approved with policy deviation</span>` : ""}</div></div>
      <div class="kv" style="margin-top:8px"><div>Outcome</div><div><b>${esc(OUTCOME[pick("outcome")] || pick("outcome") || "—")}</b></div>
      <div>Amount</div><div>${amt != null && amt !== "" ? esc(isNaN(Number(amt)) ? amt : "₹" + inr(amt) + " Cr") : "—"}</div>
      ${cond ? `<div>Conditions</div><div>${esc(cond)}</div>` : ""}${dev ? `<div>Deviation reference</div><div class="mono">${esc(dev)}</div>` : ""}
      <div>Approved by</div><div>${esc(pick("approver") || a.actor || "")} · ${esc(pick("at") || a.at || "")}</div>
      <div>Policy checks</div><div>${esc(tallyText || "—")}</div>
      <div>Recommendation</div><div>“${esc(pick("recommendation") || "")}”</div></div>
      <div class="small muted" style="margin-top:6px">Written by the approver; the system never recommends. Bound to note fingerprint <span class="mono">${esc(a.note_fingerprint || s.note_fingerprint || "")}</span> on v${s.version}.</div></section>`;
  }
  async function runCase() {
    const [mode, provider] = $("#mode").value.split("|");
    const r = await api(`/api/cases/${S.caseId}/runs`, { method: "POST", body: JSON.stringify(provider ? { mode, provider } : { mode }) });
    const box = $("#job");
    clearInterval(S.poll);
    S.poll = setInterval(guard(async () => {
      const j = await api("/api/jobs/" + r.job_id);
      box.innerHTML = `<div class="row" style="margin-top:8px">${pill(j.status)}<span>${esc(j.message || "")}</span></div><div class="progress" role="progressbar" aria-label="Appraisal progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${j.progress || 0}" style="margin-top:6px"><i style="width:${j.progress || 0}%"></i></div>`;
      if (j.status === "done" || j.status === "error") {
        clearInterval(S.poll);
        if (j.status === "done") { toast("Appraisal complete: new version generated"); S.version = null; S.tab = "exceptions"; await viewCase(S.caseId); }
        else toast(j.message, true);
      }
    }), 900);
  }

  // ------------------------------------------------------------------ panes
  function renderPane() {
    const p = $("#pane"), s = S.data.snapshot;
    ({ exceptions: paneExceptions, fields: paneFields, calcs: paneCalcs, policy: panePolicy, note: paneNote, outputs: paneOutputs, audit: paneAudit, pipeline: panePipeline }[S.tab])(p, s);
  }
  const keepPlace = () => { const p = $("#pane"); if (p) p.focus({ preventScroll: true }); };  // the page was rebuilt: keep keyboard users in place
  const isLatest = () => { const v = S.data.versions; return v.length && S.data.snapshot.version === v[v.length - 1].version; };

  function srcLink(key, label) { return `<a href="#" class="src" data-key="${esc(key)}">${esc(label)}</a>`; }
  function fieldCite(f) { return f.pdf_page ? srcLink(f.key, f.rhp_page ? "RHP p." + f.rhp_page : "PDF p." + f.pdf_page) : "—"; }
  function bindSources(root) {
    $$(".src", root).forEach(a => a.onclick = guard(async e => { e.preventDefault(); await showSource(a.dataset.key, a.dataset.page, a); }));
  }

  // ---- comments (fields, sections, exceptions); comments never create a version
  function threadBody(target, label) {
    const list = commentsFor(target), id = "cm-" + target.replace(/[^\w-]/g, "_");
    return `${list.map(c => `<div class="cmt"><b>${esc(c.actor)}</b> <span class="small muted">${esc(c.role)} · ${esc(c.at)}</span><div>${esc(c.text)}</div></div>`).join("") || `<div class="small muted">No comments yet.</div>`}
      ${can("comment.write") && isLatest() ? `<div class="cform">${field("Comment on " + label, `<textarea id="${id}"></textarea>`)}<div class="row"><button class="btn sm ghost" data-cpost="${esc(target)}" data-cid="${id}">Post comment<span class="sr"> on ${esc(label)}</span></button></div></div>` : ""}`;
  }
  function thread(target, label) {
    const n = commentsFor(target).length;
    return `<details class="cmts" data-target="${esc(target)}" ${S.openThread === target ? "open" : ""}><summary>Comments (${n})<span class="sr"> on ${esc(label)}</span></summary>${threadBody(target, label)}</details>`;
  }
  function bindComments(root) {
    $$("[data-cpost]", root).forEach(b => b.onclick = guard(async () => {
      const t = document.getElementById(b.dataset.cid), text = (t.value || "").trim();
      if (!text) throw new Error("Write a comment first");
      await api(`/api/cases/${S.caseId}/comments`, { method: "POST", body: JSON.stringify({ target: b.dataset.cpost, text }) });
      toast("Comment posted (logged in the audit trail)");
      S.openThread = b.dataset.cpost; await viewCase(S.caseId);
      const sum = document.querySelector(`details[data-target="${CSS.escape(b.dataset.cpost)}"] summary`) || document.querySelector(`[data-frow="${CSS.escape(b.dataset.cpost.replace(/^field:/, ""))}"][data-kind=comments]`);
      if (sum) sum.focus(); else keepPlace();
      S.openThread = null;
    }));
  }

  function excCard(x, s, readOnly) {
    const res = x.resolution;
    const act = x.state === "open" && !readOnly
      ? (can(needs(x)) ? form(x, s) : `<div class="waiting small">Waiting on the ${esc(ROLE_OF[needs(x)] || "role holding " + needs(x))}. Your role cannot act on this item.</div>`)
      : res ? `<div class="small" style="color:var(--ok)">Resolved by <b>${esc(res.actor)}</b> (${esc(res.role)}) at ${esc(res.at)} · ${esc(res.action)}${res.value != null ? " → " + esc(typeof res.value === "object" ? JSON.stringify(res.value) : res.value) : ""} · “${esc(res.reason)}”</div>` : "";
    return `<div class="exc ${x.state} ${x.severity}" id="x-${esc(x.id)}" role="group" aria-labelledby="t-${esc(x.id)}"><div class="exh">${pill(x.state)} ${pill(x.severity)} <span class="pill mute">${esc(x.type.replace(/_/g, " "))}</span> <b id="t-${esc(x.id)}">${esc(x.title)}</b> <span class="small muted mono">${esc(x.id)}</span>
        ${x.field && s.fields[x.field] && s.fields[x.field].pdf_page ? " · " + fieldCite(s.fields[x.field]) : ""}</div>
        <div class="exd">${esc(x.detail)}</div>${act}${thread("exception:" + x.id, x.title)}</div>`;
  }
  function rootLink(key, s) {
    const x = s.exceptions.find(e => e.state === "open" && (e.snapshot === key || (Array.isArray(e.needs_input) ? e.needs_input.includes(key) : e.needs_input === key)));
    if (x) return `<a href="#x-${esc(x.id)}">${esc(x.id)}</a>`;
    if (s.inputs && key in s.inputs) return "Bank position (Policy &amp; limits tab)";
    return "";
  }
  function paneExceptions(p, s) {
    const all = s.exceptions;
    if (!all.length) { p.innerHTML = `<p class="muted">No exceptions.</p>`; return; }
    const readOnly = !isLatest();
    const F = S.xfilter || "all";
    const waiting = all.filter(mine).length;
    const list = all.filter(x => F === "all" || (F === "mine" ? mine(x) : x.state === "open"));
    const blocked = x => Array.isArray(x.blocked_by) && x.blocked_by.length;
    const groups = {};
    list.filter(blocked).forEach(x => { const k = x.blocked_by.slice().sort().join(", "); (groups[k] = groups[k] || []).push(x); });
    const fbtn = (k, l) => `<button class="btn sm ${F === k ? "" : "ghost"}" data-xf="${k}" aria-pressed="${F === k}">${l}</button>`;
    p.innerHTML = `<div class="row filters" role="group" aria-label="Show exceptions">${fbtn("all", `All (${all.length})`)}${fbtn("mine", `Waiting on you (${waiting})`)}${fbtn("open", `Open (${all.filter(x => x.state === "open").length})`)}</div>
      <p class="small muted">Sorted by state and severity. High-severity items block the conclusion. Every decision needs a reason and is written to the hash-chained audit trail; the original extraction is never overwritten.</p>` +
      (list.filter(x => !blocked(x)).map(x => excCard(x, s, readOnly)).join("") || (F === "mine" ? `<p class="muted">Nothing is waiting on your role.</p>` : "")) +
      Object.entries(groups).map(([k, xs]) => {
        const roots = k.split(", "), open = xs.filter(x => x.state === "open").length;
        const links = roots.map(r => { const l = rootLink(r, s); return `<span class="mono">${esc(r)}</span>${l ? " (supply it via " + l + ")" : ""}`; }).join("; ");
        return `<div class="exc grp ${open ? "open medium" : "resolved"}" role="group" aria-label="Calculations blocked by ${esc(k)}"><div class="exh">${open ? pill("blocked", open + " blocked") : pill("resolved")} <b>Waiting for input: ${esc(k)}</b></div>
          <div class="exd">${xs.length} calculation(s) cannot run until ${links} ${roots.length > 1 ? "are" : "is"} supplied. They clear by themselves once the input exists; acknowledge one only if the input will never be available.</div>
          <details><summary>Show the ${xs.length} blocked calculation(s)</summary>${xs.map(x => excCard(x, s, readOnly)).join("")}</details></div>`;
      }).join("");
    bindSources(p); bindComments(p);
    $$("[data-xf]", p).forEach(b => b.onclick = () => { S.xfilter = b.dataset.xf; paneExceptions(p, s); const n = $(`[data-xf="${b.dataset.xf}"]`, p); if (n) n.focus(); });
    $$("[data-act]", p).forEach(b => b.onclick = guard(async () => submitDecision(b.dataset.x, b.dataset.act)));
  }
  function form(x, s) {
    const a = x.actions, id = esc(x.id);
    let ctl = "";
    const reason = field("Reason (required, at least 10 characters; goes to the audit trail)", `<textarea id="why-${id}"></textarea>`);
    const choices = (legend, html) => `<fieldset class="choices"><legend>${esc(legend)}</legend>${html}</fieldset>`;
    const btn = (act, label, cls = "") => `<button class="btn sm ${cls}" data-x="${id}" data-act="${act}">${esc(label)}</button>`;
    if (x.type === "source_conflict" || x.type === "reader_disagreement") {
      ctl = (x.candidates || []).map((c, i) => `<label class="opt"><input type="radio" name="c-${id}" value="${i}" ${i === 0 ? "checked" : ""}><span>${esc(c.label || c.reader)}: <b>${esc(x.unit === "INR Cr" ? "₹" + c.value + " Cr" : c.value)}</b>${c.retrieved_at ? ` · retrieved ${esc(c.retrieved_at)}` : ""}${c.pdf_page ? ` · PDF p.${c.pdf_page}` : ""}</span></label>`).join("") +
        (x.note ? `<div class="small" style="color:var(--ok)">${esc(x.note)}</div>` : "") + `<div class="small muted">Source hierarchy suggests the higher tier (RHP first), but the system never applies it silently.</div>`;
      return `<div class="resolve">${choices("Which value should be used?", ctl)}${reason}<div class="row">${btn("choose", "Confirm choice")}</div></div>`;
    }
    if (x.type === "policy_review") {
      ctl = (x.outcomes || []).map((o, i) => `<label class="opt"><input type="radio" name="o-${id}" value="${o}" ${o === "conditional" ? "checked" : ""}> ${esc(o)}</label>`).join("");
      return `<div class="resolve">${choices("Judgement call (reviewer role required)", ctl)}${reason}<div class="row">${btn("set_outcome", "Record outcome", "purple")}</div></div>`;
    }
    if (a.includes("supply_input") && x.needs_input) {
      const need = Array.isArray(x.needs_input) ? x.needs_input : [x.needs_input];
      ctl = need.map(n => field(words(n.replace(/_cr$/, "")) + " (₹ Cr)", `<input class="inp" inputmode="decimal" data-in="${esc(n)}" data-x="${id}">`)).join("");
      return `<div class="resolve"><div class="small">Bank-internal input (confidential). Enter from the Capital Market Exposure summary${can("input.edit") ? ", or set it later in <b>Bank position</b> on the Policy &amp; limits tab" : ""}.</div><div class="row fields">${ctl}</div>${reason}<div class="row">${btn("supply_input", "Supply input")}</div></div>`;
    }
    if (a.includes("update_snapshot")) {
      ctl = `<div class="row fields">${field("Value", `<input class="inp" id="sv-${id}">`)}${field("Source", `<input class="inp" id="ss-${id}" placeholder="e.g. NSE issue information">`)}${field("URL", `<input class="inp" type="url" id="su-${id}">`)}${field("Retrieved at (IST)", `<input class="inp" type="datetime-local" id="st-${id}">`)}</div>`;
      return `<div class="resolve">${ctl}${reason}<div class="row">${btn("update_snapshot", "Save snapshot with timestamp")}${a.includes("acknowledge") ? btn("acknowledge", "Acknowledge as is", "ghost") : ""}</div></div>`;
    }
    if (a.includes("correct") || a.includes("accept")) {
      const fsel = x.type === "tie_out" ? field("Field to correct", `<select id="fs-${id}">${(x.fields || []).map(f => `<option value="${esc(f)}">${esc(f)} = ${esc(s.fields[f] ? s.fields[f].value : "")}</option>`).join("")}</select>`) : "";
      ctl = `<div class="row fields">${fsel}${field("Corrected value", `<input class="inp" id="val-${id}">`)}${field("PDF page (optional)", `<input class="inp" id="pg-${id}" inputmode="numeric">`)}</div>`;
      return `<div class="resolve">${a.includes("correct") ? ctl : ""}${reason}<div class="row">${a.includes("accept") ? btn("accept", "Accept as extracted", "ghost") : ""}${a.includes("correct") ? btn("correct", "Save correction") : ""}${a.includes("acknowledge") ? btn("acknowledge", "Acknowledge", "ghost") : ""}${a.includes("not_applicable") ? btn("not_applicable", "Not applicable", "ghost") : ""}</div></div>`;
    }
    if (/breach/.test(x.type) || /^BR-/.test(x.id)) {
      return `<div class="resolve"><div class="small"><b>Policy breach.</b> Acknowledging records that a person has seen it; it never turns the check into a pass. Final approval will then need a deviation approval reference.</div>${reason}<div class="row">${btn("acknowledge", "Acknowledge breach")}</div></div>`;
    }
    return `<div class="resolve">${reason}<div class="row">${a.map(act => btn(act, words(act), act === "acknowledge" ? "ghost" : "")).join("")}</div></div>`;
  }
  async function submitDecision(id, act) {
    const x = S.data.snapshot.exceptions.find(e => e.id === id);
    const q = s => document.getElementById(s + id);
    const body = { exception_id: id, action: act, reason: (q("why-").value || "").trim() };
    if (act === "choose") body.candidate = Number((document.querySelector(`input[name="c-${CSS.escape(id)}"]:checked`) || {}).value);
    if (act === "set_outcome") body.value = (document.querySelector(`input[name="o-${CSS.escape(id)}"]:checked`) || {}).value;
    if (act === "correct") { body.value = q("val-").value; if (q("pg-").value) body.pdf_page = Number(q("pg-").value); if (q("fs-")) body.field = q("fs-").value; }
    if (act === "supply_input") { body.value = {}; $$(`[data-x="${CSS.escape(id)}"][data-in]`).forEach(i => body.value[i.dataset.in] = i.value); }
    if (act === "update_snapshot") { const t = q("st-").value; body.value = { value: q("sv-").value, source: q("ss-").value, url: q("su-").value, retrieved_at: t ? t + ":00+05:30" : "" }; }
    const r = await api(`/api/cases/${S.caseId}/decisions`, { method: "POST", body: JSON.stringify(body) });
    toast(`Saved · regenerated as v${r.version} · ${r.summary.exceptions_open} open`);
    S.version = null; await viewCase(S.caseId);
    keepPlace();
  }

  function paneFields(p, s) {
    const groups = {};
    Object.values(s.fields).forEach(f => (groups[f.group] = groups[f.group] || []).push(f));
    const live = isLatest();
    const challenged = k => s.exceptions.find(x => x.id === "CHL-" + k && x.state === "open");
    const actions = f => {
      const n = commentsFor("field:" + f.key).length, out = [];
      if (challenged(f.key)) out.push(`<a href="#" class="small" data-goexc="CHL-${esc(f.key)}">challenged</a>`);
      else if (live && can("field.challenge")) out.push(`<button class="btn sm ghost" data-frow="${esc(f.key)}" data-kind="challenge">Challenge<span class="sr"> ${esc(f.label)}</span></button>`);
      out.push(`<button class="btn sm ghost" data-frow="${esc(f.key)}" data-kind="comments" aria-expanded="false">Comments (${n})<span class="sr"> on ${esc(f.label)}</span></button>`);
      return out.join(" ");
    };
    let h = `<p class="small muted">Each value carries its page and a verbatim excerpt. “Verified” means the excerpt was found on the cited page and the value inside it, and every context check passed. Click a page to see it, with the value highlighted.${can("field.challenge") ? " If you disagree with a value, <b>Challenge</b> it: that raises an exception the analyst must correct or accept, with a reason." : ""}</p>`;
    for (const [g, list] of Object.entries(groups)) {
      h += `<h3>${esc(g)}</h3><div class="tw"><table><tr><th scope="col">Field</th><th scope="col">Value</th><th scope="col">Period</th><th scope="col">Source</th><th scope="col">Readers</th><th scope="col">Confidence</th><th scope="col">Status</th><th scope="col">Review</th></tr>` +
        list.map(f => `<tr data-fkey="${esc(f.key)}"><td>${esc(f.label)}${f.critical ? ' <span class="pill mute">critical</span>' : ""}</td><td class="num">${f.original && f.original.value !== f.value ? `<s class="muted">${esc(withUnit(f.original.value, f.unit))}</s> ` : ""}${esc(withUnit(f.value, f.unit))}</td><td>${esc(f.period)}</td><td>${fieldCite(f)}</td>
          <td class="small">${esc(agreeText(f))}</td><td>${esc(f.confidence || "")}${f.score != null ? ` <span class="small muted">${f.score}</span>` : ""}</td><td>${pill(f.status)}</td><td class="acts">${actions(f)}</td></tr>`).join("") + `</table></div>`;
    }
    h += `<h3>Market data snapshots (outside the RHP)</h3><div class="tw"><table><tr><th scope="col">Input</th><th scope="col">Value</th><th scope="col">Source</th><th scope="col">Tier</th><th scope="col">Retrieved</th><th scope="col">Freshness</th></tr>` +
      s.snapshots.map(x => `<tr><td>${esc(x.label)}</td><td class="num">${esc(withUnit(x.value, x.unit))}</td><td>${x.url && /^https?:\/\//i.test(x.url) ? `<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${esc(x.source)}</a>` : esc(x.source)}</td><td>${esc(x.tier)}</td><td>${esc(x.retrieved_at)}${x.retrieved_precision === "date" ? ' <span class="pill warn">time not recorded</span>' : ""}</td><td>${pill(x.freshness)}</td></tr>`).join("") + `</table></div>`;
    if (s.as_of) h += `<p class="small muted">Freshness is measured against the appraisal date ${esc(typeof s.as_of === "object" ? (s.as_of.date || s.as_of.value || JSON.stringify(s.as_of)) : s.as_of)}.</p>`;
    p.innerHTML = h; bindSources(p);
    $$("[data-goexc]", p).forEach(a => a.onclick = e => { e.preventDefault(); S.tab = "exceptions"; renderCase(); const t = document.getElementById("x-" + a.dataset.goexc); if (t) { t.tabIndex = -1; t.scrollIntoView(); t.focus({ preventScroll: true }); } });
    $$("[data-frow]", p).forEach(b => b.onclick = () => fieldRow(b, s));
    if (S.openThread && S.openThread.startsWith("field:")) { const b = $(`[data-frow="${CSS.escape(S.openThread.slice(6))}"][data-kind=comments]`, p); if (b) fieldRow(b, s); }
  }
  // Inline row under a field: either a challenge form or the comment thread.
  function fieldRow(b, s) {
    const tr = b.closest("tr"), key = b.dataset.frow, kind = b.dataset.kind, f = s.fields[key];
    const next = tr.nextElementSibling, wasSame = next && next.classList.contains("frow") && next.dataset.kind === kind;
    if (next && next.classList.contains("frow")) next.remove();
    $$(`[data-frow="${CSS.escape(key)}"]`, tr).forEach(x => x.setAttribute("aria-expanded", "false"));
    if (wasSame) { b.focus(); return; }
    const row = document.createElement("tr"); row.className = "frow"; row.dataset.kind = kind;
    const td = document.createElement("td"); td.colSpan = tr.children.length; row.appendChild(td);
    if (kind === "challenge") {
      const id = "chl-" + key.replace(/[^\w-]/g, "_");
      td.innerHTML = `<div class="resolve"><div class="small">Challenge <b>${esc(f.label)}</b> = ${esc(withUnit(f.value, f.unit))}. This opens a high-severity exception (CHL-${esc(key)}); the conclusion stays withheld until it is corrected or accepted with a reason.</div>
        ${field("Why do you doubt this value? (required, at least 10 characters; goes to the audit trail)", `<textarea id="${id}"></textarea>`)}
        <div class="row"><button class="btn sm purple" data-chlgo>Raise challenge</button><button class="btn sm ghost" data-chlno>Cancel</button></div></div>`;
      tr.after(row); b.setAttribute("aria-expanded", "true"); $("#" + id).focus();
      $("[data-chlno]", row).onclick = () => { row.remove(); b.setAttribute("aria-expanded", "false"); b.focus(); };
      $("[data-chlgo]", row).onclick = guard(async () => {
        const reason = ($("#" + id).value || "").trim();
        const r = await api(`/api/cases/${S.caseId}/fields/${encodeURIComponent(key)}/challenge`, { method: "POST", body: JSON.stringify({ reason }) });
        toast(`Challenge raised · regenerated as v${r.version}${r.summary ? " · " + r.summary.exceptions_open + " open" : ""}`);
        S.version = null; await viewCase(S.caseId); keepPlace();
      });
    } else {
      td.innerHTML = `<div class="cmts open">${threadBody("field:" + key, f.label)}</div>`;
      tr.after(row); b.setAttribute("aria-expanded", "true"); bindComments(row);
      const t = $("textarea", row); if (t && !S.openThread) t.focus();
    }
  }
  const agreeText = f => ({ agree: "code + LLM agree", disagree: "readers disagree", single: "one reader only", human: "hand-labelled", single_reader_mode: "code reader" }[f.agreement] || f.agreement || "");

  function paneCalcs(p, s) {
    const cats = {};
    Object.values(s.metrics).forEach(m => (cats[m.category || "other"] = cats[m.category || "other"] || []).push(m));
    let h = `<p class="small muted">Computed by deterministic code in exact decimal arithmetic on unrounded inputs; rounding is for display only. The LLM never does arithmetic. Each formula is written into the Excel Working as a live formula.</p>`;
    for (const [c, list] of Object.entries(cats)) {
      h += `<h3>${esc(c.replace(/_/g, " "))}</h3><div class="tw"><table><tr><th scope="col">Metric</th><th scope="col">Result</th><th scope="col">Status</th><th scope="col">Formula</th><th scope="col">Inputs (with source)</th></tr>` + list.map(m => `<tr><td>${esc(m.label)}<div class="small muted mono">${esc(m.id)}</div></td>
        <td class="num"><b>${m.value != null ? esc(m.value_display) : "—"}</b></td><td>${pill(m.status)}${m.detail ? `<div class="small muted">${esc(m.detail)}</div>` : ""}</td><td class="mono small">${esc(m.formula)}</td>
        <td>${(m.inputs || []).map(i => `<span class="chip ${i.kind === "metric" ? "calc" : ""}">${esc(i.name)} = ${esc(i.value == null ? "—" : i.value)}${i.ref && i.ref.pdf_page ? " · " + srcLink(i.name, i.ref.rhp_page ? "p." + i.ref.rhp_page : "pdf " + i.ref.pdf_page) : i.ref && i.ref.source ? " · " + esc(i.ref.source).slice(0, 40) : ""}</span>`).join(" ")}</td></tr>`).join("") + `</table></div>`;
    }
    h += `<h3>Tie-outs (arithmetic identities inside the RHP)</h3><div class="tw"><table><tr><th scope="col">Check</th><th scope="col">Result</th><th scope="col">Detail</th></tr>${s.tie_outs.map(t => `<tr><td>${esc(t.label)}</td><td>${pill(t.status)}</td><td class="mono small">${esc(t.detail)}</td></tr>`).join("")}</table></div>`;
    h += `<h3>Cross-source checks</h3><div class="tw"><table><tr><th scope="col">Check</th><th scope="col">Result</th><th scope="col">Detail</th></tr>${s.cross_source.map(c => `<tr><td>${esc(c.label)}</td><td>${pill(c.status)}</td><td class="small">${esc(c.detail)}</td></tr>`).join("")}</table></div>`;
    h += `<h3>Engine signals</h3><div class="tw"><table><tr><th scope="col">Signal</th><th scope="col">Severity</th><th scope="col">Text</th></tr>${s.signals.filter(x => x.fired).map(x => `<tr><td class="mono small">${esc(x.id)}</td><td>${pill(x.severity)}</td><td>${esc(x.text)}</td></tr>`).join("") || "<tr><td colspan=3>None fired</td></tr>"}</table></div>`;
    p.innerHTML = h; bindSources(p);
  }

  function panePolicy(p, s) {
    const P = s.policy;
    let h = bankPosition(s) + `<h3>Investment Policy checks</h3><p class="small muted">Policy ${esc(P.version)} (${esc(P.status)})${s.gate && s.gate.draft_policy ? ` <span class="pill warn">draft policy</span>` : ""}. Source: ${esc(P.source)}. Outcomes: pass, fail, conditional, manual review, pending, monitor, not applicable. A missing input is <b>pending</b>, never pass.</p>
      <div class="tw"><table><tr><th scope="col">Rule</th><th scope="col">Clause</th><th scope="col">Threshold</th><th scope="col">Actual</th><th scope="col">Status</th><th scope="col">Detail</th></tr>${P.rules.map(r => `<tr><td><b>${esc(r.label)}</b><div class="small muted mono">${esc(r.id)}</div></td><td class="small">${esc(r.bank_clause || "unmapped")}<div class="muted">${esc(r.clause || "")}</div></td>
      <td class="small">${esc(r.threshold)}</td><td class="small">${esc(r.actual)}</td><td>${pill(r.status)}${r.reviewer_note ? `<div class="small">${esc(r.reviewer_note)}</div>` : ""}</td><td class="small">${esc(r.detail)}</td></tr>`).join("")}</table></div>
      <h3>Limits: utilisation and headroom</h3><div class="tw"><table><tr><th scope="col">Limit</th><th scope="col">Limit ₹ Cr</th><th scope="col">Used</th><th scope="col">Proposed</th><th scope="col">After</th><th scope="col">Headroom</th><th scope="col">Utilisation</th><th scope="col">Status</th></tr>
      ${P.limits.map(l => `<tr><td>${esc(l.label)}</td><td class="num">${esc(inr(l.limit))}</td><td class="num">${esc(inr(l.used))}</td><td class="num">${esc(inr(l.proposed))}</td><td class="num">${esc(inr(l.after))}</td><td class="num">${esc(inr(l.headroom))}</td>
      <td>${typeof l.utilisation_pct === "number" ? `<div class="bar ${l.utilisation_pct > 90 ? "hot" : ""}"><i style="width:${Math.min(100, l.utilisation_pct)}%"></i></div><span class="small">${inr(l.utilisation_pct)}%</span>` : "—"}</td><td>${pill(l.status)}<div class="small muted">${esc(l.status === "pending" ? l.detail : "")}</div></td></tr>`).join("")}</table></div>
      ${P.uncertain && P.uncertain.length ? `<div class="card" style="margin-top:12px;background:var(--hubg)"><b>Policy version uncertain.</b> ${esc(P.uncertain.join("; "))}${P.uncertain_acknowledged ? ` · acknowledged by ${esc(P.uncertain_acknowledged.actor)}: “${esc(P.uncertain_acknowledged.reason)}”` : ""}</div>` : ""}
      <h3>Policy as code</h3><pre class="code" id="polyaml">loading…</pre>`;
    p.innerHTML = h;
    bindBankPosition(p, s);
    if (!can("config.read")) { const el = $("#polyaml"); if (el) el.textContent = "The policy configuration file is shown to roles with the config.read permission. The thresholds in use are in the table above."; return; }
    api("/api/config/" + S.caseId).then(c => { const el = $("#polyaml"); if (el) el.textContent = c.policy_yaml; }).catch(() => { const el = $("#polyaml"); if (el) el.textContent = "Not available for your role."; });
  }
  // Bank position: the proposed bid and the CME-summary inputs the policy is tested on.
  function bankPosition(s) {
    const I = s.inputs || {}, keys = Object.keys(I);
    if (!keys.length) return "";
    const M = s.metrics || {}, mv = k => M[k] && M[k].value != null ? M[k].value : null;
    const show = v => v == null || v === "" ? "—" : v === "■■■" || isNaN(Number(v)) ? esc(v) : "₹" + inr(v) + " Cr";
    const tested = mv("proposed_amount_cr"), maxBid = mv("max_bid_cr");
    const editable = can("input.edit") && isLatest() && !s.masked;
    return `<section class="card" aria-labelledby="bp-h"><h3 id="bp-h" style="margin-top:0">Bank position</h3>
      <p class="small muted">The proposed bid and the bank-internal inputs (Capital Market Exposure summary) that the policy checks and limits are tested on. Confidential: masked below that clearance. ${tested != null ? `Policy is currently tested at <b>${show(tested)}</b> (whole lots at the cap price)${maxBid != null ? `; the 1% holding cap allows up to <b>${show(maxBid)}</b>` : ""}. The approver can only approve this tested amount.` : ""}</p>
      <div class="tw"><table><tr><th scope="col">Input</th><th scope="col">Value</th><th scope="col">Set by</th><th scope="col">Reason</th></tr>${keys.map(k => { const v = I[k] || {};
        return `<tr><td>${esc(words(k.replace(/_cr$/, "")))}</td><td class="num">${show(v.value)}</td><td class="small">${esc(v.actor || v.source || "")}${v.at ? ` · ${esc(v.at)}` : ""}</td><td class="small">${esc(v.reason || "")}</td></tr>`; }).join("")}</table></div>
      ${editable ? `<form id="bpf" class="resolve" style="margin-top:10px"><div class="row fields">${field("Input", `<select name="key">${keys.map(k => `<option value="${esc(k)}">${esc(words(k.replace(/_cr$/, "")))} (₹ Cr)</option>`).join("")}</select>`)}${field("New value (₹ Cr)", `<input class="inp" name="value" inputmode="decimal" required>`)}</div>
        ${field("Reason (required, at least 10 characters; goes to the audit trail)", `<textarea name="reason" required></textarea>`)}<div class="row"><button class="btn sm">Save and recompute</button><span class="small muted">Creates a new version. Section approvals that depend on it re-open.</span></div></form>` : ""}</section>`;
  }
  function bindBankPosition(p, s) {
    const f = $("#bpf", p); if (!f) return;
    const E = n => f.elements[n];
    const pre = () => { const v = (s.inputs[E("key").value] || {}).value; E("value").value = v == null || v === "■■■" ? "" : v; };
    E("key").onchange = pre; pre();
    f.onsubmit = guard(async e => {
      e.preventDefault();
      const r = await api(`/api/cases/${S.caseId}/inputs`, { method: "POST", body: JSON.stringify({ key: E("key").value, value: E("value").value.trim(), reason: E("reason").value.trim() }) });
      toast(`Saved · regenerated as v${r.version}${r.summary ? " · " + r.summary.exceptions_open + " open" : ""}`);
      S.version = null; await viewCase(S.caseId); keepPlace();
    });
  }

  function lineHtml(l, s) {
    const tag = { fact: "Fact", calc: "Calc", system: "System", ai: "AI", human: "Human" }[l.kind];
    const refs = (l.refs || []).filter(r => r && (r.type === "field" || r.type === "snapshot")).map(r => r.type === "field" && r.pdf_page ? `<a href="#" class="src" data-key="${esc(r.key)}" data-page="${r.pdf_page}">${r.rhp_page ? "RHP p." + esc(r.rhp_page) : "PDF p." + r.pdf_page}</a>` : r.type === "field" && s.fields[r.key] ? fieldCite(s.fields[r.key]) : r.type === "snapshot" ? esc((r.source || "").split("(")[0] + " · " + (r.retrieved_at || "")) : "").filter(Boolean);
    return `<div class="line">${l.label ? `<b>${esc(l.label)}:</b> ` : ""}${esc(l.text)} <span class="tg ${l.kind}">${tag}${l.model ? " · " + esc(l.model) : ""}</span>${refs.length ? ` <span class="small">${refs.join(" · ")}</span>` : ""}</div>`;
  }
  function paneNote(p, s) {
    const N = s.note, readOnly = !isLatest();
    let h = (s.approval && s.approval.valid ? `<p class="small">Approved: the decision is shown at the top of the page and first in the Word and PDF note.</p>` : "") + `<p class="small muted">Every line is labelled: <span class="tg fact">Fact</span> extracted with its source, <span class="tg calc">Calc</span> system calculation, <span class="tg system">System</span> template text written by code from verified values, <span class="tg ai">AI</span> AI-written and number-guarded, <span class="tg human">Human</span> written by a person. An approval binds to the section's content fingerprint: any later change re-opens it.</p>`;
    for (const sec of N.sections) {
      const ap = sec.approval || {};
      h += `<div class="note-sec"><div class="sh"><h3 style="margin:0">${esc(sec.title)}</h3><div class="row">${pill(ap.state === "approved" ? "approved" : ap.state === "changed_since_approval" ? "changed_since_approval" : "pending", ap.state)}${ap.by ? `<span class="small muted">${esc(ap.by)} · ${esc(ap.at)}</span>` : ""}
        ${!sec.human_only && ap.state !== "approved" && can("section.approve") && !readOnly ? `<button class="btn sm purple" data-approve="${esc(sec.id)}" data-fp="${esc(sec.fingerprint)}">Approve section<span class="sr">: ${esc(sec.title)}</span></button>` : ""}<span class="small muted mono">#${esc(sec.fingerprint)}</span></div></div>
        ${(sec.lines || []).map(l => lineHtml(l, s)).join("")}
        ${(sec.tables || []).map(t => `<div class="small" style="margin-top:8px"><b>${esc(t.title)}</b> <span class="tg ${t.kind}">${esc(t.kind)}</span></div><div class="tw"><table><tr>${t.columns.map(c => `<th scope="col">${esc(c)}</th>`).join("")}</tr>${t.rows.map(r => `<tr>${r.map(c => `<td class="small">${esc(c)}</td>`).join("")}</tr>`).join("")}</table></div>`).join("")}
        ${sec.id === "recommendation" ? finalForm(s, readOnly) : thread("section:" + sec.id, sec.title)}</div>`;
    }
    p.innerHTML = h; bindSources(p); bindComments(p);
    $$("[data-approve]", p).forEach(b => b.onclick = guard(async () => {
      const r = await api(`/api/cases/${S.caseId}/sections/${b.dataset.approve}/approve`, { method: "POST", body: JSON.stringify({ fingerprint: b.dataset.fp }) });
      toast("Section approved · v" + r.version); await viewCase(S.caseId); keepPlace();
    }));
    const f = $("#final");
    if (f) f.onsubmit = guard(async e => {
      e.preventDefault();
      const E = n => f.elements[n], body = { recommendation: E("reco").value, amount: E("amount").value.trim(), conditions: E("cond").value, outcome: E("outcome").value, note_fingerprint: s.note_fingerprint };
      if (E("devref")) body.deviation_ref = E("devref").value.trim();
      const r = await api(`/api/cases/${S.caseId}/approve`, { method: "POST", body: JSON.stringify(body) });
      toast("Final approval recorded · v" + r.version); await viewCase(S.caseId); keepPlace();
    });
  }
  function finalForm(s, readOnly) {
    if (s.approval && s.approval.valid) return "";
    if (!can("case.approve") || readOnly) return `<div class="small muted" style="margin-top:8px">Final approval: approver role only, after all sections are approved and the conclusion gate is open. Maker-checker applies.</div>`;
    const blocked = s.gate.state === "withheld", breaches = s.gate.state === "ready_with_breaches";
    const m = (s.metrics || {}).proposed_amount_cr, tested = m && m.value != null && m.value !== "■■■" ? String(m.value) : "";
    return `<form id="final" class="resolve" style="margin-top:10px"><b>Approver's recommendation</b>${blocked ? `<div class="small" style="color:var(--bad)">${esc(s.gate.text)}</div>` : ""}
      ${s.gate.draft_policy ? `<div class="small"><span class="pill warn">draft policy</span> The policy version is not approved; the note will be stamped “approved under draft policy”.</div>` : ""}
      ${field("Outcome", `<select name="outcome">${Object.entries(OUTCOME).map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join("")}</select>`)}
      ${field("Recommendation in your words (the system never writes this)", `<textarea name="reco"></textarea>`)}<div class="row fields">${field("Amount (₹ Cr): the amount the policy was tested at", `<input class="inp" name="amount" inputmode="decimal" ${tested ? `value="${esc(tested)}" readonly aria-describedby="amt-h"` : ""}>`)}${field("Conditions", `<input class="inp" name="cond">`)}</div>
      ${tested ? `<div class="small muted" id="amt-h">Policy checks and limits were tested at ₹${esc(inr(tested))} Cr (whole lots at the cap price). To approve a different amount, the analyst changes the proposed bid in <b>Bank position</b> first, so every check is re-run on it.</div>` : ""}
      ${breaches ? field("Deviation approval reference (required: this note has acknowledged policy breaches)", `<input class="inp" name="devref" required minlength="5">`) : ""}
      <div class="row"><button class="btn purple" ${blocked ? "disabled" : ""}>Approve note v${s.version}</button><span class="small muted mono">note fingerprint ${esc(s.note_fingerprint)}</span></div></form>`;
  }

  function paneOutputs(p, s) {
    const items = [["working.xlsx", "IPO Working (Excel)", "Inputs with sources, live formulas over named cells, engine parity column, tie-outs, policy, limits, exceptions, lineage."],
      ["icnote.docx", "IC note (Word)", "Each line labelled Fact / Calc / System / AI / Human with source and page."], ["icnote.pdf", "IC note (PDF)", "Same note model, rendered to PDF."],
      ["exceptions.csv", "Exception report (CSV)", "Missing, conflicting, stale, unsupported, low-confidence, breaches, with decisions."], ["audit.csv", "Audit trail (CSV)", "Hash-chained events: who, what, before/after, reason, version."],
      ["audit.json", "Audit trail (JSON)", ""], ["lineage.json", "Lineage (JSON)", "Metric → inputs → fields → pages."], ["snapshot.json", "Version snapshot (JSON)", "Everything in this version; its SHA-256 is in the audit trail."]];
    p.innerHTML = `<p class="small muted">All outputs are generated from version v${s.version} (snapshot <span class="mono">${esc(s.snapshot_sha256.slice(0, 16))}…</span>). Downloads are logged.</p><div class="grid g4">` +
      items.map(([k, t, d]) => `<div class="card"><b>${esc(t)}</b><p class="small muted">${esc(d)}</p><button class="btn sm" data-dl="${k}">Download<span class="sr"> ${esc(t)}</span></button></div>`).join("") + `</div>`;
    $$("[data-dl]", p).forEach(b => b.onclick = guard(async () => {
      const r = await blob(`/api/cases/${S.caseId}/export/${b.dataset.dl}?version=${s.version}`);
      const a = document.createElement("a"); a.href = URL.createObjectURL(r.blob); a.download = r.name; document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    }));
  }

  async function paneAudit(p, s) {
    const [events, verify] = await Promise.all([api(`/api/cases/${S.caseId}/audit`), can("audit.verify") ? api("/api/audit/verify").catch(e => ({ unavailable: e.message })) : Promise.resolve({ unavailable: "needs the audit.verify permission; internal audit verifies the chain" })]);
    if (S.tab !== "audit" || !p.isConnected) return;  // the user moved on while this was loading
    const V = S.data.versions;
    const chain = verify.unavailable ? `<div class="card"><b>Hash chain</b><div class="small muted">Verification is not available to your role (${esc(verify.unavailable)}).</div></div>`
      : `<div class="card"><b>Hash chain</b> ${verify.ok ? pill("ok", "intact") : pill("fail", "BROKEN")}<div class="small muted">${verify.events} events · head <span class="mono">${esc((verify.head || "").slice(0, 20))}…</span>${verify.mode ? " · " + esc(verify.mode === "hmac" ? "HMAC-SHA256 (keyed)" : "SHA-256 (unkeyed, development)") : ""}${verify.versions_checked != null ? " · " + verify.versions_checked + " version snapshots re-hashed" : ""}${verify.ok ? "" : verify.broken_at_seq != null ? " · broken at seq " + verify.broken_at_seq : ""}</div>
      ${verify.problems && verify.problems.length ? `<ul class="small" style="color:var(--bad)">${verify.problems.slice(0, 8).map(x => `<li>${esc(typeof x === "string" ? x : JSON.stringify(x))}</li>`).join("")}</ul>` : ""}
      <div class="small muted">Audit and decision tables reject UPDATE and DELETE at the database level; each event hashes the previous one.</div></div>`;
    p.innerHTML = `${cycleTime(events)}<div class="grid g2">${chain}
      <div class="card"><b>Compare versions</b><div class="row" style="margin-top:6px"><select id="da" aria-label="From version">${V.map(v => `<option>${v.version}</option>`).join("")}</select> → <select id="db" aria-label="To version">${V.map((v, i) => `<option ${i === V.length - 1 ? "selected" : ""}>${v.version}</option>`).join("")}</select><button class="btn sm" id="diff">Diff</button></div><div id="diffout" class="small" role="status"></div></div></div>
      <h3>Versions</h3><div class="tw"><table><tr><th scope="col">v</th><th scope="col">Created</th><th scope="col">By</th><th scope="col">Trigger</th><th scope="col">Decisions</th><th scope="col">Open exc.</th><th scope="col">Conclusion</th><th scope="col">SHA-256</th></tr>${V.slice().reverse().map(v => `<tr><td>v${v.version}</td><td class="small">${esc(v.created_at)}</td><td>${esc(v.created_by)}</td><td class="small">${esc(v.trigger)}</td><td>${v.decisions}</td><td>${v.open_exceptions}</td><td>${pill(v.conclusion)}</td><td class="mono small">${esc(v.sha256.slice(0, 16))}…</td></tr>`).join("")}</table></div>
      <h3>Audit events</h3><div class="tw"><table><tr><th scope="col">#</th><th scope="col">Time (UTC)</th><th scope="col">Actor</th><th scope="col">Action</th><th scope="col">Target</th><th scope="col">Before</th><th scope="col">After</th><th scope="col">Reason</th><th scope="col">v</th></tr>${events.slice().reverse().map(e => `<tr><td>${e.seq}</td><td class="small mono">${esc(e.ts)}</td><td>${esc(e.actor)}<div class="small muted">${esc(e.role)}</div></td><td>${esc(e.action)}</td><td class="small">${esc(e.target)}</td><td class="small">${esc((e.before || "").slice(0, 80))}</td><td class="small">${esc((e.after || "").slice(0, 120))}</td><td class="small">${esc(e.reason)}</td><td>${e.version ?? ""}</td></tr>`).join("")}</table></div>`;
    $("#diff").onclick = guard(async () => {
      const d = await api(`/api/cases/${S.caseId}/versions/diff?a=${$("#da").value}&b=${$("#db").value}`);
      const part = (t, arr, f) => arr.length ? `<div style="margin-top:6px"><b>${t}</b><ul>${arr.map(f).join("")}</ul></div>` : "";
      $("#diffout").innerHTML = part("Fields", d.fields, x => `<li>${esc(x.key)}: ${esc(x.from.join(" / "))} → ${esc(x.to.join(" / "))}</li>`) + part("Metrics", d.metrics, x => `<li>${esc(x.id)}: ${esc(x.from.join(" / "))} → ${esc(x.to.join(" / "))}</li>`) +
        part("Policy", d.policy, x => `<li>${esc(x.id)}: ${esc(x.from)} → ${esc(x.to)}</li>`) + part("Exceptions", d.exceptions, x => `<li>${esc(x.id)}: ${esc(x.from || "—")} → ${esc(x.to)}</li>`) +
        (d.sections.length ? `<div><b>Note sections changed:</b> ${esc(d.sections.join(", "))}</div>` : "") || "No differences.";
    });
  }

  // Cycle time from the audit trail (elapsed time between recorded actions, not hands-on effort).
  const NOT_HUMAN = new Set(["export", "version_generated", "case_registered", "document_registered", "extraction_completed", "login", "login_failed"]);
  function cycleTime(events) {
    const rev = events.slice().reverse();
    const start = rev.find(e => e.action === "extraction_started") || rev.find(e => e.action === "extraction_completed");
    if (!start) return "";
    const ev = events.filter(e => e.seq >= start.seq), t = e => e ? Date.parse(e.ts) : null, t0 = t(start);
    const last = f => ev.filter(f).pop(), first = f => ev.find(f);
    const human = ev.filter(e => e.actor !== "system" && !NOT_HUMAN.has(e.action));
    const draft = first(e => e.action === "version_generated");
    const ms = [["Run started", start, "system"], ["First draft generated", draft], ["First human action", human[0]],
      ["Last exception resolved", last(e => /^exception_/.test(e.action))], ["Last section approved", last(e => e.action === "section_approved")], ["Final approval", last(e => e.action === "final_approval")]];
    const roles = {};
    human.forEach(e => { const r = roles[e.role] = roles[e.role] || { n: 0, a: e, b: e, kinds: {} }; r.n++; r.b = e; r.kinds[e.action] = (r.kinds[e.action] || 0) + 1; });
    return `<section class="card" aria-labelledby="ct-h" style="margin-bottom:14px"><h3 id="ct-h" style="margin-top:0">Cycle time (this cycle, from the audit trail)</h3>
      <p class="small muted">Elapsed time since the run started, from timestamps in the hash-chained audit trail. This is calendar time between recorded actions, not hands-on effort: reading and thinking time is not logged. ${human.length} human action(s) so far.</p>
      <div class="grid g2"><div class="tw"><table><tr><th scope="col">Milestone</th><th scope="col">When (UTC)</th><th scope="col">Since run start</th></tr>${ms.map(([l, e]) => `<tr><td>${esc(l)}</td><td class="small mono">${e ? esc(e.ts) : "—"}</td><td class="num">${e ? fmtDur(t(e) - t0) : "not yet"}</td></tr>`).join("")}</table></div>
      <div class="tw"><table><tr><th scope="col">Role</th><th scope="col">Actions</th><th scope="col">First → last action</th><th scope="col">What</th></tr>${Object.entries(roles).map(([r, x]) => `<tr><td>${esc(r)}</td><td class="num">${x.n}</td><td class="num">${fmtDur(t(x.b) - t(x.a))}</td><td class="small">${esc(Object.entries(x.kinds).map(([k, n]) => `${n} × ${k.replace(/_/g, " ")}`).join(", "))}</td></tr>`).join("") || `<tr><td colspan="4" class="small muted">No human actions yet.</td></tr>`}</table></div></div></section>`;
  }

  function panePipeline(p, s) {
    const t = s.timings || {}, d = s.document || {};
    const ls = s.llm_status;
    p.innerHTML = `<div class="grid g2"><div class="card"><b>Run</b><div class="kv" style="margin-top:8px"><div>Mode</div><div>${esc(s.mode)}${s.model ? " · " + esc(s.model) : ""}</div>
      ${ls ? `<div>LLM status</div><div>${pill(ls.state === "ok" ? "ok" : ls.state === "degraded" ? "error" : "skipped", ls.state)}${ls.detail ? ` <span class="small">${esc(ls.detail)}</span>` : ""}</div>` : ""}<div>Computed</div><div>${esc(s.computed_at)}</div>
      <div>Extraction</div><div>${inr((t.extract_total_ms || 0) / 1000, 2)} s (pattern ${t.pattern_reader_ms ?? "—"} ms${t.llm_reader_ms ? ", LLM " + inr(t.llm_reader_ms / 1000, 1) + " s" : ""}, outlines ${t.outline_reader_ms ?? "—"} ms)</div>
      <div>Validate → note</div><div>${t.compute_ms} ms</div><div>Snapshot</div><div class="mono">${esc(s.snapshot_sha256)}</div><div>Config</div><div class="mono small">${esc(JSON.stringify(s.registry.versions))}</div>
      <div>Config SHA-256</div><div class="mono small">${esc(s.registry.config_sha256)}</div></div></div>
      <div class="card"><b>Document</b><div class="kv" style="margin-top:8px"><div>File</div><div>${esc(d.file_name)}</div><div>Type · tier</div><div>${esc(d.doc_type)} · ${esc(d.tier)}</div><div>Version date</div><div>${esc(d.version_date)}</div><div>Owner</div><div>${esc(d.source_owner)}</div>
      <div>Confidentiality</div><div>${esc(d.confidentiality)}</div><div>Pages</div><div>${esc(d.page_count)} (printed offset ${esc(d.page_offset)})</div><div>OCR</div><div>${esc(d.ocr_engine || "not installed")}${d.needs_ocr_unavailable && d.needs_ocr_unavailable.length ? " · image-only pages " + esc(d.needs_ocr_unavailable.join(", ")) : ""}</div><div>Ingested</div><div>${esc(d.ingested_at)}</div></div></div></div>
      ${s.llm_log && s.llm_log.length ? `<h3>LLM calls (routed pages, PII masked)</h3><div class="tw"><table><tr><th scope="col">Group</th><th scope="col">Pages sent</th><th scope="col">Fields</th><th scope="col">Masked</th><th scope="col">Status</th></tr>${s.llm_log.map(l => `<tr><td>${esc(l.group)}</td><td>${esc((l.pages || []).join(", "))}</td><td>${l.fields}</td><td class="small">${esc(JSON.stringify(l.masked || {}))}</td><td>${pill(l.status === "ok" || l.status === "ok_chunked" ? "ok" : "error", l.status)}<div class="small muted">${esc(l.error || "")}</div></td></tr>`).join("")}</table></div>` : ""}`;
  }

  // ------------------------------------------------------------------ evidence modal
  let opener = null;
  const behind = () => [$(".topbar"), $("#app")];
  function openModal(from) { opener = from || document.activeElement; $("#modal").hidden = false; behind().forEach(e => e.inert = true); $("#modal-close").focus(); }
  function closeModal() {
    if ($("#modal").hidden) return;
    $("#modal").hidden = true; behind().forEach(e => e.inert = false);
    if (opener && opener.isConnected) opener.focus();
    opener = null;
  }
  function trapTab(e) {
    const stops = $$("#modal button, #modal a[href], #modal [tabindex='0']"), first = stops[0], last = stops[stops.length - 1], at = document.activeElement;
    if (e.shiftKey ? at === first : at === last) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
    else if (!stops.includes(at)) { e.preventDefault(); first.focus(); }
  }
  async function showSource(key, page, from) {
    const s = S.data.snapshot, f = s.fields[key];
    const pdfPage = Number(page || (f && f.pdf_page));
    if (!pdfPage) return;
    $("#modal-title").textContent = `${f ? f.label : key} · ${f && f.rhp_page ? "RHP page " + f.rhp_page + " · " : ""}PDF page ${pdfPage}`;
    const body = $("#modal-body");
    body.innerHTML = `<div><div class="muted small">Rendering page…</div></div><div></div>`;
    openModal(from);
    const qs = new URLSearchParams({ zoom: "1.6" });
    if (f && f.value != null && !page) { qs.set("highlight", String(f.value)); qs.set("unit", f.unit || ""); if (f.excerpt) qs.set("excerpt", f.excerpt.slice(0, 60)); }
    const r = await blob(`/api/cases/${S.caseId}/pages/${pdfPage}.png?${qs}`);
    const checks = f && f.checks ? f.checks.map(c => `<div>${c.ok ? "✓" : c.ok === false ? "✗" : "·"} ${esc(c.text)}</div>`).join("") : "";
    body.innerHTML = `<div><img alt="RHP page ${pdfPage}" src="${URL.createObjectURL(r.blob)}"></div><div>
      ${f ? `<div class="small muted">Extracted value</div><div class="bigval">${esc(withUnit(f.value, f.unit))}</div>${pill(f.status)} <span class="small">${esc(f.confidence || "")}${f.score != null ? " · score " + f.score : ""}</span>
      <div class="small" style="margin-top:8px"><b>Method:</b> ${esc(f.method || "")}</div><div class="small"><b>Readers:</b> ${esc(JSON.stringify(f.readers || {}))}</div>
      <div class="small" style="margin-top:8px"><b>Checks</b>${checks}</div>${f.override ? `<div class="small" style="margin-top:8px;color:var(--purple)"><b>Reviewer ${esc(f.override.action)}</b> by ${esc(f.override.by)}: “${esc(f.override.reason)}”${f.original ? ` (original ${esc(f.original.value)})` : ""}</div>` : ""}
      <div class="small muted" style="margin-top:10px">Excerpt stored with the value</div><div class="excerpt">${esc(f.excerpt)}</div><div class="small muted" style="margin-top:6px">${r.highlights > 0 ? r.highlights + " highlight(s) on the page" : "value not located graphically; use the excerpt"}</div>` : ""}</div>`;
  }

  // ------------------------------------------------------------------ router
  async function route() {
    renderUser();
    clearInterval(S.poll);
    if (!S.token) { await viewLogin(); return; }
    const h = location.hash || "#/cases";
    try {
      if (h.startsWith("#/case/")) { const id = decodeURIComponent(h.slice(7)); if (id !== S.caseId) { S.version = null; S.tab = "exceptions"; } await viewCase(id); }
      else await viewCases();
    } catch (e) { toast(e.message, true); }
  }
  $("#modal-close").onclick = closeModal;
  $("#modal").onclick = e => { if (e.target.id === "modal") closeModal(); };
  document.addEventListener("keydown", e => { if ($("#modal").hidden) return; if (e.key === "Escape") closeModal(); else if (e.key === "Tab") trapTab(e); });
  // After in-app navigation the old focus target is gone: start the new page at its heading.
  window.addEventListener("hashchange", async () => { closeModal(); await route(); const h = $("#app h1"); if (h) { h.tabIndex = -1; h.focus({ preventScroll: true }); } });
  route();
})();

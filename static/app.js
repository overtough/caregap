/* CareGap Radar — clinician-facing dashboard */
(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  const state = {
    cohort: null,
    metrics: null,
    patient: null,
    selectedId: null,
    currentView: "patient",
    tierFilter: "all",
    search: "",
    timelineFilter: "all",
    timelineLimit: 40,
    trendKey: null,
    commandOpen: false,
    commandItems: [],
    commandIndex: 0,
    commandReturnFocus: null,
    citationStore: [],
    evidenceOrderMap: new Map(),
    drawerKeys: [],
    drawerLimit: 30,
  };

  const TIER_COLOR = { High: "#ad3a37", Medium: "#b27a22", Low: "#2d6a50" };
  const CATEGORY_LABEL = {
    monitoring: "Monitoring",
    therapy: "Therapy",
    control: "Control",
    followup: "Follow-up",
    medication: "Medication",
    trend: "Trend",
  };
  const SEVERITY_LABEL = { high: "High priority", medium: "Medium", low: "Low" };
  const TL_FILTERS = [
    { key: "all", label: "All encounters" },
    { key: "acute", label: "Unscheduled / acute" },
    { key: "routine", label: "Routine care" },
  ];
  const CHECK_ICON = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.2 4.2L19 7" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  const LOCK_ICON = `<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="10" rx="2.5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M8 10V7.5a4 4 0 018 0V10" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>`;

  // ---------- Small helpers ----------
  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
  }

  function fmtPct(prob) {
    const value = Number(prob);
    if (!Number.isFinite(value)) return "—";
    if (value >= 0.9995) return "100%";
    const pct = Math.round(value * 100);
    if (pct < 1) return "<1%";
    return `${pct}%`;
  }

  function fmtRiskNumber(prob) {
    const value = Number(prob);
    if (value >= 0.995) return "99%+";
    return `${Math.round(value * 100)}%`;
  }

  function fmtDate(iso) {
    if (!iso) return "—";
    const text = String(iso).slice(0, 10);
    const d = new Date(`${text}T00:00:00Z`);
    if (Number.isNaN(d.getTime())) return text;
    return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }).format(d);
  }

  function fmtDateTime(iso) {
    if (!iso) return "—";
    if (String(iso).length <= 10) return fmtDate(iso);
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    const date = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }).format(d);
    const time = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", hour12: false, timeZone: "UTC" }).format(d);
    return `${date} · ${time} UTC`;
  }

  function fmtMonth(iso) {
    if (!iso) return "—";
    const d = new Date(`${String(iso).slice(0, 10)}T00:00:00Z`);
    if (Number.isNaN(d.getTime())) return String(iso).slice(0, 7);
    return new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric", timeZone: "UTC" }).format(d);
  }

  function fmtNumber(value, decimals = 0) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    return Number(value).toFixed(decimals);
  }

  function addDays(iso, days) {
    const d = new Date(`${String(iso).slice(0, 10)}T00:00:00Z`);
    d.setUTCDate(d.getUTCDate() + days);
    return d.toISOString().slice(0, 10);
  }

  function initials(name) {
    return String(name || "?")
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0].toUpperCase())
      .join("");
  }

  function shortId(id) {
    return String(id || "").replace(/-/g, "").slice(0, 8);
  }

  function slugTier(tier) {
    return String(tier || "").toLowerCase();
  }

  function currentTierCuts() {
    const cuts = state.cohort?.meta?.tier_cuts || state.metrics?.tier_cuts || { low_max: 0.12, high_min: 0.3 };
    return { low_max: Number(cuts.low_max), high_min: Number(cuts.high_min) };
  }

  function pctCut(value) {
    const pct = Number(value) * 100;
    return `${Math.abs(pct - Math.round(pct)) < 0.05 ? Math.round(pct) : pct.toFixed(1)}%`;
  }

  function cleanCondition(text) {
    return String(text || "").replace("(disorder)", "").replace("(finding)", "").trim();
  }

  async function fetchJSON(url) {
    const response = await fetch(url, { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`Request failed: ${response.status} ${url}`);
    return response.json();
  }

  function showToast(message) {
    const el = $("#toast");
    el.textContent = message;
    el.classList.add("show");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.remove("show"), 2200);
  }

  function debounce(fn, ms) {
    let timer;
    return (...args) => {
      clearTimeout(timer);
      timer = setTimeout(() => fn(...args), ms);
    };
  }

  // ---------- Sidebar ----------
  function renderSidebarMeta() {
    const meta = state.cohort.meta;
    const patients = state.cohort.patients;
    const high = meta.tier_counts?.High ?? patients.filter((p) => p.risk_tier === "High").length;
    const totalGaps = patients.reduce((sum, p) => sum + (p.care_gap_count || 0), 0);
    $("#sidebar-cohort").innerHTML = `
      <div class="sidebar-stat"><strong>${meta.n_patients}</strong><span>adult patients</span></div>
      <div class="sidebar-stat"><strong>${high}</strong><span>high-risk tier</span></div>
      <div class="sidebar-stat"><strong>${Math.round((meta.event_rate || 0) * 100)}%</strong><span>observed 12-mo events</span></div>
      <div class="sidebar-stat"><strong>${totalGaps.toLocaleString()}</strong><span>open care gaps</span></div>
    `;
    renderTierFilters();
    const tv = state.metrics.temporal_validation || {};
    $("#sidebar-foot").innerHTML = `
      <strong>Purged temporal validation</strong><br/>
      ${tv.train_n || 0} historical landmarks → ${tv.n || 0} future snapshots · ROC-AUC ${Number(tv.roc_auc || 0).toFixed(3)}<br/>
      Synthetic Synthea cohort · no patient identifiers.
    `;
    $("#topbar-stamp").textContent = `Synthea synthetic · ${meta.n_patients} adults · snapshot window ${meta.snapshot_min} → ${meta.snapshot_max}`;
  }

  function renderTierFilters() {
    const counts = { all: state.cohort.patients.length, High: 0, Medium: 0, Low: 0 };
    for (const patient of state.cohort.patients) counts[patient.risk_tier] = (counts[patient.risk_tier] || 0) + 1;
    const filters = [
      ["all", "All", counts.all],
      ["High", "High", counts.High],
      ["Medium", "Medium", counts.Medium],
      ["Low", "Low", counts.Low],
    ];
    $("#tier-filters").innerHTML = filters
      .map(
        ([key, label, count]) => `
        <button type="button" class="tier-filter ${state.tierFilter === key ? "active" : ""}" data-tier-filter="${key}" aria-pressed="${state.tierFilter === key}">
          <b>${count}</b><span>${label}</span>
        </button>`
      )
      .join("");
  }

  function matchesSearch(patient, query) {
    if (!query) return true;
    const haystack = [
      patient.name,
      patient.id,
      patient.sex,
      patient.top_gap,
      ...(patient.primary_conditions || []),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  }

  function renderPatientList() {
    const list = state.cohort.patients.filter(
      (p) => (state.tierFilter === "all" || p.risk_tier === state.tierFilter) && matchesSearch(p, state.search)
    );
    $("#roster-count").textContent = `${list.length} / ${state.cohort.patients.length}`;
    const container = $("#patient-list");
    if (!list.length) {
      container.innerHTML = `<div class="empty-list">No patients match this search.</div>`;
      return;
    }
    container.innerHTML = list
      .map((p) => {
        const selected = p.id === state.selectedId;
        const condition = p.primary_conditions?.[0] ? ` · ${p.primary_conditions[0]}` : "";
        const gapText = p.care_gap_count > 0 ? `${p.care_gap_count} gap${p.care_gap_count === 1 ? "" : "s"}` : "clear";
        return `
          <button type="button" class="patient-row ${selected ? "selected" : ""}" data-patient-id="${esc(p.id)}" role="option" aria-selected="${selected}">
            <span class="patient-avatar">${esc(initials(p.name))}</span>
            <span class="patient-main">
              <span class="patient-name">${esc(p.name)}</span>
              <span class="patient-sub">${p.age} ${p.sex === "Female" ? "F" : "M"}${esc(condition)}</span>
            </span>
            <span class="patient-side">
              <span class="patient-risk tier-${slugTier(p.risk_tier)}">${fmtRiskNumber(p.risk_probability)}</span>
              <span class="patient-age">${esc(gapText)}</span>
            </span>
          </button>`;
      })
      .join("");
  }

  function markSelectedPatient() {
    $$(".patient-row").forEach((row) => {
      const selected = row.dataset.patientId === state.selectedId;
      row.classList.toggle("selected", selected);
      row.setAttribute("aria-selected", String(selected));
    });
    const selectedRow = $(".patient-row.selected");
    if (selectedRow) selectedRow.scrollIntoView({ block: "nearest" });
  }

  // ---------- Routing ----------
  function featuredPatientId() {
    const candidates = state.cohort.patients.filter(
      (p) => p.risk_tier === "High" && p.care_gap_count >= 2 && p.encounters_12m >= 1 && p.encounters_12m <= 24
    );
    return (candidates[0] || state.cohort.patients[0]).id;
  }

  function updateNav(view) {
    $$(".view-tab").forEach((tab) => tab.classList.toggle("active", tab.dataset.view === view));
  }

  function scrollToTop() {
    window.scrollTo(0, 0);
    requestAnimationFrame(() => window.scrollTo(0, 0));
    setTimeout(() => window.scrollTo(0, 0), 50);
  }

  async function route() {
    const raw = location.hash.replace(/^#\/?/, "");
    if (raw === "cohort") {
      state.currentView = "cohort";
      updateNav("cohort");
      renderCohort();
      scrollToTop();
      return;
    }
    if (raw === "model") {
      state.currentView = "model";
      updateNav("model");
      renderModel();
      scrollToTop();
      return;
    }
    let id = raw.startsWith("patient/") ? decodeURIComponent(raw.slice("patient/".length)) : state.selectedId;
    if (!id || !state.cohort.patients.some((p) => p.id === id)) id = featuredPatientId();
    if (!raw.startsWith("patient/")) {
      history.replaceState(null, "", `#patient/${encodeURIComponent(id)}`);
    }
    updateNav("patient");
    await loadPatient(id);
  }

  async function loadPatient(id) {
    try {
      const patient = await fetchJSON(`/api/patients/${encodeURIComponent(id)}`);
      state.patient = patient;
      state.selectedId = id;
      state.currentView = "patient";
      state.timelineFilter = "all";
      state.timelineLimit = 40;
      state.trendKey = null;
      closeCommand();
      state.citationStore = [];
      state.evidenceOrderMap = new Map((patient.evidence_order || Object.keys(patient.evidence)).map((key, index) => [key, index + 1]));
      renderPatientView(true);
      scrollToTop();
      markSelectedPatient();
      updateNav("patient");
    } catch (error) {
      $("#view-root").innerHTML = `<div class="card card-pad"><h2 class="card-title">Patient record unavailable</h2><p class="card-desc">${esc(error.message)}</p></div>`;
    }
  }

  function navigateToPatient(id) {
    const hash = `#patient/${encodeURIComponent(id)}`;
    closeSidebarOnMobile();
    if (location.hash === hash) {
      loadPatient(id);
    } else {
      location.hash = hash;
    }
  }

  function setView(view) {
    closeSidebarOnMobile();
    if (view === "patient") {
      const id = state.selectedId || featuredPatientId();
      const hash = `#patient/${encodeURIComponent(id)}`;
      if (location.hash === hash) route();
      else location.hash = hash;
    } else {
      const hash = `#${view}`;
      if (location.hash === hash) route();
      else location.hash = hash;
    }
  }

  function closeSidebarOnMobile() {
    $("#sidebar").classList.remove("open");
  }

  // ---------- Command palette ----------
  function getCommandItems(query) {
    const q = String(query || "").trim().toLowerCase();
    const items = [];
    const patients = state.cohort?.patients || [];
    const matched = q ? patients.filter((p) => matchesSearch(p, q)) : patients;
    const limit = q ? 8 : 4;
    for (const p of matched.slice(0, limit)) {
      items.push({
        type: "patient",
        id: p.id,
        title: p.name,
        sub: `${p.age} ${p.sex === "Female" ? "F" : "M"} · ${p.primary_conditions?.[0] || "No chronic condition"} · ${p.care_gap_count} gap${p.care_gap_count === 1 ? "" : "s"}`,
        meta: fmtRiskNumber(p.risk_probability),
        tier: p.risk_tier,
      });
    }
    const views = [
      { view: "patient", title: "Patient inspector", sub: "Open the selected patient's 30-second brief" },
      { view: "cohort", title: "Cohort overview", sub: "Risk distribution, common gaps, high-risk queue" },
      { view: "model", title: "Model & validation", sub: "Temporal validation, weights, leakage guards" },
    ];
    for (const v of views) {
      if (!q || v.title.toLowerCase().includes(q) || v.sub.toLowerCase().includes(q) || v.view.includes(q)) {
        items.push({ type: "view", view: v.view, title: v.title, sub: v.sub, meta: "View" });
      }
    }
    if (state.patient && (!q || "copy brief".includes(q) || "brief".includes(q) || "copy".includes(q))) {
      items.push({
        type: "action",
        action: "copy-brief",
        title: "Copy current brief",
        sub: `Copy the 30-second brief for ${state.patient.patient.name}`,
        meta: "Action",
      });
    }
    return items;
  }

  function renderCommandResults() {
    const input = $("#command-input");
    const results = $("#command-results");
    if (!input || !results) return;
    const items = getCommandItems(input.value);
    state.commandItems = items;
    if (state.commandIndex >= items.length) state.commandIndex = Math.max(0, items.length - 1);
    if (!items.length) {
      results.innerHTML = `<div class="command-empty">No matching patients, views, or actions</div>`;
      return;
    }
    let html = "";
    let groupName = "";
    items.forEach((item, index) => {
      const group = item.type === "patient" ? "Patients" : item.type === "view" ? "Views" : "Actions";
      if (group !== groupName) {
        html += `<div class="command-group">${group}</div>`;
        groupName = group;
      }
      const avatar = item.type === "patient" ? initials(item.title) : item.type === "view" ? "→" : "⧉";
      const avatarClass = item.type === "patient" ? "" : " command-avatar-neutral";
      const metaClass = item.type === "patient" ? ` tier-${slugTier(item.tier)}` : "";
      html += `
        <button type="button" class="command-item ${index === state.commandIndex ? "active" : ""}" data-command-index="${index}">
          <span class="command-avatar${avatarClass}" aria-hidden="true">${esc(avatar)}</span>
          <span class="command-item-main">
            <span class="command-title">${esc(item.title)}</span>
            <span class="command-sub">${esc(item.sub)}</span>
          </span>
          <span class="command-meta${metaClass}">${esc(item.meta)}</span>
        </button>`;
    });
    results.innerHTML = html;
    const active = results.querySelector(".command-item.active");
    if (active) active.scrollIntoView({ block: "nearest" });
  }

  function openCommand() {
    if (!state.cohort) return;
    state.commandOpen = true;
    state.commandReturnFocus = document.activeElement;
    state.commandIndex = 0;
    const palette = $("#command-palette");
    const scrim = $("#command-scrim");
    const input = $("#command-input");
    if (!palette || !scrim || !input) return;
    palette.hidden = false;
    scrim.hidden = false;
    input.value = "";
    renderCommandResults();
    input.focus();
  }

  function closeCommand() {
    if (!state.commandOpen) return;
    state.commandOpen = false;
    const palette = $("#command-palette");
    const scrim = $("#command-scrim");
    if (palette) palette.hidden = true;
    if (scrim) scrim.hidden = true;
    const previous = state.commandReturnFocus;
    state.commandReturnFocus = null;
    if (previous && typeof previous.focus === "function" && document.contains(previous)) previous.focus();
  }

  function executeCommand(item) {
    if (!item) return;
    closeCommand();
    if (item.type === "patient") navigateToPatient(item.id);
    else if (item.type === "view") setView(item.view);
    else if (item.type === "action" && item.action === "copy-brief") copyBrief();
  }

  // ---------- Citations / evidence ----------
  function registerCitation(keys) {
    const index = state.citationStore.length;
    state.citationStore.push(keys);
    return index;
  }

  function evidenceTitle(key) {
    return state.patient?.evidence?.[key]?.title || "source record";
  }

  function citeChips(keys, maxVisible = 3) {
    const clean = (keys || []).filter((key) => state.evidenceOrderMap.has(key));
    if (!clean.length) return "";
    const shown = clean.slice(0, maxVisible);
    let html = `<span class="cite-row">`;
    for (const key of shown) {
      const index = registerCitation([key]);
      const number = state.evidenceOrderMap.get(key);
      html += `<button type="button" class="cite-chip" data-cite-idx="${index}" title="${esc(number)} · ${esc(evidenceTitle(key))}" aria-label="View source evidence ${number}: ${esc(evidenceTitle(key))}">${number}</button>`;
    }
    if (clean.length > shown.length) {
      const index = registerCitation(clean);
      html += `<button type="button" class="cite-chip more" data-cite-idx="${index}" title="View all ${clean.length} supporting records" aria-label="View all ${clean.length} supporting records">+${clean.length - shown.length}</button>`;
    }
    html += `</span>`;
    return html;
  }

  function renderEvidenceCard(item) {
    return `
      <div class="evidence-card">
        <div class="ev-top">
          <span class="ev-table">${esc(item.table)}</span>
          <span class="ev-row-id">${esc(item.source_file)} · line ${esc(item.source_row)}</span>
        </div>
        <h3>${esc(item.title)}</h3>
        <div class="ev-date">${esc(fmtDateTime(item.timestamp))}</div>
        <div class="ev-value">${esc(item.value)}</div>
        <p class="ev-detail">${esc(item.detail)}</p>
        <div class="ev-source">
          <span>record: ${esc(item.record_id)}</span>
          <span>patient: ${shortId(state.patient?.patient?.id)}</span>
        </div>
      </div>`;
  }

  function renderDrawer() {
    const drawer = $("#evidence-drawer");
    const body = $("#drawer-body");
    const keys = state.drawerKeys;
    if (!keys.length || !state.patient) return;
    const items = keys.map((key) => state.patient.evidence[key]).filter(Boolean);
    if (!items.length) return;
    const isMulti = items.length > 1;
    $("#drawer-title").textContent = isMulti ? "Supporting records" : "Evidence record";
    let html = "";
    if (isMulti) {
      html += `<p class="drawer-note">${items.length} structured source record${items.length === 1 ? "" : "s"} support this statement. Each links back to a row in the Synthea extract.</p>`;
    }
    const shown = items.slice(0, state.drawerLimit);
    html += shown.map(renderEvidenceCard).join("");
    if (items.length > shown.length) {
      html += `<div class="drawer-more"><button type="button" class="load-more" data-action="drawer-show-all">Show all ${items.length} records</button></div>`;
    }
    body.innerHTML = html;
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
    $("#drawer-scrim").hidden = false;
  }

  let evidenceTrigger;

  function openEvidence(keys) {
    if (!state.patient) return;
    const valid = (keys || []).filter((key) => state.patient.evidence[key]);
    if (!valid.length) return;
    evidenceTrigger = document.activeElement;
    state.drawerKeys = valid;
    state.drawerLimit = valid.length > 30 ? 30 : valid.length;
    renderDrawer();
    $("#drawer-body").scrollTop = 0;
    $("#app").inert = true;
    $("#evidence-drawer").inert = false;
    $("#drawer-close").focus({ preventScroll: true });
  }

  function closeDrawer() {
    const drawer = $("#evidence-drawer");
    if (!drawer.classList.contains("open")) return;
    $("#app").inert = false;
    evidenceTrigger?.focus({ preventScroll: true });
    evidenceTrigger = null;
    drawer.inert = true;
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
    $("#drawer-scrim").hidden = true;
    state.drawerKeys = [];
  }

  // ---------- Patient view ----------
  function renderPatientHeader(patient) {
    const p = patient.patient;
    const risk = patient.risk;
    const tier = slugTier(risk.tier);
    const circumference = 2 * Math.PI * 39;
    const dash = Math.min(1, Math.max(0.0001, risk.probability)) * circumference;
    const dashOffset = circumference - dash;
    const riskText = fmtRiskNumber(risk.probability);
    const countTarget = risk.probability < 0.995 && riskText.endsWith("%") ? Math.round(risk.probability * 100) : null;
    const ringColor = TIER_COLOR[risk.tier] || "#17634f";
    const chronic = (patient.active_problems || []).filter((problem) => problem.chronic);
    const seenLabels = new Set();
    const pillLabels = [];
    for (const problem of chronic) {
      const label = problem.label || cleanCondition(problem.description);
      if (!seenLabels.has(label)) {
        seenLabels.add(label);
        pillLabels.push(label);
      }
      if (pillLabels.length >= 5) break;
    }
    const pills = pillLabels.length
      ? pillLabels.map((label) => `<span class="condition-pill chronic">${esc(label)}</span>`).join("")
      : `<span class="condition-pill">No active chronic condition</span>`;
    const place = [p.city, p.state].filter(Boolean).join(", ");
    return `
      <section class="patient-head">
        <div class="patient-id-wrap">
          <div class="patient-avatar-lg" aria-hidden="true">${esc(initials(p.name))}</div>
          <div>
            <h1 class="patient-title">${esc(p.name)}</h1>
            <div class="patient-meta">
              <span>${esc(p.age)} years</span>
              <span>${esc(p.sex)}</span>
              ${place ? `<span>${esc(place)}</span>` : ""}
              <span>Synthetic ID ${esc(shortId(p.id))}</span>
            </div>
            <div class="condition-pills" aria-label="Active chronic conditions">${pills}</div>
          </div>
        </div>
        <div class="risk-panel" aria-label="Predicted 12-month risk">
          <div class="risk-orb">
            <svg viewBox="0 0 100 100" aria-hidden="true">
              <circle cx="50" cy="50" r="39" fill="none" stroke="rgba(23,35,30,.09)" stroke-width="7"/>
              <circle class="risk-arc" cx="50" cy="50" r="39" fill="none" stroke="${ringColor}" stroke-width="7" stroke-linecap="round" stroke-dasharray="${circumference.toFixed(1)}" stroke-dashoffset="${dashOffset.toFixed(1)}" style="--circ:${circumference.toFixed(1)};--offset:${dashOffset.toFixed(1)}"/>
            </svg>
            <div class="risk-orb-label"><strong ${countTarget !== null ? `data-count="${countTarget}"` : ""}>${esc(riskText)}</strong><span>12-mo risk</span></div>
          </div>
          <div class="risk-copy">
            <span class="tier-badge ${tier}">${esc(risk.tier)} tier</span>
            <p>${esc(riskExplanation(risk))}</p>
          </div>
        </div>
      </section>
      <div class="snapshot-line">
        ${LOCK_ICON}
        <span>Decision snapshot <b>${esc(p.snapshot_date)}</b> · data locked at cutoff · prediction window to <b>${esc(p.horizon_end)}</b></span>
      </div>`;
  }

  function riskExplanation(risk) {
    const cuts = currentTierCuts();
    if (risk.tier === "High") return `At or above the ${pctCut(cuts.high_min)} escalation threshold for the next 12 months`;
    if (risk.tier === "Medium") return `Between ${pctCut(cuts.low_max)} and ${pctCut(cuts.high_min)} predicted probability for the next 12 months`;
    return `Below the ${pctCut(cuts.low_max)} threshold for the next 12 months`;
  }

  function renderBrief(patient) {
    const brief = patient.brief;
    const grounding = brief.grounding || {};
    const blocks = (brief.blocks || [])
      .map(
        (block) => `
        <div class="brief-block">
          <h3>${esc(block.heading)}</h3>
          ${(block.statements || [])
            .map((statement) => `<p>${esc(statement.text)}${citeChips(statement.citations, 1)}</p>`)
            .join("")}
        </div>`
      )
      .join("");
    const cited = grounding.cited_statements ?? 0;
    const total = grounding.statements ?? 0;
    return `
      <section class="card brief-card" aria-labelledby="brief-title">
        <div class="brief-head">
          <h2 id="brief-title">30-second pre-visit brief</h2>
          <div class="grounding-badge" title="Every sentence is tied to source records.">${CHECK_ICON}${cited}/${total} statements cited</div>
        </div>
        <div class="brief-blocks">${blocks}</div>
        <div class="brief-foot">
          <div>Generated by ${esc(brief.generator)} · read time ~${esc(brief.read_seconds)}s · citations validated against source rows</div>
          <div class="brief-foot-actions">
            <button type="button" class="text-btn" data-action="copy-brief">
              <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="11" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M5 16V6a2 2 0 012-2h9" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>
              Copy brief
            </button>
          </div>
        </div>
      </section>`;
  }

  function renderRiskGrid(patient) {
    const risk = patient.risk;
    const drivers = risk.top_drivers || [];
    const protective = risk.protective_factors || [];
    const maxContribution = Math.max(
      1e-9,
      ...drivers.map((item) => Math.abs(item.contribution)),
      ...protective.map((item) => Math.abs(item.contribution)),
      0.01
    );
    const renderDriver = (item, type = "driver") => {
      const width = Math.max(2, Math.min(100, (Math.abs(item.contribution) / maxContribution) * 100));
      const sign = item.contribution >= 0 ? "+" : "";
      return `
        <div class="driver ${type === "protective" ? "protective" : ""}">
          <div class="driver-label">${esc(item.narrative || item.label)}</div>
          <div class="driver-value">${sign}${Number(item.contribution).toFixed(2)}</div>
          <div class="driver-bar"><i style="width:${width.toFixed(1)}%"></i></div>
          <div class="driver-cite">${citeChips(item.evidence_keys, 2)}</div>
        </div>`;
    };
    const driverHtml = drivers.length
      ? drivers.map((item) => renderDriver(item)).join("")
      : `<div class="empty-state">No positive feature contributions crossed the display threshold</div>`;
    const protectiveHtml = protective.length
      ? `<div class="section-rule"></div><div class="subhead">Protective factors <span>lower the estimate</span></div>` + protective.map((item) => renderDriver(item, "protective")).join("")
      : "";
    const gapHtml = (patient.care_gaps || []).length
      ? patient.care_gaps
          .map(
            (gap) => `
            <div class="gap-card sev-${esc(gap.severity)}">
              <div class="gap-top">
                <div class="gap-title">${esc(gap.title)}</div>
                <span class="gap-cat">${esc(SEVERITY_LABEL[gap.severity] || gap.severity)} · ${esc(CATEGORY_LABEL[gap.category] || gap.category)}</span>
              </div>
              <p class="gap-detail">${esc(gap.detail)}</p>
              <p class="gap-action">${esc(gap.action)}</p>
              <div class="gap-cite">${citeChips(gap.evidence_keys, 2)}</div>
            </div>`
          )
          .join("")
      : `<div class="empty-state">${CHECK_ICON}<span>No structured care gaps detected at this snapshot; monitoring, therapy, and continuity rules all passed</span></div>`;
    return `
      <div class="content-grid">
        <section class="card card-pad risk-card" aria-labelledby="risk-title">
          <div class="card-head">
            <div>
              <h2 class="card-title" id="risk-title">Why this score</h2>
              <p class="card-desc">Exact logistic contributions from the model that produced the tier</p>
            </div>
            <span class="pill ${slugTier(risk.tier)}">${esc(risk.tier)} risk</span>
          </div>
          <div class="subhead">Positive drivers <span>raise predicted risk</span></div>
          <div class="driver-list">${driverHtml}</div>
          ${protectiveHtml}
          <p class="explain-note">Values are log-odds contributions after mean imputation and standardization. Positive bars raise risk; protective bars lower it. Missing lab values are never silently treated as normal.</p>
        </section>
        <section class="card card-pad gaps-card" aria-labelledby="gaps-title">
          <div class="card-head">
            <div>
              <h2 class="card-title" id="gaps-title">What needs attention</h2>
              <p class="card-desc">Deterministic rules over the locked pre-snapshot record</p>
            </div>
            <span class="meta-text">${patient.care_gaps.length} flagged</span>
          </div>
          <div class="gap-list">${gapHtml}</div>
        </section>
      </div>`;
  }

  // ---------- Trend charts ----------
  function panelStatus(panel, value) {
    if (panel.reference_high !== null && panel.reference_high !== undefined && value >= panel.reference_high) {
      return { label: "Above goal", cls: "high" };
    }
    if (panel.reference_low !== null && panel.reference_low !== undefined && value < panel.reference_low) {
      return { label: "Below goal", cls: "medium" };
    }
    return { label: "At goal", cls: "ok" };
  }

  function panelDelta(panel, snapshotDate) {
    if (!panel.points.length) return null;
    const windowStart = addDays(snapshotDate, -365);
    const within = panel.points.filter((pt) => pt[0] >= windowStart);
    if (within.length < 2) return null;
    return within[within.length - 1][1] - within[0][1];
  }

  function renderTrendChart(panel) {
    const all = panel.points || [];
    if (!all.length) return `<div class="chart-empty">No measurements recorded</div>`;
    let pts = all;
    if (all.length > 180) {
      const step = Math.ceil(all.length / 160);
      pts = all.filter((_, index) => index % step === 0 || index === all.length - 1);
    }
    const W = 760;
    const H = 300;
    const L = 52;
    const R = 16;
    const T = 20;
    const B = 36;
    const decimals = Number(panel.decimals || 0);
    const values = pts.map((pt) => Number(pt[1]));
    const refVal = panel.reference_high ?? panel.reference_low ?? null;
    let lo = Math.min(...values, refVal ?? Infinity);
    let hi = Math.max(...values, refVal ?? -Infinity);
    const span0 = hi - lo || Math.max(Math.abs(hi), 1) * 0.3;
    lo -= span0 * 0.14;
    hi += span0 * 0.14;
    if (values.every((v) => v >= 0) && lo < 0) lo = 0;
    const times = pts.map((pt) => Date.parse(`${pt[0]}T00:00:00Z`));
    const tmin = Math.min(...times);
    const tmax = Math.max(...times);
    const x = (t) => L + (tmax === tmin ? 0.5 : (t - tmin) / (tmax - tmin)) * (W - L - R);
    const y = (v) => T + ((hi - v) / (hi - lo)) * (H - T - B);
    const baseY = H - B;
    let svg = `<svg class="trend-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(panel.label)} trend chart">`;
    for (let i = 0; i <= 3; i += 1) {
      const val = lo + ((hi - lo) * i) / 3;
      const yy = y(val);
      svg += `<line class="grid-line" x1="${L}" y1="${yy.toFixed(1)}" x2="${W - R}" y2="${yy.toFixed(1)}"/>`;
      svg += `<text x="${L - 10}" y="${(yy + 4).toFixed(1)}" text-anchor="end">${Number(val).toFixed(decimals)}</text>`;
    }
    if (refVal !== null && refVal >= lo && refVal <= hi) {
      const refY = y(refVal);
      svg += `<line class="ref-line" x1="${L}" y1="${refY.toFixed(1)}" x2="${W - R}" y2="${refY.toFixed(1)}"/>`;
      svg += `<text class="ref-label" x="${W - R}" y="${(refY - 8).toFixed(1)}" text-anchor="end">goal ${Number(refVal).toFixed(decimals)}</text>`;
    }
    const coords = pts.map((pt, i) => [x(times[i]), y(Number(pt[1]))]);
    const path = coords.map((c, i) => `${i === 0 ? "M" : "L"}${c[0].toFixed(1)} ${c[1].toFixed(1)}`).join(" ");
    const area = `${path} L ${coords[coords.length - 1][0].toFixed(1)} ${baseY} L ${coords[0][0].toFixed(1)} ${baseY} Z`;
    svg += `<path class="series-area" d="${area}"/>`;
    svg += `<path class="series-line" d="${path}"/>`;
    pts.forEach((pt, i) => {
      const isLast = i === pts.length - 1;
      const [cx, cy] = coords[i];
      svg += `<circle class="series-dot ${isLast ? "last" : ""}" cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${isLast ? 4.5 : 2.8}" data-ev-key="${esc(pt[2])}"><title>${esc(fmtDate(pt[0]))} · ${Number(pt[1]).toFixed(decimals)} ${esc(panel.unit)}</title></circle>`;
    });
    svg += `<text x="${L}" y="${H - 10}" text-anchor="start">${esc(fmtMonth(pts[0][0]))}</text>`;
    if (pts.length > 1) {
      const midIndex = Math.floor((pts.length - 1) / 2);
      if (pts.length > 4) svg += `<text x="${x(times[midIndex]).toFixed(1)}" y="${H - 10}" text-anchor="middle">${esc(fmtMonth(pts[midIndex][0]))}</text>`;
      svg += `<text x="${W - R}" y="${H - 10}" text-anchor="end">${esc(fmtMonth(pts[pts.length - 1][0]))}</text>`;
    }
    svg += `</svg>`;
    return svg;
  }

  function trendPanels(patient) {
    const priority = ["sbp", "hba1c", "egfr", "ldl", "bmi", "glucose", "creatinine", "dbp"];
    const byKey = new Map((patient.trends || []).map((panel) => [panel.key, panel]));
    return priority.map((key) => byKey.get(key)).filter((panel) => panel && panel.points.length);
  }

  function chooseTrendKey(patient, available) {
    if (state.trendKey && available.some((panel) => panel.key === state.trendKey)) return state.trendKey;
    const cats = new Set();
    for (const problem of patient.active_problems || []) {
      for (const category of problem.categories || []) cats.add(category);
    }
    const preferred = [];
    if (cats.has("diabetes")) preferred.push("hba1c");
    if (cats.has("hypertension")) preferred.push("sbp");
    if (cats.has("ckd")) preferred.push("egfr");
    preferred.push("sbp", "hba1c", "egfr", "ldl", "bmi", "glucose", "creatinine", "dbp");
    return preferred.find((key) => available.some((panel) => panel.key === key)) || available[0].key;
  }

  function trendRowHtml(panel, activeKey, snapshotDate) {
    const last = panel.points[panel.points.length - 1];
    const decimals = Number(panel.decimals || 0);
    const status = panelStatus(panel, Number(last[1]));
    const delta = panelDelta(panel, snapshotDate);
    const deltaText = delta === null ? "12-mo Δ —" : `12-mo Δ ${delta >= 0 ? "+" : ""}${delta.toFixed(decimals)} ${panel.unit}`;
    return `
      <button type="button" class="trend-row ${panel.key === activeKey ? "active" : ""}" data-trend-key="${esc(panel.key)}" aria-pressed="${panel.key === activeKey}">
        <span class="trend-row-name">${esc(panel.short)}</span>
        <span class="trend-row-value">${Number(last[1]).toFixed(decimals)}<small>${esc(panel.unit)}</small></span>
        <span class="trend-row-meta"><span class="trend-status ${status.cls}">${esc(status.label)}</span><span>${esc(deltaText)}</span></span>
      </button>`;
  }

  function trendLayoutHtml(patient) {
    const available = trendPanels(patient);
    if (!available.length) {
      return `<div class="empty-state">${CHECK_ICON}<span>No longitudinal vital or laboratory measurements are recorded before this snapshot</span></div>`;
    }
    const snapshotDate = patient.patient.snapshot_date;
    const activeKey = chooseTrendKey(patient, available);
    const active = available.find((panel) => panel.key === activeKey) || available[0];
    const last = active.points[active.points.length - 1];
    const decimals = Number(active.decimals || 0);
    const status = panelStatus(active, Number(last[1]));
    const delta = panelDelta(active, snapshotDate);
    const deltaText = delta === null ? "12-mo Δ —" : `12-mo Δ ${delta >= 0 ? "+" : ""}${delta.toFixed(decimals)} ${active.unit}`;
    const side = available.length > 1
      ? `<div class="trend-side"><h3>Measurements</h3><div class="trend-list">${available.map((panel) => trendRowHtml(panel, activeKey, snapshotDate)).join("")}</div></div>`
      : "";
    return `
      <div class="trends-layout ${available.length === 1 ? "single" : ""}">
        <div class="trend-hero">
          <div class="trend-hero-head">
            <div>
              <div class="trend-name">${esc(active.label)}</div>
              <div class="trend-hero-value"><strong>${Number(last[1]).toFixed(decimals)}</strong><small>${esc(active.unit)}</small></div>
            </div>
            <div class="trend-hero-meta">
              <span class="trend-status ${status.cls}">${esc(status.label)}</span>
              <div class="trend-delta">${esc(deltaText)}</div>
            </div>
          </div>
          ${renderTrendChart(active)}
        </div>
        ${side}
      </div>`;
  }

  function renderTrends(patient) {
    const available = trendPanels(patient);
    const snapshotDate = patient.patient.snapshot_date;
    return `
      <section class="card card-pad trends-card" aria-labelledby="trends-title">
        <div class="card-head">
          <div>
            <h2 class="card-title" id="trends-title">Trends over time</h2>
            <p class="card-desc">${available.length} measurement${available.length === 1 ? "" : "s"} recorded at or before ${esc(snapshotDate)}; click any point to open its source record</p>
          </div>
        </div>
        <div id="trend-layout">${trendLayoutHtml(patient)}</div>
      </section>`;
  }

  function renderProblems(patient) {
    const problems = patient.active_problems || [];
    const meds = patient.active_medications || [];
    const problemHtml = problems.length
      ? problems
          .map(
            (problem) => `
            <li>
              <button type="button" class="item-row" data-ev-key="${esc(problem.k)}">
                <span><span class="item-tag">${problem.chronic ? "chronic" : "active"}</span>${esc(problem.description)}</span>
                <span class="item-date">${esc(fmtDate(problem.date))}</span>
              </button>
            </li>`
          )
          .join("")
      : `<li class="empty-state">No active conditions recorded</li>`;
    const medHtml = meds.length
      ? meds
          .map(
            (med) => `
            <li>
              <button type="button" class="item-row" data-ev-key="${esc(med.k)}">
                <span>${esc(med.description)}</span>
                <span class="item-date">${esc(fmtDate(med.date))}</span>
              </button>
            </li>`
          )
          .join("")
      : `<li class="empty-state">No active medications on the list</li>`;
    return `
      <div class="content-grid">
        <section class="card card-pad problems-card" aria-labelledby="problems-title">
          <div class="card-head">
            <div>
              <h2 class="card-title" id="problems-title">Active problems &amp; medications</h2>
              <p class="card-desc">Click any row to inspect the source record</p>
            </div>
          </div>
          <div class="split-list">
            <div class="list-column">
              <h3>Problems <span>${problems.length} active</span></h3>
              <ul class="item-list">${problemHtml}</ul>
            </div>
            <div class="list-column">
              <h3>Medications <span>${meds.length} active</span></h3>
              <ul class="item-list">${medHtml}</ul>
            </div>
          </div>
        </section>
        <section class="card card-pad" aria-labelledby="snapshot-stats-title">
          <div class="card-head">
            <div>
              <h2 class="card-title" id="snapshot-stats-title">Snapshot utilization</h2>
              <p class="card-desc">Pre-cutoff utilization and engagement</p>
            </div>
          </div>
          <div class="metric-grid" style="grid-template-columns:repeat(2,minmax(0,1fr))">
            <div class="metric-card"><div class="metric-label">ED visits (12 mo)</div><strong>${patient.stats.ed_12m}</strong><small>emergency encounters</small></div>
            <div class="metric-card"><div class="metric-label">Inpatient admissions (12 mo)</div><strong>${patient.stats.inpatient_12m}</strong><small>admissions</small></div>
            <div class="metric-card"><div class="metric-label">All encounters (12 mo)</div><strong>${patient.stats.encounters_12m}</strong><small>all encounter classes</small></div>
            <div class="metric-card"><div class="metric-label">Days since last visit</div><strong>${patient.stats.days_since_last_visit === null ? "—" : patient.stats.days_since_last_visit}</strong><small>${patient.stats.days_since_last_visit === null ? "no visit recorded" : "before snapshot"}</small></div>
          </div>
        </section>
      </div>`;
  }

  function timelineClass(item) {
    if (item.class === "emergency" || item.class === "inpatient") return "unscheduled";
    if (item.class === "urgentcare") return "urgent";
    return "routine";
  }

  function filteredTimeline(patient) {
    const timeline = patient.timeline || [];
    if (state.timelineFilter === "acute") {
      return timeline.filter((item) => ["emergency", "inpatient", "urgentcare"].includes(item.class));
    }
    if (state.timelineFilter === "routine") {
      return timeline.filter((item) => ["ambulatory", "wellness", "outpatient"].includes(item.class));
    }
    return timeline;
  }

  function renderTimeline(patient) {
    const filtered = filteredTimeline(patient);
    const visible = filtered.slice(0, state.timelineLimit);
    const items = visible.length
      ? visible
          .map(
            (item) => `
            <li>
              <button type="button" class="timeline-item ${timelineClass(item)}" data-ev-key="${esc(item.k)}">
                <span class="tl-date">${esc(fmtDate(item.date))}</span>
                <span class="tl-mark" aria-hidden="true"></span>
                <span class="tl-content">
                  <span class="tl-title"><span class="tl-class">${esc(item.class)}</span>${esc(item.description)}</span>
                  <span class="tl-sub">${esc(item.reason || "No reason recorded")}${item.cost !== null && item.cost !== undefined ? ` · $${Number(item.cost).toLocaleString()}` : ""}</span>
                </span>
              </button>
            </li>`
          )
          .join("")
      : `<li><div class="empty-state">No encounters match this filter at or before the snapshot</div></li>`;
    const remaining = filtered.length - visible.length;
    const more = remaining > 0
      ? `<div class="timeline-more"><button type="button" class="load-more" data-action="timeline-more">Show ${Math.min(50, remaining)} more of ${remaining}</button></div>`
      : "";
    return `
      <section class="card card-pad timeline-card" aria-labelledby="timeline-title">
        <div class="timeline-head">
          <div>
            <h2 class="card-title" id="timeline-title">Encounter timeline</h2>
            <p class="card-desc">${filtered.length} encounter${filtered.length === 1 ? "" : "s"} at or before ${esc(patient.patient.snapshot_date)} · newest first · click any row for its source</p>
          </div>
          <div class="timeline-filters" role="group" aria-label="Filter timeline">
            ${TL_FILTERS.map(
              (filter) => `<button type="button" class="filter-chip ${state.timelineFilter === filter.key ? "active" : ""}" data-tl-filter="${filter.key}" aria-pressed="${state.timelineFilter === filter.key}">${filter.label}</button>`
            ).join("")}
          </div>
        </div>
        <ul class="timeline">${items}</ul>
        ${more}
      </section>`;
  }

  function animateRiskCount() {
    const el = document.querySelector("[data-count]");
    if (!el) return;
    const target = Number(el.dataset.count);
    if (!Number.isFinite(target)) return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const duration = 640;
    const start = performance.now();
    el.textContent = "0%";
    const tick = (now) => {
      const progress = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - progress, 3);
      el.textContent = `${Math.round(target * eased)}%`;
      if (progress < 1) requestAnimationFrame(tick);
      else el.textContent = `${target}%`;
    };
    requestAnimationFrame(tick);
  }

  function renderPatientView(animate = false) {
    const patient = state.patient;
    if (!patient) return;
    state.citationStore = [];
    const html = `
      <div class="patient-view ${animate ? "animate" : ""}">
        ${renderPatientHeader(patient)}
        ${renderBrief(patient)}
        ${renderRiskGrid(patient)}
        ${renderTrends(patient)}
        ${renderProblems(patient)}
        ${renderTimeline(patient)}
      </div>`;
    $("#view-root").innerHTML = html;
    if (animate) animateRiskCount();
  }

  // ---------- Cohort risk distribution ----------
  function renderRiskHistogram(patients) {
    const cuts = currentTierCuts();
    const bins = 20;
    const counts = Array(bins).fill(0);
    for (const p of patients) {
      const v = Math.max(0, Math.min(0.999999, Number(p.risk_probability) || 0));
      counts[Math.min(bins - 1, Math.floor(v * bins))] += 1;
    }
    const maxCount = Math.max(1, ...counts);
    const W = 760;
    const H = 240;
    const L = 42;
    const R = 14;
    const T = 28;
    const B = 34;
    const x0 = L;
    const x1 = W - R;
    const y0 = H - B;
    const y1 = T;
    const bw = (x1 - x0) / bins;
    let svg = `<svg class="risk-hist" viewBox="0 0 ${W} ${H}" role="img" aria-label="Distribution of predicted 12-month risk across ${patients.length} patients">`;
    for (let i = 0; i <= 2; i += 1) {
      const val = Math.round((maxCount * i) / 2);
      const yy = y0 - ((y0 - y1) * i) / 2;
      svg += `<line class="grid-line" x1="${x0}" y1="${yy.toFixed(1)}" x2="${x1}" y2="${yy.toFixed(1)}"/>`;
      svg += `<text x="${x0 - 9}" y="${(yy + 3).toFixed(1)}" text-anchor="end">${val}</text>`;
    }
    for (const threshold of [cuts.low_max, cuts.high_min]) {
      const tx = x0 + threshold * (x1 - x0);
      svg += `<line class="threshold-line" x1="${tx.toFixed(1)}" y1="${y1}" x2="${tx.toFixed(1)}" y2="${y0}"/>`;
      svg += `<text class="threshold-label" x="${(tx + 5).toFixed(1)}" y="${(y1 - 8).toFixed(1)}">${Math.round(threshold * 100)}%</text>`;
    }
    counts.forEach((count, index) => {
      if (!count) return;
      const start = index / bins;
      const tier = start < cuts.low_max ? "low" : start < cuts.high_min ? "medium" : "high";
      const x = x0 + index * bw + 1.5;
      const barWidth = bw - 3;
      const barHeight = (count / maxCount) * (y0 - y1);
      const y = y0 - barHeight;
      svg += `<rect class="bar ${tier}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barWidth.toFixed(1)}" height="${barHeight.toFixed(1)}" rx="2"><title>${Math.round(start * 100)}–${Math.round((index + 1) / bins * 100)}%: ${count} patient${count === 1 ? "" : "s"}</title></rect>`;
    });
    [0, 0.25, 0.5, 0.75, 1].forEach((t) => {
      const tx = x0 + t * (x1 - x0);
      const anchor = t === 0 ? "start" : t === 1 ? "end" : "middle";
      svg += `<text x="${tx.toFixed(1)}" y="${H - 8}" text-anchor="${anchor}">${Math.round(t * 100)}%</text>`;
    });
    svg += `</svg>`;
    return svg;
  }

  function renderRiskDistributionCard(patients) {
    const cuts = currentTierCuts();
    const low = patients.filter((p) => p.risk_tier === "Low").length;
    const medium = patients.filter((p) => p.risk_tier === "Medium").length;
    const high = patients.filter((p) => p.risk_tier === "High").length;
    return `
      <section class="card card-pad risk-dist-card" aria-labelledby="risk-dist-title">
        <div class="card-head">
          <div>
            <h2 class="card-title" id="risk-dist-title">Predicted risk distribution</h2>
            <p class="card-desc">${patients.length} patients · 12-month predicted probability · tier thresholds at ${pctCut(cuts.low_max)} and ${pctCut(cuts.high_min)}</p>
          </div>
          <div class="risk-hist-legend">
            <span><i class="legend-dot low"></i>Low <b>${low}</b></span>
            <span><i class="legend-dot medium"></i>Medium <b>${medium}</b></span>
            <span><i class="legend-dot high"></i>High <b>${high}</b></span>
          </div>
        </div>
        ${renderRiskHistogram(patients)}
      </section>`;
  }

  // ---------- Cohort view ----------
  function renderCohort() {
    const meta = state.cohort.meta;
    const cuts = currentTierCuts();
    const patients = state.cohort.patients;
    const high = meta.tier_counts?.High || 0;
    const medium = meta.tier_counts?.Medium || 0;
    const low = meta.tier_counts?.Low || 0;
    const total = Math.max(1, meta.n_patients);
    const totalGaps = patients.reduce((sum, p) => sum + (p.care_gap_count || 0), 0);
    const tv = state.metrics.temporal_validation || {};
    const topGaps = meta.top_gaps || [];
    const maxGapCount = Math.max(1, ...topGaps.map((item) => item.count));
    const queue = patients.filter((p) => p.risk_tier === "High").slice(0, 20);
    const queueRows = queue
      .map(
        (p) => `
        <tr data-patient-id="${esc(p.id)}" tabindex="0">
          <td><span class="queue-name">${esc(p.name)}</span><span class="queue-id">${shortId(p.id)}</span></td>
          <td>${p.age} · ${esc(p.sex === "Female" ? "F" : "M")}</td>
          <td class="queue-risk ${slugTier(p.risk_tier)}">${fmtRiskNumber(p.risk_probability)}</td>
          <td><span class="tier-badge ${slugTier(p.risk_tier)}">${esc(p.risk_tier)}</span></td>
          <td>${p.care_gap_count}</td>
          <td><span class="queue-gap">${esc(p.top_gap || "No structured gaps")}</span></td>
        </tr>`
      )
      .join("");
    $("#view-root").innerHTML = `
      <div class="patient-view">
        <div class="page-head">
          <div>
            <h1>Cohort overview</h1>
            <p>${meta.n_patients} adults with at least two years of prior activity, each scored at a prospective 12-month landmark. Snapshots ${meta.snapshot_min} → ${meta.snapshot_max} · observed 12-month event rate ${Math.round((meta.event_rate || 0) * 100)}%.</p>
          </div>
          <button type="button" class="text-btn" data-view="model">Model &amp; validation →</button>
        </div>
        <div class="kpi-grid">
          <div class="kpi"><div class="metric-label">Patients</div><strong>${meta.n_patients}</strong><small>adult synthetic patients in the cohort</small></div>
          <div class="kpi"><div class="metric-label">High-risk tier</div><strong>${high}</strong><small>${Math.round((high / total) * 100)}% meet the ${pctCut(cuts.high_min)} risk threshold</small></div>
          <div class="kpi"><div class="metric-label">Open care gaps</div><strong>${totalGaps.toLocaleString()}</strong><small>structured flags across the cohort</small></div>
          <div class="kpi"><div class="metric-label">Temporal holdout AUC</div><strong>${Number(tv.roc_auc || 0).toFixed(3)}</strong><small>purged holdout · ${tv.train_n || 0} historical landmarks → ${tv.n || 0} future snapshots</small></div>
        </div>
        <div class="cohort-grid">
          <section class="card card-pad">
            <div class="card-head">
              <div>
                <h2 class="card-title">Tier mix</h2>
                <p class="card-desc">Absolute probability bands set before validation: Low &lt;${pctCut(cuts.low_max)}, Medium ${pctCut(cuts.low_max)}–${pctCut(cuts.high_min)}, High ≥${pctCut(cuts.high_min)}</p>
              </div>
            </div>
            <div class="stack-bar" role="img" aria-label="Risk tier distribution: ${high} high, ${medium} medium, ${low} low">
              <i class="seg-high" style="width:${(high / total) * 100}%"></i>
              <i class="seg-medium" style="width:${(medium / total) * 100}%"></i>
              <i class="seg-low" style="width:${(low / total) * 100}%"></i>
            </div>
            <div class="tier-rows">
              <div class="tier-row"><i class="legend-dot high"></i><span>High</span><span class="tier-range">≥${pctCut(cuts.high_min)}</span><b>${high}</b><span class="tier-share">${Math.round((high / total) * 100)}%</span></div>
              <div class="tier-row"><i class="legend-dot medium"></i><span>Medium</span><span class="tier-range">${pctCut(cuts.low_max)}–${pctCut(cuts.high_min)}</span><b>${medium}</b><span class="tier-share">${Math.round((medium / total) * 100)}%</span></div>
              <div class="tier-row"><i class="legend-dot low"></i><span>Low</span><span class="tier-range">&lt;${pctCut(cuts.low_max)}</span><b>${low}</b><span class="tier-share">${Math.round((low / total) * 100)}%</span></div>
            </div>
            <p class="tier-mean">Mean predicted risk <b>${Math.round((meta.mean_risk || 0) * 100)}%</b> · observed 12-month event rate <b>${Math.round((meta.event_rate || 0) * 100)}%</b></p>
            <p class="explain-note">Tier cutoffs are fixed probability bands, not rank percentiles.</p>
          </section>
          <section class="card card-pad">
            <div class="card-head">
              <div>
                <h2 class="card-title">Most common gaps</h2>
                <p class="card-desc">Patient snapshots triggering each structured rule</p>
              </div>
            </div>
            <div class="gap-bars">
              ${topGaps
                .map(
                  (item) => `
                  <div class="gap-bar-row">
                    <span class="gap-name">${esc(item.title)}</span>
                    <span class="gap-count">${item.count}</span>
                    <span class="gap-bar-track"><i style="width:${Math.max(3, (item.count / maxGapCount) * 100)}%"></i></span>
                  </div>`
                )
                .join("")}
            </div>
          </section>
        </div>
        ${renderRiskDistributionCard(patients)}
        <section class="card card-pad table-wrap">
          <div class="card-head">
            <div>
              <h2 class="card-title">High-risk patients</h2>
              <p class="card-desc">Sorted by predicted 12-month risk · open a patient to inspect the reasoning and source record</p>
            </div>
            <span class="meta-text">${high} in high tier</span>
          </div>
          <table class="queue-table">
            <thead><tr><th>Patient</th><th>Age · sex</th><th>12-mo risk</th><th>Tier</th><th>Gaps</th><th>First gap</th></tr></thead>
            <tbody>${queueRows}</tbody>
          </table>
        </section>
      </div>`;
  }

  // ---------- Model view ----------
  function renderModel() {
    const m = state.metrics;
    const tv = m.temporal_validation || {};
    const cv = m.cv_metrics || {};
    const features = [...(m.features || [])].sort((a, b) => Math.abs(b.coefficient) - Math.abs(a.coefficient));
    const maxCoef = Math.max(1e-9, ...features.map((f) => Math.abs(f.coefficient)));
    const fmtBin = (bin) => String(bin).replace(/\d+\.\d+/g, (match) => Number(match).toFixed(2));
    const calRows = (tv.calibration_quintiles || [])
      .map(
        (row) => `<tr><td class="num">${esc(fmtBin(row.bin))}</td><td class="num">${row.n}</td><td class="num">${(row.mean_predicted * 100).toFixed(1)}%</td><td class="num">${(row.observed_rate * 100).toFixed(1)}%</td></tr>`
      )
      .join("");
    const guards = Object.entries(m.leakage_guard || {})
      .map(([key, text]) => `<li><b>${esc(key.replace(/_/g, " "))}.</b> ${esc(text)}</li>`)
      .join("");
    const threshold = tv.high_threshold || {};
    $("#view-root").innerHTML = `
      <div class="patient-view">
        <div class="page-head">
          <div>
            <h1>Model &amp; validation</h1>
            <p>An L2-regularized logistic model on ${m.feature_count} pre-snapshot features including utilization, active condition burden, eGFR, LDL and abnormal lab/vital flags. No patient labels are used as inputs; all features are locked at the snapshot and the outcome window is strictly prospective.</p>
          </div>
        </div>
        <div class="metric-grid">
          <div class="metric-card"><div class="metric-label">Temporal ROC-AUC</div><strong>${Number(tv.roc_auc || 0).toFixed(3)}</strong><small>${tv.n} future snapshots · ${tv.events} events</small></div>
          <div class="metric-card"><div class="metric-label">PR-AUC</div><strong>${Number(tv.pr_auc || 0).toFixed(3)}</strong><small>event prevalence ${(tv.event_rate * 100).toFixed(1)}%</small></div>
          <div class="metric-card"><div class="metric-label">Brier score</div><strong>${Number(tv.brier || 0).toFixed(3)}</strong><small>lower is better; calibration-sensitive</small></div>
          <div class="metric-card"><div class="metric-label">5-fold CV ROC-AUC</div><strong>${Number(cv.roc_auc || 0).toFixed(3)}</strong><small>patient-grouped OOF · ${cv.n_rows || 0} training landmarks</small></div>
        </div>
        <div class="model-grid">
          <div class="stack">
            <section class="card card-pad">
              <div class="card-head">
                <div>
                  <h2 class="card-title">Temporal validation</h2>
                  <p class="card-desc">Historical training landmarks ${esc(tv.train_snapshot_min || "2013-01-01")} → ${esc(tv.train_snapshot_max || "2017-01-01")} (${tv.train_n} rows · ${tv.train_events} events; outcome windows end ${esc(tv.train_window_end_max || "")}). Test snapshots ${esc(tv.test_snapshot_min || "")} → ${esc(tv.test_snapshot_max || "")} (${tv.n} rows · ${tv.events} events). No outcome-window overlap.</p>
                </div>
                <span class="meta-text">C = ${esc(tv.cv_selected_C)}</span>
              </div>
              <div class="metric-grid">
                <div class="metric-card"><div class="metric-label">Sensitivity</div><strong>${Math.round((threshold.sensitivity || 0) * 100)}%</strong><small>${threshold.tp || 0} of ${(threshold.tp || 0) + (threshold.fn || 0)} events caught</small></div>
                <div class="metric-card"><div class="metric-label">Specificity</div><strong>${Math.round((threshold.specificity || 0) * 100)}%</strong><small>${threshold.tn || 0} of ${(threshold.tn || 0) + (threshold.fp || 0)} non-events cleared</small></div>
                <div class="metric-card"><div class="metric-label">PPV</div><strong>${Math.round((threshold.ppv || 0) * 100)}%</strong><small>precision for High tier</small></div>
                <div class="metric-card"><div class="metric-label">NPV</div><strong>${Math.round((threshold.npv || 0) * 100)}%</strong><small>negative predictive value</small></div>
              </div>
              <table class="mini-table">
                <thead><tr><th>Predicted risk bin</th><th>n</th><th>Mean predicted</th><th>Observed event rate</th></tr></thead>
                <tbody>${calRows}</tbody>
              </table>
              <p class="explain-note">High-tier threshold ${pctCut(threshold.threshold || 0.3)} flags ${((threshold.flag_rate || 0) * 100).toFixed(1)}% of test snapshots (${threshold.flagged || 0} of ${tv.n}); chosen on training OOF for PPV ≥ ${Math.round((tv.threshold_selection?.target_ppv || 0.4) * 100)}% and sensitivity ≥ ${Math.round((tv.threshold_selection?.min_sensitivity || 0.25) * 100)}%. Top-decile case capture: ${Math.round((tv.top_decile_case_capture || 0) * 100)}%.</p>
            </section>
            <section class="card card-pad">
              <div class="card-head">
                <div>
                  <h2 class="card-title">What the pipeline guards</h2>
                </div>
              </div>
              <ul class="guard-list">${guards}</ul>
            </section>
          </div>
          <div class="stack">
            <section class="card card-pad">
              <div class="card-head">
                <div>
                  <h2 class="card-title">Final model weights</h2>
                  <p class="card-desc">Standardized coefficients from the model refit on all ${m.training_rows_all} aligned snapshots</p>
                </div>
              </div>
              <div class="feature-bars">
                ${features
                  .map(
                    (f) => `
                    <div class="feature-bar">
                      <span class="feature-name">${esc(f.label)}</span>
                      <span class="feature-coef">${f.coefficient >= 0 ? "+" : ""}${Number(f.coefficient).toFixed(3)}</span>
                      <span class="feature-track"><i style="width:${Math.max(2, (Math.abs(f.coefficient) / maxCoef) * 100)}%"></i></span>
                    </div>`
                  )
                  .join("")}
              </div>
              <p class="explain-note">Every retained coefficient is positive and clinically directional: utilization, procedure intensity, ambulatory use, active condition burden, eGFR <60, LDL ≥130, and abnormal lab/vital flags all increase predicted risk. Count features use log(1+x) to limit outlier dominance.</p>
            </section>
            <section class="card card-pad">
              <div class="card-head">
                <div>
                  <h2 class="card-title">Limitations</h2>
                </div>
              </div>
              <ul class="limitation-list">
                <li><b>Synthetic cohort.</b> Synthea reproduces care patterns approximately; coefficients and event rates are not clinical truth.</li>
                <li><b>Retrospective landmark choice.</b> The snapshot is 365 days before the last recorded event, so it guarantees a full follow-up window but is not a deployed real-time cutoff.</li>
                <li><b>No causal claims.</b> A feature contribution explains model output, not the effect of an intervention.</li>
                <li><b>Missingness is informative.</b> Missing labs are mean-imputed for the model; the care-gap layer separately flags absent or overdue measurements.</li>
                <li><b>LLM boundary.</b> The structured composer and optional LLM use the same citation contract; invalid or uncited claims are dropped before display.</li>
              </ul>
            </section>
          </div>
        </div>
        <section class="card card-pad" style="margin-top:16px">
          <div class="card-head">
            <div>
              <h2 class="card-title">End-to-end pipeline</h2>
            </div>
          </div>
          <div class="pipeline">
            <div class="pipe-step"><em>1</em><b>Temporal ingest</b><span>Clean encounters, conditions, medications, procedures, observations; normalize timestamps to UTC; align per patient.</span></div>
            <div class="pipe-step"><em>2</em><b>Locked snapshot</b><span>Choose a landmark; discard every row after it from features, trends, gaps, and brief evidence.</span></div>
            <div class="pipe-step"><em>3</em><b>Features &amp; gaps</b><span>Log-scaled utilization, burden features, and deterministic care-gap rules with source-row citations.</span></div>
            <div class="pipe-step"><em>4</em><b>Risk + attribution</b><span>L2 logistic model, absolute probability tiers, exact per-feature log-odds contributions.</span></div>
            <div class="pipe-step"><em>5</em><b>Grounded brief</b><span>Structured composer or optional LLM; every claim must map to a valid evidence key or it is dropped.</span></div>
          </div>
        </section>
      </div>`;
  }

  // ---------- Actions ----------
  function copyBrief() {
    if (!state.patient) return;
    const lines = [];
    for (const block of state.patient.brief.blocks || []) {
      lines.push(block.heading);
      for (const statement of block.statements || []) lines.push(statement.text);
      lines.push("");
    }
    const text = `${state.patient.patient.name} — 30-second brief\n\n${lines.join("\n")}`;
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(() => showToast("Brief copied to clipboard")).catch(() => showToast("Copy unavailable in this browser"));
    } else {
      showToast("Copy unavailable in this browser");
    }
  }

  // ---------- Global event wiring ----------
  function handleClick(event) {
    const commandTrigger = event.target.closest("#command-trigger");
    if (commandTrigger) {
      openCommand();
      return;
    }

    const commandItem = event.target.closest("[data-command-index]");
    if (commandItem) {
      executeCommand(state.commandItems[Number(commandItem.dataset.commandIndex)]);
      return;
    }

    if (event.target === $("#command-scrim")) {
      closeCommand();
      return;
    }

    const cite = event.target.closest("[data-cite-idx]");
    if (cite) {
      event.preventDefault();
      event.stopPropagation();
      const keys = state.citationStore[Number(cite.dataset.citeIdx)];
      if (keys) openEvidence(keys);
      return;
    }

    const evidenceEl = event.target.closest("[data-ev-key]");
    if (evidenceEl) {
      event.preventDefault();
      openEvidence([evidenceEl.dataset.evKey]);
      return;
    }

    const tierButton = event.target.closest("[data-tier-filter]");
    if (tierButton) {
      state.tierFilter = tierButton.dataset.tierFilter;
      renderTierFilters();
      renderPatientList();
      return;
    }

    const trendButton = event.target.closest("[data-trend-key]");
    if (trendButton) {
      state.trendKey = trendButton.dataset.trendKey;
      const layout = $("#trend-layout");
      if (layout && state.patient) layout.innerHTML = trendLayoutHtml(state.patient);
      return;
    }

    const viewButton = event.target.closest("[data-view]");
    if (viewButton) {
      event.preventDefault();
      setView(viewButton.dataset.view);
      return;
    }

    const patientRow = event.target.closest("[data-patient-id]");
    if (patientRow) {
      navigateToPatient(patientRow.dataset.patientId);
      return;
    }

    const tlFilter = event.target.closest("[data-tl-filter]");
    if (tlFilter) {
      state.timelineFilter = tlFilter.dataset.tlFilter;
      state.timelineLimit = 40;
      renderPatientView();
      return;
    }

    const action = event.target.closest("[data-action]");
    if (action) {
      const name = action.dataset.action;
      if (name === "copy-brief") copyBrief();
      if (name === "timeline-more") {
        state.timelineLimit += 50;
        renderPatientView();
      }
      if (name === "drawer-show-all") {
        state.drawerLimit = state.drawerKeys.length;
        renderDrawer();
      }
      return;
    }

    if (event.target.closest("#drawer-close") || event.target === $("#drawer-scrim")) {
      closeDrawer();
      return;
    }
  }

  async function init() {
    try {
      if ("scrollRestoration" in history) history.scrollRestoration = "manual";
      const [cohort, metrics] = await Promise.all([fetchJSON("/api/cohort"), fetchJSON("/api/metrics")]);
      state.cohort = cohort;
      state.metrics = metrics;
      renderSidebarMeta();
      renderPatientList();
      await route();
    } catch (error) {
      $("#view-root").innerHTML = `<div class="card card-pad"><h2 class="card-title">Unable to load cohort</h2><p class="card-desc">${esc(error.message)}</p><p class="card-desc">Run <code>python -m pipeline.build_dataset</code> and refresh.</p></div>`;
    }
  }

  // Static listeners
  document.addEventListener("click", handleClick);
  document.addEventListener("keydown", (event) => {
    if (state.drawerKeys.length) {
      if (event.key === "Escape") closeDrawer();
      return;
    }
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (state.commandOpen) closeCommand();
      else openCommand();
      return;
    }
    if (state.commandOpen) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeCommand();
        return;
      }
      if (event.key === "ArrowDown") {
        event.preventDefault();
        const count = state.commandItems.length;
        if (count) {
          state.commandIndex = (state.commandIndex + 1) % count;
          renderCommandResults();
        }
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        const count = state.commandItems.length;
        if (count) {
          state.commandIndex = (state.commandIndex - 1 + count) % count;
          renderCommandResults();
        }
        return;
      }
      if (event.key === "Enter") {
        event.preventDefault();
        executeCommand(state.commandItems[state.commandIndex]);
        return;
      }
      return;
    }
    if (event.key === "/" && !["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) {
      event.preventDefault();
      $("#patient-search")?.focus();
    }
    if (event.key === "Enter" && event.target.matches?.("tr[data-patient-id]")) {
      navigateToPatient(event.target.dataset.patientId);
    }
  });
  $("#patient-search").addEventListener(
    "input",
    debounce((event) => {
      state.search = event.target.value.trim().toLowerCase();
      renderPatientList();
    }, 70)
  );
  $("#command-input").addEventListener("input", () => {
    state.commandIndex = 0;
    renderCommandResults();
  });
  $("#mobile-menu").addEventListener("click", () => $("#sidebar").classList.toggle("open"));
  window.addEventListener("hashchange", () => route());

  init();
})();

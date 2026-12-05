// AI countries page: reads data/countries.json (format: docs/data-schema.md).
(function () {
  "use strict";

  const STATUS_CLASS = { 1: "is-success", 2: "is-info", 3: "is-warning" };
  const REGIONS = {
    I: "RA I Africa", II: "RA II Asia", III: "RA III South America",
    IV: "RA IV North & Central America, Caribbean", V: "RA V South-West Pacific", VI: "RA VI Europe",
  };
  const KIND = { NMHS: "NMHS", other_public: "other public institution" };
  const REASONS = {
    no_public_institution: "no report about a public institution using AI",
    not_confirmed: "claims not confirmed by the check",
    pending: "waiting for the next weekly check",
    manual: "removed after manual review",
  };

  const $ = (id) => document.getElementById(id);
  const state = { data: null, status: "" };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");
  const fmtDate = (d) => (d ? new Date(d + "T12:00:00Z").toLocaleDateString("en-GB",
    { year: "numeric", month: "short", day: "numeric" }) : "");
  const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");

  function renderSummary() {
    const d = state.data;
    $("summary").innerHTML = Object.keys(d.status_labels).map((s) =>
      '<div class="column is-12-mobile is-4-tablet"><a href="#" role="button" aria-pressed="' + (state.status === s) +
      '" class="box status-box' + (state.status === s ? " is-selected" : "") + '" data-status="' + s + '">' +
      '<span class="tag ' + STATUS_CLASS[s] + '">' + s + '</span> <span class="status-count">' + (d.counts[s] || 0) +
      '</span><br><span class="is-size-7">' + esc(d.status_labels[s]) + "</span></a></div>").join("");
  }

  function matches(c, f) {
    if (state.status && String(c.status) !== state.status) return false;
    if (f.region && c.wmo_region !== f.region) return false;
    if (f.hideSingle && c.single_report) return false;
    const text = [c.name, c.summary, c.note].concat(c.reports.map((r) =>
      [r.institution, r.product, r.title, r.title_en].join(" "))).join(" ").toLowerCase();
    return f.q.split(/\s+/).every((w) => text.includes(w));
  }

  function row(c) {
    const flags = (c.manual ? '<br><span class="tag is-link is-light mt-1">Manually reviewed</span>' : "") +
      (c.single_report ? '<br><span class="tag review mt-1">Based on one article</span>' : "") +
      (c.claims_waiting ? '<br><span class="tag is-light mt-1">New reports to be checked</span>' : "");
    const reports = c.reports.map((r) =>
      '<li><span class="stage-' + esc(r.stage) + '"><strong>' + esc(r.stage) + "</strong></span>: " +
      esc(r.product) + " — " + esc(r.institution) + ' <span class="has-text-grey">(' +
      esc(KIND[r.institution_type] || r.institution_type) + ")</span><br>" +
      '<span class="has-text-grey">Check: ' + esc(r.reason) +
      (r.claimed_stage !== r.stage ? " (first extracted as “" + esc(r.claimed_stage) + "”, lowered by the check)" : "") +
      '</span><br><span class="lang-badge">' + esc(r.language) + '</span><a href="' + esc(safeUrl(r.url)) +
      '" target="_blank" rel="noopener noreferrer">' + esc(r.title) + '</a> <span class="has-text-grey">— ' +
      esc(r.source_name) + ", " + esc(fmtDate(r.date)) + "</span>" +
      (r.language !== "en" && r.title_en ? '<br><span class="has-text-grey">' + esc(r.title_en) + "</span>" : "") +
      "</li>").join("");
    return '<tr class="product-row" data-code="' + esc(c.code) + '">' +
      '<td><button type="button" class="button is-small is-white toggle" aria-expanded="false" aria-label="Show reports for ' +
      esc(c.name) + '">▸</button></td>' +
      "<td><strong>" + esc(c.name) + '</strong><br><span class="is-size-7 has-text-grey">RA ' + esc(c.wmo_region) + "</span></td>" +
      '<td><span class="tag ' + STATUS_CLASS[c.status] + '">' + c.status + " · " + esc(c.status_label) + "</span>" + flags + "</td>" +
      '<td class="is-size-7">' + esc(c.summary) + (c.note ? (c.summary ? "<br>" : "") +
        "<strong>Review note:</strong> " + esc(c.note) : "") + (c.note_sources.length ? " Sources: " +
        c.note_sources.map((u, i) => '<a href="' + esc(safeUrl(u)) + '" target="_blank" rel="noopener noreferrer">' +
          (i + 1) + "</a>").join(", ") : "") + "</td>" +
      '<td class="is-size-7">' + (c.manual ? "Set manually" : plural(c.n_supporting_articles, "article")) +
      "<br>" + esc(fmtDate(c.last_evidence)) + "</td></tr>" +
      '<tr class="detail-row" data-code="' + esc(c.code) + '" hidden><td></td><td colspan="4">' +
      (c.manual && c.automatic_status !== c.status ? '<p class="is-size-7 mb-2">Automatic status before review: ' +
        esc(c.automatic_status ? c.automatic_status + " · " + state.data.status_labels[c.automatic_status] : "none") + "</p>" : "") +
      (c.manual && reports ? '<p class="is-size-7 mb-1"><strong>Reports in the news archive</strong> (not the basis of the reviewed status):</p>' : "") +
      (reports ? '<ul class="sources is-size-7">' + reports + "</ul>" : '<p class="has-text-grey is-size-7">No checked reports.</p>') +
      "</td></tr>";
  }

  function render() {
    renderSummary();
    const f = { q: $("f-search").value.trim().toLowerCase(), region: $("f-region").value,
                hideSingle: $("f-single").checked };
    const list = state.data.countries.filter((c) => matches(c, f));
    $("country-rows").innerHTML = list.map(row).join("") ||
      '<tr><td colspan="5" class="has-text-grey">No countries match these filters.</td></tr>';
    $("result-count").textContent = list.length + (list.length === 1 ? " country" : " countries") +
      (state.status ? " · status " + state.status + " (" + state.data.status_labels[state.status] + ")" : "");
  }

  function renderUnclassified() {
    const groups = {};
    state.data.unclassified.forEach((u) => (groups[u.reason] = groups[u.reason] || []).push(
      u.name + (u.note ? " (" + u.note + ")" : "")));
    $("unclassified").hidden = !state.data.unclassified.length;
    $("unclassified-list").innerHTML = Object.keys(groups).map((r) =>
      "<strong>" + esc((REASONS[r] || r).replace(/^\w/, (x) => x.toUpperCase())) + ":</strong> " +
      esc(groups[r].join(", "))).join("<br>");
  }

  async function init() {
    let d;
    try {
      const r = await fetch("data/countries.json", { cache: "no-cache" });
      if (!r.ok) throw new Error("HTTP " + r.status);
      d = await r.json();
    } catch (e) {
      $("loading").hidden = true;
      $("last-updated").textContent = "unavailable";
      $("archive-start").textContent = "October 2026";
      $("status-banner").innerHTML = '<div class="notification is-warning">The country list is not available yet (' +
        esc(e.message) + "). It is built every Monday from the AI News archive.</div>";
      return;
    }
    state.data = d;
    $("last-updated").textContent = d.last_checked_at ? new Date(d.last_checked_at).toLocaleString("en-GB",
      { timeZone: "Europe/Zurich", year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "not yet";
    $("archive-start").textContent = fmtDate(d.archive_start);
    $("min-products").textContent = plural(d.integrated_min_products, "AI product");
    $("status2-extra").hidden = d.integrated_min_products < 2;
    const present = new Set(d.countries.map((c) => c.wmo_region));
    $("f-region").innerHTML = '<option value="">All regions</option>' + Object.keys(REGIONS)
      .filter((r) => present.has(r)).map((r) => '<option value="' + r + '">' + esc(REGIONS[r]) + "</option>").join("");
    $("filters").addEventListener("input", render);
    $("filters").addEventListener("submit", (e) => e.preventDefault());
    $("filters").addEventListener("reset", () => { state.status = ""; setTimeout(render, 0); });
    $("summary").addEventListener("click", (e) => {
      const a = e.target.closest("[data-status]");
      if (!a) return;
      e.preventDefault();
      state.status = state.status === a.dataset.status ? "" : a.dataset.status;
      render();
    });
    $("country-rows").addEventListener("click", (e) => {
      const tr = e.target.closest("tr.product-row");
      if (!tr || e.target.closest("a")) return;
      const detail = tr.nextElementSibling;
      const btn = tr.querySelector(".toggle");
      detail.hidden = !detail.hidden;
      btn.textContent = detail.hidden ? "▸" : "▾";
      btn.setAttribute("aria-expanded", String(!detail.hidden));
    });
    $("loading").hidden = true;
    renderUnclassified();
    render();
  }

  document.addEventListener("DOMContentLoaded", init);
})();

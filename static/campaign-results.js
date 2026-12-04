"use strict";

// AI Campaign Studio → Results: every Studio campaign with its engagement numbers, and the full engagement
// report for one of them. Routes: #campaigns/assistant/results and #campaigns/assistant/results/{id}.
// The report itself is campaigns.js's mountEngagement, shared through window.CampaignEngagement.
(() => {
  const studio = $("#campaign-assistant");
  const listPane = $("#assistant-results-list");
  const reportPane = $("#assistant-results-report");
  const resultsPane = $("#assistant-results");
  const tabs = $$("[data-studio-view]", $("#assistant-view-tabs"));
  const count = value => Number(value || 0).toLocaleString();
  const percent = value => (Number(value) || 0).toFixed(1) + "%";
  let view = "";       // "" (not on Studio) | "build" | "list" | "report"
  let reportId = 0;
  let listSeq = 0;
  let reportSeq = 0;

  function parseRoute() {
    const [page, studioPart, results, id] = location.hash.replace(/^#/, "").split("/");
    if (page !== "campaigns" || studioPart !== "assistant") return {view: ""};
    if (results !== "results") return {view: "build"};
    return /^\d+$/.test(id || "") ? {view: "report", id: Number(id)} : {view: "list"};
  }

  // "Off" where the campaign was sent without that kind of tracking (and nothing was recorded anyway).
  function rateCells(run) {
    const m = run.metrics || {};
    const opens = run.open_tracking !== false, clicks = run.click_tracking !== false;
    const rate = (key, part, on) => !on && !m[part] ? "Off" : percent(m[key]);
    return [count(m.sent), rate("open_rate", "opened", opens), rate("click_rate", "clicked", clicks),
      !(opens && clicks) && !m.clicked ? "Off" : percent(m.ctor), percent(m.reply_rate)];
  }

  function renderList(runs) {
    const {phase, badge} = window.CampaignEngagement;
    const body = $("#assistant-results-rows");
    body.replaceChildren();
    if (!runs.length) {
      const row = node("tr");
      const cell = node("td", undefined, "pill studio-results-empty");
      cell.colSpan = 7;
      cell.append("No campaigns yet. ");
      const build = node("a", "Build your first campaign");
      build.href = "#campaigns/assistant";
      cell.append(build, ".");
      row.append(cell);
      body.append(row);
      return;
    }
    for (const run of runs) {
      const [label, tone] = phase(run);
      const name = node("div", undefined, "campaign-table-name");
      const link = node("a", run.name || "Untitled campaign");
      link.href = "#campaigns/assistant/results/" + run.id;
      name.append(link, node("small", count(run.eligible) + " recipients · Launched " + campaignDate(run.created)));
      const [sent, open, click, ctor, reply] = rateCells(run);
      const row = node("tr");
      for (const value of [name, sent, open, click, ctor, reply, badge(label, tone)]) {
        const cell = node("td");
        if (value instanceof Node) cell.append(value); else cell.textContent = value;
        row.append(cell);
      }
      body.append(row);
    }
  }

  async function loadList() {
    const seq = ++listSeq;
    const data = await api("/api/campaigns/performance");
    if (seq === listSeq && view === "list") renderList(data.bulk || []);
  }

  async function loadReport() {
    const seq = ++reportSeq;
    const id = reportId;
    const {phase, badge, mount} = window.CampaignEngagement;
    const data = await api("/api/campaigns/bulk/" + id);
    if (seq !== reportSeq || view !== "report") return;
    const [label, tone] = phase({...data, metrics: data.metrics || {}});
    $("#assistant-report-title").textContent = data.name;
    $("#assistant-report-meta").replaceChildren(badge("Email", "violet"), badge(label, tone),
      ...(data.open_tracking === false || data.click_tracking === false ?
        [badge(data.open_tracking === false && data.click_tracking === false ? "Tracking off" : "Partial tracking", "muted")] : []));
    $("#assistant-report-sub").textContent = [data.audience?.label || data.audience?.list_name || "",
      count(data.eligible) + " recipients", "Launched " + campaignDate(data.created)].filter(Boolean).join(" · ");
    $("#assistant-report-full").href = "#campaigns/bulk/" + id;
    mount($("#assistant-report-engagement"), "/api/campaigns/bulk/" + id);
  }

  function show() {
    const next = parseRoute();
    const changed = next.view !== view || (next.id || 0) !== reportId;
    view = next.view;
    reportId = next.id || 0;
    const results = view === "list" || view === "report";
    studio.classList.toggle("is-results", results);
    for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.studioView === (results ? "results" : "build")));
    resultsPane.hidden = !results;
    listPane.hidden = view !== "list";
    reportPane.hidden = view !== "report";
    if (!changed || !results) return;
    window.scrollTo(0, 0);
    const fail = error => flash(error.message, true);
    if (view === "list") void loadList().catch(fail);
    else {
      $("#assistant-report-title").textContent = "Loading campaign…";
      $("#assistant-report-meta").replaceChildren();
      $("#assistant-report-sub").textContent = "";
      $("#assistant-report-engagement").replaceChildren();
      void loadReport().catch(fail);
    }
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      location.hash = tab.dataset.studioView === "results" ? "campaigns/assistant/results" : "campaigns/assistant";
    });
  }
  $("#assistant-results-refresh").addEventListener("click", event => run(event.currentTarget, loadList));
  $("#assistant-report-refresh").addEventListener("click", event => run(event.currentTarget, loadReport));
  window.addEventListener("hashchange", show);
  document.addEventListener("gd:navigate", show);
  show();
})();

"use strict";

(() => {
  const form = $("#campaign-planner-form");
  const fields = form.elements;
  const review = $("#campaign-review");
  const tester = $("#campaign-test-dialog");
  const testForm = $("#campaign-test-form");
  const limits = {email: 5, sms: 3};
  const facts = ["outcome", "first_step", "quick_win", "proof", "turnaround", "effort"];
  const zones = ["America/New_York", "America/Chicago", "America/Denver", "America/Phoenix",
    "America/Los_Angeles", "America/Anchorage", "Pacific/Honolulu", "America/Toronto",
    "America/Vancouver", "Europe/London", "UTC"];
  const channelLabel = channel => channel === "sms" ? "SMS" : "Email";
  const formatCount = count => Number(count || 0).toLocaleString();
  const titleForStep = step => step ? "Follow-up " + step : "Initial message";
  let route = "";
  let loadController;
  let draftRequest;
  let draft;
  let revision = 0;
  let copyTarget;
  let draftRows = [];
  let overviewFilter = "all";
  let perf = null;
  let bulkReport = null;
  let bulkPollTimer = 0;
  let report;
  let reviewState;
  let testState;
  let savedSegments = [];
  let segmentRequest;
  let facetRequest;
  let inlineCriteria = {filters: {}};
  let availableNiches = [];
  let audienceCounts;
  let lastSplit;
  let nicheCopy = new Map();
  const plannerRoster = SegmentUI.roster($("#campaign-planner-roster"), {onPage: showAudienceCounts});
  const reviewRoster = SegmentUI.roster($("#campaign-review-roster"));
  const primaryFilters = SegmentUI.filterMenus($("#campaign-primary-filters"), changeInlineFilter, SegmentUI.primaryFields);
  const moreFilters = SegmentUI.filterMenus($("#campaign-more-filters"), changeInlineFilter, SegmentUI.otherFields);
  const nicheChoice = $("#campaign-niche-choice");
  const nicheSubject = $("#campaign-niche-subject");
  const nicheBody = $("#campaign-niche-body");

  function routeForPage() {
    return location.hash.slice(1).split("/");
  }

  function link(label, href, className) {
    const anchor = node("a", label, className);
    anchor.href = href;
    return anchor;
  }

  function badge(label, tone = "") {
    return node("span", label, "campaign-badge" + (tone ? " campaign-badge-" + tone : ""));
  }

  function audienceSelection() {
    const base = {channel: fields.channel.value, stage: fields.stage.value};
    if (fields.audience_mode.value === "list") return {...base, list_id: Number(fields.list_id.value)};
    const segment_id = Number(fields.segment_id.value);
    return segment_id ? {...base, list_id: 0, segment_id} : {...base, list_id: 0, criteria: inlineCriteria};
  }

  function hasAudience(data) {
    return Boolean(data.list_id || data.segment_id || SegmentUI.valid(data.criteria?.filters || {}));
  }

  function showAudienceCounts(data) {
    audienceCounts = data?.excludes;
    availableNiches = data?.niches || [];
    syncAudienceControls();
    syncNicheChoices();
  }

  function syncAudienceControls() {
    const isList = fields.audience_mode.value === "list";
    const selected = savedSegments.find(item => String(item.id) === fields.segment_id.value);
    const usesSaved = Boolean(Number(fields.segment_id.value));
    $("#campaign-list-controls").hidden = !isList;
    $("#campaign-segment-controls").hidden = isList;
    $("#campaign-inline-segment").hidden = usesSaved;
    $("#campaign-edit-segment").hidden = !selected;
    const hint = $("#campaign-selected-segment");
    hint.hidden = !usesSaved;
    hint.textContent = selected ? "Uses the saved segment’s current filters." : "Choose an available segment.";
    const inherited = $("#campaign-inline-scope");
    const list = state.lists.find(item => item.id === inlineCriteria.list_id);
    inherited.textContent = [list?.name, inlineCriteria.q ? "Search “" + inlineCriteria.q + "”" : "",
      inlineCriteria.stage ? "Pipeline stage: " + inlineCriteria.stage : "",
      inlineCriteria.called && (inlineCriteria.called === "called" ? "Called prospects" : "Uncalled prospects"),
    ].filter(Boolean).join(" · ");
    inherited.hidden = !inherited.textContent;
    $("#campaign-split-drafts").hidden = fields.channel.value !== "email" || !hasAudience(audienceSelection());
    $("#campaign-side-audience").textContent = audienceCounts ? formatCount(audienceCounts.eligible) + " eligible of " +
      formatCount(audienceCounts.channel_total) : (isList ? "Choose a list" : "Choose a segment or filters");
  }

  function renderNicheCopy() {
    const copy = nicheCopy.get(nicheChoice.value);
    nicheSubject.value = copy?.subject || "";
    nicheBody.value = copy?.body || "";
  }

  function syncNicheChoices() {
    const previous = nicheChoice.value;
    const choices = new Map(availableNiches.map(item => [item.value, item.label]));
    for (const slug of nicheCopy.keys()) if (!choices.has(slug)) choices.set(slug, slug || "Unassigned");
    $("#campaign-niche-copy").hidden = fields.channel.value !== "email" || (choices.size < 2 && !nicheCopy.size);
    nicheChoice.replaceChildren(...[...choices].map(([key, label]) => new Option(label, key)));
    if (choices.has(previous)) nicheChoice.value = previous;
    renderNicheCopy();
  }

  function setSegmentChoices(selection) {
    const options = savedSegments.map(item => new Option(item.name, item.id));
    if (Number(selection) && !savedSegments.some(item => String(item.id) === String(selection))) {
      options.push(new Option("Saved segment " + selection, selection));
    }
    fields.segment_id.replaceChildren(new Option("Custom filters", "0"), ...options);
    fields.segment_id.value = String(selection || 0);
  }

  async function loadSavedSegments() {
    segmentRequest?.abort();
    segmentRequest = new AbortController();
    const {signal} = segmentRequest;
    try {
      const data = await api("/api/segments", undefined, {signal});
      if (!signal.aborted) {
        savedSegments = data.segments;
        setSegmentChoices(fields.segment_id.value);
        syncAudienceControls();
      }
    } catch (error) {
      if (!signal.aborted) flash(error.message, true);
    }
  }

  async function loadInlineOptions(selection) {
    facetRequest = new AbortController();
    const {signal} = facetRequest;
    try {
      const data = await api("/api/segments/preview", selection, {signal});
      if (signal.aborted) return;
      primaryFilters.render(data.options, inlineCriteria.filters);
      moreFilters.render(data.options, inlineCriteria.filters);
      if (selection.channel === "email" && hasAudience(selection)) plannerRoster.show(selection, data);
    } catch (error) {
      if (!signal.aborted) flash(error.message, true);
    }
  }

  function showPlannerRoster() {
    if (!route.startsWith("planner")) return;
    facetRequest?.abort();
    showAudienceCounts(null);
    const selection = audienceSelection();
    const inline = Boolean(selection.criteria);
    if (inline) void loadInlineOptions(selection);
    plannerRoster.show(hasAudience(selection) && (!inline || selection.channel === "sms") ? selection : null);
  }

  function changeInlineFilter(key, values) {
    inlineCriteria = SegmentUI.withFilter(inlineCriteria, key, values);
    fields.after_contact_id.value = 0;
    showPlannerRoster();
    changed();
  }

  function applyAudience(selection) {
    if (!selection) return;
    fields.audience_mode.value = "segment";
    inlineCriteria = selection.criteria || {filters: {}};
    setSegmentChoices(selection.segment_id || 0);
    fields.after_contact_id.value = 0;
    showPlannerRoster();
    changed();
  }

  function metricCards(container, data) {
    $(container).replaceChildren(...data.map(([label, value, glyph]) => {
      const card = node("div", undefined, "campaign-metric");
      const top = node("div", undefined, "campaign-metric-label");
      top.append(node("span", label), icon(glyph));
      card.append(top, node("strong", formatCount(value)));
      return card;
    }));
  }

  const percent = value => (Number(value) || 0).toFixed(1) + "%";
  const RATE_INFO = [
    ["send_rate", "Send rate", "reached", "audience", "recipients reached", "send"],
    ["fail_rate", "Fail rate", "failed", "attempts", "sends failed or bounced", "triangle-alert"],
    ["open_rate", "Open rate", "opened", "reached", "recipients opened", "mail"],
    ["reply_rate", "Reply rate", "replied", "reached", "recipients replied", "message-square"],
    ["close_rate", "Close rate", "closed", "reached", "recipients closed (won)", "calendar-check"],
  ];

  function rateCards(container, metrics, {openTracking = true} = {}) {
    const target = $(container);
    if (!target) return;
    if (!metrics) { target.replaceChildren(); return; }
    target.replaceChildren(...RATE_INFO.map(([key, label, part, whole, caption, glyph]) => {
      const card = node("div", undefined, "campaign-rate campaign-rate-" + key.replace("_rate", ""));
      const top = node("div", undefined, "campaign-metric-label");
      top.append(node("span", label), icon(glyph));
      const value = node("strong", key === "open_rate" && !openTracking && !metrics.opened ? "Off" : percent(metrics[key]));
      const bar = node("div", undefined, "campaign-rate-bar");
      const fill = node("span");
      fill.style.width = Math.min(100, Number(metrics[key]) || 0) + "%";
      bar.append(fill);
      card.append(top, value, bar, node("small", formatCount(metrics[part]) + " of " + formatCount(metrics[whole]) + " " + caption));
      card.title = label + ": " + formatCount(metrics[part]) + " ÷ " + formatCount(metrics[whole]);
      return card;
    }));
  }

  // ---------------------------------------------------------------------------
  // Engagement analytics (BUILD_PLAN §2.4 / §2.5)
  // ---------------------------------------------------------------------------
  // TEMPORARY FIXTURE — delete `engagementFixture` and the one line in
  // `fetchEngagement` that calls it once T4's /engagement API has merged.
  function engagementFixture({bucket, includeBots}) {
    const now = Math.floor(Date.now() / 1000);
    const hourly = bucket === "hour";
    const step = hourly ? 3600 : 86400;
    const count = hourly ? 48 : 14;
    const start = Math.floor(now / step) * step - (count - 1) * step;
    const points = Array.from({length: count}, (_, i) => ({t: start + i * step,
      opens: Math.round((hourly ? 9 : 120) * (1 + Math.sin(i / 3)) + 2 + i % 4),
      clicks: Math.round((hourly ? 2 : 28) * (1 + Math.cos(i / 4)) + i % 3)}));
    const metrics = (sent, opened, clicked, replied, unsub, bounced) => ({sent, delivered: sent, opened,
      opens_total: Math.round(opened * 1.6), machine_opens: Math.round(opened * .4), clicked, clicks_total: Math.round(clicked * 1.3),
      replied, unsubscribed: unsub, bounced, complained: 0, open_rate: opened / sent * 100, click_rate: clicked / sent * 100,
      ctor: opened ? clicked / opened * 100 : 0, reply_rate: replied / sent * 100, unsubscribe_rate: unsub / sent * 100,
      bounce_rate: bounced / (sent + bounced) * 100, complaint_rate: 0});
    const recent = [
      {at: now - 120, kind: "click", contact_id: 1, name: "Alice Nguyen", email: "alice@acme.test", url: "https://acme.test/book", agent: "human"},
      {at: now - 600, kind: "open", contact_id: 2, name: "", email: "bob@acme.test", url: "", agent: "human"},
      {at: now - 900, kind: "click", contact_id: 3, name: "Cara Diaz", email: "cara@acme.test", url: "https://acme.test/pricing", agent: "human"},
      {at: now - 5000, kind: "click", contact_id: 1999, name: "Dan Lee", email: "dan@legacy.test", url: "https://acme.test/old-post", agent: "human"},
    ];
    if (includeBots) recent.splice(1, 0, {at: now - 300, kind: "click", contact_id: 4, name: "Eve Park", email: "eve@acme.test",
      url: "https://acme.test/book", agent: "bot"}, {at: now - 301, kind: "open", contact_id: 5, name: "Finn Ode", email: "finn@acme.test", url: "", agent: "proxy"});
    return {tracking: {opens: true, clicks: true}, totals: metrics(400, 212, 61, 18, 3, 6),
      steps: [{step: 0, ...metrics(400, 180, 48, 12, 2, 5)}, {step: 1, ...metrics(310, 90, 13, 6, 1, 1)}],
      variants: {A: metrics(200, 98, 24, 8, 1, 3), B: metrics(200, 114, 37, 10, 2, 3)},
      links: [{url: "https://acme.test/book", label: "Book a call", clicked: 34, clicks_total: 44, share: 55.7},
        {url: "https://acme.test/pricing", label: "", clicked: 17, clicks_total: 21, share: 26.6},
        {url: "https://acme.test/old-post", label: "Read the case study", clicked: 7, clicks_total: 14, share: 17.7}],
      timeline: {bucket, points}, recent};
  }

  async function fetchEngagement(base, {bucket, includeBots}) {
    const query = new URLSearchParams({...(bucket ? {bucket} : {}), ...(includeBots ? {include_bots: "1"} : {})});
    void base; void query;
    return engagementFixture({bucket: bucket || "hour", includeBots}); // FIXTURE: replace with api(base + "/engagement?" + query)
  }

  const KPI = [
    ["sent", "Sent", "send", "sent", null], ["open_rate", "Open rate", "mail", "opened", "sent"],
    ["click_rate", "Click rate", "mail-search", "clicked", "sent"], ["ctor", "Click-to-open", "mail-search", "clicked", "opened"],
    ["reply_rate", "Reply rate", "message-square", "replied", "sent"], ["unsubscribe_rate", "Unsubscribe rate", "mail", "unsubscribed", "sent"],
    ["bounce_rate", "Bounce rate", "triangle-alert", "bounced", "sent"],
  ];
  const SVG = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs = {}, className) => {
    const el = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    if (className) el.setAttribute("class", className);
    return el;
  };
  const section = (title, hint, ...children) => {
    const panel = node("section", undefined, "panel campaign-table-panel");
    const head = node("div", undefined, "section-head");
    const text = node("div");
    text.append(node("h2", title), ...(hint ? [node("p", hint)] : []));
    head.append(text);
    panel.append(head, ...children);
    return panel;
  };
  const tableWrap = (headers, body) => {
    const wrap = node("div", undefined, "table-wrap campaign-table");
    const table = node("table");
    const head = node("tr");
    for (const h of headers) { const th = node("th", h); th.scope = "col"; head.append(th); }
    table.append(node("thead"), body);
    table.firstChild.append(head);
    wrap.append(table);
    return wrap;
  };
  const fillRows = (body, records, columns, empty) => {
    body.replaceChildren();
    if (!records.length) {
      const row = node("tr"); const cell = node("td", empty, "pill"); cell.colSpan = columns; row.append(cell); body.append(row);
    }
    for (const record of records) {
      const row = node("tr");
      for (const value of record) {
        const cell = node("td");
        if (value instanceof Node) cell.append(value); else cell.textContent = value ?? "—";
        row.append(cell);
      }
      body.append(row);
    }
  };
  const segmented = (label, options, current, onPick) => {
    const group = node("div", undefined, "eng-toggle");
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", label);
    for (const [value, text] of options) {
      const button = node("button", text, "secondary eng-toggle-btn");
      button.type = "button";
      button.setAttribute("aria-pressed", String(value === current));
      button.addEventListener("click", () => onPick(value));
      group.append(button);
    }
    return group;
  };

  function engagementKpis(data) {
    const t = data.totals, {opens, clicks} = data.tracking;
    const off = {open_rate: !opens, click_rate: !clicks, ctor: !opens || !clicks};
    const cards = KPI.map(([key, label, glyph, part, whole]) => {
      const card = node("div", undefined, "campaign-rate eng-kpi");
      const top = node("div", undefined, "campaign-metric-label");
      top.append(node("span", label), icon(glyph));
      const disabled = off[key] && !t[part];
      card.append(top, node("strong", disabled ? "Off" : key === "sent" ? formatCount(t.sent) : percent(t[key])),
        node("small", disabled ? "Tracking is off" : whole ? formatCount(t[part]) + " of " + formatCount(t[whole]) + " " + part : "emails accepted"));
      return card;
    });
    const wrap = node("div", undefined, "campaign-rates eng-kpis");
    wrap.setAttribute("aria-label", "Engagement rates");
    wrap.append(...cards);
    const note = node("p", t.machine_opens ? formatCount(t.machine_opens) + " machine opens (Apple Privacy) — not counted in open rate." : "", "campaign-hint eng-note");
    note.hidden = !t.machine_opens;
    return [wrap, note];
  }

  const shortDate = (t, bucket) => new Date(t * 1000).toLocaleString([], bucket === "hour" ?
    {month: "short", day: "numeric", hour: "numeric"} : {month: "short", day: "numeric"});

  function engagementChart(data, view) {
    const {points, bucket} = data.timeline;
    const W = 720, H = 240, m = {l: 40, r: 12, t: 12, b: 26};
    const top = Math.max(4, ...points.flatMap(p => [p.opens, p.clicks]));
    const niceTop = Math.ceil(top / 4) * 4;
    const x = i => m.l + (points.length < 2 ? 0 : i * (W - m.l - m.r) / (points.length - 1));
    const y = v => m.t + (H - m.t - m.b) * (1 - v / niceTop);
    const wrap = node("div", undefined, "eng-chart");
    const svg = svgEl("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Opens and clicks over time"}, "eng-svg");
    for (let g = 0; g <= 4; g++) {
      const value = niceTop * g / 4;
      svg.append(svgEl("line", {x1: m.l, x2: W - m.r, y1: y(value), y2: y(value)}, "eng-grid"));
      const label = svgEl("text", {x: m.l - 6, y: y(value) + 4, "text-anchor": "end"}, "eng-axis");
      label.textContent = formatCount(value);
      svg.append(label);
    }
    const ticks = Math.min(points.length, 6);
    for (let k = 0; k < ticks; k++) {
      const i = ticks < 2 ? 0 : Math.round(k * (points.length - 1) / (ticks - 1));
      const label = svgEl("text", {x: x(i), y: H - 6, "text-anchor": k === 0 ? "start" : k === ticks - 1 ? "end" : "middle"}, "eng-axis");
      label.textContent = shortDate(points[i].t, bucket);
      svg.append(label);
    }
    for (const key of ["opens", "clicks"]) {
      if (!data.tracking[key]) continue;
      svg.append(svgEl("polyline", {points: points.map((p, i) => x(i).toFixed(1) + "," + y(p[key]).toFixed(1)).join(" ")}, "eng-line eng-line-" + key));
    }
    const hair = svgEl("line", {y1: m.t, y2: H - m.b, visibility: "hidden"}, "eng-hair");
    const dots = ["opens", "clicks"].map(key => svgEl("circle", {r: 4, visibility: "hidden"}, "eng-dot eng-dot-" + key));
    svg.append(hair, ...dots);
    const hit = svgEl("rect", {x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent", tabindex: 0}, "eng-hit");
    svg.append(hit);
    const tip = node("div", undefined, "eng-tip");
    tip.hidden = true;
    const show = index => {
      const p = points[index];
      hair.setAttribute("x1", x(index)); hair.setAttribute("x2", x(index)); hair.setAttribute("visibility", "visible");
      ["opens", "clicks"].forEach((key, k) => {
        dots[k].setAttribute("cx", x(index)); dots[k].setAttribute("cy", y(p[key]));
        dots[k].setAttribute("visibility", data.tracking[key] ? "visible" : "hidden");
      });
      tip.replaceChildren(node("small", shortDate(p.t, bucket)));
      for (const key of ["opens", "clicks"]) {
        if (!data.tracking[key]) continue;
        const row = node("div", undefined, "eng-tip-row");
        row.append(node("i", undefined, "eng-key eng-key-" + key), node("strong", formatCount(p[key])), node("span", key === "opens" ? "Opens" : "Clicks"));
        tip.append(row);
      }
      tip.hidden = false;
      tip.style.left = Math.min(88, Math.max(12, x(index) / W * 100)) + "%";
    };
    const hide = () => { tip.hidden = true; hair.setAttribute("visibility", "hidden"); dots.forEach(d => d.setAttribute("visibility", "hidden")); };
    const nearest = event => {
      const box = svg.getBoundingClientRect();
      const px = (event.clientX - box.left) / box.width * W;
      return Math.max(0, Math.min(points.length - 1, Math.round((px - m.l) / ((W - m.l - m.r) / Math.max(1, points.length - 1)))));
    };
    hit.addEventListener("pointermove", event => show(nearest(event)));
    hit.addEventListener("pointerleave", hide);
    let focused = 0;
    hit.addEventListener("focus", () => show(focused));
    hit.addEventListener("blur", hide);
    hit.addEventListener("keydown", event => {
      if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
      event.preventDefault();
      focused = Math.max(0, Math.min(points.length - 1, focused + (event.key === "ArrowRight" ? 1 : -1)));
      show(focused);
    });
    const legend = node("div", undefined, "eng-legend");
    for (const [key, text] of [["opens", "Opens"], ["clicks", "Clicks"]]) {
      if (!data.tracking[key]) continue;
      const item = node("span", undefined, "eng-legend-item");
      item.append(node("i", undefined, "eng-key eng-key-" + key), text);
      legend.append(item);
    }
    const table = tableWrap(["Time", "Opens", "Clicks"], node("tbody"));
    table.hidden = view !== "table";
    fillRows(table.querySelector("tbody"), points.map(p => [shortDate(p.t, bucket), formatCount(p.opens), formatCount(p.clicks)]), 3, "No data yet.");
    svg.hidden = view === "table";
    legend.hidden = view === "table";
    wrap.append(svg, tip, legend, table);
    if (!points.some(p => p.opens || p.clicks)) wrap.append(node("p", "No opens or clicks recorded yet.", "campaign-hint"));
    return wrap;
  }

  function metricsRow(label, m) {
    return [label, formatCount(m.sent), formatCount(m.opened), percent(m.open_rate), formatCount(m.clicked), percent(m.click_rate),
      percent(m.ctor), formatCount(m.replied), percent(m.reply_rate), formatCount(m.unsubscribed), formatCount(m.bounced)];
  }
  const METRIC_HEADS = ["Sent", "Opened", "Open rate", "Clicked", "Click rate", "CTOR", "Replied", "Reply rate", "Unsubscribed", "Bounced"];

  function variantLeader(variants) {
    const a = variants.A, b = variants.B;
    if (!a || !b || a.sent < 100 || b.sent < 100) return "";
    const key = a.click_rate !== b.click_rate ? "click_rate" : "open_rate";
    return a[key] === b[key] ? "" : a[key] > b[key] ? "A" : "B";
  }

  function agentBadge(agent) {
    return agent === "human" ? null : badge(agent === "proxy" ? "Apple/proxy" : "Bot", "muted");
  }

  function mountEngagement(root, base) {
    const ui = {bucket: "", includeBots: false, view: "chart", data: null, seq: 0};
    root.replaceChildren(node("p", "Loading engagement…", "campaign-hint"));
    async function load() {
      const seq = ++ui.seq;
      const data = await fetchEngagement(base, ui);
      if (seq !== ui.seq || !root.isConnected) return;
      ui.data = data;
      ui.bucket = data.timeline.bucket;
      draw();
    }
    const reload = () => load().catch(error => flash(error.message, true));
    function draw() {
      const data = ui.data;
      const chartHost = node("div");
      const controls = node("div", undefined, "eng-controls");
      controls.append(segmented("Time bucket", [["hour", "Hourly"], ["day", "Daily"]], ui.bucket, value => { ui.bucket = value; reload(); }),
        segmented("Chart view", [["chart", "Chart"], ["table", "Table"]], ui.view, value => { ui.view = value; draw(); }));
      chartHost.append(controls, engagementChart(data, ui.view));
      const stepRows = node("tbody");
      fillRows(stepRows, data.steps.map(s => metricsRow(titleForStep(s.step), s)), 11, "No steps yet.");
      const leader = variantLeader(data.variants);
      const variantRows = node("tbody");
      const names = Object.keys(data.variants);
      fillRows(variantRows, names.map(name => {
        const label = node("span", "Variant " + name);
        if (leader === name) label.append(" ", badge("Leader", "teal"));
        return metricsRow(label, data.variants[name]);
      }), 11, "No variants.");
      const linkRows = node("tbody");
      fillRows(linkRows, data.links.map(l => {
        const name = node("div", undefined, "campaign-table-name");
        name.append(node("strong", l.label || l.url), ...(l.label ? [node("small", l.url)] : []));
        const share = node("div", undefined, "eng-share");
        const bar = node("div", undefined, "campaign-rate-bar");
        const fill = node("span");
        fill.style.width = Math.min(100, Number(l.share) || 0) + "%";
        bar.append(fill);
        share.append(bar, node("span", percent(l.share)));
        return [name, formatCount(l.clicked), formatCount(l.clicks_total), share];
      }), 4, data.tracking.clicks ? "No link clicks yet." : "Click tracking is off.");
      const feedRows = node("tbody");
      fillRows(feedRows, data.recent.map(e => {
        const who = node("div", undefined, "campaign-table-name");
        who.append(node("strong", e.name || e.email), ...(e.name ? [node("small", e.email)] : []));
        const what = node("div", undefined, "campaign-table-name");
        what.append(node("span", e.kind === "click" ? "Clicked" : "Opened"), ...(e.url ? [node("small", e.url)] : []));
        const status = agentBadge(e.agent);
        return [who, what, status || "Human", campaignDate(e.at)];
      }), 4, "No recent activity.");
      const botToggle = node("label", undefined, "eng-bots");
      const check = node("input");
      check.type = "checkbox";
      check.checked = ui.includeBots;
      check.addEventListener("change", () => { ui.includeBots = check.checked; reload(); });
      botToggle.append(check, " Show bot traffic");
      const feed = section("Recent activity", "Latest 50 opens and clicks.", tableWrap(["Contact", "Event", "Source", "When"], feedRows));
      feed.querySelector(".section-head").append(botToggle);
      const blocks = [...engagementKpis(data),
        section("Opens & clicks over time", "Human opens and clicks only; machine opens are excluded.", chartHost),
        section("Performance by step", null, tableWrap(["Step", ...METRIC_HEADS], stepRows))];
      if (names.length > 1) blocks.push(section("A vs B", leader ? "Leader has the higher click rate (open rate on a tie)." :
        "A leader is shown once both variants have 100+ sent.", tableWrap(["Variant", ...METRIC_HEADS], variantRows)));
      blocks.push(section("Top links", "Unique clickers and total clicks per link.", tableWrap(["Link", "Clickers", "Total clicks", "Share"], linkRows)), feed);
      root.replaceChildren(...blocks);
    }
    reload();
  }

  function bulkPhase(run) {
    const nowSec = Math.floor(Date.now() / 1000);
    if (run.status === "cancelled") return ["Cancelled", "muted", "finished"];
    if (run.status === "complete") return ["Completed", "muted", "finished"];
    if (run.status === "paused") return ["Paused", "warn", "active"];
    const reached = run.metrics?.reached || 0;
    if (run.starts > nowSec && !reached) return ["Scheduled", "teal", "scheduled"];
    return ["Sending", "teal", "active"];
  }

  function phase(campaign) {
    if (campaign.cancelled) return ["Cancelled", "muted", "finished"];
    if (campaign.paused) return ["Paused", "warn", "active"];
    if (campaign.queued) {
      const scheduled = campaign.next_send > Math.floor(Date.now() / 1000);
      const initial = campaign.starts > Math.floor(Date.now() / 1000);
      return scheduled && initial ? ["Scheduled", "teal", "scheduled"] : ["In progress", "teal", "active"];
    }
    if (campaign.issues && !campaign.sent) return ["Needs attention", "warn", "finished"];
    return ["Completed", "muted", "finished"];
  }

  function rateCells(metrics, {openTracking = true, clickTracking = true} = {}) {
    if (!metrics) return ["—", "—", "—", "—", "—", "—", "—"];
    const off = (key, count, on) => !on && !metrics[count] ? "Off" : percent(metrics[key]);
    return [formatCount(metrics.sent), percent(metrics.send_rate), percent(metrics.fail_rate),
      off("open_rate", "opened", openTracking), off("click_rate", "clicked", clickTracking),
      percent(metrics.reply_rate), percent(metrics.close_rate)];
  }

  function overview() {
    const bulkRuns = perf?.bulk || [];
    const live = [...state.campaigns.map(phase), ...bulkRuns.map(bulkPhase)];
    const active = live.filter(item => item[2] === "active" || item[2] === "scheduled").length;
    const totals = perf?.totals;
    metricCards("#campaign-summary", [
      ["Active campaigns", active, "send"], ["Sent", totals ? totals.sent : state.totals.sent, "mail"],
      ["Delivered", totals ? totals.delivered : state.totals.delivered, "calendar-check"],
      ["Opened", totals ? totals.opened : state.totals.opened || 0, "mail-search"],
      ["Replies", totals ? totals.replied : state.totals.replies, "message-square"],
      ["Closed", totals ? totals.closed : 0, "calendar-check"],
    ]);
    rateCards("#campaign-summary-rates", totals);
    const query = $("#campaign-search").value.trim().toLowerCase();
    const channel = $("#campaign-channel-filter").value;
    const matches = (campaign, group) => (!query || (campaign.name || "Untitled draft").toLowerCase().includes(query)) &&
      (!channel || channel === campaign.channel) && (overviewFilter === "all" || overviewFilter === group);
    const drafts = draftRows.filter(campaign => matches(campaign, "draft")).map(campaign => {
      const item = node("div", undefined, "campaign-table-name");
      item.append(link(campaign.name || "Untitled draft", "#planner/" + campaign.id),
        node("small", "Edited " + campaignDate(campaign.updated)));
      return {sort: campaign.updated || 0, cells: [item, channelLabel(campaign.channel), badge("Draft", "violet"), "—", "—", "—", "—", "—", "—", "—"]};
    });
    const sends = state.campaigns.filter(campaign => matches(campaign, phase(campaign)[2])).map(campaign => {
      const [label, tone] = phase(campaign);
      const item = node("div", undefined, "campaign-table-name");
      const subtitle = campaign.next_send && !campaign.paused ? "Next " + campaignDate(campaign.next_send) :
        "Created " + campaignDate(campaign.created);
      item.append(link(campaign.name, "#campaigns/" + campaign.id), node("small", subtitle));
      return {sort: campaign.created || 0, cells: [item, channelLabel(campaign.channel), badge(label, tone),
        ...rateCells(perf?.campaigns?.[campaign.id], {openTracking: campaign.channel !== "email" || state.open_tracking, clickTracking: campaign.channel !== "email" || state.click_tracking})]};
    });
    const bulk = bulkRuns.filter(run => matches({...run, channel: "email"}, bulkPhase(run)[2])).map(run => {
      const [label, tone] = bulkPhase(run);
      const item = node("div", undefined, "campaign-table-name");
      const subtitle = run.status === "scheduled" && run.next_send ? "Next send " + campaignDate(run.next_send) :
        "Launched " + campaignDate(run.created);
      item.append(link(run.name, "#campaigns/bulk/" + run.id),
        node("small", "Campaign Studio · " + formatCount(run.eligible) + " recipients · " + subtitle));
      return {sort: run.created || 0, cells: [item, "Email", badge(label, tone), ...rateCells(run.metrics, {openTracking: run.open_tracking !== false, clickTracking: run.click_tracking !== false})]};
    });
    const all = [...drafts, ...sends, ...bulk].sort((a, b) => b.sort - a.sort).map(row => row.cells);
    const empty = !draftRows.length && !state.campaigns.length && !bulkRuns.length && overviewFilter === "all" && !query && !channel;
    $("#campaign-empty").hidden = !empty;
    $("#campaign-home .campaign-table").hidden = empty;
    rows("campaign-rows", all, 10, "No campaigns match these filters.");
  }

  function showConnections(connections, origin) {
    const isSmtp = connections.email && connections.email.mode === "smtp";
    const emailSetup = isSmtp
      ? ["email", "Email", "mail", [
          "Connected directly via PrivateEmail (SMTP & IMAP) — no AWS SES or Postmark required.",
          "Manage your email address, password, and inbox sync right from the Inbox page.",
        ], ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "IMAP_HOST", "IMAP_PORT"], [], "#inbox"]
      : ["email", "Email", "mail", [
          "Connect your PrivateEmail mailbox directly from the Inbox tab, or verify a Postmark sender below.",
          "For Postmark, set EMAIL_REPLY_TO and use Basic Auth username postmark with POSTMARK_WEBHOOK_PASSWORD.",
        ], ["SMTP_USER", "SMTP_PASSWORD", "POSTMARK_SERVER_TOKEN", "POSTMARK_WEBHOOK_PASSWORD", "EMAIL_FROM", "EMAIL_REPLY_TO"],
        ["/webhooks/postmark/inbound", "/webhooks/postmark/events"], "https://postmarkapp.com/developer/webhooks/webhooks-overview"];
    const setup = [
      emailSetup,
      ["sms", "SMS", "message-square", [
        "Use a registered, two-way number in a Twilio Messaging Service.",
        "Enable Advanced Opt-Out and use the URL below for inbound messages. The CRM supplies a status callback for each send.",
      ], ["TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_MESSAGING_SERVICE_SID"], ["/webhooks/twilio"],
      "https://www.twilio.com/docs/messaging/tutorials/advanced-opt-out"],
      ["ai", "AI drafting", "workflow", [
        "The composer sends the brief and offer facts to AI. It uses CRM fields for personalization separately.",
      ], ["OPENAI_API_KEY"], [], null],
    ];
    $("#campaign-connections").replaceChildren(...setup.map(([key, title, glyph, instructions, variables, callbacks, url]) => {
      const info = connections[key];
      const card = node("section", undefined, "panel campaign-connection");
      const heading = node("div", undefined, "section-head");
      heading.append(icon(glyph), badge(state.mode === "demo" ? "Simulated" : info.ready ? "Configured" : "Setup needed",
        info.ready ? "teal" : "warn"));
      const list = node("ul");
      for (const detail of instructions) list.append(node("li", detail));
      card.append(heading, node("h2", title), node("p", info.provider, "campaign-hint"));
      if (info.sender) card.append(node("p", info.sender, "campaign-connection-sender"));
      if (info.reply_to) card.append(node("p", "Replies go to " + info.reply_to, "campaign-hint"));
      card.append(list);
      const config = node("details", undefined, "campaign-options campaign-config");
      config.append(node("summary", "Railway variables"), ...variables.map(value => node("code", value)));
      if (callbacks.length) config.append(node("strong", "Webhook URLs"), ...callbacks.map(path => node("code", origin + path)));
      card.append(config);
      if (url) {
        const isInternal = url.startsWith("#");
        const docs = link(isInternal ? "Open Inbox settings →" : "Provider guide ↗", url);
        if (!isInternal) {
          docs.target = "_blank";
          docs.rel = "noopener noreferrer";
        }
        card.append(docs);
      }
      return card;
    }));
  }

  function activityRows(activity) {
    return activity.map(entry => {
      const contact = node("div", undefined, "campaign-table-name");
      if (entry.kind !== "initial" || entry.status === "accepted") {
        const button = node("button", entry.name || entry.company || entry.address, "campaign-text-button");
        button.type = "button";
        button.addEventListener("click", () => {
          contactId = entry.contact_id;
          location.hash = "inbox";
        });
        contact.append(button);
      } else contact.append(node("strong", entry.name || entry.company || entry.address));
      if (entry.name || entry.company) contact.append(node("small", entry.address));
      const result = node("div", undefined, "campaign-table-name");
      const status = entry.delivery || entry.status;
      const label = entry.kind === "inbound" && status !== "ignored" ?
        (entry.detail === "Opted out" || entry.detail === "Contact opted out" ? "Opted out" : "Reply received") :
        status[0].toUpperCase() + status.slice(1);
      result.append(badge(label, ["accepted", "delivered"].includes(status) ? "teal" :
        ["bounced", "failed", "unknown"].includes(status) ? "warn" : "muted"));
      const detail = entry.delivery_detail || entry.detail;
      if (detail && detail !== label) result.append(node("small", detail));
      const message = {inbound: "Reply", auto_reply: "Automatic reply", manual: "Team reply"}[entry.kind] ||
        titleForStep(entry.step);
      return [contact, message + (report.payload.variant_b ? " · " + entry.variant : ""),
        result, campaignDate(entry.updated)];
    });
  }

  function showReport(data) {
    report = data;
    const {payload} = data;
    $("#campaign-report-name").textContent = payload.name;
    const totals = key => data.stats.reduce((sum, row) => sum + row[key], 0);
    const active = !data.cancelled && (totals("queued") || data.paused);
    const listing = state.campaigns.find(campaign => campaign.id === data.id);
    const [label, tone] = phase({...listing, paused: data.paused, cancelled: data.cancelled,
      queued: totals("queued"), starts: data.starts, issues: totals("issues"), sent: totals("accepted")});
    $("#campaign-report-meta").replaceChildren(badge(channelLabel(payload.channel), "violet"), badge(label, tone));
    $("#campaign-report-audience").textContent = [data.list_name, formatCount(totals("recipients")) + " recipients",
      data.starts ? "First send " + campaignDate(data.starts, payload.window.timezone) : ""].filter(Boolean).join(" · ");
    $("#campaign-report-next").hidden = !data.next_batch || !(payload.list_id || payload.segment_id || payload.criteria) || data.cancelled;
    $("#campaign-report-pause").hidden = !active;
    $("#campaign-report-pause").textContent = data.paused ? "Resume" : "Pause";
    $("#campaign-report-cancel").hidden = !active;
    rateCards("#campaign-report-rates", data.metrics, {openTracking: payload.channel === "email" && state.open_tracking});
    metricCards("#campaign-report-metrics", [
      ["Accepted", totals("accepted"), "send"], ["Delivered", totals("delivered"), "calendar-check"],
      ["Recipients replied", totals("replied"), "message-square"], ["Queued", totals("queued"), "calendar-check"],
      ["Opted out", totals("opted_out"), "mail"], ["Delivery issues", totals("issues"), "triangle-alert"],
      ...(payload.channel === "email" && state.open_tracking ? [["Recipients opened", totals("opened"), "mail"]] : []),
      ...(payload.channel === "email" && state.click_tracking ? [["Recipients clicked", totals("clicked"), "mail-search"]] : []),
    ]);
    $("#campaign-report-variants").hidden = !payload.variant_b;
    if (payload.variant_b) rows("campaign-variant-rows", data.stats.map(row => [
      row.variant === "N" ? "Niche-specific" : "Variant " + row.variant, formatCount(row.recipients), formatCount(row.initial_accepted),
      formatCount(row.initial_delivered), formatCount(row.replied),
      row.initial_accepted ? (row.replied / row.initial_accepted * 100).toFixed(1) + "%" : "—",
      formatCount(row.opted_out),
    ]), 7, "Variant results will appear after launch.");
    const longest = Math.max(payload.steps.length, ...Object.values(payload.niche_sequences || {}).map(copy => copy.steps.length));
    rows("campaign-step-rows", Array.from({length:longest + 1}, (_, index) => {
      const step = data.steps.find(item => item.step === index) || {};
      return [titleForStep(index), formatCount(step.enrolled), formatCount(step.accepted),
        formatCount(step.delivered), formatCount(step.queued)];
    }), 5, "No messages in the sequence.");
    rows("campaign-activity-rows", activityRows(data.activity), 4, "No recipient activity yet.");
    $("#campaign-activity-more").hidden = !data.next;
    if (payload.channel === "email") mountEngagement($("#campaign-engagement"), "/api/campaigns/" + data.id);
    else $("#campaign-engagement").replaceChildren();
  }

  async function loadOverview(signal) {
    const [data, performance] = await Promise.all([
      api("/api/campaigns/drafts", undefined, {signal}),
      api("/api/campaigns/performance", undefined, {signal}).catch(error => {
        if (!signal?.aborted) flash(error.message, true);
        return null;
      }),
    ]);
    if (signal?.aborted) return;
    draftRows = data.drafts;
    if (performance) perf = performance;
    if (route === "campaigns/setup") showConnections(data.connections, data.origin);
    else if (route === "campaigns") overview();
  }

  async function loadReport(signal) {
    const [view, id] = routeForPage();
    if (view !== "campaigns" || !/^\d+$/.test(id || "")) return;
    const result = await api("/api/campaigns/" + id, undefined, {signal});
    if (!signal?.aborted && route === "campaigns/" + id) showReport(result);
  }

  const BULK_STATUS = {
    accepted: "Sent", delivered: "Delivered", bounced: "Bounced", complained: "Spam complaint",
    rejected: "Rejected", failed: "Failed", unknown: "Unconfirmed", sending: "Sending", skipped: "Skipped",
    retry: "Retrying", pause: "Provider paused", defer: "Deferred",
  };

  function stopBulkPoll() {
    window.clearTimeout(bulkPollTimer);
    bulkPollTimer = 0;
  }

  function scheduleBulkPoll(id) {
    stopBulkPoll();
    if (!bulkReport || !["scheduled", "paused"].includes(bulkReport.status)) return;
    bulkPollTimer = window.setTimeout(() => {
      if (route !== "campaigns/bulk/" + id || document.hidden) return scheduleBulkPoll(id);
      void loadBulkReport(loadController?.signal).catch(() => scheduleBulkPoll(id));
    }, 15000);
  }

  function detailList(target, entries) {
    $(target).replaceChildren(...entries.filter(([, value]) => value !== "" && value != null).map(([key, value]) => {
      const group = node("div");
      const dd = node("dd");
      if (value instanceof Node) dd.append(value); else dd.textContent = value;
      group.append(node("dt", key), dd);
      return group;
    }));
  }

  function windowLabel(win) {
    if (!win || !Array.isArray(win.days) || !win.days.length) return "Any time";
    const names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    const hour = value => {
      const h = Number(value) || 0;
      return (h % 12 || 12) + (h < 12 ? " AM" : " PM");
    };
    return win.days.map(day => names[(Number(day) + 6) % 7] || day).join(", ") +
      (win.start != null && win.end != null ? " · " + hour(win.start) + "–" + hour(win.end) : "") +
      (win.timezone ? " (" + win.timezone + ")" : "");
  }

  function showBulkReport(data) {
    bulkReport = data;
    const m = data.metrics || {};
    const run = {...data, metrics: m};
    const [label, tone] = bulkPhase(run);
    $("#bulk-report-name").textContent = data.name;
    $("#bulk-report-meta").replaceChildren(badge("Email", "violet"), badge("Campaign Studio", "violet"), badge(label, tone),
      ...(data.variant_b && Object.keys(data.variant_b).length ? [badge("A/B test", "violet")] : []));
    $("#bulk-report-sub").textContent = [data.audience?.label || data.audience?.list_name || "",
      formatCount(data.eligible) + " recipients", data.messages.length + (data.messages.length === 1 ? " message" : " messages")]
      .filter(Boolean).join(" · ");
    $("#bulk-report-updated").textContent = "Updated " + new Date().toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
    const done = data.eligible ? Math.round(100 * data.finished / data.eligible) : 0;
    $("#bulk-report-progress").style.width = done + "%";
    $("#bulk-report-progress-text").textContent = formatCount(data.finished) + " of " + formatCount(data.eligible) +
      " recipients finished (" + done + "%)";
    const live = ["scheduled", "paused"].includes(data.status);
    $("#bulk-report-pause").hidden = !live;
    $("#bulk-report-pause").textContent = data.status === "paused" ? "Resume" : "Pause";
    $("#bulk-report-cancel").hidden = !live;
    rateCards("#bulk-report-rates", m, {openTracking: data.open_tracking});
    metricCards("#bulk-report-metrics", [
      ["Audience", m.audience, "send"], ["Sent", m.sent, "mail"], ["Delivered", m.delivered, "calendar-check"],
      ["Failed / bounced", m.failed, "triangle-alert"], ["Opened", m.opened, "mail-search"],
      ["Replied", m.replied, "message-square"], ["Meetings booked", m.booked, "calendar-check"],
      ["Closed (won)", m.closed, "calendar-check"], ["Skipped", data.skipped, "mail"], ["Still queued", m.queued, "send"],
    ]);
    const sender = [data.from_name, data.from_email ? "<" + data.from_email + ">" : ""].filter(Boolean).join(" ");
    detailList("#bulk-report-details", [
      ["Status", label], ["Audience", data.audience?.label || data.audience?.list_name || "Selected prospects"],
      ["Recipients", formatCount(data.eligible)],
      ["From", sender || data.sender_domain || "Default sender"], ["Reply-to", data.reply_to || ""],
      ["Sending domain", data.sender_domain || ""],
      ["Launched", campaignDate(data.created)], ["First send", campaignDate(data.starts, data.window?.timezone)],
      ["Next send", data.next_send && live ? campaignDate(data.next_send, data.window?.timezone) : ""],
      ["Send window", windowLabel(data.window)],
      ["Sequence", data.messages.map((msg, i) => i ? "+" + msg.hours + "h" : "Day 0").join(" → ")],
      ["A/B test", data.variant_b && Object.keys(data.variant_b).length ? "50/50 split on the first message" : "Off"],
      ["Open tracking", data.open_tracking ? "On (1×1 pixel)" : "Off"],
      ["Campaign ID", "#" + data.id],
    ]);
    rows("bulk-report-step-rows", (data.steps || []).map(step => [titleForStep(step.step),
      data.messages[step.step]?.subject || "(same thread)", formatCount(step.accepted), formatCount(step.delivered),
      formatCount(step.failed), formatCount(step.opened), percent(step.open_rate), formatCount(step.queued)]),
    8, "No sends yet.");
    const copies = data.messages.map((msg, index) => [titleForStep(index) +
      (index ? " · sent " + (msg.hours - data.messages[index - 1].hours) + "h after previous" : ""), msg.subject, msg.body]);
    if (data.variant_b && Object.keys(data.variant_b).length) {
      copies.splice(1, 0, ["Initial message · Variant B", data.variant_b.subject || data.messages[0].subject,
        data.variant_b.body || data.messages[0].body]);
    }
    $("#bulk-report-messages").replaceChildren(...copies.map(([title, subject, body], index) => {
      const box = node("details", undefined, "campaign-message");
      if (index === 0) box.open = true;
      const summary = node("summary");
      summary.append(node("strong", title), node("span", subject || "(no subject)"));
      box.append(summary, node("pre", body || ""));
      return box;
    }));
    $("#bulk-report-variants").hidden = !(data.variants || []).length;
    rows("bulk-report-variant-rows", (data.variants || []).map(v => ["Variant " + v.variant, v.subject,
      formatCount(v.recipients), formatCount(v.accepted), formatCount(v.delivered), formatCount(v.replies),
      percent(v.reply_rate), formatCount(v.issues)]), 8, "Variant results will appear after sending.");
    rows("bulk-report-batch-rows", (data.batches || []).map(b => ["Batch " + b.batch, formatCount(b.recipients),
      formatCount(b.initial_done), formatCount(b.finished)]), 4, "No batches yet.");
    rows("bulk-report-activity-rows", (data.activity || []).map(a => {
      const status = a.delivery || a.status;
      const result = node("div", undefined, "campaign-table-name");
      result.append(badge(BULK_STATUS[status] || status, ["accepted", "delivered"].includes(status) ? "teal" :
        ["bounced", "failed", "unknown", "complained", "rejected"].includes(status) ? "warn" : "muted"));
      if (a.detail) result.append(node("small", a.detail));
      return [a.address, titleForStep(a.step) + (a.variant && a.variant !== "A" ? " · B" : ""), result, campaignDate(a.tried)];
    }), 4, "No send attempts yet.");
    mountEngagement($("#bulk-engagement"), "/api/campaigns/bulk/" + data.id);
  }

  async function loadBulkReport(signal) {
    const [view, kind, id] = routeForPage();
    if (view !== "campaigns" || kind !== "bulk" || !/^\d+$/.test(id || "")) return;
    const data = await api("/api/campaigns/bulk/" + id, undefined, {signal});
    if (signal?.aborted || route !== "campaigns/bulk/" + id) return;
    showBulkReport(data);
    scheduleBulkPoll(id);
  }

  function showTab(tab, focus = false) {
    for (const button of $$("[data-composer]", form)) {
      const selected = button.dataset.composer === tab;
      button.setAttribute("aria-selected", String(selected));
      button.tabIndex = selected ? 0 : -1;
      $("#" + button.getAttribute("aria-controls")).hidden = !selected;
      if (selected && focus) button.focus();
    }
  }

  function steps() {
    return $$(".campaign-step", $("#campaign-steps"));
  }

  function addStep(delay = 72, body = "", subject = "") {
    const fragment = $("#campaign-step-template").content.cloneNode(true);
    $("[data-hours]", fragment).value = delay;
    $("[data-follow-body]", fragment).value = body;
    $("[data-follow-subject]", fragment).value = subject;
    $("#campaign-steps").append(fragment);
  }

  function sequenceData() {
    let hours = 0;
    return steps().slice(0, limits[fields.channel.value]).map(step => {
      hours += $("[data-hours]", step).valueAsNumber;
      return {hours, body: $("[data-follow-body]", step).value, subject: $("[data-follow-subject]", step).value};
    });
  }

  function offerData() {
    const offer = Object.fromEntries(facts.map(key => [key, fields[key].value.trim()]));
    return {offer: facts.some(key => offer[key]) ? offer : null, confirm_proof: fields.confirm_proof.checked};
  }

  function copyData() {
    const email = fields.channel.value === "email";
    return {channel: fields.channel.value, subject: email ? fields.subject.value : "", body: fields.body.value,
      niche_sequences: email ? Object.fromEntries(nicheCopy) : {},
      steps: sequenceData(), variant_b: fields.ab.checked ? {
        subject: email ? fields.subject_b.value : "", body: fields.body_b.value,
      } : null};
  }

  function payload() {
    return {...copyData(), ...offerData(), ...audienceSelection(),
      name: fields.name.value.trim(),
      recipient_limit: fields.recipient_limit.valueAsNumber, after_contact_id: fields.after_contact_id.valueAsNumber,
      starts: fields.starts.value ? new Date(fields.starts.value).toISOString() : "",
      window: {days: $$("input[name=days]:checked", form).map(input => Number(input.value)),
        start: Number(fields.window_start.value), end: Number(fields.window_end.value),
        timezone: fields.send_timezone.value, daily_limit: fields.daily_limit.valueAsNumber},
      auto_reply: fields.auto_reply.checked && !fields.auto_reply.disabled,
      auto_payment: fields.auto_payment.checked && state.payments_ready,
      brief: fields.brief.value, tone: fields.tone.value, ai_followups: Number(fields.ai_followups.value),
    };
  }

  function useContent(data, setVariant = true) {
    fields.subject.value = data.subject || "";
    fields.body.value = data.body || "";
    $("#campaign-steps").replaceChildren();
    let previous = 0;
    for (const step of data.steps || []) {
      addStep(step.hours - previous, step.body, step.subject);
      previous = step.hours;
    }
    if (setVariant) {
      fields.ab.checked = Boolean(data.variant_b);
      fields.subject_b.value = data.variant_b?.subject || "";
      fields.body_b.value = data.variant_b?.body || "";
    }
    syncComposer();
  }

  function localInput(raw) {
    if (!raw) return "";
    const date = new Date(raw);
    const offset = date.getTimezoneOffset() * 60000;
    return new Date(date - offset).toISOString().slice(0, 16);
  }

  function populateLists() {
    const selection = fields.list_id.value;
    const channel = fields.channel.value;
    const options = state.lists.map(list => new Option(list.name + " · " +
      formatCount(list[channel + "_total"]) + (channel === "sms" ? " phones" : " emails") +
      " · " + formatCount(list[channel]) + " eligible", String(list.id)));
    fields.list_id.replaceChildren(new Option("Choose a list", ""), ...options);
    if (options.some(option => option.value === selection)) fields.list_id.value = selection;
  }

  function hourLabel(hour) {
    return hour === 24 ? "Midnight (next day)" :
      (hour % 12 || 12) + (hour < 12 ? ":00 AM" : ":00 PM");
  }

  function initializeEditor(data = {}, saved = null) {
    form.inert = false;
    form.reset();
    draft = saved;
    draftRequest = crypto.randomUUID();
    revision = 0;
    copyTarget = null;
    nicheCopy = new Map(Object.entries(data.niche_sequences || {}));
    inlineCriteria = data.criteria || {filters: {}};
    primaryFilters.render({}, inlineCriteria.filters);
    moreFilters.render({}, inlineCriteria.filters);
    fields.audience_mode.value = data.list_id && !data.criteria && !data.segment_id ? "list" : "segment";
    setSegmentChoices(data.segment_id || 0);
    fields.channel.value = data.channel || "email";
    fields.name.value = data.name || "";
    populateLists();
    fields.list_id.value = data.list_id || "";
    fields.stage.value = data.stage || "";
    fields.recipient_limit.value = data.recipient_limit || 1000;
    fields.after_contact_id.value = data.after_contact_id || 0;
    const window = data.window || {days: [0, 1, 2, 3, 4], start: 9, end: 17, daily_limit: 200};
    const zone = window.timezone || state.timezone;
    fields.send_timezone.replaceChildren(...[...new Set([state.timezone, zone, ...zones])]
      .map(value => new Option(value.replaceAll("_", " "), value)));
    fields.send_timezone.value = zone;
    fields.window_start.replaceChildren(...Array.from({length: 24}, (_, i) => new Option(hourLabel(i), i)));
    fields.window_end.replaceChildren(...Array.from({length: 24}, (_, i) => new Option(hourLabel(i + 1), i + 1)));
    fields.window_start.value = window.start;
    fields.window_end.value = window.end;
    fields.daily_limit.value = window.daily_limit;
    for (const day of $$("input[name=days]", form)) day.checked = window.days.includes(Number(day.value));
    fields.starts.value = localInput(data.starts);
    fields.auto_reply.checked = Boolean(data.auto_reply);
    fields.auto_payment.checked = Boolean(data.auto_payment);
    for (const key of facts) fields[key].value = data.offer?.[key] || "";
    fields.confirm_proof.checked = Boolean(data.confirm_proof);
    fields.brief.value = data.brief || "";
    fields.tone.value = data.tone || "direct";
    $$(".campaign-tab-pane details", form).forEach(el => { el.open = false; });
    useContent(data);
    fields.ai_followups.value = Math.min(data.ai_followups ?? 2, limits[fields.channel.value]);
    $("#campaign-draft-status").textContent = draft ? "Shared draft" : "";
    $("#campaign-discard").hidden = !draft;
    showTab("audience");
    const handoff = SegmentUI.takeAudience();
    if (handoff) applyAudience(handoff);
    else showPlannerRoster();
    if (route.startsWith("planner")) void loadSavedSegments();
  }

  function syncComposer() {
    const channel = fields.channel.value;
    const email = channel === "email";
    const connected = state.channels[channel];
    const entries = steps();
    const count = Math.min(entries.length, limits[channel]);
    $$("[data-email]", form).forEach(el => { el.hidden = !email; });
    $("#campaign-variant").hidden = !fields.ab.checked;
    entries.forEach((entry, index) => {
      $("legend", entry).textContent = "Follow-up " + (index + 1);
      entry.hidden = index >= limits[channel];
    });
    for (const input of $$("textarea[data-copy]", form)) input.maxLength = email ? 12000 : 1000;
    $("#campaign-add-step").disabled = entries.length >= limits[channel];
    const selected = fields.ai_followups.value || 2;
    if (fields.ai_followups.options.length !== limits[channel] + 1) {
      fields.ai_followups.replaceChildren(...Array.from({length: limits[channel] + 1}, (_, i) => new Option(i, i)));
      fields.ai_followups.value = Math.min(Number(selected), limits[channel]);
    }
    $("#campaign-ai-status").textContent = state.mode === "demo" ? "Sample copy in demo" :
      state.ai_ready ? "Generate an editable sequence" : "Connect OpenAI to generate copy";
    $("#campaign-generate").disabled = !state.ai_ready;
    fields.auto_reply.disabled = !state.ai_ready;
    $("#demo-offer").hidden = state.mode !== "demo";
    $("#campaign-payment-token").hidden = !state.payments_ready;
    $("#pay-switch").hidden = !state.payments_ready;
    $("#campaign-window-hint").textContent = state.mode === "demo" ?
      "The demo simulates messages and skips weekly send windows." :
      "Messages outside your selected hours move to the next send window.";
    $("#campaign-side-channel").textContent = channelLabel(channel);
    syncAudienceControls();
    $("#campaign-side-steps").textContent = (count + 1) + (count ? " messages" : " message") +
      (fields.ab.checked ? " · A/B" : "");
    const sender = $("#campaign-side-sender");
    sender.textContent = state.mode === "demo" ? "Simulated" : !connected ? "Setup needed"
      : email ? (state.mailbox && state.mailbox.configured ? state.mailbox.provider : "Postmark") : "Twilio";
    sender.classList.toggle("campaign-offline", !connected);
    $("#campaign-side-subject").textContent = email ? fields.subject.value : "";
    $("#campaign-side-subject").hidden = !email || !fields.subject.value;
    $("#campaign-side-body").textContent = fields.body.value || "Your draft will appear here.";
    $("#campaign-preview-icon").className = "icon i-" + (email ? "mail" : "message-square");
    $("#campaign-test-open").disabled = !connected;
  }

  function changed() {
    revision += 1;
    $("#campaign-draft-status").textContent = "Unsaved changes";
    syncComposer();
  }

  async function save(data, versionAtClick) {
    const result = await api("/api/campaigns/draft", {draft_id: draft?.id || 0, version: draft?.version || 0,
      request_id: draftRequest, payload: data});
    if (!route.startsWith("planner")) return;
    draft = result;
    route = "planner/" + result.id;
    history.replaceState(null, "", "#" + route);
    $("#campaign-discard").hidden = false;
    if (revision === versionAtClick) $("#campaign-draft-status").textContent = "Shared draft saved";
  }

  function reviewMessage() {
    return reviewState?.data.messages[Number($("#campaign-review-step").value) || 0];
  }

  function renderReviewMessage() {
    const item = reviewMessage();
    $("#campaign-review-subject").textContent = item.subject;
    $("#campaign-review-subject").hidden = !item.subject;
    $("#campaign-review-body").textContent = item.body;
    $("#campaign-review-segments").textContent = item.sms ?
      item.sms.segments + (item.sms.segments === 1 ? " segment" : " segments") + " estimated · " +
        item.sms.units + " units · " + item.sms.encoding : "";
  }

  function syncReview() {
    const {data, payload: content} = reviewState;
    let issue = "";
    if (!data.count) issue = "This batch has no eligible recipients.";
    else if (content.variant_b && data.ab_eligible < 2) issue = "A/B tests need at least two eligible recipients using the main sequence.";
    else if (!data.sender_ready) issue = "Connect your " + channelLabel(content.channel) + " sender in Sender setup.";
    else if (reviewState.stale) issue = "The audience changed. Close and review the campaign again.";
    $("#campaign-review-status").textContent = issue;
    const confirm = $("#campaign-confirm");
    const sms = content.channel === "sms";
    confirm.closest("label").hidden = !sms;
    confirm.disabled = Boolean(issue) || !sms;
    $("#campaign-launch").disabled = Boolean(issue) || (sms && !confirm.checked);
    $("#campaign-review-test").disabled = !data.sender_ready;
  }

  function reviewSteps(preview, content) {
    const step = $("#campaign-review-step");
    const position = Number(step.value || 0);
    step.replaceChildren(...preview.messages.map((message, index) => new Option(
      titleForStep(message.step) + (preview.messages.some(item => item.step === message.step && item.variant === "B") ?
        " · " + message.variant : ""), index)));
    step.value = String(Math.min(position, preview.messages.length - 1));
    $("#campaign-review-times").replaceChildren(...preview.times.map((time, index) =>
      node("li", titleForStep(index) + " · " + campaignDate(time, content.window.timezone))));
    const suffix = $("#campaign-review-niche");
    suffix.hidden = preview.preview_niche == null;
    const niche = preview.niches.find(item => item.value === preview.preview_niche);
    suffix.textContent = niche ? niche.label + " sequence" : "Niche-specific sequence";
    renderReviewMessage();
  }

  function displayReview(preview, content) {
    reviewState = {data: preview, payload: content, draft: {...draft}, stale: false};
    $("#campaign-review-audience").textContent = content.name + " · " + channelLabel(content.channel) +
      (state.mode === "demo" ? " · Demo" : "");
    $("#campaign-review-time").textContent = campaignDate(preview.times[0], content.window.timezone);
    $("#campaign-review-count").textContent = formatCount(preview.count) + " eligible";
    $("#campaign-review-excludes").textContent = preview.has_more ? "More eligible contacts are available after this batch." : "";
    const {list_id, channel, stage, segment_id, criteria} = content;
    reviewRoster.show({list_id, channel, stage, segment_id: segment_id || 0, ...(criteria ? {criteria} : {})}, preview);
    const people = $("#campaign-review-person");
    people.replaceChildren(...(preview.samples.length ? preview.samples.map(person => new Option(
      [person.prospect_name || person.name || person.company, person.address,
        person.status === "eligible" && !person.preview_only ? "" : "Preview only"].filter(Boolean).join(" · "), person.id
    )) : [new Option("Sample recipient", "")]));
    people.value = preview.sample_id || "";
    people.disabled = preview.samples.length < 2;
    $("#campaign-review-step").value = "0";
    reviewSteps(preview, content);
    $("#campaign-confirm").checked = false;
    $("#campaign-launch").textContent = state.mode === "demo" ? "Queue demo campaign" : "Queue campaign";
    syncReview();
    review.showModal();
  }

  function openTest(content, message = {step: 0, variant: "A"}, preview_niche = null) {
    testState = {content, message, preview_niche, request_id: crypto.randomUUID()};
    testForm.reset();
    const sms = content.channel === "sms";
    const locationField = testForm.elements.destination;
    locationField.type = sms ? "tel" : "email";
    locationField.placeholder = sms ? "+1 918 555 0100" : "you@example.com";
    $("#campaign-test-label").textContent = sms ? "Your phone number" : "Your email address";
    $("#campaign-test-status").textContent = "";
    $("#campaign-test-message").textContent = titleForStep(message.step) +
      (preview_niche !== null ? " · Niche-specific" : content.variant_b && (!message.step || message.variant === "B") ?
        " · Variant " + message.variant : "") +
      (state.mode === "demo" ? " · Simulated delivery" : "");
    tester.showModal();
  }

  function navigateCampaigns(page) {
    const [part, id, sub] = routeForPage();
    const isBulk = part === "campaigns" && id === "bulk" && /^\d+$/.test(sub || "");
    const nextRoute = isBulk ? "campaigns/bulk/" + sub : part === page && id ? page + "/" + id : page;
    if (nextRoute === route) return;
    const previously = route;
    route = nextRoute;
    plannerRoster.clear();
    stopBulkPoll();
    bulkReport = null;
    facetRequest?.abort();
    segmentRequest?.abort();
    loadController?.abort();
    loadController = new AbortController();
    const {signal} = loadController;
    for (const dialog of [tester, review]) if (dialog.open) dialog.close();
    if (page !== "campaigns" && page !== "planner") {
      report = null;
      for (const elId of ["campaign-rows", "campaign-variant-rows", "campaign-step-rows", "campaign-activity-rows"]) {
        $("#" + elId)?.replaceChildren();
      }
      return;
    }
    if (page === "campaigns") {
      $("#campaign-home").hidden = route !== "campaigns";
      $("#campaign-setup").hidden = route !== "campaigns/setup";
      $("#campaign-assistant").hidden = route !== "campaigns/assistant";
      const reportPane = $("#campaign-report");
      reportPane.hidden = !/^\d+$/.test(id || "");
      const bulkPane = $("#campaign-bulk-report");
      bulkPane.hidden = !isBulk;
      report = null;
      if (route === "campaigns/assistant") {
        window.scrollTo(0, 0);
        return;
      }
      if (isBulk) {
        window.scrollTo(0, 0);
        $("#bulk-report-name").textContent = "Loading campaign…";
        for (const elId of ["bulk-report-meta", "bulk-report-rates", "bulk-report-metrics", "bulk-report-details",
          "bulk-report-step-rows", "bulk-report-messages", "bulk-report-variant-rows", "bulk-report-batch-rows",
          "bulk-report-activity-rows"]) $("#" + elId).replaceChildren();
        $("#bulk-report-sub").textContent = "";
        void loadBulkReport(signal).catch(error => { if (!signal.aborted) flash(error.message, true); });
        return;
      }
      if (!reportPane.hidden) {
        $("#campaign-report-name").textContent = "Loading campaign…";
        $("#campaign-report-meta").replaceChildren();
        $("#campaign-report-audience").textContent = "";
        $("#campaign-report-metrics").replaceChildren();
        $("#campaign-variant-rows").replaceChildren();
        $("#campaign-step-rows").replaceChildren();
        $("#campaign-activity-rows").replaceChildren();
        for (const key of ["variants", "pause", "cancel", "next"]) $("#campaign-report-" + key).hidden = true;
        $("#campaign-activity-more").hidden = true;
        void loadReport(signal).catch(error => { if (!signal.aborted) flash(error.message, true); });
      } else {
        if (route === "campaigns") overview();
        void loadOverview(signal).catch(error => { if (!signal.aborted) flash(error.message, true); });
      }
    } else if (page === "planner") {
      if (!id || !/^\d+$/.test(id)) {
        if (previously !== "planner/prepared") initializeEditor();
        else { showPlannerRoster(); void loadSavedSegments(); }
        return;
      }
      form.inert = true;
      void api("/api/campaigns/drafts/" + id, undefined, {signal}).then(saved => {
        if (signal.aborted) return;
        if (saved.campaign_id) location.hash = "campaigns/" + saved.campaign_id;
        else initializeEditor(saved.payload, saved);
      }).catch(error => { if (!signal.aborted) flash(error.message, true); }).finally(() => {
        if (!signal.aborted || !route.startsWith("planner/")) form.inert = false;
      });
    }
  }

  document.addEventListener("gd:navigate", event => navigateCampaigns(event.detail));
  document.addEventListener("gd:segments-updated", () => { if (route.startsWith("planner")) void loadSavedSegments(); });
  document.addEventListener("gd:segment-audience", () => applyAudience(SegmentUI.takeAudience()));
  document.addEventListener("gd:refresh", () => {
    if (route === "campaigns") overview();
    if (route === "planner" || route.startsWith("planner/")) {
      populateLists();
      syncComposer();
    }
  });
  $("#campaign-filters").addEventListener("click", event => {
    const button = event.target.closest("[data-filter]");
    if (!button) return;
    overviewFilter = button.dataset.filter;
    for (const tab of $$("[data-filter]", $("#campaign-filters"))) {
      tab.setAttribute("aria-pressed", String(tab === button));
    }
    overview();
  });
  $("#campaign-search").addEventListener("input", overview);
  $("#campaign-channel-filter").addEventListener("change", overview);
  $("#refresh").addEventListener("click", event => run(event.currentTarget, async () => {
    await refresh();
    if (route === "campaigns") await loadOverview(loadController.signal);
  }));
  $("#bulk-report-refresh").addEventListener("click", event => run(event.currentTarget, () => loadBulkReport(loadController.signal)));
  $("#bulk-report-pause").addEventListener("click", event => run(event.currentTarget, async () => {
    if (!bulkReport) return;
    await api("/api/campaigns/bulk/control", {id: bulkReport.id, action: bulkReport.status === "paused" ? "resume" : "pause"});
    await loadBulkReport(loadController.signal);
  }));
  $("#bulk-report-cancel").addEventListener("click", event => run(event.currentTarget, async () => {
    if (!bulkReport || !window.confirm("Cancel the remaining sends for this campaign? Messages already sent are not recalled.")) return;
    await api("/api/campaigns/bulk/control", {id: bulkReport.id, action: "cancel"});
    await loadBulkReport(loadController.signal);
  }));
  $("#campaign-report-refresh").addEventListener("click", event => run(event.currentTarget, () => loadReport(loadController.signal)));
  $("#campaign-activity-more").addEventListener("click", event => run(event.currentTarget, async () => {
    const source = report;
    const data = await api("/api/campaigns/" + source.id + "?before=" + source.next, undefined, {signal: loadController.signal});
    if (report !== source) return;
    const body = $("#campaign-activity-rows");
    for (const cells of activityRows(data.activity)) {
      const row = node("tr");
      for (const value of cells) {
        const cell = node("td");
        if (value instanceof Node) cell.append(value);
        else cell.textContent = value;
        row.append(cell);
      }
      body.append(row);
    }
    source.next = data.next;
    $("#campaign-activity-more").hidden = !data.next;
  }));
  for (const id of ["copy", "next"]) $("#campaign-report-" + id).addEventListener("click", event => run(event.currentTarget, async () => {
    if (!report) return;
    const next = id === "next";
    initializeEditor({...report.payload, name: report.payload.name.slice(0, 86) + (next ? " · Next batch" : " · Copy"),
      after_contact_id: next ? report.next_batch : 0});
    route = "planner/prepared";
    location.hash = "planner";
    changed();
  }));
  $("#campaign-report-pause").addEventListener("click", event => run(event.currentTarget, async () => {
    if (!report) return;
    await api("/api/pause", {campaign_id: report.id, paused: !report.paused});
    await refresh();
    await loadReport(loadController.signal);
  }));
  $("#campaign-report-cancel").addEventListener("click", event => run(event.currentTarget, async () => {
    if (!report || !window.confirm("Cancel the remaining sends? Messages already submitted may still arrive.")) return;
    await api("/api/campaigns/cancel", {campaign_id: report.id});
    await refresh();
    await loadReport(loadController.signal);
  }));

  for (const button of $$("[data-composer], [data-go]", form)) {
    button.addEventListener("click", () => showTab(button.dataset.composer || button.dataset.go, true));
  }
  $(".campaign-tabs-editor").addEventListener("keydown", event => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const tabs = $$("[data-composer]", form);
    const index = tabs.indexOf(event.target);
    if (index < 0) return;
    event.preventDefault();
    const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 :
      (index + tabs.length + (event.key === "ArrowRight" ? 1 : -1)) % tabs.length;
    showTab(tabs[next].dataset.composer, true);
  });
  form.addEventListener("focusin", event => { if (event.target.matches("[data-copy]")) copyTarget = event.target; });
  form.addEventListener("input", event => {
    if (event.target.name === "channel") {
      fields.after_contact_id.value = 0;
      populateLists();
    }
    if (event.target === nicheSubject || event.target === nicheBody) rememberNicheCopy();
    if (["list_id", "stage", "channel", "audience_mode", "segment_id"].includes(event.target.name)) {
      fields.after_contact_id.value = 0;
      showPlannerRoster();
    }
    changed();
  });
  function rememberNicheCopy() {
    const prior = nicheCopy.get(nicheChoice.value);
    const copy = {...prior, subject: nicheSubject.value, body: nicheBody.value};
    if (copy.subject.trim() || copy.body.trim() || copy.steps) nicheCopy.set(nicheChoice.value, copy);
    else nicheCopy.delete(nicheChoice.value);
  }
  nicheChoice.addEventListener("change", renderNicheCopy);
  $("#campaign-clear-niche").addEventListener("click", () => {
    nicheCopy.delete(nicheChoice.value);
    syncNicheChoices();
    changed();
  });
  $("#campaign-new-segment").addEventListener("click", () => SegmentUI.open(inlineCriteria, saved => {
    if (saved) applyAudience({segment_id: saved.id, criteria: saved.criteria});
  }));
  $("#campaign-edit-segment").addEventListener("click", () => {
    const saved = savedSegments.find(item => String(item.id) === fields.segment_id.value);
    if (saved) SegmentUI.open({}, updated => applyAudience({segment_id: updated?.id, criteria: saved.criteria}), saved);
  });
  $("#campaign-split-drafts").addEventListener("click", event => run(event.currentTarget, async () => {
    const data = payload();
    const fingerprint = JSON.stringify(data);
    if (lastSplit?.fingerprint !== fingerprint) lastSplit = {fingerprint, id: crypto.randomUUID()};
    const result = await api("/api/campaigns/split-drafts", {payload: data, request_id: lastSplit.id});
    flash(result.matched_pairs ? formatCount(result.created) + (result.created === 1 ? " draft" : " drafts") + " created, 0 launched." :
      "No email contacts match these filters.");
  }));
  $("#campaign-add-step").addEventListener("click", () => {
    if (steps().length >= limits[fields.channel.value]) return;
    addStep();
    changed();
    $("[data-follow-body]", steps().at(-1)).focus();
  });
  $("#campaign-steps").addEventListener("click", event => {
    if (!event.target.closest("[data-remove-step]")) return;
    event.target.closest(".campaign-step").remove();
    changed();
    $("#campaign-add-step").focus();
  });
  $(".campaign-variables").addEventListener("click", event => {
    const token = event.target.closest("[data-token]")?.dataset.token;
    if (!token) return;
    const canUse = copyTarget?.isConnected && !copyTarget.closest("[hidden]") &&
      (!token.endsWith("_link") || copyTarget.tagName === "TEXTAREA");
    const target = canUse ? copyTarget : fields.body;
    target.setRangeText("{" + token + "}", target.selectionStart, target.selectionEnd, "end");
    target.focus();
    if (target === nicheSubject || target === nicheBody) rememberNicheCopy();
    changed();
  });
  $("#campaign-save").addEventListener("click", event => run(event.currentTarget, () => save(payload(), revision)));
  $("#campaign-discard").addEventListener("click", event => run(event.currentTarget, async () => {
    if (!draft || !window.confirm("Discard this shared draft?")) return;
    await api("/api/campaigns/delete-draft", {draft_id: draft.id, version: draft.version});
    location.hash = "campaigns";
  }));
  $("#campaign-template").addEventListener("click", event => run(event.currentTarget, async () => {
    const result = await api("/api/draft", {channel: fields.channel.value, ...offerData()});
    useContent(result, false);
    changed();
  }));
  $("#demo-offer").addEventListener("click", event => run(event.currentTarget, async () => {
    for (const key of facts) fields[key].value = state.demo_offer[key];
    fields.name.value ||= "Follow-up process review";
    const result = await api("/api/draft", {channel: fields.channel.value, ...offerData()});
    useContent(result, false);
    changed();
  }));
  $("#campaign-generate").addEventListener("click", event => run(event.currentTarget, async () => {
    const before = revision;
    const target = route;
    const button = event.currentTarget;
    button.textContent = "Generating…";
    try {
      const result = await api("/api/campaigns/suggest", {channel: fields.channel.value, brief: fields.brief.value,
        tone: fields.tone.value, followups: Number(fields.ai_followups.value), ab: fields.ab.checked, ...offerData()});
      if (target !== route || before !== revision) {
        if (target === route) flash("The draft changed while AI was running. Generate again to use the latest brief.");
        return;
      }
      useContent(result);
      changed();
      flash(state.mode === "demo" ? "Sample sequence added." : "AI draft added. Review the copy before sending.");
    } finally {
      button.textContent = "Generate sequence";
    }
  }));

  listen(form, async () => {
    const content = payload();
    const versionAtClick = revision;
    if (!content.name) {
      fields.name.focus();
      throw Error("Name your campaign.");
    }
    if (!hasAudience(content)) {
      showTab("audience");
      (fields.audience_mode.value === "list" ? fields.list_id : fields.segment_id).focus();
      throw Error("Choose a customer list or a segment with a niche or state / province.");
    }
    if (!content.body.trim() || (content.channel === "email" && !content.subject.trim())) {
      showTab("sequence");
      (!content.subject.trim() && content.channel === "email" ? fields.subject : fields.body).focus();
      throw Error("Write the initial message and any email subject.");
    }
    const preview = await api("/api/campaigns/preview", content);
    if (versionAtClick !== revision || !route.startsWith("planner")) return;
    await save(content, versionAtClick);
    if (versionAtClick === revision && route.startsWith("planner")) displayReview(preview, content);
  });
  $("#campaign-review-step").addEventListener("change", renderReviewMessage);
  review.addEventListener("close", () => { if (!review.open) reviewRoster.clear(); });
  $("#campaign-review-person").addEventListener("change", event => {
    run(event.currentTarget, async () => {
      const current = reviewState;
      const preview = await api("/api/campaigns/preview", {...current.payload, sample_id: Number(event.target.value)});
      if (!review.open || reviewState !== current) return;
      current.stale = preview.audience_key !== current.data.audience_key;
      if (!current.stale) {
        current.data = preview;
        reviewSteps(preview, current.payload);
      }
      syncReview();
    });
  });
  $("#campaign-confirm").addEventListener("change", syncReview);
  $("#campaign-launch").addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    const current = reviewState;
    try {
      const result = await api("/api/campaigns/launch", {draft_id: current.draft.id, version: current.draft.version,
        audience_key: current.data.audience_key, expected_recipients: current.data.count,
        confirm_send: current.payload.channel === "email" || $("#campaign-confirm").checked});
      review.close();
      location.hash = "campaigns/" + result.campaign_id;
      await refresh();
      flash(result.duplicate ? "This campaign was already queued." : formatCount(result.queued) + " initial messages queued.");
    } catch (error) {
      $("#campaign-review-status").textContent = error.message;
      button.disabled = false;
    }
  });
  $("#campaign-test-open").addEventListener("click", () => openTest(copyData()));
  $("#campaign-review-test").addEventListener("click", () => openTest(reviewState.payload, reviewMessage(), reviewState.data.preview_niche));
  testForm.addEventListener("input", () => { if (testState) testState.request_id = crypto.randomUUID(); });
  testForm.addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.submitter;
    if (button.disabled) return;
    button.disabled = true;
    const current = testState;
    const status = $("#campaign-test-status");
    status.textContent = "Sending test…";
    try {
      const result = await api("/api/campaigns/test", {...current.content, step: current.message.step, preview_niche: current.preview_niche,
        variant: current.message.variant, request_id: current.request_id, destination: testForm.elements.destination.value,
        confirm_test: testForm.elements.confirm_test.checked});
      if (testState !== current) return;
      status.textContent = result.detail || "This test is still being processed.";
      if (result.status === "accepted" || result.status === "failed") current.request_id = crypto.randomUUID();
    } catch (error) {
      if (testState === current) status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
})();

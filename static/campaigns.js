"use strict";

(() => {
  const channelLabel = channel => channel === "sms" ? "SMS" : "Email";
  const formatCount = count => Number(count || 0).toLocaleString();
  const titleForStep = step => step ? "Follow-up " + step : "Initial message";
  let route = "";
  let loadController;
  let overviewFilter = "all";
  let perf = null;
  let bulkReport = null;
  let bulkPollTimer = 0;
  let report;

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
    ["open_rate", "Open rate", "opened", "recipients", "recipients opened", "mail"],
    ["reply_rate", "Reply rate", "replied", "recipients", "recipients replied", "message-square"],
    ["close_rate", "Close rate", "closed", "reached", "recipients closed (won)", "calendar-check"],
  ];

  // Report pages show open/reply rates in the engagement row, so they pass ``skip`` to avoid repeating them.
  const REPORT_SKIP = ["open_rate", "reply_rate"];
  function rateCards(container, metrics, {skip = []} = {}) {
    const target = $(container);
    if (!target) return;
    if (!metrics) { target.replaceChildren(); return; }
    target.replaceChildren(...RATE_INFO.filter(([key]) => !skip.includes(key)).map(([key, label, part, whole, caption, glyph]) => {
      const card = node("div", undefined, "campaign-rate campaign-rate-" + key.replace("_rate", ""));
      const top = node("div", undefined, "campaign-metric-label");
      top.append(node("span", label), icon(glyph));
      const value = node("strong", percent(metrics[key]));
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
  async function fetchEngagement(base, {bucket, includeBots}) {
    const query = new URLSearchParams({...(bucket ? {bucket} : {}), ...(includeBots ? {include_bots: "1"} : {})});
    return api(base + "/engagement" + (query.toString() ? "?" + query : ""));
  }

  const KPI = [
    ["sent", "Sent", "send", "sent", null], ["open_rate", "Open rate", "mail", "opened", "recipients"],
    ["click_rate", "Click rate", "mail-search", "clicked", "recipients"], ["ctor", "Click-to-open", "mail-search", "clicked", "opened"],
    ["reply_rate", "Reply rate", "message-square", "replied", "recipients"], ["unsubscribe_rate", "Unsubscribe rate", "mail", "unsubscribed", "recipients"],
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

  // Same timezone as the activity feed (campaignDate). Day buckets start at UTC midnight, so label them at midday
  // to keep the calendar date stable in any US/EU timezone.
  const shortDate = (t, bucket) => bucket === "hour" ? campaignDate(t, state.timezone, "hour") :
    campaignDate(t + 12 * 3600, state.timezone, "day");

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
    const matches = (campaign, group) => (!query || (campaign.name || "Untitled").toLowerCase().includes(query)) &&
      (!channel || channel === campaign.channel) && (overviewFilter === "all" || overviewFilter === group);
    const sends = state.campaigns.filter(campaign => matches(campaign, phase(campaign)[2])).map(campaign => {
      const [label, tone] = phase(campaign);
      const item = node("div", undefined, "campaign-table-name");
      const subtitle = campaign.next_send && !campaign.paused ? "Next " + campaignDate(campaign.next_send) :
        "Created " + campaignDate(campaign.created);
      item.append(link(campaign.name, "#campaigns/" + campaign.id), node("small", "Sequence · " + subtitle));
      return {sort: campaign.created || 0, cells: [item, channelLabel(campaign.channel), badge(label, tone),
        ...rateCells(perf?.campaigns?.[campaign.id], {openTracking: campaign.channel !== "email" || (perf?.campaign_tracking?.[campaign.id]?.opens ?? state.open_tracking),
          clickTracking: campaign.channel !== "email" || (perf?.campaign_tracking?.[campaign.id]?.clicks ?? state.click_tracking)})]};
    });
    const bulk = bulkRuns.filter(run => matches({...run, channel: "email"}, bulkPhase(run)[2])).map(run => {
      const [label, tone] = bulkPhase(run);
      const item = node("div", undefined, "campaign-table-name");
      const subtitle = run.status === "scheduled" && run.next_send ? "Next send " + campaignDate(run.next_send) :
        "Launched " + campaignDate(run.created);
      item.append(link(run.name, "#campaigns/assistant/results/" + run.id),
        node("small", "Campaign Studio · " + formatCount(run.eligible) + " recipients · " + subtitle));
      return {sort: run.created || 0, cells: [item, "Email", badge(label, tone), ...rateCells(run.metrics, {openTracking: run.open_tracking !== false, clickTracking: run.click_tracking !== false})]};
    });
    const all = [...sends, ...bulk].sort((a, b) => b.sort - a.sort).map(row => row.cells);
    const empty = !state.campaigns.length && !bulkRuns.length && overviewFilter === "all" && !query && !channel;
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
        "Use a registered, two-way number in a Twilio Messaging Service (US numbers need A2P 10DLC brand + campaign registration before carriers deliver marketing texts).",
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
    $("#campaign-report-pause").hidden = !active;
    $("#campaign-report-pause").textContent = data.paused ? "Resume" : "Pause";
    $("#campaign-report-cancel").hidden = !active;
    rateCards("#campaign-report-rates", data.metrics, {skip: REPORT_SKIP});
    metricCards("#campaign-report-metrics", [
      ["Accepted", totals("accepted"), "send"], ["Delivered", totals("delivered"), "calendar-check"],
      ["Queued", totals("queued"), "calendar-check"],
      ["Opted out", totals("opted_out"), "mail"], ["Delivery issues", totals("issues"), "triangle-alert"],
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
    retry: "Retrying", pause: "Provider paused", defer: "Deferred", requeued: "Requeued",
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
    const retry = $("#bulk-report-requeue");
    retry.hidden = !(data.requeueable > 0) || data.status === "cancelled";
    retry.textContent = "Retry " + formatCount(data.requeueable || 0) + " failed";
    const alert = $("#bulk-report-alert");
    alert.hidden = !(data.status === "paused" && data.paused_reason);
    alert.textContent = data.paused_reason || "";
    rateCards("#bulk-report-rates", m, {skip: REPORT_SKIP});
    metricCards("#bulk-report-metrics", [
      ["Audience", m.audience, "send"], ["Sent", m.sent, "mail"], ["Delivered", m.delivered, "calendar-check"],
      ["Failed / bounced", m.failed, "triangle-alert"],
      ["Meetings booked", m.booked, "calendar-check"],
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


  function navigateCampaigns(page) {
    const [part, id, sub] = routeForPage();
    const isBulk = part === "campaigns" && id === "bulk" && /^\d+$/.test(sub || "");
    const nextRoute = isBulk ? "campaigns/bulk/" + sub : part === page && id ? page + "/" + id : page;
    if (nextRoute === route) return;
    route = nextRoute;
    stopBulkPoll();
    bulkReport = null;
    loadController?.abort();
    loadController = new AbortController();
    const {signal} = loadController;
    if (page !== "campaigns") {
      report = null;
      for (const elId of ["campaign-rows", "campaign-variant-rows", "campaign-step-rows", "campaign-activity-rows"]) {
        $("#" + elId)?.replaceChildren();
      }
      return;
    }
    $("#campaign-home").hidden = route !== "campaigns";
    $("#campaign-setup").hidden = route !== "campaigns/setup";
    $("#campaign-assistant").hidden = route !== "campaigns/assistant";
    $("#sms-builder").hidden = route !== "campaigns/sms";
    if (route === "campaigns/sms") {
      $("#campaign-report").hidden = true;
      $("#campaign-bulk-report").hidden = true;
      window.scrollTo(0, 0);
      window.GDSms?.openBuilder();
      return;
    }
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
      for (const key of ["variants", "pause", "cancel"]) $("#campaign-report-" + key).hidden = true;
      $("#campaign-activity-more").hidden = true;
      void loadReport(signal).catch(error => { if (!signal.aborted) flash(error.message, true); });
    } else {
      if (route === "campaigns") overview();
      void loadOverview(signal).catch(error => { if (!signal.aborted) flash(error.message, true); });
    }
  }

  document.addEventListener("gd:navigate", event => navigateCampaigns(event.detail));
  document.addEventListener("gd:refresh", () => {
    if (route === "campaigns") overview();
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
  $("#bulk-report-requeue").addEventListener("click", event => run(event.currentTarget, async () => {
    if (!bulkReport || !window.confirm("Send again to the " + formatCount(bulkReport.requeueable) + " prospects whose email " +
      "failed? Make sure the sending mailbox is fixed first. Sends marked \"Unconfirmed\" may already have arrived.")) return;
    await api("/api/campaigns/bulk/requeue", {id: bulkReport.id});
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
  // Studio's Results view reuses the engagement report and the same status wording.
  window.CampaignEngagement = {mount: mountEngagement, phase: bulkPhase, badge};
})();

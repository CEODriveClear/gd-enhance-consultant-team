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
  let report;
  let reviewState;
  let testState;
  const plannerRoster = recipientRoster($("#campaign-planner-roster"));
  const reviewRoster = recipientRoster($("#campaign-review-roster"));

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

  function recipientRoster(container) {
    container.append($("#campaign-roster-template").content.cloneNode(true));
    const summary = $("[data-roster-summary]", container);
    const list = $("[data-roster-list]", container);
    const body = $("tbody", list);
    const pager = $(".campaign-roster-pager", container);
    const previous = $("[data-roster-previous]", pager);
    const next = $("[data-roster-next]", pager);
    const statuses = {eligible: ["Eligible", "teal"], needs_consent: ["Needs consent", "warn"],
      suppressed: ["Opted out / suppressed", "muted"]};
    let selection, request, cursor, position;
    let pages;

    function controls() {
      pager.hidden = !cursor && position === 0;
      previous.disabled = Boolean(request) || position === 0;
      next.disabled = Boolean(request) || !cursor;
      $("[data-roster-page]", pager).textContent = "Page " + (position + 1);
    }

    function renderPage(data, index) {
      const {excludes: counts} = data;
      const channel = selection.channel === "sms" ? "phone numbers" : "email addresses";
      summary.textContent = [formatCount(counts.channel_total) + " " + channel,
        formatCount(counts.eligible) + " eligible", formatCount(counts.needs_consent) + " without consent",
        formatCount(counts.opted_out) + " suppressed"].join(" · ");
      body.replaceChildren(...data.contacts.map(contact => {
        const row = node("tr");
        const identity = node("td");
        const status = node("td");
        const name = contact.name || contact.company;
        if (name) identity.append(node("strong", name));
        if (contact.company && contact.company !== name) identity.append(node("small", contact.company));
        identity.append(node("span", contact.address, "campaign-roster-address"));
        status.append(badge(...statuses[contact.status]));
        row.append(identity, status);
        return row;
      }));
      list.hidden = data.contacts.length === 0;
      list.scrollTop = 0;
      cursor = data.next_contact;
      position = index;
      controls();
    }

    async function loadPage(index) {
      if (!selection || request) return;
      request = new AbortController();
      const {signal} = request;
      if (!body.childElementCount) summary.textContent = "Loading list contacts…";
      controls();
      try {
        const data = await api("/api/campaigns/contacts", {...selection, after: pages[index]}, {signal});
        if (!signal.aborted) renderPage(data, index);
      } catch (error) {
        if (!signal.aborted) summary.textContent = error.message;
      } finally {
        if (!signal.aborted) {
          request = null;
          controls();
        }
      }
    }

    function clear() {
      request?.abort();
      request = null;
      selection = null;
      position = 0;
      cursor = null;
      pages = [0];
      body.replaceChildren();
      list.hidden = true;
      container.hidden = true;
    }

    previous.addEventListener("click", () => void loadPage(position - 1));
    next.addEventListener("click", () => {
      pages[position + 1] = cursor;
      void loadPage(position + 1);
    });
    return {
      clear,
      show(listId, channel, initial) {
        clear();
        if (!listId) return;
        selection = {list_id: listId, channel};
        container.hidden = false;
        if (initial) renderPage(initial, 0);
        else void loadPage(0);
      },
    };
  }

  function showPlannerRoster() {
    if (!route.startsWith("planner") || $("#campaign-audience-pane").hidden) plannerRoster.clear();
    else plannerRoster.show(Number(fields.list_id.value), fields.channel.value);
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

  function phase(campaign) {
    if (campaign.cancelled) return ["Cancelled", "muted", "finished"];
    if (campaign.paused) return ["Paused", "warn", "active"];
    if (campaign.queued) {
      const scheduled = campaign.next_send > Math.floor(Date.now() / 1000);
      const initial = campaign.starts > Math.floor(Date.now() / 1000);
      return [scheduled && initial ? "Scheduled" : "In progress", "teal", "active"];
    }
    if (campaign.issues && !campaign.sent) return ["Needs attention", "warn", "finished"];
    return ["Completed", "muted", "finished"];
  }

  function overview() {
    const active = state.campaigns.filter(campaign => phase(campaign)[2] === "active").length;
    metricCards("#campaign-summary", [
      ["Active campaigns", active, "send"], ["Accepted", state.totals.sent, "mail"],
      ["Delivered", state.totals.delivered, "calendar-check"], ["Replies", state.totals.replies, "message-square"],
    ]);
    const query = $("#campaign-search").value.trim().toLowerCase();
    const channel = $("#campaign-channel-filter").value;
    const matches = (campaign, group) => (!query || (campaign.name || "Untitled draft").toLowerCase().includes(query)) &&
      (!channel || channel === campaign.channel) && (overviewFilter === "all" || overviewFilter === group);
    const drafts = draftRows.filter(campaign => matches(campaign, "draft")).map(campaign => {
      const item = node("div", undefined, "campaign-table-name");
      item.append(link(campaign.name || "Untitled draft", "#planner/" + campaign.id),
        node("small", "Edited " + campaignDate(campaign.updated)));
      return [item, channelLabel(campaign.channel), badge("Draft", "violet"), "—", "—", "—", "—"];
    });
    const sends = state.campaigns.filter(campaign => matches(campaign, phase(campaign)[2])).map(campaign => {
      const [label, tone] = phase(campaign);
      const item = node("div", undefined, "campaign-table-name");
      const subtitle = campaign.next_send && !campaign.paused ? "Next " + campaignDate(campaign.next_send) :
        "Created " + campaignDate(campaign.created);
      item.append(link(campaign.name, "#campaigns/" + campaign.id), node("small", subtitle));
      return [item, channelLabel(campaign.channel), badge(label, tone), formatCount(campaign.sent),
        formatCount(campaign.delivered), formatCount(campaign.replies), formatCount(campaign.issues)];
    });
    const empty = !draftRows.length && !state.campaigns.length && overviewFilter === "all" && !query && !channel;
    $("#campaign-empty").hidden = !empty;
    $("#campaign-home .campaign-table").hidden = empty;
    rows("campaign-rows", [...drafts, ...sends], 7, "No campaigns match these filters.");
  }

  function showConnections(connections, origin) {
    const setup = [
      ["email", "Email", "mail", [
        "Verify the sender in Postmark and use a broadcast message stream.",
        "Set EMAIL_REPLY_TO to the inbound email address. Use Basic Auth username postmark and your configured webhook password for both endpoints.",
      ], ["POSTMARK_SERVER_TOKEN", "POSTMARK_WEBHOOK_PASSWORD", "EMAIL_FROM", "EMAIL_REPLY_TO", "EMAIL_BROADCAST_STREAM", "BUSINESS_MAILING_ADDRESS"],
      ["/webhooks/postmark/inbound", "/webhooks/postmark/events"], "https://postmarkapp.com/developer/webhooks/webhooks-overview"],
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
        const docs = link("Provider guide ↗", url);
        docs.target = "_blank";
        docs.rel = "noopener noreferrer";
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
    $("#campaign-report-next").hidden = !data.next_batch || !payload.list_id || data.cancelled;
    $("#campaign-report-pause").hidden = !active;
    $("#campaign-report-pause").textContent = data.paused ? "Resume" : "Pause";
    $("#campaign-report-cancel").hidden = !active;
    metricCards("#campaign-report-metrics", [
      ["Accepted", totals("accepted"), "send"], ["Delivered", totals("delivered"), "calendar-check"],
      ["Recipients replied", totals("replied"), "message-square"], ["Queued", totals("queued"), "calendar-check"],
      ["Opted out", totals("opted_out"), "mail"], ["Delivery issues", totals("issues"), "triangle-alert"],
      ...(payload.channel === "email" && state.open_tracking ? [["Recipients opened", totals("opened"), "mail"]] : []),
      ...(payload.channel === "email" && state.click_tracking ? [["Recipients clicked", totals("clicked"), "mail-search"]] : []),
    ]);
    $("#campaign-report-variants").hidden = !payload.variant_b;
    if (payload.variant_b) rows("campaign-variant-rows", data.stats.map(row => [
      "Variant " + row.variant, formatCount(row.recipients), formatCount(row.initial_accepted),
      formatCount(row.initial_delivered), formatCount(row.replied),
      row.initial_accepted ? (row.replied / row.initial_accepted * 100).toFixed(1) + "%" : "—",
      formatCount(row.opted_out),
    ]), 7, "Variant results will appear after launch.");
    rows("campaign-step-rows", [0, ...payload.steps.map((_, index) => index + 1)].map(index => {
      const step = data.steps.find(item => item.step === index) || {};
      return [titleForStep(index), formatCount(step.enrolled), formatCount(step.accepted),
        formatCount(step.delivered), formatCount(step.queued)];
    }), 5, "No messages in the sequence.");
    rows("campaign-activity-rows", activityRows(data.activity), 4, "No recipient activity yet.");
    $("#campaign-activity-more").hidden = !data.next;
  }

  async function loadOverview(signal) {
    const data = await api("/api/campaigns/drafts", undefined, {signal});
    if (signal?.aborted) return;
    draftRows = data.drafts;
    if (route === "campaigns/setup") showConnections(data.connections, data.origin);
    else if (route === "campaigns") overview();
  }

  async function loadReport(signal) {
    const [view, id] = routeForPage();
    if (view !== "campaigns" || !/^\d+$/.test(id || "")) return;
    const result = await api("/api/campaigns/" + id, undefined, {signal});
    if (!signal?.aborted && route === "campaigns/" + id) showReport(result);
  }

  function showTab(tab, focus = false) {
    for (const button of $$("[data-composer]", form)) {
      const selected = button.dataset.composer === tab;
      button.setAttribute("aria-selected", String(selected));
      button.tabIndex = selected ? 0 : -1;
      $("#" + button.getAttribute("aria-controls")).hidden = !selected;
      if (selected && focus) button.focus();
    }
    showPlannerRoster();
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
      steps: sequenceData(), variant_b: fields.ab.checked ? {
        subject: email ? fields.subject_b.value : "", body: fields.body_b.value,
      } : null};
  }

  function payload() {
    return {...copyData(), ...offerData(),
      name: fields.name.value.trim(), list_id: Number(fields.list_id.value), stage: fields.stage.value,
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
    const list = state.lists.find(entry => entry.id === Number(fields.list_id.value));
    $("#campaign-side-audience").textContent = list ?
      (fields.stage.value ? "Stage filter applied" : formatCount(list[channel]) + " eligible of " +
        formatCount(list[channel + "_total"])) : "Choose a list";
    $("#campaign-side-steps").textContent = (count + 1) + (count ? " messages" : " message") +
      (fields.ab.checked ? " · A/B" : "");
    const sender = $("#campaign-side-sender");
    sender.textContent = state.mode === "demo" ? "Simulated" : !connected ? "Setup needed" : email ? "Postmark" : "Twilio";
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
    else if (content.variant_b && data.count < 2) issue = "A/B tests need at least two recipients.";
    else if (!data.sender_ready) issue = "Connect your " + channelLabel(content.channel) + " sender in Sender setup.";
    else if (reviewState.stale) issue = "The audience changed. Close and review the campaign again.";
    $("#campaign-review-status").textContent = issue;
    $("#campaign-confirm").disabled = Boolean(issue);
    $("#campaign-launch").disabled = Boolean(issue) || !$("#campaign-confirm").checked;
    $("#campaign-review-test").disabled = !data.sender_ready;
  }

  function displayReview(preview, content) {
    reviewState = {data: preview, payload: content, draft: {...draft}, stale: false};
    $("#campaign-review-audience").textContent = content.name + " · " + channelLabel(content.channel) +
      (state.mode === "demo" ? " · Demo" : "");
    $("#campaign-review-time").textContent = campaignDate(preview.times[0], content.window.timezone);
    $("#campaign-review-count").textContent = formatCount(preview.count) + " eligible";
    $("#campaign-review-excludes").textContent = preview.has_more ? "More eligible contacts are available after this batch." : "";
    reviewRoster.show(content.list_id, content.channel, preview);
    const people = $("#campaign-review-person");
    people.replaceChildren(...(preview.samples.length ? preview.samples.map(person => new Option(
      [person.name || person.prospect_name || person.company, person.address].filter(Boolean).join(" · "), person.id
    )) : [new Option("Sample recipient", "")]));
    people.value = preview.sample_id || "";
    people.disabled = preview.samples.length < 2;
    $("#campaign-review-step").replaceChildren(...preview.messages.map((message, index) => new Option(
      titleForStep(message.step) + (preview.messages.some(item => item.step === message.step && item.variant === "B") ?
        " · " + message.variant : ""), index)));
    $("#campaign-review-times").replaceChildren(...preview.times.map((time, step) =>
      node("li", titleForStep(step) + " · " + campaignDate(time, content.window.timezone))));
    $("#campaign-confirm").checked = false;
    $("#campaign-launch").textContent = state.mode === "demo" ? "Queue demo campaign" : "Queue campaign";
    renderReviewMessage();
    syncReview();
    review.showModal();
  }

  function openTest(content, message = {step: 0, variant: "A"}) {
    testState = {content, message, request_id: crypto.randomUUID()};
    testForm.reset();
    const sms = content.channel === "sms";
    const locationField = testForm.elements.destination;
    locationField.type = sms ? "tel" : "email";
    locationField.placeholder = sms ? "+1 918 555 0100" : "you@example.com";
    $("#campaign-test-label").textContent = sms ? "Your phone number" : "Your email address";
    $("#campaign-test-status").textContent = "";
    $("#campaign-test-message").textContent = titleForStep(message.step) +
      (content.variant_b && (!message.step || message.variant === "B") ? " · Variant " + message.variant : "") +
      (state.mode === "demo" ? " · Simulated delivery" : "");
    tester.showModal();
  }

  function navigateCampaigns(page) {
    const [part, id] = routeForPage();
    const nextRoute = part === page && id ? page + "/" + id : page;
    if (nextRoute === route) return;
    const previously = route;
    route = nextRoute;
    plannerRoster.clear();
    loadController?.abort();
    loadController = new AbortController();
    const {signal} = loadController;
    for (const dialog of [tester, review]) if (dialog.open) dialog.close();
    if (page === "campaigns") {
      $("#campaign-home").hidden = route !== "campaigns";
      $("#campaign-setup").hidden = route !== "campaigns/setup";
      const reportPane = $("#campaign-report");
      reportPane.hidden = !/^\d+$/.test(id || "");
      report = null;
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
        else showPlannerRoster();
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
    if (["list_id", "stage"].includes(event.target.name)) fields.after_contact_id.value = 0;
    if (["list_id", "channel"].includes(event.target.name)) showPlannerRoster();
    changed();
  });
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
    if (!content.list_id) {
      showTab("audience");
      fields.list_id.focus();
      throw Error("Choose a customer list.");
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
      if (!current.stale) current.data = preview;
      renderReviewMessage();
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
        confirm_send: $("#campaign-confirm").checked});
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
  $("#campaign-review-test").addEventListener("click", () => openTest(reviewState.payload, reviewMessage()));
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
      const result = await api("/api/campaigns/test", {...current.content, step: current.message.step,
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

"use strict";

const $ = (selector, parent = document) => parent.querySelector(selector);
const $$ = (selector, parent = document) => [...parent.querySelectorAll(selector)];
const planner = $("#campaign-planner-form");
const notice = $("#notice");
const offerKeys = ["outcome", "first_step", "quick_win", "proof", "turnaround", "effort"];
const pageNames = ["mission", "territory", "overview", "campaigns", "planner", "lists", "leads", "discovery", "inbox", "appointments"];
const commands = [
  ["mission", "Mission", "Revenue goal and prospect globe"],
  ["territory", "Territory", "United States and Canada"],
  ["overview", "Prospects", "Pipeline map and prospect list"],
  ["lists", "Customer lists", "Import and review lists"],
  ["leads", "Lead Finder", "Search for businesses"],
  ["discovery", "Email finder", "Public company emails"],
  ["inbox", "Inbox", "Conversations"],
  ["campaigns", "Campaigns", "Sends and replies"],
  ["planner", "Campaign planner", "Build an offer"],
  ["appointments", "Appointments", "Open times"],
];
let state;
let discovered = [];
let importPoll;
let activeImports = false;
let contactId = null;
let launchId = crypto.randomUUID();
let replyId = crypto.randomUUID();

function node(tag, content, className) {
  const el = document.createElement(tag);
  if (content !== undefined) el.textContent = content;
  if (className) el.className = className;
  return el;
}

function icon(name) {
  const el = node("span", undefined, "icon i-" + name);
  el.setAttribute("aria-hidden", "true");
  return el;
}

function control(label, action) {
  const button = node("button", label, "secondary");
  button.type = "button";
  button.addEventListener("click", () => run(button, action));
  return button;
}

function rows(id, records, columns, emptyText) {
  const body = $("#" + id);
  body.replaceChildren();
  if (!records.length) {
    const row = node("tr");
    const message = node("td", emptyText, "pill");
    message.colSpan = columns;
    row.append(message);
    body.append(row);
  }
  for (const columns of records) {
    const row = node("tr");
    for (const value of columns) {
      const cell = node("td");
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value ?? "—";
      row.append(cell);
    }
    body.append(row);
  }
}

function flash(message, error = false) {
  notice.textContent = message;
  notice.classList.toggle("error", error);
  notice.hidden = false;
}

async function api(route, data, {signal} = {}) {
  const response = await fetch(route, data === undefined ? {signal} : {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-GD-Request": "1"},
    body: JSON.stringify(data),
    signal,
  });
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "The request failed.");
  return result;
}

async function run(button, task) {
  if (button?.disabled) return;
  if (button) button.disabled = true;
  notice.hidden = true;
  try {
    await task();
  } catch (error) {
    flash(error.message, true);
  } finally {
    if (button) button.disabled = false;
  }
}

function listen(form, action) {
  form.addEventListener("submit", event => {
    event.preventDefault();
    void run(event.submitter, () => action(form.elements));
  });
}

function campaignDate(stamp) {
  if (!stamp) return "—";
  return new Intl.DateTimeFormat("en-US", {
    timeZone: state.timezone, month: "short", day: "numeric", hour: "numeric",
    minute: "2-digit", timeZoneName: "short",
  }).format(new Date(stamp * 1000));
}

function channelName(value) {
  return value === "sms" ? "Text" : "Email";
}

let activeWorkspacePage;

function navigate() {
  const id = location.hash.replace(/^#/, "").split("/")[0];
  const locked = !state || state.mode === "locked";
  const page = !locked && pageNames.includes(id) ? id : locked ? "overview" : "mission";
  document.body.classList.toggle("mission-mode", page === "mission");
  const mission = $("#mission");
  if (mission) mission.hidden = page !== "mission";
  for (const view of $$("[data-view]")) view.hidden = page !== view.dataset.view;
  for (const tab of $$("[data-page]")) {
    if (tab.dataset.page === page) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  const side = $(`.sidebar [data-page="${page}"]`);
  if (side) $("#workspace-page").textContent = side.textContent.trim();
  if (page !== activeWorkspacePage) {
    window.scrollTo(0, 0);
    if (page === "mission" && mission) mission.scrollTop = 0;
    activeWorkspacePage = page;
  }
  if (page === "inbox" && contactId) void run(null, () => openThread(contactId));
  if (page === "lists" && state) void run(null, refreshImports);
  document.dispatchEvent(new CustomEvent("gd:navigate", {detail:page}));
}

function toggleNavigation(open) {
  $(".sidebar").classList.toggle("nav-open", open);
  $("#nav-toggle").setAttribute("aria-expanded", String(open));
}

function searchProspects(query = "") {
  if (!state || state.mode === "locked" || $("#prospect-detail").open) return;
  const focus = () => {
    const field = $("#prospect-search");
    if (query) {
      field.value = query;
      field.dispatchEvent(new Event("input"));
    }
    field.focus();
  };
  if ($('[data-view="overview"]').hidden) {
    window.addEventListener("hashchange", focus, {once:true});
    location.hash = "overview";
  } else focus();
}

function renderCommands(query) {
  const needle = query.trim().toLowerCase();
  const box = $("#command-results");
  box.replaceChildren();
  const matches = commands.filter(([, label, hint]) => !needle || `${label} ${hint}`.toLowerCase().includes(needle));
  for (const [id, label, hint] of matches) {
    const button = node("button", undefined, "command-item");
    button.type = "button";
    button.setAttribute("role", "option");
    button.append(node("strong", label), node("small", hint));
    button.addEventListener("click", () => {
      $("#command-palette").close();
      location.hash = id;
    });
    box.append(button);
  }
  if (needle) {
    const button = node("button", undefined, "command-item");
    button.type = "button";
    button.setAttribute("role", "option");
    button.append(node("strong", `Search prospects for “${query.trim()}”`), node("small", "Opens the prospect map"));
    button.addEventListener("click", () => {
      $("#command-palette").close();
      searchProspects(query.trim());
    });
    box.append(button);
  }
  const first = $("button", box);
  if (first) first.classList.add("is-active");
}

function openPalette() {
  if (!state || state.mode === "locked" || $("#prospect-detail").open || $("#command-palette").open) return;
  $("#command-input").value = "";
  renderCommands("");
  $("#command-palette").showModal();
  $("#command-input").focus();
}

function selectedList() {
  return state?.lists.find(list => String(list.id) === planner.elements.list_id.value);
}

function eligible() {
  return selectedList()?.[planner.elements.channel.value] || 0;
}

function showChannel() {
  const sms = planner.elements.channel.value === "sms";
  $("#subject-label").hidden = sms;
  planner.elements.subject.required = !sms;
  $("[data-step='2']").hidden = sms;
  planner.elements.hours2.disabled = sms;
  for (const key of ["body", "step1", "step2"]) planner.elements[key].maxLength = sms ? 1000 : 12000;
  $("#eligible").textContent = eligible().toLocaleString() + " eligible";
}

function render() {
  const locked = state.mode === "locked";
  document.body.dataset.mode = state.mode;
  $("#access-gate").hidden = !locked;
  $("#admin-link").hidden = !state.admin_configured;
  $("#sign-out").hidden = !state.admin_session;
  $("#access-message").textContent = state.admin_configured ?
    "Sign in to view contact details, import lists, and log calls." :
    "Set an admin password in your deployment to import lists or view records.";
  for (const item of $$("[data-private]")) item.hidden = locked;
  $("#mode").textContent = locked ? "Sign-in required" : state.mode === "demo" ? "Demo mode" : "Live workspace";
  $("#connection").textContent = locked ? "Contact and call records protected" : state.mode === "demo" ? "Simulated email, SMS and replies" :
    [state.channels.email ? "Email connected" : "Email offline", state.channels.sms ? "SMS connected" : "SMS offline",
      state.ai_ready ? "AI enabled" : "AI offline"].join(" · ");
  $("#demo-offer").hidden = !state.demo_offer;
  $("#demo-import").hidden = state.mode !== "demo";
  $("#pay-switch").hidden = !state.payments_ready;
  planner.elements.auto_reply.disabled = !state.ai_ready;
  if (!state.ai_ready) planner.elements.auto_reply.checked = false;
  $("#outreach-window").textContent = state.mode === "live" ?
    `Campaign sends run Monday–Friday, 9 a.m.–5 p.m. in ${state.timezone}. The queue moves after-hours sends to the next window.` :
    "Demo follows your selected times and keeps every message inside this app.";

  const cards = [["sent", "Accepted by sender", "send"], ["opened", "Email opens recorded", "mail"],
    ["replies", "Customer replies", "message-square"], ["booked", "Appointments booked", "calendar-check"],
    ["paid", "Payments recorded", "circle-dollar-sign"], ["review", "Needs team review", "triangle-alert"]];
  $("#metrics").replaceChildren(...cards.map(([key, label, glyph]) => {
    const card = node("div", undefined, "metric");
    const value = key === "opened" && !state.open_tracking ? "Off" : state.totals[key].toLocaleString();
    card.dataset.metric = key;
    const header = node("div", undefined, "metric-head");
    const badge = node("span", undefined, "metric-icon");
    badge.append(icon(glyph));
    header.append(node("span", label), badge);
    card.append(header, node("strong", value));
    return card;
  }));
  rows("campaign-rows", state.campaigns.map(campaign => {
    const action = control(campaign.paused ? "Resume" : "Pause", async () => {
      await api("/api/pause", {campaign_id: campaign.id, paused: !campaign.paused});
      await refresh();
      flash(campaign.paused ? "Campaign resumed." : "Campaign paused.");
    });
    return [campaign.name, channelName(campaign.channel), campaign.paused ? "Paused" : campaignDate(campaign.next_send),
      campaign.sent, campaign.replies, campaign.booked, campaign.issues, campaign.next_batch, action];
  }), 9, "No campaigns yet.");
  rows("list-rows", state.lists.map(list => [list.name, list.total, list.email, list.sms]), 4, "No lists imported.");
  rows("slots", state.slots.map(slot => [
    campaignDate(slot.starts), slot.booked ? "Booked" : "Available", slot.name || "—",
    slot.booked ? (slot.contact_id ? control("Open conversation", async () => {
      contactId = slot.contact_id;
      location.hash = "inbox";
      await openThread(contactId);
    }) : "—") : control("Remove", async () => {
      await api("/api/remove-slot", {slot_id: slot.id});
      await refresh();
    }),
  ]), 4, "No appointment times yet.");
  const select = planner.elements.list_id;
  const previous = select.value;
  const options = state.lists.map(list => new Option(list.name, list.id));
  select.replaceChildren(...(options.length ? options : [new Option("Import a customer list", "")]));
  if (options.some(option => option.value === previous)) select.value = previous;
  showChannel();
  renderConversations();
}

function renderConversations() {
  const parent = $("#conversations");
  parent.replaceChildren();
  if (!state.inbox.length) {
    parent.append(node("p", "No conversations yet.", "pill"));
    return;
  }
  for (const thread of state.inbox) {
    const button = control(thread.name || thread.address, () => openThread(thread.id));
    button.className = "conversation";
    button.setAttribute("aria-pressed", String(thread.id === contactId));
    const summary = thread.status === "review" ? "Needs team review" : thread.body;
    button.append(node("small", channelName(thread.channel) + " · " + summary));
    parent.append(button);
  }
}

function messageText(body) {
  const paragraph = node("p");
  const parts = body.split(/(https?:\/\/[^\s]+\/(?:book|pay)\/[A-Za-z0-9_-]{32})/);
  for (const [index, part] of parts.entries()) {
    if (index % 2) {
      try {
        const link = new URL(part);
        if (link.origin === location.origin || (state.mode === "demo" && link.hostname === "127.0.0.1" && link.port === location.port)) {
          const anchor = node("a", part);
          anchor.href = part;
          anchor.target = "_blank";
          anchor.rel = "noopener noreferrer";
          paragraph.append(anchor);
          continue;
        }
      } catch {
        // Leave malformed links visible as text.
      }
    }
    paragraph.append(document.createTextNode(part));
  }
  return paragraph;
}

async function openThread(id) {
  const changed = contactId !== id;
  contactId = id;
  const {contact, messages} = await api("/api/thread/" + id);
  if (contactId !== id) return;
  if (changed) {
    $("#reply").reset();
    $("#simulate").reset();
    replyId = crypto.randomUUID();
  }
  renderConversations();
  const head = $("#thread-head");
  const group = node("div");
  group.append(node("h2", contact.name || contact.address), node("p", contact.address +
    (contact.suppressed ? " · Opted out" : contact.opted_in ? " · Opted in" : " · Consent unavailable")));
  head.replaceChildren(group, control("Refresh", async () => { await refresh(); await openThread(id); }));
  const kinds = {inbound: "Customer", initial: "Initial outreach", followup: "Follow-up", auto_reply: "Automatic reply", manual: "Team reply"};
  $("#messages").replaceChildren(...messages.map(entry => {
    const box = node("div", undefined, "message " + (entry.kind === "inbound" ? "inbound" : "outbound"));
    const suffix = entry.kind === "inbound" ? "" : " · " + entry.status;
    box.append(node("div", kinds[entry.kind] + suffix + " · " + campaignDate(entry.created), "pill"));
    if (entry.subject) box.append(node("strong", entry.subject));
    box.append(messageText(entry.body));
    if (entry.detail) box.append(node("div", entry.detail, "pill"));
    if (contact.channel === "email" && entry.status === "accepted" && state.mode === "demo" && !entry.opened) {
      box.append(control("Simulate open", async () => {
        await api("/api/demo/open", {message_id: entry.id});
        await refresh();
        await openThread(id);
      }));
    }
    return box;
  }));
  $("#reply").hidden = !contact.opted_in || !!contact.suppressed;
  $("#reply-subject").hidden = contact.channel !== "email";
  $("#reply").elements.body.maxLength = contact.channel === "sms" ? 1000 : 12000;
  $("#simulate").hidden = state.mode !== "demo";
}

async function refresh() {
  const first = !state;
  try {
    state = await api("/api/state");
    render();
    if (first || state.mode === "locked") navigate();
    document.dispatchEvent(new CustomEvent("gd:refresh"));
  } finally {
    document.documentElement.classList.remove("booting");
  }
}

function offerData() {
  return {
    offer: Object.fromEntries(offerKeys.map(key => [key, planner.elements[key].value.trim()])),
    confirm_proof: planner.elements.confirm_proof.checked,
  };
}

function useDraft(draft) {
  const e = planner.elements;
  e.subject.value = draft.subject;
  e.body.value = draft.body;
  for (let i = 0; i < 2; i += 1) {
    const step = draft.steps[i];
    e["step" + (i + 1)].value = step?.body || "";
    e["hours" + (i + 1)].value = step?.hours || (i === 0 ? 72 : 168);
  }
  e.confirm_send.checked = false;
  $("#send-times").hidden = true;
}

planner.elements.list_id.addEventListener("change", () => {
  planner.elements.after_contact_id.value = "0";
  showChannel();
  planner.elements.confirm_send.checked = false;
});
planner.addEventListener("input", event => {
  if (event.target.name !== "confirm_send") planner.elements.confirm_send.checked = false;
  if (["list_id", "channel", "recipient_limit", "after_contact_id"].includes(event.target.name)) $("#batch-result").textContent = "";
  if (/^(starts|hours[12]|step[12])$/.test(event.target.name)) $("#send-times").hidden = true;
});
planner.elements.channel.addEventListener("change", () => {
  planner.elements.after_contact_id.value = "0";
  showChannel();
  useDraft({body: "", subject: "", steps: []});
});

$("#draft").addEventListener("click", event => run(event.currentTarget, async () => {
  const draft = await api("/api/draft", {channel: planner.elements.channel.value, ...offerData()});
  useDraft(draft);
  $("#copy-panel").scrollIntoView({block: "start"});
  flash("Draft ready. Review the wording and send times before queuing.");
}));

$("#demo-offer").addEventListener("click", event => run(event.currentTarget, async () => {
  for (const key of offerKeys) planner.elements[key].value = state.demo_offer[key];
  if (!planner.elements.name.value) planner.elements.name.value = "Follow-up process review";
  const draft = await api("/api/draft", {channel: planner.elements.channel.value, ...offerData()});
  useDraft(draft);
  flash("Sample campaign loaded.");
}));

function scheduleData(e) {
  const steps = (e.channel.value === "sms" ? [1] : [1, 2])
    .filter(index => e["step" + index].value.trim())
    .map(index => ({body: e["step" + index].value, hours: Number(e["hours" + index].value)}));
  return {channel: e.channel.value, steps, starts: e.starts.value ? new Date(e.starts.value).toISOString() : ""};
}

$("#preview-plan").addEventListener("click", event => run(event.currentTarget, async () => {
  const {times} = await api("/api/plan", scheduleData(planner.elements));
  const list = $("#send-times");
  list.replaceChildren(...times.map((stamp, index) => node("li",
    (index ? "Estimated follow-up " + index : "Initial outreach") + " · " + campaignDate(stamp))));
  list.hidden = false;
}));

function batchData(e) {
  return {channel: e.channel.value, list_id: Number(e.list_id.value),
    recipient_limit: Number(e.recipient_limit.value), after_contact_id: Number(e.after_contact_id.value)};
}

async function previewRecipients(e) {
  const {count, has_more: more} = await api("/api/batch", batchData(e));
  $("#batch-result").textContent = `${count.toLocaleString()} eligible in this batch` +
    (more ? " · More recipients available." : ".");
  return count;
}

$("#preview-batch").addEventListener("click", event => run(event.currentTarget,
  () => previewRecipients(planner.elements)));

listen(planner, async e => {
  if (!selectedList()) throw Error("Choose a list with eligible contacts.");
  const count = await previewRecipients(e);
  if (count < 1) throw Error("There are no eligible recipients in this batch.");
  const result = await api("/api/launch", {
    ...offerData(), ...scheduleData(e), ...batchData(e), request_id: launchId, name: e.name.value,
    expected_recipients: count,
    subject: e.subject.value, body: e.body.value,
    confirm_send: e.confirm_send.checked, auto_reply: e.auto_reply.checked && !e.auto_reply.disabled,
    auto_payment: state.payments_ready && e.auto_payment.checked,
  });
  launchId = crypto.randomUUID();
  e.confirm_send.checked = false;
  if (result.next_batch) e.after_contact_id.value = result.next_batch;
  await refresh();
  location.hash = "campaigns";
  flash(result.duplicate ? "This campaign had already been queued." :
    `${result.queued} initial messages queued. Scheduled start ${campaignDate(result.starts)}.`);
});

async function refreshImports() {
  window.clearTimeout(importPoll);
  const {jobs} = await api("/api/import-jobs");
  const hadActive = activeImports;
  activeImports = jobs.some(job => ["queued", "processing"].includes(job.status));
  rows("imports", jobs.map(job => {
    const status = {queued: "Queued", processing: "Processing", done: "Complete", failed: "Needs review"};
    const issues = node("div");
    if (job.errors.length || job.detail) {
      const details = node("details");
      details.append(node("summary", job.error_count ? `${job.error_count.toLocaleString()} issues` : "Details"));
      if (job.detail) details.append(node("p", job.detail));
      for (const message of job.errors) details.append(node("p", message));
      issues.append(details);
    } else {
      issues.textContent = "0";
    }
    return [job.list_name, status[job.status], job.records.toLocaleString(),
      job.contact_channels.toLocaleString(), issues];
  }), 5, "No CSV uploads yet.");
  if (activeImports) importPoll = window.setTimeout(() => void refreshImports().catch(error => flash(error.message, true)), 1000);
  if (hadActive && !activeImports) await refresh();
}

listen($("#import"), async e => {
  const file = e.file.files[0];
  if (!file || file.size > 250 * 1024 * 1024) throw Error("Choose a CSV up to 250 MB.");
  const button = $("button[type=submit]", $("#import"));
  button.textContent = "Uploading CSV…";
  try {
    const response = await fetch("/api/import-upload", {method: "POST", body: file, headers: {
      "Content-Type": "text/csv", "X-GD-Request": "1", "X-GD-List": encodeURIComponent(e.list_name.value),
      "X-GD-Consent": e.confirm_consent.checked ? "1" : "0",
    }});
    const result = await response.json();
    if (!response.ok) throw Error(result.error || "Upload failed.");
    activeImports = true;
    await refreshImports();
    flash("CSV received. Track its progress in Import activity.");
  } finally {
    button.textContent = "Import customers";
  }
});

$("#demo-import").addEventListener("click", event => run(event.currentTarget, async () => {
  const sample = await (await fetch("/sample.csv")).text();
  await api("/api/import", {list_name: "Sample customers", csv: sample, confirm_consent: true});
  await refresh();
  flash("Sample customers imported.");
}));

listen($("#reply"), async e => {
  await api("/api/reply", {contact_id: contactId, request_id: replyId, subject: e.subject.value, body: e.body.value});
  replyId = crypto.randomUUID();
  $("#reply").reset();
  await openThread(contactId);
  flash("Team reply queued.");
});

listen($("#simulate"), async e => {
  await api("/api/demo/reply", {contact_id: contactId, body: e.body.value});
  e.body.value = "";
  await openThread(contactId);
  flash("Customer reply simulated. Refresh the thread to see how it was handled.");
});

$("#suppress").addEventListener("click", event => run(event.currentTarget, async () => {
  if (!confirm("Opt this contact out of this channel?")) return;
  await api("/api/suppress", {contact_id: contactId});
  await refresh();
  await openThread(contactId);
  flash("Contact opted out on this channel.");
}));

listen($("#slot"), async e => {
  await api("/api/slot", {starts: new Date(e.starts.value).toISOString()});
  $("#slot").reset();
  await refresh();
  flash("Appointment time added.");
});

function showDiscovery(result) {
  discovered = result.hits;
  const sites = $("#scan-status");
  sites.hidden = !result.sites.length;
  sites.replaceChildren(...result.sites.map(site =>
    node("li", new URL(site.site).hostname + " · " + site.status)));
  rows("discovered", discovered.map(hit => {
    const page = node("a", "Published source ↗");
    page.href = hit.source;
    page.target = "_blank";
    page.rel = "noopener noreferrer";
    return [hit.email, hit.mail_dns, hit.list_status, page];
  }), 4, "No email addresses found in this scan.");
  $("#download-discovery").hidden = !discovered.length;
}

listen($("#discover"), async e => {
  const button = $("button[type=submit]", $("#discover"));
  button.textContent = "Checking websites…";
  try {
    showDiscovery(await api("/api/discover", {websites: e.websites.value, include_named: e.include_named.checked}));
    flash(`${discovered.length} email addresses found for review.`);
  } finally {
    button.textContent = "Find business emails";
  }
});

function csvCell(value) {
  const text = String(value);
  const safe = /^[=+@\-\t\r\n]/.test(text) ? "'" + text : text;
  return '"' + safe.replaceAll('"', '""') + '"';
}

$("#download-discovery").addEventListener("click", () => {
  const header = ["first_name", "email", "email_opt_in", "consent_source", "consent_at", "website_source", "mail_dns", "list_status"];
  const records = discovered.map(hit => ["", hit.email, "no", "", "", hit.source, hit.mail_dns, hit.list_status]);
  const content = [header, ...records].map(row => row.map(csvCell).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob([content], {type: "text/csv;charset=utf-8"}));
  const download = node("a");
  download.href = url;
  download.download = "email-discovery-review.csv";
  download.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
});

$("#refresh").addEventListener("click", event => run(event.currentTarget, refresh));
$("#sign-out").addEventListener("click", event => run(event.currentTarget, async () => {
  await api("/logout", {});
  location.replace("/login");
}));
$("#nav-toggle").addEventListener("click", event => toggleNavigation(event.currentTarget.getAttribute("aria-expanded") !== "true"));
$("#workspace-nav").addEventListener("click", event => {
  if (event.target.closest("[data-page]")) toggleNavigation(false);
});
$("#workspace-search").addEventListener("click", openPalette);
$("#command-input").addEventListener("input", event => renderCommands(event.target.value));
$("#command-form").addEventListener("submit", event => {
  event.preventDefault();
  $("#command-results .is-active")?.click();
});
$("#command-palette").addEventListener("keydown", event => {
  const items = $$("#command-results button");
  const index = items.findIndex(item => item.classList.contains("is-active"));
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const next = items[index + (event.key === "ArrowDown" ? 1 : -1)] || items[event.key === "ArrowDown" ? 0 : items.length - 1];
    for (const item of items) item.classList.toggle("is-active", item === next);
    next?.scrollIntoView({block: "nearest"});
  }
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && $("#nav-toggle").getAttribute("aria-expanded") === "true") {
    toggleNavigation(false);
    $("#nav-toggle").focus();
  }
  if ((event.key === "/" || (event.key.toLowerCase() === "k" && (event.metaKey || event.ctrlKey))) &&
      !event.altKey && !event.target.closest("input,textarea,select,[contenteditable]") &&
      state && state.mode !== "locked" && !$("#prospect-detail").open) {
    event.preventDefault();
    openPalette();
  }
});
window.addEventListener("hashchange", navigate);
navigate();
void run(null, refresh);

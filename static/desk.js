"use strict";

const $ = (selector, parent = document) => parent.querySelector(selector);
const $$ = (selector, parent = document) => [...parent.querySelectorAll(selector)];
const notice = $("#notice");
const pageNames = ["mission", "territory", "overview", "campaigns", "lists", "leads", "discovery", "inbox", "appointments"];
const commands = [
  ["mission", "Mission", "Revenue goal and prospect globe"],
  ["territory", "Territory", "United States and Canada"],
  ["overview", "Prospects", "Pipeline map and prospect list"],
  ["lists", "Customer lists", "Import and review lists"],
  ["leads", "Lead Finder", "Search for businesses"],
  ["discovery", "Email finder", "Public company emails"],
  ["inbox", "Inbox", "Conversations"],
  ["campaigns", "Campaigns", "Sends and replies"],
  ["appointments", "Appointments", "Open times"],
];
let state;
let discovered = [];
let importPoll;
let activeImports = false;
let contactId = null;
let replyId = crypto.randomUUID();
let composeId = crypto.randomUUID();
let mailboxSettingsOpen = false;
let mailboxPrefilled = false;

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

const dateFormatCache = new Map();
const DATE_PARTS = {
  full: {month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short"},
  hour: {month: "short", day: "numeric", hour: "numeric"},
  day: {month: "short", day: "numeric"},
};
// Every campaign timestamp (feed rows, chart axis, tooltips) goes through this formatter, so they share a timezone.
function campaignDate(stamp, timezone = state.timezone, style = "full") {
  if (!stamp) return "—";
  const key = (timezone || "UTC") + "|" + style;
  let fmt = dateFormatCache.get(key);
  if (!fmt) {
    if (dateFormatCache.size >= 16) dateFormatCache.clear();
    fmt = new Intl.DateTimeFormat("en-US", {timeZone: timezone || "UTC", ...DATE_PARTS[style]});
    dateFormatCache.set(key, fmt);
  }
  return fmt.format(new Date(stamp * 1000));
}

function channelName(value) {
  return value === "sms" ? "Text" : "Email";
}

let activeWorkspacePage;

function navigate() {
  const id = location.hash.replace(/^#/, "").split("/")[0];
  if (id === "planner") {          // the Sequence Builder is gone; old links and bookmarks land in Campaign Studio
    location.replace("#campaigns/assistant");
    return;
  }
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
    if (activeWorkspacePage === "lists") {
      window.clearTimeout(importPoll);
      $("#list-rows")?.replaceChildren();
      $("#imports")?.replaceChildren();
    } else if (activeWorkspacePage === "appointments") {
      $("#slots")?.replaceChildren();
    } else if (activeWorkspacePage === "inbox") {
      const msgEl = $("#messages");
      if (msgEl) {
        for (const frame of msgEl.querySelectorAll("iframe")) frame.src = "about:blank";
        msgEl.replaceChildren();
      }
    }
    activeWorkspacePage = page;
  }
  if (state) renderPageTables(page);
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

let paletteTimer = 0;
let paletteSearchSeq = 0;

function renderCommands(query) {
  const needle = query.trim().toLowerCase();
  const box = $("#command-results");
  box.replaceChildren();
  const quickActions = [
    ["+ New prospect", "Create a prospect directly in CRM", () => $("#prospect-new-open")?.click()],
    ["☎ Power Dial uncalled leads", "Start a rapid calling session", () => window.GDPowerDialer?.startFromCriteria("Uncalled Prospects", {called: "uncalled"})],
    ["✦ AI Campaign Studio", "Build & A/B test a campaign with Claude", () => { location.hash = "campaigns/assistant"; }],
    ["▦ Kanban Pipeline Board", "Drag deals across pipeline stages", () => { location.hash = "overview/board"; }],
    ["⚙ Workspace Settings & Themes", "Switch theme, manage team & mailboxes", () => window.GDSettings?.open("appearance")],
  ];
  for (const [label, hint, action] of quickActions) {
    if (needle && !`${label} ${hint}`.toLowerCase().includes(needle)) continue;
    const button = node("button", undefined, "command-item");
    button.type = "button";
    button.setAttribute("role", "option");
    button.append(node("strong", label), node("small", hint));
    button.addEventListener("click", () => {
      $("#command-palette").close();
      action();
    });
    box.append(button);
  }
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
    clearTimeout(paletteTimer);
    if (needle.length >= 2) {
      const seq = ++paletteSearchSeq;
      paletteTimer = window.setTimeout(async () => {
        try {
          const res = await api("/api/prospects", {q: query.trim(), directory: true, options: false});
          if (seq !== paletteSearchSeq || !$("#command-palette").open) return;
          for (const rec of (res.records || []).slice(0, 5)) {
            const pBtn = node("button", undefined, "command-item");
            pBtn.type = "button";
            pBtn.setAttribute("role", "option");
            const sub = [rec.display_company, rec.methods?.email?.address, rec.city || rec.region_name].filter(Boolean).join(" · ");
            pBtn.append(node("strong", "👤 " + (rec.display_name || "Prospect")), node("small", sub || "Open prospect drawer"));
            pBtn.addEventListener("click", () => {
              $("#command-palette").close();
              location.hash = "overview/list";
              document.dispatchEvent(new CustomEvent("gd:open-prospect", {detail: {id: rec.id}}));
            });
            box.prepend(pBtn);
          }
        } catch {}
      }, 180);
    }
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

function renderPageTables(page = activeWorkspacePage) {
  if (!state || state.mode === "locked") return;
  if (page === "lists") {
    rows("list-rows", state.lists.map(list => [list.name, list.email_total, list.email, list.sms_total, list.sms]), 5, "No lists imported.");
  } else if (page === "appointments") {
    rows("slots", state.slots.map(slot => [
      campaignDate(slot.starts), slot.booked ? "Booked" : "Available", slot.name || slot.address || "—",
      slot.booked ? (slot.contact_id ? control("Open conversation", async () => {
        contactId = slot.contact_id;
        location.hash = "inbox";
        await openThread(contactId);
      }) : "—") : control("Remove", async () => {
        await api("/api/remove-slot", {slot_id: slot.id});
        await refresh();
      }),
    ]), 4, "No appointment times yet.");
  } else if (page === "inbox") {
    renderMailbox();
    renderConversations();
  }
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
      (state.ai_ready || state.claude_ready) ? "AI enabled" : "AI offline"].join(" · ");
  $("#demo-import").hidden = state.mode !== "demo";
  renderPageTables();
  const discSel = $("#discovery-save-list");
  if (discSel) {
    const prev = discSel.value;
    discSel.replaceChildren(new Option("New customer list", "0"), ...state.lists.map(l => new Option(l.name, l.id)));
    discSel.value = [...discSel.options].some(o => o.value === prev) ? prev : "0";
  }
  if (state.pulse) updatePulseBadges(state.pulse);
}

let lastPulseRev = 0;
let pulseTimer = 0;

function updatePulseBadges(pulse) {
  if (!pulse) return;
  if (pulse.rev) lastPulseRev = Math.max(lastPulseRev, pulse.rev);
  const badge = $("#nav-unibox-badge");
  if (badge) {
    const unread = (pulse.unread_replies || 0) + (pulse.interested_count || 0);
    badge.textContent = String(unread > 99 ? "99+" : unread);
    badge.hidden = unread <= 0;
  }
}

function schedulePulse(delayMs = 15000) {
  window.clearTimeout(pulseTimer);
  pulseTimer = 0;
  if (document.hidden) return;
  pulseTimer = window.setTimeout(async () => {
    pulseTimer = 0;
    if (document.hidden) return;
    if (state && state.mode !== "locked") {
      try {
        const pulse = await api("/api/pulse");
        const changed = lastPulseRev > 0 && pulse.rev > lastPulseRev;
        updatePulseBadges(pulse);
        if (changed) {
          await refresh();
          if (contactId && !$('[data-view="inbox"]').hidden && typeof openThread === "function") {
            await openThread(contactId);
          }
        }
      } catch {}
    }
    schedulePulse();
  }, delayMs);
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    window.clearTimeout(pulseTimer);
    pulseTimer = 0;
  } else {
    schedulePulse(1500);
  }
});

function renderMailbox() {
  const mb = state.mailbox;
  if (!mb) return;
  const summary = $("#mailbox-summary");
  const card = $("#mailbox-setup-card");
  const badge = $("#mailbox-status-badge");
  const form = $("#mailbox-config-form");
  const syncBtn = $("#inbox-sync-btn");
  const disconnectBtn = $("#mailbox-disconnect-btn");
  const closeBtn = $("#mailbox-close-btn");
  const composeHint = $("#compose-from-hint");
  if (!summary || !card || !form) return;

  if (state.mode === "demo") {
    summary.textContent = "Demo mode · Simulated inbox and replies.";
    badge.textContent = "Demo mode";
    card.hidden = !mailboxSettingsOpen;
    syncBtn.hidden = true;
    disconnectBtn.hidden = true;
    closeBtn.hidden = !mailboxSettingsOpen;
  } else if (mb.configured) {
    const syncText = mb.last_sync ? " · Synced " + campaignDate(mb.last_sync) : " · Syncing automatically";
    summary.textContent = `${mb.email} · ${mb.provider} connected${syncText}` + (mb.last_error ? ` · ${mb.last_error}` : "");
    badge.textContent = "Connected";
    badge.dataset.state = "ok";
    card.hidden = !mailboxSettingsOpen;
    syncBtn.hidden = false;
    disconnectBtn.hidden = false;
    closeBtn.hidden = false;
    if (composeHint) composeHint.textContent = `Sending from ${mb.from_name ? mb.from_name + " <" + mb.email + ">" : mb.email}`;
  } else {
    summary.textContent = mb.email
      ? `${mb.email} is pre-filled — enter your password below to connect your inbox and send emails.`
      : "Connect your PrivateEmail address below to read your inbox and send emails from this site.";
    badge.textContent = "Password needed";
    badge.dataset.state = "warn";
    card.hidden = false;
    syncBtn.hidden = true;
    disconnectBtn.hidden = true;
    closeBtn.hidden = true;
    if (composeHint) composeHint.textContent = "Connect your PrivateEmail password first to send emails.";
  }

  if (!mailboxPrefilled) {
    const f = form.elements;
    if (mb.email) f.email.value = mb.email;
    if (mb.from_name) f.from_name.value = mb.from_name;
    if (mb.smtp_host) f.smtp_host.value = mb.smtp_host;
    if (mb.smtp_port) f.smtp_port.value = mb.smtp_port;
    if (mb.imap_host) f.imap_host.value = mb.imap_host;
    if (mb.imap_port) f.imap_port.value = mb.imap_port;
    if (mb.daily_cap) f.daily_cap.value = mb.daily_cap;
    mailboxPrefilled = true;
  }
}

function renderConversations() {
  const parent = $("#conversations");
  parent.replaceChildren();
  if (!state.inbox.length) {
    const msg = state.mailbox && state.mailbox.configured
      ? "No emails synced yet. Click Sync inbox or New email to send one."
      : "No conversations yet.";
    parent.append(node("p", msg, "pill"));
    return;
  }
  for (const thread of state.inbox) {
    const button = control(thread.name || thread.address, () => openThread(thread.id));
    button.className = "conversation";
    button.setAttribute("aria-pressed", String(thread.id === contactId));
    const subjectLine = thread.subject ? thread.subject + " — " : "";
    const preview = (thread.body || "").replace(/\s+/g, " ").trim().slice(0, 90);
    const summary = thread.status === "review" && !thread.subject ? "Needs team review · " + preview : subjectLine + preview;
    button.append(node("small", channelName(thread.channel) + " · " + summary));
    parent.append(button);
  }
}

function messageText(body) {
  const wrap = node("div", undefined, "message-plain");
  const raw = String(body || "").replace(/\r\n/g, "\n");
  // Separate trailing quoted reply block (On ... wrote: / > lines) so it doesn't clutter the message.
  const lines = raw.split("\n");
  let quoteStart = -1;
  for (let i = 1; i < lines.length; i++) {
    const trimmed = lines[i].trim();
    if (/^On .+wrote:\s*$/i.test(trimmed) || /^-{3,}\s*Original Message/i.test(trimmed) || (trimmed.startsWith(">") && i > 0 && lines[i - 1].trim() === "")) {
      quoteStart = i;
      break;
    }
  }
  const mainText = (quoteStart >= 0 ? lines.slice(0, quoteStart).join("\n") : raw).trim();
  const quotedText = quoteStart >= 0 ? lines.slice(quoteStart).join("\n").trim() : "";

  const appendLinkified = (target, text) => {
    const parts = text.split(/(https?:\/\/[^\s<>"']+)/);
    for (const [index, part] of parts.entries()) {
      if (index % 2) {
        try {
          const link = new URL(part);
          if (link.protocol === "https:" || link.protocol === "http:") {
            const anchor = node("a", part);
            anchor.href = part;
            anchor.target = "_blank";
            anchor.rel = "noopener noreferrer";
            target.append(anchor);
            continue;
          }
        } catch {
          // Leave malformed links as plain text.
        }
      }
      target.append(document.createTextNode(part));
    }
  };

  if (mainText) {
    const p = node("p", undefined, "message-plain-body");
    appendLinkified(p, mainText);
    wrap.append(p);
  }
  if (quotedText) {
    const details = node("details", undefined, "quoted-reply");
    details.append(node("summary", "Show quoted message"));
    const q = node("pre", quotedText, "quoted-reply-body");
    details.append(q);
    wrap.append(details);
  }
  return wrap;
}

function buildEmailFrame(messageId) {
  const shell = node("div", undefined, "email-html-shell");
  const frame = document.createElement("iframe");
  frame.className = "email-html-frame";
  frame.loading = "lazy";
  frame.setAttribute("sandbox", "allow-same-origin allow-popups allow-popups-to-escape-sandbox");
  frame.setAttribute("referrerpolicy", "no-referrer");
  frame.setAttribute("title", "Email content");
  frame.src = "/api/message/" + messageId + "/html";
  const resize = () => {
    try {
      const doc = frame.contentDocument;
      if (!doc || !doc.body) return;
      frame.style.height = "1px";
      const h = Math.max(doc.documentElement.scrollHeight, doc.body.scrollHeight, 80);
      frame.style.height = Math.min(h + 12, 2400) + "px";
    } catch {
      frame.style.height = "420px";
    }
  };
  frame.addEventListener("load", () => {
    try {
      const doc = frame.contentDocument;
      if (doc) {
        const bannerFallback = state?.signature?.banner_url || "/api/signature/banner";
        for (const img of doc.images) {
          const maybeSwapBanner = () => {
            if (/gd\s+enhance/i.test(img.alt || "") && img.getAttribute("src") !== bannerFallback) {
              img.src = bannerFallback;
            }
          };
          if (img.complete) {
            if (img.naturalWidth === 0) maybeSwapBanner();
          } else {
            img.addEventListener("load", resize, {once: true});
            img.addEventListener("error", () => { maybeSwapBanner(); resize(); }, {once: true});
          }
        }
        for (const a of doc.querySelectorAll("a")) {
          a.setAttribute("target", "_blank");
          a.setAttribute("rel", "noopener noreferrer");
        }
      }
    } catch {
      // Ignore cross-origin restrictions.
    }
    resize();
    window.setTimeout(() => { if (frame.isConnected) resize(); }, 200);
    window.setTimeout(() => { if (frame.isConnected) resize(); }, 600);
  });
  shell.append(frame);
  return shell;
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
    (contact.suppressed ? " · Opted out" : contact.opted_in ? " · Opted in" : " · Direct email")));
  head.replaceChildren(group, control("Refresh", async () => { await refresh(); await openThread(id); }));
  const kinds = {inbound: "Customer", initial: "Initial outreach", followup: "Follow-up", auto_reply: "Automatic reply", manual: "You"};
  const msgEl = $("#messages");
  for (const frame of msgEl.querySelectorAll("iframe")) frame.src = "about:blank";
  msgEl.replaceChildren(...messages.map(entry => {
    const hasHtml = contact.channel === "email" && Boolean(entry.body_html);
    const box = node("div", undefined, "message " + (entry.kind === "inbound" ? "inbound" : "outbound") + (hasHtml ? " has-email-html" : ""));
    const suffix = entry.kind === "inbound" ? "" : " · " + (entry.delivery || entry.status);
    box.append(node("div", kinds[entry.kind] + suffix + " · " + campaignDate(entry.created), "pill"));
    if (entry.subject) box.append(node("strong", entry.subject, "message-subject"));
    if (hasHtml) {
      box.append(buildEmailFrame(entry.id));
    } else {
      box.append(messageText(entry.body));
    }
    if (entry.detail || entry.delivery_detail) box.append(node("div", entry.delivery_detail || entry.detail, "pill"));
    if (contact.channel === "email" && entry.status === "accepted" && state.mode === "demo" && !entry.opened) {
      box.append(control("Simulate open", async () => {
        await api("/api/demo/open", {message_id: entry.id});
        await refresh();
        await openThread(id);
      }));
    }
    if (contact.channel === "email" && entry.status === "accepted" && state.mode === "demo") {
      box.append(control("Simulate click", async () => {
        await api("/api/demo/open", {message_id: entry.id, click: true});
        await refresh();
        await openThread(id);
      }));
    }
    return box;
  }));
  const canReply = !contact.suppressed && (contact.channel === "email" || !!contact.opted_in);
  $("#reply").hidden = !canReply;
  $("#reply-subject").hidden = contact.channel !== "email";
  $("#reply").elements.body.maxLength = contact.channel === "sms" ? 1000 : 12000;
  if (changed && contact.channel === "email") {
    const lastSubject = [...messages].reverse().find(m => m.subject)?.subject || "";
    $("#reply").elements.subject.value = lastSubject
      ? (/^re:/i.test(lastSubject) ? lastSubject : "Re: " + lastSubject)
      : "";
  }
  $("#simulate").hidden = state.mode !== "demo";
}

async function refresh() {
  const first = !state;
  try {
    state = await api("/api/state");
    render();
    if (first || state.mode === "locked") navigate();
    document.dispatchEvent(new CustomEvent("gd:refresh", {detail: {initial: first}}));
  } finally {
    document.documentElement.classList.remove("booting");
  }
}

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
  flash("Reply queued and sending now.");
  window.setTimeout(() => { if (contactId) void openThread(contactId); }, 2000);
});

listen($("#mailbox-config-form"), async e => {
  const btn = $("#mailbox-save-btn");
  const prev = btn.textContent;
  btn.textContent = "Connecting & syncing…";
  try {
    const res = await api("/api/inbox/config", {
      email: e.email.value,
      password: e.password.value,
      from_name: e.from_name.value,
      smtp_host: e.smtp_host.value,
      smtp_port: Number(e.smtp_port.value || 465),
      imap_host: e.imap_host.value,
      imap_port: Number(e.imap_port.value || 993),
      daily_cap: Number(e.daily_cap.value || 100),
    });
    e.password.value = "";
    mailboxSettingsOpen = false;
    mailboxPrefilled = false;
    await refresh();
    const synced = res.sync && res.sync.synced ? ` Pulled ${res.sync.synced} email(s).` : "";
    flash((res.test && res.test.detail ? res.test.detail : "Email connected.") + synced);
  } finally {
    btn.textContent = prev;
  }
});

listen($("#compose-email-form"), async e => {
  const res = await api("/api/inbox/compose", {
    to: e.to.value,
    name: e.name.value,
    company: e.company ? e.company.value : "",
    subject: e.subject.value,
    body: e.body.value,
    request_id: composeId,
  });
  composeId = crypto.randomUUID();
  $("#compose-email-form").reset();
  if (e.name) delete e.name.dataset.autofilled;
  if (e.company) delete e.company.dataset.autofilled;
  const hint = $("#compose-recipient-hint");
  if (hint) { hint.textContent = ""; hint.hidden = true; }
  $("#compose-email-panel").hidden = true;
  await refresh();
  if (res && res.contact_id) await openThread(res.contact_id);
  flash("Email queued and sending from your PrivateEmail address.");
  window.setTimeout(() => { if (res && res.contact_id) void openThread(res.contact_id); }, 2000);
});

(() => {
  const form = $("#compose-email-form");
  if (!form) return;
  const toInput = form.elements.to;
  const nameInput = form.elements.name;
  const companyInput = form.elements.company;
  const hint = $("#compose-recipient-hint");
  let lookupTimer = 0;
  let lookupSeq = 0;
  let lastComposeTarget = form.elements.body;

  for (const fieldEl of [form.elements.subject, form.elements.body]) {
    fieldEl?.addEventListener("focus", () => { lastComposeTarget = fieldEl; });
  }
  nameInput?.addEventListener("input", () => { delete nameInput.dataset.autofilled; });
  companyInput?.addEventListener("input", () => { delete companyInput.dataset.autofilled; });

  async function lookupComposeRecipient() {
    const email = (toInput?.value || "").trim();
    if (!email || !email.includes("@")) {
      if (hint) { hint.textContent = ""; hint.hidden = true; }
      return;
    }
    const seq = ++lookupSeq;
    try {
      const info = await api("/api/inbox/lookup", {email});
      if (seq !== lookupSeq) return;
      if (info.found) {
        if (nameInput && (!nameInput.value.trim() || nameInput.dataset.autofilled === "1")) {
          nameInput.value = info.name || "";
          nameInput.dataset.autofilled = "1";
        }
        if (companyInput && (!companyInput.value.trim() || companyInput.dataset.autofilled === "1")) {
          companyInput.value = info.company || "";
          companyInput.dataset.autofilled = "1";
        }
        const parts = [info.name || info.first_name, info.company].filter(Boolean);
        if (hint) {
          hint.textContent = info.suppressed
            ? "⚠ This contact has opted out and cannot be emailed."
            : parts.length
              ? `✓ Detected in CRM: ${parts.join(" · ")} — {first_name} & {company} will autofill automatically.`
              : "✓ Contact found in CRM — add a name or company above to personalize {first_name} & {company}.";
          hint.hidden = false;
        }
      } else {
        if (nameInput && nameInput.dataset.autofilled === "1") {
          nameInput.value = "";
          delete nameInput.dataset.autofilled;
        }
        if (companyInput && companyInput.dataset.autofilled === "1") {
          companyInput.value = "";
          delete companyInput.dataset.autofilled;
        }
        if (hint) {
          hint.textContent = info.inferred_first_name
            ? `New contact — detected first name “${info.inferred_first_name}”. Edit Name or Company above anytime.`
            : "";
          hint.hidden = !info.inferred_first_name;
        }
      }
    } catch {
      // Non-fatal lookup
    }
  }

  toInput?.addEventListener("input", () => {
    clearTimeout(lookupTimer);
    lookupTimer = window.setTimeout(lookupComposeRecipient, 260);
  });
  toInput?.addEventListener("blur", () => {
    clearTimeout(lookupTimer);
    void lookupComposeRecipient();
  });

  function insertAtCursor(el, token) {
    if (!el) return;
    const start = el.selectionStart ?? el.value.length;
    const end = el.selectionEnd ?? el.value.length;
    el.value = el.value.slice(0, start) + token + el.value.slice(end);
    el.focus();
    el.setSelectionRange(start + token.length, start + token.length);
  }

  for (const btn of $$("[data-compose-token]")) {
    btn.addEventListener("click", () => {
      insertAtCursor(lastComposeTarget || form.elements.body, btn.dataset.composeToken);
    });
  }
  const replyForm = $("#reply");
  let lastReplyTarget = replyForm?.elements?.body;
  for (const fieldEl of [replyForm?.elements?.subject, replyForm?.elements?.body]) {
    fieldEl?.addEventListener("focus", () => { lastReplyTarget = fieldEl; });
  }
  for (const btn of $$("[data-reply-token]")) {
    btn.addEventListener("click", () => {
      insertAtCursor(lastReplyTarget || replyForm?.elements?.body, btn.dataset.replyToken);
    });
  }
})();

$("#inbox-compose-toggle")?.addEventListener("click", () => {
  const panel = $("#compose-email-panel");
  panel.hidden = !panel.hidden;
  if (!panel.hidden) {
    $("#compose-email-form").elements.to.focus();
  }
});

$("#compose-cancel-btn")?.addEventListener("click", () => {
  $("#compose-email-panel").hidden = true;
});

$("#inbox-settings-toggle")?.addEventListener("click", () => {
  mailboxSettingsOpen = !mailboxSettingsOpen;
  renderMailbox();
});

$("#mailbox-close-btn")?.addEventListener("click", () => {
  mailboxSettingsOpen = false;
  renderMailbox();
});

$("#inbox-sync-btn")?.addEventListener("click", event => run(event.currentTarget, async () => {
  const btn = $("#inbox-sync-btn");
  const prev = btn.textContent;
  btn.textContent = "Syncing…";
  try {
    const res = await api("/api/inbox/sync", {});
    await refresh();
    if (contactId) await openThread(contactId);
    if (res.error) {
      flash(res.error, true);
    } else if (res.synced) {
      flash(`Synced ${res.synced} new email(s) from PrivateEmail.`);
    } else if (res.updated_html) {
      flash(`Upgraded ${res.updated_html} email(s) to full HTML formatting.`);
    } else {
      flash("Inbox is up to date.");
    }
  } finally {
    btn.textContent = prev;
  }
}));

$("#mailbox-disconnect-btn")?.addEventListener("click", event => run(event.currentTarget, async () => {
  if (!confirm("Disconnect this PrivateEmail account from the website?")) return;
  await api("/api/inbox/disconnect", {});
  mailboxSettingsOpen = true;
  mailboxPrefilled = false;
  await refresh();
  flash("Mailbox disconnected.");
}));

// ---- Editable Signature, Banner & Campaign Footer Dialog ----
let pendingBannerDataUrl = "";
let pendingResetBanner = false;

function renderSignaturePreview() {
  const form = $("#signature-form");
  const box = $("#signature-live-preview");
  if (!form || !box) return;
  const f = form.elements;
  const sig = state?.signature || {};
  const bannerSrc = pendingResetBanner
    ? "/gd-enhance-banner.jpg"
    : (pendingBannerDataUrl || sig.banner_url || "/api/signature/banner");

  box.replaceChildren();
  const sampleP = node("p", "Hi Alex, looking forward to connecting next week.", "sig-preview-sample");
  box.append(sampleP);

  const textLines = [f.title.value.trim(), f.phone.value.trim(), f.extra_line.value.trim()].filter(Boolean);
  if (f.name.value.trim() || textLines.length) {
    const sigP = node("p", undefined, "sig-preview-lines");
    if (f.name.value.trim()) {
      sigP.append(node("strong", f.name.value.trim()));
      if (textLines.length) sigP.append(document.createElement("br"));
    }
    textLines.forEach((line, idx) => {
      if (idx) sigP.append(document.createElement("br"));
      sigP.append(document.createTextNode(line));
    });
    box.append(sigP);
  }

  if (f.include_banner.checked) {
    const imgWrap = node("p", undefined, "sig-preview-banner-wrap");
    const img = document.createElement("img");
    img.src = bannerSrc;
    img.alt = f.banner_alt.value.trim() || "GD Enhance banner";
    img.className = "sig-preview-banner";
    imgWrap.append(img);
    box.append(imgWrap);
  }

  const footer = node("div", undefined, "sig-preview-footer");
  const addr = f.mailing_address.value.trim() || "[GD Enhance mailing address]";
  const p1 = node("p");
  p1.append(document.createTextNode("Promotional email from GD Enhance"), document.createElement("br"), document.createTextNode(addr));
  const p2 = node("p");
  p2.append(
    node("strong", "Link or reply"),
    document.createElement("br"),
    document.createTextNode("To stop receiving marketing emails from GD Enhance, "),
    node("span", "unsubscribe here", "sig-preview-unsub"),
    document.createTextNode(" or reply to this email."),
  );
  footer.append(p1, p2);
  box.append(footer);
}

async function openSignatureDialog() {
  const dialog = $("#signature-dialog");
  const form = $("#signature-form");
  if (!dialog || !form) return;
  let sig = state?.signature;
  if (!sig) {
    sig = await api("/api/signature");
    if (state) state.signature = sig;
  }
  pendingBannerDataUrl = "";
  pendingResetBanner = false;
  const f = form.elements;
  f.name.value = sig.name || "";
  f.title.value = sig.title || "";
  f.phone.value = sig.phone || "";
  f.extra_line.value = sig.extra_line || "";
  f.mailing_address.value = sig.mailing_address || "";
  f.banner_alt.value = sig.banner_alt || "";
  f.include_banner.checked = sig.include_banner !== false;
  f.include_in_inbox.checked = sig.include_in_inbox !== false;
  f.include_in_campaigns.checked = sig.include_in_campaigns !== false;
  const fileInput = $("#signature-banner-file");
  if (fileInput) fileInput.value = "";
  renderSignaturePreview();
  if (!dialog.open) dialog.showModal();
}

$("#inbox-signature-open")?.addEventListener("click", () => void openSignatureDialog());
$("#assistant-signature-open")?.addEventListener("click", () => void openSignatureDialog());
for (const btn of $$("[data-open-signature]")) {
  btn.addEventListener("click", () => void openSignatureDialog());
}

$("#signature-form")?.addEventListener("input", () => renderSignaturePreview());
$("#signature-form")?.addEventListener("change", () => renderSignaturePreview());

$("#signature-banner-file")?.addEventListener("change", event => {
  const file = event.target.files?.[0];
  if (!file) return;
  if (file.size > 4 * 1024 * 1024) {
    flash("Choose a banner image smaller than 4 MB.", true);
    event.target.value = "";
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    pendingBannerDataUrl = String(reader.result || "");
    pendingResetBanner = false;
    renderSignaturePreview();
  };
  reader.readAsDataURL(file);
});

$("#signature-reset-banner-btn")?.addEventListener("click", () => {
  pendingBannerDataUrl = "";
  pendingResetBanner = true;
  const fileInput = $("#signature-banner-file");
  if (fileInput) fileInput.value = "";
  renderSignaturePreview();
});

listen($("#signature-form"), async e => {
  const payload = {
    name: e.name.value,
    title: e.title.value,
    phone: e.phone.value,
    extra_line: e.extra_line.value,
    mailing_address: e.mailing_address.value,
    banner_alt: e.banner_alt.value,
    include_banner: e.include_banner.checked,
    include_in_inbox: e.include_in_inbox.checked,
    include_in_campaigns: e.include_in_campaigns.checked,
  };
  if (pendingResetBanner) payload.reset_banner = true;
  if (pendingBannerDataUrl) payload.banner_data_url = pendingBannerDataUrl;
  const res = await api("/api/signature", payload);
  pendingBannerDataUrl = "";
  pendingResetBanner = false;
  if (state && res.signature) state.signature = res.signature;
  document.dispatchEvent(new CustomEvent("gd:signature-updated", {detail: res.signature}));
  const dialog = $("#signature-dialog");
  if (dialog?.open) dialog.close();
  flash("Email signature & banner saved.");
});

$("#signature-dialog")?.addEventListener("close", () => {
  pendingBannerDataUrl = "";
  pendingResetBanner = false;
  $("#signature-live-preview")?.replaceChildren();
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

if ($("#recurring-slot-form")) {
  listen($("#recurring-slot-form"), async e => {
    const res = await api("/api/appointments/generate", {
      days: [0, 1, 2, 3, 4],
      start_hour: Number(e.start_hour.value || 9),
      end_hour: Number(e.end_hour.value || 17),
      duration_min: Number(e.duration_min.value || 30),
      buffer_min: Number(e.buffer_min.value || 15),
      days_ahead: Number(e.days_ahead.value || 14),
      external_url: e.external_url.value,
    });
    await refresh();
    flash(`Generated ${res.created} new open appointment slot(s).`);
  });
}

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
  const saveForm = $("#discovery-save-form");
  if (saveForm) saveForm.hidden = !discovered.length;
}

if ($("#discovery-save-form")) {
  listen($("#discovery-save-form"), async e => {
    if (!discovered.length) return;
    const res = await api("/api/discover/save", {
      list_id: Number(e.list_id.value || 0),
      list_name: e.list_name.value,
      emails: discovered.map(h => ({email: h.email, source: h.source})),
    });
    e.list_name.value = "";
    await refresh();
    flash(`Saved ${res.saved} discovered email(s) directly to your CRM list.`);
  });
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
schedulePulse();

// ---- Email tracking settings (Settings -> Email Tracking) ----
(() => {
  const form = $("#settings-tracking-form");
  if (!form) return;
  const note = $("#settings-tracking-domain-note");

  async function load() {
    const t = await api("/api/tracking/settings");
    const e = form.elements;
    e.track_opens.checked = t.track_opens;
    e.track_clicks.checked = t.track_clicks;
    e.track_personal_emails.checked = t.track_personal_emails;
    e.tracking_base_url.value = t.tracking_base_url === t.public_url.replace(/\/+$/, "") ? "" : t.tracking_base_url;
    e.tracking_retention_days.value = t.tracking_retention_days;
    note.textContent = "";
  }

  for (const tab of $$('[data-settings-tab="tracking"]')) {
    tab.addEventListener("click", () => void load().catch(error => flash(error.message, true)));
  }
  listen(form, async e => {
    await api("/api/tracking/settings", {
      track_opens: e.track_opens.checked,
      track_clicks: e.track_clicks.checked,
      track_personal_emails: e.track_personal_emails.checked,
      tracking_base_url: e.tracking_base_url.value.trim(),
      tracking_retention_days: Number(e.tracking_retention_days.value || 395),
    });
    await load();
    flash("Tracking settings saved.");
  });
  $("#settings-tracking-check")?.addEventListener("click", event => void run(event.currentTarget, async () => {
    const domain = form.elements.tracking_base_url.value.trim();
    if (!domain) {
      note.textContent = "Using the app URL, so no CNAME is needed.";
      return;
    }
    const result = await api("/api/tracking/check-domain", {domain});
    note.textContent = (result.ok ? "OK: " : "Problem: ") + result.detail;
  }));
})();

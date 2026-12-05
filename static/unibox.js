"use strict";

(() => {
  const STATUS_META = [
    {key: "all", label: "All"},
    {key: "lead", label: "Lead"},
    {key: "interested", label: "Interested"},
    {key: "meeting_booked", label: "Meeting booked"},
    {key: "meeting_completed", label: "Meeting completed"},
    {key: "won", label: "Won"},
    {key: "out_of_office", label: "Out of office"},
    {key: "wrong_person", label: "Wrong person"},
    {key: "not_interested", label: "Not interested"},
  ];
  const STATUS_BY_KEY = Object.fromEntries(STATUS_META.map(s => [s.key, s]));
  const OUTCOME_LABELS = {
    connected: "Connected", booked: "Meeting booked", voicemail: "Voicemail", no_answer: "No answer",
    callback: "Callback", not_interested: "Not interested", wrong_number: "Wrong number",
    ringing: "Ringing", "in-progress": "In progress", completed: "Completed",
  };

  let activeChannel = "email"; // email | sms | all
  let callSearch = "";
  let activeStatus = "all";
  let activeCampaign = "";
  let searchQuery = "";
  let dialerOpen = false;
  let dialerContactId = 0;
  let dialerProspectId = 0;
  let dialerPrefill = "";   // digits of the number the keypad was opened with for a known person
  let activeCallProspectId = 0;
  let activeCallId = 0;
  let activeCallOutcome = "";
  let activeCallStarted = 0;
  let callTimerHandle = null;
  let voicePrefilled = false;
  let voiceSettingsOpen = false;
  let softphoneOpen = false;
  let forwardId = crypto.randomUUID();
  let currentContact = null;

  // ---- Helpers ----
  const shortTimeFmt = new Intl.DateTimeFormat(undefined, {hour: "numeric", minute: "2-digit"});
  const shortDayFmt = new Intl.DateTimeFormat(undefined, {month: "short", day: "numeric"});
  function shortDate(ts) {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    const now = new Date();
    if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) {
      return shortTimeFmt.format(d);
    }
    return shortDayFmt.format(d);
  }

  function formatDuration(sec) {
    const s = Math.max(0, Number(sec) || 0);
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  }

  function initialsFor(name, address) {
    const src = (name || address || "?").trim();
    const parts = src.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
    return src.slice(0, 2).toUpperCase();
  }

  function channelMatches(thread) {
    if (activeChannel === "all") return true;
    return thread.channel === activeChannel;
  }

  function filteredThreads() {
    const list = (state && state.inbox) || [];
    const q = searchQuery.trim().toLowerCase();
    return list.filter(t => {
      if (!channelMatches(t)) return false;
      const st = t.lead_status || "lead";
      if (activeStatus !== "all" && st !== activeStatus) return false;
      if (activeCampaign && String(t.campaign_id || "") !== activeCampaign) return false;
      if (q) {
        const hay = `${t.name || ""} ${t.address || ""} ${t.subject || ""} ${t.body || ""} ${t.lead_status_reason || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  // ---- 2. Render Status Rail, Tabs & Counts ----
  function renderStatusRail() {
    if (!state) return;
    const allInbox = state.inbox || [];
    const emailCount = allInbox.filter(x => x.channel === "email").length;
    const smsCount = allInbox.filter(x => x.channel === "sms").length;
    $("#unibox-count-email").textContent = String(emailCount);
    $("#unibox-count-sms").textContent = String(smsCount);
    $("#unibox-count-all").textContent = String(allInbox.length);

    const channelPool = allInbox.filter(t => activeChannel === "all" ? true : t.channel === activeChannel);
    const counts = {all: channelPool.length};
    for (const t of channelPool) {
      const k = t.lead_status || "lead";
      counts[k] = (counts[k] || 0) + 1;
    }

    const listEl = $("#unibox-status-list");
    if (listEl) {
      listEl.replaceChildren(...STATUS_META.map(meta => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "unibox-status-item" + (activeStatus === meta.key ? " is-active" : "");
        btn.setAttribute("role", "option");
        btn.setAttribute("aria-selected", String(activeStatus === meta.key));
        const left = node("span", undefined, "unibox-status-left");
        left.append(node("span", "", "st-badge st-" + meta.key), document.createTextNode(meta.label));
        const cnt = node("span", String(counts[meta.key] || 0), "unibox-status-cnt");
        btn.append(left, cnt);
        btn.addEventListener("click", () => {
          activeStatus = meta.key;
          renderStatusRail();
          renderUniboxList();
        });
        return btn;
      }));
    }

    // Campaign filter dropdown
    const campSel = $("#unibox-campaign-filter");
    if (campSel) {
      const prev = campSel.value;
      campSel.replaceChildren(new Option("All campaigns", ""));
      for (const c of state.campaigns || []) {
        campSel.append(new Option(c.name, String(c.id)));
      }
      campSel.value = [...campSel.options].some(o => o.value === prev) ? prev : "";
    }

    // AI & Phone mini cards
    const aiState = $("#unibox-ai-state");
    if (aiState) {
      aiState.textContent = state.claude_ready
        ? "Claude AI active"
        : state.ai_ready ? "OpenAI active" : "Smart rules active";
    }
    renderVoiceStatus();
  }

  function renderVoiceStatus() {
    const voice = state?.voice;
    if (!voice) return;
    const dot = $("#unibox-phone-dot");
    const lbl = $("#unibox-phone-mini-label");
    const copy = $("#unibox-phone-mini-copy");
    const badge = $("#voice-status-badge");
    const modeBadge = $("#dialer-mode-badge");
    const discBtn = $("#voice-disconnect-btn");
    const syncBtn = $("#cloudtalk-sync-btn");
    const settingsPanel = $("#voice-settings-panel");
    const settingsClose = $("#voice-settings-close");
    const readyBanner = $("#voice-ready-banner");
    const readyTitle = $("#voice-ready-title");
    const readySub = $("#voice-ready-sub");
    const softphonePanel = $("#cloudtalk-widget-panel");
    const form = $("#voice-config-form");

    const isConnected = Boolean(voice.cloudtalk_ready || voice.ready_to_dial);

    if (voice.cloudtalk_ready) {
      dot?.classList.add("is-ready");
      if (lbl) lbl.textContent = "CloudTalk · " + (voice.cloudtalk_agent_name || "Connected");
      if (copy) copy.textContent = "1-click keypad calling & call sync active.";
      if (badge) { badge.textContent = "Connected"; badge.dataset.state = "ok"; }
      if (modeBadge) modeBadge.textContent = "CloudTalk · " + (voice.cloudtalk_agent_name || "Ready");
      if (readyTitle) readyTitle.textContent = "CloudTalk connected · " + (voice.cloudtalk_agent_name || "Ready");
      if (readySub) readySub.textContent = "All setup options are tucked inside Phone settings. Click Call anytime to pop up the keypad.";
      if (discBtn) discBtn.hidden = false;
      if (syncBtn) syncBtn.hidden = false;
    } else if (voice.ready_to_dial) {
      dot?.classList.add("is-ready");
      if (lbl) lbl.textContent = voice.from_number;
      if (copy) copy.textContent = `Twilio Voice active · Rings ${voice.agent_phone}`;
      if (badge) { badge.textContent = "Twilio · " + voice.from_number; badge.dataset.state = "ok"; }
      if (modeBadge) modeBadge.textContent = `Twilio · ${voice.from_number}`;
      if (readyTitle) readyTitle.textContent = `Twilio connected · ${voice.from_number}`;
      if (readySub) readySub.textContent = `Calls ring ${voice.agent_phone} and display ${voice.from_number}.`;
      if (discBtn) discBtn.hidden = false;
      if (syncBtn) syncBtn.hidden = true;
    } else {
      dot?.classList.remove("is-ready");
      if (lbl) lbl.textContent = "Phone settings";
      if (copy) copy.textContent = "Connect CloudTalk API keys in Calls to enable 1-click keypad calling.";
      if (badge) { badge.textContent = "Not connected"; badge.dataset.state = "warn"; }
      if (modeBadge) modeBadge.textContent = "Quick Keypad";
      if (discBtn) discBtn.hidden = !voice.cloudtalk_connected && !voice.twilio_connected;
      if (syncBtn) syncBtn.hidden = !voice.cloudtalk_connected;
    }

    // Once connected, hide setup clutter into Phone settings automatically.
    if (settingsPanel) settingsPanel.hidden = isConnected && !voiceSettingsOpen;
    if (settingsClose) settingsClose.hidden = !isConnected;
    if (readyBanner) readyBanner.hidden = !isConnected || voiceSettingsOpen;
    if (softphonePanel) softphonePanel.hidden = !softphoneOpen;
    const phoneFrame = $("#cloudtalk-phone-frame");
    if (phoneFrame) {
      const targetSrc = phoneFrame.dataset.src || "";
      if (softphoneOpen) {
        if (targetSrc && phoneFrame.getAttribute("src") !== targetSrc) phoneFrame.src = targetSrc;
      } else if (!activeCallStarted && phoneFrame.getAttribute("src") !== "about:blank") {
        phoneFrame.src = "about:blank";
      }
    }

    if (form && !voicePrefilled) {
      if (voice.agent_phone) form.elements.agent_phone.value = voice.agent_phone;
      if (voice.from_number) form.elements.from_number.value = voice.from_number;
      form.elements.record_calls.checked = !!voice.record_calls;
      voicePrefilled = true;
    }
  }

  // ---- 3. Render Thread List & Calls List ----
  function renderUniboxList() {
    const convEl = $("#conversations");
    const titleEl = $("#unibox-list-title");
    if (!convEl) return;
    if (titleEl) titleEl.textContent = activeStatus === "all" ? "Inbox" : (STATUS_BY_KEY[activeStatus]?.label || "Inbox");

    const items = filteredThreads();
    convEl.replaceChildren();
    if (!items.length) {
      const emptyMsg = searchQuery || activeStatus !== "all"
        ? "No conversations match this filter."
        : (state?.mailbox?.configured
            ? "No emails synced yet. Click Sync or + New email."
            : "No conversations yet.");
      convEl.append(node("p", emptyMsg, "pill"));
      return;
    }

    for (const thread of items) {
      const st = thread.lead_status || "lead";
      const meta = STATUS_BY_KEY[st] || STATUS_BY_KEY.lead;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "unibox-thread-card";
      btn.setAttribute("aria-pressed", String(thread.id === contactId && !dialerOpen));
      btn.addEventListener("click", () => {
        dialerOpen = false;
        syncDetailView();
        void run(null, () => openUniboxThread(thread.id));
      });

      const iconBadge = node("span", "", "st-badge st-" + st);
      iconBadge.title = meta.label;
      const body = node("div", undefined, "unibox-card-body");
      const topRow = node("div", undefined, "unibox-card-row");
      topRow.append(
        node("span", thread.name || thread.address, "unibox-card-name"),
        node("span", shortDate(thread.created || thread.updated), "unibox-card-date"),
      );
      body.append(topRow);
      if (thread.subject) body.append(node("div", thread.subject, "unibox-card-subject"));
      const snippet = (thread.body || "").replace(/\s+/g, " ").trim().slice(0, 96);
      body.append(node("div", snippet || "(No text)", "unibox-card-snippet"));

      if (thread.lead_status_reason || thread.phone) {
        const tags = node("div", undefined, "unibox-card-tags");
        if (thread.lead_status_reason) {
          const prefix = thread.lead_status_source === "ai" ? "" : "";
          tags.append(node("span", prefix + thread.lead_status_reason, "unibox-ai-chip"));
        }
        if (thread.phone) {
          tags.append(node("span", "Has phone", "unibox-card-date"));
        }
        body.append(tags);
      }

      btn.append(iconBadge, body);
      convEl.append(btn);
    }
  }

  function renderCallsList() {
    const callsEl = $("#unibox-calls-list");
    if (!callsEl) return;
    const q = callSearch.trim().toLowerCase();
    const calls = ((state && state.calls) || []).filter(c => {
      if (!q) return true;
      return `${c.contact_name || ""} ${c.to_number || ""} ${c.from_number || ""} ${c.notes || ""} ${c.outcome || ""}`.toLowerCase().includes(q);
    });
    callsEl.replaceChildren();
    if (!calls.length) {
      callsEl.append(node("p", q ? "No calls match this search." : "No calls logged yet. Open the keypad to place your first call.", "empty-note"));
      return;
    }
    for (const c of calls) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "call-row";
      btn.title = "Dial this number again";
      const iconEl = node("span", c.direction === "inbound" ? "In" : "Out", "call-dir call-dir-" + (c.direction === "inbound" ? "in" : "out"));
      const body = node("div", undefined, "unibox-card-body");
      const top = node("div", undefined, "unibox-card-row");
      const target = c.direction === "inbound" ? c.from_number : c.to_number;
      top.append(
        node("span", c.contact_name || target, "unibox-card-name"),
        node("span", shortDate(c.created), "unibox-card-date"),
      );
      body.append(top);
      const metaLine = `${c.contact_name ? target + " · " : ""}${OUTCOME_LABELS[c.outcome] || OUTCOME_LABELS[c.status] || c.outcome || c.status || "Logged"}` +
        (c.duration_sec ? ` · ${formatDuration(c.duration_sec)}` : "");
      body.append(node("div", metaLine, "unibox-card-subject"));
      if (c.notes) body.append(node("div", c.notes, "unibox-card-snippet"));
      btn.append(iconEl, body);
      btn.addEventListener("click", () => {
        openDialerFor(target, c.contact_name || "", c.contact_id || 0);
      });
      callsEl.append(btn);
    }
  }

  // Email engagement timeline for the open contact (opens / clicks, humans only).
  async function renderEngagement(id) {
    const box = $("#unibox-engagement");
    if (!box) return;
    let recent = [];
    try {
      recent = (await api("/api/contacts/" + id + "/engagement")).recent || [];
    } catch {
      recent = [];
    }
    if (contactId !== id) return;
    const list = $("#unibox-engagement-list");
    box.hidden = !recent.length;
    if (!recent.length) {
      list.replaceChildren();
      return;
    }
    const opens = recent.filter(e => e.kind === "open").length;
    const clicks = recent.length - opens;
    $("#unibox-engagement-summary").textContent = `Email activity · ${opens} open${opens === 1 ? "" : "s"} · ${clicks} click${clicks === 1 ? "" : "s"}`;
    list.replaceChildren(...recent.slice(0, 30).map(event => {
      const item = node("li", undefined, "unibox-engagement-item");
      item.append(node("strong", event.kind === "click" ? "Clicked" : "Opened"));
      if (event.kind === "click" && event.url) {
        const link = node("span", event.url.length > 60 ? event.url.slice(0, 57) + "…" : event.url, "hint");
        link.title = event.url;
        item.append(link);
      }
      const where = [event.campaign, event.step ? "step " + (event.step + 1) : ""].filter(Boolean).join(" · ");
      if (where) item.append(node("span", where, "hint"));
      item.append(node("time", campaignDate(event.at), "hint"));
      return item;
    }));
  }

  function renderContextBar(prospect, contact) {
    const bar = $("#unibox-context-bar");
    if (!bar) return;
    if (!prospect) {
      bar.hidden = true;
      bar.replaceChildren();
      return;
    }
    bar.hidden = false;
    const meta = node("div", undefined, "unibox-context-meta");
    if (prospect.display_company) meta.append(node("strong", prospect.display_company));
    if (prospect.title) meta.append(node("span", prospect.title));
    if (prospect.niche) meta.append(node("span", prospect.niche));
    const place = [prospect.city, prospect.region_name].filter(Boolean).join(", ");
    if (place) meta.append(node("span", place));
    if (prospect.stage) meta.append(node("span", "Stage: " + prospect.stage, "pill"));
    if (prospect.deal_value_cents > 0) {
      meta.append(node("span", "$" + Math.round(prospect.deal_value_cents / 100).toLocaleString("en-US"), "kanban-deal-pill"));
    }
    const actions = node("div", undefined, "today-item-actions");
    if (prospect.linkedin && /^https?:\/\//i.test(prospect.linkedin)) {
      const li = node("a", "LinkedIn ↗", "kanban-mini-btn");
      li.href = prospect.linkedin;
      li.target = "_blank";
      li.rel = "noopener noreferrer";
      actions.append(li);
    }
    const taskBtn = node("button", "+ Task (2d)", "kanban-mini-btn");
    taskBtn.type = "button";
    taskBtn.addEventListener("click", () => run(taskBtn, async () => {
      await window.GDTasks?.quickSchedule({
        title: `Follow up with ${contact.name || prospect.display_name || contact.address}`,
        kind: "email",
        prospectId: prospect.id,
        contactId: contact.id,
        dueDays: 2,
      });
    }));
    const openBtn = node("button", "Open record →", "kanban-mini-btn");
    openBtn.type = "button";
    openBtn.addEventListener("click", () => {
      document.dispatchEvent(new CustomEvent("gd:open-prospect", {detail: {id: prospect.id}}));
    });
    actions.append(taskBtn, openBtn);
    bar.replaceChildren(meta, actions);
  }

  // ---- 4. Open Conversation Thread (Rich HTML + AI Status + Inline Calls) ----
  async function openUniboxThread(id) {
    const changed = contactId !== id;
    contactId = id;
    const {contact, messages, calls = [], prospect = null} = await api("/api/thread/" + id);
    if (contactId !== id) return;
    currentContact = contact;
    renderContextBar(prospect, contact);
    void renderEngagement(id);
    if (changed) {
      $("#reply").reset();
      $("#simulate").reset();
      $("#reply").hidden = true;
      $("#unibox-forward-form").hidden = true;
      $("#unibox-phone-edit-form").hidden = true;
      replyId = crypto.randomUUID();
      forwardId = crypto.randomUUID();
    }
    renderUniboxList();

    // Thread header (Instantly-style: avatar, name, email/phone, Call, Status dropdown, AI classify)
    const head = $("#thread-head");
    const left = node("div", undefined, "unibox-contact-id");
    left.append(node("span", initialsFor(contact.name, contact.address), "unibox-avatar"));
    const meta = node("div", undefined, "unibox-contact-meta");
    meta.append(node("h2", contact.name || contact.address));
    const subParts = [contact.address];
    if (contact.phone) subParts.push(contact.phone);
    if (contact.suppressed) subParts.push("Opted out");
    meta.append(node("p", subParts.join(" · ")));
    left.append(meta);

    const controls = node("div", undefined, "unibox-head-controls");

    // Lead Status Dropdown
    const stSelect = document.createElement("select");
    stSelect.className = "unibox-status-select";
    const curStatus = contact.lead_status || "lead";
    stSelect.dataset.status = curStatus;
    stSelect.setAttribute("aria-label", "Lead status");
    for (const m of STATUS_META) {
      if (m.key === "all") continue;
      stSelect.append(new Option(m.label, m.key));
    }
    stSelect.value = curStatus;
    stSelect.addEventListener("change", () => run(stSelect, async () => {
      const next = stSelect.value;
      stSelect.dataset.status = next;
      const res = await api("/api/inbox/status", {contact_id: contact.id, status: next});
      await refresh();
      await openUniboxThread(contact.id);
      const calNote = res?.booked_slot?.starts ? ` · Added to Appointments (${campaignDate(res.booked_slot.starts)})` : "";
      flash(`Status updated to ${STATUS_BY_KEY[next]?.label || next}${calNote}.`);
    }));

    // AI Re-classify single thread button
    const aiBtn = document.createElement("button");
    aiBtn.type = "button";
    aiBtn.className = "unibox-ai-btn";
    aiBtn.textContent = "AI classify";
    aiBtn.title = "Have Claude AI read this reply and set status";
    aiBtn.addEventListener("click", () => run(aiBtn, async () => {
      aiBtn.textContent = "Reading…";
      try {
        const res = await api("/api/inbox/classify", {contact_id: contact.id});
        await refresh();
        await openUniboxThread(contact.id);
        const calNote = res?.booked_slot?.starts ? ` · Added to Appointments (${campaignDate(res.booked_slot.starts)})` : "";
        flash(`AI tagged as ${STATUS_BY_KEY[res.lead_status]?.label || res.lead_status}: ${res.lead_status_reason}${calNote}`);
      } finally {
        aiBtn.textContent = "AI classify";
      }
    }));

    // Quick Call button in header
    const callBtn = document.createElement("button");
    callBtn.type = "button";
    callBtn.className = "secondary unibox-btn-sm unibox-call-pill";
    callBtn.textContent = contact.phone ? "Call" : "+ Phone";
    callBtn.addEventListener("click", () => {
      if (contact.phone) {
        openDialerFor(contact.phone, contact.name || contact.address, contact.id);
      } else {
        const f = $("#unibox-phone-edit-form");
        f.hidden = false;
        f.elements.phone.focus();
      }
    });

    controls.append(callBtn, stSelect, aiBtn);
    head.replaceChildren(left, controls);

    // Build chronological timeline of messages + calls
    const timeline = [
      ...messages.map(m => ({type: "msg", ts: m.created || 0, data: m})),
      ...calls.map(c => ({type: "call", ts: c.created || 0, data: c})),
    ].sort((a, b) => a.ts - b.ts);

    const msgContainer = $("#messages");
    const elements = [];
    if (contact.lead_status_reason) {
      const bar = node("div", undefined, "unibox-ai-reason-bar");
      const src = contact.lead_status_source === "ai" ? "Claude AI" : "Status note";
      bar.append(node("strong", src + ":"), document.createTextNode(" " + contact.lead_status_reason));
      elements.push(bar);
    }

    const kinds = {inbound: contact.name || contact.address, initial: "Initial outreach", followup: "Follow-up", auto_reply: "Auto reply", manual: "You"};
    for (const item of timeline) {
      if (item.type === "call") {
        const c = item.data;
        const card = node("div", undefined, "call-log-card");
        const top = node("div", undefined, "call-log-top");
        top.append(
          node("strong", `${c.direction === "inbound" ? "Inbound" : "Outbound"} call · ${c.outcome || c.status}` +
            (c.duration_sec ? ` (${formatDuration(c.duration_sec)})` : "")),
          node("span", campaignDate(c.created), "unibox-card-date"),
        );
        card.append(top);
        if (c.notes) card.append(node("p", c.notes, "call-log-notes"));
        elements.push(card);
        continue;
      }
      const entry = item.data;
      const hasHtml = contact.channel === "email" && Boolean(entry.body_html);
      const box = node("div", undefined, "message " + (entry.kind === "inbound" ? "inbound" : "outbound") + (hasHtml ? " has-email-html" : ""));
      const suffix = entry.kind === "inbound" ? "" : " · " + (entry.delivery || entry.status);
      box.append(node("div", (kinds[entry.kind] || entry.kind) + suffix + " · " + campaignDate(entry.created), "pill"));
      if (entry.subject) box.append(node("strong", entry.subject, "message-subject"));
      if (hasHtml) {
        box.append(buildEmailFrame(entry.id));
      } else {
        box.append(messageText(entry.body));
      }
      if (entry.detail || entry.delivery_detail) box.append(node("div", entry.delivery_detail || entry.detail, "pill"));
      elements.push(box);
    }
    for (const frame of msgContainer.querySelectorAll("iframe")) frame.src = "about:blank";
    msgContainer.replaceChildren(...elements);

    // Bottom action bar + prefilled reply subject
    const canReply = !contact.suppressed && (contact.channel === "email" || !!contact.opted_in);
    $("#unibox-action-bar").hidden = false;
    $("#unibox-reply-btn").hidden = !canReply;
    $("#unibox-forward-btn").hidden = contact.channel !== "email";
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

  // Override desk.js's global hooks so refresh() and openThread() use Unibox cleanly
  window.renderConversations = () => {
    renderStatusRail();
    renderUniboxList();
  };
  window.openThread = openUniboxThread;

  // ---- 5. Channel Tabs & Dialer View Switching ----
  function syncDetailView() {
    const view = $("#unibox-thread-view");
    if (view) view.hidden = false;
  }

  function setChannel(tab) {
    activeChannel = tab;
    dialerOpen = false;
    for (const btn of $$("[data-unibox-tab]")) {
      const active = btn.dataset.uniboxTab === tab;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    }
    syncDetailView();
    renderStatusRail();
    renderUniboxList();
    const compose = $("#inbox-compose-toggle");
    if (compose) compose.textContent = tab === "sms" ? "+ New text" : "+ New email";
    const emailPanel = $("#compose-email-panel");
    const smsPanel = $("#compose-sms-panel");
    if (tab === "sms" && emailPanel) emailPanel.hidden = true;
    if (tab !== "sms" && smsPanel) smsPanel.hidden = true;
  }
  window.GDUnibox = {setChannel, channel: () => activeChannel};

  const phoneDigits = value => String(value || "").replace(/\D/g, "").replace(/^1(?=\d{10}$)/, "");

  function openDialerFor(phone = "", name = "", cid = 0, prospectId = 0) {
    if (activeCallId) {
      // A call is in progress: just bring the keypad back instead of re-targeting it.
      const widget = $("#call-modal");
      if (widget) { widget.hidden = false; widget.classList.remove("is-minimized"); }
      return;
    }
    dialerContactId = cid || 0;
    dialerProspectId = prospectId || 0;
    dialerPrefill = (cid || prospectId) && phone ? phoneDigits(phone) : "";
    const widget = $("#call-modal");
    const numInput = $("#dialer-number");
    const nameInput = $("#dialer-name");
    const chip = $("#rim-contact-chip");
    const shell = $("#rim-keypad-shell");
    if (numInput && phone) numInput.value = phone;
    else if (numInput && !activeCallId && phone === "") numInput.value = "";
    if (nameInput) nameInput.value = name || "";
    if (chip) {
      chip.hidden = !name;
      chip.textContent = name ? `Calling ${name}` : "";
    }
    if (!activeCallId) {
      $("#dialer-form").hidden = false;
      $("#active-call-form").hidden = true;
      shell?.classList.remove("is-calling");
    }
    renderVoiceStatus();
    if (widget) {
      widget.hidden = false;
      widget.classList.remove("is-minimized");
      const minBtn = $("#rim-minimize-modal");
      if (minBtn) minBtn.textContent = "−";
    }
    if (numInput && !phone) numInput.focus();
  }

  function closeCallModal() {
    const widget = $("#call-modal");
    if (widget) widget.hidden = true;
  }

  $("#rim-close-modal")?.addEventListener("click", closeCallModal);

  $("#rim-minimize-modal")?.addEventListener("click", () => {
    const widget = $("#call-modal");
    if (!widget) return;
    const min = widget.classList.toggle("is-minimized");
    const minBtn = $("#rim-minimize-modal");
    if (minBtn) {
      minBtn.textContent = min ? "+" : "−";
      minBtn.title = min ? "Expand keypad" : "Minimize";
    }
  });

  // Smooth Drag-to-Move anywhere on screen (stays open across all CRM tabs!)
  (() => {
    const widget = $("#call-modal");
    const handle = $("#rim-drag-handle");
    if (!widget || !handle) return;
    let dragging = false;
    let startX = 0, startY = 0, origLeft = 0, origTop = 0;

    handle.addEventListener("pointerdown", e => {
      if (e.target.closest("button")) return;
      dragging = true;
      const rect = widget.getBoundingClientRect();
      origLeft = rect.left;
      origTop = rect.top;
      startX = e.clientX;
      startY = e.clientY;
      widget.style.left = origLeft + "px";
      widget.style.top = origTop + "px";
      widget.style.right = "auto";
      widget.style.bottom = "auto";
      widget.classList.add("is-dragging");
      try { handle.setPointerCapture(e.pointerId); } catch {}
    });

    handle.addEventListener("pointermove", e => {
      if (!dragging) return;
      const maxX = Math.max(12, window.innerWidth - widget.offsetWidth - 12);
      const maxY = Math.max(12, window.innerHeight - widget.offsetHeight - 12);
      const nextX = Math.min(maxX, Math.max(12, origLeft + (e.clientX - startX)));
      const nextY = Math.min(maxY, Math.max(12, origTop + (e.clientY - startY)));
      widget.style.left = nextX + "px";
      widget.style.top = nextY + "px";
    });

    const endDrag = e => {
      if (!dragging) return;
      dragging = false;
      widget.classList.remove("is-dragging");
      try { handle.releasePointerCapture(e.pointerId); } catch {}
    };
    handle.addEventListener("pointerup", endDrag);
    handle.addEventListener("pointercancel", endDrag);

    window.addEventListener("resize", () => {
      if (widget.hidden || widget.style.left === "") return;
      const rect = widget.getBoundingClientRect();
      const maxX = Math.max(12, window.innerWidth - widget.offsetWidth - 12);
      const maxY = Math.max(12, window.innerHeight - widget.offsetHeight - 12);
      widget.style.left = Math.min(maxX, Math.max(12, rect.left)) + "px";
      widget.style.top = Math.min(maxY, Math.max(12, rect.top)) + "px";
    });
  })();

  // Cursor hue stays static on :root (defined in CSS) to avoid 60fps full-DOM style recalcs on mousemove.

  $("#rim-open-settings")?.addEventListener("click", () => {
    voiceSettingsOpen = true;
    if (location.hash !== "#calls") location.hash = "calls";
    renderVoiceStatus();
  });

  $("#calls-open-keypad-btn")?.addEventListener("click", () => openDialerFor("", "", 0));
  $("#voice-ready-dial-btn")?.addEventListener("click", () => openDialerFor("", "", 0));
  $("#call-fab")?.addEventListener("click", () => {
    const widget = $("#call-modal");
    if (widget && !widget.hidden && !widget.classList.contains("is-minimized")) {
      closeCallModal();
    } else {
      openDialerFor("", "", 0);
    }
  });

  $("#voice-settings-toggle")?.addEventListener("click", () => {
    voiceSettingsOpen = !voiceSettingsOpen;
    renderVoiceStatus();
  });
  $("#voice-settings-close")?.addEventListener("click", () => {
    voiceSettingsOpen = false;
    renderVoiceStatus();
  });
  $("#cloudtalk-softphone-toggle")?.addEventListener("click", () => {
    softphoneOpen = !softphoneOpen;
    renderVoiceStatus();
  });
  $("#cloudtalk-softphone-close")?.addEventListener("click", () => {
    softphoneOpen = false;
    renderVoiceStatus();
  });

  // Listen for live CloudTalk Embedded Softphone events
  window.addEventListener("message", event => {
    if (!String(event.origin || "").includes("cloudtalk.io")) return;
    const payload = event.data && typeof event.data === "object" ? event.data : {};
    const ev = String(payload.event || payload.type || "").toLowerCase();
    if (ev === "dialing" || ev === "ringing" || ev === "answered") {
      if (!activeCallStarted) startCallTimer();
      $("#rim-keypad-shell")?.classList.add("is-calling");
    } else if (ev === "hangup" || ev === "ended") {
      stopCallTimer();
      if (state?.voice?.cloudtalk_connected) {
        window.setTimeout(() => void api("/api/voice/cloudtalk/sync", {}).then(() => refresh()).catch(() => {}), 2500);
      }
    }
  });

  listen($("#cloudtalk-config-form"), async e => {
    const btn = $("#cloudtalk-save-btn");
    const prev = btn.textContent;
    btn.textContent = "Connecting CloudTalk…";
    try {
      const res = await api("/api/voice/cloudtalk/config", {
        ct_key_id: e.ct_key_id.value,
        ct_key_secret: e.ct_key_secret.value,
        ct_agent_id: e.ct_agent_id.value,
      });
      e.ct_key_secret.value = "";
      const agents = res.agents || [];
      const wrap = $("#cloudtalk-agent-wrap");
      const sel = $("#cloudtalk-agent-select");
      if (agents.length > 1 && wrap && sel) {
        sel.replaceChildren(...agents.map(a => new Option(`${a.name}${a.phone_number ? " (" + a.phone_number + ")" : ""}`, a.id)));
        sel.value = res.status.cloudtalk_agent_id || agents[0].id;
        wrap.hidden = false;
      }
      // Auto-tuck setup form into Phone settings once connected.
      voiceSettingsOpen = false;
      await refresh();
      const synced = res.sync && res.sync.synced ? ` Synced ${res.sync.synced} recent call(s).` : "";
      flash(`CloudTalk connected (${res.status.cloudtalk_agent_name || "Ready"})!` + synced);
    } finally {
      btn.textContent = prev;
    }
  });

  $("#cloudtalk-sync-btn")?.addEventListener("click", event => run(event.currentTarget, async () => {
    const btn = $("#cloudtalk-sync-btn");
    const prev = btn.textContent;
    btn.textContent = "Syncing…";
    try {
      const res = await api("/api/voice/cloudtalk/sync", {});
      await refresh();
      if (res.error) flash(res.error, true);
      else flash(res.synced ? `Synced ${res.synced} call(s) from CloudTalk.` : "CloudTalk call log is up to date.");
    } finally {
      btn.textContent = prev;
    }
  }));

  for (const btn of $$("[data-unibox-tab]")) {
    btn.addEventListener("click", () => setChannel(btn.dataset.uniboxTab));
  }

  $("#unibox-search")?.addEventListener("input", e => {
    searchQuery = e.target.value || "";
    renderUniboxList();
  });

  $("#unibox-campaign-filter")?.addEventListener("change", e => {
    activeCampaign = e.target.value || "";
    renderUniboxList();
  });

  $("#calls-search")?.addEventListener("input", e => {
    callSearch = e.target.value || "";
    renderCallsList();
  });
  $("#calls-power-uncalled")?.addEventListener("click", () => {
    window.GDPowerDialer?.startFromCriteria("Prospects not called yet", {called: "uncalled"});
  });

  // ---- 6. Reply, Forward, Contact Phone & AI Classify-All ----
  $("#unibox-reply-btn")?.addEventListener("click", () => {
    const form = $("#reply");
    form.hidden = !form.hidden;
    if (!form.hidden) form.elements.body.focus();
  });
  $("#unibox-reply-cancel")?.addEventListener("click", () => { $("#reply").hidden = true; });

  $("#unibox-forward-btn")?.addEventListener("click", () => {
    const form = $("#unibox-forward-form");
    form.hidden = !form.hidden;
    if (!form.hidden) form.elements.to.focus();
  });
  $("#unibox-forward-cancel")?.addEventListener("click", () => { $("#unibox-forward-form").hidden = true; });

  listen($("#unibox-forward-form"), async e => {
    if (!contactId) return;
    await api("/api/inbox/forward", {
      contact_id: contactId,
      to: e.to.value,
      note: e.note.value,
      request_id: forwardId,
    });
    forwardId = crypto.randomUUID();
    $("#unibox-forward-form").reset();
    $("#unibox-forward-form").hidden = true;
    await refresh();
    flash("Forwarded email queued and sending.");
  });

  $("#unibox-call-contact-btn")?.addEventListener("click", () => {
    if (!currentContact) return;
    if (currentContact.phone) {
      openDialerFor(currentContact.phone, currentContact.name || currentContact.address, currentContact.id);
    } else {
      const f = $("#unibox-phone-edit-form");
      f.hidden = false;
      f.elements.phone.focus();
    }
  });
  $("#unibox-phone-edit-cancel")?.addEventListener("click", () => { $("#unibox-phone-edit-form").hidden = true; });

  listen($("#unibox-phone-edit-form"), async e => {
    if (!contactId) return;
    const res = await api("/api/inbox/contact-phone", {contact_id: contactId, phone: e.phone.value});
    $("#unibox-phone-edit-form").reset();
    $("#unibox-phone-edit-form").hidden = true;
    if (currentContact) currentContact.phone = res.phone;
    await refresh();
    openDialerFor(res.phone, currentContact?.name || currentContact?.address || "", contactId);
  });

  $("#unibox-ai-classify-all")?.addEventListener("click", event => run(event.currentTarget, async () => {
    const btn = $("#unibox-ai-classify-all");
    const prev = btn.textContent;
    btn.textContent = "Tagging…";
    try {
      const res = await api("/api/inbox/classify-all", {force: false});
      await refresh();
      if (contactId) await openUniboxThread(contactId);
      flash(res.classified ? `Claude AI classified ${res.classified} conversation(s).` : "All conversations are already classified.");
    } finally {
      btn.textContent = prev;
    }
  }));

  // ---- 7. Dialer Keypad, Call Start, Timer & Call Logger ----
  $("#dialer-keypad")?.addEventListener("click", e => {
    const btn = e.target.closest("button[data-digit]");
    if (!btn) return;
    const input = $("#dialer-number");
    input.value = (input.value || "") + btn.dataset.digit;
    input.focus();
  });
  $("#dialer-backspace")?.addEventListener("click", () => {
    const input = $("#dialer-number");
    input.value = (input.value || "").slice(0, -1);
  });
  $("#dialer-clear")?.addEventListener("click", () => {
    $("#dialer-number").value = "";
    $("#dialer-name").value = "";
    const chip = $("#rim-contact-chip");
    if (chip) { chip.hidden = true; chip.textContent = ""; }
    dialerContactId = 0;
    dialerProspectId = 0;
    dialerPrefill = "";
  });

  function stopCallTimer() {
    if (callTimerHandle) {
      window.clearInterval(callTimerHandle);
      callTimerHandle = null;
    }
  }

  function startCallTimer() {
    stopCallTimer();
    activeCallStarted = Date.now();
    const el = $("#active-call-timer");
    if (el) el.textContent = "00:00";
    callTimerHandle = window.setInterval(() => {
      const sec = Math.floor((Date.now() - activeCallStarted) / 1000);
      if (el) el.textContent = formatDuration(sec);
    }, 1000);
  }

  $("#call-outcome-pills")?.addEventListener("click", e => {
    const btn = e.target.closest("button[data-outcome]");
    if (!btn) return;
    activeCallOutcome = btn.dataset.outcome;
    for (const b of $$("#call-outcome-pills button")) {
      b.classList.toggle("is-selected", b === btn);
    }
  });

  listen($("#dialer-form"), async e => {
    // If the number was changed after opening the keypad for a person, it is a different number:
    // don't log it against that person.
    const samePerson = dialerPrefill && phoneDigits(e.to_number.value) === dialerPrefill;
    const res = await api("/api/calls/start", {
      to_number: e.to_number.value,
      contact_name: samePerson ? e.contact_name.value : "",
      contact_id: samePerson ? dialerContactId || 0 : 0,
      prospect_id: samePerson ? dialerProspectId || 0 : 0,
    });
    activeCallProspectId = samePerson ? dialerProspectId || 0 : 0;
    if (!samePerson) dialerContactId = res.call.contact_id || 0;
    activeCallId = res.call.id;
    activeCallOutcome = "";
    for (const b of $$("#call-outcome-pills button")) b.classList.remove("is-selected");
    const box = $("#active-call-form");
    box.reset();
    $("#dialer-form").hidden = true;
    box.hidden = false;
    $("#rim-keypad-shell")?.classList.add("is-calling");
    $("#active-call-target").textContent = res.call.contact_name || res.call.to_number;
    $("#active-call-detail").textContent = res.detail || "";
    startCallTimer();
    if (res.tel_uri) {
      window.location.href = res.tel_uri;
    }
    await refresh();
    flash(res.detail || "Call started.");
  });

  listen($("#active-call-form"), async e => {
    if (!activeCallId) return;
    stopCallTimer();
    const elapsed = activeCallStarted ? Math.floor((Date.now() - activeCallStarted) / 1000) : 0;
    const followDays = Number(e.followup_days?.value || 0);
    await api("/api/calls/update", {
      call_id: activeCallId,
      outcome: activeCallOutcome || "connected",
      duration_sec: elapsed,
      notes: e.notes.value,
      prospect_id: activeCallProspectId || 0,
    });
    if (followDays > 0 && window.GDTasks) {
      await window.GDTasks.quickSchedule({
        title: `Callback: ${$("#active-call-target")?.textContent || "Contact"}`,
        kind: "call",
        contactId: dialerContactId || 0,
        dueDays: followDays,
        note: e.notes.value,
      });
    }
    $("#active-call-form").hidden = true;
    $("#dialer-form").hidden = false;
    $("#rim-keypad-shell")?.classList.remove("is-calling");
    activeCallId = 0;
    closeCallModal();
    await refresh();
    if (contactId && !$('[data-view="inbox"]').hidden) await openUniboxThread(contactId);
    flash("Call outcome and notes saved to CRM.");
  });

  $("#active-call-dismiss")?.addEventListener("click", () => {
    stopCallTimer();
    $("#active-call-form").hidden = true;
    $("#dialer-form").hidden = false;
    $("#rim-keypad-shell")?.classList.remove("is-calling");
    activeCallId = 0;
    closeCallModal();
  });

  // ---- 8. Twilio Voice Config, Owned Numbers & Buy Number ----
  function renderOwnedNumbers(numbers) {
    const box = $("#voice-owned-list");
    if (!box) return;
    box.hidden = false;
    if (!numbers.length) {
      box.replaceChildren(node("p", "No existing numbers found on this Twilio account — search below to buy one.", "hint"));
      return;
    }
    box.replaceChildren(...numbers.map(n => {
      const row = node("div", undefined, "voice-number-item");
      const info = node("div");
      info.append(node("strong", n.friendly_name || n.phone_number), node("small", n.phone_number));
      const useBtn = node("button", "Use this number", "secondary unibox-btn-xs");
      useBtn.type = "button";
      useBtn.addEventListener("click", () => run(useBtn, async () => {
        const form = $("#voice-config-form");
        form.elements.from_number.value = n.phone_number;
        await api("/api/voice/config", {
          account_sid: form.elements.account_sid.value,
          auth_token: form.elements.auth_token.value,
          agent_phone: form.elements.agent_phone.value,
          from_number: n.phone_number,
          record_calls: form.elements.record_calls.checked,
        });
        await refresh();
        flash(`Activated ${n.phone_number} for Unibox calling.`);
      }));
      row.append(info, useBtn);
      return row;
    }));
  }

  listen($("#voice-config-form"), async e => {
    const res = await api("/api/voice/config", {
      account_sid: e.account_sid.value,
      auth_token: e.auth_token.value,
      agent_phone: e.agent_phone.value,
      from_number: e.from_number.value,
      record_calls: e.record_calls.checked,
    });
    e.auth_token.value = "";
    voicePrefilled = false;
    await refresh();
    if (res.owned_numbers && res.owned_numbers.length) {
      renderOwnedNumbers(res.owned_numbers);
    }
    flash(res.status.ready_to_dial
      ? `Twilio Voice connected (${res.status.from_number}). Ready to call!`
      : "Twilio connected! Now pick an existing number or search an area code to buy one.");
  });

  $("#voice-disconnect-btn")?.addEventListener("click", event => run(event.currentTarget, async () => {
    if (!confirm("Disconnect Twilio Voice from Unibox?")) return;
    await api("/api/voice/disconnect", {});
    voicePrefilled = false;
    await refresh();
    flash("Twilio Voice disconnected.");
  }));

  $("#voice-load-owned-btn")?.addEventListener("click", event => run(event.currentTarget, async () => {
    const res = await api("/api/voice/numbers");
    renderOwnedNumbers(res.numbers || []);
  }));

  listen($("#voice-search-form"), async e => {
    const res = await api("/api/voice/numbers/search", {area_code: e.area_code.value});
    const list = $("#voice-search-results");
    const nums = res.numbers || [];
    if (!nums.length) {
      list.replaceChildren(node("p", "No local numbers available for that area code. Try another area code or leave blank.", "hint"));
      return;
    }
    list.replaceChildren(...nums.map(n => {
      const row = node("div", undefined, "voice-number-item");
      const info = node("div");
      const loc = [n.locality, n.region].filter(Boolean).join(", ");
      info.append(node("strong", n.friendly_name || n.phone_number), node("small", loc ? `${n.phone_number} · ${loc}` : n.phone_number));
      const buyBtn = node("button", "Buy & Activate", "primary unibox-btn-xs");
      buyBtn.type = "button";
      buyBtn.addEventListener("click", () => run(buyBtn, async () => {
        if (!confirm(`Purchase ${n.phone_number} on your Twilio account (~$1.15/mo) and activate it for Unibox calling?`)) return;
        const bought = await api("/api/voice/numbers/buy", {phone_number: n.phone_number});
        voicePrefilled = false;
        list.replaceChildren();
        await refresh();
        flash(`Purchased & activated ${bought.purchased}! You can call from Unibox right now.`);
      }));
      row.append(info, buyBtn);
      return row;
    }));
  });

  // ---- 9. Cross-view Dialer Event, Claude AI Reply Copilot & Keyboard Shortcuts ----
  document.addEventListener("gd:open-dialer", ev => {
    const d = ev.detail || {};
    openDialerFor(d.phone || "", d.name || "", d.contactId || 0, d.prospectId || 0);
  });

  $("#unibox-copilot-bar")?.addEventListener("click", ev => {
    const btn = ev.target.closest("button[data-ai-intent]");
    if (!btn || !contactId) return;
    const intent = btn.dataset.aiIntent;
    const prev = btn.textContent;
    btn.textContent = "Drafting…";
    void run(btn, async () => {
      try {
        const res = await api("/api/inbox/draft-reply", {contact_id: contactId, intent});
        const form = $("#reply");
        form.hidden = false;
        if (res.subject && form.elements.subject) form.elements.subject.value = res.subject;
        if (res.body && form.elements.body) {
          form.elements.body.value = res.body;
          form.elements.body.focus();
        }
        flash(`AI reply drafted (${res.source || "copilot"}) — review and send.`);
      } finally {
        btn.textContent = prev;
      }
    });
  });

  // Cmd/Ctrl+Enter sends reply inside Unibox reply textarea
  $("#reply")?.elements.body?.addEventListener("keydown", ev => {
    if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter") {
      ev.preventDefault();
      $("#reply").requestSubmit();
    }
  });

  // Superhuman-style Unibox shortcuts (J/K navigate, R reply, C call, 1-5 status)
  const SHORTCUT_STATUSES = {
    "1": "interested",
    "2": "meeting_booked",
    "3": "meeting_completed",
    "4": "out_of_office",
    "5": "not_interested",
  };
  document.addEventListener("keydown", ev => {
    const inboxView = $('[data-view="inbox"]');
    if (!inboxView || inboxView.hidden || !state || state.mode === "locked") return;
    if (ev.target.closest("input,textarea,select,[contenteditable]") || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    if ($("#prospect-detail")?.open || $("#command-palette")?.open) return;

    const key = ev.key.toLowerCase();
    if (key === "j" || key === "k") {
      const threads = filteredThreads();
      if (!threads.length) return;
      ev.preventDefault();
      const idx = threads.findIndex(t => t.id === contactId);
      const nextIdx = key === "j" ? Math.min(threads.length - 1, idx + 1) : Math.max(0, idx <= 0 ? 0 : idx - 1);
      if (threads[nextIdx]) void openUniboxThread(threads[nextIdx].id);
    } else if (key === "r" && contactId) {
      ev.preventDefault();
      const form = $("#reply");
      form.hidden = false;
      form.elements.body.focus();
    } else if (key === "c" && currentContact) {
      ev.preventDefault();
      $("#unibox-call-contact-btn")?.click();
    } else if (SHORTCUT_STATUSES[key] && contactId) {
      ev.preventDefault();
      const st = SHORTCUT_STATUSES[key];
      void run(null, async () => {
        await api("/api/inbox/status", {contact_id: contactId, status: st});
        await refresh();
        await openUniboxThread(contactId);
        flash(`Tagged as ${STATUS_BY_KEY[st]?.label || st}.`);
      });
    }
  });

  function releaseUniboxDom() {
    const msgEl = $("#messages");
    if (msgEl) {
      for (const frame of msgEl.querySelectorAll("iframe")) frame.src = "about:blank";
      msgEl.replaceChildren();
    }
    $("#conversations")?.replaceChildren();
  }

  function releaseCallsDom() {
    $("#unibox-calls-list")?.replaceChildren();
    if (!softphoneOpen && !activeCallStarted) {
      const phoneFrame = $("#cloudtalk-phone-frame");
      if (phoneFrame && phoneFrame.getAttribute("src") !== "about:blank") {
        phoneFrame.src = "about:blank";
      }
    }
  }

  function renderCallsPage() {
    renderVoiceStatus();
    renderCallsList();
  }

  document.addEventListener("gd:navigate", ev => {
    const ready = state && state.mode !== "locked";
    if (ev.detail === "inbox") {
      if (ready) {
        renderStatusRail();
        renderUniboxList();
      }
    } else {
      releaseUniboxDom();
    }
    if (ev.detail === "calls") {
      if (ready) renderCallsPage();
    } else {
      releaseCallsDom();
    }
  });

  document.addEventListener("gd:refresh", () => {
    const inboxView = $('[data-view="inbox"]');
    if (inboxView && !inboxView.hidden) {
      renderStatusRail();
      renderUniboxList();
    } else if (!$('[data-view="calls"]')?.hidden) {
      renderCallsPage();
    } else {
      renderVoiceStatus();
    }
  });
})();

// Hide the floating call button while the keypad is open (they share the bottom-right corner).
(() => {
  const keypad = document.getElementById("call-modal");
  if (!keypad) return;
  const sync = () => document.body.classList.toggle("call-open", !keypad.hidden);
  new MutationObserver(sync).observe(keypad, {attributes: true, attributeFilter: ["hidden"]});
  sync();
})();

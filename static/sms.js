"use strict";

// Texting: the Prospects "Phone numbers" tab, one-to-one texts in the Unibox, and the SMS campaign builder.
(() => {
  const fmt = n => Number(n || 0).toLocaleString();
  const STATUS = {
    ready: ["Ready to text", "ok"],
    needs_consent: ["Needs permission", "warn"],
    opted_out: ["Opted out", "muted"],
  };
  const GSM = new Set(("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?" +
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà").split(""));
  const GSM_EXT = new Set("\f^{}\\[~]|€".split(""));

  function segments(text) {
    const chars = [...text];
    const gsm = chars.every(c => GSM.has(c) || GSM_EXT.has(c));
    const units = gsm ? chars.reduce((n, c) => n + (GSM_EXT.has(c) ? 2 : 1), 0) : text.length;
    const [single, multi] = gsm ? [160, 153] : [70, 67];
    return {units, count: units <= single ? 1 : Math.ceil(units / multi), gsm};
  }

  function meter(el, text, extra = 0) {
    const s = segments(text);
    const total = segments(text + "x".repeat(extra));
    el.textContent = `${fmt(s.units)} characters · ${total.count} segment${total.count === 1 ? "" : "s"} with your name + opt-out line` +
      (s.gsm ? "" : " · emoji/special characters shorten each segment");
    el.classList.toggle("warn", total.count > 2);
  }

  function badge(status) {
    const [label, tone] = STATUS[status] || [status, ""];
    return node("span", label, "sms-badge sms-badge-" + tone);
  }

  const prettyPhone = phone => {
    const m = /^\+1(\d{3})(\d{3})(\d{4})$/.exec(phone || "");
    return m ? `(${m[1]}) ${m[2]}-${m[3]}` : phone || "";
  };

  // Extra characters the server adds around every text: "Business: " and "\nReply STOP to unsubscribe."
  const wrapperLength = () => ((state?.business || "") + ": ").length + "\nReply STOP to unsubscribe.".length;

  // ------------------------------------------------------------------ Phone numbers tab
  const phoneView = {status: "", offset: 0, selected: new Set(), timer: 0, controller: null, summary: null, page: null};
  const overview = $('[data-view="overview"]');

  function phonesActive() {
    return !overview.hidden && location.hash.split("/")[0] === "#overview" && location.hash.split("/")[1] === "phones";
  }

  function syncTabs() {
    const active = phonesActive() && state?.mode !== "locked";
    overview.classList.toggle("phones-mode", active);
    $("#phone-directory").hidden = !active;
    for (const tab of $$("[data-prospect-tab]")) {
      tab.setAttribute("aria-selected", String((tab.dataset.prospectTab === "phones") === active));
    }
    if (active) {
      $("#workspace-page").textContent = "Phone numbers";
      void loadPhones(true);
    }
  }

  function phoneQuery() {
    return {list_id: Number($("#phone-list").value) || 0, q: $("#phone-search").value.trim(), status: phoneView.status};
  }

  async function loadSummary(listId = 0) {
    const summary = await api("/api/phones/summary", {list_id: listId});
    if (!listId) $("#phone-tab-count").textContent = fmt(summary.total);
    return summary;
  }

  function renderStats(s) {
    const cards = [
      ["Phone numbers", s.total, "On file across your lists", "phone"],
      ["Ready to text", s.ready, "Opted in, not opted out", "message-square"],
      ["Needs permission", s.needs_consent, "Record opt-in to text them", "lock-keyhole"],
      ["Opted out", s.opted_out, "Replied STOP — never texted", "log-out"],
      ["Texted", s.texted, "Received at least one text", "send"],
      ["Replied", s.replied, "Texted you back", "inbox"],
    ];
    $("#phone-stats").replaceChildren(...cards.map(([label, value, hint, glyph]) => {
      const card = node("article", undefined, "metric phone-stat");
      const head = node("div", undefined, "metric-head");
      const iconWrap = node("span", undefined, "metric-icon");
      iconWrap.append(icon(glyph));
      head.append(node("span", label), iconWrap);
      card.append(head, node("strong", fmt(value)), node("small", hint));
      return card;
    }));
    const callout = $("#phone-consent-callout");
    callout.hidden = !s.needs_consent;
    $("#phone-consent-title").textContent = `${fmt(s.needs_consent)} number${s.needs_consent === 1 ? "" : "s"} waiting on permission`;
  }

  function fillListSelect(select, lists, placeholder, keep) {
    const current = keep ?? select.value;
    select.replaceChildren(new Option(placeholder, "0"),
      ...lists.map(l => new Option(l.phones ? `${l.name} — ${fmt(l.phones)} numbers (${fmt(l.ready)} ready)` : `${l.name} — no phone numbers`, l.id)));
    if ([...select.options].some(o => o.value === String(current))) select.value = String(current);
  }

  async function loadPhones(resetPage = false) {
    if (resetPage) phoneView.offset = 0;
    phoneView.controller?.abort();
    const controller = phoneView.controller = new AbortController();
    const query = phoneQuery();
    $("#phone-summary").textContent = "Loading numbers…";
    try {
      const [summary, page] = await Promise.all([
        api("/api/phones/summary", {list_id: query.list_id}, {signal: controller.signal}),
        api("/api/phones", {...query, offset: phoneView.offset}, {signal: controller.signal}),
      ]);
      if (controller.signal.aborted) return;
      phoneView.summary = summary;
      phoneView.page = page;
      if (!query.list_id) $("#phone-tab-count").textContent = fmt(summary.total);
      fillListSelect($("#phone-list"), summary.lists, "All lists");
      renderStats(summary);
      renderPhoneRows(page);
    } catch (error) {
      if (!controller.signal.aborted) $("#phone-summary").textContent = error.message;
    }
  }

  function renderPhoneRows(page) {
    const body = $("#phone-rows");
    body.replaceChildren();
    $("#phone-summary").textContent = page.total
      ? `Showing ${fmt(page.offset + 1)}–${fmt(page.offset + page.phones.length)} of ${fmt(page.total)} numbers`
      : "No phone numbers match. Import a CSV with a phone column to add them.";
    for (const row of page.phones) {
      const tr = node("tr");
      const check = node("input");
      check.type = "checkbox";
      check.checked = phoneView.selected.has(row.id);
      check.setAttribute("aria-label", "Select " + (row.name || row.phone));
      check.addEventListener("change", () => {
        if (check.checked) phoneView.selected.add(row.id); else phoneView.selected.delete(row.id);
        syncBulk();
      });
      const nameCell = node("td");
      if (row.prospect_id) {
        const open = node("button", row.name || "Unnamed", "link-btn");
        open.type = "button";
        open.addEventListener("click", () => document.dispatchEvent(new CustomEvent("gd:open-prospect", {detail: {id: row.prospect_id}})));
        nameCell.append(open);
      } else nameCell.textContent = row.name || "—";
      const phoneLink = node("a", prettyPhone(row.phone));
      phoneLink.href = "tel:" + row.phone;
      const last = row.last_reply && row.last_reply >= (row.last_sent || 0)
        ? "Replied " + campaignDate(row.last_reply, state.timezone, "day")
        : row.last_sent ? "Sent " + campaignDate(row.last_sent, state.timezone, "day") : "—";
      const actions = node("td", undefined, "phone-row-actions");
      const text = node("button", "Text", "secondary unibox-btn-xs");
      text.type = "button";
      text.disabled = row.status === "opted_out";
      text.title = row.status === "opted_out" ? "This person replied STOP" : "Send a text from the Unibox";
      text.addEventListener("click", () => textNumber(row.phone, row.name));
      const call = node("button", "Call", "secondary unibox-btn-xs");
      call.type = "button";
      call.addEventListener("click", () => document.dispatchEvent(new CustomEvent("gd:open-dialer", {
        detail: {phone: row.phone, name: row.name, contactId: row.id, prospectId: row.prospect_id || 0},
      })));
      actions.append(text, call);
      const cells = [check, nameCell, row.company || "—", phoneLink, badge(row.status), row.lists || "—", last, actions];
      for (const value of cells) {
        if (value instanceof HTMLTableCellElement) { tr.append(value); continue; }
        const td = node("td");
        if (value === check) td.className = "phone-check";
        if (value instanceof Node) td.append(value); else td.textContent = value;
        tr.append(td);
      }
      body.append(tr);
    }
    const pager = $("#phone-pager");
    pager.hidden = page.total <= page.page_size;
    $("#phone-prev").disabled = page.offset === 0;
    $("#phone-next").disabled = page.next === null;
    $("#phone-page").textContent = `Page ${fmt(page.offset / page.page_size + 1)} of ${fmt(Math.ceil(page.total / page.page_size))}`;
    $("#phone-check-all").checked = page.phones.length > 0 && page.phones.every(r => phoneView.selected.has(r.id));
    syncBulk();
  }

  function syncBulk() {
    const n = phoneView.selected.size;
    $("#phone-bulk").hidden = !n;
    $("#phone-bulk-count").textContent = `${fmt(n)} selected`;
  }

  function openConsent(ids) {
    const dialog = $("#phone-consent-dialog");
    const form = $("#phone-consent-form");
    form.reset();
    form.elements.consent_at.value = new Date().toISOString().slice(0, 10);
    form.elements.consent_at.max = form.elements.consent_at.value;
    dialog.dataset.scope = ids ? "ids" : "all";
    const listOption = $("#phone-list").selectedOptions[0];
    const listName = Number($("#phone-list").value) ? listOption.textContent.split(" — ")[0] : "all lists";
    $("#phone-consent-scope").textContent = ids
      ? `Marks ${fmt(ids.length)} selected number${ids.length === 1 ? "" : "s"} as opted in. Numbers that replied STOP stay blocked.`
      : `Marks every number still waiting on permission in ${listName} (${fmt(phoneView.summary?.needs_consent)}) as opted in. Numbers that replied STOP stay blocked.`;
    $("[data-flash]", dialog).hidden = true;
    dialog.showModal();
  }

  $("#phone-consent-form").addEventListener("submit", event => {
    event.preventDefault();
    const dialog = $("#phone-consent-dialog");
    const form = event.currentTarget;
    void run(event.submitter, async () => {
      const day = form.elements.consent_at.value;
      const payload = {
        confirm_consent: form.elements.confirm.checked, source: form.elements.source.value,
        consent_at: day ? new Date(day + "T12:00:00").toISOString() : "",
      };
      if (dialog.dataset.scope === "ids") payload.ids = [...phoneView.selected];
      else Object.assign(payload, {all: true, list_id: Number($("#phone-list").value) || 0});
      const result = await api("/api/phones/consent", payload);
      dialog.close();
      phoneView.selected.clear();
      flash(`Permission recorded for ${fmt(result.updated)} number${result.updated === 1 ? "" : "s"}. They’re ready to text.`);
      await loadPhones();
    });
  });
  $("#phone-consent-cancel").addEventListener("click", () => $("#phone-consent-dialog").close());
  $("#phone-consent-open").addEventListener("click", () => openConsent(null));
  $("#phone-bulk-consent").addEventListener("click", () => openConsent([...phoneView.selected]));
  $("#phone-bulk-clear").addEventListener("click", () => {
    phoneView.selected.clear();
    for (const box of $$("#phone-rows input[type=checkbox]")) box.checked = false;
    $("#phone-check-all").checked = false;
    syncBulk();
  });
  $("#phone-check-all").addEventListener("change", event => {
    for (const row of phoneView.page?.phones || []) {
      if (event.target.checked) phoneView.selected.add(row.id); else phoneView.selected.delete(row.id);
    }
    for (const box of $$("#phone-rows input[type=checkbox]")) box.checked = event.target.checked;
    syncBulk();
  });
  $("#phone-search").addEventListener("input", () => {
    clearTimeout(phoneView.timer);
    phoneView.timer = setTimeout(() => loadPhones(true), 250);
  });
  $("#phone-list").addEventListener("change", () => {
    phoneView.selected.clear();
    $("#phone-start-campaign").href = "#campaigns/sms" + (Number($("#phone-list").value) ? "/" + $("#phone-list").value : "");
    void loadPhones(true);
  });
  $("#phone-status").addEventListener("click", event => {
    const button = event.target.closest("[data-phone-status]");
    if (!button) return;
    phoneView.status = button.dataset.phoneStatus;
    for (const b of $$("[data-phone-status]")) b.setAttribute("aria-pressed", String(b === button));
    void loadPhones(true);
  });
  $("#phone-prev").addEventListener("click", () => {
    phoneView.offset = Math.max(0, phoneView.offset - (phoneView.page?.page_size || 50));
    void loadPhones();
  });
  $("#phone-next").addEventListener("click", () => {
    if (phoneView.page?.next == null) return;
    phoneView.offset = phoneView.page.next;
    void loadPhones();
  });
  for (const tab of $$("[data-prospect-tab]")) {
    tab.addEventListener("click", () => {
      location.hash = tab.dataset.prospectTab === "phones" ? "overview/phones" : "overview/list";
    });
  }

  // ------------------------------------------------------------------ One-to-one texts (Unibox)
  const composeForm = $("#compose-sms-form");
  const composePanel = $("#compose-sms-panel");
  let composeRequest = crypto.randomUUID();
  let lookupSeq = 0;
  let lookupTimer = 0;
  let composeStatus = "";

  function setComposeStatus(info) {
    const hint = $("#compose-sms-status");
    const consent = $("#compose-sms-consent-wrap");
    composeStatus = info?.status || (info?.valid ? "new" : "");
    hint.hidden = !info;
    hint.classList.remove("error");
    consent.hidden = !(composeStatus === "needs_consent" || composeStatus === "new");
    if (!info) return;
    if (!info.valid) { hint.textContent = "Enter a 10-digit US/Canada number or a full +country number."; return; }
    if (composeStatus === "new") hint.textContent = `${prettyPhone(info.phone)} isn’t in your CRM yet — it’ll be added.`;
    else if (composeStatus === "ready") hint.textContent = `✓ ${info.name || prettyPhone(info.phone)}${info.company ? " · " + info.company : ""} — opted in and ready.`;
    else if (composeStatus === "needs_consent") hint.textContent = `${info.name || prettyPhone(info.phone)} hasn’t opted in yet. Confirm permission below to text them.`;
    else { hint.textContent = `${info.name || prettyPhone(info.phone)} replied STOP. Texts to this number are blocked.`; hint.classList.add("error"); }
    if (info.name && !composeForm.elements.name.value) composeForm.elements.name.value = info.name;
  }

  async function lookupPhone() {
    const phone = composeForm.elements.to.value.trim();
    const seq = ++lookupSeq;
    if (phone.replace(/\D/g, "").length < 10) { setComposeStatus(null); return; }
    const info = await api("/api/inbox/lookup-phone", {phone}).catch(() => null);
    if (seq === lookupSeq) setComposeStatus(info);
  }

  function toggleCompose(force) {
    composePanel.hidden = force === undefined ? !composePanel.hidden : !force;
    $("#compose-email-panel").hidden = true;
    if (!composePanel.hidden) composeForm.elements.to.focus();
  }

  function textNumber(phone, name = "") {
    location.hash = "inbox";
    window.GDUnibox?.setChannel("sms");
    composeForm.reset();
    composeForm.elements.to.value = phone ? prettyPhone(phone) : "";
    composeForm.elements.name.value = name || "";
    meter($("#compose-sms-meter"), "", wrapperLength());
    toggleCompose(true);
    if (phone) { void lookupPhone(); composeForm.elements.body.focus(); }
  }

  composeForm.elements.to.addEventListener("input", () => {
    clearTimeout(lookupTimer);
    lookupTimer = setTimeout(lookupPhone, 300);
  });
  composeForm.elements.body.addEventListener("input", () => meter($("#compose-sms-meter"), composeForm.elements.body.value, wrapperLength()));
  for (const pill of $$("[data-sms-token]")) {
    pill.addEventListener("click", () => {
      insertToken(composeForm.elements.body, pill.dataset.smsToken);
      meter($("#compose-sms-meter"), composeForm.elements.body.value, wrapperLength());
    });
  }
  $("#compose-sms-cancel").addEventListener("click", () => { composePanel.hidden = true; });
  composeForm.addEventListener("submit", event => {
    event.preventDefault();
    void run(event.submitter, async () => {
      if (composeStatus === "opted_out") throw Error("This number replied STOP and can’t be texted.");
      const f = composeForm.elements;
      const result = await api("/api/inbox/compose-sms", {
        to: f.to.value, name: f.name.value, body: f.body.value, request_id: composeRequest,
        confirm_consent: f.confirm_consent.checked,
      });
      composeRequest = crypto.randomUUID();
      composeForm.reset();
      setComposeStatus(null);
      composePanel.hidden = true;
      await refresh();
      window.GDUnibox?.setChannel("sms");
      if (result.contact_id) await openThread(result.contact_id);
      flash(state.mode === "demo" ? "Text queued (simulated in demo mode)." : "Text queued and sending.");
    });
  });

  function insertToken(field, token) {
    const start = field.selectionStart ?? field.value.length;
    const end = field.selectionEnd ?? field.value.length;
    field.value = field.value.slice(0, start) + token + field.value.slice(end);
    field.focus();
    field.setSelectionRange(start + token.length, start + token.length);
    field.dispatchEvent(new Event("input"));
  }

  // ------------------------------------------------------------------ SMS campaign builder
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const builder = {step: 0, followups: [], preview: null, previewTimer: 0, previewSeq: 0, summary: null,
    requestId: crypto.randomUUID(), testId: crypto.randomUUID(), launched: null};
  const hourLabel = h => h === 0 || h === 24 ? "12 AM" : h === 12 ? "12 PM" : h < 12 ? h + " AM" : (h - 12) + " PM";

  for (const [index, day] of DAYS.entries()) {
    const label = node("label", undefined, "sms-day");
    const box = node("input");
    box.type = "checkbox";
    box.value = String(index);
    box.checked = index < 5;
    label.append(box, document.createTextNode(day));
    $("#sms-days").append(label);
  }
  for (let h = 0; h <= 24; h++) {
    if (h < 24) $("#sms-start-hour").append(new Option(hourLabel(h), h));
    if (h > 0) $("#sms-end-hour").append(new Option(hourLabel(h), h));
  }
  $("#sms-start-hour").value = "9";
  $("#sms-end-hour").value = "18";

  function payload() {
    let hours = 0;
    const steps = builder.followups.map(step => {
      hours += Math.max(1, Math.round(step.days * 24));
      return {hours, body: step.body, subject: ""};
    }).filter(step => step.body.trim());
    const later = $('input[name="sms-when"]:checked').value === "later" && $("#sms-starts").value;
    return {
      name: $("#sms-name").value.trim() || "SMS campaign", channel: "sms", subject: "",
      list_id: Number($("#sms-list").value) || 0, recipient_limit: 10000, after_contact_id: 0,
      body: $("#sms-body").value, steps,
      starts: later ? new Date($("#sms-starts").value).toISOString() : "",
      window: {
        days: $$("#sms-days input:checked").map(b => Number(b.value)),
        start: Number($("#sms-start-hour").value), end: Number($("#sms-end-hour").value),
        timezone: state?.timezone || "America/Chicago", daily_limit: Math.max(0, Number($("#sms-daily").value) || 0),
      },
      auto_reply: false, auto_payment: false,
    };
  }

  function renderFollowups() {
    const holder = $("#sms-followups");
    holder.replaceChildren(...builder.followups.map((step, index) => {
      const card = node("div", undefined, "sms-followup");
      const head = node("div", undefined, "sms-inline");
      const wait = node("label", "Wait ");
      const days = node("input");
      days.type = "number"; days.min = "1"; days.max = "60"; days.value = String(step.days);
      days.addEventListener("input", () => { step.days = Math.min(60, Math.max(1, Number(days.value) || 1)); schedulePreview(); });
      wait.append(days, document.createTextNode(" day(s) after the previous text, if no reply"));
      const remove = node("button", "Remove", "link-btn");
      remove.type = "button";
      remove.addEventListener("click", () => { builder.followups.splice(index, 1); renderFollowups(); schedulePreview(); });
      head.append(node("strong", "Follow-up " + (index + 1)), wait, remove);
      const text = node("textarea");
      text.rows = 3; text.maxLength = 1000; text.value = step.body;
      text.placeholder = "Hi {first_name}, just following up — worth a quick chat?";
      const meterEl = node("p", "", "hint sms-meter");
      meter(meterEl, step.body, wrapperLength());
      text.addEventListener("input", () => { step.body = text.value; meter(meterEl, text.value, wrapperLength()); schedulePreview(); });
      card.append(head, text, meterEl);
      return card;
    }));
    $("#sms-add-followup").hidden = builder.followups.length >= 3;
  }

  function audienceCard(s) {
    const holder = $("#sms-audience");
    if (!s) { holder.replaceChildren(); $("#sms-audience-help").hidden = true; return; }
    const items = [["Numbers in list", s.total], ["Will receive the text", s.ready, "ok"],
      ["Need permission (skipped)", s.needs_consent, "warn"], ["Opted out (skipped)", s.opted_out, "muted"]];
    holder.replaceChildren(...items.map(([label, value, tone]) => {
      const card = node("div", undefined, "sms-aud-item" + (tone ? " sms-aud-" + tone : ""));
      card.append(node("strong", fmt(value)), node("span", label));
      return card;
    }));
    const help = $("#sms-audience-help");
    help.hidden = Boolean(s.total) && !s.needs_consent;
    help.replaceChildren();
    if (!s.total) {
      help.append("This list has no phone numbers saved. Re-import its CSV under the same list name (Import CSV) — " +
        "any column like Phone, Mobile, Cell or Direct Dial is picked up, and existing contacts keep their history.");
    } else if (s.needs_consent) {
      const link = node("a", "Open Phone numbers");
      link.href = "#overview/phones";
      help.append(`${fmt(s.needs_consent)} number${s.needs_consent === 1 ? "" : "s"} need permission first. `, link, " to record it.");
    }
  }

  async function loadAudience() {
    const listId = Number($("#sms-list").value) || 0;
    if (!listId) { builder.summary = null; audienceCard(null); return; }
    builder.summary = await api("/api/phones/summary", {list_id: listId});
    audienceCard(builder.summary);
    schedulePreview();
  }

  function schedulePreview() {
    clearTimeout(builder.previewTimer);
    builder.previewTimer = setTimeout(() => void refreshPreview(), 400);
    renderLocalPreview();
  }

  function bubble(text, meta) {
    const wrap = node("div", undefined, "sms-bubble-wrap");
    wrap.append(node("p", text, "sms-bubble"));
    if (meta) wrap.append(node("small", meta, "sms-bubble-meta"));
    return wrap;
  }

  function renderLocalPreview() {
    if (builder.preview) return;
    const body = $("#sms-body").value.trim();
    const target = $("#sms-preview-body");
    if (!body) { target.replaceChildren(node("p", "Your text will appear here.", "sms-bubble sms-bubble-empty")); return; }
    const biz = state?.business || "Your business";
    target.replaceChildren(bubble(`${biz}: ${body}\nReply STOP to unsubscribe.`));
  }

  async function refreshPreview() {
    const p = payload();
    const seq = ++builder.previewSeq;
    if (!p.list_id || !p.body.trim()) { builder.preview = null; renderLocalPreview(); return null; }
    try {
      const preview = await api("/api/campaigns/preview", p);
      if (seq !== builder.previewSeq) return null;
      builder.preview = preview;
      const sample = preview.samples.find(s => s.id === preview.sample_id);
      $("#sms-preview-name").textContent = sample ? (sample.name || prettyPhone(sample.address)) : "Preview";
      $("#sms-preview-body").replaceChildren(...preview.messages.map((m, i) => bubble(m.body,
        (i ? `Follow-up ${m.step} · ` : "") + campaignDate(preview.times[i], state.timezone) + ` · ${m.sms?.segments || 1} segment${(m.sms?.segments || 1) === 1 ? "" : "s"}`)));
      $("#sms-preview-meta").textContent = sample ? `Showing ${sample.name || "a recipient"} from your list. Merge fields fill in per person.` : "";
      return preview;
    } catch (error) {
      if (seq === builder.previewSeq) {
        builder.preview = null;
        renderLocalPreview();
        $("#sms-preview-meta").textContent = error.message;
      }
      return null;
    }
  }

  function validate(step) {
    const p = payload();
    if (step === 0) {
      if (!$("#sms-name").value.trim()) throw Error("Give the campaign a name.");
      if (!p.list_id) throw Error("Choose a list to text.");
      if (builder.summary && !builder.summary.ready) throw Error("No one in this list is ready to text yet. Record their permission on the Phone numbers tab first.");
    }
    if (step === 1 && !p.body.trim()) throw Error("Write your text message.");
    if (step === 2 && builder.followups.some(f => !f.body.trim())) throw Error("Fill in or remove the empty follow-up.");
    if (step === 3) {
      if (!p.window.days.length) throw Error("Choose at least one sending day.");
      if (p.window.start >= p.window.end) throw Error("End the sending hours after they start.");
      if ($('input[name="sms-when"]:checked').value === "later" && !$("#sms-starts").value) throw Error("Pick a date and time to send.");
    }
  }

  async function renderReview() {
    const review = $("#sms-review");
    review.replaceChildren(node("p", "Checking your audience…", "hint"));
    const preview = await refreshPreview();
    if (!preview) { review.replaceChildren(node("p", "Fix the message to see the review.", "hint")); return; }
    const p = payload();
    const segs = preview.messages[0]?.sms?.segments || 1;
    const followSegs = preview.messages.slice(1).reduce((n, m) => n + (m.sms?.segments || 1), 0);
    const listName = $("#sms-list").selectedOptions[0].textContent.split(" — ")[0];
    const days = p.window.days.map(d => DAYS[d]).join(", ");
    const rows = [
      ["Campaign", p.name],
      ["Audience", `${listName} · ${fmt(preview.count)} recipient${preview.count === 1 ? "" : "s"}` +
        (preview.excludes?.needs_consent ? ` (${fmt(preview.excludes.needs_consent)} skipped — no permission)` : "")],
      ["First text", `${campaignDate(preview.times[0], state.timezone)} · ${segs} segment${segs === 1 ? "" : "s"} each`],
      ["Follow-ups", p.steps.length ? `${p.steps.length} (only to people who don’t reply)` : "None"],
      ["Sending hours", `${days}, ${hourLabel(p.window.start)}–${hourLabel(p.window.end)} (${p.window.timezone})` +
        (p.window.daily_limit ? ` · max ${fmt(p.window.daily_limit)}/day` : "")],
      ["Estimated segments", `${fmt(preview.count * segs)} for the first text` + (followSegs ? ` + up to ${fmt(preview.count * followSegs)} for follow-ups` : "")],
      ["Compliance", "Business name + “Reply STOP to unsubscribe” on every text. STOP replies are blocked instantly."],
    ];
    review.replaceChildren(...rows.flatMap(([k, v]) => [node("dt", k), node("dd", v)]));
    $("#sms-launch").textContent = `Launch to ${fmt(preview.count)} recipient${preview.count === 1 ? "" : "s"}`;
  }

  function showStep(step) {
    builder.step = step;
    for (const panel of $$("[data-sms-panel]")) panel.hidden = Number(panel.dataset.smsPanel) !== step;
    for (const b of $$("[data-sms-step]")) {
      const n = Number(b.dataset.smsStep);
      if (n === step) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
      b.classList.toggle("done", n < step);
    }
    $("#sms-done").hidden = true;
    $("#sms-nav").hidden = false;
    $("#sms-back").hidden = step === 0;
    $("#sms-next").hidden = step === 4;
    if (step === 4) void renderReview().catch(error => flash(error.message, true));
    if (step === 1) $("#sms-body").focus();
  }

  function go(target) {
    try {
      for (let s = builder.step; s < target; s++) validate(s);
    } catch (error) {
      flash(error.message, true);
      return;
    }
    notice.hidden = true;
    showStep(target);
  }

  function resetBuilder() {
    builder.followups = [];
    builder.preview = null;
    builder.launched = null;
    builder.requestId = crypto.randomUUID();
    $("#sms-name").value = "";
    $("#sms-body").value = "";
    $("#sms-brief").value = "";
    $("#sms-confirm").checked = false;
    $('input[name="sms-when"][value="now"]').checked = true;
    $("#sms-starts-wrap").hidden = true;
    renderFollowups();
    renderLocalPreview();
    meter($("#sms-meter"), "", wrapperLength());
  }

  async function openBuilder() {
    if (builder.launched) resetBuilder();
    const preset = location.hash.split("/")[2];
    const summary = await loadSummary().catch(() => null);
    if (summary) {
      fillListSelect($("#sms-list"), summary.lists, "Choose a list…", preset && /^\d+$/.test(preset) ? preset : undefined);
      const pill = $("#sms-connection");
      pill.textContent = summary.demo ? "Demo mode — texts are simulated" : summary.sms_ready ? "Twilio connected" : "Connect Twilio to send";
      pill.classList.toggle("warn", !summary.demo && !summary.sms_ready);
    }
    $("#sms-tz").textContent = `Times use ${state?.timezone || "America/Chicago"}. Most carriers expect texts between 8 AM and 9 PM local time.`;
    meter($("#sms-meter"), $("#sms-body").value, wrapperLength());
    renderFollowups();
    await loadAudience();
    showStep(builder.step);
  }

  $("#sms-steps").addEventListener("click", event => {
    const b = event.target.closest("[data-sms-step]");
    if (!b || builder.launched) return;
    const target = Number(b.dataset.smsStep);
    if (target <= builder.step) showStep(target); else go(target);
  });
  $("#sms-next").addEventListener("click", () => go(builder.step + 1));
  $("#sms-back").addEventListener("click", () => showStep(Math.max(0, builder.step - 1)));
  $("#sms-list").addEventListener("change", () => void loadAudience().catch(error => flash(error.message, true)));
  $("#sms-body").addEventListener("input", () => { meter($("#sms-meter"), $("#sms-body").value, wrapperLength()); schedulePreview(); });
  for (const pill of $$("[data-sms-insert]")) pill.addEventListener("click", () => insertToken($("#sms-body"), pill.dataset.smsInsert));
  $("#sms-add-followup").addEventListener("click", () => {
    if (builder.followups.length >= 3) return;
    builder.followups.push({days: builder.followups.length ? 3 : 2, body: ""});
    renderFollowups();
    $("#sms-followups textarea:last-of-type")?.focus();
  });
  for (const radio of $$('input[name="sms-when"]')) {
    radio.addEventListener("change", () => {
      $("#sms-starts-wrap").hidden = $('input[name="sms-when"]:checked').value !== "later";
      schedulePreview();
    });
  }
  for (const id of ["#sms-starts", "#sms-start-hour", "#sms-end-hour", "#sms-daily"]) $(id).addEventListener("change", schedulePreview);
  $("#sms-days").addEventListener("change", schedulePreview);

  $("#sms-ai-write").addEventListener("click", event => run(event.currentTarget, async () => {
    const brief = $("#sms-brief").value.trim();
    if (!brief) throw Error("Describe what the text is about first.");
    const button = event.currentTarget;
    button.textContent = "Writing…";
    try {
      const draft = await api("/api/campaigns/suggest", {
        channel: "sms", brief, tone: $("#sms-tone").value, followups: Math.max(builder.followups.length, 2), ab: false,
      });
      $("#sms-body").value = draft.body || "";
      let previous = 0;
      builder.followups = (draft.steps || []).slice(0, 3).map(step => {
        const days = Math.max(1, Math.round((step.hours - previous) / 24));
        previous = step.hours;
        return {days, body: step.body};
      });
      renderFollowups();
      meter($("#sms-meter"), $("#sms-body").value, wrapperLength());
      schedulePreview();
      flash("Draft written. Edit anything you like — follow-ups are on the next step.");
    } finally {
      button.textContent = "Generate text + follow-ups";
    }
  }));

  $("#sms-test-send").addEventListener("click", event => run(event.currentTarget, async () => {
    const destination = $("#sms-test-to").value.trim();
    if (!destination) throw Error("Enter your mobile number for the test.");
    const result = await api("/api/campaigns/test", {...payload(), destination, confirm_test: true, request_id: builder.testId, step: 0});
    builder.testId = crypto.randomUUID();
    flash(result.status === "accepted" ? `Test sent to ${destination}. ${result.detail}` : `Test ${result.status}: ${result.detail}`, result.status !== "accepted");
  }));

  $("#sms-launch").addEventListener("click", event => run(event.currentTarget, async () => {
    if (!$("#sms-confirm").checked) throw Error("Confirm that everyone in this audience agreed to receive texts.");
    for (let s = 0; s < 4; s++) validate(s);
    const p = payload();
    const draft = await api("/api/campaigns/draft", {draft_id: 0, request_id: builder.requestId, payload: p});
    const preview = await api("/api/campaigns/preview", p);
    if (!preview.count) throw Error("No one in this audience is ready to text.");
    const result = await api("/api/campaigns/launch", {
      draft_id: draft.id, version: draft.version, confirm_send: true,
      expected_recipients: preview.count, audience_key: preview.audience_key,
    });
    builder.launched = result;
    for (const panel of $$("[data-sms-panel]")) panel.hidden = true;
    $("#sms-nav").hidden = true;
    $("#sms-done").hidden = false;
    $("#sms-done-copy").textContent = `${fmt(result.queued)} text${result.queued === 1 ? "" : "s"} queued. The first send starts ${campaignDate(result.starts, state.timezone)}. Replies land in your Unibox under SMS.`;
    $("#sms-done-report").href = "#campaigns/" + result.campaign_id;
    await refresh();
  }));
  $("#sms-done-inbox").addEventListener("click", () => setTimeout(() => window.GDUnibox?.setChannel("sms"), 0));
  $("#sms-new").addEventListener("click", () => { resetBuilder(); showStep(0); });

  // ------------------------------------------------------------------ wiring
  document.addEventListener("gd:navigate", () => syncTabs());
  document.addEventListener("gd:refresh", () => {
    if (state && state.mode !== "locked") void loadSummary().catch(() => {});
  });
  window.addEventListener("hashchange", () => {
    if (!overview.hidden) syncTabs();
  });
  if (state && state.mode !== "locked") void loadSummary().catch(() => {});
  syncTabs();

  window.GDSms = {toggleCompose: () => toggleCompose(), textNumber, openBuilder: () => void openBuilder().catch(error => flash(error.message, true))};
})();

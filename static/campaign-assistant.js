"use strict";

(() => {
  const base = "/api/campaigns/bulk";
  const endpoint = base + "/assistant";
  const request = $("#assistant-request");
  const promptForm = $("#assistant-prompt");
  const plan = $("#assistant-plan");
  const message = $("#assistant-draft");
  const steps = $("#assistant-steps");
  const timing = $("#assistant-timing-form");
  const send = $("#assistant-send");
  const abToggle = $("#assistant-ab-toggle");
  const domainDialog = $("#domain-setup-dialog");
  const domainForm = $("#domain-setup-form");
  const attachDialog = $("#assistant-attach-dialog");
  const attachGdocForm = $("#attach-gdoc-form");
  const attachFileForm = $("#attach-file-form");
  const attachPasteForm = $("#attach-paste-form");

  const DEFAULT_FIELDS = [
    {token: "first_name", label: "First name", category: "contact", fallback: "there"},
    {token: "full_name", label: "Full name", category: "contact", fallback: "there"},
    {token: "title", label: "Job title", category: "contact", fallback: "team leader"},
    {token: "company", label: "Company", category: "company", fallback: "your team"},
    {token: "niche", label: "Niche / Industry", category: "company", fallback: "your industry"},
    {token: "sub_niche", label: "Sub-industry", category: "company", fallback: "your space"},
    {token: "website", label: "Website", category: "company", fallback: "your website"},
    {token: "headcount", label: "Team size", category: "company", fallback: "your team"},
    {token: "city", label: "City", category: "location", fallback: "your area"},
    {token: "state", label: "State / Province", category: "location", fallback: "your state"},
    {token: "location", label: "City & State", category: "location", fallback: "your area"},
    {token: "business", label: "Sender name", category: "sender", fallback: "our team"},
    {token: "owner", label: "Account owner", category: "sender", fallback: "our team"},
  ];

  const prompts = [];
  let catalog = null;
  let domains = [];
  let selectedDomainId = 0;
  let attachments = [];
  let templateMatch = null;
  let activeAttachTab = "gdoc";

  let workspaceOpen = false;
  let activeStage = "audience"; // "audience" | "message" | "followups" | "delivery"
  let audienceMode = "criteria"; // "criteria" | "segment" | "selected"
  let segmentId = 0;
  let criteria = emptyCriteria();
  let selectedProspectIds = [];
  let selectedAudienceLabel = "";
  let audiencePreview = null;
  let previewIndex = 0;
  let activeVariantTab = "A";
  let previewVariant = "A";
  let activeTokenCat = "all";
  let aiFieldSuggestion = null;
  let lastFocusedField = null;

  let audienceConfirmed = false;
  let messageConfirmed = false;
  let followupsConfirmed = false;
  let busy = "";
  let quote = null;
  let scheduled = null;
  let requestId = null;
  let audienceTimer = null;
  let audienceSeq = 0;
  let catalogPromise = null;

  const count = value => Number(value || 0).toLocaleString();
  const money = new Intl.NumberFormat("en-US", {
    style: "currency", currency: "USD", maximumFractionDigits: 4,
  });

  function emptyCriteria() {
    return {list_id: 0, q: "", stage: "", called: "", filters: {}};
  }

  function cloneCriteria(src) {
    const raw = src || {};
    const filters = {};
    for (const [k, vals] of Object.entries(raw.filters || {})) {
      if (Array.isArray(vals) && vals.length) filters[k] = [...vals];
    }
    return {
      list_id: Number(raw.list_id || 0),
      q: String(raw.q || ""),
      stage: String(raw.stage || ""),
      called: String(raw.called || ""),
      filters,
    };
  }

  function hasCriteria(c) {
    return Boolean(c.list_id || c.q.trim() || c.stage || c.called || Object.keys(c.filters || {}).length);
  }

  function audiencePayload() {
    if (audienceMode === "selected") {
      return selectedProspectIds.length
        ? {prospect_ids: [...selectedProspectIds], audience_label: selectedAudienceLabel}
        : null;
    }
    if (audienceMode === "segment") return segmentId ? {segment_id: segmentId} : null;
    return hasCriteria(criteria) ? {criteria: cloneCriteria(criteria)} : null;
  }

  function showError(text = "") {
    const error = $("#assistant-error");
    error.textContent = text;
    error.hidden = !text;
  }

  function showDomainNotice(text = "", isError = false) {
    const el = $("#domain-dialog-notice");
    el.textContent = text;
    el.dataset.error = String(isError);
    el.hidden = !text;
  }

  function showAttachNotice(text = "", isError = false) {
    const el = $("#attach-dialog-notice");
    if (!el) return;
    el.textContent = text;
    el.dataset.error = String(isError);
    el.hidden = !text;
  }

  function allActiveTemplates() {
    const list = [];
    for (const att of attachments) {
      if (!att.enabled) continue;
      for (const tpl of (att.templates || [])) {
        list.push({...tpl, attachment_id: att.id, attachment_name: att.name});
      }
    }
    return list;
  }

  function applyParsedTemplate(tpl, {openStudio = false} = {}) {
    if (!tpl) return;
    const label = audiencePreview?.label || tpl.niche || "Outreach";
    const draft = {
      name: (message.elements.name.value.trim() || `${label} — ${tpl.niche}`).slice(0, 100),
      subject: tpl.subject || "",
      body: tpl.body || "",
      steps: tpl.followups || [],
    };
    if (tpl.subject_b || tpl.body_b) {
      draft.variant_b = {subject: tpl.subject_b || tpl.subject, body: tpl.body_b || tpl.body};
    } else {
      abToggle.checked = false;
      message.elements.subject_b.value = "";
      message.elements.body_b.value = "";
    }
    fillDraft(draft);
    templateMatch = {
      ...(templateMatch || {}),
      matched: true,
      fallback_created: false,
      attachment_id: tpl.attachment_id,
      attachment_name: tpl.attachment_name,
      niche: tpl.niche,
      detected_niche: tpl.niche,
      available_templates: allActiveTemplates(),
    };
    renderTemplateBanner();
    invalidateDelivery();
    if (openStudio) setStage("message", {scroll: true});
  }

  function renderAttachmentBar() {
    const bar = $("#assistant-attachments-bar");
    const activeCount = attachments.filter(a => a.enabled).length;
    for (const badge of [$("#assistant-attach-count"), $("#assistant-top-attach-count")]) {
      if (!badge) continue;
      badge.textContent = String(activeCount);
      badge.hidden = activeCount === 0;
    }
    if (!bar) return;
    bar.hidden = attachments.length === 0;
    if (!attachments.length) {
      bar.replaceChildren();
      return;
    }
    bar.replaceChildren(...attachments.map(att => {
      const chip = node("div", undefined, "studio-attach-chip" + (att.enabled ? "" : " is-off"));
      const toggleBtn = node("button", undefined, "studio-attach-chip-toggle");
      toggleBtn.type = "button";
      toggleBtn.title = att.enabled
        ? `Active for AI · ${att.detected_niches?.length ? "Niches: " + att.detected_niches.join(", ") : "Click to pause"}`
        : "Paused · Click to include in AI Campaign Studio";
      const kindTag = att.source_type === "google_doc" ? "GDoc" : (att.source_type === "paste" ? "Templates" : "File");
      toggleBtn.append(
        node("span", kindTag, "studio-attach-chip-meta"),
        node("span", att.name, "studio-attach-chip-name"),
      );
      if (att.template_count > 0) {
        toggleBtn.append(node("span", `${att.template_count} niche${att.template_count === 1 ? "" : "s"}`, "studio-attach-chip-meta"));
      }
      toggleBtn.addEventListener("click", () => {
        void api(base + "/attachments/toggle", {id: att.id, enabled: !att.enabled}).then(res => {
          attachments = res.attachments || [];
          renderAttachmentBar();
          renderAttachLibrary();
          renderTemplateBanner();
        }).catch(err => showError(err.message));
      });
      chip.append(toggleBtn);

      if (att.source_type === "google_doc") {
        const syncBtn = node("button", "↻", "studio-attach-chip-act");
        syncBtn.type = "button";
        syncBtn.title = "Re-read latest Google Doc";
        syncBtn.setAttribute("aria-label", `Refresh ${att.name}`);
        syncBtn.addEventListener("click", () => {
          syncBtn.disabled = true;
          void api(base + "/attachments/refresh", {id: att.id}).then(res => {
            attachments = res.attachments || [];
            renderAttachmentBar();
            renderAttachLibrary();
            renderTemplateBanner();
          }).catch(err => showError(err.message)).finally(() => { syncBtn.disabled = false; });
        });
        chip.append(syncBtn);
      }

      const delBtn = node("button", "×", "studio-attach-chip-act");
      delBtn.type = "button";
      delBtn.title = "Remove attachment";
      delBtn.setAttribute("aria-label", `Remove ${att.name}`);
      delBtn.addEventListener("click", () => {
        void api(base + "/attachments/delete", {id: att.id}).then(res => {
          attachments = res.attachments || [];
          renderAttachmentBar();
          renderAttachLibrary();
          renderTemplateBanner();
        }).catch(err => showError(err.message));
      });
      chip.append(delBtn);
      return chip;
    }));
  }

  function renderTemplateBanner() {
    const banner = $("#assistant-template-banner");
    const titleEl = $("#assistant-tpl-banner-title");
    const subEl = $("#assistant-tpl-banner-sub");
    const saveBtn = $("#assistant-save-as-template");
    const switcher = $("#assistant-tpl-switcher");
    if (!banner) return;

    const available = allActiveTemplates();
    const hasBanner = Boolean(templateMatch?.matched || templateMatch?.fallback_created || available.length);
    banner.hidden = !hasBanner;
    if (!hasBanner) return;

    banner.classList.toggle("is-fallback", Boolean(templateMatch?.fallback_created && !templateMatch?.matched));
    if (templateMatch?.matched) {
      titleEl.textContent = `Auto-populated from “${templateMatch.attachment_name}” · ${templateMatch.niche}`;
      subEl.textContent = "Matched your leads' niche automatically. Edit freely or switch niche templates below.";
      saveBtn.hidden = true;
    } else if (templateMatch?.fallback_created) {
      const targetNiche = templateMatch.detected_niche || "this niche";
      titleEl.textContent = `No template matched “${targetNiche}” — AI created a fresh template`;
      subEl.textContent = "Review or edit below, or save it to your template library for next time.";
      saveBtn.hidden = false;
    } else {
      titleEl.textContent = `${available.length} niche template${available.length === 1 ? "" : "s"} attached`;
      subEl.textContent = "Click any niche pill below to populate your email immediately.";
      saveBtn.hidden = true;
    }

    switcher.hidden = available.length === 0;
    if (available.length) {
      const lbl = node("span", "Switch template:", "studio-tpl-switcher-lbl");
      const pills = available.map(tpl => {
        const isCur = Boolean(
          templateMatch?.matched
          && templateMatch.attachment_id === tpl.attachment_id
          && (templateMatch.niche || "").toLowerCase() === (tpl.niche || "").toLowerCase()
        );
        const btn = node("button", tpl.niche, "studio-tpl-pill" + (isCur ? " is-active" : ""));
        btn.type = "button";
        btn.title = `Load “${tpl.niche}” from ${tpl.attachment_name}`;
        btn.addEventListener("click", () => applyParsedTemplate(tpl));
        return btn;
      });
      switcher.replaceChildren(lbl, ...pills);
    } else {
      switcher.replaceChildren();
    }
  }

  function renderAttachLibrary() {
    const list = $("#assistant-attach-list");
    if (!list) return;
    if (!attachments.length) {
      list.replaceChildren(node("p", "No template docs attached yet. Paste a Google Doc link or upload a .docx / .txt file above.", "studio-muted"));
      return;
    }
    list.replaceChildren(...attachments.map(att => {
      const card = node("div", undefined, "studio-attach-card" + (att.enabled ? "" : " is-off"));
      const top = node("div", undefined, "studio-attach-card-top");
      const info = node("div", undefined, "studio-attach-card-info");
      const badge = att.source_type === "google_doc" ? "Google Doc" : (att.source_type === "paste" ? "Pasted" : "File");
      info.append(
        node("strong", att.name),
        node("span", badge, "studio-attach-chip-meta"),
        node("small", `${count(att.char_count)} chars · ${att.template_count} niche template${att.template_count === 1 ? "" : "s"}`),
      );
      const actions = node("div", undefined, "studio-attach-card-actions");

      const tog = node("button", att.enabled ? "Active" : "Paused", "studio-ghost-btn studio-btn-sm");
      tog.type = "button";
      tog.addEventListener("click", () => {
        void api(base + "/attachments/toggle", {id: att.id, enabled: !att.enabled}).then(res => {
          attachments = res.attachments || [];
          renderAttachmentBar();
          renderAttachLibrary();
          renderTemplateBanner();
        }).catch(err => showAttachNotice(err.message, true));
      });
      actions.append(tog);

      if (att.source_type === "google_doc") {
        const ref = node("button", "Sync doc", "studio-ghost-btn studio-btn-sm");
        ref.type = "button";
        ref.addEventListener("click", () => {
          ref.disabled = true;
          ref.textContent = "Syncing…";
          void api(base + "/attachments/refresh", {id: att.id}).then(res => {
            attachments = res.attachments || [];
            renderAttachmentBar();
            renderAttachLibrary();
            renderTemplateBanner();
            const n = res.attachment?.template_count || 0;
            showAttachNotice(`Synced “${res.attachment?.name || att.name}” — ${n} niche template${n === 1 ? "" : "s"} detected.`);
          }).catch(err => showAttachNotice(err.message, true)).finally(() => {
            ref.disabled = false;
            ref.textContent = "Sync doc";
          });
        });
        actions.append(ref);
      }

      const del = node("button", "Remove", "studio-ghost-btn studio-btn-sm");
      del.type = "button";
      del.addEventListener("click", () => {
        void api(base + "/attachments/delete", {id: att.id}).then(res => {
          attachments = res.attachments || [];
          renderAttachmentBar();
          renderAttachLibrary();
          renderTemplateBanner();
        }).catch(err => showAttachNotice(err.message, true));
      });
      actions.append(del);

      top.append(info, actions);
      card.append(top);

      if (att.templates?.length) {
        const row = node("div", undefined, "studio-attach-niches");
        for (const tpl of att.templates) {
          const pill = node("button", tpl.niche, "studio-tpl-pill");
          pill.type = "button";
          pill.title = `Load “${tpl.niche}” template into Email Studio`;
          pill.addEventListener("click", () => {
            applyParsedTemplate({...tpl, attachment_id: att.id, attachment_name: att.name}, {openStudio: true});
            attachDialog.close();
          });
          row.append(pill);
        }
        card.append(row);
      } else {
        card.append(node("small", "No structured Subject:/Body: sections detected yet — Claude will still read the full doc text automatically.", "studio-muted"));
      }
      return card;
    }));
  }

  function setAttachTab(tab) {
    activeAttachTab = tab;
    for (const btn of $$("[data-attach-tab]")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.attachTab === tab));
    }
    attachGdocForm.hidden = tab !== "gdoc";
    attachFileForm.hidden = tab !== "file";
    attachPasteForm.hidden = tab !== "paste";
    showAttachNotice();
  }

  function openAttachModal(tab = "gdoc") {
    void ensureCatalog().then(() => {
      renderAttachLibrary();
      setAttachTab(tab);
      if (!attachDialog.open) attachDialog.showModal();
    });
  }

  function selectedDomain() {
    return domains.find(d => d.id === selectedDomainId) || domains.find(d => d.is_default) || domains[0] || null;
  }

  function clearQuote() {
    quote = null;
  }

  function invalidateDelivery() {
    clearQuote();
    sync();
  }

  function formatLabel(key, value) {
    const list = catalog?.facets?.[key] || [];
    const hit = list.find(item => item.value === value);
    return hit ? hit.label : value;
  }

  function listNameById(id) {
    return catalog?.lists?.find(item => item.id === Number(id))?.name || "";
  }

  function fieldCatalog() {
    return catalog?.personalization_fields || DEFAULT_FIELDS;
  }

  function aiReady() {
    if (!catalog) return true; // Never falsely grey out while loading or before catalog resolves
    return Boolean(catalog.claude || catalog.demo);
  }

  function setStage(stage, {scroll = false, autoPreview = false} = {}) {
    workspaceOpen = true;
    activeStage = stage;
    sync();
    if (autoPreview && stage === "delivery" && audiencePayload() && message.elements.subject.value.trim() && message.elements.body.value.trim()) {
      triggerDeliveryReview();
    }
    if (scroll) {
      const targetMap = {
        audience: "#assistant-audience-title",
        message: "#assistant-message-title",
        followups: "#assistant-followups-title",
        delivery: "#assistant-timing-title",
      };
      const el = $(targetMap[stage]);
      if (el) el.scrollIntoView({behavior: "smooth", block: "nearest"});
    }
  }

  function sync() {
    const hasAud = Boolean(audiencePayload());
    const abOn = abToggle.checked;
    const stepCount = steps.childElementCount;
    const dom = selectedDomain();
    const canAI = aiReady();

    $("#assistant-hero").classList.toggle("is-compact", workspaceOpen && !scheduled);
    promptForm.classList.toggle("is-thinking", Boolean(busy));

    $("#assistant-stage-nav").hidden = !workspaceOpen || Boolean(scheduled);
    $("#assistant-workspace").hidden = !workspaceOpen;

    const doneMap = {
      audience: Boolean(scheduled || (audienceConfirmed && hasAud)),
      message: Boolean(scheduled || (messageConfirmed && message.elements.subject.value.trim())),
      followups: Boolean(scheduled || followupsConfirmed),
      delivery: Boolean(scheduled),
    };

    for (const tab of $$("[data-stage-tab]")) {
      const st = tab.dataset.stageTab;
      tab.setAttribute("aria-selected", String(st === activeStage));
      tab.classList.toggle("is-done", doneMap[st]);
    }
    $("#tab-badge-audience").textContent = audiencePreview ? count(audiencePreview.eligible) : "Pull";
    $("#tab-badge-message").textContent = abOn ? "A/B" : (message.elements.subject.value.trim() ? "Ready" : "Studio");
    $("#tab-badge-followups").textContent = String(stepCount);
    $("#tab-badge-delivery").textContent = scheduled ? "Live" : (dom ? dom.domain.split(".")[0] : "Launch");

    for (const item of $$("#assistant-progress li")) {
      const step = item.dataset.step;
      const isCurrent = !scheduled && workspaceOpen && step === activeStage;
      if (isCurrent) item.setAttribute("aria-current", "step");
      else item.removeAttribute("aria-current");
      item.classList.toggle("is-complete", doneMap[step]);
    }

    $("#assistant-audience-state").textContent = audiencePreview
      ? `${count(audiencePreview.eligible)} eligible · ${audiencePreview.label}`
      : "Pull prospects from CRM";
    $("#assistant-message-state").textContent = message.elements.subject.value.trim()
      ? (abOn ? "A/B test (50/50)" : "Single email ready")
      : "Write or generate copy";
    $("#assistant-followups-state").textContent = stepCount
      ? `${stepCount} follow-up${stepCount === 1 ? "" : "s"}`
      : "Optional · Initial only";
    $("#assistant-delivery-state").textContent = scheduled
      ? "Scheduled"
      : quote
        ? `${money.format(quote.price_usd)} · Ready`
        : (dom ? dom.domain : "Select domain & schedule");

    $("#rail-eligible").textContent = audiencePreview ? count(audiencePreview.eligible) : "—";
    $("#rail-ab").textContent = abOn ? "50 / 50 split" : "Off";
    $("#rail-domain").textContent = dom ? dom.domain : "Connected email";
    $("#rail-cost").textContent = quote ? money.format(quote.price_usd) : (
      audiencePreview ? money.format((audiencePreview.eligible * (1 + stepCount)) / 10000) : "—"
    );

    // Focused single-stage visibility for ultra-clean AI SaaS flow
    $("#assistant-audience").hidden = !workspaceOpen || Boolean(scheduled) || activeStage !== "audience";
    $("#assistant-message").hidden = !workspaceOpen || Boolean(scheduled) || activeStage !== "message";
    $("#assistant-followups").hidden = !workspaceOpen || Boolean(scheduled) || activeStage !== "followups";
    $("#assistant-timing").hidden = !workspaceOpen || Boolean(scheduled) || activeStage !== "delivery";
    $("#assistant-quote").hidden = !quote;
    $("#assistant-success").hidden = !scheduled;
    promptForm.hidden = Boolean(scheduled);
    $("#assistant-no-steps").hidden = stepCount > 0;

    for (const id of ["assistant-audience", "assistant-message", "assistant-followups", "assistant-timing"]) {
      $("#" + id).inert = Boolean(busy);
    }

    request.disabled = busy === "plan";
    plan.disabled = Boolean(busy) || !canAI;
    plan.firstChild.textContent = busy === "plan" ? "Thinking… " : workspaceOpen ? "Refine with AI " : "Pull & build ";
    $("#assistant-manual").disabled = Boolean(busy);
    $("#assistant-use-audience").disabled = !hasAud;
    $("#assistant-add-step").disabled = stepCount >= 5;
    $("#assistant-ai-step").disabled = Boolean(busy) || !canAI || stepCount >= 5 || !message.elements.subject.value.trim();
    $("#assistant-gen-b").disabled = Boolean(busy) || !canAI || !message.elements.subject.value.trim();
    $("#assistant-suggest-fields").disabled = Boolean(busy) || !canAI;
    $("#assistant-suggest-fields").textContent = busy === "suggest_fields" ? "✦ Analyzing…" : "✦ AI suggest fields";

    $("#assistant-ab-bar").hidden = !abOn;
    $("#pane-var-a").hidden = abOn && activeVariantTab === "B";
    $("#pane-var-b").hidden = !abOn || activeVariantTab !== "B";
    $("#tab-var-a").setAttribute("aria-selected", String(activeVariantTab === "A"));
    $("#tab-var-b").setAttribute("aria-selected", String(activeVariantTab === "B"));
    $("#preview-var-toggle").hidden = !abOn;
    $("#preview-var-toggle").textContent = "Showing " + (abOn ? previewVariant : "A");

    const anchorSub = message.elements.subject.value.trim();
    $("#assistant-anchor-summary").textContent = abOn
      ? `A/B Test (50/50) · A: “${anchorSub || "Untitled"}”`
      : (anchorSub ? `Subject: “${anchorSub}”` : "Sent at launch time");

    const canSaveSeg = audienceMode === "criteria" && (
      (criteria.filters?.niche?.length || 0) > 0 || (criteria.filters?.region?.length || 0) > 0
    );
    $("#assistant-save-segment").hidden = !canSaveSeg;

    $("#assistant-preview").textContent = busy === "preview" ? "Checking…" : quote ? "Refresh estimate" : "Check eligibility & cost";
    send.textContent = busy === "send" ? "Scheduling…" : catalog?.demo ? "Schedule demo campaign" : "Launch campaign";
    timing.elements.win_end.disabled = timing.elements.win_start.value === "";
    send.disabled = Boolean(busy) || !quote?.ready || !quote.eligible;

    updateCounters();
    renderInboxPreview();
  }

  function updateCounters() {
    const words = text => (text.trim() ? text.trim().split(/\s+/).length : 0);
    $("#count-subject-a").textContent = `${message.elements.subject.value.length} / 130`;
    $("#count-body-a").textContent = `${words(message.elements.body.value)} words`;
    $("#count-subject-b").textContent = `${message.elements.subject_b.value.length} / 130`;
    $("#count-body-b").textContent = `${words(message.elements.body_b.value)} words`;
  }

  function personalize(text, sample) {
    const rawName = (sample?.name || "").trim();
    const company = (sample?.company || "").trim();
    const hasName = rawName && rawName.toLowerCase() !== company.toLowerCase();
    const first = hasName ? rawName.split(/\s+/)[0] : "there";
    const business = catalog?.business || "Your team";
    const map = {
      first_name: first,
      full_name: hasName ? rawName : "there",
      title: (sample?.title || "").trim() || "team leader",
      company: company || "your team",
      niche: (sample?.niche || "").trim() || "your industry",
      sub_niche: (sample?.sub_niche || "").trim() || (sample?.niche || "").trim() || "your space",
      website: (sample?.website || "").trim() || "your website",
      headcount: (sample?.headcount || "").trim() || "your team",
      city: (sample?.city || "").trim() || "your area",
      state: (sample?.state || "").trim() || "your state",
      location: (sample?.location || "").trim() || "your area",
      business,
      owner: (sample?.owner || "").trim() || business,
    };
    const aliases = {
      first_name: "first_name", firstname: "first_name", "first name": "first_name", fname: "first_name",
      name: "first_name", contact_name: "first_name", "contact name": "first_name",
      lead_name: "first_name", "lead name": "first_name", prospect_name: "first_name", "prospect name": "first_name",
      recipient: "first_name", recipient_name: "first_name", "recipient name": "first_name",
      full_name: "full_name", fullname: "full_name", "full name": "full_name",
      company: "company", company_name: "company", "company name": "company",
      business_name: "company", "business name": "company", practice: "company",
      practice_name: "company", "practice name": "company", firm: "company",
      firm_name: "company", "firm name": "company", law_firm: "company", "law firm": "company",
      clinic: "company", clinic_name: "company", "clinic name": "company",
      office: "company", office_name: "company", "office name": "company",
      dental_office: "company", "dental office": "company", dental_practice: "company", "dental practice": "company",
      medspa: "company", med_spa: "company", "med spa": "company", studio: "company", agency: "company",
      organization: "company", org: "company",
      city: "city", state: "state", region: "state", location: "location", city_state: "location", "city, state": "location",
      niche: "niche", industry: "niche", specialty: "niche", vertical: "niche",
      sub_niche: "sub_niche", subniche: "sub_niche", "sub niche": "sub_niche", "sub-niche": "sub_niche",
      title: "title", job_title: "title", "job title": "title", role: "title",
      website: "website", url: "website", domain: "website",
      headcount: "headcount", team_size: "headcount", "team size": "headcount",
      business: "business", sender: "business", sender_name: "business", "sender name": "business",
      owner: "owner", account_owner: "owner", "account owner": "owner",
    };
    const resolveTag = (match, raw) => {
      if (raw.includes("|")) return match;
      const key = raw.trim().toLowerCase().replace(/\s+/g, " ");
      const canonical = aliases[key] || aliases[key.replace(/[\s-]+/g, "_")];
      return canonical && canonical in map ? map[canonical] : match;
    };
    return (text || "")
      .replace(/\{\{\s*([^{}\n]{1,48})\s*\}\}/g, resolveTag)
      .replace(/\[\s*([^\[\]\n]{2,40})\s*\]/g, resolveTag)
      .replace(/<\s*([A-Za-z][A-Za-z0-9 _-]{1,36})\s*>/g, resolveTag)
      .replace(/\{\s*([A-Za-z][A-Za-z0-9 _-]{1,36})\s*\}/g, resolveTag);
  }

  function renderInboxPreview() {
    const samples = audiencePreview?.samples || [];
    if (previewIndex >= samples.length) previewIndex = 0;
    const sample = samples[previewIndex] || {
      name: "Alex Morgan", company: "Sooner Dental", title: "Practice Owner",
      email: "alex@soonerdental.example", city: "Tulsa", state: "Oklahoma",
      location: "Tulsa, Oklahoma", niche: "Dentists & Dental Practices",
    };
    const dom = selectedDomain();
    const fromText = dom
      ? (dom.from_name ? `${dom.from_name} <${dom.from_email}>` : dom.from_email)
      : (catalog?.demo ? "demo@example.test" : "Connected email");
    const useB = abToggle.checked && previewVariant === "B";
    const rawSub = (useB && message.elements.subject_b.value.trim()) ? message.elements.subject_b.value : message.elements.subject.value;
    const rawBody = (useB && message.elements.body_b.value.trim()) ? message.elements.body_b.value : message.elements.body.value;

    $("#preview-from").textContent = fromText;
    $("#preview-to").textContent = sample.name ? `${sample.name} <${sample.email}>` : sample.email;
    $("#preview-subject").textContent = personalize(rawSub, sample) || "(No subject yet)";
    const renderedText = personalize(rawBody, sample) || "Write your email on the left or click “✦ AI suggest fields” to see the live personalized inbox preview.";
    const bodyEl = $("#preview-body");
    bodyEl.replaceChildren();
    for (const para of renderedText.split(/\n{2,}/)) {
      const p = node("p");
      const lines = para.split("\n");
      lines.forEach((line, idx) => {
        if (idx) p.append(document.createElement("br"));
        p.append(document.createTextNode(line));
      });
      bodyEl.append(p);
    }

    const sig = catalog?.signature || state?.signature || {
      name: "Mark Saffa",
      title: "Co-Founder, GD Enhance",
      phone: "918.779.8971",
      extra_line: "",
      mailing_address: "[GD Enhance mailing address]",
      banner_alt: "GD Enhance — 5 billion YouTube views, 20 million Instagram and Facebook views, and 60,000+ leads generated",
      banner_url: "/api/signature/banner",
      include_banner: true,
      include_in_campaigns: true,
    };
    const sigEl = $("#preview-signature");
    if (sigEl) {
      sigEl.replaceChildren();
      if (sig.include_in_campaigns !== false) {
        const subLines = [sig.title, sig.phone, sig.extra_line].filter(Boolean);
        if (sig.name || subLines.length) {
          const p = node("p", undefined, "studio-preview-sig-lines");
          if (sig.name) {
            p.append(node("strong", sig.name));
            if (subLines.length) p.append(document.createElement("br"));
          }
          subLines.forEach((line, idx) => {
            if (idx) p.append(document.createElement("br"));
            p.append(document.createTextNode(line));
          });
          sigEl.append(p);
        }
        if (sig.include_banner !== false && sig.banner_url) {
          const img = document.createElement("img");
          img.src = sig.banner_url;
          img.alt = sig.banner_alt || "GD Enhance banner";
          img.className = "studio-preview-banner";
          sigEl.append(img);
        }
      }
    }

    const footerEl = $("#preview-footer");
    if (footerEl) {
      footerEl.replaceChildren();
      const addr = (sig.mailing_address || "").trim() || "[GD Enhance mailing address]";
      const p1 = node("p");
      p1.append(document.createTextNode("Promotional email from GD Enhance"), document.createElement("br"), document.createTextNode(addr));
      const p2 = node("p");
      p2.append(
        node("strong", "Link or reply"),
        document.createElement("br"),
        document.createTextNode("To stop receiving marketing emails from GD Enhance, "),
        node("span", "unsubscribe here", "studio-preview-unsub"),
        document.createTextNode(" or reply to this email."),
      );
      footerEl.append(p1, p2);
    }

    $("#preview-prev").disabled = samples.length <= 1;
    $("#preview-next").disabled = samples.length <= 1;
  }

  document.addEventListener("gd:signature-updated", event => {
    if (catalog && event.detail) catalog.signature = event.detail;
    renderInboxPreview();
  });

  function insertTokenAtCursor(tokenStr) {
    const fallback = (abToggle.checked && activeVariantTab === "B") ? message.elements.body_b : message.elements.body;
    const target = (lastFocusedField && message.contains(lastFocusedField)) ? lastFocusedField : fallback;
    const start = target.selectionStart ?? target.value.length;
    const end = target.selectionEnd ?? target.value.length;
    target.value = target.value.slice(0, start) + tokenStr + target.value.slice(end);
    target.focus();
    target.setSelectionRange(start + tokenStr.length, start + tokenStr.length);
    invalidateDelivery();
  }

  function renderTokenBar() {
    const bar = $("#assistant-token-bar");
    const cov = audiencePreview?.field_coverage || {};
    const aiPicks = new Set([
      ...(audiencePreview?.suggested_fields || []),
      ...((aiFieldSuggestion?.recommended_fields || []).map(r => r.token)),
    ]);
    const items = fieldCatalog().filter(item => {
      if (activeTokenCat === "all") return true;
      if (activeTokenCat === "ai") return aiPicks.size ? aiPicks.has(item.token) : ["first_name", "company", "city", "niche"].includes(item.token);
      return item.category === activeTokenCat;
    });
    bar.replaceChildren(...items.map(item => {
      const isPick = aiPicks.has(item.token);
      const btn = node("button", undefined, "studio-chip-btn" + (isPick ? " is-ai-pick" : ""));
      btn.type = "button";
      btn.title = `Insert {${item.token}} (fallback: "${item.fallback}")`;
      btn.append(document.createTextNode((isPick ? "✦ " : "+ ") + item.label));
      if (item.token in cov && audiencePreview?.samples?.length) {
        btn.append(node("span", cov[item.token] + "%", "studio-chip-pct"));
      }
      btn.onclick = () => insertTokenAtCursor(`{${item.token}}`);
      return btn;
    }));
  }

  function renderCoverageBars() {
    const wrap = $("#assistant-rail-coverage");
    const bars = $("#assistant-rail-bars");
    const cov = audiencePreview?.field_coverage || {};
    const entries = fieldCatalog()
      .filter(f => f.token !== "business" && f.token !== "full_name" && cov[f.token] > 0)
      .sort((a, b) => (cov[b.token] || 0) - (cov[a.token] || 0))
      .slice(0, 5);
    wrap.hidden = !entries.length;
    if (!entries.length) return;
    bars.replaceChildren(...entries.map(item => {
      const pct = cov[item.token] || 0;
      const row = node("div", undefined, "studio-bar-row");
      const head = node("div", undefined, "studio-bar-head");
      head.append(node("span", item.label), node("span", pct + "%"));
      const track = node("div", undefined, "studio-bar-track");
      const fill = node("div", undefined, "studio-bar-fill");
      fill.style.width = pct + "%";
      track.append(fill);
      row.append(head, track);
      return row;
    }));
  }

  function renderAiFieldSuggestion() {
    const panel = $("#assistant-ai-fields-panel");
    if (!aiFieldSuggestion) {
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    $("#assistant-ai-field-cards").replaceChildren(...(aiFieldSuggestion.recommended_fields || []).map(rec => {
      const btn = node("button", undefined, "studio-ai-field-card");
      btn.type = "button";
      btn.append(node("strong", `+ {${rec.token}} · ${rec.label}`), node("span", rec.reason));
      btn.onclick = () => insertTokenAtCursor(`{${rec.token}}`);
      return btn;
    }));
    const rewrite = $("#assistant-ai-rewrite-preview");
    rewrite.replaceChildren(
      node("strong", "Subject: " + aiFieldSuggestion.suggested_subject),
      document.createTextNode(aiFieldSuggestion.suggested_body),
    );
    $("#assistant-ai-tips").replaceChildren(...(aiFieldSuggestion.tips || []).map(t => node("li", t)));
    renderTokenBar();
  }

  async function runStep(name, task) {
    if (busy) return;
    busy = name;
    showError();
    sync();
    try {
      await task();
    } catch (error) {
      showError(error.message);
      if (!$("#campaign-assistant").hidden) $("#assistant-error").focus();
    } finally {
      busy = "";
      sync();
    }
  }

  function populateFilterControls() {
    if (!catalog) return;
    const listSel = $("#af-list");
    listSel.replaceChildren(
      new Option("All CRM lists (entire database)", "0"),
      ...catalog.lists.map(item => new Option(`${item.name} (${count(item.emails)} emails)`, String(item.id))),
    );
    listSel.value = String(criteria.list_id || 0);

    const segSel = $("#assistant-segment-select");
    segSel.replaceChildren(
      new Option(catalog.segments.length ? "Choose a saved segment…" : "No saved segments yet", "0"),
      ...catalog.segments.map(item => new Option(item.name, String(item.id))),
    );
    segSel.value = String(segmentId || 0);

    const regSel = $("#af-region");
    const regOpts = [new Option("+ Add state or province…", "")];
    for (const grpLabel of ["United States", "Canada"]) {
      const grp = node("optgroup");
      grp.label = grpLabel;
      for (const item of (catalog.facets.region || []).filter(r => r.group === grpLabel)) {
        const suffix = item.count ? ` (${count(item.count)})` : "";
        grp.append(new Option(item.label + suffix, item.value));
      }
      regOpts.push(grp);
    }
    regSel.replaceChildren(...regOpts);

    const fillFacet = (selector, key, placeholder) => {
      const el = $(selector);
      if (!el) return;
      const items = (catalog.facets[key] || []).filter(item => item.value);
      el.replaceChildren(
        new Option(placeholder, ""),
        ...items.map(item => new Option(`${item.label}${item.count ? ` (${count(item.count)})` : ""}`, item.value)),
      );
    };
    fillFacet("#af-niche", "niche", "+ Add niche…");
    fillFacet("#af-subniche", "sub_niche", "+ Add sub-industry…");
    fillFacet("#af-headcount", "headcount", "+ Add team size…");
    fillFacet("#af-country", "country", "+ Add country…");
    fillFacet("#af-verification", "email_verification", "+ Add verification…");
    fillFacet("#af-outreach", "outreach_status", "+ Add outreach status…");
    fillFacet("#af-owner", "owner", "+ Add owner…");

    const stageSel = $("#af-stage");
    stageSel.replaceChildren(
      new Option("Any stage", ""),
      ...catalog.stages.map(item => new Option(item.label, item.value)),
    );
    stageSel.value = criteria.stage || "";
    $("#af-called").value = criteria.called || "";
    $("#af-q").value = criteria.q || "";
  }

  function renderFilterChips() {
    const wrap = $("#assistant-filter-chips");
    const chips = [];
    const addChip = (label, onRemove) => {
      const span = node("span", undefined, "studio-filter-chip");
      span.append(document.createTextNode(label));
      const btn = node("button", "×");
      btn.type = "button";
      btn.setAttribute("aria-label", "Remove " + label);
      btn.onclick = () => { onRemove(); onAudienceChanged(); };
      span.append(btn);
      chips.push(span);
    };

    if (criteria.list_id) {
      addChip("List: " + (listNameById(criteria.list_id) || `#${criteria.list_id}`), () => {
        criteria.list_id = 0;
        $("#af-list").value = "0";
      });
    }
    const labels = {
      region: "State", niche: "Niche", sub_niche: "Sub-industry", country: "Country",
      email_verification: "Email", outreach_status: "Status", owner: "Owner", headcount: "Team size",
    };
    for (const [key, values] of Object.entries(criteria.filters || {})) {
      for (const value of values) {
        addChip(`${labels[key] || key}: ${formatLabel(key, value)}`, () => {
          criteria.filters[key] = criteria.filters[key].filter(v => v !== value);
          if (!criteria.filters[key].length) delete criteria.filters[key];
        });
      }
    }
    if (criteria.stage) addChip("Stage: " + criteria.stage, () => { criteria.stage = ""; $("#af-stage").value = ""; });
    if (criteria.called) {
      addChip(criteria.called === "uncalled" ? "Not called" : "Called", () => {
        criteria.called = ""; $("#af-called").value = "";
      });
    }
    if (criteria.q.trim()) addChip("Search: " + criteria.q.trim(), () => { criteria.q = ""; $("#af-q").value = ""; });
    if (chips.length) {
      const clearBtn = node("button", "Clear all", "studio-chip-clear");
      clearBtn.type = "button";
      clearBtn.onclick = () => {
        criteria = emptyCriteria();
        populateFilterControls();
        onAudienceChanged();
      };
      chips.push(clearBtn);
    }
    wrap.replaceChildren(...chips);
  }

  function renderAudiencePreview(data) {
    audiencePreview = data;
    previewIndex = 0;
    const badge = $("#assistant-audience-badge");
    if (!data) {
      badge.textContent = "Choose a list or filter";
      badge.className = "studio-pill";
      $("#af-count-total").textContent = "—";
      $("#af-count-eligible").textContent = "—";
      $("#af-count-excluded").textContent = "—";
      $("#assistant-prospects-wrap").hidden = true;
      renderTokenBar();
      renderCoverageBars();
      sync();
      return;
    }
    badge.textContent = data.label;
    badge.className = data.eligible ? "studio-pill is-mint" : "studio-pill is-amber";
    $("#af-count-total").textContent = count(data.total);
    $("#af-count-eligible").textContent = count(data.eligible);
    $("#af-count-excluded").textContent = count(data.excluded);

    const tbody = $("#assistant-prospect-rows");
    const samples = data.samples || [];
    $("#assistant-prospects-wrap").hidden = !samples.length;
    $("#assistant-prospects-note").textContent = samples.length
      ? `Showing ${samples.length} of ${count(data.total)} matched emails. Click any row to preview personalization.`
      : "";
    tbody.replaceChildren(...samples.map((p, idx) => {
      const tr = node("tr", undefined, idx === previewIndex ? "is-selected" : "");
      const nameCell = node("td");
      nameCell.append(document.createTextNode(p.name || p.company || "—"));
      if (p.company && p.name && p.company !== p.name) nameCell.append(node("small", p.company + (p.title ? " · " + p.title : "")));
      else if (p.title) nameCell.append(node("small", p.title));
      const status = node("span", p.reason, "studio-status-tag" + (p.eligible ? " is-ready" : ""));
      const stCell = node("td");
      stCell.append(status);
      tr.append(nameCell, node("td", p.email), node("td", p.location || "—"), node("td", p.niche || "—"), stCell);
      tr.onclick = () => {
        previewIndex = idx;
        for (const row of tbody.children) row.classList.remove("is-selected");
        tr.classList.add("is-selected");
        renderInboxPreview();
      };
      return tr;
    }));
    renderTokenBar();
    renderCoverageBars();
    sync();
  }

  function refreshAudiencePreview(immediate = false) {
    clearTimeout(audienceTimer);
    const payload = audiencePayload();
    if (!payload) {
      renderAudiencePreview(null);
      return;
    }
    const run = async () => {
      const seq = ++audienceSeq;
      try {
        const result = await api(base + "/audience", payload);
        if (seq !== audienceSeq) return;
        renderAudiencePreview(result);
      } catch (error) {
        if (seq !== audienceSeq) return;
        showError(error.message);
      }
    };
    if (immediate) void run();
    else audienceTimer = setTimeout(run, 200);
  }

  function onAudienceChanged(immediate = true) {
    renderFilterChips();
    clearQuote();
    refreshAudiencePreview(immediate);
    sync();
  }

  function syncAudienceModePanels() {
    const modeSelBtn = $("#assistant-mode-selected");
    if (modeSelBtn) {
      modeSelBtn.hidden = !selectedProspectIds.length;
      if (selectedProspectIds.length) {
        modeSelBtn.textContent = `Selected (${count(selectedProspectIds.length)})`;
      }
    }
    for (const btn of $$("[data-aud-mode]")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.audMode === audienceMode));
    }
    const selPicker = $("#assistant-selected-picker");
    if (selPicker) selPicker.hidden = audienceMode !== "selected";
    const selSummary = $("#assistant-selected-summary");
    if (selSummary && selectedProspectIds.length) {
      selSummary.textContent = selectedAudienceLabel || `${count(selectedProspectIds.length)} selected prospects from Prospect List`;
    }
    $("#assistant-segment-picker").hidden = audienceMode !== "segment";
    $("#assistant-filter-panel").hidden = audienceMode !== "criteria";
  }

  function setAudienceMode(mode) {
    audienceMode = mode;
    syncAudienceModePanels();
    onAudienceChanged(true);
  }

  function renderDomainCards() {
    const list = $("#assistant-domain-list");
    if (!domains.length) {
      list.replaceChildren(node("div", "No sending domain added yet. Click “+ Connect domain” to set up your outreach domain.", "studio-empty-steps"));
      return;
    }
    if (!domains.some(d => d.id === selectedDomainId)) {
      selectedDomainId = (domains.find(d => d.is_default) || domains[0]).id;
    }
    list.replaceChildren(...domains.map(dom => {
      const selected = dom.id === selectedDomainId;
      const card = node("button", undefined, "studio-domain-card" + (selected ? " is-selected" : ""));
      card.type = "button";
      card.setAttribute("role", "radio");
      card.setAttribute("aria-checked", String(selected));
      const top = node("div", undefined, "studio-domain-top");
      const isSmtp = dom.checks && ("smtp" in dom.checks);
      const statusText = dom.status === "verified" ? (isSmtp ? "Connected" : "Verified") : dom.status === "demo" ? "Demo ready" : (isSmtp ? "Connect in Inbox" : "DNS pending");
      top.append(node("strong", dom.domain), node("span", statusText, dom.ready ? "studio-pill is-mint" : "studio-pill is-amber"));
      const fromLine = node("div",
        `From: ${dom.from_name ? dom.from_name + " <" + dom.from_email + ">" : dom.from_email} · Cap ${count(dom.daily_cap)}/day`,
        "studio-domain-meta");
      const checksWrap = node("div", undefined, "studio-dns-checks");
      const checkItems = isSmtp
        ? [["smtp", "SMTP Sending"], ["imap", "IMAP Inbox"]]
        : [["ses_verified", "SES"], ["dkim", "DKIM"], ["spf", "SPF"], ["dmarc", "DMARC"]];
      for (const [k, lbl] of checkItems) {
        const ok = Boolean(dom.checks?.[k] || dom.status === "demo");
        checksWrap.append(node("span", (ok ? "✓ " : "○ ") + lbl, "studio-dns-pill" + (ok ? " is-ok" : "")));
      }
      card.append(top, fromLine, checksWrap);
      card.onclick = () => {
        selectedDomainId = dom.id;
        clearQuote();
        renderDomainCards();
        sync();
      };
      return card;
    }));
  }

  function renderDomainManager() {
    const container = $("#domain-manager-list");
    if (!domains.length) {
      container.replaceChildren(node("p", "No domains connected yet. Add one above to generate your DNS records.", "studio-muted"));
      return;
    }
    container.replaceChildren(...domains.map(dom => {
      const card = node("div", undefined, "studio-domain-entry");
      const head = node("div", undefined, "studio-card-head");
      const titleWrap = node("div");
      titleWrap.append(
        node("strong", dom.domain + (dom.is_default ? " (Default)" : "")),
        node("div", `From: ${dom.from_name ? dom.from_name + " <" + dom.from_email + ">" : dom.from_email} · Cap: ${count(dom.daily_cap)}/day`, "studio-domain-meta"),
      );
      const actions = node("div", undefined, "studio-head-actions");
      const verifyBtn = node("button", "Check DNS & SES", "studio-ghost-btn");
      verifyBtn.type = "button";
      verifyBtn.onclick = async () => {
        verifyBtn.disabled = true;
        verifyBtn.textContent = "Checking…";
        showDomainNotice();
        try {
          const res = await api(base + "/domains/verify", {id: dom.id});
          domains = res.domains;
          renderDomainCards();
          renderDomainManager();
          showDomainNotice(res.domain.detail || "Domain status updated.", !res.domain.ready);
          sync();
        } catch (err) {
          showDomainNotice(err.message, true);
        } finally {
          verifyBtn.disabled = false;
          verifyBtn.textContent = "Check DNS & SES";
        }
      };
      const delBtn = node("button", "Remove", "studio-ghost-btn danger-text");
      delBtn.type = "button";
      delBtn.onclick = async () => {
        try {
          const res = await api(base + "/domains/delete", {id: dom.id});
          domains = res.domains;
          renderDomainCards();
          renderDomainManager();
          showDomainNotice("Domain removed.");
          sync();
        } catch (err) {
          showDomainNotice(err.message, true);
        }
      };
      actions.append(verifyBtn, delBtn);
      head.append(titleWrap, actions);

      const note = node("p", dom.detail || "Publish the DNS records below in your domain host, then click Check DNS & SES.", "studio-muted");
      note.style.margin = "0";
      note.style.fontSize = ".79rem";

      const tblWrap = node("div", undefined, "table-wrap");
      const tbl = node("table", undefined, "studio-dns-table");
      tbl.innerHTML = "<thead><tr><th>Record</th><th>Type</th><th>Host / Name</th><th>Value</th><th></th></tr></thead>";
      const tb = node("tbody");
      for (const rec of (dom.dns_records || [])) {
        const tr = node("tr");
        const hostTd = node("td");
        hostTd.append(node("code", rec.host));
        const valTd = node("td");
        valTd.append(node("code", rec.value));
        const copyTd = node("td");
        const copyBtn = node("button", "Copy", "studio-mini-btn");
        copyBtn.type = "button";
        copyBtn.onclick = () => {
          navigator.clipboard?.writeText(rec.value).then(() => {
            copyBtn.textContent = "Copied";
            setTimeout(() => { copyBtn.textContent = "Copy"; }, 1400);
          });
        };
        copyTd.append(copyBtn);
        tr.append(node("td", rec.purpose), node("td", rec.type), hostTd, valTd, copyTd);
        tb.append(tr);
      }
      tbl.append(tb);
      tblWrap.append(tbl);
      card.append(head, note, tblWrap);
      return card;
    }));
  }

  function openDomainModal() {
    showDomainNotice();
    renderDomainManager();
    if (!domainDialog.open) domainDialog.showModal();
  }

  function relabelSteps() {
    [...steps.children].forEach((step, index) => {
      $(".studio-step-label", step).textContent = `Follow-up ${index + 1}`;
      $(".studio-node-dot", step).textContent = String(index + 2);
    });
  }

  function addStep(values = {}) {
    if (steps.childElementCount >= 5) return null;
    const last = steps.lastElementChild;
    const prevHours = last ? Number($("[data-step-hours]", last).value) : 0;
    const initialHours = values.hours ?? Math.min(prevHours + 72, 1440);

    const card = node("div", undefined, "studio-step-card");
    const top = node("div", undefined, "studio-step-top");
    const title = node("div", undefined, "studio-step-title");
    title.append(node("span", String(steps.childElementCount + 2), "studio-node-dot"), node("span", "Follow-up", "studio-step-label"));

    const removeBtn = node("button", "Remove", "studio-ghost-btn danger-text");
    removeBtn.type = "button";
    removeBtn.onclick = () => { card.remove(); relabelSteps(); invalidateDelivery(); };
    top.append(title, removeBtn);

    const delayBar = node("div", undefined, "studio-delay-bar");
    delayBar.append(document.createTextNode("Send after:"));
    const hoursInput = node("input");
    hoursInput.type = "number";
    hoursInput.min = "1";
    hoursInput.max = "1440";
    hoursInput.step = "1";
    hoursInput.required = true;
    hoursInput.dataset.stepHours = "1";
    hoursInput.value = String(initialHours);
    delayBar.append(hoursInput, document.createTextNode("hours"));
    for (const [days, hrs] of [[1, 24], [3, 72], [5, 120], [7, 168]]) {
      const pbtn = node("button", `${days}d`, "studio-delay-preset");
      pbtn.type = "button";
      pbtn.onclick = () => {
        const basePrev = card.previousElementSibling ? Number($("[data-step-hours]", card.previousElementSibling).value) : 0;
        hoursInput.value = String(Math.min(basePrev + hrs, 1440));
        invalidateDelivery();
      };
      delayBar.append(pbtn);
    }

    const subjLabel = node("label");
    subjLabel.append(document.createTextNode("Subject (optional — reuses initial subject if blank)"));
    const subjInput = node("input");
    subjInput.maxLength = 130;
    subjInput.dataset.stepSubject = "1";
    subjInput.placeholder = "Quick follow-up…";
    subjInput.value = values.subject || "";
    subjLabel.append(subjInput);

    const bodyLabel = node("label");
    bodyLabel.append(document.createTextNode("Follow-up message"));
    const bodyInput = node("textarea");
    bodyInput.rows = 4;
    bodyInput.maxLength = 12000;
    bodyInput.required = true;
    bodyInput.dataset.stepBody = "1";
    bodyInput.placeholder = "Hi {first_name}, wanted to float this back to the top for {company}…";
    bodyInput.value = values.body || "";
    bodyLabel.append(bodyInput);

    for (const el of [hoursInput, subjInput, bodyInput]) {
      el.addEventListener("input", invalidateDelivery);
      el.addEventListener("focus", () => { lastFocusedField = el; });
    }

    card.append(top, delayBar, subjLabel, bodyLabel);
    steps.append(card);
    relabelSteps();
    invalidateDelivery();
    return card;
  }

  function draftPayload() {
    const payload = {
      name: message.elements.name.value,
      subject: message.elements.subject.value,
      body: message.elements.body.value,
      steps: [...steps.children].map(item => ({
        hours: Number($("[data-step-hours]", item).value),
        subject: $("[data-step-subject]", item).value,
        body: $("[data-step-body]", item).value,
      })),
    };
    if (abToggle.checked) {
      payload.ab_enabled = true;
      payload.variant_b = {
        subject: message.elements.subject_b.value,
        body: message.elements.body_b.value,
      };
    }
    return payload;
  }

  function fillDraft(draft) {
    if (!draft) return;
    if (draft.name !== undefined) message.elements.name.value = draft.name;
    if (draft.subject !== undefined) message.elements.subject.value = draft.subject;
    if (draft.body !== undefined) message.elements.body.value = draft.body;
    if (draft.variant_b && (draft.variant_b.subject || draft.variant_b.body)) {
      abToggle.checked = true;
      message.elements.subject_b.value = draft.variant_b.subject || "";
      message.elements.body_b.value = draft.variant_b.body || "";
    }
    steps.replaceChildren();
    (draft.steps || []).forEach(addStep);
  }

  function updateCatalog(data) {
    catalog = data;
    domains = data.domains || [];
    attachments = data.attachments || [];
    if (!selectedDomainId && domains.length) {
      selectedDomainId = (domains.find(d => d.is_default) || domains[0]).id;
    }
    populateFilterControls();
    renderFilterChips();
    renderDomainCards();
    renderTokenBar();
    renderAttachmentBar();
    renderAttachLibrary();
    renderTemplateBanner();

    const conn = $("#assistant-connection");
    conn.textContent = data.demo ? "Demo · Simulated sends" :
      data.claude ? "Claude AI online" : "Add ANTHROPIC_API_KEY";
    conn.dataset.ready = String(data.demo || data.claude);

    const firstList = data.lists[0]?.name || "GD Enhanced Prospect";
    const suggestions = [
      ["Oklahoma from list", `From the list "${firstList}", pull all emails in Oklahoma and build a campaign around that.`],
      ["A/B test + follow-up", `Pull prospects from "${firstList}" and build an A/B tested email campaign with 1 follow-up.`],
      ["Uncalled verified", `Pull uncalled prospects with verified emails from "${firstList}" and draft a personalized intro.`],
    ];
    $("#assistant-examples").replaceChildren(...suggestions.map(([label, prompt]) => {
      const button = node("button", label);
      button.type = "button";
      button.onclick = () => {
        request.value = prompt.slice(0, request.maxLength);
        request.focus();
      };
      return button;
    }));
    sync();
  }

  function ensureCatalog(force = false) {
    if (catalog && !force) return Promise.resolve(catalog);
    if (catalogPromise) return catalogPromise;
    catalogPromise = api(endpoint).then(data => {
      updateCatalog(data);
      return data;
    }).catch(error => {
      $("#assistant-connection").textContent = "Retry catalog";
      showError(error.message);
      return null;
    }).finally(() => { catalogPromise = null; });
    return catalogPromise;
  }

  function loadCatalog(page) {
    if (page !== "campaigns" || location.hash !== "#campaigns/assistant") return;
    void ensureCatalog(true);
  }

  function applyPlan(result, prompt) {
    prompts.push(prompt);
    if (prompts.length > 2) prompts.shift();
    const hadWorkspace = workspaceOpen;
    workspaceOpen = true;
    clearQuote();

    let audienceChanged = false;
    if (Array.isArray(result.prospect_ids) && result.prospect_ids.length) {
      audienceMode = "selected";
      selectedProspectIds = [...result.prospect_ids];
      selectedAudienceLabel = result.audience_label || result.preview?.label || selectedAudienceLabel;
      segmentId = 0;
      syncAudienceModePanels();
      audienceConfirmed = true;
      audienceChanged = true;
    } else if (result.criteria) {
      audienceMode = "criteria";
      criteria = cloneCriteria(result.criteria);
      segmentId = 0;
      populateFilterControls();
      syncAudienceModePanels();
      renderFilterChips();
      audienceConfirmed = true;
      audienceChanged = true;
    } else if (result.audience) {
      const [kind, rawId] = result.audience.key.split(":");
      if (kind === "segment") {
        audienceMode = "segment";
        segmentId = Number(rawId);
        criteria = emptyCriteria();
        populateFilterControls();
        syncAudienceModePanels();
      } else {
        audienceMode = "criteria";
        criteria = {...emptyCriteria(), list_id: Number(rawId)};
        segmentId = 0;
        populateFilterControls();
        syncAudienceModePanels();
        renderFilterChips();
      }
      audienceConfirmed = true;
      audienceChanged = true;
    }

    if (result.preview) renderAudiencePreview(result.preview);
    else if (audienceChanged) refreshAudiencePreview(true);

    if (result.draft) fillDraft(result.draft);
    templateMatch = result.template_match || null;
    renderTemplateBanner();

    if (!hadWorkspace || audienceChanged) activeStage = "audience";
    else if (result.template_match?.matched || result.template_match?.fallback_created) activeStage = "message";

    $("#assistant-last-request").textContent = `“${prompt}”`;
    $("#assistant-reply").textContent = result.question || result.summary || (
      result.preview
        ? `Pulled ${count(result.preview.eligible)} eligible emails (${result.preview.label}). Inspect your audience or continue straight to Email & A/B Studio.`
        : "Studio ready. Choose your CRM filters below, then compose and A/B test your email."
    );
    $("#assistant-conversation").hidden = false;
    request.value = "";
    request.placeholder = "Refine filters (e.g. “also include Texas”), rewrite copy, or ask Claude to add a follow-up…";
    sync();
  }

  async function previewDelivery() {
    const aud = audiencePayload();
    if (!aud) throw new Error("Choose a list, saved segment, or prospect filter in Step 01 first.");
    const starts = timing.elements.starts.value;
    const dom = selectedDomain();
    const fromHour = timing.elements.win_start.value;
    const window = {
      start: Number(fromHour),
      end: fromHour === "" ? 24 : Number(timing.elements.win_end.value),
      days: timing.elements.weekdays_only.checked ? [0, 1, 2, 3, 4] : [0, 1, 2, 3, 4, 5, 6],
      timezone: state?.timezone || "America/Chicago",
      daily_limit: 0,
    };
    const draft = {
      ...draftPayload(),
      ...aud,
      domain_id: dom ? dom.id : 0,
      starts: starts ? new Date(starts).toISOString() : "",
      window,
    };
    const result = await api(base + "/preview", draft);
    const abText = result.ab_enabled
      ? `50/50 · A: ${count(result.variant_split.a)} · B: ${count(result.variant_split.b)}`
      : "Single version";
    const domLabel = result.sender
      ? `${result.sender.from_email} (${result.sender.status})`
      : (catalog?.demo ? "demo@example.test" : "Default SES sender");
    const facts = [
      ["Eligible recipients", count(result.eligible)],
      ["Excluded email contacts", count(result.excluded)],
      ["A/B split", abText],
      ["Total planned sends", count(result.planned)],
      ["Estimated SES cost", money.format(result.price_usd)],
      ["Sending domain", domLabel],
      ["Tracking", trackingLabel()],
      ["24-hour sending cap", result.daily_cap ? count(result.daily_cap) : "Unavailable"],
      ["Earliest send", new Date(result.starts * 1000).toLocaleString()],
    ];
    $("#assistant-facts").replaceChildren(...facts.map(([name, value]) => {
      const item = node("div");
      const dd = node("dd", value);
      if (name === "Tracking") dd.id = "assistant-tracking-fact";
      item.append(node("dt", name), dd);
      return item;
    }));
    const deliveryMsg = !result.eligible
      ? "This audience has no available email addresses. Suppressed addresses are excluded."
      : !result.ready
        ? result.detail
        : catalog?.demo
          ? "Demo mode: sends are simulated cleanly without contacting recipients."
          : "Ready to queue at the selected start time.";
    $("#assistant-delivery").textContent = deliveryMsg;
    $("#assistant-delivery").hidden = !deliveryMsg;
    $("#assistant-delivery").dataset.error = String(!result.ready || !result.eligible);
    quote = {...result, draft};
  }

  // Per-campaign tracking choice. ``{}`` (both on) means "use the workspace defaults", as the API expects.
  function trackingChoice() {
    const opens = timing.elements.track_opens.checked, clicks = timing.elements.track_clicks.checked;
    return {opens, clicks, payload: opens && clicks ? {} : {opens, clicks}};
  }

  function trackingLabel() {
    const {opens, clicks} = trackingChoice();
    return opens && clicks ? "Opens and link clicks" : opens ? "Opens only" : clicks ? "Link clicks only" : "Off";
  }

  function triggerDeliveryReview() {
    clearQuote();
    void runStep("preview", previewDelivery).then(() => {
      if (!$("#campaign-assistant").hidden && $("#assistant-error").hidden && quote) {
        $("#assistant-quote").focus();
      }
    });
  }

  // Hero & Prompt events
  promptForm.addEventListener("submit", event => {
    event.preventDefault();
    const prompt = request.value.trim();
    if (!prompt || scheduled) return;
    void runStep("plan", async () => {
      await ensureCatalog();
      const payload = {
        prompt,
        context: prompts.join("\n").slice(-4400),
        attachment_ids: attachments.filter(a => a.enabled).map(a => a.id),
      };
      if (audienceMode === "selected" && selectedProspectIds.length) {
        payload.prospect_ids = [...selectedProspectIds];
        payload.audience_label = selectedAudienceLabel;
      } else if (audienceMode === "segment" && segmentId) {
        payload.audience = "segment:" + segmentId;
      } else if (audienceMode === "criteria" && hasCriteria(criteria)) {
        payload.criteria = cloneCriteria(criteria);
        if (criteria.list_id && !Object.keys(criteria.filters).length) payload.audience = "list:" + criteria.list_id;
      }
      if (message.elements.name.value.trim() && message.elements.subject.value.trim() && message.elements.body.value.trim()) {
        payload.draft = draftPayload();
      }
      const result = await api(endpoint, payload);
      applyPlan(result, prompt);
    });
  });

  request.addEventListener("keydown", event => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      promptForm.requestSubmit(plan);
    }
  });

  $("#assistant-manual").addEventListener("click", () => {
    void ensureCatalog();
    showError();
    setStage("audience");
  });

  // Stage navigation (top bar, rail, back buttons)
  for (const tab of $$("[data-stage-tab]")) {
    tab.addEventListener("click", () => setStage(tab.dataset.stageTab, {autoPreview: tab.dataset.stageTab === "delivery"}));
  }
  for (const btn of $$("[data-jump]")) {
    btn.addEventListener("click", () => setStage(btn.dataset.jump, {autoPreview: btn.dataset.jump === "delivery"}));
  }
  for (const btn of $$("[data-back-stage]")) {
    btn.addEventListener("click", () => setStage(btn.dataset.backStage));
  }

  // Audience filters
  for (const btn of $$("[data-aud-mode]")) {
    btn.addEventListener("click", () => setAudienceMode(btn.dataset.audMode));
  }
  $("#assistant-selected-clear")?.addEventListener("click", () => {
    selectedProspectIds = [];
    selectedAudienceLabel = "";
    setAudienceMode("criteria");
  });
  $("#assistant-segment-select").addEventListener("change", e => {
    segmentId = Number(e.target.value || 0);
    onAudienceChanged(true);
  });
  $("#af-list").addEventListener("change", e => {
    criteria.list_id = Number(e.target.value || 0);
    onAudienceChanged(true);
  });
  const bindMultiFacet = (selector, key) => {
    const el = $(selector);
    if (!el) return;
    el.addEventListener("change", e => {
      const val = e.target.value;
      if (!val) return;
      criteria.filters[key] = criteria.filters[key] || [];
      if (!criteria.filters[key].includes(val)) criteria.filters[key].push(val);
      e.target.value = "";
      onAudienceChanged(true);
    });
  };
  bindMultiFacet("#af-region", "region");
  bindMultiFacet("#af-niche", "niche");
  bindMultiFacet("#af-subniche", "sub_niche");
  bindMultiFacet("#af-headcount", "headcount");
  bindMultiFacet("#af-country", "country");
  bindMultiFacet("#af-verification", "email_verification");
  bindMultiFacet("#af-outreach", "outreach_status");
  bindMultiFacet("#af-owner", "owner");

  $("#af-stage").addEventListener("change", e => { criteria.stage = e.target.value; onAudienceChanged(true); });
  $("#af-called").addEventListener("change", e => { criteria.called = e.target.value; onAudienceChanged(true); });
  $("#af-q").addEventListener("input", e => { criteria.q = e.target.value; onAudienceChanged(false); });

  $("#assistant-save-segment").addEventListener("click", () => {
    const suggested = audiencePreview?.label || "Custom audience";
    const name = window.prompt("Save this dynamic filter as a reusable segment:", suggested);
    if (!name || !name.trim()) return;
    void runStep("save-segment", async () => {
      await api("/api/segments", {name: name.trim(), criteria: cloneCriteria(criteria)});
      await ensureCatalog(true);
      document.dispatchEvent(new CustomEvent("gd:segments-updated"));
    });
  });

  $("#assistant-use-audience").addEventListener("click", () => {
    audienceConfirmed = true;
    if (!message.elements.name.value.trim() && audiencePreview?.label) {
      message.elements.name.value = (audiencePreview.label + " campaign").slice(0, 100);
    }
    setStage("message", {scroll: true});
  });

  // Email Studio, Personalization Tray, AI Field Suggestions & A/B Lab
  for (const catBtn of $$("[data-token-cat]")) {
    catBtn.addEventListener("click", () => {
      activeTokenCat = catBtn.dataset.tokenCat;
      for (const b of $$("[data-token-cat]")) b.setAttribute("aria-pressed", String(b === catBtn));
      renderTokenBar();
    });
  }

  $("#assistant-suggest-fields").addEventListener("click", () => {
    void runStep("suggest_fields", async () => {
      await ensureCatalog();
      const res = await api(endpoint, {
        mode: "suggest_fields",
        subject: message.elements.subject.value,
        body: message.elements.body.value,
        audience_label: audiencePreview?.label || "",
        field_coverage: audiencePreview?.field_coverage || {},
      });
      aiFieldSuggestion = res;
      renderAiFieldSuggestion();
    });
  });

  $("#assistant-apply-ai-fields").addEventListener("click", () => {
    if (!aiFieldSuggestion) return;
    if (abToggle.checked && activeVariantTab === "B") {
      message.elements.subject_b.value = aiFieldSuggestion.suggested_subject || "";
      message.elements.body_b.value = aiFieldSuggestion.suggested_body || "";
    } else {
      message.elements.subject.value = aiFieldSuggestion.suggested_subject || "";
      message.elements.body.value = aiFieldSuggestion.suggested_body || "";
    }
    invalidateDelivery();
  });

  $("#assistant-close-ai-fields").addEventListener("click", () => {
    aiFieldSuggestion = null;
    renderAiFieldSuggestion();
  });

  abToggle.addEventListener("change", () => {
    if (!abToggle.checked) {
      activeVariantTab = "A";
      previewVariant = "A";
    }
    invalidateDelivery();
  });
  for (const tab of $$("[data-variant-tab]")) {
    tab.addEventListener("click", () => {
      activeVariantTab = tab.dataset.variantTab;
      previewVariant = activeVariantTab;
      sync();
    });
  }
  for (const input of [message.elements.name, message.elements.subject, message.elements.body,
    message.elements.subject_b, message.elements.body_b]) {
    input.addEventListener("input", invalidateDelivery);
    input.addEventListener("focus", () => { lastFocusedField = input; });
  }

  $("#assistant-gen-b").addEventListener("click", () => {
    void runStep("variant_b", async () => {
      const res = await api(endpoint, {
        mode: "variant_b",
        subject: message.elements.subject.value,
        body: message.elements.body.value,
      });
      abToggle.checked = true;
      message.elements.subject_b.value = res.variant_b.subject || "";
      message.elements.body_b.value = res.variant_b.body || "";
      activeVariantTab = "B";
      previewVariant = "B";
      invalidateDelivery();
    });
  });

  $("#preview-var-toggle").addEventListener("click", () => {
    previewVariant = previewVariant === "A" ? "B" : "A";
    sync();
  });
  $("#preview-prev").addEventListener("click", () => {
    const n = audiencePreview?.samples?.length || 0;
    if (!n) return;
    previewIndex = (previewIndex - 1 + n) % n;
    renderInboxPreview();
  });
  $("#preview-next").addEventListener("click", () => {
    const n = audiencePreview?.samples?.length || 0;
    if (!n) return;
    previewIndex = (previewIndex + 1) % n;
    renderInboxPreview();
  });

  message.addEventListener("submit", event => {
    event.preventDefault();
    if (!message.elements.name.value.trim() || !message.elements.subject.value.trim() || !message.elements.body.value.trim()) {
      showError("Enter a campaign name, subject line, and email body before continuing.");
      return;
    }
    if (abToggle.checked && !message.elements.subject_b.value.trim() && !message.elements.body_b.value.trim()) {
      showError("Enter an alternate subject or message for Variant B (or click ✦ Generate Variant B).");
      activeVariantTab = "B";
      sync();
      return;
    }
    showError();
    messageConfirmed = true;
    setStage("followups", {scroll: true});
  });

  // Follow-ups
  $("#assistant-add-step").addEventListener("click", () => {
    const card = addStep();
    if (card) $("[data-step-subject]", card).focus();
  });
  $("#assistant-ai-step").addEventListener("click", () => {
    void runStep("followup", async () => {
      const res = await api(endpoint, {
        mode: "followup",
        subject: message.elements.subject.value,
        body: message.elements.body.value,
        step_index: steps.childElementCount,
      });
      addStep(res.step);
    });
  });
  $("#assistant-to-launch").addEventListener("click", () => {
    followupsConfirmed = true;
    setStage("delivery", {scroll: true, autoPreview: true});
  });

  // Template Docs & Google Docs Attachments
  $("#assistant-attach-btn")?.addEventListener("click", () => openAttachModal("gdoc"));
  $("#assistant-templates-open")?.addEventListener("click", () => openAttachModal("gdoc"));
  $("#assistant-manage-templates-inline")?.addEventListener("click", () => openAttachModal("gdoc"));
  for (const btn of $$("[data-attach-tab]")) {
    btn.addEventListener("click", () => setAttachTab(btn.dataset.attachTab));
  }

  $("#attach-file-input")?.addEventListener("change", e => {
    const file = e.target.files?.[0];
    const lbl = $("#attach-file-chosen");
    if (lbl) lbl.textContent = file ? `Selected: ${file.name} (${Math.max(1, Math.round(file.size / 1024))} KB)` : "Google Docs downloaded as Word (.docx) or plain text (.txt) work immediately.";
  });

  attachGdocForm?.addEventListener("submit", async event => {
    event.preventDefault();
    const btn = $("#attach-gdoc-submit");
    btn.disabled = true;
    btn.textContent = "Reading Google Doc…";
    showAttachNotice();
    try {
      const res = await api(base + "/attachments/google-doc", {
        url: attachGdocForm.elements.url.value.trim(),
        name: attachGdocForm.elements.name.value.trim(),
      });
      attachments = res.attachments || [];
      attachGdocForm.reset();
      renderAttachmentBar();
      renderAttachLibrary();
      renderTemplateBanner();
      const att = res.attachment;
      const niches = att?.detected_niches?.length ? ` Detected niches: ${att.detected_niches.join(", ")}.` : " Claude will read the full document text when classifying leads.";
      showAttachNotice(`Attached “${att?.name || "Google Doc"}”.${niches}`);
    } catch (err) {
      showAttachNotice(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Read & attach Google Doc";
    }
  });

  attachFileForm?.addEventListener("submit", async event => {
    event.preventDefault();
    const fileInput = $("#attach-file-input");
    const file = fileInput?.files?.[0];
    if (!file) {
      showAttachNotice("Choose a .docx, .txt, .md, .html, or .pdf file first.", true);
      return;
    }
    const btn = $("#attach-file-submit");
    btn.disabled = true;
    btn.textContent = "Uploading & parsing…";
    showAttachNotice();
    try {
      const b64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => {
          const dataUrl = String(reader.result || "");
          const idx = dataUrl.indexOf(",");
          resolve(idx >= 0 ? dataUrl.slice(idx + 1) : dataUrl);
        };
        reader.onerror = () => reject(new Error("Could not read that file."));
        reader.readAsDataURL(file);
      });
      const res = await api(base + "/attachments/upload", {
        source_type: "file",
        name: file.name,
        mime_type: file.type || "application/octet-stream",
        content_base64: b64,
      });
      attachments = res.attachments || [];
      attachFileForm.reset();
      const lbl = $("#attach-file-chosen");
      if (lbl) lbl.textContent = "Google Docs downloaded as Word (.docx) or plain text (.txt) work immediately.";
      renderAttachmentBar();
      renderAttachLibrary();
      renderTemplateBanner();
      const att = res.attachment;
      const niches = att?.detected_niches?.length ? ` Detected niches: ${att.detected_niches.join(", ")}.` : " Claude will read the full document text when classifying leads.";
      showAttachNotice(`Attached “${att?.name || file.name}”.${niches}`);
    } catch (err) {
      showAttachNotice(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Upload & parse templates";
    }
  });

  attachPasteForm?.addEventListener("submit", async event => {
    event.preventDefault();
    const btn = $("#attach-paste-submit");
    btn.disabled = true;
    btn.textContent = "Saving…";
    showAttachNotice();
    try {
      const res = await api(base + "/attachments/upload", {
        source_type: "paste",
        name: attachPasteForm.elements.name.value.trim(),
        text: attachPasteForm.elements.text.value,
      });
      attachments = res.attachments || [];
      attachPasteForm.reset();
      renderAttachmentBar();
      renderAttachLibrary();
      renderTemplateBanner();
      const att = res.attachment;
      const niches = att?.detected_niches?.length ? ` Detected niches: ${att.detected_niches.join(", ")}.` : "";
      showAttachNotice(`Saved “${att?.name || "Template doc"}”.${niches}`);
    } catch (err) {
      showAttachNotice(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Save template doc";
    }
  });

  $("#assistant-save-as-template")?.addEventListener("click", async () => {
    const subj = message.elements.subject.value.trim();
    const body = message.elements.body.value.trim();
    if (!subj || !body) {
      showError("Add a subject and body before saving to your template library.");
      return;
    }
    const defaultNiche = templateMatch?.detected_niche || audiencePreview?.label || "Custom Niche";
    const nicheName = window.prompt("Save this email as a reusable niche template under what niche name?", defaultNiche);
    if (!nicheName || !nicheName.trim()) return;
    const cleanNiche = nicheName.trim();
    const parts = [`## ${cleanNiche}`, `Subject: ${subj}`, body];
    if (abToggle.checked && (message.elements.subject_b.value.trim() || message.elements.body_b.value.trim())) {
      parts.push("", "Variant B", `Subject: ${message.elements.subject_b.value.trim() || subj}`, message.elements.body_b.value.trim() || body);
    }
    [...steps.children].forEach((item, idx) => {
      const fSub = $("[data-step-subject]", item).value.trim();
      const fBody = $("[data-step-body]", item).value.trim();
      if (fBody) parts.push("", `Follow-up ${idx + 1}`, `Subject: ${fSub || "Re: " + subj}`, fBody);
    });
    try {
      const res = await api(base + "/attachments/upload", {
        source_type: "paste",
        name: `${cleanNiche} Template`,
        text: parts.join("\n"),
      });
      attachments = res.attachments || [];
      templateMatch = {
        ...(templateMatch || {}),
        matched: true,
        fallback_created: false,
        attachment_id: res.attachment?.id,
        attachment_name: res.attachment?.name || `${cleanNiche} Template`,
        niche: cleanNiche,
      };
      renderAttachmentBar();
      renderAttachLibrary();
      renderTemplateBanner();
    } catch (err) {
      showError(err.message);
    }
  });

  // Domain Setup & Launch
  $("#assistant-domains-open").addEventListener("click", openDomainModal);
  $("#assistant-add-domain-inline").addEventListener("click", openDomainModal);
  domainForm.elements.domain.addEventListener("input", () => {
    const d = domainForm.elements.domain.value.trim().toLowerCase();
    if (d && !domainForm.elements.mail_from.value.trim()) domainForm.elements.mail_from.placeholder = "mail." + d;
    if (d && !domainForm.elements.from_email.value.trim()) domainForm.elements.from_email.placeholder = "hello@" + d;
  });
  domainForm.addEventListener("submit", async event => {
    event.preventDefault();
    const btn = $("#domain-save-btn");
    btn.disabled = true;
    btn.textContent = "Saving…";
    showDomainNotice();
    try {
      const res = await api(base + "/domains/save", {
        domain: domainForm.elements.domain.value,
        from_email: domainForm.elements.from_email.value,
        from_name: domainForm.elements.from_name.value,
        reply_to: domainForm.elements.reply_to.value,
        mail_from: domainForm.elements.mail_from.value,
        daily_cap: Number(domainForm.elements.daily_cap.value || 100),
        is_default: domainForm.elements.is_default.checked,
      });
      domains = res.domains;
      selectedDomainId = res.domain.id;
      domainForm.reset();
      domainForm.elements.daily_cap.value = "100";
      domainForm.elements.is_default.checked = true;
      renderDomainCards();
      renderDomainManager();
      showDomainNotice(res.domain.detail || `Saved ${res.domain.domain}. Publish the DNS records below and click Check DNS & SES.`);
      clearQuote();
      sync();
    } catch (err) {
      showDomainNotice(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Save & generate DNS records";
    }
  });

  timing.addEventListener("input", event => {
    // Tracking only changes what is recorded, not the estimate: keep the review and update the line shown.
    if (event.target.name === "track_opens" || event.target.name === "track_clicks") {
      const fact = $("#assistant-tracking-fact");
      if (fact) fact.textContent = trackingLabel();
      return;
    }
    invalidateDelivery();
  });
  timing.addEventListener("submit", event => {
    event.preventDefault();
    triggerDeliveryReview();
  });
  send.addEventListener("click", () => {
    if (send.disabled) return;
    void runStep("send", async () => {
      requestId ??= crypto.randomUUID();
      const {draft, eligible, audience_key, daily_cap} = quote;
      const tracking = trackingChoice();
      const result = await api(base + "/schedule", {
        ...draft, eligible, audience_key, daily_cap, confirmed: true, request_id: requestId, tracking: tracking.payload,
      });
      scheduled = result.id;
      const dom = selectedDomain();
      const abTag = draft.ab_enabled ? " · A/B 50/50" : "";
      const domTag = dom ? ` · From ${dom.from_email}` : "";
      const trackTag = tracking.opens || tracking.clicks ? ` · Tracking: ${trackingLabel().toLowerCase()}` : " · Tracking off";
      $("#assistant-success-summary").textContent =
        `${draft.name} · ${count(eligible)} eligible recipient${eligible === 1 ? "" : "s"}${abTag}${domTag}${trackTag}`;
    }).then(() => {
      if (scheduled && !$("#campaign-assistant").hidden) $("#assistant-success-title").focus();
    });
  });

  $("#assistant-report").addEventListener("click", () => {
    if (scheduled) location.hash = "campaigns/assistant/results/" + scheduled;
  });
  $("#assistant-new").addEventListener("click", () => {
    scheduled = requestId = null;
    prompts.length = 0;
    workspaceOpen = false;
    activeStage = "audience";
    audienceMode = "criteria";
    segmentId = 0;
    criteria = emptyCriteria();
    selectedProspectIds = [];
    selectedAudienceLabel = "";
    audiencePreview = null;
    aiFieldSuggestion = null;
    audienceConfirmed = messageConfirmed = followupsConfirmed = false;
    abToggle.checked = false;
    activeVariantTab = previewVariant = "A";
    message.reset();
    timing.reset();
    steps.replaceChildren();
    clearQuote();
    populateFilterControls();
    syncAudienceModePanels();
    renderFilterChips();
    renderAiFieldSuggestion();
    renderTokenBar();
    renderCoverageBars();
    $("#assistant-conversation").hidden = true;
    request.placeholder = "From the list GD Enhanced Prospect, pull all emails in Oklahoma and build an A/B tested campaign around that…";
    sync();
    request.focus();
  });

  async function applyProspectHandoff(detail) {
    if (!detail) return;
    window.__gdPendingStudioAudience = null;
    scheduled = requestId = null;
    prompts.length = 0;
    clearQuote();
    showError();
    await ensureCatalog(true);
    workspaceOpen = true;
    audienceConfirmed = true;
    messageConfirmed = false;
    followupsConfirmed = false;
    aiFieldSuggestion = null;
    templateMatch = null;
    abToggle.checked = false;
    activeVariantTab = previewVariant = "A";
    message.reset();
    steps.replaceChildren();

    const label = detail.label || `${count(detail.total || 0)} selected prospects`;
    if (detail.mode === "prospect_ids" && Array.isArray(detail.prospectIds) && detail.prospectIds.length) {
      audienceMode = "selected";
      selectedProspectIds = [...detail.prospectIds];
      selectedAudienceLabel = label;
      segmentId = 0;
      criteria = emptyCriteria();
    } else if (detail.mode === "segment" && detail.segmentId) {
      audienceMode = "segment";
      selectedProspectIds = [];
      selectedAudienceLabel = "";
      segmentId = Number(detail.segmentId);
      criteria = emptyCriteria();
      populateFilterControls();
      renderFilterChips();
    } else if (detail.mode === "criteria" && detail.criteria) {
      audienceMode = "criteria";
      selectedProspectIds = [];
      selectedAudienceLabel = "";
      segmentId = 0;
      criteria = cloneCriteria(detail.criteria);
      populateFilterControls();
      renderFilterChips();
    } else {
      return;
    }

    activeStage = "audience";
    syncAudienceModePanels();
    sync();

    if (detail.autoDraft && aiReady()) {
      const autoPrompt = `Build an email outreach campaign for these ${label} from my prospect list.`;
      void runStep("plan", async () => {
        const payload = {
          prompt: autoPrompt,
          context: "",
          attachment_ids: attachments.filter(a => a.enabled).map(a => a.id),
        };
        if (audienceMode === "selected") {
          payload.prospect_ids = [...selectedProspectIds];
          payload.audience_label = selectedAudienceLabel;
        } else if (hasCriteria(criteria)) {
          payload.criteria = cloneCriteria(criteria);
          payload.audience_label = label;
        }
        const result = await api(endpoint, payload);
        applyPlan(result, autoPrompt);
      });
    } else {
      onAudienceChanged(true);
    }
  }

  function consumePendingHandoff() {
    if (location.hash === "#campaigns/assistant" && window.__gdPendingStudioAudience) {
      const pending = window.__gdPendingStudioAudience;
      window.__gdPendingStudioAudience = null;
      void applyProspectHandoff(pending);
    }
  }

  renderTokenBar();
  syncAudienceModePanels();
  sync();
  if (location.hash === "#campaigns/assistant") {
    void ensureCatalog(true);
    consumePendingHandoff();
  }
  window.addEventListener("hashchange", () => {
    if (location.hash === "#campaigns/assistant") {
      void ensureCatalog(true);
      consumePendingHandoff();
    }
  });
  document.addEventListener("gd:navigate", event => {
    loadCatalog(event.detail);
    consumePendingHandoff();
  });
  document.addEventListener("gd:segments-updated", () => loadCatalog("campaigns"));
  document.addEventListener("gd:studio-prospects", () => {
    consumePendingHandoff();
  });
  document.addEventListener("gd:studio-region", async event => {
    const d = event.detail || {};
    await ensureCatalog();
    workspaceOpen = true;
    audienceMode = "criteria";
    selectedProspectIds = [];
    selectedAudienceLabel = "";
    criteria = emptyCriteria();
    if (d.region) criteria.filters.region = [d.region];
    if (d.city) criteria.q = d.city;
    activeStage = "audience";
    populateFilterControls();
    syncAudienceModePanels();
    renderFilterChips();
    sync();
    onAudienceChanged(true);
  });
})();

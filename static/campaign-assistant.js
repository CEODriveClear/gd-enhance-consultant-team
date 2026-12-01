"use strict";

(() => {
  const base = "/api/campaigns/bulk";
  const endpoint = base + "/assistant";
  const request = $("#assistant-request");
  const plan = $("#assistant-plan");
  const choice = $("#assistant-audience-choice");
  const message = $("#assistant-draft");
  const steps = $("#assistant-steps");
  const timing = $("#assistant-timing-form");
  const confirm = $("#assistant-confirm");
  const send = $("#assistant-send");
  const prompts = [];
  let catalog;
  let selected = "";
  let approved = false;
  let prepared = false;
  let hasDraft = false;
  let busy = "";
  let quote;
  let scheduled;
  let requestId;

  const count = value => Number(value).toLocaleString();
  const money = new Intl.NumberFormat("en-US", {
    style: "currency", currency: "USD", maximumFractionDigits: 4,
  });

  function showError(message = "") {
    const error = $("#assistant-error");
    error.textContent = message;
    error.hidden = !message;
  }

  function sync() {
    const current = !prepared || !selected ? "audience" : !approved ? "message" : "delivery";
    for (const item of $$("#assistant-progress li")) {
      const active = !scheduled && item.dataset.step === current;
      if (active) item.setAttribute("aria-current", "step");
      else item.removeAttribute("aria-current");
      const done = !!scheduled || (item.dataset.step === "audience" && !!selected) ||
        (item.dataset.step === "message" && approved);
      item.classList.toggle("is-complete", done);
    }
    $("#assistant-audience-state").textContent = selected ? choice.selectedOptions[0]?.textContent : "Choose who receives it";
    $("#assistant-message-state").textContent = approved ? "Approved" : "Review the draft and follow-ups";
    $("#assistant-delivery-state").textContent = scheduled ? "Scheduled" : quote ? "Estimate ready" : "Check cost and schedule";
    $("#assistant-audience").hidden = !prepared || !!scheduled;
    $("#assistant-message").hidden = !hasDraft || !selected || !!scheduled;
    $("#assistant-timing").hidden = !approved || !!scheduled;
    $("#assistant-quote").hidden = !quote;
    $("#assistant-success").hidden = !scheduled;
    $("#assistant-prompt").hidden = !!scheduled;
    $("#assistant-examples").hidden = prepared || !!scheduled;
    for (const section of ["audience", "message", "timing"]) $("#assistant-" + section).inert = !!busy;
    request.disabled = busy === "plan";
    plan.disabled = !!busy || !catalog || !(catalog.claude || catalog.demo);
    plan.firstChild.textContent = busy === "plan" ? "Planning… " : prepared ? "Refine plan " : "Plan campaign ";
    $("#assistant-use-audience").disabled = !choice.value || selected === choice.value;
    $("#assistant-use-audience").firstChild.textContent = selected && selected === choice.value ? "Audience confirmed " : "Use this audience ";
    $("#assistant-preview").textContent = busy === "preview" ? "Checking eligibility…" : quote ? "Refresh estimate" : "Check audience and cost";
    $("#assistant-add-step").disabled = steps.childElementCount >= 5;
    send.textContent = busy === "send" ? "Scheduling…" : catalog?.demo ? "Schedule demo campaign" : "Schedule campaign";
    confirm.disabled = !quote?.ready || !quote.eligible;
    send.disabled = !!busy || confirm.disabled || !confirm.checked;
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

  function updateCatalog(data) {
    catalog = data;
    const prior = choice.value;
    const options = [new Option("Choose a list or saved segment", "")];
    for (const [kind, label] of [["list", "Customer lists"], ["segment", "Saved segments"]]) {
      const entries = data.audiences.filter(item => item.kind === kind);
      if (!entries.length) continue;
      const group = node("optgroup");
      group.label = label;
      for (const entry of entries) group.append(new Option(entry.name, entry.key));
      options.push(group);
    }
    choice.replaceChildren(...options);
    choice.value = data.audiences.some(item => item.key === prior) ? prior : "";
    if (selected && selected !== choice.value && !scheduled) {
      selected = "";
      approved = false;
      clearQuote();
    }
    $("#assistant-connection").textContent = data.demo ? "Demo · Simulated sends" :
      data.claude ? "Claude connected" : "Add ANTHROPIC_API_KEY in server settings";
    $("#assistant-connection").dataset.ready = String(data.demo || data.claude);
    const example = data.audiences[0];
    const suggestions = [
      ["Introduce an offer", `Email ${example ? "“" + example.name + "”" : "our customer list"} about a free website audit. Ask them to reply if they want one.`],
      ["Write a follow-up", `Invite ${example ? "“" + example.name + "”" : "our customers"} to a 15-minute intro call. Ask them to reply with a time and add one follow-up.`],
    ];
    $("#assistant-examples").replaceChildren(...suggestions.map(([label, prompt]) => {
      const button = node("button", label, "secondary");
      button.type = "button";
      button.onclick = () => {
        request.value = prompt.slice(0, request.maxLength);
        request.focus();
      };
      return button;
    }));
    sync();
  }

  let catalogRequest;
  function loadCatalog(page) {
    if (page !== "campaigns" || location.hash !== "#campaigns/assistant" || catalogRequest) return;
    catalogRequest = api(endpoint).then(updateCatalog).catch(error => {
      $("#assistant-connection").textContent = "Could not load CRM audiences";
      showError(error.message);
    }).finally(() => { catalogRequest = null; });
  }

  function clearQuote() {
    quote = null;
    confirm.checked = false;
  }

  function editMessage() {
    approved = false;
    clearQuote();
    sync();
  }

  function relabelSteps() {
    [...steps.children].forEach((step, index) => {
      $("legend", step).textContent = "Follow-up " + (index + 1);
    });
  }

  function addStep(values) {
    const element = $("#bulk-step-template").content.firstElementChild.cloneNode(true);
    const last = steps.lastElementChild;
    const previous = last ? Number($('[data-bulk-step="hours"]', last).value) : 0;
    $('[data-bulk-step="hours"]', element).value = values?.hours ?? Math.min(previous + 72, 1440);
    $('[data-bulk-step="subject"]', element).value = values?.subject || "";
    $('[data-bulk-step="body"]', element).value = values?.body || "";
    $("[data-remove]", element).onclick = () => {
      element.remove();
      relabelSteps();
      editMessage();
      $("#assistant-add-step").focus();
    };
    steps.append(element);
    relabelSteps();
    return element;
  }

  function draftPayload() {
    return {
      name: message.elements.name.value, subject: message.elements.subject.value,
      body: message.elements.body.value,
      steps: [...steps.children].map(item => ({
        hours: Number($('[data-bulk-step="hours"]', item).value),
        subject: $('[data-bulk-step="subject"]', item).value,
        body: $('[data-bulk-step="body"]', item).value,
      })),
    };
  }

  function fillDraft(draft) {
    for (const key of ["name", "subject", "body"]) message.elements[key].value = draft[key];
    steps.replaceChildren();
    draft.steps.forEach(addStep);
    hasDraft = true;
  }

  function applyPlan(result, prompt) {
    prompts.push(prompt);
    if (prompts.length > 2) prompts.shift();
    prepared = true;
    selected = "";
    approved = false;
    clearQuote();
    if (result.draft) fillDraft(result.draft);
    const match = result.audience && catalog.audiences.find(item => item.key === result.audience.key);
    const prior = choice.value;
    choice.value = match?.key || (result.question ? prior : "");
    $("#assistant-match-note").textContent = match ? "Matched to “" + match.name + "”. Confirm it or choose a different audience." :
      !catalog.audiences.length ? "Import a customer list or save a segment from Prospects to continue." :
      result.matches.length ? "Choose the list or segment you meant from the CRM." : "Choose a customer list or saved segment.";
    $("#assistant-reply").textContent = result.question || (match ?
      "I prepared an email for “" + match.name + "”. Check the audience, then review the message." :
      "I prepared the email. Which customer list or saved segment should receive it?");
    $("#assistant-last-request").textContent = prompt;
    $("#assistant-conversation").hidden = false;
    request.value = "";
    request.placeholder = result.question ? "Answer Claude’s question…" : "Make the email shorter, add a follow-up, or change the audience…";
    sync();
  }

  $("#assistant-prompt").addEventListener("submit", event => {
    event.preventDefault();
    const prompt = request.value.trim();
    if (!prompt || scheduled) return;
    void runStep("plan", async () => {
      const payload = {prompt, context: prompts.join("\n").slice(-4400), audience: choice.value};
      if (hasDraft && message.checkValidity()) payload.draft = draftPayload();
      const result = await api(endpoint, payload);
      applyPlan(result, prompt);
    }).then(() => {
      if ($("#assistant-error").hidden && !$("#campaign-assistant").hidden && prepared) {
        if ($("#assistant-reply").textContent && request.placeholder.startsWith("Answer")) request.focus();
        else $("#assistant-audience-title").focus();
      }
    });
  });
  request.addEventListener("keydown", event => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      request.form.requestSubmit(plan);
    }
  });
  choice.addEventListener("change", () => {
    selected = "";
    editMessage();
  });
  $("#assistant-use-audience").addEventListener("click", () => {
    selected = choice.value;
    sync();
    if (hasDraft) $("#assistant-message-title").focus();
    else request.focus();
  });
  message.addEventListener("input", editMessage);
  $("#assistant-add-step").addEventListener("click", () => {
    const element = addStep();
    editMessage();
    $("input", element).focus();
  });

  async function preview() {
    const audience = selected;
    const [kind, id] = audience.split(":");
    const starts = timing.elements.starts.value;
    const draft = {...draftPayload(), [kind + "_id"]: Number(id), starts: starts ? new Date(starts).toISOString() : ""};
    const result = await api(base + "/preview", draft);
    if (audience !== selected || !approved) return;
    const facts = [
      ["Eligible recipients", count(result.eligible)], ["Excluded email contacts", count(result.excluded)],
      ["Estimated sends", count(result.planned)], ["Estimated SES cost", money.format(result.price_usd)],
      ["24-hour sending cap", result.daily_cap ? count(result.daily_cap) : "Unavailable"],
      ["Earliest send", starts ? new Date(result.starts * 1000).toLocaleString() : "After scheduling"],
    ];
    $("#assistant-facts").replaceChildren(...facts.map(([name, value]) => {
      const item = node("div");
      item.append(node("dt", name), node("dd", value));
      return item;
    }));
    $("#assistant-delivery").textContent = !result.eligible ? "This audience has no eligible email contacts." :
      !result.ready ? result.detail : catalog.demo ? "Demo sends are simulated." : "";
    $("#assistant-delivery").hidden = !$("#assistant-delivery").textContent;
    $("#assistant-delivery").dataset.error = String(!result.ready || !result.eligible);
    quote = {...result, draft};
  }

  function reviewDelivery() {
    clearQuote();
    void runStep("preview", preview).then(() => {
      if (!$("#campaign-assistant").hidden && $("#assistant-error").hidden) {
        if (quote) $("#assistant-quote").focus();
        else if (approved) $("#assistant-timing-title").focus();
      }
    });
  }

  message.addEventListener("submit", event => {
    event.preventDefault();
    approved = true;
    reviewDelivery();
  });
  timing.addEventListener("input", () => { clearQuote(); sync(); });
  timing.addEventListener("submit", event => {
    event.preventDefault();
    reviewDelivery();
  });
  confirm.addEventListener("change", sync);
  send.addEventListener("click", () => {
    if (send.disabled) return;
    void runStep("send", async () => {
      requestId ??= crypto.randomUUID();
      const {draft, eligible, audience_key, daily_cap} = quote;
      const result = await api(base + "/schedule", {
        ...draft, eligible, audience_key, daily_cap, confirmed: true, request_id: requestId,
      });
      scheduled = result.id;
      $("#assistant-success-summary").textContent = draft.name + " · " +
        count(eligible) + (eligible === 1 ? " eligible recipient" : " eligible recipients");
    }).then(() => {
      if (scheduled && !$("#campaign-assistant").hidden) $("#assistant-success-title").focus();
    });
  });
  $("#assistant-report").addEventListener("click", () => {
    document.dispatchEvent(new CustomEvent("gd:bulk-report", {detail: scheduled}));
  });
  $("#assistant-new").addEventListener("click", () => {
    scheduled = requestId = undefined;
    prompts.length = 0;
    selected = choice.value = "";
    prepared = approved = hasDraft = false;
    message.reset();
    timing.reset();
    steps.replaceChildren();
    clearQuote();
    $("#assistant-conversation").hidden = true;
    request.placeholder = "Email our Dallas dental list about a free website audit. Ask people to reply if they want one.";
    sync();
    request.focus();
  });
  document.addEventListener("gd:navigate", event => loadCatalog(event.detail));
  document.addEventListener("gd:segments-updated", () => loadCatalog("campaigns"));
})();

"use strict";

(() => {
  const base = "/api/campaigns/bulk";
  const dialog = $("#bulk-email");
  const form = $("#bulk-form");
  const fields = form.elements;
  const steps = $("#bulk-steps");
  const schedule = $("#bulk-schedule");
  let requestId;
  let review;
  let suggestion;
  let report;
  let runId;
  let batchPage = 1;
  let view = "home";
  let generation = 0;
  let reviewVersion = 0;
  let reportRequest = 0;
  let reportPollTimer = 0;

  function stopReportPoll() {
    window.clearTimeout(reportPollTimer);
    reportPollTimer = 0;
  }

  function scheduleReportPoll() {
    stopReportPoll();
    if (!dialog.open || view !== "report" || document.hidden) return;
    reportPollTimer = window.setTimeout(() => {
      reportPollTimer = 0;
      if (!dialog.open || view !== "report" || document.hidden) return;
      void refreshReport().catch(error => notice(error.message, true)).finally(scheduleReportPoll);
    }, 5000);
  }

  const count = value => Number(value).toLocaleString();
  const date = stamp => new Date(stamp * 1000).toLocaleString();
  const money = value => value.toLocaleString("en-US", {style: "currency", currency: "USD", maximumFractionDigits: 4});
  const statusName = value => ({
    scheduled: "Scheduled", paused: "Paused", complete: "Completed", cancelled: "Cancelled",
    accepted: "Accepted by SES", delivered: "Delivered", complained: "Spam complaint", bounced: "Hard bounce",
    rejected: "Rejected", failed: "Failed", retry: "Retry scheduled", unknown: "Acceptance unknown",
    sending: "Sending", skipped: "Skipped", pause: "Provider paused", defer: "Deferred",
  }[value] || value);

  function notice(message = "", error = false) {
    const target = $("#bulk-notice");
    target.textContent = message;
    target.dataset.error = String(error);
    target.hidden = !message;
  }

  async function busy(button, task) {
    if (button.disabled) return;
    button.disabled = true;
    notice();
    try {
      await task();
    } catch (error) {
      notice(error.message, true);
    } finally {
      button.disabled = false;
      syncSchedule();
      if (view === "report" && report) syncBatchControls();
    }
  }

  function page(name) {
    view = name;
    for (const section of ["home", "compose", "report"]) $("#bulk-" + section).hidden = section !== name;
    notice();
    if (name !== "report") stopReportPoll();
  }

  function showConnection(status) {
    $("#bulk-connection").textContent = status.detail;
    $("#bulk-generate").disabled = !status.anthropic;
    $("#bulk-ai-status").textContent = status.anthropic ?
      "Describe the audience as a group. You can choose which fields Claude fills." :
      "Add ANTHROPIC_API_KEY to the CRM server settings to enable drafting.";
  }

  async function refreshHome() {
    const data = await api(base);
    const selected = fields.audience.value;
    const options = [new Option("Choose a list or saved segment", "")];
    for (const [label, kind, entries] of [["Customer lists", "list", data.lists], ["Saved segments", "segment", data.segments]]) {
      if (!entries.length) continue;
      const group = node("optgroup");
      group.label = label;
      for (const entry of entries) group.append(new Option(entry.name, kind + ":" + entry.id));
      options.push(group);
    }
    fields.audience.replaceChildren(...options);
    fields.audience.value = [...fields.audience.options].some(option => option.value === selected) ? selected : "";
    showConnection(data.status);
    rows("bulk-runs", data.campaigns.map(campaign => {
      const open = node("button", campaign.name, "secondary");
      open.addEventListener("click", () => {
        dialog.close();
        location.hash = "campaigns/bulk/" + campaign.id;
      });
      const phase = campaign.status === "scheduled" && campaign.finished ? "In progress" : statusName(campaign.status);
      return [open, phase, count(campaign.finished) + " / " + count(campaign.eligible),
        count(campaign.accepted), count(campaign.issues)];
    }), 5, "No bulk campaigns yet.");
  }

  function openHome() {
    page("home");
    void refreshHome().catch(error => notice(error.message, true));
  }

  function syncSchedule() {
    schedule.disabled = !review?.ready || !review.eligible || schedule.dataset.sending === "true";
  }

  function invalidateReview() {
    reviewVersion++;
    review = null;
    $("#bulk-review").hidden = true;
    syncSchedule();
  }

  function showFacts(target, facts) {
    target.replaceChildren(...facts.map(([key, value]) => {
      const group = node("div");
      group.append(node("dt", key), node("dd", value));
      return group;
    }));
  }

  function touchSteps() {
    const entries = [...steps.querySelectorAll("fieldset")];
    entries.forEach((step, index) => { step.querySelector("legend").textContent = "Follow-up " + (index + 1); });
    $("#bulk-add-step").disabled = entries.length >= 5;
    invalidateReview();
  }

  function addStep(values = {}) {
    const entry = $("#bulk-step-template").content.firstElementChild.cloneNode(true);
    entry.querySelector('[data-bulk-step="hours"]').value = values.hours ?? (steps.childElementCount + 1) * 72;
    entry.querySelector('[data-bulk-step="subject"]').value = values.subject || "";
    entry.querySelector('[data-bulk-step="body"]').value = values.body || "";
    entry.querySelector("[data-remove]").addEventListener("click", () => {
      entry.remove();
      touchSteps();
    });
    steps.append(entry);
    touchSteps();
  }

  function compose() {
    page("compose");
    generation++;
    requestId = crypto.randomUUID();
    form.reset();
    steps.replaceChildren();
    touchSteps();
    suggestion = null;
    $("#bulk-suggestion").hidden = true;
    fields.audience.focus();
  }

  function payload() {
    const [kind, id] = fields.audience.value.split(":");
    return {
      [kind + "_id"]: Number(id),
      starts: fields.starts.value ? new Date(fields.starts.value).toISOString() : "",
      name: fields.name.value, subject: fields.subject.value, body: fields.body.value,
      steps: [...steps.querySelectorAll("fieldset")].map(entry => ({
        hours: Number(entry.querySelector('[data-bulk-step="hours"]').value),
        subject: entry.querySelector('[data-bulk-step="subject"]').value,
        body: entry.querySelector('[data-bulk-step="body"]').value,
      })),
    };
  }

  async function showReview() {
    const copy = payload();
    const version = reviewVersion;
    const result = await api(base + "/preview", copy);
    if (view !== "compose" || version !== reviewVersion || !dialog.open) return;
    review = {...result, copy};
    showFacts($("#bulk-facts"), [
      ["Eligible recipients", count(result.eligible)], ["Excluded email contacts", count(result.excluded)],
      ["Batches", count(result.batches)], ["Estimated sends", count(result.planned)],
      ["Estimated SES cost", money(result.price_usd)], ["24-hour sending cap", result.daily_cap ? count(result.daily_cap) : "Unavailable"],
      ["Earliest send", copy.starts ? date(result.starts) : "After scheduling"],
    ]);
    $("#bulk-review").hidden = false;
    $("#bulk-review-title").focus();
    syncSchedule();
    if (!result.ready) notice(result.detail, true);
    else if (!result.eligible) notice("This audience has no eligible email contacts.", true);
  }

  function phase(data) {
    if (data.status !== "scheduled") return statusName(data.status);
    if (!data.sender_status.ready) return "Waiting for sender setup";
    return data.starts > Date.now() / 1000 ? "Scheduled for " + date(data.starts) : "In progress";
  }

  async function refreshReport() {
    const id = runId;
    const version = ++reportRequest;
    const data = await api(base + "/" + id + "?batch=" + batchPage);
    if (version !== reportRequest || view !== "report" || runId !== id || !dialog.open) return;
    report = data;
    showConnection(data.sender_status);
    $("#bulk-report-name").textContent = data.name;
    const audienceLabel = data.audience.label || data.audience.list_name || data.audience.segment_name || "Audience";
    const senderLabel = data.from_email ? " · From " + data.from_email : "";
    $("#bulk-report-state").textContent = phase(data) + " · " + audienceLabel + senderLabel;
    const progress = $("#bulk-progress");
    progress.max = data.eligible;
    progress.value = data.finished;
    showFacts($("#bulk-report-stats"), [
      ["Recipients processed", count(data.finished) + " / " + count(data.eligible)], ["Accepted", count(data.accepted)],
      ["Delivered", data.sender_status.demo ? "Simulated" : count(data.delivered)],
      ["Issues", count(data.issues)], ["Skipped messages", count(data.skipped)],
    ]);
    const variantSection = $("#bulk-report-variants");
    if (variantSection) {
      const variants = data.variants || [];
      variantSection.hidden = !variants.length;
      if (variants.length) {
        rows("bulk-variant-rows", variants.map(v => [
          "Variant " + v.variant,
          v.subject || "—",
          count(v.recipients),
          count(v.accepted),
          data.sender_status.demo ? "Simulated" : count(v.delivered),
          count(v.issues),
        ]), 6, "No variant activity yet.");
      }
    }
    const active = ["scheduled", "paused"].includes(data.status);
    $("#bulk-pause").hidden = !active;
    $("#bulk-pause").textContent = data.status === "paused" ? "Resume" : "Pause";
    $("#bulk-cancel").hidden = !active;
    syncBatchControls();
    rows("bulk-batches", data.batches.map(batch => [count(batch.batch), count(batch.recipients), count(batch.initial_done),
      count(batch.finished)]), 4,
      "No batches on this page.");
    rows("bulk-activity", data.activity.map(item => {
      const label = statusName(item.delivery || item.status);
      const stepLabel = item.step ? "Follow-up " + item.step : (data.variants?.length ? "Initial (" + (item.variant || "A") + ")" : "Initial email");
      return [item.address, count(item.batch), stepLabel,
        item.detail ? label + " · " + item.detail : label, date(item.tried)];
    }), 5, "No send activity yet.");
  }

  function syncBatchControls() {
    $("#bulk-previous").disabled = batchPage <= 1;
    $("#bulk-next").disabled = batchPage + 10 > report.batch_count;
  }

  async function openReport(id) {
    runId = id;
    batchPage = 1;
    report = null;
    page("report");
    for (const selector of ["#bulk-pause", "#bulk-cancel", "#bulk-next", "#bulk-previous"]) $(selector).hidden = true;
    await refreshReport();
    $("#bulk-next").hidden = $("#bulk-previous").hidden = false;
    scheduleReportPoll();
  }

  function suggestionOptions(data) {
    const picks = [
      ["name", "Campaign name", data.name, !fields.name.value.trim()],
      ["subject", "Subject", data.subject, !fields.subject.value.trim()],
      ["body", "Message", data.body, !fields.body.value.trim()],
    ];
    if (data.steps.length) picks.push(["steps", "Follow-ups", data.steps.map(step => step.subject + "\n" + step.body).join("\n\n"),
      !steps.childElementCount]);
    $("#bulk-ai-options").replaceChildren(...picks.map(([key, label, copy, checked]) => {
      const group = node("div");
      const choice = node("label", undefined, "check");
      const box = node("input");
      box.type = "checkbox";
      box.value = key;
      box.checked = checked;
      box.addEventListener("change", () => { box.dataset.explicit = "true"; });
      choice.append(box, document.createTextNode(label));
      group.append(choice, node("pre", copy));
      return group;
    }));
    $("#bulk-suggestion").hidden = false;
  }

  $("#bulk-email-open").addEventListener("click", () => {
    dialog.showModal();
    openHome();
  });
  document.addEventListener("gd:bulk-report", event => {
    dialog.showModal();
    void openReport(event.detail).catch(error => notice(error.message, true));
  });
  for (const back of $$("[data-bulk-back]", dialog)) back.addEventListener("click", openHome);
  $("#bulk-home-refresh").addEventListener("click", event => void busy(event.currentTarget, refreshHome));
  $("#bulk-new").addEventListener("click", compose);
  $("#bulk-add-step").addEventListener("click", () => addStep());
  form.addEventListener("input", invalidateReview);
  form.addEventListener("submit", event => {
    event.preventDefault();
    void busy($("#bulk-preview"), showReview);
  });
  schedule.addEventListener("click", async () => {
    if (schedule.disabled) return;
    const approved = review;
    schedule.dataset.sending = "true";
    syncSchedule();
    notice();
    try {
      const data = await api(base + "/schedule", {
        ...approved.copy, request_id: requestId, confirmed: true, eligible: approved.eligible,
        audience_key: approved.audience_key, daily_cap: approved.daily_cap,
      });
      const opens = $("#bulk-track-opens")?.checked !== false, clicks = $("#bulk-track-clicks")?.checked !== false;
      if (!opens || !clicks) {
        try { await api("/api/tracking/campaign", {kind: "bulk", id: data.id, opens, clicks}); }
        catch (error) { notice("Scheduled, but tracking preferences were not saved: " + error.message, true); }
      }
      if (dialog.open) await openReport(data.id);
    } catch (error) {
      notice(error.message, true);
    } finally {
      delete schedule.dataset.sending;
      syncSchedule();
    }
  });
  $("#bulk-generate").addEventListener("click", event => void busy(event.currentTarget, async () => {
    if (!fields.brief.value.trim()) throw Error("Enter the offer and call to action first.");
    const current = generation;
    const data = await api(base + "/suggest", {brief: fields.brief.value, audience: fields.ai_audience.value,
      tone: fields.tone.value, followups: Number(fields.ai_followups.value)});
    if (view !== "compose" || generation !== current || !dialog.open) return;
    suggestion = data;
    suggestionOptions(data);
  }));
  $("#bulk-apply").addEventListener("click", () => {
    if (!suggestion) return;
    const selected = $$("#bulk-ai-options input:checked").filter(item => {
      const filled = item.value === "steps" ? steps.childElementCount : fields[item.value].value.trim();
      return !filled || item.dataset.explicit === "true";
    }).map(item => item.value);
    for (const key of selected) {
      if (key !== "steps") fields[key].value = suggestion[key];
    }
    if (selected.includes("steps")) {
      steps.replaceChildren();
      suggestion.steps.forEach(addStep);
    }
    invalidateReview();
    $("#bulk-suggestion").hidden = true;
    notice(selected.length ? "Selected fields applied." : "No fields selected.");
  });
  for (const [id, move] of [["bulk-previous", -10], ["bulk-next", 10], ["bulk-report-refresh", 0]]) {
    $("#" + id).addEventListener("click", event => {
      batchPage += move;
      void busy(event.currentTarget, refreshReport);
    });
  }
  $("#bulk-pause").addEventListener("click", event => void busy(event.currentTarget, async () => {
    if (!report) return;
    await api(base + "/control", {id: runId, action: report.status === "paused" ? "resume" : "pause"});
    await refreshReport();
  }));
  $("#bulk-cancel").addEventListener("click", event => {
    if (!window.confirm("Cancel all remaining sends for this campaign?")) return;
    void busy(event.currentTarget, async () => {
      await api(base + "/control", {id: runId, action: "cancel"});
      await refreshReport();
    });
  });
  dialog.addEventListener("close", () => {
    stopReportPoll();
    report = null;
    review = null;
    suggestion = null;
    for (const id of ["bulk-runs", "bulk-batches", "bulk-activity", "bulk-ai-options", "bulk-variant-rows"]) {
      $("#" + id)?.replaceChildren();
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stopReportPoll();
    else scheduleReportPoll();
  });
})();

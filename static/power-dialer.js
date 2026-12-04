"use strict";

(() => {
  const dialog = $("#power-dialer-hud");
  if (!dialog) return;

  let queue = [];
  let index = 0;
  let sessionLabel = "";
  let stats = {dialed: 0, connected: 0, booked: 0};
  let activeCallId = 0;
  let selectedOutcome = "";

  function updateHeader() {
    $("#pd-title").textContent = sessionLabel || "Power Dialer";
    $("#pd-progress").textContent = queue.length ? `Lead ${Math.min(index + 1, queue.length)} of ${queue.length}` : "Queue complete";
    $("#pd-stat-dialed").textContent = String(stats.dialed);
    $("#pd-stat-connected").textContent = String(stats.connected);
    $("#pd-stat-booked").textContent = String(stats.booked);
  }

  function renderLead() {
    updateHeader();
    const lead = queue[index];
    const body = $("#pd-lead-info");
    const briefBox = $("#pd-brief-box");
    const dialBtn = $("#pd-dial-btn");
    const notesEl = $("#pd-notes");
    selectedOutcome = "";
    activeCallId = 0;
    for (const b of $$("#pd-outcome-pills button")) b.classList.remove("is-selected");
    if (notesEl) notesEl.value = "";

    if (!lead) {
      body.replaceChildren(
        node("h3", "Session complete!"),
        node("p", `You dialed ${stats.dialed} lead(s), connected ${stats.connected}, and booked ${stats.booked} meeting(s).`, "hint"),
      );
      briefBox.hidden = true;
      dialBtn.disabled = true;
      return;
    }

    dialBtn.disabled = !lead.phone;
    body.replaceChildren();
    body.append(node("h3", lead.display_name || lead.name || "Prospect"));
    const meta = [lead.title, lead.display_company || lead.company, lead.niche, [lead.city, lead.region_name].filter(Boolean).join(", ")].filter(Boolean);
    if (meta.length) body.append(node("p", meta.join(" · "), "hint"));
    body.append(node("p", lead.phone ? `Phone: ${lead.phone}` : "No phone number on file — skip or add one.", "pill"));
    if (lead.notes) body.append(node("p", "Notes: " + lead.notes));

    briefBox.hidden = false;
    briefBox.replaceChildren(node("p", "Click “AI Call Brief” for a 3-bullet cheat-sheet & opener.", "hint"));
    if (lead.id) void loadBrief(lead.id);
  }

  async function loadBrief(prospectId) {
    const briefBox = $("#pd-brief-box");
    briefBox.replaceChildren(node("p", "Generating AI call brief…", "hint"));
    try {
      const data = await api("/api/calls/brief", {prospect_id: prospectId});
      briefBox.replaceChildren();
      briefBox.append(node("strong", "Suggested Opener"));
      briefBox.append(node("p", data.opener));
      const ul = node("ul");
      for (const b of data.bullets || []) ul.append(node("li", b));
      briefBox.append(ul);
      if (data.objection_tip) {
        briefBox.append(node("small", "Objection tip: " + data.objection_tip, "hint"));
      }
    } catch (err) {
      briefBox.replaceChildren(node("p", err.message || "Could not load brief.", "hint"));
    }
  }

  async function startFromCriteria(label, criteria = {}) {
    try {
      const res = await api("/api/prospects", {
        ...criteria,
        called: criteria.called || "uncalled",
        directory: true,
        options: false,
      });
      const leads = [];
      for (const rec of res.records || []) {
        const phone = rec.methods?.sms?.address || rec.phone || "";
        leads.push({
          ...rec,
          phone,
        });
      }
      const withPhone = leads.filter(l => l.phone);
      const chosen = withPhone.length ? withPhone : leads;
      if (!chosen.length) {
        flash("No matching prospects found for Power Dialer.", true);
        return;
      }
      startWithLeads(label, chosen);
    } catch (err) {
      flash(err.message, true);
    }
  }

  function startWithLeads(label, leads) {
    queue = (leads || []).filter(Boolean);
    index = 0;
    sessionLabel = label || "Power Dialer";
    stats = {dialed: 0, connected: 0, booked: 0};
    if (!dialog.open) dialog.showModal();
    renderLead();
  }

  $("#pd-close-btn")?.addEventListener("click", () => dialog.close());

  $("#pd-outcome-pills")?.addEventListener("click", ev => {
    const btn = ev.target.closest("button[data-outcome]");
    if (!btn) return;
    selectedOutcome = btn.dataset.outcome;
    for (const b of $$("#pd-outcome-pills button")) b.classList.toggle("is-selected", b === btn);
  });

  $("#pd-dial-btn")?.addEventListener("click", ev => run(ev.currentTarget, async () => {
    const lead = queue[index];
    if (!lead || !lead.phone) return;
    const res = await api("/api/calls/start", {
      to_number: lead.phone,
      contact_name: lead.display_name || lead.name || "",
      contact_id: lead.contact_id || 0,
      prospect_id: lead.id || 0,
    });
    activeCallId = res.call.id;
    stats.dialed += 1;
    updateHeader();
    if (res.tel_uri) window.location.href = res.tel_uri;
    flash(res.detail || `Dialing ${lead.phone}…`);
  }));

  $("#pd-brief-btn")?.addEventListener("click", () => {
    const lead = queue[index];
    if (lead?.id) void loadBrief(lead.id);
  });

  $("#pd-save-next")?.addEventListener("click", ev => run(ev.currentTarget, async () => {
    const lead = queue[index];
    if (!lead) return;
    const outcome = selectedOutcome || "no_answer";
    const notes = $("#pd-notes").value.trim();
    const followDays = Number($("#pd-followup-days").value || 0);

    if (activeCallId) {
      await api("/api/calls/update", {call_id: activeCallId, outcome, notes, prospect_id: lead.id || 0});
    } else if (lead.id) {
      const validProspectOutcome = ["connected", "voicemail", "no_answer", "callback", "wrong_number"].includes(outcome)
        ? outcome : (outcome === "booked" ? "connected" : "connected");
      await api("/api/prospects/call", {
        prospect_id: lead.id,
        outcome: validProspectOutcome,
        note: notes || `Power Dialer: ${outcome}`,
        request_id: crypto.randomUUID(),
      });
      if (outcome === "booked") {
        await api("/api/prospects/stage", {prospect_id: lead.id, stage: "booked"});
      } else if (outcome === "not_interested") {
        await api("/api/prospects/stage", {prospect_id: lead.id, stage: "lost"});
      }
    }
    if (outcome === "connected" || outcome === "booked") stats.connected += 1;
    if (outcome === "booked") stats.booked += 1;
    if (followDays > 0 && window.GDTasks) {
      await window.GDTasks.quickSchedule({
        title: `Callback: ${lead.display_name || lead.name || lead.phone}`,
        kind: "call",
        prospectId: lead.id || 0,
        contactId: lead.contact_id || 0,
        dueDays: followDays,
        note: notes,
      });
    }
    index += 1;
    renderLead();
    await refresh();
  }));

  $("#pd-skip-btn")?.addEventListener("click", () => {
    index += 1;
    renderLead();
  });

  window.GDPowerDialer = {
    startFromCriteria,
    startWithLeads,
  };
})();

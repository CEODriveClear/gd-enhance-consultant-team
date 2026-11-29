"use strict";

(() => {
  const overview = $('[data-view="overview"]');
  const viewport = $("#map-viewport");
  const world = $("#map-world");
  const canvas = $("#map-wires");
  const modal = $("#prospect-detail");
  const search = $("#prospect-search");
  const list = $("#prospect-list");
  const calls = $("#prospect-called");
  const stageForm = $("#detail-stage");
  const callForm = $("#detail-call");
  const count = value => Number(value).toLocaleString();
  const stageLabels = {
    new: "New", attempted: "Attempted", engaged: "Engaged", qualified: "Qualified",
    booked: "Booked", won: "Won", lost: "Closed",
  };
  const outcomes = {
    connected: "Connected", voicemail: "Left voicemail", no_answer: "No answer",
    callback: "Callback requested", wrong_number: "Wrong number",
  };
  const branches = new Map();

  let stage = "";
  let pageCursors = [0];
  let next = null;
  let activeRequest = 0;
  let searchTimer;
  let scale = 1;
  let x = 0;
  let y = 0;
  let drag = null;
  let detail = null;
  let detailRequest = 0;
  let callRequest;
  let detailTrigger;

  for (const [key, label] of Object.entries(stageLabels)) {
    const button = node("button", undefined, "map-branch");
    button.type = "button";
    button.dataset.stage = key;
    const value = node("strong", "—", "branch-value");
    button.append(node("span", label, "branch-label"), value);
    button.addEventListener("click", () => pickStage(stage === key ? "" : key));
    $("#map-branches").append(button);
    branches.set(key, {button, label, value, total:0});
  }

  function pickStage(value) {
    stage = value;
    changeFilters();
  }

  function updateFilters() {
    const previous = list.value;
    list.replaceChildren(new Option("All lists", "0"), ...state.lists.map(item => new Option(item.name, item.id)));
    if ([...list.options].some(option => option.value === previous)) list.value = previous;
  }

  function changeFilters() {
    clearTimeout(searchTimer);
    pageCursors = [0];
    refreshMap();
  }

  function refreshMap() {
    if (!state || overview.hidden) return;
    const request = ++activeRequest;
    if (state.mode === "locked") {
      for (const {button} of branches.values()) button.disabled = true;
      $("#map-hub").disabled = true;
      $("#prospect-summary").textContent = "Sign in to view your prospect list.";
      $("#prospect-results").replaceChildren(emptyResults("Prospect details are private", "Imported contacts and call history are visible to signed-in users."));
      draw();
      return;
    }
    const body = {list_id:Number(list.value), q:search.value.trim(), called:calls.value, stage, after:pageCursors.at(-1)};
    api("/api/prospects", body).then(result => {
      if (request === activeRequest) renderMap(result);
    }).catch(error => {
      if (request === activeRequest) $("#prospect-summary").textContent = error.message;
    });
  }

  function stageTag(key) {
    const tag = node("span", stageLabels[key] || key, "stage-tag");
    tag.dataset.stage = key;
    return tag;
  }

  function emptyResults(title, text) {
    const empty = node("div", undefined, "prospect-empty");
    empty.append(node("strong", title), node("p", text));
    return empty;
  }

  function renderMap(result) {
    const names = result.stages;
    const totals = Object.fromEntries(names.map(item => [item.id, item.total]));
    for (const [key, branch] of branches) {
      branch.total = totals[key] ?? 0;
      branch.value.textContent = count(branch.total);
      branch.button.disabled = false;
      branch.button.setAttribute("aria-pressed", String(stage === key));
      branch.button.setAttribute("aria-label", branch.label + ", " + count(branch.total) + " prospects");
    }
    $("#map-hub").disabled = false;
    $("#map-hub").setAttribute("aria-label", "All stages, " + count(result.total) + " prospects");
    $("#map-hub-count").textContent = count(result.total);
    $("#count-prospects").textContent = count(result.total);
    $("#count-called").textContent = count(result.called);
    $("#count-engaged").textContent = count(["engaged","qualified","booked","won"].reduce((sum, key) => sum + (totals[key] || 0), 0));
    $("#count-booked").textContent = count(totals.booked || 0);
    $("#prospect-heading").textContent = stage ? stageLabels[stage] : "All prospects";
    $("#map-selection").textContent = stage ? stageLabels[stage] + " selected" : "All stages";
    $("#prospect-summary").textContent = count(result.matched) + (result.matched === 1 ? " prospect" : " prospects");
    const results = $("#prospect-results");
    const items = result.records.map(record => {
      const button = node("button", undefined, "prospect-row");
      button.type = "button";
      button.dataset.prospectId = record.id;
      const label = node("span", undefined, "prospect-row-name");
      const name = record.name || record.company || "Unnamed prospect";
      const description = record.company && record.company !== name ? record.company : "";
      label.append(node("strong", name));
      if (description) label.append(node("small", description));
      const details = node("span", undefined, "prospect-row-stage");
      details.append(stageTag(record.stage), node("small", record.called ? outcomes[record.last_outcome] || "Called" : "Not called"));
      button.append(label, details, node("span", "›", "prospect-chevron"));
      button.querySelector(".prospect-chevron").setAttribute("aria-hidden", "true");
      button.addEventListener("click", () => openDetail(record.id, button));
      return button;
    });
    renderCluster(result);
    if (items.length) {
      results.replaceChildren(...items);
    } else {
      const filtering = stage || search.value || list.value !== "0" || calls.value;
      results.replaceChildren(filtering ?
        emptyResults("No matching prospects", "Choose another branch or adjust your filters.") :
        emptyResults("No prospects yet", "Import a list to start tracking engagement."));
      if (!filtering) {
        const link = node("a", "Import a list", "button primary");
        link.href = "#lists";
        results.firstChild.append(link);
      }
    }
    results.scrollTop = 0;
    next = result.next;
    $("#prospect-pager").hidden = !next && pageCursors.length === 1;
    $("#prospect-previous").disabled = pageCursors.length === 1;
    $("#prospect-next").disabled = !next;
    $("#prospect-page").textContent = "Page " + pageCursors.length;
    draw();
  }

  function renderCluster(result) {
    $("#map-branches").hidden = !!stage;
    $("#map-hub").hidden = !!stage;
    $("#map-back").hidden = !stage;
    $("#graph-title").textContent = stage ? stageLabels[stage] + " prospects" : "Engagement stages";
    $("#graph-hint").textContent = stage ? "Open a point to see that prospect’s record." : "Choose a branch to open its prospects.";
    const cluster = $("#cluster-prospects");
    cluster.hidden = !stage;
    cluster.dataset.stage = stage;
    cluster.replaceChildren(...(stage ? result.records.map(record => {
      const name = record.name || record.company || "Unnamed prospect";
      const initials = name.trim().split(/\s+/).slice(0,2).map(part => part[0]).join("").toUpperCase();
      const point = node("button", initials, "cluster-point");
      point.type = "button";
      point.title = name;
      point.dataset.prospectId = record.id;
      point.dataset.called = String(Boolean(record.called));
      point.setAttribute("aria-label", name + (record.called ? ", called" : ", not called"));
      point.addEventListener("click", () => openDetail(record.id, point));
      return point;
    }) : []));
    if (stage && !result.records.length) cluster.append(node("p", "No prospects match these filters.", "cluster-empty"));
  }

  function drawCluster(ctx) {
    const cluster = $("#cluster-prospects");
    const points = $$(".cluster-point", cluster);
    const tone = getComputedStyle(cluster).getPropertyValue("--tone").trim();
    ctx.strokeStyle = tone;
    ctx.lineWidth = 1.2;
    ctx.globalAlpha = .34;
    const centers = points.map(p => [cluster.offsetLeft + p.offsetLeft + p.offsetWidth / 2,
                                    cluster.offsetTop + p.offsetTop + p.offsetHeight / 2]);
    for (const [i, [px,py]] of centers.entries()) {
      if (i % 8) {
        ctx.beginPath();
        ctx.moveTo(...centers[i-1]);
        ctx.lineTo(px,py);
        ctx.stroke();
      }
      if (i >= 8 && i % 2 === 0) {
        ctx.beginPath();
        ctx.moveTo(...centers[i-8]);
        ctx.lineTo(px,py);
        ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;
  }

  function draw() {
    const width = world.clientWidth;
    const height = world.clientHeight;
    if (!width || !height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = width * dpr;
    canvas.height = height * dpr;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (stage) {
      drawCluster(ctx);
      return;
    }
    const hub = $("#map-hub");
    const ox = hub.offsetLeft, oy = hub.offsetTop;
    for (const radius of [77, 104, 132]) {
      ctx.beginPath();
      ctx.arc(ox, oy, radius, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(190,222,170,0.10)";
      ctx.lineWidth = 1;
      ctx.stroke();
    }
    for (const [key, {button,total}] of branches) {
      const bx = button.offsetLeft, by = button.offsetTop;
      const mx = (ox + bx) / 2;
      const color = getComputedStyle(button).getPropertyValue("--tone").trim();
      ctx.beginPath();
      ctx.moveTo(ox,oy);
      ctx.bezierCurveTo(mx,oy,mx,by,bx,by);
      ctx.globalAlpha = stage === key ? .9 : total ? .54 : .22;
      ctx.strokeStyle = color;
      ctx.lineWidth = stage === key ? 2.7 : total ? 1.8 : 1.2;
      ctx.stroke();
      // The branch count is exact. Small points make its relative activity visible.
      const dots = total ? Math.min(13, 2 + Math.floor(Math.log2(total + 1))) : 0;
      for (let i = 0; i < dots; i++) {
        const t = .36 + (i / dots) * .50;
        const a = 1 - t;
        const px = a**3*ox + 3*a*a*t*mx + 3*a*t*t*mx + t**3*bx;
        const py = a**3*oy + 3*a*a*t*oy + 3*a*t*t*by + t**3*by;
        const offset = i % 2 ? 1 : -1;
        ctx.beginPath();
        ctx.arc(px + offset * (5 + i % 3), py + offset * (8 + i * 7 % 18), i % 3 ? 1.45 : 2.2, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
      }
      ctx.globalAlpha = 1;
    }
  }

  function transform() {
    world.style.transform = "translate(" + x + "px," + y + "px) scale(" + scale + ")";
    $("#map-zoom-out").disabled = scale <= .75;
    $("#map-zoom-in").disabled = scale >= 1.75;
  }

  function zoom(change) {
    scale = Math.min(1.75, Math.max(.75, scale + change));
    transform();
  }

  viewport.addEventListener("pointerdown", event => {
    if (event.button !== 0 || event.target.closest("button")) return;
    drag = {id:event.pointerId, fromX:event.clientX - x, fromY:event.clientY - y};
    viewport.setPointerCapture(event.pointerId);
    viewport.classList.add("panning");
  });
  viewport.addEventListener("pointermove", event => {
    if (drag?.id !== event.pointerId) return;
    x = Math.max(-viewport.clientWidth/2, Math.min(viewport.clientWidth/2,event.clientX - drag.fromX));
    y = Math.max(-viewport.clientHeight/2, Math.min(viewport.clientHeight/2,event.clientY - drag.fromY));
    transform();
  });
  viewport.addEventListener("lostpointercapture", () => {
    drag = null;
    viewport.classList.remove("panning");
  });

  function describeEvent(item) {
    if (item.kind === "call") return "Call · " + outcomes[item.value];
    if (item.kind === "stage") return item.value === "auto" ? "Automatic stage tracking restored" : "Moved to " + stageLabels[item.value];
    if (item.kind === "booking") return "Appointment booked";
    return channelName(item.value) + (item.kind === "reply" ? " reply" : " sent");
  }

  function displayDetail(record) {
    detail = record;
    $("#detail-name").textContent = record.name || record.company || "Unnamed prospect";
    $("#detail-company").textContent = [record.company, ...record.lists].filter(Boolean).join(" · ");
    const called = node("span", record.called ? "Called" : "Not called", record.called ? "call-tag called" : "call-tag");
    $("#detail-status").replaceChildren(stageTag(record.stage), called);
    const channels = $("#detail-channels");
    channels.replaceChildren(...record.channels.map(method => {
      const row = node("div", undefined, "detail-method");
      const info = node("span");
      info.append(node("strong", method.address), node("small", channelName(method.channel) + " · " +
        (method.suppressed ? "Opted out" : method.opted_in ? "Opted in" : "Consent unavailable")));
      const conversation = control("Open " + channelName(method.channel).toLowerCase() + " conversation", async () => {
        modal.close();
        location.hash = "inbox";
        await openThread(method.id);
      });
      row.append(info, conversation);
      return row;
    }));
    const stageSelect = stageForm.elements.stage;
    stageSelect.replaceChildren(new Option("Automatic tracking", ""), ...Object.entries(stageLabels).map(([key,label]) => new Option(label,key)));
    stageSelect.value = record.override ?? "";
    const history = $("#detail-activity");
    history.replaceChildren(...record.activity.map(item => {
      const line = node("li");
      const head = node("div", undefined, "activity-line");
      head.append(node("strong", describeEvent(item)), node("small", campaignDate(item.created)));
      line.append(head);
      if (item.note) line.append(node("p", item.note));
      return line;
    }));
    if (!record.activity.length) history.append(node("li", "No calls, messages, or bookings recorded yet.", "hint"));
  }

  function detailMessage(message, error = false) {
    const feedback = $("#detail-feedback");
    feedback.textContent = message;
    feedback.classList.toggle("error", error);
    feedback.hidden = false;
  }

  async function openDetail(id, trigger) {
    const request = ++detailRequest;
    trigger.setAttribute("aria-busy", "true");
    try {
      const record = await api("/api/prospects/" + id);
      if (request !== detailRequest || overview.hidden) return;
      callForm.reset();
      callRequest = crypto.randomUUID();
      detailTrigger = trigger;
      $("#detail-feedback").hidden = true;
      displayDetail(record);
      if (!modal.open) modal.showModal();
    } catch (error) {
      flash(error.message, true);
    } finally {
      trigger.removeAttribute("aria-busy");
    }
  }

  function saveDetail(form, path, values, success) {
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (!detail || event.submitter.disabled) return;
      const button = event.submitter;
      const id = detail.id;
      button.disabled = true;
      try {
        const updated = await api(path, {prospect_id:id, ...values(form.elements)});
        if (detail?.id === id && modal.open) {
          if (form === callForm) {
            callForm.reset();
            callRequest = crypto.randomUUID();
          }
          displayDetail(updated);
          detailMessage(success);
        }
        refreshMap();
      } catch (error) {
        if (detail?.id === id && modal.open) detailMessage(error.message, true);
      } finally {
        button.disabled = false;
      }
    });
  }

  search.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(changeFilters, 220);
  });
  list.addEventListener("change", changeFilters);
  calls.addEventListener("change", changeFilters);
  $("#map-refresh").addEventListener("click", event => run(event.currentTarget, refresh));
  $("#map-hub").addEventListener("click", () => pickStage(""));
  $("#map-back").addEventListener("click", () => pickStage(""));
  $("#map-zoom-in").addEventListener("click", () => zoom(.25));
  $("#map-zoom-out").addEventListener("click", () => zoom(-.25));
  $("#map-reset").addEventListener("click", () => {
    scale = 1;
    x = y = 0;
    transform();
  });
  $("#prospect-next").addEventListener("click", () => {
    if (!next) return;
    pageCursors.push(next);
    next = null;
    refreshMap();
  });
  $("#prospect-previous").addEventListener("click", () => {
    if (pageCursors.length < 2) return;
    pageCursors.pop();
    refreshMap();
  });
  modal.addEventListener("close", () => {
    const updated = $$("[data-prospect-id='" + detail?.id + "']").find(el => el.offsetParent);
    (updated || detailTrigger)?.focus();
    detail = null;
  });
  saveDetail(stageForm, "/api/prospects/stage", e => ({stage:e.stage.value}), "Pipeline stage saved.");
  saveDetail(callForm, "/api/prospects/call", e => ({
    outcome:e.outcome.value, note:e.note.value, request_id:callRequest,
  }), "Call logged.");

  new ResizeObserver(draw).observe(world);
  document.addEventListener("gd:navigate", event => {
    if (event.detail === "overview") refreshMap();
  });
  document.addEventListener("gd:refresh", () => {
    updateFilters();
    refreshMap();
  });
  if (state) {
    updateFilters();
    refreshMap();
  }
})();

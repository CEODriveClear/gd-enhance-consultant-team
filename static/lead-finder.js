"use strict";

(() => {
  const view = $('[data-view="leads"]');
  const searchForm = $("#lead-search");
  const enrichForm = $("#lead-enrich");
  const saveForm = $("#lead-save");
  const path = "/api/lead-finder";
  const selected = new Set();
  const statusLabels = {
    verified:"Verified", unverified:"Publicly listed · unverified", catch_all:"Catch-all",
    invalid:"Invalid", unavailable:"Verification unavailable",
  };
  const active = new Set(["queued","running"]);
  const rowFingerprints = new WeakMap();
  function itemFingerprint(item) {
    return `${item.id}|${item.name}|${item.email || ""}|${item.email_status || ""}|${item.enrichment || ""}|${item.enrichment_detail || ""}|${item.known ? 1 : 0}|${item.phone || ""}|${item.website || ""}`;
  }
  let config, report, runId = 0, timer, pendingQuote, sequence = 0;
  let reportRequest, configRequest;
  const visible = () => !view.hidden && location.hash.startsWith("#leads/businesses") && !document.hidden && state?.mode !== "locked";

  function setupChoices() {
    const fields = searchForm.elements;
    const current = fields.source.value;
    fields.source.replaceChildren(
      new Option(config.demo ? "Sample local listings" : "Overture · business locations","local"),
      new Option("Hunter · headquarters","hunter"),
    );
    for (const option of fields.source.options) option.disabled = !config[option.value];
    fields.source.value = config[current] ? current : config.local ? "local" : config.hunter ? "hunter" : "local";
    fields.size.replaceChildren(new Option("Any size",""), ...config.sizes.map(size => new Option(size + " employees",size)));
    enrichForm.elements.department.replaceChildren(new Option("Any business inbox",""),
      ...config.departments.map(name => new Option(name.charAt(0).toUpperCase() + name.slice(1),name)));
    const setup = $("#lead-setup");
    setup.hidden = false;
    if (config.demo) setup.textContent = "Synthetic preview results. No provider calls or outreach are sent.";
    else if (!config.local && !config.hunter) setup.textContent = "Set LEAD_PLACES_FILE for local listings or HUNTER_API_KEY for headquarters search.";
    else if (!config.local) setup.textContent = "For business locations and radius search, load an Overture catalog and set LEAD_PLACES_FILE.";
    else if (!config.hunter) setup.textContent = "Set HUNTER_API_KEY to enable Hunter lookup and verification.";
    else setup.hidden = true;
    searchForm.querySelector('button[type="submit"]').disabled = !config.local && !config.hunter;
    $("#lead-hunter-fallback").hidden = !config.hunter;
    $("#lead-hunter-verify").hidden = !config.hunter;
    $("#lead-department").hidden = !config.hunter || !enrichForm.elements.use_hunter.checked;
    scopeChanged();
  }

  function scopeChanged() {
    const headquarters = searchForm.elements.source.value === "hunter";
    $("#lead-radius-filter").hidden = headquarters;
    $("#lead-size-filter").hidden = !headquarters;
    searchForm.elements.radius.disabled = headquarters;
    searchForm.elements.size.disabled = !headquarters;
  }

  function listChoices() {
    const {list_id:listControl} = saveForm.elements;
    const current = listControl.value;
    listControl.replaceChildren(new Option("New list","0"), ...state.lists.map(list => new Option(list.name,list.id)));
    if ([...listControl.options].some(option => option.value === current)) listControl.value = current;
    $("#lead-list-name").hidden = listControl.value !== "0";
    saveForm.elements.list_name.required = listControl.value === "0";
  }

  function displayRuns(runs) {
    const picker = $("#lead-run");
    picker.replaceChildren(new Option("Choose a search",""), ...runs.map(r =>
      new Option(r.niche + " · " + r.location, r.id)));
    picker.value = runId ? String(runId) : "";
  }

  function clearQuote() {
    pendingQuote = null;
    $("#lead-quote").hidden = true;
    enrichForm.querySelector('button[type="submit"]').textContent = selected.size &&
      report?.results.some(item => selected.has(item.id) && ["failed","review","cancelled"].includes(item.enrichment)) ?
      "Retry enrichment" : "Enrich selected";
  }

  function selectionChanged() {
    $("#lead-selected").textContent = selected.size.toLocaleString() + " selected";
    for (const form of [enrichForm,saveForm]) form.querySelector('button[type="submit"]').disabled = !selected.size;
    clearQuote();
  }

  function link(text,url) {
    if (url && !config.demo) {
      try {
        const address = new URL(url);
        if (address.protocol === "https:" || address.protocol === "http:") {
          const el = node("a",text);
          el.href = address.href;
          el.target = "_blank";
          el.rel = "noopener noreferrer";
          return el;
        }
      } catch {
        // Provider metadata can omit a usable source URL.
      }
    }
    return node("span",text);
  }

  function leadRow(item) {
    const row = node("tr");
    row.dataset.leadRow = item.id;
    const cell = () => { const td = node("td"); row.append(td); return td; };
    const check = document.createElement("input");
    check.type = "checkbox";
    check.checked = selected.has(item.id);
    check.dataset.leadCheck = item.id;
    check.setAttribute("aria-label","Select " + item.name);
    check.addEventListener("change",() => {
      if (check.checked) selected.add(item.id); else selected.delete(item.id);
      selectionChanged();
    });
    cell().append(check);
    cell().append(node("strong",item.name),node("small",item.category || "Category unavailable"));
    const source = node("small");
    source.append(link(item.source,item.source_url));
    if (item.attribution && item.attribution !== "Synthetic preview records") source.append(" · " + item.attribution);
    row.cells[1].append(source);
    if (item.license_url && !config.demo) {
      const text = node("small");
      text.append(link(item.license || "Source terms",item.license_url));
      row.cells[1].append(text);
    }
    cell().append(node("span",item.location || "Address unavailable"),node("small",item.location_type));
    const channels = cell();
    if (item.website) channels.append(link(new URL(item.website).hostname,item.website));
    if (item.phone) channels.append(node("small",item.phone));
    if (!item.website && !item.phone) channels.textContent = "Unavailable";
    const email = cell();
    if (item.email) email.append(node("span",item.email));
    const status = node("small",item.email ? statusLabels[item.email_status] : "No work email found","email-status");
    status.dataset.status = item.email_status;
    email.append(status);
    if (item.email_source) {
      const attribution = node("small");
      attribution.append(link(item.email_source,item.email_source_url));
      email.append(attribution);
    }
    if (item.enrichment && item.enrichment !== "done") {
      email.append(node("small",item.enrichment_detail || (active.has(item.enrichment) ? "Enrichment " + item.enrichment : item.enrichment)));
    }
    cell().append(node("span",item.known ? "In CRM" : "New"));
    return row;
  }

  function render() {
    const items = report.results;
    const inFlight = items.filter(item => active.has(item.enrichment)).length;
    const enriched = items.filter(item => item.enrichment === "done").length;
    const messages = [items.length.toLocaleString() + (items.length === 1 ? " business" : " businesses")];
    if (active.has(report.status)) messages.push("Searching" + (report.checked ? " · " + report.checked + " checked" : "…"));
    if (inFlight) messages.push(inFlight + " enriching");
    if (enriched) messages.push(enriched + " enriched");
    if (report.partial) messages.push("Partial results");
    if (report.detail) messages.push(report.detail);
    const progress = $("#lead-progress");
    const summary = messages.join(" · ");
    if (progress.textContent !== summary) progress.textContent = summary;
    $("#lead-cancel").hidden = !active.has(report.status) && !inFlight;
    $("#lead-resume").hidden = !["failed","cancelled"].includes(report.status);
    $("#lead-export").hidden = !items.length;
    $("#lead-export").href = path + "/" + report.id + "/export";
    $("#lead-actions").hidden = !items.length;
    const rows = $("#lead-results");
    const focused = document.activeElement?.dataset?.leadCheck;
    const rendered = new Map([...rows.rows].map(row => [row.dataset.leadRow,row]));
    for (const item of items) {
      const previous = rendered.get(String(item.id));
      const fingerprint = itemFingerprint(item);
      if (previous && rowFingerprints.get(previous) === fingerprint) {
        rendered.delete(String(item.id));
        continue;
      }
      const row = leadRow(item);
      rowFingerprints.set(row, fingerprint);
      if (previous) previous.replaceWith(row);
      else rows.append(row);
      rendered.delete(String(item.id));
    }
    for (const row of rendered.values()) row.remove();
    if (focused && document.activeElement === document.body) rows.querySelector('[data-lead-check="' + focused + '"]')?.focus();
    if (!pendingQuote) selectionChanged();
    clearTimeout(timer);
    if (visible() && (active.has(report.status) || inFlight)) timer = setTimeout(() => void refreshReport(), 650);
  }

  async function refreshReport() {
    if (!runId || !visible()) return;
    clearTimeout(timer);
    reportRequest?.abort();
    const controller = new AbortController();
    reportRequest = controller;
    const request = ++sequence;
    try {
      const result = await api(path + "/" + runId, undefined, {signal: controller.signal});
      if (request !== sequence || !visible()) return;
      report = result;
      render();
    } catch (error) {
      if (request === sequence && !controller.signal.aborted) $("#lead-progress").textContent = error.message;
    } finally {
      if (reportRequest === controller) reportRequest = undefined;
    }
  }

  async function chooseRun(id) {
    clearTimeout(timer);
    reportRequest?.abort();
    runId = Number(id);
    $("#lead-run").value = String(runId);
    selected.clear();
    report = null;
    sequence++;
    $("#lead-results").replaceChildren();
    $("#lead-progress").textContent = runId ? "Loading search…" : "Start a search to see businesses here.";
    for (const id of ["lead-cancel","lead-resume","lead-export","lead-actions"]) $("#" + id).hidden = true;
    selectionChanged();
    if (runId) await refreshReport();
  }

  async function activate() {
    if (!state || !visible() || configRequest) return;
    const controller = new AbortController();
    configRequest = controller;
    try {
      const data = await api(path, undefined, {signal: controller.signal});
      if (!visible()) return;
      config = data;
      setupChoices();
      listChoices();
      if (!runId && config.runs.length) runId = config.runs[0].id;
      displayRuns(config.runs);
      if (runId) await refreshReport();
    } catch (error) {
      if (!controller.signal.aborted) $("#lead-progress").textContent = error.message;
    } finally {
      if (configRequest === controller) configRequest = undefined;
    }
  }

  function pausePolling() {
    clearTimeout(timer);
    reportRequest?.abort();
    configRequest?.abort();
    configRequest = undefined;
  }

  listen(searchForm,async e => {
    const submitted = {source:e.source.value,niche:e.niche.value,location:e.location.value,keywords:e.keywords.value,
                       radius:e.radius.disabled ? 0 : Number(e.radius.value || 0),size:e.size.disabled ? "" : e.size.value};
    const result = await api(path + "/search",submitted);
    const latest = {id:result.id,...submitted};
    config.runs.unshift(latest);
    displayRuns(config.runs);
    await chooseRun(result.id);
  });
  listen(enrichForm,async e => {
    const submitted = {run_id:runId,ids:[...selected],use_hunter:e.use_hunter.checked,
      verify:e.verify.checked,department:e.use_hunter.checked ? e.department.value : ""};
    const fingerprint = JSON.stringify(submitted);
    const quoted = pendingQuote?.fingerprint === fingerprint ? pendingQuote : null;
    if (submitted.use_hunter || submitted.verify) {
      if (!quoted) {
        const quote = await api(path + "/quote",submitted);
        if (quote.searches || quote.verifications) {
          pendingQuote = {fingerprint,...quote};
          $("#lead-quote").textContent = "Up to " + quote.searches + " search credits and " + quote.verifications +
            " verifications. Verification uses 0.5 credits each on a unified plan.";
          $("#lead-quote").hidden = false;
          enrichForm.querySelector('button[type="submit"]').textContent = "Confirm paid enrichment";
          return;
        }
      } else {
        Object.assign(submitted,{confirm_credits:true,max_searches:quoted.searches,max_verifications:quoted.verifications});
      }
    }
    await api(path + "/enrich",submitted);
    clearQuote();
    await refreshReport();
  });
  listen(saveForm,async e => {
    const result = await api(path + "/save",{run_id:runId,ids:[...selected],list_id:Number(e.list_id.value),list_name:e.list_name.value});
    flash(result.created + " saved to the pipeline · " + result.existing + " already in CRM" +
      (result.conflicts ? " · " + result.conflicts + " matching conflicts need review" : ""));
    await refresh();
    await refreshReport();
  });
  $("#lead-run").addEventListener("change",event => void chooseRun(event.target.value));
  searchForm.elements.source.addEventListener("change",scopeChanged);
  enrichForm.addEventListener("change",() => {
    $("#lead-department").hidden = !enrichForm.elements.use_hunter.checked;
    clearQuote();
  });
  saveForm.elements.list_id.addEventListener("change",() => {
    const fresh = saveForm.elements.list_id.value === "0";
    $("#lead-list-name").hidden = !fresh;
    saveForm.elements.list_name.required = fresh;
  });
  $("#lead-select-all").addEventListener("click",() => {
    for (const item of report.results) selected.add(item.id);
    for (const el of $$("[data-lead-check]",view)) el.checked = true;
    selectionChanged();
  });
  $("#lead-clear").addEventListener("click",() => {
    selected.clear();
    for (const el of $$("[data-lead-check]",view)) el.checked = false;
    selectionChanged();
  });
  for (const name of ["cancel","resume"]) {
    $("#lead-" + name).addEventListener("click",event => run(event.currentTarget,async () => {
      await api(path + "/" + name,{run_id:runId});
      await refreshReport();
    }));
  }
  $("#lead-export").addEventListener("click",event => {
    event.preventDefault();
    void run(null,async () => {
      const response = await fetch(path + "/" + runId + "/export");
      if (!response.ok) throw Error("The CSV export could not be prepared.");
      const url = URL.createObjectURL(await response.blob());
      const download = document.createElement("a");
      download.href = url;
      download.download = "business-search.csv";
      download.click();
      setTimeout(() => URL.revokeObjectURL(url),1000);
    });
  });
  document.addEventListener("gd:navigate",event => {
    if (event.detail === "leads" && visible()) void activate();
    else {
      pausePolling();
      if (event.detail !== "leads") {
        report = null;
        $("#lead-results")?.replaceChildren();
      }
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!visible()) pausePolling();
    else if (config && runId) void refreshReport();
    else void activate();
  });
  document.addEventListener("gd:refresh",() => {
    if (view.hidden || state?.mode === "locked") return;
    if (config) listChoices();
    else void activate();
  });
  if (!view.hidden && state) void activate();
})();

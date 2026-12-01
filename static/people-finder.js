(() => {
  "use strict";
  const base = "/api/leadfinder";
  const find = id => document.getElementById("people-" + id);
  const node = (tag, text) => {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    return element;
  };
  const groups = [
    ["Role and seniority", "title", "level", "department"],
    ["Location", "location"], ["Industry", "industry", "subIndustry"],
    ["Business type", "businessType"], ["Customer type", "customerType"],
    ["Keywords", "keywords"], ["Employees", "employees"], ["Revenue", "revenue"],
    ["Similar companies", "lookalikeDomain"], ["Company domains", "domains"],
    ["Website visitors", "websiteVisitors"], ["Open roles", "jobListing"],
    ["Name", "name"], ["Company name", "companyName"], ["Technologies", "technologies"],
    ["Signals", "signals"], ["Company news", "news"], ["Funding", "fundingType"],
  ];
  const options = {
    skipOwnedLeads: "Skip acquired profiles", showOneLeadPerCompany: "One person per company",
    excludeOversaturated: "Exclude frequently contacted", neverBeenEmailed: "Never emailed",
    hasRepliedToColdEmail: "Has replied before",
  };
  const labels = {title: "Job titles", level: "Management levels", department: "Departments",
    industry: "Industries", subIndustry: "Sub-industries", businessType: "Business types",
    customerType: "Customer types", keywords: "Keywords", jobListing: "Open roles", companyName: "Company names"};
  let config, configRequest, timer, pending, searchState = {}, result, selected = new Set();
  let mountedHash, active = false;
  const controls = [];
  const add = (parent, label, element) => {
    const wrapper = node("label", label);
    wrapper.append(element);
    parent.append(wrapper);
    return element;
  };
  function select(choices, multiple = false) {
    const field = node("select");
    field.multiple = multiple;
    for (const [value, title] of Array.isArray(choices)
      ? choices.map(value => [value, value.replaceAll("_", " ")]) : Object.entries(choices)) {
      field.add(new Option(title, value));
    }
    return field;
  }
  const split = value => [...new Set(value.split(/[,\n]/).map(item => item.trim()).filter(Boolean))];
  const asMap = values => Object.fromEntries(values.map(value => [value, true]));
  const keys = value => Object.keys(value || {});
  function listControl(parent, label, choices) {
    const field = add(parent, label, choices ? select(choices, true) : node("input"));
    if (!choices) field.placeholder = "Separate with commas";
    return {
      read: () => asMap(choices ? Array.from(field.selectedOptions, option => option.value) : split(field.value)),
      write: value => {
        if (choices) for (const option of field.options) option.selected = keys(value).includes(option.value);
        else field.value = keys(value).join(", ");
      },
    };
  }
  function placeControl(parent, label) {
    const input = add(parent, label, node("input"));
    input.type = "search";
    input.placeholder = "Type a city or region";
    const suggestions = node("div"), chips = node("div");
    suggestions.className = chips.className = "people-chips";
    parent.append(suggestions, chips);
    let entries = {}, abort, delay;
    const paint = () => chips.replaceChildren(...Object.entries(entries).map(([label]) => {
      const chip = node("button", label + " ×");
      chip.type = "button";
      chip.className = "secondary people-chip";
      chip.setAttribute("aria-label", "Remove " + label);
      chip.onclick = () => { delete entries[label]; paint(); input.focus(); schedule(); };
      return chip;
    }));
    input.addEventListener("input", () => {
      clearTimeout(delay);
      abort?.abort();
      suggestions.replaceChildren();
      const query = input.value.trim();
      if (query.length < 2) return;
      delay = setTimeout(async () => {
        abort = new AbortController();
        try {
          const {places} = await api(base + "/places?q=" + encodeURIComponent(query), undefined, {signal: abort.signal});
          suggestions.replaceChildren(...places.map(place => {
            const button = node("button", place.label);
            button.type = "button";
            button.className = "secondary people-chip";
            button.onclick = () => {
              entries[place.label] = place;
              input.value = "";
              suggestions.replaceChildren();
              paint();
              input.focus();
              schedule();
            };
            return button;
          }));
          if (!places.length) suggestions.textContent = "No matching places";
        } catch (error) {
          if (error.name !== "AbortError") suggestions.textContent = error.message;
        }
      }, 275);
    });
    return {read: () => entries, write: value => { entries = {...value}; paint(); }};
  }
  function buildControl(parent, field) {
    const [key, , kind, taxonomy] = field;
    const label = labels[key] || groups.find(group => group.includes(key))[0];
    const choices = config.taxonomy[taxonomy];
    if (kind === "options") return listControl(parent, label, choices);
    if (["split", "title", "keywords", "places"].includes(kind)) {
      const lookup = kind === "places" ? placeControl : listControl;
      const inputs = {include: lookup(parent, "Include " + label.toLowerCase(), choices)};
      if (key !== "jobListing" || config.capabilities.listing_exclusions) {
        inputs.exclude = lookup(parent, "Exclude " + label.toLowerCase(), choices);
      }
      const modes = {
        title: [["includeMode", "Included titles match", "title_match_modes"], ["excludeMode", "Excluded titles match", "title_match_modes"]],
        keywords: [["includeMode", "Include keywords using", "keyword_include_modes"]],
        places: [["mode", "Location refers to", "location_mode"]],
      };
      const modeInputs = (modes[kind] || []).map(([name, title, source]) =>
        [name, add(parent, title, select(config.taxonomy[source]))]);
      return {
        read: () => {
          const value = Object.fromEntries(Object.entries(inputs).map(([part, input]) => [part, input.read()]));
          if (!Object.values(value).some(items => keys(items).length)) return {};
          for (const [name, input] of modeInputs) value[name] = input.value;
          return value;
        },
        write: (value = {}) => {
          for (const [part, input] of Object.entries(inputs)) input.write(value[part]);
          for (const [name, input] of modeInputs) input.value = value[name] || input.options[0].value;
        },
      };
    }
    if (kind === "ranges") {
      const presets = listControl(parent, "Employee ranges", choices);
      const op = add(parent, "Custom range", select({"": "None", gte: "At least", lte: "At most", between: "Between"}));
      const min = add(parent, "Minimum employees", node("input"));
      const max = add(parent, "Maximum employees", node("input"));
      for (const field of [min, max]) { field.type = "number"; field.min = 0; field.max = 10_000_000; }
      let other = [];
      const update = () => {
        min.parentElement.hidden = !op.value || op.value === "lte";
        max.parentElement.hidden = !op.value || op.value === "gte";
      };
      op.addEventListener("change", update);
      update();
      return {
        read: () => {
          const customRanges = [...other];
          if (op.value && (op.value === "lte" || min.value !== "") && (op.value === "gte" || max.value !== "")) {
            const range = {op: op.value};
            if (op.value !== "lte") range.min = Number(min.value);
            if (op.value !== "gte") range.max = Number(max.value);
            customRanges.unshift(range);
          }
          return {include: presets.read(), customRanges};
        },
        write: (value = {}) => {
          const [first, ...rest] = value.customRanges || [];
          const editable = first && first.op !== "preset_between";
          other = editable ? rest : value.customRanges || [];
          presets.write(value.include);
          op.value = editable ? first.op : "";
          min.value = editable ? first.min ?? "" : "";
          max.value = editable ? first.max ?? "" : "";
          update();
        },
      };
    }
    if (kind === "signals") {
      const choicesControl = listControl(parent, "Signal categories", choices);
      const days = add(parent, "Within days", node("input"));
      days.type = "number";
      days.min = 1;
      days.max = 365;
      const words = add(parent, "Signal keywords", node("input"));
      let loaded = [], loadedDays = "", loadedWords = "";
      return {
        read: () => keys(choicesControl.read()).map(key => {
          const old = loaded.find(signal => (signal.key || signal) === key);
          if (old && loadedDays === days.value && loadedWords === words.value) return old;
          return {key, period_days: Number(days.value || 30), keywords: split(words.value)};
        }),
        write: (value = []) => {
          loaded = value;
          choicesControl.write(asMap(value.map(signal => signal.key || signal)));
          days.value = loadedDays = value[0]?.period_days || "30";
          words.value = loadedWords = value[0]?.keywords?.join(", ") || "";
        },
      };
    }
    const input = add(parent, label, node("input"));
    if (kind === "boolean") input.type = "checkbox";
    return {read: () => kind === "boolean" ? input.checked : input.value.trim(),
      write: value => { if (kind === "boolean") input.checked = !!value; else input.value = value || ""; }};
  }
  function buildFilters() {
    for (const [title, ...fields] of groups) {
      const detail = node("details"), summary = node("summary", title), body = node("div");
      body.className = "people-controls-stack";
      detail.append(summary, body);
      find("controls").append(detail);
      for (const key of fields) {
        controls.push({key, summary, ...buildControl(body, config.fields.find(field => field[0] === key))});
      }
    }
    for (const [key, title] of Object.entries(options)) {
      if (!config.capabilities.quality && !["skipOwnedLeads", "showOneLeadPerCompany"].includes(key)) continue;
      const label = node("label"), input = node("input"), caption = node("span", title);
      label.className = "check";
      input.type = "checkbox";
      label.append(input, caption);
      find("options").append(label);
      controls.push({key, caption, read: () => input.checked, write: value => {input.checked = !!value;}});
    }
  }
  function nonempty(value) {
    return value && (typeof value !== "object" || Object.values(value).some(nonempty));
  }
  function readFilters() {
    return Object.fromEntries(controls.map(control => [control.key, control.read()])
      .filter(([key, value]) => key !== "employees" ? nonempty(value) : nonempty(value.include) || value.customRanges.length));
  }
  function syncFilters() {
    const summaries = new Set();
    let count = 0;
    for (const control of controls) {
      control.write(searchState[control.key]);
      if (control.summary) {
        if (nonempty(searchState[control.key])) summaries.add(control.summary);
      } else if (searchState[control.key]) count++;
    }
    for (const control of controls) if (control.summary) control.summary.dataset.active = summaries.has(control.summary);
    count += summaries.size;
    find("clear").textContent = count ? "Clear " + count + " filters" : "Clear all";
  }
  function restore() {
    try {
      const q = new URLSearchParams(location.hash.split("?")[1] || "").get("q");
      const value = q ? JSON.parse(q) : {};
      return value && typeof value === "object" && !Array.isArray(value) ? value : {};
    } catch {
      return {};
    }
  }
  function updateUrl(push, searching = true) {
    const suffix = searching ? "/people?q=" + encodeURIComponent(JSON.stringify(searchState)) : "";
    mountedHash = "#leads" + suffix;
    history[push ? "pushState" : "replaceState"](null, "", mountedHash);
  }
  function schedule() {
    pending?.abort();
    clearTimeout(timer);
    timer = setTimeout(() => void preview(readFilters(), true), 400);
  }
  function paintTable(rows) {
    find("result-rows").replaceChildren(...rows.map(row => {
      const tr = node("tr");
      const check = node("input");
      check.type = "checkbox";
      check.checked = selected.has(row.id);
      check.setAttribute("aria-label", "Select " + (row.fullName || "withheld profile at " + row.companyName));
      check.onchange = () => {
        if (check.checked) selected.add(row.id);
        else selected.delete(row.id);
        paintCount();
      };
      check.disabled = !config.capabilities.selection;
      const cell = node("td"), name = node("td", row.identityHidden ? "Profile withheld" : row.fullName || "Name unavailable");
      cell.append(check);
      if (row.isOwned) {
        const badge = node("span", "Acquired");
        badge.className = "people-owned";
        name.append(node("br"), badge);
      }
      const linkCell = node("td", "—");
      if (!row.identityHidden && /^(https:\/\/)?(www\.)?linkedin\.com\/in\/[a-z0-9_%.-]+\/?$/i.test(row.linkedIn)) {
        const link = node("a", "Profile");
        link.href = row.linkedIn.startsWith("https://") ? row.linkedIn : "https://" + row.linkedIn;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.setAttribute("aria-label", "LinkedIn profile for " + row.fullName);
        linkCell.replaceChildren(link);
      }
      tr.append(cell, name, node("td", row.jobTitle || "—"), node("td", row.companyName || "—"),
        node("td", row.location || "—"), linkCell);
      return tr;
    }));
  }
  function paintCount() {
    const all = find("select-all");
    all.disabled = !config.capabilities.selection || !result?.leads.length;
    all.checked = selected.size > 0 && selected.size === result?.leads.length;
    all.indeterminate = selected.size > 0 && !all.checked;
    find("clear-selection").hidden = !selected.size;
    find("result-count").textContent = selected.size ? selected.size + " selected" : (result?.label || "0") + " results";
    find("convert").textContent = selected.size ? "Add selected" : "Add to lists";
  }
  async function preview(filters, writeUrl) {
    clearTimeout(timer);
    pending?.abort();
    const controller = new AbortController();
    pending = controller;
    selected.clear();
    result = null;
    find("landing").hidden = true;
    find("results").hidden = false;
    find("result-bar").hidden = true;
    find("result-table").hidden = false;
    find("preview-note").hidden = true;
    find("result-status").textContent = "Searching profiles…";
    find("result-table").setAttribute("aria-busy", "true");
    find("result-rows").replaceChildren(...Array.from({length: 5}, () => {
      const row = node("tr");
      row.setAttribute("aria-hidden", "true");
      for (let column = 0; column < 6; column++) {
        const cell = node("td"), placeholder = node("span");
        placeholder.className = "people-skeleton";
        cell.append(placeholder);
        row.append(cell);
      }
      return row;
    }));
    try {
      const next = await api(base + "/preview", {state: filters}, {signal: controller.signal});
      if (controller !== pending || !active) return;
      result = next;
      searchState = result.state;
      if (writeUrl) updateUrl(true);
      syncFilters();
      find("result-status").textContent = result.total
        ? result.label + " results" : "No profiles match. Try removing a filter.";
      find("result-table").hidden = !result.leads.length;
      find("preview-note").hidden = !result.leads.length;
      find("result-bar").hidden = !result.total;
      paintTable(result.leads);
      paintCount();
      if (config.capabilities.quality) {
        api(base + "/quality-counts", {state: searchState}, {signal: controller.signal}).then(counts => {
          if (controller !== pending) return;
          for (const {key, caption} of controls) {
            const count = counts[config.options[key]]?.matching;
            if (caption && count !== undefined) caption.textContent = options[key] + " (" + count + ")";
          }
        }).catch(() => {});
      }
    } catch (error) {
      if (controller === pending && error.name !== "AbortError") {
        find("result-table").hidden = true;
        find("result-status").textContent = error.message;
      }
    } finally {
      if (controller === pending) find("result-table").removeAttribute("aria-busy");
    }
  }
  async function enter(page) {
    const people = page === "leads" && !location.hash.startsWith("#leads/businesses");
    active = people;
    scheduleJobUpdates(people || page === "lists");
    find("credit-button").hidden = !people;
    if (page === "leads") {
      find("workspace").hidden = !people;
      document.getElementById("lead-business-workspace").hidden = people;
      find("mode").setAttribute("aria-current", String(people));
      find("business-mode").setAttribute("aria-current", String(!people));
    }
    if (!people) { pending?.abort(); clearTimeout(timer); mountedHash = undefined; return; }
    try {
      configRequest ||= api(base + "/taxonomy");
      const loaded = await configRequest;
      if (!active) return;
      if (!config) {
        config = loaded;
        buildFilters();
        void refreshCredits();
        find("provider-label").textContent = config.capabilities.mode === "mock" ? "Demo catalog" : "People Search";
      }
      if (mountedHash === location.hash) return;
      mountedHash = location.hash;
      searchState = restore();
      syncFilters();
      if (location.hash.includes("?q=")) void preview(searchState, false);
      else { find("landing").hidden = false; find("results").hidden = true; }
    } catch (error) {
      configRequest = null;
      flash(error.message, true);
    }
  }
  find("filters").addEventListener("submit", event => {
    event.preventDefault();
    if (config) void preview(readFilters(), true);
  });
  find("filters").addEventListener("change", event => {
    if (config && event.target.type !== "search") schedule();
  });
  find("clear").onclick = () => {
    searchState = {};
    syncFilters();
    if (config) void preview({}, true);
  };
  find("back").onclick = () => {
    clearTimeout(timer);
    pending?.abort();
    updateUrl(true, false);
    find("landing").hidden = false;
    find("results").hidden = true;
    find("filters").querySelector("summary")?.focus();
  };
  find("select-all").onchange = event => {
    selected = new Set(event.target.checked ? result.leads.map(row => row.id) : []);
    paintTable(result.leads);
    paintCount();
  };
  find("clear-selection").onclick = () => {
    selected.clear();
    paintTable(result.leads);
    paintCount();
    find("select-all").focus();
  };
  const savedPath = base + "/saved-searches";
  let savedEntry;
  let libraryVersion = 0;
  async function library(recent = false) {
    const version = ++libraryVersion;
    const list = find("library-items");
    const status = find("library-status");
    list.replaceChildren();
    status.textContent = "Loading searches…";
    find("library-recent").setAttribute("aria-pressed", String(recent));
    find("library-saved").setAttribute("aria-pressed", String(!recent));
    try {
      const {searches} = await api(recent ? base + "/recent-searches" : savedPath);
      if (version !== libraryVersion) return;
      status.textContent = searches.length ? "" : "No searches here yet.";
      list.replaceChildren(...searches.map(entry => {
        const card = node("div"), name = node("button", entry.name);
        card.className = "people-library-row";
        name.type = "button";
        name.className = "secondary";
        name.onclick = () => {
          find("search-library").close();
          void preview(entry.state, true);
        };
        card.append(name);
        if (recent) {
          card.append(node("time", new Date(entry.updated * 1000).toLocaleDateString()));
        } else {
          const edit = node("button", "Edit"), remove = node("button", "Delete");
          for (const button of [edit, remove]) {
            button.className = "secondary";
            button.setAttribute("aria-label", button.textContent + " " + entry.name);
          }
          edit.onclick = () => {
            find("search-library").close();
            openSave(entry);
          };
          remove.onclick = async () => {
            if (!window.confirm("Delete the saved search “" + entry.name + "”?")) return;
            try {
              await saveRequest("DELETE", savedPath + "/" + entry.id);
              await library();
            } catch (error) { status.textContent = error.message; }
          };
          card.append(edit, remove);
        }
        return card;
      }));
    } catch (error) {
      if (version === libraryVersion) status.textContent = error.message;
    }
  }
  async function saveRequest(method, url, data) {
    const response = await fetch(url, {method, headers: {"Content-Type": "application/json", "X-GD-Request": "1"},
      body: data === undefined ? undefined : JSON.stringify(data)});
    const payload = await response.json();
    if (!response.ok) throw Error(payload.error);
    return payload;
  }
  function openSave(entry) {
    if (!config) return;
    savedEntry = entry;
    find("save-name").value = entry?.name || [...keys(searchState.keywords?.include), ...keys(searchState.title?.include)]
      .join(" · ").slice(0, 100) || "People search";
    find("save-replace-wrap").hidden = !entry;
    find("save-replace").checked = false;
    find("save-status").textContent = "";
    find("save-dialog").showModal();
  }
  find("show-searches").onclick = () => {
    find("search-library").showModal();
    void library();
  };
  find("library-saved").onclick = () => void library();
  find("library-recent").onclick = () => void library(true);
  find("library-close").onclick = () => find("search-library").close();
  find("save-search").onclick = () => openSave();
  find("save-close").onclick = () => find("save-dialog").close();
  find("save-form").onsubmit = async event => {
    event.preventDefault();
    const button = event.submitter;
    button.disabled = true;
    try {
      const data = {name: find("save-name").value};
      if (!savedEntry || find("save-replace").checked) data.state = readFilters();
      await saveRequest(savedEntry ? "PATCH" : "POST", savedEntry ? savedPath + "/" + savedEntry.id : savedPath, data);
      find("save-dialog").close();
      flash("Search saved.");
    } catch (error) { find("save-status").textContent = error.message; }
    finally { button.disabled = false; }
  };
  find("ai-form").onsubmit = async event => {
    event.preventDefault();
    if (!config) return;
    const button = event.submitter;
    button.disabled = true;
    find("ai-status").textContent = "Reading your audience…";
    try {
      const {state: parsed} = await api(base + "/ai-filters", {sentence: find("ai-sentence").value});
      if (!active) return;
      searchState = parsed;
      syncFilters();
      for (const {summary} of controls) if (summary) summary.parentElement.open = summary.dataset.active === "true";
      find("ai-status").textContent = "";
      await preview(parsed, true);
    } catch (error) { find("ai-status").textContent = error.message; }
    finally { button.disabled = false; }
  };
  for (const button of document.querySelectorAll(".people-suggestion")) {
    button.onclick = () => {
      find("ai-sentence").value = button.textContent;
      find("ai-form").requestSubmit(find("ai-form").querySelector("button"));
    };
  }
  let creditInfo;
  async function refreshCredits() {
    try {
      creditInfo = await api("/api/credits");
      find("credit-button").textContent = creditInfo.mode === "mock"
        ? creditInfo.balance.toLocaleString() + " demo credits" : "Provider billing";
    } catch (error) {
      flash(error.message, true);
    }
  }
  find("credit-button").onclick = () => {
    if (creditInfo?.mode === "mock") find("credit-dialog").showModal();
    else flash("Live credits are managed by your lead data provider.");
  };
  find("credit-close").onclick = () => find("credit-dialog").close();
  find("credit-form").onsubmit = event => {
    event.preventDefault();
    void run(event.submitter, async () => {
      await api(base + "/credits/top-up", {amount: Number(find("credit-amount").value)});
      find("credit-dialog").close();
      await refreshCredits();
    });
  };
  let quoteSequence = 0, conversionKey;
  let jobTimer, jobController;
  async function readJobs() {
    const request = new AbortController();
    jobController = request;
    try {
      const {jobs} = await api(base + "/jobs", undefined, {signal: request.signal});
      if (jobController !== request) return;
      for (const panel of [find("jobs"), find("list-progress")]) {
        panel.hidden = jobs.length === 0;
        panel.replaceChildren(...(jobs.length ? [node("h3", "Profile imports")] : []),
          ...jobs.map(importProgress));
      }
      if (jobs.some(job => ["queued", "starting", "running"].includes(job.status))) {
        jobTimer = setTimeout(() => void readJobs(), 1000);
      } else if (active) void refreshCredits();
    } catch (error) {
      if (error.name !== "AbortError" && jobController === request && (active || location.hash === "#lists")) {
        jobTimer = setTimeout(() => void readJobs(), 5000);
      }
    }
  }
  function scheduleJobUpdates(open) {
    clearTimeout(jobTimer);
    jobController?.abort();
    if (open && !document.hidden) jobTimer = setTimeout(() => void readJobs(), 120);
  }
  document.addEventListener("visibilitychange", () => scheduleJobUpdates(active || location.hash === "#lists"));
  function importProgress(job) {
    const card = node("div"), label = node("strong",
      job.status === "complete" ? job.saved + " profiles saved" :
        job.status === "failed" || job.status === "review" ? "Import needs attention" :
          "Importing profiles · " + job.progress + "%");
    card.className = "people-import-card";
    card.append(label);
    if (job.mode === "mock" && job.status === "complete") card.append(node("p", job.charged + " demo credits used"));
    if (job.error) card.append(node("p", job.error));
    if (["queued", "starting", "running"].includes(job.status)) {
      const progress = node("progress");
      progress.value = job.progress;
      progress.max = 100;
      progress.setAttribute("aria-label", "Import progress");
      card.append(progress);
    }
    if (job.list_id) {
      const list = node("a", "View customer lists");
      list.href = "#lists";
      card.append(list);
    }
    if (job.draft_id) {
      const draft = node("a", "Open campaign drafts");
      draft.href = "#campaigns";
      card.append(draft);
    }
    return card;
  }
  const form = find("convert-form");
  const convertField = key => find("convert-" + key);
  function conversion() {
    const limit = selected.size || result?.total || 1;
    const countMode = convertField("count").value;
    return {count: selected.size || (countMode === "all" ? limit :
      countMode === "custom" ? Number(convertField("custom").value) : Number(countMode)),
      email: convertField("email").checked, profile: convertField("profile").checked};
  }
  async function estimate() {
    const sequence = ++quoteSequence;
    const quote = convertField("estimate");
    const submit = convertField("submit");
    submit.disabled = true;
    convertField("custom-wrap").hidden = convertField("count").value !== "custom" || !!selected.size;
    convertField("name-wrap").hidden = convertField("list").value !== "0" && convertField("destination").value === "list";
    const options = conversion();
    if (!Number.isInteger(options.count) || options.count < 1 || options.count > (selected.size || result?.total || 0)) {
      quote.textContent = "Choose a count within the available results.";
      return;
    }
    try {
      const price = await api(base + "/estimate", options);
      if (sequence !== quoteSequence) return;
      quote.textContent = "~" + price.estimate.toLocaleString() + " credits for " + price.count.toLocaleString() +
        " profiles · up to " + price.maximum.toLocaleString() + " credits";
      if (creditInfo?.mode === "mock" && creditInfo.balance < price.maximum) {
        quote.textContent += " · Add demo credits or lower the count.";
      } else submit.disabled = false;
    } catch (error) {
      if (sequence === quoteSequence) quote.textContent = error.message;
    }
  }
  find("convert").onclick = () => void run(null, async () => {
    if (!result?.total) return;
    const {lists} = await api(base + "/destinations");
    if (!result?.total || !active) return;
    const limit = selected.size || result.total;
    convertField("list").replaceChildren(new Option("New customer list", "0"),
      ...lists.map(list => new Option(list.name, list.id)));
    convertField("search").textContent = selected.size ? limit + " selected profiles" : result.label + " matching profiles";
    convertField("name").value = [...keys(searchState.keywords?.include), ...keys(searchState.title?.include)]
      .join(" · ").slice(0, 100) || "People search";
    const countSelect = convertField("count");
    countSelect.disabled = !!selected.size;
    for (const option of countSelect.options) option.disabled = Number(option.value) > limit;
    countSelect.value = pickedCount(limit, selected.size);
    convertField("custom").max = limit;
    convertField("custom").value = Math.min(25, limit);
    conversionKey = crypto.randomUUID();
    convertField("dialog").showModal();
    await estimate();
  });
  function pickedCount(limit, picked) { return picked || limit < 25 ? "all" : "25"; }
  convertField("close").onclick = () => convertField("dialog").close();
  form.addEventListener("change", () => void estimate());
  convertField("custom").addEventListener("input", () => void estimate());
  form.addEventListener("submit", event => {
    event.preventDefault();
    void run(event.submitter, async () => {
      const job = await api(base + "/convert", {...conversion(), key: conversionKey, state: searchState,
        name: convertField("name").value, destination: convertField("destination").value,
        list_id: Number(convertField("list").value), selected: [...selected]});
      convertField("dialog").close();
      flash(job.status === "complete" ? "Profiles already imported." : "Profile import queued.");
      scheduleJobUpdates(true);
      await refreshCredits();
    });
  });
  document.addEventListener("gd:navigate", event => void enter(event.detail));
})();

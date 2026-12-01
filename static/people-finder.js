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
      const rows = node("div"), append = node("button", "Add a signal");
      rows.className = "people-signal-list";
      append.type = "button";
      append.className = "secondary";
      parent.append(rows, append);
      function addSignal(signal = {}) {
        const group = node("fieldset");
        group.className = "people-signal-row";
        group.append(node("legend", "Signal"));
        const key = add(group, "Category", select({"": "Choose a category",
          ...Object.fromEntries(choices.map(key => [key, key.replaceAll("_", " ")]))}));
        const days = add(group, "Within days", node("input"));
        days.type = "number";
        days.min = 1;
        days.max = 365;
        const words = add(group, "Keywords for this signal", node("input"));
        const remove = node("button", "Remove signal");
        remove.type = "button";
        remove.className = "secondary";
        remove.onclick = () => { group.remove(); append.focus(); schedule(); };
        group.append(remove);
        rows.append(group);
        key.value = signal.key || (typeof signal === "string" ? signal : "");
        days.value = signal.period_days || 30;
        words.value = signal.keywords?.join(", ") || "";
        return key;
      }
      append.onclick = () => addSignal().focus();
      return {
        read: () => Array.from(rows.children, group => {
          const [key, days, words] = group.querySelectorAll("select, input");
          return key.value ? {key: key.value, period_days: Number(days.value || 30), keywords: split(words.value)} : null;
        }).filter(Boolean),
        write: (value = []) => {
          rows.replaceChildren();
          for (const signal of value) addSignal(signal);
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
  function syncFilters(write = true) {
    const summaries = new Set();
    let count = 0;
    for (const control of controls) {
      if (write) control.write(searchState[control.key]);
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
  async function preview(filters, writeUrl, writeFilters = false) {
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
      syncFilters(writeFilters);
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
      if (location.hash.includes("?q=")) void preview(searchState, false, true);
      else { syncFilters(); find("landing").hidden = false; find("results").hidden = true; }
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
          void preview(entry.state, true, true);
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
  const completedJobs = new Set();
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
      const changed = jobs.some(job => job.status === "complete" && !completedJobs.has(job.id));
      for (const job of jobs) if (job.status === "complete") completedJobs.add(job.id);
      if (changed) {
        await refresh();
        if (jobController !== request) return;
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
    card.append(node("span", job.name), label);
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
      email: convertField("email").checked, profile: convertField("profile").checked,
      ai: convertField("ai-toggle").checked ? convertAi.read() : null};
  }
  async function estimate() {
    const sequence = ++quoteSequence;
    const quote = convertField("estimate");
    const submit = convertField("submit");
    submit.disabled = true;
    convertField("custom-wrap").hidden = convertField("count").value !== "custom" || !!selected.size;
    convertField("name-wrap").hidden = convertField("list").value !== "0" && convertField("destination").value === "list";
    convertField("ai").hidden = !convertField("ai-toggle").checked;
    convertField("ai").querySelector("fieldset").disabled = !convertField("ai-toggle").checked;
    const options = conversion();
    if (!Number.isInteger(options.count) || options.count < 1 || options.count > (selected.size || result?.total || 0)) {
      quote.textContent = "Choose a count within the available results.";
      return;
    }
    try {
      const price = await api(base + "/estimate", options);
      if (sequence !== quoteSequence) return;
      quote.textContent = "~" + price.estimate.toLocaleString() + " credits for " + price.count.toLocaleString() +
        " profiles" + (config.capabilities.mode === "mock"
          ? " · up to " + price.maximum.toLocaleString() + " demo credits"
          : " · billed by the provider");
      if (creditInfo?.mode === "mock" && creditInfo.balance < price.maximum) {
        quote.textContent += " · Add demo credits or lower the count.";
      } else submit.disabled = false;
    } catch (error) {
      if (sequence === quoteSequence) quote.textContent = error.message;
    }
  }
  find("convert").onclick = () => void run(null, async () => {
    if (!result?.total) return;
    const [{lists}, metadata] = await Promise.all([api(base + "/destinations"), enrichmentOptions()]);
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
    convertAi ||= columnEditor(convertField("ai"), metadata);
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
    const button = event.submitter;
    button.disabled = true;
    void submitConversion(button);
  });
  async function submitConversion(button) {
    try {
      const job = await api(base + "/convert", {...conversion(), key: conversionKey, state: searchState,
        name: convertField("name").value, destination: convertField("destination").value,
        list_id: Number(convertField("list").value), selected: [...selected]});
      convertField("dialog").close();
      flash(job.status === "complete" ? "Profiles already imported." : "Profile import queued.");
      scheduleJobUpdates(true);
      await refreshCredits();
    } catch (error) { convertField("estimate").textContent = error.message; }
    finally { button.disabled = false; }
  }
  let enrichmentMetadata, convertAi, listAi;
  function enrichmentOptions() {
    enrichmentMetadata ||= api(base + "/enrichment-options").catch(error => {
      enrichmentMetadata = undefined;
      throw error;
    });
    return enrichmentMetadata;
  }
  function columnEditor(parent, metadata) {
    const editor = node("fieldset");
    editor.className = "stack compact";
    editor.append(node("legend", "AI column"));
    const choices = Object.fromEntries(Object.entries(metadata.starters).map(([id, starter]) => [id, starter.name || "Custom prompt"]));
    const template = add(editor, "Starting point", select(choices));
    const name = add(editor, "Column name", node("input"));
    name.maxLength = 100;
    const prompt = add(editor, "Instructions", node("textarea"));
    prompt.rows = 3;
    prompt.maxLength = 2000;
    const insert = add(editor, "Insert a field", select({"": "Choose a field", ...Object.fromEntries(metadata.inputs.map(key => [key, key.replaceAll("_", " ")]))}));
    insert.onchange = () => {
      if (!insert.value) return;
      prompt.setRangeText("{{" + insert.value + "}}", prompt.selectionStart, prompt.selectionEnd, "end");
      insert.value = "";
      prompt.focus();
      prompt.dispatchEvent(new Event("change", {bubbles: true}));
    };
    const model = add(editor, "Model", select(metadata.models));
    const overwrite = add(editor, "Replace existing values", node("input"));
    overwrite.type = "checkbox";
    const applyStarter = () => {
      const initial = metadata.starters[template.value];
      name.value = initial.name;
      prompt.value = initial.prompt;
    };
    template.onchange = applyStarter;
    applyStarter();
    parent.replaceChildren(editor);
    return {read: () => ({template: template.value, name: name.value, prompt: prompt.value,
      model: model.value, overwrite: overwrite.checked})};
  }

  const providerNames = {instantly: "Primary directory", findymail: "Findymail", leadmagic: "LeadMagic",
    icypeas: "Icypeas", prospeo: "Prospeo", wiza: "Wiza", contactout: "ContactOut", bettercontact: "BetterContact"};
  let steps = [];
  function moveStep(from, to) {
    if (from === to || to < 0 || to >= steps.length) return;
    steps.splice(to, 0, steps.splice(from, 1)[0]);
    paintWaterfall();
    find("waterfall-steps").children[to]?.querySelector("button")?.focus();
  }
  function paintWaterfall() {
    find("waterfall-steps").replaceChildren(...steps.map((step, index) => {
      const row = node("li"), label = node("label", providerNames[step.id]);
      const on = node("input");
      on.type = "checkbox";
      on.checked = step.enabled;
      on.onchange = () => { step.enabled = on.checked; };
      label.prepend(on);
      row.draggable = true;
      row.ondragstart = event => { event.dataTransfer.setData("text/plain", String(index)); };
      row.ondragover = event => event.preventDefault();
      row.ondrop = event => {
        event.preventDefault();
        const from = event.dataTransfer.getData("text/plain");
        if (/^[0-7]$/.test(from) && Number(from) < steps.length) moveStep(Number(from), index);
      };
      row.append(label, node("small", step.id === "instantly" ? "1 credit per match" : "2 credits per match"));
      for (const [caption, action, disabled] of [
        ["Up", () => moveStep(index, index - 1), index === 0],
        ["Down", () => moveStep(index, index + 1), index === steps.length - 1],
        ["Remove", () => { steps.splice(index, 1); paintWaterfall(); }, false],
      ]) {
        const button = node("button", caption);
        button.type = "button";
        button.className = "secondary";
        button.setAttribute("aria-label", caption + " " + providerNames[step.id]);
        button.disabled = disabled;
        button.onclick = action;
        row.append(button);
      }
      return row;
    }));
    find("waterfall-add").replaceChildren(new Option("Choose a provider", ""),
      ...Object.entries(providerNames).filter(([id]) => !steps.some(step => step.id === id))
        .map(([id, label]) => new Option(label, id)));
  }
  find("open-waterfall").onclick = () => void run(null, async () => {
    ({steps} = await api(base + "/waterfall"));
    find("waterfall-status").textContent = "";
    paintWaterfall();
    find("waterfall-dialog").showModal();
  });
  find("waterfall-add").onchange = event => {
    if (!event.target.value) return;
    steps.push({id: event.target.value, enabled: true});
    paintWaterfall();
  };
  find("waterfall-close").onclick = () => find("waterfall-dialog").close();
  find("waterfall-form").onsubmit = async event => {
    event.preventDefault();
    try {
      await saveRequest("PUT", base + "/waterfall", {steps});
      find("waterfall-dialog").close();
    } catch (error) { find("waterfall-status").textContent = error.message; }
  };

  let enrichData, enrichmentCursor, historySequence = 0;
  const enrichField = key => find("enrich-" + key);
  function syncEnrichForm() {
    const kind = enrichField("kind").value;
    enrichField("signal-wrap").hidden = kind !== "signals";
    enrichField("ai").hidden = kind !== "ai";
    const rate = kind === "ai" ? enrichData.starters[listAi.read().template].cost : enrichData.types[kind]?.[1];
    enrichField("price").textContent = rate === undefined ? "" : "Up to " + (rate / 4) + " demo credits per row";
  }
  find("open-enrich").onclick = () => void run(null, async () => {
    const [{lists}, metadata, {taxonomy}] = await Promise.all([
      api(base + "/destinations"), enrichmentOptions(), api(base + "/taxonomy")]);
    enrichData = metadata;
    enrichField("mode").textContent = metadata.can_run
      ? "Demo results are simulated and do not change contact permissions."
      : "Review results from live imports. Additional list enrichments run in demo mode.";
    enrichField("options").hidden = !metadata.can_run;
    enrichField("options").disabled = !metadata.can_run;
    enrichField("list").replaceChildren(...lists.map(list => new Option(list.name, list.id)));
    enrichField("kind").replaceChildren(...Object.entries(metadata.types).map(([kind, details]) => new Option(details[0], kind)));
    enrichField("signal").replaceChildren(...taxonomy.signals.map(key => new Option(key.replaceAll("_", " "), key)));
    listAi ||= columnEditor(enrichField("ai"), metadata);
    syncEnrichForm();
    enrichField("dialog").showModal();
    await loadEnrichment();
  });
  enrichField("close").onclick = () => enrichField("dialog").close();
  enrichField("list").onchange = () => void loadEnrichment();
  enrichField("form").addEventListener("change", syncEnrichForm);
  enrichField("form").onsubmit = event => { event.preventDefault(); void runEnrichment(false, event.submitter); };
  enrichField("test").onclick = event => void runEnrichment(true, event.currentTarget);
  enrichField("next").onclick = () => void loadEnrichment(enrichmentCursor);
  async function runEnrichment(test, button) {
    const kind = enrichField("kind").value;
    button.disabled = true;
    try {
      const run = await api(base + "/enrich", {list_id: Number(enrichField("list").value), kind,
        signal: enrichField("signal").value, ai: kind === "ai" ? listAi.read() : null,
        limit: test ? 10 : Number(enrichField("limit").value), trial: test, auto_update: !test && enrichField("auto").checked});
      await loadEnrichment();
      enrichField("status").textContent = run.processed + " rows updated · " + run.charged + " demo credits used";
      if (creditInfo) void refreshCredits();
    } catch (error) { enrichField("status").textContent = error.message; }
    finally { button.disabled = false; }
  }
  function providerTrail(trail) {
    const details = node("details");
    details.append(node("summary", "Provider results"));
    const statuses = node("ul");
    for (const hit of trail) statuses.append(node("li", (providerNames[hit.provider] || "Provider") + " · " + hit.status));
    details.append(statuses);
    return details;
  }
  async function loadEnrichment(after = 0) {
    const sequence = ++historySequence;
    const status = enrichField("status");
    const list = enrichField("list").value;
    status.textContent = list ? "" : "Create a customer list to try enrichment.";
    enrichField("history").replaceChildren();
    enrichField("results").replaceChildren();
    enrichField("next").hidden = true;
    if (!list) return;
    try {
      const report = await api(base + "/enrichments?list=" + list + "&after=" + after);
      if (sequence !== historySequence) return;
      enrichField("history").replaceChildren(...(report.runs.length ? report.runs.map(run => {
        const item = node("div", run.name + " · " + run.processed + " rows · " + run.charged + " demo credits");
        item.className = "people-enrichment-row";
        if (run.auto_update) {
          const stop = node("button", "Stop auto-update");
          stop.className = "secondary";
          stop.onclick = async () => {
            try {
              await api(base + "/enrichments/stop", {id: run.id});
              await loadEnrichment();
            } catch (error) { status.textContent = error.message; }
          };
          item.append(" ", stop);
        }
        return item;
      }) : [node("p", "No runs yet.")]));
      enrichField("results").replaceChildren(...(report.rows.length ? report.rows.map(row => {
        const item = node("details"), name = node("summary", [row.name, row.company].filter(Boolean).join(" · ") || "Profile");
        item.className = "people-enrichment-row";
        item.append(name);
        for (const column of row.columns) {
          item.append(node("p", column.label + " · " + column.value));
          if (column.trail?.length) item.append(providerTrail(column.trail));
        }
        if (row.providers.length) item.append(providerTrail(row.providers));
        const remove = node("button", "Delete People Search data");
        remove.type = "button";
        remove.className = "secondary";
        remove.onclick = async () => {
          if (!window.confirm("Delete this profile’s People Search data and block future imports? Saved CRM activity is kept.")) return;
          remove.disabled = true;
          try {
            const deletion = await api(base + "/privacy/delete", {prospect_id: row.id, confirm: true});
            await refresh();
            await loadEnrichment(after);
            status.textContent = deletion.crm_profile_removed ? "Profile deleted." : "People Search data deleted. The CRM profile was retained.";
          } catch (error) { status.textContent = error.message; remove.disabled = false; }
        };
        item.append(remove);
        return item;
      }) : [node("p", "No profile results yet.")]));
      enrichmentCursor = report.next;
      enrichField("next").hidden = !report.next;
    } catch (error) { if (sequence === historySequence) status.textContent = error.message; }
  }
  find("open-privacy").onclick = () => void run(null, async () => {
    const report = await api(base + "/metrics");
    const number = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});
    const metric = number.format.bind(number);
    const entries = [["Searches", metric(report.searches)], ["Conversion requests", metric(report.conversions)],
      ["Profiles saved", metric(report.saved)], ["Email hit rate", report.email_hit_rate === null
        ? "—" : metric(report.email_hit_rate * 100) + "%"],
      ["Demo credits per profile", report.credits_per_lead === null ? "—" : metric(report.credits_per_lead)]];
    find("metrics").replaceChildren(...entries.map(([name, value]) => {
      const row = node("div");
      row.append(node("dt", name), node("dd", value));
      return row;
    }));
    find("privacy-status").textContent = "";
    find("privacy-dialog").showModal();
  });
  find("privacy-close").onclick = () => find("privacy-dialog").close();
  find("privacy-form").onsubmit = async event => {
    event.preventDefault();
    event.submitter.disabled = true;
    const status = find("privacy-status");
    try {
      await api(base + "/privacy/suppress", {value: find("privacy-value").value});
      find("privacy-value").value = "";
      status.textContent = "Blocked from future People Search imports.";
    } catch (error) { status.textContent = error.message; }
    finally { event.submitter.disabled = false; }
  };
  document.addEventListener("gd:navigate", event => void enter(event.detail));
})();

"use strict";

(() => {
  const overview = $('[data-view="overview"]');
  const viewport = $("#map-viewport");
  const surface = $("#atlas-surface");
  const panel = $(".map-panel",surface);
  const mapControls = $(".map-panel-head .map-tools", panel);
  const mapToggle = $("#map-mode");
  const search = $("#prospect-search");
  const list = $("#prospect-list");
  const calls = $("#prospect-called");
  const group = $("#map-group");
  const feedback = $("#atlas-feedback");
  const directory = $("#prospect-list-view");
  const results = $("#prospect-results");
  const heading = $("#prospect-heading");
  const summary = $("#prospect-summary");
  const pager = $("#prospect-pager");
  const previousPage = $("#prospect-previous");
  const nextPage = $("#prospect-next");
  const stageStrip = $("#prospect-stage-strip");
  const stageLegend = $("#atlas-legend");
  const mapLegend = stageLegend.parentElement;
  const quickControls = $(".prospect-quick-controls", directory);
  const filterPanel = $("#prospect-filter-panel");
  const filterToggle = $("#prospect-filters-toggle");
  const columnToggle = $("#prospect-columns");
  const stageSelect = node("select");
  const overviewHeading = $(".map-page-head h1", overview);
  const modal = $("#prospect-detail");
  const stageForm = $("#detail-stage");
  const callForm = $("#detail-call");
  const permissionForm = $("#detail-permission");
  const stageLabels = Object.fromEntries(atlasStages.map(s => [s.id,s.label]));
  const outcomes = {connected:"Connected", voicemail:"Left voicemail", no_answer:"No answer",
                    callback:"Callback requested", wrong_number:"Wrong number"};
  const count = value => Number(value).toLocaleString();
  const legend = new Map();
  let stage = "";
  let mapView;
  let viewMode = "list"; // "list" | "board" | "map"
  const boardView = $("#prospect-board-view");
  const selectedIds = new Set();
  let lastRecords = [];
  let lastMatchedTotal = 0;
  let selectAllMatching = false;
  let atlas;
  let camera;
  let selectedProspect;
  let graphDirty = true;
  let graphRequest;
  let listRequest;
  let listKey;
  let facetRequest;
  let matchingSearch;
  let listNames = {};
  let detailRequest = 0;
  let pageCursors = [{offset:0}];
  let next;
  let detail;
  let detailTrigger;
  let detailPage;
  let callRequest;
  let timer;
  let focusSearch = false;
  let unavailable = "";
  let filters = {};
  let sorting = {sort: "default", direction: "asc"};
  let views = [];
  let viewsRequest;
  const groupRequests = new Map();
  const grouped = $("#prospect-group-niche");
  const savedView = $("#prospect-saved-view");
  const viewDialog = $("#prospect-view-dialog");
  const viewForm = $("#prospect-view-form");
  const filterMenus = SegmentUI.filterMenus($("#prospect-filters"), (key, values) => {
    filters = SegmentUI.withFilter({filters}, key, values).filters;
    resetPages();
  }, undefined, loadFacet);
  const columns = [
    ["name", "Name"], ["company", "Business"], ["email", "Email"], ["niche", "Niche"],
    ["city", "City"], ["region", "State / Province"], ["stage", "Stage"],
    ["title", "Title"], ["sub_niche", "Sub-niche"], ["country", "Country"],
    ["email_verification", "Email verification"], ["outreach_status", "Outreach status"], ["owner", "Owner"],
    ["headcount", "Headcount"],
  ];

  const stageLabel = node("label",undefined,"directory-filter");
  stageSelect.append(new Option("All stages", ""), ...atlasStages.map(info => new Option(info.label, info.id)));
  stageLabel.append(node("span","Filter prospects by stage","sr-only"),stageSelect);
  quickControls.prepend(stageLabel);
  stageSelect.addEventListener("change",() => pickStage(stageSelect.value));

  function expand(enabled) {
    surface.classList.toggle("expanded",enabled);
    const control = $("#map-expand");
    control.title = enabled ? "Exit expanded map" : "Expand map";
    control.setAttribute("aria-label",control.title);
    control.setAttribute("aria-pressed",String(enabled));
    control.replaceChildren(icon(enabled ? "minimize" : "maximize"));
  }

  function setView(modeOrBool) {
    const mode = typeof modeOrBool === "string" ? modeOrBool : (modeOrBool ? "map" : "list");
    viewMode = (!unavailable || mode !== "map") ? mode : "list";
    mapView = viewMode === "map";
    const isBoard = viewMode === "board";
    viewport.hidden = !mapView;
    directory.hidden = mapView || isBoard;
    if (boardView) boardView.hidden = !isBoard;
    surface.classList.toggle("directory-mode", !mapView);
    overview.classList.toggle("overview-directory", !mapView && state?.mode !== "locked");
    stageStrip.hidden = mapView || isBoard;
    const legendHome = mapView ? mapLegend : stageStrip;
    if (stageLegend.parentElement !== legendHome) legendHome.append(stageLegend);
    for (const btn of $$("[data-overview-mode]")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.overviewMode === viewMode));
      if (btn.dataset.overviewMode === "map") btn.disabled = Boolean(unavailable);
    }
    overviewHeading.textContent = mapView ? "Prospect Map" : isBoard ? "Pipeline Board" : "Prospect List";
    if (!overview.hidden) $("#workspace-page").textContent = overviewHeading.textContent;
    panel.setAttribute("aria-label", mapView ? "Prospect stage map" : isBoard ? "Kanban pipeline board" : "Prospect directory");
    $(".map-panel-title h2",panel).textContent = mapView ? "Engagement map" : isBoard ? "Kanban pipeline" : "Prospect directory";
    feedback.textContent = mapView ? (graphDirty || graphRequest ? "Loading prospect positions…" : count(atlas?.rows.length || 0) + " mapped prospects") : isBoard ? "Drag cards across columns to update stages" : (unavailable || "Contact details and pipeline stages");
    for (const id of ["map-zoom-in","map-zoom-out","map-reset","map-group","map-expand"]) $("#" + id).disabled = !mapView;
    if (!mapView) {
      expand(false);
      releaseAtlas();
    } else {
      clearDirectory();
      prepareAtlas();
    }
    if (isBoard && window.GDKanban) {
      clearDirectory();
      void window.GDKanban.load(prospectCriteria());
    } else if (window.GDKanban?.clear) {
      window.GDKanban.clear();
    }
  }

  function readView() {
    const view = location.hash.split("/")[1];
    if (view === "phones") { setView("list"); return; }
    if (view === "board") setView("board");
    else if (!unavailable && view === "map") setView("map");
    else setView("list");
  }

  function prepareAtlas() {
    if (atlas || !state || state.mode === "locked" || overview.hidden) return;
    const fallback = message => {
      unavailable = message;
      setView(false);
      void refreshList();
    };
    try {
      atlas = new ProspectAtlas(viewport, openDetail, pickStage, fallback);
      atlas.selected = selectedProspect ?? null;
      if (camera) atlas.camera = {...camera, zoom:camera.zoom*atlas.fitZoom()};
      else if (stage) atlas.centerStage(stage);
      atlas.refresh();
    } catch (error) {
      fallback(error.message);
    }
  }

  function releaseAtlas() {
    graphRequest?.abort();
    graphRequest = null;
    graphDirty = true;
    matchingSearch = null;
    if (!atlas) return;
    if (atlas.width) camera = {...atlas.camera, zoom:atlas.camera.zoom/atlas.fitZoom()};
    selectedProspect = atlas.selected;
    atlas.destroy();
    atlas = null;
  }

  function abortGroups() {
    for (const request of groupRequests.values()) request.abort();
    groupRequests.clear();
  }

  function clearDirectory() {
    abortGroups();
    viewsRequest?.abort();
    facetRequest?.abort();
    filterMenus.close();
    results.replaceChildren();
    lastRecords = [];
  }

  function prospectCriteria() {
    return {list_id:Number(list.value), called:calls.value, q:search.value.trim(), stage, filters};
  }

  function directorySettings() {
    return {...prospectCriteria(), ...sorting, grouped:grouped.checked};
  }

  async function loadFacet(key) {
    facetRequest?.abort();
    if (!key || mapView || filterPanel.hidden) return;
    const request = new AbortController();
    facetRequest = request;
    filterMenus.status(key, "Loading options…", {keepOptions:true});
    try {
      const data = await api("/api/prospects", {...prospectCriteria(), directory:true, facets_only:true, facet:key},
                             {signal:request.signal});
      if (!request.signal.aborted) filterMenus.render(data.options, filters);
    } catch (error) {
      if (!request.signal.aborted) filterMenus.status(key, error.message);
    }
  }

  async function loadViews(selection = savedView.value) {
    viewsRequest?.abort();
    viewsRequest = new AbortController();
    const {signal} = viewsRequest;
    try {
      const data = await api("/api/prospects/views", undefined, {signal});
      if (signal.aborted) return;
      views = data.views;
      savedView.replaceChildren(new Option("Saved views", ""),
        ...views.map(view => new Option(view.name, view.id)));
      savedView.value = views.some(view => String(view.id) === selection) ? selection : "";
    } catch (error) {
      if (!signal.aborted) flash(error.message, true);
    }
  }

  function syncOverview() {
    if (overview.hidden || !state || state.mode === "locked") {
      clearTimeout(timer);
      listRequest?.abort();
      listRequest = null;
      releaseAtlas();
      clearDirectory();
      window.GDKanban?.clear?.();
      views = [];
      if (state?.mode === "locked") {
        camera = null;
        selectedProspect = null;
      }
      return;
    }
    updateLists();
    readView();
    if (!mapView) void loadViews();
    void loadGraph();
    void refreshList();
  }

  readView();
  for (const info of atlasStages) {
    const button = node("button",undefined,"atlas-legend-item");
    button.type = "button";
    button.dataset.stage = info.id;
    const symbol = node("span",info.shape,"region-shape");
    symbol.setAttribute("aria-hidden","true");
    const number = node("strong","—");
    const bar = node("span",undefined,"stage-track");
    const fill = node("span");
    bar.setAttribute("aria-hidden","true");
    bar.append(fill);
    button.append(symbol,node("span",info.label,"stage-name"),number,bar);
    button.addEventListener("click",() => pickStage(info.id));
    stageLegend.append(button);
    legend.set(info.id,{button,number,fill});
  }

  function updateLists() {
    const names = Object.fromEntries(state.lists.map(item => [item.id,item.name]));
    if (Object.keys(names).length === Object.keys(listNames).length &&
        Object.entries(names).every(([id,name]) => name === listNames[id])) return;
    listNames = names;
    const current = list.value;
    list.replaceChildren(new Option("All lists","0"), ...state.lists.map(item => new Option(item.name,item.id)));
    if ([...list.options].some(option => option.value === current)) list.value = current;
  }

  function pickStage(value) {
    stage = stage === value ? "" : value;
    stageSelect.value = stage;
    $("#map-back").hidden = !stage;
    if (atlas) atlas.centerStage(stage);
    else camera = null;
    resetPages();
  }

  function resetPages() {
    clearTimeout(timer);
    pageCursors = [{offset:0}];
    next = null;
    selectedIds.clear();
    selectAllMatching = false;
    abortGroups();
    filterMenus.render({}, filters);
    const selected = Object.values(filters).reduce((total, values) => total + values.length, 0);
    const badge = $("#prospect-filter-count");
    badge.textContent = selected;
    badge.hidden = !selected;
    void refreshList();
    void loadFacet(filterMenus.openKey());
  }

  const GRAPH_DRAW_LIMIT = 20_000;
  let graphThrough = 0;

  function pageAfter(result) {
    return result.next == null ? null : {offset:result.next, ...(result.cursor ? {cursor:result.cursor} : {})};
  }

  async function loadGraph() {
    if (!atlas || !graphDirty || graphRequest) return;
    graphDirty = false;
    const request = new AbortController();
    graphRequest = request;
    const rows = [];
    let after = 0, through = 0;
    try {
      do {
        const page = await api("/api/prospect-graph",{after,through},{signal:request.signal});
        if (request.signal.aborted) return;
        rows.push(...page.points);
        through = page.through;
        after = page.next;
        feedback.textContent = "Loading map · " + count(rows.length) + " prospects";
      } while (after && rows.length < GRAPH_DRAW_LIMIT);
      graphThrough = rows.at(-1)?.[0] || 0;
      matchingSearch = null;
      group.options[1].disabled = !rows.some(row => row[5]);
      group.options[2].disabled = !rows.some(row => row[6]);
      if (group.selectedOptions[0].disabled) group.value = "list";
      atlas.setRows(rows,group.value,listNames);
      feedback.textContent = after ? "Showing " + count(rows.length) + " points · see List for all prospects"
        : count(rows.length) + " mapped prospects";
      if (search.value.trim()) void refreshList();
    } catch (error) {
      if (request.signal.aborted) return;
      setView(false);
      feedback.textContent = error.message;
      void refreshList();
    } finally {
      if (request === graphRequest) {
        graphRequest = null;
        if (graphDirty) void loadGraph();
      }
    }
  }

  async function refreshList() {
    if (!state || state.mode === "locked" || overview.hidden) return;
    const filter = mapView ?
      {list_id:Number(list.value), called:calls.value, q:search.value.trim(), stage, after:0} :
      {...directorySettings(), directory:true, options:false, ...pageCursors.at(-1)};
    const key = JSON.stringify([mapView,filter,graphThrough]);
    if (listRequest && !listRequest.signal.aborted && key === listKey) return;
    listRequest?.abort();
    const request = new AbortController();
    listRequest = request;
    listKey = key;
    const tableView = !mapView;
    const sortFocus = document.activeElement?.dataset.sort;
    if (tableView) {
      heading.textContent = list.value === "0" ? "All prospects" : list.selectedOptions[0]?.textContent || "Prospects";
      summary.textContent = pageCursors.length > 1 ? "Loading page…" : "Loading prospects…";
      results.setAttribute("aria-busy", "true");
      results.inert = true;
      previousPage.disabled = nextPage.disabled = true;
    }
    const cachedIds = matchingSearch?.query === filter.q && matchingSearch.through === graphThrough ? matchingSearch.ids : null;
    const through = graphThrough;
    try {
      const [response, matches] = await Promise.all([
        api("/api/prospects",filter,{signal:request.signal}),
        atlas && through && filter.q && !cachedIds ? api("/api/prospect-graph",{q:filter.q,through},{signal:request.signal}) : null,
      ]);
      if (request.signal.aborted) return;
      const ids = matches ? new Set(matches.ids) : cachedIds;
      if (matches) matchingSearch = {query:filter.q,through,ids};
      atlas?.setFilter({stage:filter.stage,list:filter.list_id,called:filter.called,ids});
      if (atlas && focusSearch && filter.q && response.records[0]) {
        atlas.focus(response.records[0].id);
        focusSearch = false;
      }
      renderList(response);
    } catch (error) {
      if (request.signal.aborted) return;
      if (!tableView) feedback.textContent = error.message;
      else {
        summary.textContent = "Prospects could not load";
        const message = node("div", undefined, "prospect-empty");
        message.append(node("p", error.message), control("Retry", refreshList));
        results.replaceChildren(message);
        pager.hidden = true;
      }
    } finally {
      if (request === listRequest) {
        listRequest = null;
        if (tableView) {
          results.setAttribute("aria-busy", "false");
          results.inert = false;
          if (sortFocus && document.activeElement === document.body) {
            $(`.prospect-sort[data-sort="${sortFocus}"]`, results)?.focus({preventScroll:true});
          }
        }
      }
    }
  }

  function stageTag(key) {
    const tag = node("span",stageLabels[key] || key,"stage-tag");
    tag.dataset.stage = key;
    return tag;
  }

  function hasActiveFilter() {
    const c = prospectCriteria();
    return Boolean(c.list_id || c.q || c.stage || c.called || Object.values(c.filters || {}).some(v => v.length));
  }

  function buildSelectionLabel() {
    const c = prospectCriteria();
    const parts = [];
    if (c.list_id && listNames[c.list_id]) parts.push(listNames[c.list_id]);
    for (const vals of Object.values(c.filters || {})) {
      if (vals.length) parts.push(vals.slice(0, 2).join(", "));
    }
    if (c.stage) parts.push(stageLabels[c.stage] || c.stage);
    if (c.called) parts.push(c.called === "uncalled" ? "Uncalled" : "Called");
    if (c.q) parts.push(`“${c.q}”`);
    if (selectAllMatching) {
      return parts.length
        ? `${parts.join(" · ")} (${count(lastMatchedTotal)})`
        : `All ${count(lastMatchedTotal)} prospects`;
    }
    const n = selectedIds.size;
    return parts.length
      ? `${count(n)} selected from ${parts.join(" · ")}`
      : `${count(n)} selected prospect${n === 1 ? "" : "s"}`;
  }

  function directoryTable(records) {
    const frame = node("div", undefined, "prospect-table-scroll");
    frame.tabIndex = 0;
    frame.setAttribute("role", "region");
    frame.setAttribute("aria-label", "Prospect table");
    const table = node("table", undefined, "prospect-table");
    const headings = node("tr");
    for (const [key, label] of columns) {
      const heading = node("th");
      heading.scope = "col";
      heading.dataset.column = key;
      const active = sorting.sort === key || (sorting.sort === "default" && key === "niche");
      if (active) heading.setAttribute("aria-sort", sorting.direction === "asc" ? "ascending" : "descending");
      const button = node("button", undefined, "prospect-sort");
      button.type = "button";
      button.dataset.sort = key;
      const icon = node("span", active ? (sorting.direction === "asc" ? "↑" : "↓") : "↕");
      icon.setAttribute("aria-hidden", "true");
      button.append(node("span", label), icon);
      button.addEventListener("click", () => {
        sorting = {sort:key, direction:sorting.sort === key && sorting.direction === "asc" ? "desc" : "asc"};
        resetPages();
      });
      if (key === "name") {
        const wrap = node("div", undefined, "prospect-name-head");
        const master = document.createElement("input");
        master.type = "checkbox";
        master.className = "prospect-select-all";
        master.setAttribute("aria-label", "Check all shown prospects");
        master.title = "Check all on this page";
        master.addEventListener("click", ev => ev.stopPropagation());
        master.addEventListener("change", () => {
          if (master.checked) {
            for (const r of records) selectedIds.add(r.id);
          } else {
            selectAllMatching = false;
            for (const r of records) selectedIds.delete(r.id);
          }
          syncBulkBar();
        });
        wrap.append(master, button);
        heading.append(wrap);
      } else {
        heading.append(button);
      }
      headings.append(heading);
    }
    const head = node("thead");
    const body = node("tbody");
    head.append(headings);
    body.append(...records.map(directoryRow));
    table.append(head, body);
    frame.append(table);
    return frame;
  }

  function syncBulkBar() {
    const rowChecks = $$("#prospect-results input[data-prospect-checkbox]");
    for (const el of rowChecks) {
      const pid = Number(el.dataset.prospectCheckbox || 0);
      el.checked = selectAllMatching || selectedIds.has(pid);
    }
    const visibleCount = rowChecks.length;
    const checkedVisibleCount = rowChecks.filter(el => el.checked).length;
    const allVisibleChecked = visibleCount > 0 && checkedVisibleCount === visibleCount;
    const someVisibleChecked = checkedVisibleCount > 0;

    for (const master of $$("#prospect-results input.prospect-select-all")) {
      const tbody = master.closest("table")?.querySelector("tbody");
      const tableChecks = tbody ? $$("input[data-prospect-checkbox]", tbody) : rowChecks;
      const tChecked = tableChecks.filter(el => el.checked).length;
      master.checked = tableChecks.length > 0 && tChecked === tableChecks.length;
      master.indeterminate = tChecked > 0 && tChecked < tableChecks.length;
    }

    const topWrap = $("#prospect-check-all-wrap");
    const topChk = $("#prospect-check-all");
    const topLbl = $("#prospect-check-all-label");
    if (topWrap && topChk && topLbl) {
      topWrap.hidden = lastMatchedTotal === 0 || grouped.checked;
      topChk.checked = selectAllMatching || allVisibleChecked;
      topChk.indeterminate = !topChk.checked && (selectedIds.size > 0 || someVisibleChecked);
      if (selectAllMatching) {
        topLbl.textContent = `All ${count(lastMatchedTotal)} checked`;
      } else if (hasActiveFilter() && lastMatchedTotal > 0) {
        topLbl.textContent = `Check all (${count(lastMatchedTotal)})`;
      } else {
        topLbl.textContent = "Check all";
      }
      topWrap.classList.toggle("is-active", topChk.checked || topChk.indeterminate);
    }

    const bar = $("#prospect-bulk-bar");
    if (!bar) return;
    const activeCount = selectAllMatching ? lastMatchedTotal : selectedIds.size;
    bar.hidden = activeCount === 0;
    $("#prospect-bulk-count").textContent = selectAllMatching
      ? `All ${count(lastMatchedTotal)} matching selected`
      : `${count(selectedIds.size)} selected`;

    const selAllBtn = $("#prospect-bulk-select-all");
    if (selAllBtn) {
      const canExpandAll = !selectAllMatching && allVisibleChecked && lastMatchedTotal > selectedIds.size && !grouped.checked;
      selAllBtn.hidden = !canExpandAll;
      if (canExpandAll) {
        selAllBtn.textContent = `Select all ${count(lastMatchedTotal)} matching`;
      }
    }

    const listSel = $("#prospect-bulk-list");
    if (listSel && state?.lists) {
      const prev = listSel.value;
      listSel.replaceChildren(new Option("Add to list…", ""), ...state.lists.map(l => new Option(l.name, l.id)));
      listSel.value = [...listSel.options].some(o => o.value === prev) ? prev : "";
    }
  }

  function directoryRow(record) {
    const row = node("tr", undefined, "prospect-table-row");
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.dataset.prospectCheckbox = String(record.id);
    chk.checked = selectAllMatching || selectedIds.has(record.id);
    chk.setAttribute("aria-label", "Select " + (record.display_name || "prospect"));
    chk.style.marginRight = "8px";
    chk.addEventListener("click", ev => {
      ev.stopPropagation();
      if (selectAllMatching && !chk.checked) {
        selectAllMatching = false;
        selectedIds.clear();
        for (const r of lastRecords) {
          if (r.id !== record.id) selectedIds.add(r.id);
        }
      } else if (chk.checked) {
        selectedIds.add(record.id);
      } else {
        selectedIds.delete(record.id);
      }
      syncBulkBar();
    });
    const name = node("button", record.display_name, "prospect-open");
    name.type = "button";
    name.dataset.prospectId = record.id;
    const identity = node("th");
    identity.scope = "row";
    identity.dataset.column = "name";
    identity.append(chk, name);
    const email = record.methods?.email;
    const address = node("span", email?.address || "—", "prospect-table-email");
    if (email?.total > 1) {
      const more = node("small", "+" + (email.total - 1));
      more.title = (email.total - 1) + " more email addresses";
      address.append(more);
    }
    const country = {US: "United States", CA: "Canada"}[record.country] || record.country;
    if (record.display_company && record.display_company !== record.display_name) {
      identity.append(node("span", record.display_company, "prospect-identity-company"));
    }
    if (email?.address) identity.append(node("span", email.address, "prospect-identity-email"));
    const fields = {
      company:record.display_company, email:address, niche:record.niche || "Unassigned", city:record.city,
      region:record.region_name || "No state", stage:stageTag(record.stage), title:record.title,
      sub_niche:record.sub_niche || "Unassigned", country, email_verification:record.email_verification,
      outreach_status:record.outreach_status, owner:record.owner || "Unassigned", headcount:record.headcount || "Unassigned",
    };
    row.append(identity, ...columns.slice(1).map(([key]) => {
      const cell = node("td");
      cell.dataset.column = key;
      const value = fields[key];
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value || "—";
      return cell;
    }));
    row.addEventListener("click", () => { selectedProspect = record.id; void openDetail(record.id, name); });
    return row;
  }

  function directoryGroups(groups) {
    const expanded = new Set($$(".prospect-group[open]", results).map(section => section.dataset.niche));
    abortGroups();
    results.replaceChildren(...groups.map(group => {
      const section = node("details", undefined, "prospect-group");
      section.dataset.niche = group.value;
      const heading = node("summary");
      heading.append(node("strong", group.label), node("span", count(group.count) + " prospects"));
      const content = node("div", undefined, "prospect-group-body");
      section.append(heading, content);
      section.open = expanded.has(group.value);
      section.addEventListener("toggle", () => {
        if (section.open && !content.childElementCount && !groupRequests.has(section)) {
          void openGroup(section, content, group.value, [{offset:0}]);
        }
      });
      return section;
    }));
  }

  async function openGroup(section, container, niche, pages) {
    groupRequests.get(section)?.abort();
    const request = new AbortController();
    groupRequests.set(section, request);
    container.setAttribute("aria-busy", "true");
    if (!container.childElementCount) container.append(node("p", "Loading prospects…", "hint"));
    for (const button of $$(".pager button", container)) button.disabled = true;
    try {
      const data = await api("/api/prospects", {...directorySettings(), group:niche, ...pages.at(-1), directory:true, options:false},
        {signal:request.signal});
      if (request.signal.aborted || !section.isConnected) return;
      if (!data.records.length) {
        container.replaceChildren(node("p", "No prospects match this group.", "hint"));
        return;
      }
      container.replaceChildren(directoryTable(data.records));
      if (pages.length > 1 || data.next != null) {
        const pager = node("div", undefined, "pager");
        const back = control("Previous", () => openGroup(section, container, niche, pages.slice(0, -1)));
        const next = control("Next", () => openGroup(section, container, niche, [...pages, pageAfter(data)]));
        back.disabled = pages.length === 1;
        next.disabled = data.next == null;
        pager.append(back, node("span", "Page " + pages.length), next);
        container.append(pager);
      }
    } catch (error) {
      if (!request.signal.aborted) {
        const message = node("p", error.message + " ", "hint");
        message.append(control("Retry", () => openGroup(section, container, niche, pages)));
        container.replaceChildren(message);
      }
    } finally {
      if (groupRequests.get(section) === request) {
        groupRequests.delete(section);
        container.setAttribute("aria-busy", "false");
      }
    }
  }

  function renderList(result) {
    const totals = Object.fromEntries(result.stages.map(item => [item.id,item.total]));
    const fraction = value => result.total ? value / result.total : 0;
    for (const branch of result.stages) {
      const {button,number,fill} = legend.get(branch.id);
      number.textContent = count(branch.total);
      fill.style.width = (fraction(branch.total) * 100) + "%";
      button.setAttribute("aria-pressed",String(stage === branch.id));
      button.setAttribute("aria-label","Filter " + branch.label + ", " + count(branch.total) + " prospects");
    }
    atlas?.setCounts(result.stages,stage,false);
    const engaged = ["engaged","qualified","booked","won"].reduce((n,key) => n+(totals[key] || 0),0);
    const booked = totals.booked || 0;
    $("#count-prospects").textContent = count(result.total);
    $("#count-called").textContent = count(result.called);
    $("#count-engaged").textContent = count(engaged);
    $("#count-booked").textContent = count(booked);
    const segments = result.stages.filter(branch => branch.total).map(branch => {
      const cell = node("span");
      cell.dataset.stage = branch.id;
      cell.style.flexGrow = String(branch.total);
      return cell;
    });
    $("#pipeline-strip").replaceChildren(...segments);
    $("#pipeline-summary").textContent = segments.length ? segments.length + " stages with prospects" : "No matching prospects";
    for (const [key,value] of [["called",result.called],["engaged",engaged],["booked",booked]]) {
      $("#" + key + "-track").style.width = fraction(value) * 100 + "%";
      $("#" + key + "-context").textContent = Math.round(fraction(value) * 100) + "% of matching prospects";
    }
    const coverage = Math.round(fraction(result.called) * 100);
    $("#coverage-value").textContent = coverage + "%";
    $("#coverage-ring").style.setProperty("--coverage", coverage + "%");
    $("#coverage-ring").setAttribute("aria-label", coverage + " percent called");
    $("#uncalled-count").textContent = count(result.total - result.called);
    $("#stage-scope").textContent = list.value !== "0" ? list.selectedOptions[0].textContent : "All matching prospects";
    $("#show-uncalled").setAttribute("aria-pressed", String(calls.value === "uncalled"));
    $("#show-uncalled").replaceChildren(node("span",calls.value === "uncalled" ? "Clear call filter" : "View uncalled"),
      icon("arrow-up-right"));
    $("#map-selection").textContent = stage ? stageLabels[stage] + " selected" : "All stages";
    $("#map-back").hidden = !stage;
    if (mapView) return;
    $("#prospect-active-stages").textContent = `${segments.length} of ${atlasStages.length} stages with prospects`;
    for (const [key, value] of [["total", result.total], ["called", result.called], ["engaged", engaged], ["booked", booked]]) {
      $("#prospect-pipeline-" + key).textContent = count(value);
    }
    lastMatchedTotal = Number(result.matched || 0);
    const matched = count(result.matched) + (result.matched === 1 ? " prospect" : " prospects");
    summary.textContent = grouped.checked || result.matched <= result.records.length ?
      matched : count(result.records.length) + " shown · " + matched;
    results.classList.toggle("is-grouped", result.groups.length > 0);
    if (result.groups.length) {
      lastRecords = [];
      directoryGroups(result.groups);
    } else if (result.records.length) {
      lastRecords = result.records;
      results.replaceChildren(directoryTable(result.records));
    } else {
      lastRecords = [];
      const empty = node("div", undefined, "prospect-empty");
      const filtered = stage || search.value || list.value !== "0" || calls.value || Object.keys(filters).length;
      empty.append(node("strong", filtered ? "No matching prospects" : "No prospects yet"),
                   node("p", filtered ? "Adjust the search or filters." : "Import a list to start tracking engagement."));
      if (!filtered) {
        const importLink = node("button", "Import CSV", "primary");
        importLink.type = "button";
        importLink.dataset.openImport = "";
        empty.append(importLink);
      }
      results.replaceChildren(empty);
    }
    syncBulkBar();
    results.scrollTop = 0;
    next = pageAfter(result);
    pager.hidden = grouped.checked || (!next && pageCursors.length === 1);
    previousPage.disabled = pageCursors.length === 1;
    nextPage.disabled = !next;
    $("#prospect-page").textContent = "Page " + pageCursors.length;
  }

  function describeEvent(item) {
    if (item.kind === "call") return outcomes[item.value] || "Call logged";
    if (item.kind === "stage") return item.value === "auto" ? "Automatic stage restored" : "Stage changed to " + stageLabels[item.value];
    if (item.kind === "booking") return "Appointment booked";
    return channelName(item.value) + (item.kind === "reply" ? " reply" : " sent");
  }

  function displayDetail(record) {
    detail = record;
    permissionForm.hidden = true;
    const editForm = $("#detail-edit-form");
    if (editForm) {
      editForm.hidden = true;
      const f = editForm.elements;
      f.name.value = record.name || "";
      f.company.value = record.company || "";
      f.title.value = record.title || "";
      f.deal_value.value = record.deal_value_cents ? String((record.deal_value_cents / 100).toFixed(2)).replace(/\.00$/, "") : "";
      f.deal_probability.value = record.deal_probability ? String(record.deal_probability) : "";
      f.expected_close.value = record.expected_close || "";
      f.email.value = record.channels?.find(c => c.channel === "email")?.address || "";
      f.phone.value = record.phone || record.channels?.find(c => c.channel === "sms")?.address || "";
      f.niche.value = record.niche || "";
      f.owner.value = record.owner || "";
      f.city.value = record.city || "";
      f.region.value = record.region || "";
      f.website.value = record.website || "";
      f.linkedin.value = record.linkedin || "";
      f.notes.value = record.notes || "";
    }
    const callNowBtn = $("#detail-call-now");
    if (callNowBtn) {
      const pPhone = record.phone || record.channels?.find(c => c.channel === "sms")?.address || "";
      callNowBtn.textContent = pPhone ? `Call ${pPhone}` : "Call";
    }
    $("#detail-name").textContent = record.display_name;
    const country = {US: "United States", CA: "Canada"}[record.country] || record.country;
    const place = [record.city, record.region_name, country].filter(Boolean).join(", ");
    const company = record.display_kind === "company" ? "" : record.display_company;
    const location = record.region_name ? place : record.location || place;
    $("#detail-company").textContent = [...new Set([company,record.niche,location,...record.lists].filter(Boolean))].join(" · ");
    displayProfile(record);
    $("#detail-status").replaceChildren(stageTag(record.stage),node("span",record.called ? "Called" : "Not called",record.called ? "call-tag called" : "call-tag"));
    $("#detail-last-call").textContent = record.last_call ?
      "Last call · " + (outcomes[record.last_call.value] || "Call logged") + " · " + campaignDate(record.last_call.created) : "No calls logged";
    const channels = $("#detail-channels");
    channels.replaceChildren(...record.channels.map(method => {
      const row = node("div",undefined,"detail-method");
      const info = node("span");
      info.append(node("strong",method.address),node("small",channelName(method.channel) + " · " +
        (method.suppressed ? "Opted out" : method.opted_in ? "Opted in" : "Consent unavailable")));
      const conversation = control("Open " + channelName(method.channel).toLowerCase() + " conversation",async () => {
        modal.close();
        location.hash = "inbox";
        await openThread(method.id);
      });
      const actions = node("div", undefined, "detail-method-actions");
      actions.append(conversation);
      if (!method.opted_in && !method.suppressed) actions.append(control("Record permission", () => {
        permissionForm.reset();
        permissionForm.dataset.contact = method.id;
        $("#detail-permission-address").textContent = method.address;
        $("#detail-permission-confirm").textContent = "They agreed to receive " +
          (method.channel === "sms" ? "SMS" : "email") + " campaigns.";
        permissionForm.hidden = false;
        permissionForm.elements.source.focus();
      }));
      row.append(info,actions);
      return row;
    }));
    if (!record.channels.length) channels.append(node("p","No business email or phone on file.","hint"));
    const select = stageForm.elements.stage;
    select.replaceChildren(new Option("Automatic tracking",""),...Object.entries(stageLabels).map(([key,label]) => new Option(label,key)));
    select.value = record.override ?? "";
    const history = $("#detail-activity");
    history.replaceChildren(...record.activity.map(item => {
      const line = node("li");
      const head = node("div",undefined,"activity-line");
      head.append(node("strong",describeEvent(item)),node("small",campaignDate(item.created)));
      line.append(head);
      if (item.note) line.append(node("p",item.note));
      return line;
    }));
    if (!record.activity.length) history.append(node("li","No calls, messages, or bookings recorded yet.","hint"));
  }

  function displayProfile(record) {
    const fields = [
      ["Title", record.title], ["Owner", record.owner], ["Website", record.website, true],
      ["LinkedIn", record.linkedin, true], ["Email verification", record.email_verification],
      ["Outreach status", record.outreach_status], ["Sub-niche", record.sub_niche], ["Headcount", record.headcount],
      ["Source", record.source], ["Notes", record.notes],
    ].filter(([, value]) => value);
    $("#detail-profile").hidden = !fields.length;
    $("#detail-profile-fields").replaceChildren(...fields.map(([label, value, url]) => {
      const row = node("div", undefined, label === "Notes" ? "detail-profile-notes" : "");
      const description = node("dd");
      description.append(url ? profileLink(value) : document.createTextNode(value));
      row.append(node("dt", label), description);
      return row;
    }));
  }

  function profileLink(value) {
    const website = /^(?:[\w-]+\.)+[\w-]+(?=[:/?#]|$)/.test(value) ? "https://" + value : value;
    try {
      const url = new URL(website);
      if (["https:", "http:"].includes(url.protocol) && !url.username && !url.password) {
        const link = node("a", value);
        link.href = url.href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        return link;
      }
    } catch {}
    return document.createTextNode(value);
  }

  $("#detail-permission-cancel").addEventListener("click", () => {
    permissionForm.hidden = true;
    const method = detail.channels.findIndex(channel => channel.id === Number(permissionForm.dataset.contact));
    const actions = $$(".detail-method-actions", $("#detail-channels"))[method];
    actions?.lastElementChild.focus();
  });
  saveDetail(permissionForm, "/api/prospects/permission", fields => ({
    contact_id: Number(permissionForm.dataset.contact), source: fields.source.value,
    consent_at: new Date(fields.consent_at.value).toISOString(), confirm_consent: fields.confirm_consent.checked,
  }), "Campaign permission recorded.");

  function detailMessage(message,error = false) {
    const text = $("#detail-feedback");
    text.textContent = message;
    text.classList.toggle("error",error);
    text.hidden = false;
  }

  async function openDetail(id,trigger) {
    const request = ++detailRequest;
    const page = location.hash.replace(/^#/, "").split("/")[0];
    if (trigger) trigger.setAttribute("aria-busy","true");
    try {
      const record = await api("/api/prospects/" + id);
      if (request !== detailRequest || page !== location.hash.replace(/^#/, "").split("/")[0]) return;
      callForm.reset();
      callRequest = crypto.randomUUID();
      detailTrigger = trigger;
      detailPage = page;
      $("#detail-feedback").hidden = true;
      displayDetail(record);
      if (!modal.open) modal.show();
    } catch (error) {
      flash(error.message,true);
    } finally {
      if (trigger) trigger.removeAttribute("aria-busy");
    }
  }

  function saveDetail(form,path,values,success) {
    form.addEventListener("submit",async event => {
      event.preventDefault();
      const button = event.submitter || form.querySelector('button[type="submit"]');
      if (!detail || button.disabled) return;
      const {id} = detail;
      button.disabled = true;
      try {
        const updated = await api(path,{prospect_id:id,...values(form.elements)});
        if (detail?.id === id && modal.open) {
          if (form === callForm) { callForm.reset(); callRequest = crypto.randomUUID(); }
          displayDetail(updated);
          detailMessage(success);
        }
        atlas?.updateProspect(updated,group.value,listNames);
        if (graphRequest) graphDirty = true;
        listRequest?.abort();
        void refreshList();
        document.dispatchEvent(new CustomEvent("gd:prospect-updated"));
      } catch (error) {
        if (detail?.id === id && modal.open) detailMessage(error.message,true);
      } finally {
        button.disabled = false;
      }
    });
  }

  search.addEventListener("input",() => {
    clearTimeout(timer);
    focusSearch = true;
    timer = setTimeout(resetPages,210);
  });
  search.addEventListener("keydown",event => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    focusSearch = true;
    resetPages();
  });
  document.addEventListener("keydown",event => {
    if (overview.hidden || state?.mode === "locked") return;
    if (event.key === "Escape" && modal.open) { modal.close(); return; }
    if (event.key === "Escape" && surface.classList.contains("expanded")) { expand(false); return; }
  });
  list.addEventListener("change",resetPages);
  calls.addEventListener("change",resetPages);
  $("#show-uncalled").addEventListener("click",() => {
    calls.value = calls.value === "uncalled" ? "" : "uncalled";
    resetPages();
  });
  group.addEventListener("change",() => { if (atlas?.rows.length) atlas.setRows(atlas.rows,group.value,listNames); });
  mapToggle.addEventListener("click",() => {
    const hash = mapView ? "#overview/list" : "#overview/map";
    if (location.hash !== hash) location.hash = hash;
    else syncOverview();
  });
  grouped.addEventListener("change", resetPages);
  filterToggle.addEventListener("click", () => {
    filterPanel.hidden = !filterPanel.hidden;
    filterToggle.setAttribute("aria-expanded", String(!filterPanel.hidden));
    if (filterPanel.hidden) {
      filterMenus.close();
      facetRequest?.abort();
    }
  });
  columnToggle.addEventListener("click", () => {
    const all = directory.classList.toggle("show-all-columns");
    columnToggle.setAttribute("aria-pressed", String(all));
    columnToggle.textContent = all ? "Compact columns" : "All columns";
    columnToggle.title = all ? "Show compact columns" : "Show all columns";
    if (!all) for (const table of $$(".prospect-table-scroll", results)) table.scrollLeft = 0;
  });
  $("#prospect-clear-filters").addEventListener("click", () => {
    filters = {};
    search.value = "";
    calls.value = "";
    list.value = "0";
    stage = "";
    stageSelect.value = "";
    savedView.value = "";
    filterMenus.close();
    resetPages();
  });
  $("#prospect-save-segment").addEventListener("click", () => SegmentUI.open(prospectCriteria()));
  $("#prospect-save-view").addEventListener("click", () => {
    viewForm.elements.name.value = views.find(view => String(view.id) === savedView.value)?.name || "";
    $("#prospect-view-status").textContent = "";
    viewDialog.showModal();
  });
  viewForm.addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.submitter;
    button.disabled = true;
    try {
      const saved = await api("/api/prospects/views", {name:viewForm.elements.name.value, settings:directorySettings()});
      viewDialog.close();
      await loadViews(String(saved.id));
      flash("View saved.");
    } catch (error) {
      $("#prospect-view-status").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
  savedView.addEventListener("change", () => {
    const settings = views.find(view => String(view.id) === savedView.value)?.settings;
    if (!settings) return;
    filters = settings.filters;
    search.value = settings.q;
    calls.value = settings.called;
    list.value = String(settings.list_id);
    if (!list.value) list.value = "0";
    stage = settings.stage;
    stageSelect.value = stage;
    sorting = {sort:settings.sort, direction:settings.direction};
    grouped.checked = settings.grouped;
    filterMenus.close();
    resetPages();
  });
  $("#map-expand").addEventListener("click",() => expand(!surface.classList.contains("expanded")));
  $("#map-refresh").addEventListener("click",event => run(event.currentTarget,refresh));
  $("#map-back").addEventListener("click",() => pickStage(""));
  $("#map-reset").addEventListener("click",() => pickStage(""));
  $("#map-zoom-in").addEventListener("click",() => atlas?.zoom(1.32));
  $("#map-zoom-out").addEventListener("click",() => atlas?.zoom(1/1.32));
  nextPage.addEventListener("click",() => {
    if (next) { pageCursors.push(next); next = null; void refreshList(); }
  });
  previousPage.addEventListener("click",() => {
    if (pageCursors.length > 1) { pageCursors.pop(); void refreshList(); }
  });
  modal.addEventListener("close",() => {
    const row = $$(".prospect-open", results).find(item => item.dataset.prospectId === String(detail?.id) && item.offsetParent);
    const trigger = row || detailTrigger;
    if (trigger?.getClientRects().length) trigger.focus({preventScroll: true});
    detail = null;
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && modal.open && !$("#command-palette").open) modal.close();
  });
  saveDetail(stageForm,"/api/prospects/stage",e => ({stage:e.stage.value}),"Pipeline stage saved.");
  saveDetail(callForm,"/api/prospects/call",e => ({outcome:e.outcome.value,note:e.note.value,request_id:callRequest}),"Call logged.");

  document.addEventListener("gd:open-prospect", event => {
    if (state?.mode === "locked") return;
    void openDetail(event.detail.id, event.detail.trigger);
  });
  document.addEventListener("gd:board-refresh", () => {
    if (viewMode === "board" && window.GDKanban) void window.GDKanban.load(prospectCriteria());
  });

  // View Switcher (List / Kanban Board / Map)
  for (const btn of $$("[data-overview-mode]")) {
    btn.addEventListener("click", () => {
      const m = btn.dataset.overviewMode;
      location.hash = m === "list" ? "overview/list" : m === "board" ? "overview/board" : "overview/map";
    });
  }

  // + New Prospect Dialog
  $("#prospect-new-open")?.addEventListener("click", () => {
    const dlg = $("#new-prospect-dialog");
    const sel = $("#new-prospect-list");
    if (sel && state?.lists) {
      sel.replaceChildren(new Option("None", "0"), ...state.lists.map(l => new Option(l.name, l.id)));
    }
    $("#new-prospect-form")?.reset();
    if (dlg && !dlg.open) dlg.showModal();
  });
  if ($("#new-prospect-form")) {
    listen($("#new-prospect-form"), async e => {
      const created = await api("/api/prospects/create", {
        name: e.name.value,
        company: e.company.value,
        email: e.email.value,
        phone: e.phone.value,
        title: e.title.value,
        niche: e.niche.value,
        city: e.city.value,
        region: e.region.value,
        deal_value: e.deal_value.value,
        owner: e.owner.value,
        list_id: Number(e.list_id.value || 0),
        stage: e.stage.value,
        notes: e.notes.value,
        opted_in: e.opted_in.checked,
      });
      $("#new-prospect-dialog").close();
      await refresh();
      flash(`Created prospect ${created.display_name || "record"}.`);
      if (viewMode === "board" && window.GDKanban) void window.GDKanban.load(prospectCriteria());
    });
  }

  // Export CSV & Power Dial filtered prospects
  $("#prospect-export-csv")?.addEventListener("click", ev => run(ev.currentTarget, async () => {
    const resp = await fetch("/api/prospects/export", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-GD-Request": "1"},
      body: JSON.stringify(prospectCriteria()),
    });
    if (!resp.ok) throw Error("Could not export prospects.");
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = node("a");
    a.href = url;
    a.download = "prospects-export.csv";
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    flash("Exported filtered prospects to CSV.");
  }));

  $("#prospect-power-dial")?.addEventListener("click", () => {
    window.GDPowerDialer?.startFromCriteria("Filtered Prospects", prospectCriteria());
  });

  // Top "Check all" control & Bulk Action Bar Controls
  function bulkTargetPayload() {
    return selectAllMatching ? {criteria: prospectCriteria()} : {ids: [...selectedIds]};
  }

  $("#prospect-check-all")?.addEventListener("change", ev => {
    const checked = ev.currentTarget.checked;
    if (checked) {
      for (const r of lastRecords) selectedIds.add(r.id);
      if (hasActiveFilter() && lastMatchedTotal > lastRecords.length) {
        selectAllMatching = true;
      }
    } else {
      selectedIds.clear();
      selectAllMatching = false;
    }
    syncBulkBar();
  });

  $("#prospect-bulk-select-all")?.addEventListener("click", () => {
    if (!lastMatchedTotal) return;
    selectAllMatching = true;
    for (const r of lastRecords) selectedIds.add(r.id);
    syncBulkBar();
  });

  $("#prospect-bulk-campaign")?.addEventListener("click", () => {
    const activeCount = selectAllMatching ? lastMatchedTotal : selectedIds.size;
    if (!activeCount) return;
    const handoff = selectAllMatching
      ? {
          mode: "criteria",
          criteria: prospectCriteria(),
          label: buildSelectionLabel(),
          total: lastMatchedTotal,
          autoDraft: true,
        }
      : {
          mode: "prospect_ids",
          prospectIds: [...selectedIds],
          label: buildSelectionLabel(),
          total: selectedIds.size,
          autoDraft: true,
        };
    window.__gdPendingStudioAudience = handoff;
    location.hash = "campaigns/assistant";
    window.setTimeout(() => {
      document.dispatchEvent(new CustomEvent("gd:studio-prospects", {detail: handoff}));
    }, 60);
  });

  $("#prospect-bulk-clear")?.addEventListener("click", () => {
    selectedIds.clear();
    selectAllMatching = false;
    syncBulkBar();
  });
  $("#prospect-bulk-stage")?.addEventListener("change", ev => {
    const val = ev.target.value;
    const activeCount = selectAllMatching ? lastMatchedTotal : selectedIds.size;
    if (!val || !activeCount) return;
    void run(ev.target, async () => {
      await api("/api/prospects/bulk", {...bulkTargetPayload(), action: "set_stage", stage: val});
      ev.target.value = "";
      selectedIds.clear();
      selectAllMatching = false;
      syncBulkBar();
      await refresh();
      flash("Updated pipeline stage for selected prospects.");
    });
  });
  $("#prospect-bulk-apply-owner")?.addEventListener("click", ev => run(ev.currentTarget, async () => {
    const owner = $("#prospect-bulk-owner").value.trim();
    const activeCount = selectAllMatching ? lastMatchedTotal : selectedIds.size;
    if (!activeCount) return;
    await api("/api/prospects/bulk", {...bulkTargetPayload(), action: "set_owner", owner});
    $("#prospect-bulk-owner").value = "";
    selectedIds.clear();
    selectAllMatching = false;
    syncBulkBar();
    await refresh();
    flash(`Assigned selected prospects to ${owner || "Unassigned"}.`);
  }));
  $("#prospect-bulk-list")?.addEventListener("change", ev => {
    const lid = Number(ev.target.value || 0);
    const activeCount = selectAllMatching ? lastMatchedTotal : selectedIds.size;
    if (!lid || !activeCount) return;
    void run(ev.target, async () => {
      await api("/api/prospects/bulk", {...bulkTargetPayload(), action: "add_to_list", list_id: lid});
      ev.target.value = "";
      selectedIds.clear();
      selectAllMatching = false;
      syncBulkBar();
      await refresh();
      flash("Added selected prospects to list.");
    });
  });
  $("#prospect-bulk-dial")?.addEventListener("click", () => {
    if (selectAllMatching) {
      window.GDPowerDialer?.startFromCriteria(buildSelectionLabel(), prospectCriteria());
      return;
    }
    const leads = lastRecords.filter(r => selectedIds.has(r.id)).map(r => ({
      ...r, phone: r.methods?.sms?.address || r.phone || "",
    }));
    if (leads.length) window.GDPowerDialer?.startWithLeads(`Selected (${leads.length})`, leads);
  });
  $("#prospect-bulk-delete")?.addEventListener("click", ev => run(ev.currentTarget, async () => {
    const activeCount = selectAllMatching ? lastMatchedTotal : selectedIds.size;
    if (!activeCount) return;
    if (!confirm(`Permanently delete ${count(activeCount)} selected prospect(s)?`)) return;
    await api("/api/prospects/bulk", {...bulkTargetPayload(), action: "delete"});
    selectedIds.clear();
    selectAllMatching = false;
    syncBulkBar();
    await refresh();
    flash("Deleted selected prospects.");
  }));

  // Prospect Drawer Quick Actions: Call, Edit, Quick Tasks, Delete
  $("#detail-call-now")?.addEventListener("click", () => {
    if (!detail) return;
    const phone = detail.phone || detail.channels?.find(c => c.channel === "sms")?.address || "";
    const emailContact = detail.channels?.find(c => c.channel === "email") || detail.channels?.[0];
    document.dispatchEvent(new CustomEvent("gd:open-dialer", {
      detail: {phone, name: detail.display_name || "", contactId: emailContact?.id || 0, prospectId: detail.id},
    }));
  });
  $("#detail-text-now")?.addEventListener("click", () => {
    if (!detail) return;
    const phone = detail.channels?.find(c => c.channel === "sms")?.address || detail.phone || "";
    modal.close();
    window.GDSms?.textNumber(phone, detail.display_name || "");
  });
  $("#detail-edit-toggle")?.addEventListener("click", () => {
    const f = $("#detail-edit-form");
    if (f) f.hidden = !f.hidden;
  });
  $("#detail-edit-cancel")?.addEventListener("click", () => {
    const f = $("#detail-edit-form");
    if (f) f.hidden = true;
  });
  if ($("#detail-edit-form")) {
    saveDetail($("#detail-edit-form"), "/api/prospects/update", e => ({
      name: e.name.value,
      company: e.company.value,
      title: e.title.value,
      deal_value: e.deal_value.value,
      deal_probability: e.deal_probability.value,
      expected_close: e.expected_close.value,
      email: e.email.value,
      phone: e.phone.value,
      niche: e.niche.value,
      owner: e.owner.value,
      city: e.city.value,
      region: e.region.value,
      website: e.website.value,
      linkedin: e.linkedin.value,
      notes: e.notes.value,
    }), "Prospect updated.");
  }
  $("#detail-task-2d")?.addEventListener("click", ev => run(ev.currentTarget, async () => {
    if (!detail) return;
    await window.GDTasks?.quickSchedule({
      title: `Follow up with ${detail.display_name}`,
      kind: "call",
      prospectId: detail.id,
      dueDays: 2,
    });
  }));
  $("#detail-task-7d")?.addEventListener("click", ev => run(ev.currentTarget, async () => {
    if (!detail) return;
    await window.GDTasks?.quickSchedule({
      title: `Check in with ${detail.display_name}`,
      kind: "followup",
      prospectId: detail.id,
      dueDays: 7,
    });
  }));
  $("#detail-studio-onboard")?.addEventListener("click", ev => run(ev.currentTarget, async () => {
    if (!detail) return;
    const res = await api("/api/studio/brands/from-prospect", {prospect_id: detail.id});
    flash(res.already_existed ? "Brand already exists in Studio — opening portal…" : "Brand onboarded to Studio — opening portal…");
    if (res.studio_url) window.location.assign(res.studio_url);
  }));
  $("#detail-delete-btn")?.addEventListener("click", ev => run(ev.currentTarget, async () => {
    if (!detail) return;
    if (!confirm(`Delete prospect ${detail.display_name}?`)) return;
    await api("/api/prospects/delete", {ids: [detail.id]});
    modal.close();
    await refresh();
    flash("Prospect deleted.");
  }));
  document.addEventListener("gd:navigate",event => {
    if (modal.open && detailPage !== event.detail) modal.close();
    syncOverview();
  });
  document.addEventListener("gd:refresh",() => {
    if (atlas?.rows.length || !graphRequest) graphDirty = true;
    matchingSearch = null;
    syncOverview();
  });
  if (state) syncOverview();
})();

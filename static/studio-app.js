/* GD Studio — Production Pipeline Portal Controller */
(function () {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const V = () => window.GDStudioViews;
  const esc = s => V().esc(s);

  const state = {
    boot: null,
    section: "workspace", // workspace | hq | intake | automations | trash
    level: "task", // task | project
    view: "list", // list | board | files | workload | calendar | analytics
    scope: { type: "all", id: null }, // all | folder | brand | project | subfolder
    treeSearch: "",
    collapsedFolders: {},
    collapsedBrands: {},
    collapsedGroups: {},
    expandedParents: {},
    selectedIds: new Set(),
    search: "",
    sort: "custom",
    keepFilters: true,
    filters: { editor: "", deadline: "", file_type: "", task_kind: "", versions: "" },
    display: {
      showEmptyGroups: true,
      columns: {
        chat: true, brand: true, project: true, subfolder: true, deadline: true,
        assignees: true, pricing: true, revisions: true, posting: true, priority: true, time_est: false,
      },
      cutColumns: { status: true, assignees: true, deadline: true },
    },
    calendarMode: "deadline",
    tasks: [],
    extraData: null,
  };

  let toastTimer = null;
  function toast(msg) {
    const el = $("#st-toast");
    if (!el) return;
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 3400);
  }

  async function api(url, method = "GET", body = null) {
    const opts = {
      method,
      credentials: "same-origin",
      headers: { "X-GD-Request": "1" },
    };
    if (body !== null && method !== "GET") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) {
      window.location.assign("/login");
      throw new Error("Sign in required.");
    }
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  async function uploadFile(file, meta = {}) {
    const init = await api("/api/studio/media/upload-init", "POST", {
      original_name: file.name,
      mime_type: file.type || "application/octet-stream",
      size_bytes: file.size || 0,
      brand_id: meta.brand_id || null,
      project_id: meta.project_id || null,
      asset_scope: meta.asset_scope || "task",
    });
    if (init.backend === "s3" && init.upload_url) {
      const putRes = await fetch(init.upload_url, {
        method: "PUT",
        headers: { "Content-Type": init.mime_type },
        body: file,
      });
      if (!putRes.ok) throw new Error("Object storage upload failed.");
    } else if (init.upload_url) {
      const upRes = await fetch(init.upload_url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-GD-Request": "1", "Content-Type": init.mime_type },
        body: file,
      });
      if (!upRes.ok) throw new Error("Media upload failed.");
    }
    await api("/api/studio/media/upload-complete", "POST", { file_id: init.file_id, size_bytes: file.size || 0 });
    return init;
  }

  function closePopovers() {
    $("#st-popover-root").innerHTML = "";
  }

  function closeModals() {
    $("#st-modal-root").innerHTML = "";
  }

  function openPopover(anchorEl, html, wireFn) {
    closePopovers();
    const r = anchorEl.getBoundingClientRect();
    const pop = document.createElement("div");
    pop.className = "st-popover";
    pop.innerHTML = html;
    pop.style.top = (r.bottom + 6) + "px";
    pop.style.left = Math.max(12, r.left) + "px";
    $("#st-popover-root").appendChild(pop);
    wireFn(pop);
    requestAnimationFrame(() => {
      const pr = pop.getBoundingClientRect();
      if (pr.right > window.innerWidth - 12) {
        pop.style.left = Math.max(12, window.innerWidth - pr.width - 12) + "px";
      }
      if (pr.bottom > window.innerHeight - 12) {
        pop.style.top = Math.max(12, r.top - pr.height - 6) + "px";
      }
    });
    setTimeout(() => {
      const dismiss = ev => {
        if (!pop.contains(ev.target) && !anchorEl.contains(ev.target)) {
          closePopovers();
          document.removeEventListener("mousedown", dismiss);
        }
      };
      document.addEventListener("mousedown", dismiss);
    }, 0);
  }

  function openModal(title, bodyHtml, wireFn, opts = {}) {
    closeModals();
    const wrap = document.createElement("div");
    wrap.className = "st-modal-backdrop";
    wrap.innerHTML = `<div class="st-modal ${opts.small ? "sm" : ""}" role="dialog" aria-modal="true">
      <div class="st-modal-hdr"><h3>${esc(title)}</h3><button type="button" class="st-icon-btn js-m-close">×</button></div>
      <div class="st-modal-body">${bodyHtml}</div>
    </div>`;
    $("#st-modal-root").appendChild(wrap);
    wrap.querySelector(".js-m-close")?.addEventListener("click", closeModals);
    wrap.addEventListener("mousedown", ev => { if (ev.target === wrap) closeModals(); });
    if (wireFn) wireFn(wrap);
  }

  /* --------------------------------------------------------------------
     Bootstrap & Tree Sidebar
     -------------------------------------------------------------------- */
  async function loadBootstrap() {
    state.boot = await api("/api/studio/bootstrap");
    const b = state.boot;
    $("#st-workspace-name").textContent = (b.business || "GD Studio").toUpperCase();
    const badge = $("#st-mode-badge");
    badge.hidden = b.mode === "live";
    badge.textContent = b.mode === "live" ? "Live" : "Demo";

    $("#st-crm-switch").hidden = !b.user.can_access_crm;
    $("#st-signout-btn").hidden = b.mode !== "live";
    $("#st-rail-intake").hidden = !b.user.can_manage;
    $("#st-tree-add").hidden = !b.user.can_manage;
    $("#st-user-avatar").textContent = V().initials(b.user.name);
    $("#st-user-avatar").title = `${b.user.name} (${b.user.role})`;

    const nb = $("#st-notif-badge");
    nb.hidden = !(b.counts.unread_notifications > 0);
    nb.textContent = String(b.counts.unread_notifications || 0);

    const tb = $("#st-trash-badge");
    tb.hidden = !(b.counts.trash > 0);
    tb.textContent = String(b.counts.trash || 0);

    const usedGb = (b.storage.used_bytes / (1024 ** 3)).toFixed(2);
    const pct = Math.min(100, Math.max(2, Math.round((b.storage.used_bytes / Math.max(1, b.storage.quota_bytes)) * 100)));
    $("#st-storage-label").textContent = `${usedGb} GB of ${b.storage.quota_gb} GB`;
    $("#st-storage-backend").textContent = b.storage_backend === "s3" ? "S3 / R2" : "Local";
    $("#st-storage-fill").style.width = `${pct}%`;

    // Populate bulk selectors
    $("#st-bulk-status").innerHTML = b.statuses.map(s => `<option value="${esc(s.key)}">${esc(s.label)}</option>`).join("");
    $("#st-bulk-assignee").innerHTML = b.members.filter(m => m.role !== "rep").map(m => `<option value="${m.id}">${esc(m.name)}</option>`).join("");

    renderTree();
  }

  function renderTree() {
    const b = state.boot;
    if (!b) return;
    const q = state.treeSearch.trim().toLowerCase();
    $("#st-all-brands").classList.toggle("active", state.scope.type === "all" && state.section === "workspace");

    const projectsByBrand = new Map();
    for (const p of b.projects) {
      if (!projectsByBrand.has(p.brand_id)) projectsByBrand.set(p.brand_id, []);
      projectsByBrand.get(p.brand_id).push(p);
    }
    const sfByProj = new Map();
    for (const sf of b.subfolders) {
      if (!sfByProj.has(sf.project_id)) sfByProj.set(sf.project_id, []);
      sfByProj.get(sf.project_id).push(sf);
    }

    const brandsByFolder = new Map();
    for (const f of b.folders) brandsByFolder.set(f.id, []);
    brandsByFolder.set(null, []);
    for (const br of b.brands) {
      const fk = brandsByFolder.has(br.folder_id) ? br.folder_id : null;
      brandsByFolder.get(fk).push(br);
    }

    const I = V().ICONS;
    let html = "";
    const renderBrandNode = br => {
      const projs = projectsByBrand.get(br.id) || [];
      const brandMatch = !q || br.name.toLowerCase().includes(q) || projs.some(p => p.name.toLowerCase().includes(q));
      if (!brandMatch) return "";
      const bCollapsed = !!state.collapsedBrands[br.id];
      const isBActive = state.section === "workspace" && state.scope.type === "brand" && state.scope.id === br.id;
      let s = `<div>
        <div class="st-tree-item brand ${isBActive ? "active" : ""}" data-scope-type="brand" data-scope-id="${br.id}">
          <span class="st-tree-caret js-toggle-brand" data-bid="${br.id}">${bCollapsed ? I.chevRight : I.chevDown}</span>
          <span class="st-avatar xs" style="background:${esc(br.avatar_color || V().avatarColor(br.name))}">${esc(V().initials(br.name))}</span>
          <span class="st-tree-label">${esc(br.name)}</span>
          ${b.user.can_manage ? `<button type="button" class="st-tree-act js-brand-gear" data-bid="${br.id}" title="Brand Brain & ACLs">${I.more}</button>` : ""}
        </div>`;
      if (!bCollapsed) {
        s += `<div class="st-tree-children">`;
        s += `<div class="st-tree-item asset js-open-brand-assets" data-bid="${br.id}"><span style="color:var(--ink-muted);display:inline-flex">${I.folder}</span><span class="st-tree-label">Brand assets</span></div>`;
        for (const p of projs) {
          if (q && !br.name.toLowerCase().includes(q) && !p.name.toLowerCase().includes(q)) continue;
          const isPActive = state.section === "workspace" && state.scope.type === "project" && state.scope.id === p.id;
          s += `<div class="st-tree-item project ${isPActive ? "active" : ""}" data-scope-type="project" data-scope-id="${p.id}">
            <span style="color:var(--ink-muted);display:inline-flex">${I.folder}</span>
            <span class="st-tree-label">${esc(p.name)}</span>
            ${p.counts?.total ? `<span class="st-tree-count">${p.counts.total}</span>` : ""}
          </div>`;
          for (const sf of (sfByProj.get(p.id) || [])) {
            const isSActive = state.section === "workspace" && state.scope.type === "subfolder" && state.scope.id === sf.id;
            s += `<div class="st-tree-item subfolder ${isSActive ? "active" : ""}" data-scope-type="subfolder" data-scope-id="${sf.id}">
              <span style="color:var(--ink-muted)">↳</span><span class="st-tree-label">${esc(sf.name)}</span>
            </div>`;
          }
        }
        s += `</div>`;
      }
      s += `</div>`;
      return s;
    };

    for (const f of b.folders) {
      const list = brandsByFolder.get(f.id) || [];
      const body = list.map(renderBrandNode).join("");
      if (q && !body) continue;
      const fCollapsed = !!state.collapsedFolders[f.id];
      html += `<div>
        <div class="st-tree-folder-hdr" data-fid="${f.id}">
          <span class="st-tree-caret">${fCollapsed ? I.chevRight : I.chevDown}</span>
          <span style="color:var(--ink-muted);display:inline-flex">${I.folderOpen}</span>
          <span class="st-tree-label">${esc(f.name)}</span>
        </div>
        ${fCollapsed ? "" : body}
      </div>`;
    }
    const ungrouped = (brandsByFolder.get(null) || []).map(renderBrandNode).join("");
    if (ungrouped) html += ungrouped;

    const listEl = $("#st-tree-list");
    listEl.innerHTML = html || `<div style="padding:14px;color:var(--ink-muted);font-size:12px">No brands yet.</div>`;

    listEl.querySelectorAll(".st-tree-folder-hdr").forEach(el => {
      el.addEventListener("click", () => {
        const fid = Number(el.dataset.fid);
        state.collapsedFolders[fid] = !state.collapsedFolders[fid];
        renderTree();
      });
    });
    listEl.querySelectorAll(".js-toggle-brand").forEach(el => {
      el.addEventListener("click", ev => {
        ev.stopPropagation();
        const bid = Number(el.dataset.bid);
        state.collapsedBrands[bid] = !state.collapsedBrands[bid];
        renderTree();
      });
    });
    listEl.querySelectorAll("[data-scope-type]").forEach(el => {
      el.addEventListener("click", ev => {
        if (ev.target.closest("button")) return;
        selectScope(el.dataset.scopeType, Number(el.dataset.scopeId));
      });
    });
    listEl.querySelectorAll(".js-brand-gear").forEach(btn => {
      btn.addEventListener("click", ev => {
        ev.stopPropagation();
        openBrandModal(Number(btn.dataset.bid));
      });
    });
    listEl.querySelectorAll(".js-open-brand-assets").forEach(el => {
      el.addEventListener("click", () => {
        state.section = "workspace";
        state.level = "task";
        state.view = "files";
        state.scope = { type: "brand", id: Number(el.dataset.bid) };
        syncChrome();
        loadActiveView();
      });
    });
  }

  function selectScope(type, id) {
    state.section = "workspace";
    state.scope = { type, id };
    if (!state.keepFilters) {
      state.filters = { editor: "", deadline: "", file_type: "", task_kind: "", versions: "" };
    }
    state.selectedIds.clear();
    syncChrome();
    renderTree();
    loadActiveView();
  }

  function syncChrome() {
    const b = state.boot;
    if (!b) return;
    document.querySelectorAll(".st-rail-btn[data-section]").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.section === state.section);
    });
    document.querySelectorAll(".st-level-toggle button").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.level === state.level);
    });
    document.querySelectorAll(".st-view-tab").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.view === state.view);
    });

    const inWs = state.section === "workspace";
    $("#st-ws-header").hidden = !inWs;
    $("#st-toolbar").hidden = !inWs || state.level === "project";
    $("#st-bulk-bar").hidden = !inWs || state.selectedIds.size === 0;
    const storageBox = $("#st-storage-box");
    if (storageBox) storageBox.hidden = !(inWs && state.view === "files");

    // Header title, icon, counters & context actions
    const I = V().ICONS;
    let title = "All brands";
    let scopeIco = I.building;
    let meta = `${b.counts.brands} brands · ${b.counts.tasks} tasks`;
    let actionsHtml = "";
    if (state.scope.type === "brand") {
      const br = b.brands.find(x => x.id === state.scope.id);
      if (br) {
        title = br.name;
        scopeIco = `<span class="st-avatar xs" style="background:${esc(br.avatar_color || V().avatarColor(br.name))}">${esc(V().initials(br.name))}</span>`;
        const pCount = b.projects.filter(p => p.brand_id === br.id).length;
        meta = `${pCount} projects · ${br.kind} brand`;
        if (b.user.can_manage) {
          actionsHtml = `<button type="button" class="st-pill-btn sm js-hdr-brand-brain">${I.building} Brand Brain & ACL</button>
            <button type="button" class="st-pill-btn sm js-hdr-share" data-scope="brand" data-id="${br.id}">${I.link} Share Client Portal</button>`;
        }
      }
    } else if (state.scope.type === "project") {
      const pr = b.projects.find(x => x.id === state.scope.id);
      const br = pr ? b.brands.find(x => x.id === pr.brand_id) : null;
      if (pr) {
        title = pr.name;
        scopeIco = I.folder;
        meta = `${br ? br.name + " · " : ""}${pr.counts?.total || 0} tasks`;
        if (b.user.can_manage) {
          actionsHtml = `<button type="button" class="st-pill-btn sm js-hdr-share" data-scope="project" data-id="${pr.id}">${I.link} Share Project Portal</button>`;
        }
      }
    } else if (state.scope.type === "subfolder") {
      const sf = b.subfolders.find(x => x.id === state.scope.id);
      if (sf) { title = sf.name; scopeIco = I.folderOpen; meta = "Sub-folder"; }
    }
    const icoEl = $("#st-scope-ico");
    if (icoEl) icoEl.innerHTML = scopeIco;
    $("#st-scope-title").textContent = title;
    $("#st-scope-meta").innerHTML = `<span>${esc(meta)}</span>` + (b.counts.overdue ? `<span class="st-overdue-pill">${I.clock} ${b.counts.overdue} overdue</span>` : "");
    $("#st-scope-actions").innerHTML = actionsHtml;
    $("#st-scope-actions .js-hdr-brand-brain")?.addEventListener("click", () => openBrandModal(state.scope.id));
    $("#st-scope-actions .js-hdr-share")?.addEventListener("click", ev => {
      openShareModal(ev.currentTarget.dataset.scope, Number(ev.currentTarget.dataset.id), title);
    });

    const fCount = Object.values(state.filters).filter(Boolean).length;
    const fc = $("#st-filter-count");
    fc.hidden = fCount === 0;
    fc.textContent = String(fCount);

    const hiddenCols = Object.values(state.display.columns).filter(v => !v).length;
    $("#st-display-count").textContent = String(Object.values(state.display.columns).filter(Boolean).length);
    $("#st-display-btn").title = `${hiddenCols} hidden columns`;
    renderBulkBar();
  }

  function renderBulkBar() {
    const bar = $("#st-bulk-bar");
    bar.hidden = state.section !== "workspace" || state.selectedIds.size === 0;
    $("#st-bulk-count").textContent = `${state.selectedIds.size} selected`;
  }

  /* --------------------------------------------------------------------
     Active View Loader
     -------------------------------------------------------------------- */
  function buildTaskQuery(extra = {}) {
    const qs = new URLSearchParams();
    if (state.scope.type === "folder") qs.set("folder_id", state.scope.id);
    if (state.scope.type === "brand") qs.set("brand_id", state.scope.id);
    if (state.scope.type === "project") qs.set("project_id", state.scope.id);
    if (state.scope.type === "subfolder") qs.set("subfolder_id", state.scope.id);
    if (state.search) qs.set("search", state.search);
    if (state.sort) qs.set("sort", state.sort);
    for (const [k, v] of Object.entries(state.filters)) if (v) qs.set(k, v);
    for (const [k, v] of Object.entries(extra)) if (v) qs.set(k, v);
    return qs.toString();
  }

  async function loadActiveView() {
    const canvas = $("#st-canvas");
    if (!state.boot) return;
    try {
      if (state.section === "hq") {
        const data = await api("/api/studio/hq/boards");
        canvas.replaceChildren(V().renderHQ(viewCtx(), data));
        return;
      }
      if (state.section === "automations") {
        const data = await api("/api/studio/automations");
        canvas.replaceChildren(V().renderAutomations(viewCtx(), data));
        return;
      }
      if (state.section === "intake") {
        const data = await api("/api/studio/intake");
        canvas.replaceChildren(V().renderIntake(viewCtx(), data));
        return;
      }
      if (state.section === "trash") {
        const res = await api("/api/studio/tasks?trash=1");
        state.tasks = res.tasks || [];
        canvas.replaceChildren(V().renderTrash(viewCtx()));
        return;
      }
      if (state.level === "project") {
        canvas.replaceChildren(V().renderProjectLevel(viewCtx()));
        return;
      }
      if (state.view === "files") {
        const qs = new URLSearchParams();
        if (state.scope.type === "brand") qs.set("brand_id", state.scope.id);
        if (state.scope.type === "project") qs.set("project_id", state.scope.id);
        const data = await api(`/api/studio/files?${qs}`);
        canvas.replaceChildren(V().renderFiles(viewCtx(), data));
        return;
      }
      if (state.view === "workload") {
        const data = await api("/api/studio/workload");
        canvas.replaceChildren(V().renderWorkload(viewCtx(), data));
        return;
      }
      if (state.view === "calendar") {
        const qs = new URLSearchParams({ mode: state.calendarMode });
        if (state.scope.type === "brand") qs.set("brand_id", state.scope.id);
        if (state.scope.type === "project") qs.set("project_id", state.scope.id);
        const data = await api(`/api/studio/calendar?${qs}`);
        canvas.replaceChildren(V().renderCalendar(viewCtx(), data));
        return;
      }
      if (state.view === "analytics") {
        const data = await api("/api/studio/analytics");
        canvas.replaceChildren(V().renderAnalytics(viewCtx(), data));
        return;
      }

      // List or Board
      const res = await api(`/api/studio/tasks?${buildTaskQuery()}`);
      state.tasks = res.tasks || [];
      renderCurrentTaskView();
    } catch (err) {
      canvas.innerHTML = `<div class="st-ana-panel" style="color:#fca5a5">${esc(err.message)}</div>`;
    }
  }

  function renderCurrentTaskView() {
    const canvas = $("#st-canvas");
    if (state.view === "board") {
      canvas.replaceChildren(V().renderBoard(viewCtx()));
    } else {
      canvas.replaceChildren(V().renderList(viewCtx()));
    }
  }

  function viewCtx() {
    return {
      boot: state.boot,
      tasks: state.tasks,
      display: state.display,
      sort: state.sort,
      selectedIds: state.selectedIds,
      collapsedGroups: state.collapsedGroups,
      expandedParents: state.expandedParents,
      rerender: renderCurrentTaskView,
      rerenderBulk: renderBulkBar,
      onOpenTask: id => window.GDStudioPlayer.openPlayer(id, appBridge),
      onNewBrand: () => openNewBrandModal(),
      onOpenTeamSettings: () => openSettingsModal("team"),
      onQuickAdd: status => openNewTaskModal({ status }),
      onSortColumn: colKey => {
        state.sort = state.sort === colKey ? "custom" : colKey;
        const sel = $("#st-sort-select");
        if (sel) sel.value = state.sort;
        loadActiveView();
      },
      onEditDeadline: (anchor, task) => openCellDeadlinePopover(anchor, task),
      onEditAssignees: (anchor, task) => openCellAssigneesPopover(anchor, task),
      onEditPriority: (anchor, task) => openCellPriorityPopover(anchor, task),
      onEditPricing: (anchor, task) => openCellPricingPopover(anchor, task),
      onEditPosting: (anchor, task) => openCellPostingPopover(anchor, task),
      onToggleSelect: (id, checked, silent) => {
        if (checked) state.selectedIds.add(id); else state.selectedIds.delete(id);
        if (!silent) renderBulkBar();
      },
      onUpdateTask: async (id, patch) => {
        try {
          await api(`/api/studio/tasks/${id}`, "PATCH", patch);
          await refreshBootstrapAndTasks();
        } catch (err) { toast(err.message); }
      },
      onSelectBrand: bid => selectScope("brand", bid),
      onSelectProject: pid => {
        state.level = "task";
        selectScope("project", pid);
      },
      onUpdateProject: async (pid, patch) => {
        try {
          await api(`/api/studio/projects/${pid}`, "PATCH", patch);
          await loadBootstrap();
          loadActiveView();
          toast("Project updated.");
        } catch (err) { toast(err.message); }
      },
      onUploadAsset: () => openUploadAssetModal(),
      onScheduleBlock: async payload => {
        try {
          await api("/api/studio/workload/blocks", "POST", payload);
          toast("Scheduled on editor workload.");
          loadActiveView();
        } catch (err) { toast(err.message); }
      },
      onDeleteBlock: async bid => {
        await api(`/api/studio/workload/blocks/${bid}`, "DELETE");
        loadActiveView();
      },
      onCalendarMode: mode => {
        state.calendarMode = mode;
        loadActiveView();
      },
      onCreateHQBoard: () => openNewHQBoardModal(),
      onToggleAutomation: async (key, enabled) => {
        await api("/api/studio/automations", "PATCH", { key, enabled });
        toast(`${enabled ? "Enabled" : "Paused"} automation.`);
        loadActiveView();
      },
      onDecideIntake: async (id, decision) => {
        await api(`/api/studio/intake/${id}/decision`, "POST", { decision });
        toast(decision === "approve" ? "Approved → created task in To Be Edited." : "Intake request rejected.");
        await loadBootstrap();
        loadActiveView();
      },
      onRestoreTask: async id => {
        await api(`/api/studio/tasks/${id}/restore`, "POST", {});
        toast("Task restored to pipeline.");
        await loadBootstrap();
        loadActiveView();
      },
      onPurgeTask: async id => {
        if (!confirm("Permanently delete this task?")) return;
        await api(`/api/studio/tasks/${id}?permanent=1`, "DELETE");
        toast("Permanently deleted.");
        await loadBootstrap();
        loadActiveView();
      },
    };
  }

  async function refreshBootstrapAndTasks() {
    await loadBootstrap();
    syncChrome();
    await loadActiveView();
  }

  /* --------------------------------------------------------------------
     Inline List-Cell Popovers (Deadline, Assignees, Priority, Pricing, Posting)
     -------------------------------------------------------------------- */
  async function patchTaskQuiet(taskId, patch, msg) {
    try {
      await api(`/api/studio/tasks/${taskId}`, "PATCH", patch);
      closePopovers();
      if (msg) toast(msg);
      await refreshBootstrapAndTasks();
    } catch (err) { toast(err.message); }
  }

  function isoDaysFromNow(days) {
    const d = new Date();
    d.setDate(d.getDate() + days);
    return d.toISOString().slice(0, 10);
  }

  function openCellDeadlinePopover(anchor, task) {
    const val = task.deadline_at ? new Date(task.deadline_at * 1000).toISOString().slice(0, 10) : "";
    openPopover(anchor, `
      <div style="font-size:11.5px;font-weight:600;color:var(--ink-dim);margin-bottom:8px">Deadline</div>
      <div class="st-row" style="gap:6px;margin-bottom:10px">
        <button type="button" class="st-pill-btn sm js-dl-q" data-days="0">Today</button>
        <button type="button" class="st-pill-btn sm js-dl-q" data-days="1">Tomorrow</button>
        <button type="button" class="st-pill-btn sm js-dl-q" data-days="3">+3 days</button>
        <button type="button" class="st-pill-btn sm js-dl-q" data-days="7">Next week</button>
      </div>
      <div class="st-field" style="margin-bottom:10px">
        <input type="date" class="js-dl-inp" value="${esc(val)}">
      </div>
      <div class="st-row" style="justify-content:space-between">
        <button type="button" class="st-pill-btn sm danger js-dl-clear">Clear</button>
        <button type="button" class="st-pill-btn sm primary js-dl-save">Save</button>
      </div>
    `, pop => {
      const inp = pop.querySelector(".js-dl-inp");
      pop.querySelectorAll(".js-dl-q").forEach(b => b.addEventListener("click", () => {
        patchTaskQuiet(task.id, { deadline_at: isoDaysFromNow(Number(b.dataset.days)) });
      }));
      pop.querySelector(".js-dl-clear").addEventListener("click", () => patchTaskQuiet(task.id, { deadline_at: null }));
      pop.querySelector(".js-dl-save").addEventListener("click", () => patchTaskQuiet(task.id, { deadline_at: inp.value || null }));
    });
  }

  function openCellAssigneesPopover(anchor, task) {
    const current = new Set((task.assignees || []).map(a => a.user_id != null ? a.user_id : a.id));
    const members = (state.boot.members || []).filter(m => m.role !== "rep");
    openPopover(anchor, `
      <div style="font-size:11.5px;font-weight:600;color:var(--ink-dim);margin-bottom:8px">Assign Team</div>
      <div style="max-height:220px;overflow-y:auto;display:flex;flex-direction:column;gap:2px;margin-bottom:10px">
        ${members.length ? members.map(m => `<label class="st-filter-opt">
          <input type="checkbox" class="st-chk js-asg-cb" value="${m.id}" ${current.has(m.id) ? "checked" : ""}>
          <span class="st-avatar xs" style="background:${V().avatarColor(m.name)}">${esc(V().initials(m.name))}</span>
          <span style="flex:1">${esc(m.name)}</span>
          <span style="font-size:10.5px;color:var(--ink-muted)">${esc(m.role)}</span>
        </label>`).join("") : `<div style="font-size:12px;color:var(--ink-muted);padding:6px">Invite editors in Settings → Team</div>`}
      </div>
      <div class="st-row" style="justify-content:flex-end">
        <button type="button" class="st-pill-btn sm primary js-asg-save">Apply</button>
      </div>
    `, pop => {
      pop.querySelector(".js-asg-save").addEventListener("click", () => {
        const ids = [...pop.querySelectorAll(".js-asg-cb:checked")].map(x => Number(x.value));
        patchTaskQuiet(task.id, { assignee_ids: ids });
      });
    });
  }

  function openCellPriorityPopover(anchor, task) {
    const opts = [
      ["urgent", "Urgent"],
      ["high", "High"],
      ["medium", "Medium"],
      ["low", "Low"],
      ["none", "None"],
    ];
    openPopover(anchor, `
      <div style="font-size:11.5px;font-weight:600;color:var(--ink-dim);margin-bottom:6px">Priority</div>
      <div style="display:flex;flex-direction:column;gap:2px">
        ${opts.map(([val, lbl]) => `<button type="button" class="st-cell-pop-item ${(task.priority || "none") === val ? "active" : ""} js-pr-opt" data-val="${val}">
          <span class="st-prio-pill st-prio-${val}">${lbl}</span>
          ${(task.priority || "none") === val ? `<span style="font-size:11px;color:var(--accent-bright)">✓</span>` : ""}
        </button>`).join("")}
      </div>
    `, pop => {
      pop.querySelectorAll(".js-pr-opt").forEach(b => b.addEventListener("click", () => {
        patchTaskQuiet(task.id, { priority: b.dataset.val });
      }));
    });
  }

  function openCellPricingPopover(anchor, task) {
    const price = task.price_cents != null ? (Number(task.price_cents) / 100) : "";
    const pay = task.editor_pay_cents != null ? (Number(task.editor_pay_cents) / 100) : "";
    openPopover(anchor, `
      <div style="font-size:11.5px;font-weight:600;color:var(--ink-dim);margin-bottom:8px">Pricing</div>
      <div class="st-field" style="margin-bottom:8px">
        <label>Client Price ($)</label>
        <input type="number" step="1" min="0" class="js-prc-client" value="${esc(price)}" placeholder="350">
      </div>
      <div class="st-field" style="margin-bottom:10px">
        <label>Editor Pay ($)</label>
        <input type="number" step="1" min="0" class="js-prc-editor" value="${esc(pay)}" placeholder="75">
      </div>
      <div class="st-row" style="justify-content:flex-end">
        <button type="button" class="st-pill-btn sm primary js-prc-save">Save</button>
      </div>
    `, pop => {
      pop.querySelector(".js-prc-save").addEventListener("click", () => {
        const cp = pop.querySelector(".js-prc-client").value;
        const ep = pop.querySelector(".js-prc-editor").value;
        patchTaskQuiet(task.id, {
          price_cents: cp === "" ? 0 : Math.round(Number(cp) * 100),
          editor_pay_cents: ep === "" ? 0 : Math.round(Number(ep) * 100),
        });
      });
    });
  }

  function openCellPostingPopover(anchor, task) {
    const val = task.posting_at ? new Date(task.posting_at * 1000).toISOString().slice(0, 10) : "";
    const platforms = [
      ["", "Select platform"],
      ["instagram", "Instagram"],
      ["tiktok", "TikTok"],
      ["youtube", "YouTube"],
      ["linkedin", "LinkedIn"],
      ["facebook", "Facebook"],
      ["x", "X"],
    ];
    openPopover(anchor, `
      <div style="font-size:11.5px;font-weight:600;color:var(--ink-dim);margin-bottom:8px">Posting Schedule</div>
      <div class="st-field" style="margin-bottom:8px">
        <label>Platform</label>
        <select class="js-post-plat">
          ${platforms.map(([k, lbl]) => `<option value="${esc(k)}" ${(task.posted_platform || "").toLowerCase() === k ? "selected" : ""}>${esc(lbl)}</option>`).join("")}
        </select>
      </div>
      <div class="st-field" style="margin-bottom:8px">
        <label>Posting Date</label>
        <input type="date" class="js-post-date" value="${esc(val)}">
      </div>
      <div class="st-field" style="margin-bottom:10px">
        <label>Live Post URL (optional)</label>
        <input type="url" class="js-post-url" value="${esc(task.posted_url || "")}" placeholder="https://…">
      </div>
      <div class="st-row" style="justify-content:space-between">
        <button type="button" class="st-pill-btn sm danger js-post-clear">Clear</button>
        <button type="button" class="st-pill-btn sm primary js-post-save">Save</button>
      </div>
    `, pop => {
      pop.querySelector(".js-post-clear").addEventListener("click", () => {
        patchTaskQuiet(task.id, { posting_at: null, posted_platform: "", posted_url: "" });
      });
      pop.querySelector(".js-post-save").addEventListener("click", () => {
        patchTaskQuiet(task.id, {
          posted_platform: pop.querySelector(".js-post-plat").value,
          posting_at: pop.querySelector(".js-post-date").value || null,
          posted_url: pop.querySelector(".js-post-url").value.trim(),
        });
      });
    });
  }

  /* --------------------------------------------------------------------
     Popovers: New Task +, 2-Pane Filter, Display (Columns/Sort/Saved Views)
     -------------------------------------------------------------------- */
  function openNewTaskPopover(anchor) {
    const I = V().ICONS;
    openPopover(anchor, `
      <div style="font-size:11.5px;color:var(--ink-muted);margin-bottom:8px">Drop footage or pick a deliverable type</div>
      <div class="st-dropzone js-nt-drop">
        <div style="display:inline-flex;color:var(--accent-bright);margin-bottom:6px">${I.upload}</div>
        <div style="font-weight:600;font-size:12.5px">Drop files here, or click to browse</div>
        <input type="file" class="js-nt-file" hidden accept="video/*,audio/*,image/*,.pdf,.txt,.md">
      </div>
      <button type="button" class="st-create-opt js-nt-kind" data-kind="media"><span style="color:var(--ink-dim);display:inline-flex">${I.film}</span><div><strong>Media</strong><small>Videos, images & audio</small></div></button>
      <button type="button" class="st-create-opt js-nt-kind" data-kind="document"><span style="color:var(--ink-dim);display:inline-flex">${I.doc}</span><div><strong>Document</strong><small>Scripts, captions & text posts</small></div></button>
      <button type="button" class="st-create-opt js-nt-kind" data-kind="variant_parent"><span style="color:var(--ink-dim);display:inline-flex">${I.layers}</span><div><strong>Task with variants</strong><small>Several cuts, sizes or slides in one task</small></div></button>
    `, pop => {
      const finp = pop.querySelector(".js-nt-file");
      pop.querySelector(".js-nt-drop").addEventListener("click", () => finp.click());
      finp.addEventListener("change", () => {
        const file = finp.files?.[0];
        closePopovers();
        if (file) openNewTaskModal({ task_kind: "media", file });
      });
      pop.querySelectorAll(".js-nt-kind").forEach(btn => {
        btn.addEventListener("click", () => {
          closePopovers();
          openNewTaskModal({ task_kind: btn.dataset.kind });
        });
      });
    });
  }

  function openNewTaskModal(defaults = {}) {
    const b = state.boot;
    if (!b.projects || !b.projects.length) {
      toast("Create your first Brand & Project before adding tasks.");
      openNewBrandModal();
      return;
    }
    const defaultProjId = state.scope.type === "project" ? state.scope.id
      : state.scope.type === "brand" ? (b.projects.find(p => p.brand_id === state.scope.id)?.id || b.projects[0]?.id)
      : b.projects[0]?.id;
    const brandMap = Object.fromEntries(b.brands.map(x => [x.id, x.name]));
    const kind = defaults.task_kind || "media";

    openModal("Create Deliverable Task", `
      <form id="st-nt-form" style="display:flex;flex-direction:column;gap:12px">
        <div class="st-field">
          <label>Title</label>
          <input name="title" required maxlength="180" value="${esc(defaults.file ? defaults.file.name.replace(/\.[^.]+$/, "") : "")}" placeholder="e.g. Hook 01 — Implant Myth">
        </div>
        <div class="st-grid-2">
          <div class="st-field">
            <label>Brand / Project</label>
            <select name="project_id" required>
              ${b.projects.map(p => `<option value="${p.id}" ${p.id === defaultProjId ? "selected" : ""}>${esc(brandMap[p.brand_id] || "")} · ${esc(p.name)}</option>`).join("")}
            </select>
          </div>
          <div class="st-field">
            <label>Status</label>
            <select name="status">
              ${b.statuses.map(s => `<option value="${esc(s.key)}" ${(defaults.status || "to_be_edited") === s.key ? "selected" : ""}>${esc(s.label)}</option>`).join("")}
            </select>
          </div>
        </div>
        <div class="st-grid-2">
          <div class="st-field">
            <label>Deliverable Type</label>
            <select name="task_kind">
              <option value="media" ${kind === "media" ? "selected" : ""}>Media (Video / Audio / Image)</option>
              <option value="document" ${kind === "document" ? "selected" : ""}>Document (Script / Captions)</option>
              <option value="variant_parent" ${kind === "variant_parent" ? "selected" : ""}>Task with Variants (Multi-Cut)</option>
            </select>
          </div>
          <div class="st-field">
            <label>Video Type Template</label>
            <select name="template_id">
              <option value="">None</option>
              ${b.templates.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("")}
            </select>
          </div>
        </div>
        <div class="st-grid-2">
          <div class="st-field"><label>Deadline</label><input type="date" name="deadline_at"></div>
          <div class="st-field">
            <label>Assign Editor</label>
            <select name="assignee_id">
              <option value="">Unassigned</option>
              ${b.members.filter(m => m.role !== "rep").map(m => `<option value="${m.id}">${esc(m.name)} (${esc(m.role)})</option>`).join("")}
            </select>
          </div>
        </div>
        ${kind === "variant_parent" ? `<div class="st-field"><label>Child Variant Cuts (one per line)</label><textarea name="variants" rows="3">Hook A (9:16)\nHook B (9:16)\nSquare Feed (1:1)</textarea></div>` : ""}
        <div class="st-field">
          <label>Attach Initial File (V1) ${defaults.file ? `— Selected: ${esc(defaults.file.name)}` : "(optional)"}</label>
          <input type="file" name="media_file" accept="video/*,audio/*,image/*,.pdf,.txt,.md">
        </div>
        <div class="st-field"><label>Brief / Instructions</label><textarea name="brief_md" rows="3" placeholder="Pacing, hooks, caption notes…"></textarea></div>
        <div class="st-row" style="justify-content:flex-end">
          <button type="button" class="st-pill-btn js-m-close">Cancel</button>
          <button type="submit" class="st-pill-btn primary">Create Task</button>
        </div>
      </form>
    `, wrap => {
      wrap.querySelector("#st-nt-form").addEventListener("submit", async ev => {
        ev.preventDefault();
        const fd = new FormData(ev.currentTarget);
        const projectId = Number(fd.get("project_id"));
        const file = fd.get("media_file")?.size ? fd.get("media_file") : defaults.file;
        let fileId = null;
        try {
          if (file) {
            toast(`Uploading ${file.name}…`);
            const up = await uploadFile(file, { project_id: projectId, asset_scope: "task" });
            fileId = up.file_id;
          }
          const variantsRaw = String(fd.get("variants") || "").split("\n").map(s => s.trim()).filter(Boolean);
          await api("/api/studio/tasks", "POST", {
            title: fd.get("title"),
            project_id: projectId,
            status: fd.get("status"),
            task_kind: fd.get("task_kind"),
            template_id: fd.get("template_id") ? Number(fd.get("template_id")) : null,
            deadline_at: fd.get("deadline_at") || null,
            assignee_ids: fd.get("assignee_id") ? [Number(fd.get("assignee_id"))] : [],
            brief_md: fd.get("brief_md") || "",
            file_id: fileId,
            variant_titles: variantsRaw.length ? variantsRaw : undefined,
          });
          closeModals();
          toast("Task created.");
          await refreshBootstrapAndTasks();
        } catch (err) { toast(err.message); }
      });
    }, { small: false });
  }

  function openFilterPopover(anchor) {
    const I = V().ICONS;
    let activeCat = "editor";
    const cats = [
      ["editor", `${I.users} <span>Editor</span>`],
      ["deadline", `${I.calendar} <span>Deadline</span>`],
      ["file_type", `${I.film} <span>File Type</span>`],
      ["task_kind", `${I.tag} <span>Task Type</span>`],
      ["versions", `${I.layers} <span>Versions</span>`],
    ];
    function renderBody(pop) {
      const opts = {
        editor: [
          ["", "Anyone"], ["me", "Me"], ["none", "None Assigned"],
          ...state.boot.members.filter(m => m.role !== "rep").map(m => [String(m.id), m.name]),
        ],
        deadline: [["", "Any deadline"], ["overdue", "Overdue"], ["today", "Due today"], ["week", "Due this week"], ["none", "No deadline"]],
        file_type: [["", "All media"], ["video", "Video"], ["audio", "Audio"], ["image", "Image"], ["document", "Document"]],
        task_kind: [["", "All task types"], ["media", "Media"], ["document", "Document"], ["variant_parent", "Task with variants"]],
        versions: [["", "All versions"], ["v1", "V1 only (raw/initial)"], ["v2plus", "V2+ (edited cuts)"]],
      }[activeCat] || [];

      pop.innerHTML = `
        <div class="st-filter-grid">
          <div style="border-right:1px solid var(--line);padding-right:8px">
            ${cats.map(([k, lbl]) => `<button type="button" class="st-filter-cat ${activeCat === k ? "active" : ""} js-fcat" data-cat="${k}">
              <span class="st-row" style="gap:7px">${lbl}</span>${state.filters[k] ? '<span class="st-dot" style="background:var(--accent)"></span>' : I.chevRight}
            </button>`).join("")}
          </div>
          <div style="max-height:260px;overflow-y:auto">
            ${opts.map(([val, lbl]) => `<label class="st-filter-opt">
              <input type="radio" name="fopt" value="${esc(val)}" ${state.filters[activeCat] === val ? "checked" : ""}>
              <span>${esc(lbl)}</span>
            </label>`).join("")}
          </div>
        </div>
        <div class="st-row" style="justify-content:space-between;border-top:1px solid var(--line);margin-top:10px;padding-top:10px;font-size:12px">
          <label class="st-row" style="gap:6px;cursor:pointer">
            <input type="checkbox" class="js-keep-filters" ${state.keepFilters ? "checked" : ""}>
            <span>Keep filters on every brand and project</span>
          </label>
          <button type="button" class="st-pill-btn sm js-clear-filters">Clear all</button>
        </div>`;

      pop.querySelectorAll(".js-fcat").forEach(b => b.addEventListener("click", () => { activeCat = b.dataset.cat; renderBody(pop); }));
      pop.querySelectorAll('input[name="fopt"]').forEach(r => r.addEventListener("change", () => {
        state.filters[activeCat] = r.value;
        syncChrome();
        loadActiveView();
        renderBody(pop);
      }));
      pop.querySelector(".js-keep-filters").addEventListener("change", ev => { state.keepFilters = ev.target.checked; });
      pop.querySelector(".js-clear-filters").addEventListener("click", () => {
        state.filters = { editor: "", deadline: "", file_type: "", task_kind: "", versions: "" };
        syncChrome();
        loadActiveView();
        renderBody(pop);
      });
    }
    openPopover(anchor, "", renderBody);
  }

  function openDisplayPopover(anchor) {
    const colLabels = [
      ["chat", "Chat"], ["brand", "Brand"], ["project", "Project"], ["subfolder", "Sub-folder"],
      ["deadline", "Deadline"], ["assignees", "Assignees"], ["pricing", "Pricing"],
      ["revisions", "Revisions"], ["posting", "Posting time"], ["priority", "Priority"], ["time_est", "Time est."],
    ];
    function renderBody(pop) {
      const views = state.boot.saved_views || [];
      pop.innerHTML = `
        <div style="font-size:12px;font-weight:700;margin-bottom:8px">Columns</div>
        <div class="st-row" style="gap:6px;margin-bottom:12px">
          ${colLabels.map(([k, lbl]) => `<button type="button" class="st-pill-btn sm ${state.display.columns[k] ? "active" : ""} js-dcol" data-col="${k}">${state.display.columns[k] ? "✓" : "+"} ${lbl}</button>`).join("")}
        </div>
        <div style="font-size:12px;font-weight:700;margin-bottom:6px">Cut columns (under parent tasks)</div>
        <div class="st-row" style="gap:12px;margin-bottom:12px;font-size:12px">
          ${["status", "assignees", "deadline"].map(k => `<label class="st-row" style="gap:5px"><input type="checkbox" class="js-cut-col" data-col="${k}" ${state.display.cutColumns[k] ? "checked" : ""}>${k}</label>`).join("")}
        </div>
        <label class="st-row" style="gap:6px;font-size:12px;margin-bottom:12px">
          <input type="checkbox" class="js-empty-grp" ${state.display.showEmptyGroups ? "checked" : ""}> Show empty status groups in List
        </label>
        <div style="border-top:1px solid var(--line);padding-top:10px;display:flex;flex-direction:column;gap:8px">
          <div class="st-row" style="justify-content:space-between">
            <strong style="font-size:12px">Saved views</strong>
            <button type="button" class="st-pill-btn sm primary js-save-view">+ Save current view</button>
          </div>
          ${views.map(v => `<div class="st-row" style="justify-content:space-between;font-size:12px">
            <button type="button" class="st-row js-apply-view" data-id="${v.id}" style="color:var(--ink);gap:6px">${V().ICONS.bookmark} ${esc(v.name)} <span style="color:var(--ink-muted)">(${esc(v.view_mode)})</span></button>
            <button type="button" class="st-icon-btn js-del-view" data-id="${v.id}" style="width:22px;height:22px">×</button>
          </div>`).join("") || `<span style="font-size:11.5px;color:var(--ink-muted)">No saved views yet.</span>`}
        </div>`;

      pop.querySelectorAll(".js-dcol").forEach(b => b.addEventListener("click", () => {
        state.display.columns[b.dataset.col] = !state.display.columns[b.dataset.col];
        syncChrome();
        renderCurrentTaskView();
        renderBody(pop);
      }));
      pop.querySelectorAll(".js-cut-col").forEach(cb => cb.addEventListener("change", () => {
        state.display.cutColumns[cb.dataset.col] = cb.checked;
        renderCurrentTaskView();
      }));
      pop.querySelector(".js-empty-grp").addEventListener("change", ev => {
        state.display.showEmptyGroups = ev.target.checked;
        renderCurrentTaskView();
      });
      pop.querySelector(".js-save-view").addEventListener("click", async () => {
        const name = prompt("Name this saved view:");
        if (!name?.trim()) return;
        await api("/api/studio/views", "POST", { name: name.trim(), view_mode: state.view, filters: state.filters, display: state.display });
        await loadBootstrap();
        toast("Saved view created.");
        renderBody(pop);
      });
      pop.querySelectorAll(".js-apply-view").forEach(b => b.addEventListener("click", () => {
        const v = (state.boot.saved_views || []).find(x => x.id === Number(b.dataset.id));
        if (!v) return;
        state.view = v.view_mode || "list";
        state.filters = { editor: "", deadline: "", file_type: "", task_kind: "", versions: "", ...(v.filters || {}) };
        if (v.display?.columns) state.display = { ...state.display, ...v.display };
        closePopovers();
        syncChrome();
        loadActiveView();
      }));
      pop.querySelectorAll(".js-del-view").forEach(b => b.addEventListener("click", async () => {
        await api(`/api/studio/views/${b.dataset.id}`, "DELETE");
        await loadBootstrap();
        renderBody(pop);
      }));
    }
    openPopover(anchor, "", renderBody);
  }

  /* --------------------------------------------------------------------
     Modals: Add Brand/Project/Folder, Brand Brain & ACL, Share Link, Settings, Cmd+K
     -------------------------------------------------------------------- */
  function openTreeAddPopover(anchor) {
    const I = V().ICONS;
    openPopover(anchor, `
      <button type="button" class="st-create-opt js-ta-brand"><span style="color:var(--ink-dim);display:inline-flex">${I.building}</span><div><strong>New Brand (Client)</strong><small>Onboard a new client brand + Shoot 1 project</small></div></button>
      <button type="button" class="st-create-opt js-ta-proj"><span style="color:var(--ink-dim);display:inline-flex">${I.folder}</span><div><strong>New Project</strong><small>Add a shoot or campaign under a brand</small></div></button>
      <button type="button" class="st-create-opt js-ta-folder"><span style="color:var(--ink-dim);display:inline-flex">${I.folderOpen}</span><div><strong>New Folder Group</strong><small>Group internal vs client brands</small></div></button>
    `, pop => {
      pop.querySelector(".js-ta-brand").addEventListener("click", () => { closePopovers(); openNewBrandModal(); });
      pop.querySelector(".js-ta-proj").addEventListener("click", () => { closePopovers(); openNewProjectModal(); });
      pop.querySelector(".js-ta-folder").addEventListener("click", async () => {
        closePopovers();
        const name = prompt("Folder group name:");
        if (!name?.trim()) return;
        await api("/api/studio/folders", "POST", { name: name.trim() });
        await loadBootstrap();
        toast("Folder created.");
      });
    });
  }

  function openNewBrandModal() {
    const b = state.boot;
    openModal("Onboard New Brand", `
      <form id="st-nb-form" style="display:flex;flex-direction:column;gap:12px">
        <div class="st-grid-2">
          <div class="st-field"><label>Brand / Client Name</label><input name="name" required placeholder="e.g. Summit Legal Group"></div>
          <div class="st-field"><label>Folder Group</label><select name="folder_id">
            <option value="">None</option>
            ${b.folders.map(f => `<option value="${f.id}">${esc(f.name)}</option>`).join("")}
          </select></div>
        </div>
        <div class="st-grid-2">
          <div class="st-field"><label>Brand Type</label><select name="kind"><option value="client">Client Brand (External Portal)</option><option value="internal">Internal Brand</option></select></div>
          <div class="st-field"><label>First Project Name</label><input name="default_project_name" value="Shoot 1"></div>
        </div>
        <div class="st-field"><label>Brand Brain (Style Guide, Fonts, Pacing, Export Spec)</label><textarea name="brand_brain_md" rows="4" placeholder="Caption font, hook style, LUTs, disclaimers…"></textarea></div>
        <div class="st-field">
          <label>Assign Editors to Brand</label>
          <div class="st-row">${b.members.filter(m => m.role === "editor").map(m => `<label class="st-filter-opt"><input type="checkbox" name="editor_ids" value="${m.id}">${esc(m.name)}</label>`).join("") || '<span style="color:var(--ink-muted);font-size:12px">Invite editors in Settings → Team</span>'}</div>
        </div>
        <div class="st-row" style="justify-content:flex-end"><button type="button" class="st-pill-btn js-m-close">Cancel</button><button type="submit" class="st-pill-btn primary">Create Brand</button></div>
      </form>
    `, wrap => {
      wrap.querySelector("#st-nb-form").addEventListener("submit", async ev => {
        ev.preventDefault();
        const fd = new FormData(ev.currentTarget);
        const editorIds = [...ev.currentTarget.querySelectorAll('input[name="editor_ids"]:checked')].map(x => Number(x.value));
        const res = await api("/api/studio/brands", "POST", {
          name: fd.get("name"),
          folder_id: fd.get("folder_id") ? Number(fd.get("folder_id")) : null,
          kind: fd.get("kind"),
          default_project_name: fd.get("default_project_name"),
          brand_brain_md: fd.get("brand_brain_md"),
          editor_ids: editorIds,
        });
        closeModals();
        await loadBootstrap();
        selectScope("brand", res.brand.id);
        toast(`Onboarded ${res.brand.name}.`);
      });
    }, { small: false });
  }

  function openNewProjectModal() {
    const b = state.boot;
    const defBrand = state.scope.type === "brand" ? state.scope.id : b.brands[0]?.id;
    openModal("New Project", `
      <form id="st-np-form" style="display:flex;flex-direction:column;gap:12px">
        <div class="st-field"><label>Brand</label><select name="brand_id" required>${b.brands.map(br => `<option value="${br.id}" ${br.id === defBrand ? "selected" : ""}>${esc(br.name)}</option>`).join("")}</select></div>
        <div class="st-field"><label>Project Name</label><input name="name" required placeholder="e.g. Shoot 2 — Q1 Paid Ads"></div>
        <div class="st-grid-2">
          <div class="st-field"><label>Pipeline Stage</label><select name="stage">${b.project_stages.map(s => `<option value="${s.key}">${esc(s.label)}</option>`).join("")}</select></div>
          <div class="st-field"><label>Target Due Date</label><input type="date" name="due_date"></div>
        </div>
        <div class="st-row" style="justify-content:flex-end"><button type="button" class="st-pill-btn js-m-close">Cancel</button><button type="submit" class="st-pill-btn primary">Create Project</button></div>
      </form>
    `, wrap => {
      wrap.querySelector("#st-np-form").addEventListener("submit", async ev => {
        ev.preventDefault();
        const fd = new FormData(ev.currentTarget);
        const res = await api("/api/studio/projects", "POST", {
          brand_id: Number(fd.get("brand_id")),
          name: fd.get("name"),
          stage: fd.get("stage"),
          due_date: fd.get("due_date") || "",
        });
        closeModals();
        await loadBootstrap();
        selectScope("project", res.project.id);
        toast(`Created ${res.project.name}.`);
      });
    }, { small: true });
  }

  async function openBrandModal(brandId) {
    const data = await api(`/api/studio/brands/${brandId}`);
    const br = data.brand;
    const assigned = new Set((data.members || []).map(m => m.user_id));
    const intakeUrl = `${window.location.origin}/intake/${br.intake_token}`;
    openModal(`Brand Settings · ${br.name}`, `
      <form id="st-bm-form" style="display:flex;flex-direction:column;gap:12px">
        <div class="st-grid-2">
          <div class="st-field"><label>Brand Name</label><input name="name" value="${esc(br.name)}" required></div>
          <div class="st-field"><label>Included Revision Rounds</label><input type="number" name="default_revision_limit" min="0" max="20" value="${br.default_revision_limit || 2}"></div>
        </div>
        <div class="st-field"><label>Brand Brain (Style Guide, Fonts, Pacing, Rules)</label><textarea name="brand_brain_md" rows="6">${esc(br.brand_brain_md || "")}</textarea></div>
        <div class="st-field">
          <label>Editor & Supervisor Access (Brand ACL)</label>
          <div class="st-row">${state.boot.members.filter(m => m.id > 0 && m.role !== "rep").map(m => `<label class="st-filter-opt"><input type="checkbox" class="js-bacl" value="${m.id}" ${assigned.has(m.id) ? "checked" : ""}>${esc(m.name)} <span style="font-size:11px;color:var(--ink-muted)">(${esc(m.role)})</span></label>`).join("")}</div>
        </div>
        <div class="st-field">
          <label>Zero-Login Client Request Intake Link</label>
          <div class="st-row">
            <input readonly value="${esc(intakeUrl)}" style="flex:1">
            <button type="button" class="st-pill-btn sm js-copy-intake">Copy</button>
          </div>
        </div>
        <div class="st-row" style="justify-content:flex-end"><button type="button" class="st-pill-btn js-m-close">Cancel</button><button type="submit" class="st-pill-btn primary">Save Brand</button></div>
      </form>
    `, wrap => {
      wrap.querySelector(".js-copy-intake").addEventListener("click", () => {
        navigator.clipboard?.writeText(intakeUrl);
        toast("Client intake link copied.");
      });
      wrap.querySelector("#st-bm-form").addEventListener("submit", async ev => {
        ev.preventDefault();
        const fd = new FormData(ev.currentTarget);
        const userIds = [...wrap.querySelectorAll(".js-bacl:checked")].map(x => Number(x.value));
        await api(`/api/studio/brands/${brandId}`, "PATCH", {
          name: fd.get("name"),
          default_revision_limit: Number(fd.get("default_revision_limit") || 2),
          brand_brain_md: fd.get("brand_brain_md") || "",
        });
        await api(`/api/studio/acl/brand/${brandId}`, "PUT", { user_ids: userIds });
        closeModals();
        await loadBootstrap();
        toast("Brand settings & editor ACL updated.");
      });
    });
  }

  async function openShareModal(scope, scopeId, label, onDone) {
    const res = await api(`/api/studio/share-links?scope=${scope}&scope_id=${scopeId}`);
    const links = res.share_links || [];
    openModal(`Share Zero-Login Client Portal · ${label}`, `
      <p style="margin:0;color:var(--ink-dim);font-size:12.5px">Clients open this link with <strong>no account or password</strong>. Internal team notes and editor pricing are never exposed.</p>
      <form id="st-sh-form" style="display:flex;flex-direction:column;gap:10px;background:var(--bg-tree);padding:12px;border-radius:10px;border:1px solid var(--line)">
        <div class="st-row" style="gap:16px;font-size:12.5px">
          <label class="st-row" style="gap:6px"><input type="checkbox" name="allow_comments" checked> Allow comments</label>
          <label class="st-row" style="gap:6px"><input type="checkbox" name="allow_approval" checked> Allow Approve / Revisions</label>
          <label class="st-row" style="gap:6px"><input type="checkbox" name="lock_download_until_approved" checked> Lock download until approved</label>
          <label class="st-row" style="gap:6px"><input type="checkbox" name="show_previous_versions"> Show previous versions</label>
        </div>
        <button type="submit" class="st-pill-btn primary" style="align-self:flex-start">+ Generate Client Review Link</button>
      </form>
      <div id="st-sh-list" style="display:flex;flex-direction:column;gap:8px">
        ${links.map(l => `<div class="st-auto-row" style="padding:10px 12px">
          <div style="min-width:0;flex:1">
            <a href="${esc(l.url)}" target="_blank" rel="noopener" style="font-weight:600;color:var(--accent-bright);word-break:break-all">${esc(l.url)}</a>
            <div style="font-size:11px;color:var(--ink-muted)">${l.lock_download_until_approved ? "Download locked until approved" : "Downloads open"}</div>
          </div>
          <div class="st-row">
            <button type="button" class="st-pill-btn sm js-copy-sh" data-url="${esc(l.url)}">Copy</button>
            <button type="button" class="st-pill-btn sm danger js-rev-sh" data-tok="${esc(l.token)}">Revoke</button>
          </div>
        </div>`).join("") || `<p style="color:var(--ink-muted);margin:0">No active share links for this ${esc(scope)} yet.</p>`}
      </div>
    `, wrap => {
      wrap.querySelectorAll(".js-copy-sh").forEach(b => b.addEventListener("click", () => {
        navigator.clipboard?.writeText(b.dataset.url);
        toast("Client review link copied!");
      }));
      wrap.querySelectorAll(".js-rev-sh").forEach(b => b.addEventListener("click", async () => {
        await api(`/api/studio/share-links/${b.dataset.tok}`, "DELETE");
        toast("Link revoked.");
        openShareModal(scope, scopeId, label, onDone);
        if (onDone) onDone();
      }));
      wrap.querySelector("#st-sh-form").addEventListener("submit", async ev => {
        ev.preventDefault();
        const f = ev.currentTarget;
        const created = await api("/api/studio/share-links", "POST", {
          scope,
          scope_id: scopeId,
          label,
          allow_comments: f.allow_comments.checked,
          allow_approval: f.allow_approval.checked,
          lock_download_until_approved: f.lock_download_until_approved.checked,
          show_previous_versions: f.show_previous_versions.checked,
        });
        navigator.clipboard?.writeText(created.share_link.url);
        toast("Client review link created & copied!");
        openShareModal(scope, scopeId, label, onDone);
        if (onDone) onDone();
      });
    });
  }

  function openUploadAssetModal() {
    const b = state.boot;
    openModal("Upload Brand or Workspace Asset", `
      <form id="st-ua-form" style="display:flex;flex-direction:column;gap:12px">
        <div class="st-field"><label>Scope</label><select name="asset_scope"><option value="brand_asset">Brand Asset (Brand Brain)</option><option value="workspace_asset">Workspace Asset (Shared Agency)</option></select></div>
        <div class="st-field"><label>Brand</label><select name="brand_id">${b.brands.map(br => `<option value="${br.id}">${esc(br.name)}</option>`).join("")}</select></div>
        <div class="st-field"><label>File</label><input type="file" name="file" required></div>
        <div class="st-row" style="justify-content:flex-end"><button type="button" class="st-pill-btn js-m-close">Cancel</button><button type="submit" class="st-pill-btn primary">Upload</button></div>
      </form>
    `, wrap => {
      wrap.querySelector("#st-ua-form").addEventListener("submit", async ev => {
        ev.preventDefault();
        const fd = new FormData(ev.currentTarget);
        const file = fd.get("file");
        if (!file) return;
        await uploadFile(file, { asset_scope: fd.get("asset_scope"), brand_id: fd.get("asset_scope") === "brand_asset" ? Number(fd.get("brand_id")) : null });
        closeModals();
        toast("Asset uploaded.");
        await loadBootstrap();
        loadActiveView();
      });
    }, { small: true });
  }

  function openNewHQBoardModal() {
    openModal("New Internal HQ Board", `
      <form id="st-hq-form" style="display:flex;flex-direction:column;gap:12px">
        <div class="st-field"><label>Board Name</label><input name="name" required placeholder="e.g. Editor Onboarding SOPs"></div>
        <div class="st-field"><label>Description</label><input name="description" placeholder="Short summary…"></div>
        <div class="st-field"><label>Visible to Roles</label><select name="restricted_roles"><option value="admin,supervisor,editor">All Internal Team (Admin, Supervisor, Editor)</option><option value="admin,supervisor">Leadership Only (Admin, Supervisor)</option></select></div>
        <div class="st-field"><label>SOP / Guidelines Content</label><textarea name="content_md" rows="6"></textarea></div>
        <div class="st-row" style="justify-content:flex-end"><button type="button" class="st-pill-btn js-m-close">Cancel</button><button type="submit" class="st-pill-btn primary">Create Board</button></div>
      </form>
    `, wrap => {
      wrap.querySelector("#st-hq-form").addEventListener("submit", async ev => {
        ev.preventDefault();
        const fd = new FormData(ev.currentTarget);
        await api("/api/studio/hq/boards", "POST", Object.fromEntries(fd.entries()));
        closeModals();
        toast("HQ board created.");
        loadActiveView();
      });
    }, { small: true });
  }

  async function openSettingsModal(initialTab = "team") {
    let tab = initialTab;
    const teamData = await api("/api/studio/team");
    const tplData = await api("/api/studio/templates");

    function renderSettings(wrap) {
      const b = state.boot;
      const pane = wrap.querySelector(".st-settings-pane");
      wrap.querySelectorAll(".st-settings-nav button").forEach(btn => btn.classList.toggle("active", btn.dataset.tab === tab));

      if (tab === "profile") {
        pane.innerHTML = `<h3 style="margin:0 0 12px">Profile</h3>
          <div class="st-grid-2">
            <div class="st-field"><label>Name</label><input readonly value="${esc(b.user.name)}"></div>
            <div class="st-field"><label>Role</label><div style="padding-top:6px"><span class="st-role-badge st-role-${esc(b.user.role)}">${esc(b.user.role)}</span></div></div>
          </div>`;
      } else if (tab === "team") {
        pane.innerHTML = `
          <div class="st-row" style="justify-content:space-between;margin-bottom:14px">
            <div><h3 style="margin:0 0 3px">Team & Permissions</h3><small style="color:var(--ink-muted)">Onboard editors & supervisors with scoped brand access.</small></div>
            ${b.user.can_manage ? `<button type="button" class="st-pill-btn primary sm js-new-invite">+ Invite Editor / Member</button>` : ""}
          </div>
          <table class="st-list-table" style="margin-bottom:16px">
            <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Sub-Role</th><th>Brands</th><th>Capacity</th></tr></thead>
            <tbody>
              ${(teamData.members || []).map(m => `<tr class="st-list-row">
                <td><strong>${esc(m.name || m.username)}</strong><div style="font-size:11px;color:var(--ink-muted)">@${esc(m.username)}</div></td>
                <td style="font-size:12px;color:var(--ink-dim)">${esc(m.email || "—")}</td>
                <td><span class="st-role-badge st-role-${esc(m.role)}">${esc(m.role)}</span></td>
                <td style="font-size:12px;color:var(--ink-dim)">${esc(m.sub_role || "—")}</td>
                <td style="font-size:12px">${m.role === "admin" ? "All" : `${(m.brand_ids || []).length} brand(s)`}</td>
                <td style="font-size:12px">${m.weekly_capacity_hours || 40}h/wk</td>
              </tr>`).join("")}
            </tbody>
          </table>
          ${(teamData.invites || []).length ? `<h4 style="margin:0 0 8px">Active Onboarding Invite Links</h4>
            ${teamData.invites.map(inv => `<div class="st-auto-row" style="padding:10px 12px;margin-bottom:8px">
              <div style="min-width:0;flex:1">
                <div class="st-row"><span class="st-role-badge st-role-${esc(inv.role)}">${esc(inv.role)}</span><strong>${esc(inv.name || inv.email || "Reusable invite link")}</strong></div>
                <div style="font-size:11.5px;color:var(--accent);word-break:break-all;margin-top:3px">${esc(inv.invite_url)}</div>
              </div>
              <div class="st-row">
                <button type="button" class="st-pill-btn sm js-copy-inv" data-url="${esc(inv.invite_url)}">Copy</button>
                <button type="button" class="st-pill-btn sm danger js-del-inv" data-tok="${esc(inv.token)}">Delete</button>
              </div>
            </div>`).join("")}` : ""}`;

        pane.querySelector(".js-new-invite")?.addEventListener("click", () => openInviteCreateModal(() => openSettingsModal("team")));
        pane.querySelectorAll(".js-copy-inv").forEach(btn => btn.addEventListener("click", () => {
          navigator.clipboard?.writeText(btn.dataset.url);
          toast("Invite link copied!");
        }));
        pane.querySelectorAll(".js-del-inv").forEach(btn => btn.addEventListener("click", async () => {
          await api(`/api/studio/invites/${btn.dataset.tok}`, "DELETE");
          openSettingsModal("team");
        }));
      } else if (tab === "clients") {
        pane.innerHTML = `<h3 style="margin:0 0 4px">Clients & Portal</h3>
          <p style="margin:0 0 14px;color:var(--ink-muted);font-size:12.5px">Share zero-login review & intake portals per client brand.</p>
          ${b.brands.filter(br => br.kind === "client").map(br => {
            const intakeUrl = `${window.location.origin}/intake/${br.intake_token}`;
            return `<div class="st-auto-row" style="margin-bottom:8px">
              <div>
                <strong>${esc(br.name)}</strong>
                <div style="font-size:11.5px;color:var(--ink-muted)">Intake link: ${esc(intakeUrl)}</div>
              </div>
              <div class="st-row">
                <button type="button" class="st-pill-btn sm js-copy-ci" data-url="${esc(intakeUrl)}">Copy Intake</button>
                <button type="button" class="st-pill-btn sm primary js-share-br" data-bid="${br.id}" data-name="${esc(br.name)}">${V().ICONS.link} Review Portal</button>
              </div>
            </div>`;
          }).join("")}`;
        pane.querySelectorAll(".js-copy-ci").forEach(btn => btn.addEventListener("click", () => { navigator.clipboard?.writeText(btn.dataset.url); toast("Intake link copied!"); }));
        pane.querySelectorAll(".js-share-br").forEach(btn => btn.addEventListener("click", () => openShareModal("brand", Number(btn.dataset.bid), btn.dataset.name)));
      } else if (tab === "workflow") {
        pane.innerHTML = `
          <div class="st-row" style="justify-content:space-between;margin-bottom:14px">
            <div><h3 style="margin:0 0 3px">Workflow · Video Type Templates</h3><small style="color:var(--ink-muted)">Preset deliverable titles, client pricing, and editor payouts.</small></div>
            ${b.user.can_manage ? `<button type="button" class="st-pill-btn primary sm js-new-tpl">+ Create Template</button>` : ""}
          </div>
          ${(tplData.templates || []).map(t => `<div class="st-auto-row" style="margin-bottom:8px">
            <div>
              <div class="st-row"><span class="st-dot" style="background:${esc(t.badge_color)}"></span><strong>${esc(t.name)}</strong></div>
              <div style="font-size:12px;color:var(--ink-dim);margin-top:2px">${esc(t.description)}</div>
              <small style="color:var(--ink-muted)">Price: ${V().fmtMoney(t.default_price_cents)} · Editor pay: ${V().fmtMoney(t.default_editor_pay_cents)}</small>
            </div>
            ${b.user.can_manage ? `<button type="button" class="st-pill-btn sm danger js-del-tpl" data-id="${t.id}">Delete</button>` : ""}
          </div>`).join("")}`;
        pane.querySelector(".js-new-tpl")?.addEventListener("click", () => openNewTemplateModal(() => openSettingsModal("workflow")));
        pane.querySelectorAll(".js-del-tpl").forEach(btn => btn.addEventListener("click", async () => {
          await api(`/api/studio/templates/${btn.dataset.id}`, "DELETE");
          await loadBootstrap();
          openSettingsModal("workflow");
        }));
      }
    }

    const I = V().ICONS;
    openModal("Studio Settings", `
      <div class="st-settings-grid">
        <nav class="st-settings-nav">
          <button type="button" data-tab="profile">${I.user} Profile</button>
          <button type="button" data-tab="team">${I.users} Team & permissions</button>
          <button type="button" data-tab="clients">${I.building} Clients & portal</button>
          <button type="button" data-tab="workflow">${I.workflow} Workflow</button>
        </nav>
        <div class="st-settings-pane"></div>
      </div>
    `, wrap => {
      wrap.querySelector(".st-modal-body").style.padding = "0";
      wrap.querySelectorAll(".st-settings-nav button").forEach(btn => btn.addEventListener("click", () => {
        tab = btn.dataset.tab;
        renderSettings(wrap);
      }));
      renderSettings(wrap);
    });
  }

  function openInviteCreateModal(onDone) {
    const b = state.boot;
    openModal("Invite Editor or Supervisor", `
      <form id="st-inv-form" style="display:flex;flex-direction:column;gap:12px">
        <div class="st-grid-2">
          <div class="st-field"><label>Role</label><select name="role"><option value="editor">Editor (Scoped to assigned brands/tasks)</option><option value="supervisor">Supervisor (Full studio management)</option></select></div>
          <div class="st-field"><label>Sub-Role Tag</label><input name="sub_role" placeholder="e.g. Short-Form Editor, Colorist"></div>
        </div>
        <div class="st-grid-2">
          <div class="st-field"><label>Name (optional)</label><input name="name" placeholder="Alex Rivera"></div>
          <div class="st-field"><label>Email (optional)</label><input type="email" name="email" placeholder="editor@studio.com"></div>
        </div>
        <div class="st-field">
          <label>Grant Access to Brands</label>
          <div class="st-row">${b.brands.map(br => `<label class="st-filter-opt"><input type="checkbox" name="brand_ids" value="${br.id}">${esc(br.name)}</label>`).join("")}</div>
        </div>
        <label class="st-row" style="gap:6px;font-size:12.5px"><input type="checkbox" name="reusable"> Make this a reusable onboarding link</label>
        <div class="st-row" style="justify-content:flex-end"><button type="button" class="st-pill-btn js-m-close">Cancel</button><button type="submit" class="st-pill-btn primary">Generate Invite Link</button></div>
      </form>
    `, wrap => {
      wrap.querySelector("#st-inv-form").addEventListener("submit", async ev => {
        ev.preventDefault();
        const fd = new FormData(ev.currentTarget);
        const brandIds = [...ev.currentTarget.querySelectorAll('input[name="brand_ids"]:checked')].map(x => Number(x.value));
        const res = await api("/api/studio/invites", "POST", {
          role: fd.get("role"),
          sub_role: fd.get("sub_role"),
          name: fd.get("name"),
          email: fd.get("email"),
          brand_ids: brandIds,
          reusable: ev.currentTarget.reusable.checked,
        });
        navigator.clipboard?.writeText(res.invite.invite_url);
        toast("Invite link generated & copied!");
        closeModals();
        if (onDone) onDone();
      });
    }, { small: false });
  }

  function openNewTemplateModal(onDone) {
    openModal("New Video Type Template", `
      <form id="st-tpl-form" style="display:flex;flex-direction:column;gap:12px">
        <div class="st-field"><label>Template Name</label><input name="name" required placeholder="e.g. 9:16 Organic Reel"></div>
        <div class="st-field"><label>Description</label><input name="description" placeholder="30–60s vertical cut with dynamic captions"></div>
        <div class="st-grid-2">
          <div class="st-field"><label>Default Client Price ($)</label><input type="number" name="price" value="350"></div>
          <div class="st-field"><label>Default Editor Pay ($)</label><input type="number" name="pay" value="75"></div>
        </div>
        <div class="st-row" style="justify-content:flex-end"><button type="button" class="st-pill-btn js-m-close">Cancel</button><button type="submit" class="st-pill-btn primary">Save Template</button></div>
      </form>
    `, wrap => {
      wrap.querySelector("#st-tpl-form").addEventListener("submit", async ev => {
        ev.preventDefault();
        const fd = new FormData(ev.currentTarget);
        await api("/api/studio/templates", "POST", {
          name: fd.get("name"),
          description: fd.get("description"),
          default_price_cents: Math.round(Number(fd.get("price") || 0) * 100),
          default_editor_pay_cents: Math.round(Number(fd.get("pay") || 0) * 100),
        });
        await loadBootstrap();
        closeModals();
        if (onDone) onDone();
      });
    }, { small: true });
  }

  async function openNotificationsPopover(anchor) {
    const res = await api("/api/studio/notifications");
    const list = res.notifications || [];
    openPopover(anchor, `
      <div class="st-row" style="justify-content:space-between;margin-bottom:8px">
        <strong>Notifications</strong>
        <button type="button" class="st-pill-btn sm js-mark-read">Mark all read</button>
      </div>
      <div style="max-height:320px;overflow-y:auto;display:flex;flex-direction:column;gap:6px">
        ${list.length ? list.map(n => `<div class="st-comment-card js-n-open" data-tid="${n.task_id || ""}" style="${n.read_at ? "opacity:.6" : "border-color:var(--accent-border)"}">
          <strong style="font-size:12.5px">${esc(n.title)}</strong>
          <small style="color:var(--ink-dim)">${esc(n.body)}</small>
        </div>`).join("") : `<p style="color:var(--ink-muted);margin:12px 0;text-align:center">All caught up!</p>`}
      </div>
    `, pop => {
      pop.querySelector(".js-mark-read").addEventListener("click", async () => {
        await api("/api/studio/notifications/read", "POST", {});
        await loadBootstrap();
        closePopovers();
      });
      pop.querySelectorAll(".js-n-open").forEach(el => el.addEventListener("click", () => {
        const tid = Number(el.dataset.tid);
        closePopovers();
        if (tid) window.GDStudioPlayer.openPlayer(tid, appBridge);
      }));
    });
  }

  function openCmdPalette() {
    const b = state.boot;
    openModal("Quick Jump (⌘K)", `
      <input id="st-cmd-q" placeholder="Jump to a brand, project, or task…" style="width:100%;padding:10px 12px;border-radius:9px;border:1px solid var(--accent);background:var(--bg-input);outline:none">
      <div id="st-cmd-res" style="max-height:340px;overflow-y:auto;display:flex;flex-direction:column;gap:5px"></div>
    `, wrap => {
      const inp = wrap.querySelector("#st-cmd-q");
      const box = wrap.querySelector("#st-cmd-res");
      const renderRes = () => {
        const q = inp.value.trim().toLowerCase();
        const hits = [];
        for (const br of b.brands) if (!q || br.name.toLowerCase().includes(q)) hits.push({ kind: "Brand", label: br.name, act: () => selectScope("brand", br.id) });
        for (const p of b.projects) if (!q || p.name.toLowerCase().includes(q)) hits.push({ kind: "Project", label: p.name, act: () => selectScope("project", p.id) });
        for (const t of state.tasks) if (!q || t.title.toLowerCase().includes(q)) hits.push({ kind: "Task", label: t.title, act: () => window.GDStudioPlayer.openPlayer(t.id, appBridge) });
        box.innerHTML = hits.slice(0, 18).map((h, i) => `<button type="button" class="st-create-opt js-cmd-hit" data-i="${i}"><span class="st-count-chip">${h.kind}</span><strong>${esc(h.label)}</strong></button>`).join("") || `<p style="color:var(--ink-muted)">No matches.</p>`;
        box.querySelectorAll(".js-cmd-hit").forEach(btn => btn.addEventListener("click", () => {
          closeModals();
          hits[Number(btn.dataset.i)].act();
        }));
      };
      inp.addEventListener("input", renderRes);
      renderRes();
      inp.focus();
    }, { small: true });
  }

  /* --------------------------------------------------------------------
     Global Wiring & Boot
     -------------------------------------------------------------------- */
  const appBridge = {
    state,
    api,
    uploadFile,
    toast,
    refreshTasks: loadActiveView,
    refreshBootstrapAndTasks,
    openShareModal,
  };
  window.GDStudio = appBridge;

  async function init() {
    // Theme restore & segmented Dark/Light pill
    function applyTheme(mode) {
      const isLight = mode === "light";
      document.documentElement.dataset.studioTheme = isLight ? "light" : "";
      $("#st-theme-dark")?.classList.toggle("active", !isLight);
      $("#st-theme-light")?.classList.toggle("active", isLight);
      localStorage.setItem("gd_studio_theme", isLight ? "light" : "dark");
    }
    applyTheme(localStorage.getItem("gd_studio_theme") || "dark");
    $("#st-theme-dark")?.addEventListener("click", () => applyTheme("dark"));
    $("#st-theme-light")?.addEventListener("click", () => applyTheme("light"));

    $("#st-signout-btn").addEventListener("click", async () => {
      await api("/logout", "POST", {});
      window.location.assign("/login");
    });

    // Rail navigation
    document.querySelectorAll(".st-rail-btn[data-section]").forEach(btn => {
      btn.addEventListener("click", () => {
        state.section = btn.dataset.section;
        state.selectedIds.clear();
        syncChrome();
        loadActiveView();
      });
    });

    // Tree controls
    $("#st-all-brands").addEventListener("click", () => selectScope("all", null));
    $("#st-tree-add").addEventListener("click", ev => openTreeAddPopover(ev.currentTarget));
    $("#st-tree-search-toggle")?.addEventListener("click", () => {
      const wrap = $("#st-tree-search-wrap");
      if (!wrap) return;
      wrap.hidden = !wrap.hidden;
      if (!wrap.hidden) $("#st-tree-search")?.focus();
      else {
        state.treeSearch = "";
        const inp = $("#st-tree-search");
        if (inp) inp.value = "";
        renderTree();
      }
    });
    $("#st-tree-search").addEventListener("input", ev => { state.treeSearch = ev.target.value; renderTree(); });
    $("#st-tree-collapse").addEventListener("click", () => {
      $("#st-tree").classList.add("collapsed");
      $("#st-tree-expand").hidden = false;
    });
    $("#st-tree-expand").addEventListener("click", () => {
      $("#st-tree").classList.remove("collapsed");
      $("#st-tree-expand").hidden = true;
    });
    document.querySelectorAll(".st-level-toggle button").forEach(btn => {
      btn.addEventListener("click", () => {
        state.section = "workspace";
        state.level = btn.dataset.level;
        syncChrome();
        loadActiveView();
      });
    });
    $("#st-sort-select").addEventListener("change", ev => {
      state.sort = ev.target.value;
      loadActiveView();
    });

    // View tabs & quick save view
    document.querySelectorAll(".st-view-tab").forEach(btn => {
      btn.addEventListener("click", () => {
        state.section = "workspace";
        state.level = "task";
        state.view = btn.dataset.view;
        syncChrome();
        loadActiveView();
      });
    });
    $("#st-save-view-quick")?.addEventListener("click", async () => {
      const name = prompt("Name this custom view:");
      if (!name?.trim()) return;
      await api("/api/studio/views", "POST", {
        name: name.trim(),
        view_mode: state.view,
        filters: state.filters,
        display: state.display,
      });
      await loadBootstrap();
      toast(`Saved view "${name.trim()}".`);
    });

    // Toolbar
    $("#st-new-task-btn").addEventListener("click", ev => openNewTaskPopover(ev.currentTarget));
    let searchTimer = null;
    $("#st-task-search").addEventListener("input", ev => {
      state.search = ev.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(loadActiveView, 180);
    });
    $("#st-filter-btn").addEventListener("click", ev => openFilterPopover(ev.currentTarget));
    $("#st-display-btn").addEventListener("click", ev => openDisplayPopover(ev.currentTarget));
    $("#st-settings-btn").addEventListener("click", () => openSettingsModal("team"));
    $("#st-notif-btn").addEventListener("click", ev => openNotificationsPopover(ev.currentTarget));
    $("#st-cmd-open").addEventListener("click", openCmdPalette);

    // Bulk actions
    $("#st-bulk-clear").addEventListener("click", () => { state.selectedIds.clear(); renderBulkBar(); renderCurrentTaskView(); });
    $("#st-bulk-status-apply").addEventListener("click", async () => {
      await api("/api/studio/tasks/bulk", "POST", { ids: [...state.selectedIds], action: "status", status: $("#st-bulk-status").value });
      state.selectedIds.clear();
      toast("Moved selected tasks.");
      await refreshBootstrapAndTasks();
    });
    $("#st-bulk-assign-apply").addEventListener("click", async () => {
      await api("/api/studio/tasks/bulk", "POST", { ids: [...state.selectedIds], action: "assign", assignee_id: Number($("#st-bulk-assignee").value) });
      state.selectedIds.clear();
      toast("Assigned selected tasks.");
      await refreshBootstrapAndTasks();
    });
    $("#st-bulk-delete").addEventListener("click", async () => {
      await api("/api/studio/tasks/bulk", "POST", { ids: [...state.selectedIds], action: "delete" });
      state.selectedIds.clear();
      toast("Moved selected tasks to Trash.");
      await refreshBootstrapAndTasks();
    });

    document.addEventListener("keydown", ev => {
      if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        openCmdPalette();
      }
    });

    await loadBootstrap();

    // Handle hash deep-link from CRM ("#brand/123") or query deep-link ("?task=45")
    const brandHash = window.location.hash.match(/^#brand\/(\d+)$/);
    if (brandHash) {
      state.scope = { type: "brand", id: Number(brandHash[1]) };
      renderTree();
    }
    syncChrome();
    await loadActiveView();

    const params = new URLSearchParams(window.location.search);
    if (params.get("task") && /^\d+$/.test(params.get("task"))) {
      window.GDStudioPlayer.openPlayer(Number(params.get("task")), appBridge);
    }
  }

  init().catch(err => {
    $("#st-canvas").innerHTML = `<div class="st-ana-panel" style="color:#fca5a5">Failed to initialize Studio: ${err.message}</div>`;
  });
})();

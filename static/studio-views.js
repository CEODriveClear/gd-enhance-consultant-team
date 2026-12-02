/* GD Studio — 1:1 Production Pipeline Views (List, Board, Files, Workload, Calendar, Analytics, Project-Level, HQ, Automations, Intake, Trash) */
(function () {
  "use strict";

  const ICONS = {
    chevRight: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"/></svg>`,
    chevDown: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>`,
    plus: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>`,
    chat: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>`,
    clock: `<svg width="12.5" height="12.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15.5 14"/></svg>`,
    lock: `<svg width="12.5" height="12.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>`,
    film: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="M7 4v16M17 4v16M2 8h5M2 16h5M17 8h5M17 16h5"/></svg>`,
    doc: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="13" y2="17"/></svg>`,
    folder: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`,
    folderOpen: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"/></svg>`,
    link: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>`,
    users: `<svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>`,
    calendar: `<svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>`,
    layers: `<svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>`,
    tag: `<svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><line x1="7" y1="7" x2="7.01" y2="7"/></svg>`,
    upload: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>`,
    download: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>`,
    alert: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`,
    heart: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>`,
    refresh: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>`,
    arrowUp: `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>`,
    external: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>`,
    building: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v18Z"/><path d="M10 6h4M10 10h4M10 14h4"/></svg>`,
    user: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>`,
    workflow: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="6" height="6" rx="1"/><rect x="15" y="15" width="6" height="6" rx="1"/><path d="M9 6h4a2 2 0 0 1 2 2v7"/></svg>`,
    bookmark: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg>`,
    more: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/></svg>`,
  };

  const AVATAR_PALETTE = [
    "#ca8a04", "#db2777", "#7c3aed", "#2563eb", "#059669", "#ea580c", "#0891b2", "#9333ea",
  ];

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function avatarColor(seed) {
    const s = String(seed || "A");
    let h = 0;
    for (let i = 0; i < s.length; i++) h = ((h << 5) - h + s.charCodeAt(i)) | 0;
    return AVATAR_PALETTE[Math.abs(h) % AVATAR_PALETTE.length];
  }

  function fmtBytes(bytes) {
    const b = Number(bytes || 0);
    if (!b) return "";
    if (b >= 1024 ** 3) return (b / (1024 ** 3)).toFixed(1) + " GB";
    if (b >= 1024 ** 2) return (b / (1024 ** 2)).toFixed(1) + " MB";
    if (b >= 1024) return Math.round(b / 1024) + " KB";
    return b + " B";
  }

  function fmtDur(sec) {
    const s = Math.round(Number(sec || 0));
    if (!s) return "";
    const m = Math.floor(s / 60);
    const r = s % 60;
    return m + ":" + String(r).padStart(2, "0");
  }

  function fmtDateShort(ts) {
    if (!ts) return "";
    const d = new Date(Number(ts) * 1000);
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  function fmtUpdatedRelative(ts) {
    if (!ts) return "";
    const diffSec = Math.max(0, Math.floor(Date.now() / 1000) - Number(ts));
    if (diffSec < 60) return "Updated just now";
    const mins = Math.floor(diffSec / 60);
    if (mins < 60) return `Updated ${mins}m ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `Updated ${hrs} ${hrs === 1 ? "hour" : "hours"} ago`;
    const days = Math.floor(hrs / 24);
    if (days === 1) return "Updated yesterday";
    if (days < 7) return `Updated ${days} days ago`;
    return `Updated ${fmtDateShort(ts)}`;
  }

  function fmtMoney(cents) {
    if (cents == null || cents === "") return "-";
    if (!Number(cents)) return "$0";
    return "$" + (Number(cents) / 100).toLocaleString(undefined, { maximumFractionDigits: 0 });
  }

  function initials(name) {
    const parts = String(name || "?").trim().split(/\s+/);
    return ((parts[0]?.[0] || "") + (parts[1]?.[0] || "")).toUpperCase() || "?";
  }

  function thumbUrl(task) {
    const fid = task?.media?.file_id;
    return fid ? `/api/studio/media/${fid}` : "";
  }

  /* --------------------------------------------------------------------
     1. 1:1 TIMELINER LIST VIEW
        Single Sticky Grid Header + 9 Colored Left-Bracket Groups + Aligned Grid Rows
     -------------------------------------------------------------------- */
  const COL_DEFS = [
    { key: "task", label: "Task", track: "minmax(290px, 2.35fr)", sortKey: "title" },
    { key: "chat", label: "Chat", track: "66px" },
    { key: "brand", label: "Brand", track: "160px" },
    { key: "project", label: "Project", track: "120px" },
    { key: "subfolder", label: "Sub-folder", track: "110px" },
    { key: "deadline", label: "Deadline", track: "112px", sortKey: "deadline" },
    { key: "assignees", label: "Assignees", track: "100px" },
    { key: "pricing", label: "Pricing", track: "86px" },
    { key: "revisions", label: "Revisions", track: "88px" },
    { key: "posting", label: "Posting time", track: "120px" },
    { key: "priority", label: "Priority", track: "94px", sortKey: "priority" },
    { key: "time_est", label: "Time est.", track: "84px" },
  ];

  function renderList(ctx) {
    const {
      boot, tasks, display, sort, selectedIds, collapsedGroups, expandedParents,
      onOpenTask, onUpdateTask, onToggleSelect, onQuickAdd,
      onEditDeadline, onEditAssignees, onEditPriority, onEditPricing, onEditPosting, onSortColumn,
    } = ctx;

    const noBrands = (boot.brands || []).length === 0;
    if (noBrands && !tasks.length) {
      const empty = document.createElement("div");
      empty.innerHTML = `<div style="text-align:center;padding:72px 20px;max-width:500px;margin:0 auto">
        <div style="width:48px;height:48px;border-radius:14px;background:var(--accent-soft);border:1px solid var(--accent-border);color:var(--accent-bright);display:grid;place-items:center;margin:0 auto 14px">${ICONS.film}</div>
        <h2 style="margin:0 0 8px;font-size:18px;font-weight:700">Welcome to GD Studio</h2>
        <p style="margin:0 0 22px;color:var(--ink-dim);font-size:13px">Your production pipeline is live. Onboard your first client brand (or convert a won prospect from the Sales CRM) and invite your editors to start moving cuts through review.</p>
        <div class="st-row" style="justify-content:center;gap:10px">
          <button type="button" class="st-pill-btn primary js-empty-new-brand">${ICONS.plus} Onboard First Brand</button>
          <button type="button" class="st-pill-btn js-empty-invite-ed">${ICONS.users} Invite Editor</button>
        </div>
      </div>`;
      empty.querySelector(".js-empty-new-brand")?.addEventListener("click", () => ctx.onNewBrand?.());
      empty.querySelector(".js-empty-invite-ed")?.addEventListener("click", () => ctx.onOpenTeamSettings?.());
      return empty;
    }

    const cols = display.columns;
    const showPrice = boot.user.can_see_pricing && cols.pricing;
    const statuses = boot.statuses || [];

    const groups = new Map();
    for (const s of statuses) groups.set(s.key, []);
    for (const t of tasks) {
      if (!groups.has(t.status)) groups.set(t.status, []);
      groups.get(t.status).push(t);
    }

    const activeCols = COL_DEFS.filter(c => {
      if (c.key === "task") return true;
      if (c.key === "pricing") return !!showPrice;
      return !!cols[c.key];
    });
    const gridTemplate = activeCols.map(c => c.track).join(" ");

    let html = `<div class="st-tl-list">`;

    // Single Sticky Column Header aligned pixel-for-pixel with task rows
    html += `<div class="st-tl-grid-head" style="grid-template-columns:${gridTemplate}">`;
    for (const c of activeCols) {
      const isSorted = c.sortKey && sort === c.sortKey;
      const cls = [
        "st-tl-th",
        c.key === "task" ? "is-task" : "",
        c.sortKey ? "sortable" : "",
        isSorted ? "sorted" : "",
      ].filter(Boolean).join(" ");
      html += `<div class="${cls}" ${c.sortKey ? `data-sort-col="${esc(c.sortKey)}" title="Sort by ${esc(c.label)}"` : ""}>
        ${isSorted ? ICONS.arrowUp : ""}
        <span>${esc(c.label)}</span>
      </div>`;
    }
    html += `</div>`;

    let renderedGroups = 0;
    for (const s of statuses) {
      const list = groups.get(s.key) || [];
      if (!list.length && !display.showEmptyGroups) continue;
      renderedGroups += 1;
      const collapsed = collapsedGroups[s.key] !== undefined ? !!collapsedGroups[s.key] : list.length === 0;
      const allSelected = list.length > 0 && list.every(t => selectedIds.has(t.id));

      html += `<section class="st-tl-group" data-status="${esc(s.key)}" style="--grp-color:${esc(s.color)}">
        <div class="st-tl-group-hdr" data-toggle-group="${esc(s.key)}">
          <span class="st-tl-chev">${collapsed ? ICONS.chevRight : ICONS.chevDown}</span>
          ${!collapsed && list.length ? `<input type="checkbox" class="st-chk js-group-check" data-group="${esc(s.key)}" ${allSelected ? "checked" : ""}>` : ""}
          <span class="st-dot" style="background:${esc(s.color)}"></span>
          <span class="st-tl-grp-name">${esc(s.label)}</span>
          <span class="st-tl-grp-count">${list.length}</span>
          ${s.locked ? `<span style="color:var(--ink-muted);display:inline-flex" title="Locked on publish">${ICONS.lock}</span>` : ""}
          <button type="button" class="st-tl-grp-add js-quick-add" data-status="${esc(s.key)}" title="Add task in ${esc(s.label)}">${ICONS.plus}</button>
        </div>`;

      if (!collapsed && list.length) {
        html += `<div class="st-tl-rows">`;
        for (const t of list) {
          html += renderListRow(t, activeCols, gridTemplate, selectedIds, expandedParents, false, display.cutColumns);
          if (t.variants?.length && expandedParents[t.id]) {
            for (const v of t.variants) {
              html += renderListRow(v, activeCols, gridTemplate, selectedIds, expandedParents, true, display.cutColumns);
            }
          }
        }
        html += `</div>`;
      }
      html += `</section>`;
    }

    if (!renderedGroups) {
      html += `<div style="text-align:center;padding:56px 20px;color:var(--ink-muted)">
        <p style="font-size:14.5px;color:var(--ink);font-weight:600;margin:0 0 6px">No tasks match your current filters</p>
        <p style="margin:0">Create a new task or adjust filters to see your production pipeline.</p>
      </div>`;
    }

    html += `</div>`;

    const wrap = document.createElement("div");
    wrap.innerHTML = html;

    const taskById = new Map();
    for (const t of tasks) {
      taskById.set(t.id, t);
      for (const v of (t.variants || [])) taskById.set(v.id, v);
    }

    // Sortable sticky headers
    wrap.querySelectorAll("[data-sort-col]").forEach(th => {
      th.addEventListener("click", () => onSortColumn?.(th.dataset.sortCol));
    });

    // Toggle status group collapse
    wrap.querySelectorAll("[data-toggle-group]").forEach(el => {
      el.addEventListener("click", ev => {
        if (ev.target.closest("input, button")) return;
        const k = el.dataset.toggleGroup;
        const list = groups.get(k) || [];
        const current = collapsedGroups[k] !== undefined ? !!collapsedGroups[k] : list.length === 0;
        collapsedGroups[k] = !current;
        ctx.rerender();
      });
    });

    // Drag-and-drop between status groups right in List view
    wrap.querySelectorAll(".st-tl-row").forEach(row => {
      row.addEventListener("dragstart", ev => {
        row.style.opacity = "0.5";
        ev.dataTransfer.setData("text/studio-task-id", row.dataset.taskId);
      });
      row.addEventListener("dragend", () => { row.style.opacity = ""; });
    });
    wrap.querySelectorAll(".st-tl-group").forEach(grp => {
      grp.addEventListener("dragover", ev => { ev.preventDefault(); grp.classList.add("drag-over"); });
      grp.addEventListener("dragleave", () => grp.classList.remove("drag-over"));
      grp.addEventListener("drop", ev => {
        ev.preventDefault();
        grp.classList.remove("drag-over");
        const tid = Number(ev.dataTransfer.getData("text/studio-task-id"));
        if (tid) onUpdateTask(tid, { status: grp.dataset.status });
      });
    });

    wrap.querySelectorAll(".js-group-check").forEach(cb => {
      cb.addEventListener("change", () => {
        const list = groups.get(cb.dataset.group) || [];
        for (const t of list) onToggleSelect(t.id, cb.checked, true);
        ctx.rerenderBulk();
        ctx.rerender();
      });
    });
    wrap.querySelectorAll(".js-row-check").forEach(cb => {
      cb.addEventListener("change", () => onToggleSelect(Number(cb.dataset.id), cb.checked));
    });
    wrap.querySelectorAll(".js-quick-add").forEach(btn => {
      btn.addEventListener("click", ev => {
        ev.stopPropagation();
        onQuickAdd(btn.dataset.status);
      });
    });
    wrap.querySelectorAll(".js-expand-parent").forEach(btn => {
      btn.addEventListener("click", ev => {
        ev.stopPropagation();
        const id = Number(btn.dataset.id);
        expandedParents[id] = !expandedParents[id];
        ctx.rerender();
      });
    });
    wrap.querySelectorAll(".js-open-task").forEach(el => {
      el.addEventListener("click", () => onOpenTask(Number(el.dataset.id)));
    });
    wrap.querySelectorAll(".js-inline-title").forEach(el => {
      el.addEventListener("dblclick", ev => {
        ev.stopPropagation();
        startInlineRename(el, Number(el.dataset.id), onUpdateTask);
      });
    });

    // Clean cell popovers (NO ugly native browser inputs in rows!)
    wrap.querySelectorAll(".js-cell-deadline").forEach(btn => {
      btn.addEventListener("click", ev => {
        ev.stopPropagation();
        const task = taskById.get(Number(btn.dataset.id));
        if (task) onEditDeadline?.(btn, task);
      });
    });
    wrap.querySelectorAll(".js-cell-assignees").forEach(btn => {
      btn.addEventListener("click", ev => {
        ev.stopPropagation();
        const task = taskById.get(Number(btn.dataset.id));
        if (task) onEditAssignees?.(btn, task);
      });
    });
    wrap.querySelectorAll(".js-cell-pricing").forEach(btn => {
      btn.addEventListener("click", ev => {
        ev.stopPropagation();
        const task = taskById.get(Number(btn.dataset.id));
        if (task) onEditPricing?.(btn, task);
      });
    });
    wrap.querySelectorAll(".js-cell-posting").forEach(btn => {
      btn.addEventListener("click", ev => {
        ev.stopPropagation();
        const task = taskById.get(Number(btn.dataset.id));
        if (task) onEditPosting?.(btn, task);
      });
    });
    wrap.querySelectorAll(".js-cell-priority").forEach(btn => {
      btn.addEventListener("click", ev => {
        ev.stopPropagation();
        const task = taskById.get(Number(btn.dataset.id));
        if (task) onEditPriority?.(btn, task);
      });
    });

    return wrap;
  }

  function renderListRow(t, activeCols, gridTemplate, selectedIds, expandedParents, isVariant, cutCols) {
    const tUrl = thumbUrl(t);
    const metaBits = [
      fmtUpdatedRelative(t.updated),
      fmtBytes(t.media?.size_bytes),
      `V${t.active_version_num || 1}`,
    ].filter(Boolean).join(" · ");
    const hasVariants = !isVariant && t.variants && t.variants.length > 0;

    let row = `<div class="st-tl-row ${isVariant ? "variant-row" : ""}" draggable="true" data-task-id="${t.id}" style="grid-template-columns:${gridTemplate}">`;
    for (const c of activeCols) {
      if (c.key === "task") {
        row += `<div class="st-tl-cell is-task">
          <input type="checkbox" class="st-chk js-row-check" data-id="${t.id}" ${selectedIds.has(t.id) ? "checked" : ""}>
          ${hasVariants ? `<button type="button" class="st-tree-caret js-expand-parent" data-id="${t.id}" title="Toggle child cuts">${expandedParents[t.id] ? ICONS.chevDown : ICONS.chevRight}</button>` : ""}
          <div class="st-thumb-sm js-open-task" data-id="${t.id}">
            ${tUrl ? `<img src="${esc(tUrl)}" alt="">` : (t.task_kind === "document" ? ICONS.doc : ICONS.film)}
          </div>
          <div style="min-width:0;flex:1">
            <button type="button" class="st-task-title-btn js-open-task js-inline-title" data-id="${t.id}" title="Click to review · Double-click to rename">${esc(t.title)}${hasVariants ? ` <span class="st-count-chip" style="margin-left:5px">${t.variants.length} cuts</span>` : ""}</button>
            <div class="st-task-sub">${esc(metaBits)}</div>
          </div>
        </div>`;
      } else if (c.key === "chat") {
        const cm = t.comments || { total: 0, mentions: 0 };
        const cls = cm.mentions ? "mention" : (cm.total ? "has-comments" : "");
        row += `<div class="st-tl-cell">
          <button type="button" class="st-chat-ico-btn ${cls} js-open-task" data-id="${t.id}" title="Open comments & frame review">
            ${cm.mentions ? `@ ${cm.mentions}` : `${ICONS.chat}${cm.total ? `<span style="font-size:11px;font-weight:600">${cm.total}</span>` : ""}`}
          </button>
        </div>`;
      } else if (c.key === "brand") {
        row += `<div class="st-tl-cell">
          <span class="st-brand-pill">
            <span class="st-avatar xs" style="background:${esc(t.brand_color || avatarColor(t.brand_name))}">${esc(initials(t.brand_name))}</span>
            <span>${esc(t.brand_name)}</span>
          </span>
        </div>`;
      } else if (c.key === "project") {
        row += `<div class="st-tl-cell"><span style="color:var(--ink-dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(t.project_name)}</span></div>`;
      } else if (c.key === "subfolder") {
        row += `<div class="st-tl-cell"><span class="st-cell-muted">${esc(t.subfolder_name || "-")}</span></div>`;
      } else if (c.key === "deadline") {
        if (isVariant && !cutCols.deadline) { row += `<div class="st-tl-cell"><span class="st-cell-muted">-</span></div>`; continue; }
        const label = fmtDateShort(t.deadline_at);
        row += `<div class="st-tl-cell">
          <button type="button" class="st-deadline-pill ${t.overdue ? "overdue" : ""} js-cell-deadline" data-id="${t.id}" title="Set deadline">
            ${label ? `${ICONS.clock}<span>${esc(label)}</span>` : `<span class="st-cell-muted">-</span>`}
          </button>
        </div>`;
      } else if (c.key === "assignees") {
        if (isVariant && !cutCols.assignees) { row += `<div class="st-tl-cell"><span class="st-cell-muted">-</span></div>`; continue; }
        const list = t.assignees || [];
        row += `<div class="st-tl-cell">
          <button type="button" class="st-cell-btn js-cell-assignees" data-id="${t.id}" title="Assign editors">
            ${list.length
              ? list.slice(0, 3).map(a => `<span class="st-avatar sm" style="background:${avatarColor(a.name)}" title="${esc(a.name)}">${esc(initials(a.name))}</span>`).join("")
              : `<span class="st-cell-muted">-</span>`}
          </button>
        </div>`;
      } else if (c.key === "pricing") {
        const val = fmtMoney(t.price_cents);
        row += `<div class="st-tl-cell">
          <button type="button" class="st-cell-btn js-cell-pricing" data-id="${t.id}" title="Edit client price & editor pay">
            <span class="${val === "-" || val === "$0" ? "st-cell-muted" : ""}">${esc(val)}</span>
          </button>
        </div>`;
      } else if (c.key === "revisions") {
        const over = t.revision_over_limit;
        const cnt = t.revision_count || 0;
        const lim = t.revision_limit ? `/${t.revision_limit}` : "";
        row += `<div class="st-tl-cell">
          <span style="display:inline-flex;align-items:center;gap:4px;font-size:12px;color:${over ? "#f87171" : (cnt ? "var(--ink-dim)" : "var(--ink-muted)")};font-weight:${over ? "700" : "500"}">
            ${cnt > 0 ? ICONS.refresh : ""}<span>${cnt}${lim && cnt > 0 ? lim : ""}</span>
          </span>
        </div>`;
      } else if (c.key === "posting") {
        row += `<div class="st-tl-cell">
          <button type="button" class="st-cell-btn js-cell-posting" data-id="${t.id}" title="Schedule posting time">
            ${t.posted_url || t.posting_at
              ? `<span class="st-platform-pill">${esc((t.posted_platform || "POST").slice(0, 2).toUpperCase())} ${esc(fmtDateShort(t.posting_at) || "Posted")}</span>`
              : `<span class="st-cell-muted">-</span>`}
          </button>
        </div>`;
      } else if (c.key === "priority") {
        const p = t.priority || "none";
        row += `<div class="st-tl-cell">
          <button type="button" class="st-prio-pill st-prio-${esc(p)} js-cell-priority" data-id="${t.id}" title="Set priority">
            ${p === "none" ? "-" : esc(p)}
          </button>
        </div>`;
      } else if (c.key === "time_est") {
        row += `<div class="st-tl-cell"><span class="st-cell-muted">${t.time_estimate_min ? `${Math.round(t.time_estimate_min / 60 * 10) / 10}h` : "-"}</span></div>`;
      }
    }
    row += `</div>`;
    return row;
  }

  function startInlineRename(el, taskId, onUpdateTask) {
    const current = el.textContent.replace(/\s*\d+\s*cuts\s*$/, "").trim();
    const inp = document.createElement("input");
    inp.value = current;
    inp.style.cssText = "width:100%;background:var(--bg-input);border:1px solid var(--accent-bright);border-radius:6px;padding:3px 7px;font-weight:600;font-size:13px;outline:none";
    el.replaceWith(inp);
    inp.focus();
    inp.select();
    const commit = () => {
      const next = inp.value.trim();
      if (next && next !== current) onUpdateTask(taskId, { title: next });
      else window.GDStudio?.refreshTasks();
    };
    inp.addEventListener("blur", commit);
    inp.addEventListener("keydown", ev => {
      if (ev.key === "Enter") inp.blur();
      if (ev.key === "Escape") window.GDStudio?.refreshTasks();
    });
  }

  /* --------------------------------------------------------------------
     2. BOARD (KANBAN) VIEW (9 Status Columns + Drag-and-Drop + Rich Video Cards)
     -------------------------------------------------------------------- */
  function renderBoard(ctx) {
    const { boot, tasks, selectedIds, onOpenTask, onUpdateTask, onToggleSelect, onQuickAdd } = ctx;
    const showPrice = boot.user.can_see_pricing;
    const byStatus = new Map();
    for (const s of boot.statuses) byStatus.set(s.key, []);
    for (const t of tasks) {
      if (!byStatus.has(t.status)) byStatus.set(t.status, []);
      byStatus.get(t.status).push(t);
    }

    const board = document.createElement("div");
    board.className = "st-board";

    for (const s of boot.statuses) {
      const list = byStatus.get(s.key) || [];
      const col = document.createElement("section");
      col.className = "st-col";
      col.dataset.status = s.key;
      col.innerHTML = `
        <header class="st-col-hdr">
          <div class="st-col-hdr-left">
            <button type="button" class="st-icon-btn js-col-add" data-status="${esc(s.key)}" title="Add task in ${esc(s.label)}" style="width:24px;height:24px">${ICONS.plus}</button>
            <span class="st-dot" style="background:${esc(s.color)}"></span>
            <span>${esc(s.label)}</span>
          </div>
          <div class="st-row" style="gap:6px">
            <span class="st-count-chip">${list.length}</span>
            ${s.locked ? `<span style="color:var(--ink-muted);display:inline-flex" title="Locked on publish">${ICONS.lock}</span>` : ""}
          </div>
        </header>
        <div class="st-col-cards" data-drop-status="${esc(s.key)}">
          ${list.map(t => renderBoardCard(t, selectedIds, showPrice)).join("") || `<div style="padding:20px 8px;text-align:center;color:var(--ink-muted);font-size:12px">Drop a task here</div>`}
        </div>`;

      col.addEventListener("dragover", ev => { ev.preventDefault(); col.classList.add("drag-over"); });
      col.addEventListener("dragleave", () => col.classList.remove("drag-over"));
      col.addEventListener("drop", ev => {
        ev.preventDefault();
        col.classList.remove("drag-over");
        const tid = Number(ev.dataTransfer.getData("text/studio-task-id"));
        if (tid) onUpdateTask(tid, { status: s.key });
      });

      board.appendChild(col);
    }

    board.querySelectorAll(".js-col-add").forEach(btn => {
      btn.addEventListener("click", () => onQuickAdd(btn.dataset.status));
    });
    board.querySelectorAll(".st-card").forEach(card => {
      card.addEventListener("dragstart", ev => {
        card.classList.add("dragging");
        ev.dataTransfer.setData("text/studio-task-id", card.dataset.taskId);
      });
      card.addEventListener("dragend", () => card.classList.remove("dragging"));
    });
    board.querySelectorAll(".js-card-open").forEach(el => {
      el.addEventListener("click", () => onOpenTask(Number(el.dataset.id)));
    });
    board.querySelectorAll(".js-card-title").forEach(el => {
      el.addEventListener("click", ev => {
        ev.stopPropagation();
        startInlineRename(el, Number(el.dataset.id), onUpdateTask);
      });
    });
    board.querySelectorAll(".js-card-more").forEach(btn => {
      btn.addEventListener("click", () => {
        const extra = btn.nextElementSibling;
        if (!extra) return;
        extra.hidden = !extra.hidden;
        btn.textContent = extra.hidden ? "+3 more fields" : "Hide fields";
      });
    });
    board.querySelectorAll(".js-card-check").forEach(cb => {
      cb.addEventListener("change", () => onToggleSelect(Number(cb.dataset.id), cb.checked));
    });
    return board;
  }

  function renderBoardCard(t, selectedIds, showPrice) {
    const tUrl = thumbUrl(t);
    const dur = fmtDur(t.media?.duration_sec);
    const cm = t.comments || { total: 0, mentions: 0 };
    const meta = [
      fmtUpdatedRelative(t.updated),
      fmtBytes(t.media?.size_bytes),
      dur,
      t.media?.aspect_ratio,
      `V${t.active_version_num || 1}`,
    ].filter(Boolean).join(" · ");
    const isPlanned = t.status === "planned";
    return `<article class="st-card ${isPlanned ? "planned-card" : ""}" draggable="true" data-task-id="${t.id}">
      <div class="st-card-thumb js-card-open" data-id="${t.id}">
        ${tUrl ? `<img src="${esc(tUrl)}" alt="">` : (t.task_kind === "document" ? ICONS.doc : ICONS.film)}
        ${dur ? `<span class="st-card-dur">${esc(dur)}</span>` : ""}
        ${cm.total ? `<span class="st-card-cmt-badge">${ICONS.chat} ${cm.total}</span>` : ""}
      </div>
      <div class="st-card-title-row">
        <input type="checkbox" class="st-chk js-card-check" data-id="${t.id}" ${selectedIds.has(t.id) ? "checked" : ""}>
        <span class="st-card-title js-card-title" data-id="${t.id}" title="Click to rename">${esc(t.title)}</span>
        <button type="button" class="st-icon-btn js-card-open" data-id="${t.id}" title="Open Review Player" style="width:24px;height:24px">${ICONS.external}</button>
      </div>
      <div class="st-card-meta">${esc(meta)}</div>
      <div class="st-card-brand">
        <span class="st-avatar xs" style="background:${esc(t.brand_color || avatarColor(t.brand_name))}">${esc(initials(t.brand_name))}</span>
        <span>${esc(t.project_name)}</span>
      </div>
      <div class="st-card-grid">
        <div class="st-card-field">
          <label>Chat</label>
          <button type="button" class="st-chat-ico-btn ${cm.mentions ? "mention" : ""} js-card-open" data-id="${t.id}" style="width:fit-content">${cm.mentions ? `@ ${cm.mentions}` : `${ICONS.chat} <span>${cm.total || 0}</span>`}</button>
        </div>
        <div class="st-card-field">
          <label>Deadline</label>
          <span class="st-deadline-pill ${t.overdue ? "overdue" : ""}" style="padding:2px 6px;width:fit-content">${t.deadline_at ? `${ICONS.clock} ${esc(fmtDateShort(t.deadline_at))}` : "-"}</span>
        </div>
        <div class="st-card-field">
          <label>Assignees</label>
          <div class="st-row" style="gap:4px">${
            (t.assignees || []).length
              ? t.assignees.map(a => `<span class="st-avatar sm" style="background:${avatarColor(a.name)}" title="${esc(a.name)}">${esc(initials(a.name))}</span>`).join("")
              : '<span style="color:var(--ink-muted);font-size:11.5px">Unassigned</span>'
          }</div>
        </div>
        <div class="st-card-field">
          <label>${showPrice ? "Pricing" : "Revisions"}</label>
          <span style="font-size:12px;color:var(--ink-dim)">${showPrice ? esc(fmtMoney(t.price_cents)) : `${t.revision_count || 0}`}</span>
        </div>
      </div>
      <button type="button" class="st-card-more-btn js-card-more">+3 more fields</button>
      <div class="st-card-grid" hidden>
        <div class="st-card-field"><label>Revisions</label><span>${t.revision_count || 0}${t.revision_limit ? "/" + t.revision_limit : ""}</span></div>
        <div class="st-card-field"><label>Priority</label><span class="st-prio-pill st-prio-${esc(t.priority || "none")}" style="width:fit-content">${esc(t.priority || "none")}</span></div>
        <div class="st-card-field"><label>Posting</label><span>${esc(fmtDateShort(t.posting_at) || "-")}</span></div>
        <div class="st-card-field"><label>Cuts</label><span>${t.variants?.length ? t.variants.length + " variants" : "Single"}</span></div>
      </div>
    </article>`;
  }

  /* --------------------------------------------------------------------
     3. PROJECT-LEVEL VIEW (4 KPI Cards + 6 Draggable Stage Groups)
     -------------------------------------------------------------------- */
  function renderProjectLevel(ctx) {
    const { boot, onSelectProject, onUpdateProject } = ctx;
    const brandMap = Object.fromEntries(boot.brands.map(b => [b.id, b]));
    const byStage = new Map();
    for (const st of boot.project_stages) byStage.set(st.key, []);
    let pastDue = 0;
    let atRisk = 0;
    for (const p of boot.projects) {
      if (!byStage.has(p.stage)) byStage.set(p.stage, []);
      byStage.get(p.stage).push(p);
      pastDue += p.counts?.overdue || 0;
      if (p.health === "behind" || p.health === "at_risk") atRisk += 1;
    }

    const wrap = document.createElement("div");
    wrap.innerHTML = `
      <div class="st-kpi-grid">
        <div class="st-kpi-card">
          <h4>${boot.projects.length} projects in the pipeline</h4>
          <div class="st-stage-dots">
            ${boot.project_stages.map(s => `<div class="st-row" style="gap:6px"><span class="st-dot" style="background:${esc(s.color)}"></span><strong>${(byStage.get(s.key) || []).length}</strong><span style="color:var(--ink-dim)">${esc(s.label)}</span></div>`).join("")}
          </div>
        </div>
        <div class="st-kpi-card"><h4 class="st-row" style="gap:6px">${ICONS.alert} Past-due tasks</h4><div class="st-kpi-num ${pastDue ? "danger" : ""}">${pastDue}</div></div>
        <div class="st-kpi-card"><h4 class="st-row" style="gap:6px">${ICONS.calendar} Due this week</h4><div class="st-kpi-num">${boot.counts.due_week || 0}</div></div>
        <div class="st-kpi-card"><h4 class="st-row" style="gap:6px">${ICONS.heart} Behind or at risk</h4><div class="st-kpi-num ${atRisk ? "danger" : ""}">${atRisk}</div></div>
      </div>
      ${boot.project_stages.map(s => {
        const list = byStage.get(s.key) || [];
        return `<section class="st-stage-group">
          <div class="st-row" style="margin-bottom:7px">
            <span class="st-dot" style="background:${esc(s.color)}"></span>
            <strong style="color:${esc(s.color)}">${esc(s.label)}</strong>
            <span class="st-count-chip">${list.length} projects</span>
          </div>
          <div class="st-stage-box" data-drop-stage="${esc(s.key)}" style="--stage-color:${esc(s.color)}">
            <div class="st-proj-row hdr"><span>Project</span><span>Brand</span><span>Health</span><span>Timeline</span><span>Tasks</span></div>
            ${list.length ? list.map(p => {
              const b = brandMap[p.brand_id] || { name: "Brand", avatar_color: "#8b5cf6" };
              const healthBadge = p.health === "behind" ? "st-prio-urgent" : p.health === "at_risk" ? "st-prio-high" : "st-prio-medium";
              return `<div class="st-proj-row js-proj-row" draggable="true" data-pid="${p.id}">
                <strong class="js-open-proj" data-pid="${p.id}" style="cursor:pointer">${esc(p.name)}</strong>
                <span class="st-brand-pill"><span class="st-avatar xs" style="background:${esc(b.avatar_color)}">${esc(initials(b.name))}</span><span>${esc(b.name)}</span></span>
                <select class="st-prio-pill ${healthBadge} js-proj-health" data-pid="${p.id}" style="border:none;width:fit-content">
                  ${["on_track", "at_risk", "behind", "none"].map(h => `<option value="${h}" ${p.health === h ? "selected" : ""}>${h.replace("_", " ")}</option>`).join("")}
                </select>
                <span style="color:var(--ink-dim);font-size:12px">${esc(p.start_date || "-")} → ${esc(p.due_date || "-")}</span>
                <span>${p.counts?.total || 0} tasks ${p.counts?.overdue ? `<span style="color:#f87171">(${p.counts.overdue} late)</span>` : ""}</span>
              </div>`;
            }).join("") : `<div style="padding:14px;color:var(--ink-muted);font-size:12.5px">No projects here. Drag a project here to move it.</div>`}
          </div>
        </section>`;
      }).join("")}`;

    wrap.querySelectorAll(".js-open-proj").forEach(el => {
      el.addEventListener("click", () => onSelectProject(Number(el.dataset.pid)));
    });
    wrap.querySelectorAll(".js-proj-health").forEach(sel => {
      sel.addEventListener("change", () => onUpdateProject(Number(sel.dataset.pid), { health: sel.value }));
    });
    wrap.querySelectorAll(".js-proj-row").forEach(row => {
      row.addEventListener("dragstart", ev => ev.dataTransfer.setData("text/studio-proj-id", row.dataset.pid));
    });
    wrap.querySelectorAll("[data-drop-stage]").forEach(box => {
      box.addEventListener("dragover", ev => { ev.preventDefault(); box.classList.add("drag-over"); });
      box.addEventListener("dragleave", () => box.classList.remove("drag-over"));
      box.addEventListener("drop", ev => {
        ev.preventDefault();
        box.classList.remove("drag-over");
        const pid = Number(ev.dataTransfer.getData("text/studio-proj-id"));
        if (pid) onUpdateProject(pid, { stage: box.dataset.dropStage });
      });
    });
    return wrap;
  }

  /* --------------------------------------------------------------------
     4. FILES VIEW (Workspace Assets + Brand Collage Folder Cards + File Table)
     -------------------------------------------------------------------- */
  function renderFiles(ctx, data) {
    const wrap = document.createElement("div");
    const cards = data.brand_cards || [];
    const files = data.files || [];
    wrap.innerHTML = `
      <div class="st-files-grid">
        <article class="st-folder-card js-files-scope" data-scope="workspace_asset">
          <div class="st-collage"><div class="st-collage-slot" style="grid-column:span 2">${ICONS.folder}</div></div>
          <strong>Workspace assets</strong>
          <small style="color:var(--ink-muted)">${data.workspace_assets_count || 0} shared agency files</small>
        </article>
        ${cards.map(c => `<article class="st-folder-card js-files-brand" data-bid="${c.id}">
          <div class="st-collage">
            ${[0, 1].map(i => c.thumb_file_ids[i]
              ? `<div class="st-collage-slot"><img src="/api/studio/media/${c.thumb_file_ids[i]}" alt=""></div>`
              : `<div class="st-collage-slot">${ICONS.film}</div>`
            ).join("")}
          </div>
          <div class="st-row"><span class="st-avatar xs" style="background:${esc(c.avatar_color)}">${esc(initials(c.name))}</span><strong>${esc(c.name)}</strong></div>
          <small style="color:var(--ink-muted)">${c.items} items · ${esc(fmtBytes(c.size_bytes) || "0 MB")}</small>
          <small style="color:var(--ink-dim)">${c.to_be_edited} to be edited · ${c.tasks_total} total · ${c.member_count} members</small>
        </article>`).join("")}
      </div>
      <div class="st-ana-panel">
        <div class="st-row" style="justify-content:space-between;margin-bottom:10px">
          <h3 style="margin:0;font-size:14px">Files & Brand Assets (${files.length})</h3>
          <button type="button" class="st-pill-btn sm primary js-upload-brand-asset">${ICONS.plus} Upload Asset</button>
        </div>
        ${files.length ? `<table class="st-list-table">
          <thead><tr><th>File</th><th>Scope</th><th>Brand</th><th>Type</th><th>Size</th><th>Uploaded</th><th></th></tr></thead>
          <tbody>
            ${files.map(f => `<tr class="st-list-row">
              <td><div class="st-row"><div class="st-thumb-sm"><img src="/api/studio/media/${f.id}" alt=""></div><strong>${esc(f.original_name)}</strong></div></td>
              <td><span class="st-count-chip">${esc(f.asset_scope.replace("_", " "))}</span></td>
              <td>${esc(f.brand_name || "Workspace")}</td>
              <td>${esc(f.file_kind)}</td>
              <td>${esc(fmtBytes(f.size_bytes) || "-")}</td>
              <td>${esc(fmtDateShort(f.created))}</td>
              <td><a class="st-pill-btn sm" href="/api/studio/media/${f.id}?download=1">${ICONS.download} Download</a></td>
            </tr>`).join("")}
          </tbody>
        </table>` : `<p style="color:var(--ink-muted)">No files uploaded in this scope yet.</p>`}
      </div>`;

    wrap.querySelectorAll(".js-files-brand").forEach(el => {
      el.addEventListener("click", () => ctx.onSelectBrand(Number(el.dataset.bid)));
    });
    wrap.querySelector(".js-upload-brand-asset")?.addEventListener("click", () => ctx.onUploadAsset());
    return wrap;
  }

  /* --------------------------------------------------------------------
     5. WORKLOAD VIEW (Backlog Drag-and-Drop onto Editor Day Capacity Grid)
     -------------------------------------------------------------------- */
  function renderWorkload(ctx, data) {
    const days = data.days || [];
    const members = data.members || [];
    const blocks = data.blocks || [];
    const backlog = data.backlog || [];
    const blockMap = new Map();
    const hoursPerUser = new Map();
    for (const b of blocks) {
      const k = `${b.user_id}:${b.work_date}`;
      if (!blockMap.has(k)) blockMap.set(k, []);
      blockMap.get(k).push(b);
      hoursPerUser.set(b.user_id, (hoursPerUser.get(b.user_id) || 0) + Number(b.hours || 0));
    }

    const wrap = document.createElement("div");
    wrap.className = "st-workload-wrap";
    wrap.innerHTML = `
      <aside class="st-backlog-rail">
        <div class="st-row" style="justify-content:space-between">
          <strong>Backlog <span class="st-count-chip">${backlog.length}</span></strong>
        </div>
        <small style="color:var(--ink-muted)">Drag any unscheduled task onto an editor's day to book capacity.</small>
        ${backlog.length ? backlog.map(t => `<div class="st-backlog-item" draggable="true" data-task-id="${t.id}" data-hours="${Math.max(1, Math.round((t.time_estimate_min || 90) / 60 * 2) / 2)}">
          <strong style="font-size:12.5px">${esc(t.title)}</strong>
          <div class="st-row" style="font-size:11px;color:var(--ink-muted);justify-content:space-between">
            <span>${esc(t.brand_name)}</span>
            <span>${esc(fmtDateShort(t.deadline_at) || "No due")}</span>
          </div>
        </div>`).join("") : `<p style="color:var(--ink-muted);text-align:center;padding:24px 0">Every open task is scheduled.</p>`}
      </aside>
      <div class="st-wl-grid">
        <table class="st-wl-table">
          <thead>
            <tr>
              <th style="text-align:left;padding-left:12px">Team</th>
              ${days.slice(0, 7).map(d => {
                const dt = new Date(d + "T12:00:00");
                return `<th><div>${dt.toLocaleDateString(undefined, { weekday: "short" })}</div><strong style="color:var(--ink)">${dt.getDate()}</strong></th>`;
              }).join("")}
            </tr>
          </thead>
          <tbody>
            ${members.map(m => {
              const booked = Math.round((hoursPerUser.get(m.id) || 0) * 10) / 10;
              const cap = m.weekly_capacity_hours || 40;
              const pct = Math.min(100, Math.round((booked / cap) * 100));
              return `<tr>
                <td class="st-wl-member">
                  <div class="st-row" style="gap:8px;align-items:flex-start">
                    <span class="st-avatar" style="background:${avatarColor(m.name)}">${esc(initials(m.name))}</span>
                    <div style="min-width:0;flex:1">
                      <strong style="display:block;font-size:13px">${esc(m.name)}</strong>
                      <span class="st-role-badge st-role-${esc(m.role)}">${esc(m.role)}</span>
                      <div style="font-size:11px;color:var(--ink-muted);margin-top:4px">${booked}h of ${cap}h this week</div>
                      <div class="st-cap-bar"><span class="${booked > cap ? "over" : ""}" style="width:${pct}%"></span></div>
                      <div style="font-size:10.5px;color:var(--ink-muted);margin-top:4px">${esc((m.brands || []).slice(0, 2).join(" · ") || "All brands")}</div>
                    </div>
                  </div>
                </td>
                ${days.slice(0, 7).map(d => {
                  const list = blockMap.get(`${m.id}:${d}`) || [];
                  return `<td class="st-wl-cell" data-uid="${m.id}" data-date="${d}">
                    ${list.map(b => `<div class="st-wl-block">
                      <div style="display:flex;justify-content:space-between;gap:4px">
                        <strong class="js-wl-open" data-tid="${b.task_id}" style="cursor:pointer;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(b.task_title || b.notes || "Block")}</strong>
                        <button type="button" class="js-wl-del" data-bid="${b.id}" title="Remove block">×</button>
                      </div>
                      <span style="color:var(--ink-dim)">${b.hours}h · ${esc(b.brand_name || "")}</span>
                    </div>`).join("")}
                  </td>`;
                }).join("")}
              </tr>`;
            }).join("")}
          </tbody>
        </table>
      </div>`;

    wrap.querySelectorAll(".st-backlog-item").forEach(el => {
      el.addEventListener("dragstart", ev => {
        ev.dataTransfer.setData("text/wl-task", el.dataset.taskId);
        ev.dataTransfer.setData("text/wl-hours", el.dataset.hours || "2");
      });
    });
    wrap.querySelectorAll(".st-wl-cell").forEach(cell => {
      cell.addEventListener("dragover", ev => { ev.preventDefault(); cell.classList.add("drag-over"); });
      cell.addEventListener("dragleave", () => cell.classList.remove("drag-over"));
      cell.addEventListener("drop", ev => {
        ev.preventDefault();
        cell.classList.remove("drag-over");
        const tid = Number(ev.dataTransfer.getData("text/wl-task"));
        const hrs = Number(ev.dataTransfer.getData("text/wl-hours") || 2);
        if (tid) ctx.onScheduleBlock({ user_id: Number(cell.dataset.uid), task_id: tid, work_date: cell.dataset.date, hours: hrs });
      });
    });
    wrap.querySelectorAll(".js-wl-del").forEach(btn => {
      btn.addEventListener("click", () => ctx.onDeleteBlock(Number(btn.dataset.bid)));
    });
    wrap.querySelectorAll(".js-wl-open").forEach(el => {
      el.addEventListener("click", () => ctx.onOpenTask(Number(el.dataset.tid)));
    });
    return wrap;
  }

  /* --------------------------------------------------------------------
     6. CALENDAR VIEW (Deadlines & Posting Schedule Month Grid)
     -------------------------------------------------------------------- */
  function renderCalendar(ctx, data) {
    const mode = data.mode || "deadline";
    const events = data.events || [];
    const statusMap = Object.fromEntries(ctx.boot.statuses.map(s => [s.key, s]));
    const now = new Date();
    const year = now.getFullYear();
    const month = now.getMonth();
    const first = new Date(year, month, 1);
    const startPad = first.getDay();
    const daysInMonth = new Date(year, month + 1, 0).getDate();
    const byDay = new Map();
    for (const ev of events) {
      const ts = mode === "posting" ? ev.posting_at : ev.deadline_at;
      if (!ts) continue;
      const key = new Date(ts * 1000).toISOString().slice(0, 10);
      if (!byDay.has(key)) byDay.set(key, []);
      byDay.get(key).push(ev);
    }

    const wrap = document.createElement("div");
    wrap.style.paddingTop = "8px";
    wrap.innerHTML = `
      <div class="st-row" style="justify-content:space-between;margin-bottom:12px">
        <strong style="font-size:15px">${first.toLocaleDateString(undefined, { month: "long", year: "numeric" })}</strong>
        <div class="st-seg-pills">
          <button type="button" class="${mode === "deadline" ? "active" : ""} js-cal-mode" data-mode="deadline">Deadlines</button>
          <button type="button" class="${mode === "posting" ? "active" : ""} js-cal-mode" data-mode="posting">Posting Schedule</button>
        </div>
      </div>
      <div class="st-cal-grid">
        ${["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map(d => `<div style="font-size:11px;font-weight:700;color:var(--ink-muted);padding:0 4px">${d}</div>`).join("")}
        ${Array.from({ length: startPad }).map(() => `<div></div>`).join("")}
        ${Array.from({ length: daysInMonth }, (_, i) => {
          const dayNum = i + 1;
          const iso = `${year}-${String(month + 1).padStart(2, "0")}-${String(dayNum).padStart(2, "0")}`;
          const list = byDay.get(iso) || [];
          const isToday = dayNum === now.getDate();
          return `<div class="st-cal-day ${isToday ? "today" : ""}">
            <div class="st-cal-day-num">${dayNum}</div>
            ${list.map(ev => {
              const st = statusMap[ev.status] || { color: "#8b5cf6" };
              return `<button type="button" class="st-cal-chip js-cal-open" data-id="${ev.id}" title="${esc(ev.brand_name)} · ${esc(ev.title)}">
                <span class="st-dot" style="background:${esc(st.color)}"></span>
                <span>${esc(ev.title)}</span>
              </button>`;
            }).join("")}
          </div>`;
        }).join("")}
      </div>`;

    wrap.querySelectorAll(".js-cal-mode").forEach(btn => {
      btn.addEventListener("click", () => ctx.onCalendarMode(btn.dataset.mode));
    });
    wrap.querySelectorAll(".js-cal-open").forEach(btn => {
      btn.addEventListener("click", () => ctx.onOpenTask(Number(btn.dataset.id)));
    });
    return wrap;
  }

  /* --------------------------------------------------------------------
     7. ANALYTICS VIEW (Throughput, Stage Distribution, Editor & Brand Metrics)
     -------------------------------------------------------------------- */
  function renderAnalytics(ctx, data) {
    const sum = data.summary || {};
    const countMap = Object.fromEntries((data.by_status || []).map(x => [x.status, x.count]));
    const maxCount = Math.max(1, ...Object.values(countMap));
    const wrap = document.createElement("div");
    wrap.className = "st-section-wrap";
    wrap.innerHTML = `
      <div class="st-ana-grid">
        <div class="st-kpi-card"><h4>Total Deliverables</h4><div class="st-kpi-num">${sum.total_tasks || 0}</div></div>
        <div class="st-kpi-card"><h4>Approved / Planned / Posted</h4><div class="st-kpi-num" style="color:var(--ok)">${sum.approved_plus || 0}</div></div>
        <div class="st-kpi-card"><h4>Overdue Bottlenecks</h4><div class="st-kpi-num ${sum.overdue ? "danger" : ""}">${sum.overdue || 0}</div></div>
        <div class="st-kpi-card"><h4>Avg Revision Rounds</h4><div class="st-kpi-num">${Number(sum.avg_revisions || 0).toFixed(2)}</div></div>
      </div>
      ${sum.approved_revenue_cents != null ? `<div class="st-grid-2">
        <div class="st-kpi-card"><h4>Approved Deliverable Value</h4><div class="st-kpi-num">${esc(fmtMoney(sum.approved_revenue_cents))}</div></div>
        <div class="st-kpi-card"><h4>Total Editor Payouts Logged</h4><div class="st-kpi-num">${esc(fmtMoney(sum.editor_pay_cents))}</div></div>
      </div>` : ""}
      <div class="st-ana-panel">
        <h3 style="margin:0 0 12px;font-size:14px">Pipeline Stage Distribution</h3>
        ${ctx.boot.statuses.map(s => {
          const c = countMap[s.key] || 0;
          const pct = Math.round((c / maxCount) * 100);
          return `<div class="st-bar-row">
            <div class="st-row" style="gap:7px"><span class="st-dot" style="background:${esc(s.color)}"></span><span>${esc(s.label)}</span></div>
            <div class="st-bar-track"><span style="width:${pct}%;background:${esc(s.color)}"></span></div>
            <strong style="text-align:right">${c}</strong>
          </div>`;
        }).join("")}
      </div>
      <div class="st-ana-panel">
        <h3 style="margin:0 0 12px;font-size:14px">Editor Throughput & Revision Rate</h3>
        <table class="st-list-table">
          <thead><tr><th>Editor</th><th>Role</th><th>Assigned</th><th>Approved+</th><th>In Revisions</th><th>Avg Revisions</th></tr></thead>
          <tbody>
            ${(data.editors || []).map(e => `<tr class="st-list-row">
              <td><strong>${esc(e.name)}</strong><div style="font-size:11px;color:var(--ink-muted)">${esc(e.sub_role || "")}</div></td>
              <td><span class="st-role-badge st-role-${esc(e.role)}">${esc(e.role)}</span></td>
              <td>${e.assigned || 0}</td>
              <td style="color:var(--ok);font-weight:600">${e.completed || 0}</td>
              <td style="color:${e.in_revisions ? "#fdba74" : "var(--ink-muted)"}">${e.in_revisions || 0}</td>
              <td>${Number(e.avg_revisions || 0).toFixed(2)}</td>
            </tr>`).join("")}
          </tbody>
        </table>
      </div>`;
    return wrap;
  }

  /* --------------------------------------------------------------------
     8. HQ INTERNAL BOARDS, AUTOMATIONS, CLIENT INTAKE, TRASH
     -------------------------------------------------------------------- */
  function renderHQ(ctx, data) {
    const boards = data.boards || [];
    const wrap = document.createElement("div");
    wrap.className = "st-section-wrap";
    wrap.innerHTML = `
      <div class="st-row" style="justify-content:space-between">
        <div>
          <h2 style="margin:0 0 4px;font-size:18px">HQ · Internal Team Boards</h2>
          <p style="margin:0;color:var(--ink-muted)">Internal SOPs, editing style guides, and B-roll libraries. Clients never see HQ.</p>
        </div>
        ${ctx.boot.user.can_manage ? `<button type="button" class="st-pill-btn primary js-new-hq">${ICONS.plus} New board</button>` : ""}
      </div>
      ${boards.map(b => `<article class="st-ana-panel">
        <div class="st-row" style="justify-content:space-between;margin-bottom:8px">
          <div class="st-row">
            <span class="st-dot" style="background:${esc(b.color)}"></span>
            <strong style="font-size:15px">${esc(b.name)}</strong>
            <span class="st-count-chip">${(b.items || []).length} items</span>
          </div>
          <span style="font-size:11.5px;color:var(--ink-muted)">Roles: ${esc(b.restricted_roles)}</span>
        </div>
        <p style="margin:0 0 10px;color:var(--ink-dim)">${esc(b.description)}</p>
        <pre style="white-space:pre-wrap;font-family:inherit;background:var(--bg-input);padding:12px;border-radius:9px;border:1px solid var(--line);margin:0 0 10px;font-size:12.5px">${esc(b.content_md)}</pre>
        ${(b.items || []).map(it => `<div style="padding:8px 10px;background:var(--bg-card);border:1px solid var(--line);border-radius:8px;margin-bottom:6px">
          <strong>${esc(it.title)}</strong>
          <div style="font-size:12px;color:var(--ink-dim);margin-top:3px">${esc(it.body_md)}</div>
        </div>`).join("")}
      </article>`).join("") || `<p style="color:var(--ink-muted)">No HQ boards yet.</p>`}`;
    wrap.querySelector(".js-new-hq")?.addEventListener("click", () => ctx.onCreateHQBoard());
    return wrap;
  }

  function renderAutomations(ctx, data) {
    const rules = data.automations || [];
    const history = data.history || [];
    const wrap = document.createElement("div");
    wrap.className = "st-section-wrap";
    wrap.innerHTML = `
      <div>
        <h2 style="margin:0 0 4px;font-size:18px">Pipeline Automations</h2>
        <p style="margin:0;color:var(--ink-muted)">Built-in workflow rules that automate review handoffs, revision rollups, and client undo windows.</p>
      </div>
      ${rules.map(r => `<div class="st-auto-row">
        <div>
          <div class="st-row" style="gap:8px">
            <strong>${esc(r.name)}</strong>
            <span style="font-size:11.5px;color:${r.enabled ? "var(--ok)" : "var(--ink-muted)"}">• ${r.enabled ? "On" : "Off"}</span>
            ${r.run_count ? `<span class="st-count-chip">${r.run_count} runs</span>` : ""}
          </div>
          <div style="font-size:12.5px;color:var(--ink-dim);margin-top:3px">${esc(r.description)}</div>
        </div>
        <button type="button" class="st-switch js-auto-toggle" role="switch" aria-checked="${r.enabled ? "true" : "false"}" data-key="${esc(r.key)}" ${ctx.boot.user.can_manage ? "" : "disabled"}></button>
      </div>`).join("")}
      ${history.length ? `<div class="st-ana-panel">
        <h3 style="margin:0 0 10px;font-size:14px">Recent Automation Timers</h3>
        ${history.map(h => `<div class="st-row" style="justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--line);font-size:12.5px">
          <span><strong>${esc(h.rule_key)}</strong> · ${esc(h.task_title || "Task #" + h.task_id)}</span>
          <span class="st-count-chip">${esc(h.status)}</span>
        </div>`).join("")}
      </div>` : ""}`;
    wrap.querySelectorAll(".js-auto-toggle").forEach(btn => {
      btn.addEventListener("click", () => {
        const next = btn.getAttribute("aria-checked") !== "true";
        ctx.onToggleAutomation(btn.dataset.key, next);
      });
    });
    return wrap;
  }

  function renderIntake(ctx, data) {
    const reqs = data.requests || [];
    const wrap = document.createElement("div");
    wrap.className = "st-section-wrap";
    wrap.innerHTML = `
      <div>
        <h2 style="margin:0 0 4px;font-size:18px">Client Intake Requests</h2>
        <p style="margin:0;color:var(--ink-muted)">New deliverable briefs submitted via each brand's zero-login intake link (/intake/&lt;token&gt;).</p>
      </div>
      ${reqs.length ? reqs.map(r => `<div class="st-auto-row">
        <div>
          <div class="st-row"><strong>${esc(r.title)}</strong><span class="st-count-chip">${esc(r.brand_name)}</span><span class="st-count-chip">${esc(r.status)}</span></div>
          <div style="font-size:12.5px;color:var(--ink-dim);margin-top:4px">${esc(r.brief_md)}</div>
          <small style="color:var(--ink-muted)">Requested by ${esc(r.requester_name)} (${esc(r.requester_email || "no email")}) · Desired due: ${esc(r.desired_deadline || "flexible")}</small>
        </div>
        ${r.status === "pending" ? `<div class="st-row">
          <button type="button" class="st-pill-btn sm primary js-intake-dec" data-id="${r.id}" data-dec="approve">Approve → Task</button>
          <button type="button" class="st-pill-btn sm danger js-intake-dec" data-id="${r.id}" data-dec="reject">Reject</button>
        </div>` : ""}
      </div>`).join("") : `<div class="st-ana-panel"><p style="color:var(--ink-muted);margin:0">No client intake submissions yet. Copy a brand's intake link from Settings → Clients & Portal.</p></div>`}`;
    wrap.querySelectorAll(".js-intake-dec").forEach(btn => {
      btn.addEventListener("click", () => ctx.onDecideIntake(Number(btn.dataset.id), btn.dataset.dec));
    });
    return wrap;
  }

  function renderTrash(ctx) {
    const wrap = document.createElement("div");
    wrap.className = "st-section-wrap";
    wrap.innerHTML = `
      <div>
        <h2 style="margin:0 0 4px;font-size:18px">Trash</h2>
        <p style="margin:0;color:var(--ink-muted)">Deleted tasks can be restored back to the pipeline or permanently removed.</p>
      </div>
      ${ctx.tasks.length ? ctx.tasks.map(t => `<div class="st-auto-row">
        <div>
          <strong>${esc(t.title)}</strong>
          <div style="font-size:12px;color:var(--ink-muted)">${esc(t.brand_name)} · ${esc(t.project_name)}</div>
        </div>
        <div class="st-row">
          <button type="button" class="st-pill-btn sm primary js-restore" data-id="${t.id}">Restore</button>
          ${ctx.boot.user.can_manage ? `<button type="button" class="st-pill-btn sm danger js-purge" data-id="${t.id}">Delete forever</button>` : ""}
        </div>
      </div>`).join("") : `<div class="st-ana-panel"><p style="color:var(--ink-muted);margin:0">Trash is empty.</p></div>`}`;
    wrap.querySelectorAll(".js-restore").forEach(b => b.addEventListener("click", () => ctx.onRestoreTask(Number(b.dataset.id))));
    wrap.querySelectorAll(".js-purge").forEach(b => b.addEventListener("click", () => ctx.onPurgeTask(Number(b.dataset.id))));
    return wrap;
  }

  window.GDStudioViews = {
    ICONS,
    esc,
    avatarColor,
    fmtBytes,
    fmtDur,
    fmtDateShort,
    fmtUpdatedRelative,
    fmtMoney,
    initials,
    renderList,
    renderBoard,
    renderProjectLevel,
    renderFiles,
    renderWorkload,
    renderCalendar,
    renderAnalytics,
    renderHQ,
    renderAutomations,
    renderIntake,
    renderTrash,
  };
})();

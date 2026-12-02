/* GD Studio — Full-Screen 4-Zone Frame-Accurate Video Review Player */
(function () {
  "use strict";

  function esc(str) {
    return window.GDStudioViews ? window.GDStudioViews.esc(str) : String(str || "");
  }

  function fmtMs(ms) {
    if (ms == null || isNaN(ms)) return "";
    const totalSec = Math.max(0, Math.floor(Number(ms) / 1000));
    const m = Math.floor(totalSec / 60);
    const s = totalSec % 60;
    return m + ":" + String(s).padStart(2, "0");
  }

  function renderStrokes(canvas, shapes) {
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (!Array.isArray(shapes) || !shapes.length) return;
    const W = canvas.width;
    const H = canvas.height;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (const sh of shapes) {
      ctx.strokeStyle = sh.color || "#f97316";
      ctx.lineWidth = Math.max(2.5, W * 0.006);
      if (sh.type === "rect") {
        ctx.strokeRect((sh.x || 0) * W, (sh.y || 0) * H, (sh.w || 0) * W, (sh.h || 0) * H);
      } else if (sh.type === "path" && Array.isArray(sh.points) && sh.points.length > 1) {
        ctx.beginPath();
        ctx.moveTo(sh.points[0][0] * W, sh.points[0][1] * H);
        for (let i = 1; i < sh.points.length; i++) ctx.lineTo(sh.points[i][0] * W, sh.points[i][1] * H);
        ctx.stroke();
      } else if (sh.type === "arrow") {
        const x1 = (sh.x1 || 0) * W, y1 = (sh.y1 || 0) * H;
        const x2 = (sh.x2 || 0) * W, y2 = (sh.y2 || 0) * H;
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
        const ang = Math.atan2(y2 - y1, x2 - x1);
        const head = Math.max(10, W * 0.02);
        ctx.beginPath();
        ctx.moveTo(x2, y2);
        ctx.lineTo(x2 - head * Math.cos(ang - 0.5), y2 - head * Math.sin(ang - 0.5));
        ctx.moveTo(x2, y2);
        ctx.lineTo(x2 - head * Math.cos(ang + 0.5), y2 - head * Math.sin(ang + 0.5));
        ctx.stroke();
      }
    }
  }

  function releaseMediaElements(container) {
    if (!container) return;
    for (const media of container.querySelectorAll("video, audio")) {
      try {
        media.pause();
        media.removeAttribute("src");
        media.load();
      } catch {}
    }
    for (const c of container.querySelectorAll("canvas")) {
      c.width = 1;
      c.height = 1;
    }
  }

  function isImageItem(item) {
    return Boolean(item && (item.file_kind === "image" || String(item.mime_type || "").startsWith("image/")));
  }

  let activeCleanup = null;

  async function openPlayer(taskId, app) {
    closePlayer();
    const root = document.getElementById("st-player-root");
    if (!root) return;

    const data = await app.api(`/api/studio/tasks/${taskId}`);
    app.api(`/api/studio/tasks/${taskId}/read`, "POST", {}).catch(() => {});

    const state = {
      data,
      step: "review", // plan | review | publish
      collabTab: "comments", // comments | brief | transcript
      commentFilter: "all", // all | open | resolved
      commentSearch: "",
      visibility: "internal",
      detailsOpen: false,
      compareMode: false,
      activeVersion: data.versions[0]?.version_num || data.task.active_version_num || 1,
      compareVersion: data.versions[1]?.version_num || data.versions[0]?.version_num || 1,
      drawMode: false,
      drawTool: "path", // path | rect | arrow
      drawColor: "#f97316",
      draftShapes: [],
      sectionStartMs: null,
      sectionEndMs: null,
      voiceFileId: null,
      recording: false,
      mediaRecorder: null,
      playbackRate: 1,
    };

    const url = new URL(window.location.href);
    url.searchParams.set("task", String(taskId));
    window.history.replaceState({}, "", url.toString());

    function currentVerObj(vnum) {
      return state.data.versions.find(v => v.version_num === vnum) || state.data.versions[0] || null;
    }

    function isPlayableVideo(ver) {
      return ver && ver.mime_type && ver.mime_type.startsWith("video/");
    }

    function render() {
      const { task, versions, comments, siblings, share_links } = state.data;
      const boot = app.state.boot;
      const ver = currentVerObj(state.activeVersion);
      const cmpVer = currentVerObj(state.compareVersion);
      const durSec = Number(ver?.duration_sec || 0);
      const nextVerNum = (versions[0]?.version_num || task.active_version_num || 1) + 1;

      const filteredComments = comments.filter(c => {
        if (state.commentFilter === "open" && c.resolved) return false;
        if (state.commentFilter === "resolved" && !c.resolved) return false;
        if (state.commentSearch) {
          const q = state.commentSearch.toLowerCase();
          if (!(c.body || "").toLowerCase().includes(q) && !(c.author_name || "").toLowerCase().includes(q)) return false;
        }
        return true;
      });

      const sibIdx = siblings.findIndex(s => s.id === task.id);
      const prevSib = sibIdx > 0 ? siblings[sibIdx - 1] : null;
      const nextSib = sibIdx >= 0 && sibIdx < siblings.length - 1 ? siblings[sibIdx + 1] : null;

      releaseMediaElements(root);
      root.innerHTML = `<div class="st-player-overlay" role="dialog" aria-label="Task Review Studio">
        <!-- Top Bar -->
        <header class="st-player-top">
          <div class="st-player-top-left">
            <button type="button" class="st-icon-btn js-p-close" title="Back to Pipeline (Esc)">←</button>
            <div class="st-player-crumb">
              <span>${esc(task.brand_name)}</span>
              <strong>${esc(task.project_name)}</strong>
            </div>
            <input class="st-player-title-input js-p-title" value="${esc(task.title)}" title="Rename deliverable">
            <select class="st-ver-select js-p-ver">
              ${(versions.length ? versions : [{ version_num: task.active_version_num || 1 }]).map(v =>
                `<option value="${v.version_num}" ${v.version_num === state.activeVersion ? "selected" : ""}>V${v.version_num}</option>`
              ).join("")}
            </select>
            <button type="button" class="st-pill-btn sm js-p-upload-ver" title="Upload Version V${nextVerNum}">↑ V${nextVerNum}</button>
            <input type="file" class="js-p-ver-file" hidden accept="video/*,audio/*,image/*,.pdf,.txt,.md">
          </div>

          <nav class="st-stepper" aria-label="Deliverable Stage">
            <button type="button" class="st-step-btn ${state.step === "plan" ? "active" : ""} js-p-step" data-step="plan"><span class="st-step-num">1</span>Plan</button>
            <span class="st-step-line"></span>
            <button type="button" class="st-step-btn ${state.step === "review" ? "active" : ""} js-p-step" data-step="review"><span class="st-step-num">2</span>Review</button>
            <span class="st-step-line"></span>
            <button type="button" class="st-step-btn ${state.step === "publish" ? "active" : ""} js-p-step" data-step="publish"><span class="st-step-num">3</span>Publish</button>
          </nav>

          <div class="st-player-top-right">
            <select class="st-status-select js-p-status">
              ${boot.statuses.map(s => `<option value="${esc(s.key)}" ${task.status === s.key ? "selected" : ""}>● ${esc(s.label)}</option>`).join("")}
            </select>
            ${versions.length >= 2 ? `<button type="button" class="st-icon-btn ${state.compareMode ? "active" : ""} js-p-compare" title="Side-by-Side Version Compare">▥</button>` : ""}
            ${ver?.file_id ? `<a class="st-icon-btn" href="/api/studio/media/${ver.file_id}?download=1" title="Download Version">↓</a>` : ""}
            ${boot.user.can_manage ? `<button type="button" class="st-pill-btn sm js-p-share">🔗 Share${share_links.length ? ` (${share_links.length})` : ""}</button>` : ""}
          </div>
        </header>

        <!-- 4-Zone Body -->
        <div class="st-player-body">
          <!-- Zone 1: Left Sibling Filmstrip -->
          <aside class="st-filmstrip">
            <button type="button" class="st-icon-btn js-p-sib" data-id="${prevSib ? prevSib.id : ""}" ${prevSib ? "" : "disabled"} title="Previous cut">⌃</button>
            ${siblings.map(s => `<button type="button" class="st-film-item ${s.id === task.id ? "active" : ""} js-p-sib" data-id="${s.id}" title="${esc(s.title)}">
              ${s.file_id && isImageItem(s) ? `<img src="/api/studio/media/${s.file_id}" alt="" loading="lazy" decoding="async">` : `<span style="font-size:18px">${s.task_kind === "document" ? "📄" : "🎬"}</span>`}
              <span class="st-film-v">V${s.active_version_num || 1}</span>
            </button>`).join("")}
            <button type="button" class="st-icon-btn js-p-sib" data-id="${nextSib ? nextSib.id : ""}" ${nextSib ? "" : "disabled"} title="Next cut">⌄</button>
          </aside>

          <!-- Zone 2: Collapsible Details Rail / Drawer -->
          <div class="st-details-rail js-p-details-toggle" title="Toggle Task Details">
            <span>DETAILS</span>
          </div>
          ${state.detailsOpen ? renderDetailsDrawer(task, ver, boot) : ""}

          <!-- Zone 3: Center Stage (Plan | Review | Publish) -->
          <section class="st-stage">
            ${state.step === "plan" ? renderPlanStage(task) : state.step === "publish" ? renderPublishStage(task) : renderReviewStage(task, ver, cmpVer, durSec, comments)}
          </section>

          <!-- Zone 4: Right Collaboration Sidebar -->
          <aside class="st-collab">
            <div class="st-collab-tabs">
              <button type="button" class="st-collab-tab ${state.collabTab === "comments" ? "active" : ""} js-p-ctab" data-tab="comments">💬 Comments (${comments.length})</button>
              <button type="button" class="st-collab-tab ${state.collabTab === "brief" ? "active" : ""} js-p-ctab" data-tab="brief">📄 Brief</button>
              <button type="button" class="st-collab-tab ${state.collabTab === "transcript" ? "active" : ""} js-p-ctab" data-tab="transcript">📝 Notes</button>
            </div>
            ${state.collabTab === "comments" ? renderCommentsPane(filteredComments, task) : state.collabTab === "brief" ? renderBriefPane(task) : renderTranscriptPane(task)}
          </aside>
        </div>
      </div>`;

      wireEvents();
    }

    function renderDetailsDrawer(task, ver, boot) {
      const assignedIds = new Set((task.assignees || []).map(a => a.user_id));
      const dlVal = task.deadline_at ? new Date(task.deadline_at * 1000).toISOString().slice(0, 10) : "";
      return `<aside class="st-details-drawer">
        <div class="st-row" style="justify-content:space-between"><strong>Task Details</strong><button type="button" class="st-icon-btn js-p-details-toggle">×</button></div>
        <div class="st-field">
          <label>Deadline</label>
          <input type="date" class="js-p-deadline" value="${dlVal}">
        </div>
        <div class="st-field">
          <label>Priority</label>
          <select class="js-p-prio">
            ${["none", "low", "medium", "high", "urgent"].map(p => `<option value="${p}" ${task.priority === p ? "selected" : ""}>${p}</option>`).join("")}
          </select>
        </div>
        <div class="st-field">
          <label>Assignees ${boot.user.can_manage ? "" : "(View only)"}</label>
          <div style="display:flex;flex-direction:column;gap:4px;max-height:140px;overflow:auto">
            ${boot.members.filter(m => m.role !== "rep").map(m => `<label class="st-filter-opt" style="padding:4px 6px">
              <input type="checkbox" class="js-p-assignee" value="${m.id}" ${assignedIds.has(m.id) ? "checked" : ""} ${boot.user.can_manage ? "" : "disabled"}>
              <span>${esc(m.name)}</span>
              <span style="margin-left:auto;font-size:10.5px;color:var(--ink-muted)">${esc(m.role)}</span>
            </label>`).join("")}
          </div>
        </div>
        ${boot.user.can_see_pricing ? `<div class="st-grid-2">
          <div class="st-field"><label>Client Price ($)</label><input type="number" step="1" class="js-p-price" value="${Math.round((task.price_cents || 0) / 100)}"></div>
          <div class="st-field"><label>Editor Pay ($)</label><input type="number" step="1" class="js-p-pay" value="${Math.round((task.editor_pay_cents || 0) / 100)}"></div>
        </div>` : ""}
        <div class="st-field">
          <label>Revisions</label>
          <div style="font-size:12.5px">Round <strong>${task.revision_count || 0}</strong>${task.revision_limit ? ` of ${task.revision_limit}` : ""}</div>
        </div>
        ${ver ? `<div class="st-field">
          <label>File Metadata (V${ver.version_num})</label>
          <div style="font-size:11.5px;color:var(--ink-dim);line-height:1.6">
            ${esc(ver.original_name || "No file")}<br>
            ${ver.aspect_ratio ? `Aspect: ${esc(ver.aspect_ratio)} · ` : ""}${ver.size_bytes ? window.GDStudioViews.fmtBytes(ver.size_bytes) : ""}<br>
            Uploaded by ${esc(ver.uploaded_by_name || "Team")}
          </div>
        </div>` : ""}
      </aside>`;
    }

    function renderReviewStage(task, ver, cmpVer, durSec, comments) {
      const playable = isPlayableVideo(ver);
      const showCompare = state.compareMode && cmpVer;
      const pctStart = durSec > 0 && state.sectionStartMs != null ? Math.min(100, (state.sectionStartMs / (durSec * 1000)) * 100) : null;
      const pctEnd = durSec > 0 && state.sectionEndMs != null ? Math.min(100, (state.sectionEndMs / (durSec * 1000)) * 100) : null;

      return `
        <div class="st-stage-media">
          ${state.drawMode ? `<div class="st-draw-toolbar">
            <span style="font-size:11.5px;font-weight:700">Draw:</span>
            ${[["path", "✏ Free"], ["rect", "▭ Box"], ["arrow", "↗ Arrow"]].map(([k, lbl]) =>
              `<button type="button" class="st-pill-btn sm ${state.drawTool === k ? "primary" : ""} js-draw-tool" data-tool="${k}">${lbl}</button>`
            ).join("")}
            ${["#f97316", "#ef4444", "#22c55e", "#38bdf8", "#a855f7"].map(c =>
              `<button type="button" class="st-color-dot ${state.drawColor === c ? "active" : ""} js-draw-color" data-color="${c}" style="background:${c}"></button>`
            ).join("")}
            <button type="button" class="st-pill-btn sm js-draw-clear">Clear</button>
            <button type="button" class="st-pill-btn sm primary js-draw-done">Done (${state.draftShapes.length})</button>
          </div>` : ""}

          <div class="st-video-box" id="st-primary-box">
            ${showCompare ? `<span class="st-compare-label">V${ver.version_num} (Current)</span>` : ""}
            ${playable
              ? `<video id="st-video-main" src="${esc(ver.stream_url)}" playsinline preload="metadata"></video>`
              : ver?.stream_url
                ? `<img class="st-stage-img" src="${esc(ver.stream_url)}" alt="${esc(task.title)}" decoding="async">`
                : `<div style="padding:48px;color:var(--ink-muted);text-align:center"><p style="font-size:32px;margin:0 0 8px">${task.task_kind === "document" ? "📄" : "🎬"}</p><p>No media uploaded yet. Click <strong>↑ V${(ver?.version_num || 0) + 1}</strong> to upload a cut.</p></div>`
            }
            <canvas id="st-draw-canvas" class="st-draw-canvas ${state.drawMode ? "drawing" : ""}" width="640" height="360"></canvas>
          </div>

          ${showCompare ? `<div class="st-video-box">
            <span class="st-compare-label">Compare:
              <select class="js-p-cmp-ver" style="background:transparent;border:none;color:#fff;font-weight:700">
                ${state.data.versions.map(v => `<option value="${v.version_num}" ${v.version_num === state.compareVersion ? "selected" : ""}>V${v.version_num}</option>`).join("")}
              </select>
            </span>
            ${isPlayableVideo(cmpVer)
              ? `<video id="st-video-cmp" src="${esc(cmpVer.stream_url)}" muted playsinline preload="metadata"></video>`
              : `<img class="st-stage-img" src="${esc(cmpVer.stream_url)}" alt="" decoding="async">`
            }
          </div>` : ""}
        </div>

        <div class="st-player-controls">
          <div class="st-scrubber-wrap" id="st-scrubber">
            <div class="st-scrubber-track">
              <div class="st-scrubber-fill" id="st-scrubber-fill"></div>
              ${pctStart != null && pctEnd != null ? `<div class="st-scrubber-range" style="left:${pctStart}%;width:${Math.max(1, pctEnd - pctStart)}%"></div>` : ""}
              ${comments.filter(c => c.timecode_start_ms != null && durSec > 0).map(c => {
                const pos = Math.min(100, Math.max(0, (c.timecode_start_ms / (durSec * 1000)) * 100));
                return `<span class="st-scrubber-pin ${esc(c.visibility)} js-pin-seek" data-ms="${c.timecode_start_ms}" data-cid="${c.id}" style="left:${pos}%" title="${esc(fmtMs(c.timecode_start_ms))} · ${esc(c.author_name)}: ${esc(c.body.slice(0, 60))}"></span>`;
              }).join("")}
            </div>
          </div>
          <div class="st-ctrl-row">
            <div class="st-ctrl-group">
              <button type="button" class="st-icon-btn js-p-step-back" title="Back 1 frame (,)">⏮</button>
              <button type="button" class="st-icon-btn js-p-play" title="Play / Pause (Space)">▶</button>
              <button type="button" class="st-icon-btn js-p-step-fwd" title="Forward 1 frame (.)">⏭</button>
              <button type="button" class="st-icon-btn js-p-mute" title="Mute / Unmute">🔊</button>
              <span class="st-timecode" id="st-timecode">0:00 / ${esc(fmtMs(durSec * 1000) || "0:00")}</span>
            </div>
            <div class="st-ctrl-group">
              <button type="button" class="st-pill-btn sm ${state.sectionStartMs != null ? "active" : ""} js-p-section" title="Mark range start/end for section feedback">|-| Section${state.sectionStartMs != null ? ` (${fmtMs(state.sectionStartMs)}${state.sectionEndMs != null ? "–" + fmtMs(state.sectionEndMs) : "…"})` : ""}</button>
              <button type="button" class="st-pill-btn sm js-p-focus-cmt">💬 Comment</button>
              <button type="button" class="st-pill-btn sm ${state.drawMode ? "active" : ""} js-p-draw-toggle">✏ Draw${state.draftShapes.length ? ` (${state.draftShapes.length})` : ""}</button>
              <button type="button" class="st-pill-btn sm ${state.recording ? "danger" : ""} js-p-voice" title="Record voice note">${state.recording ? "⏹ Stop Rec" : "🎙 Voice"}</button>
            </div>
            <div class="st-ctrl-group">
              <button type="button" class="st-pill-btn sm js-p-speed">${state.playbackRate}x</button>
              <button type="button" class="st-icon-btn js-p-fs" title="Fullscreen">⛶</button>
            </div>
          </div>
        </div>`;
    }

    function renderPlanStage(task) {
      return `<div class="st-stage-doc">
        <div><h2 style="margin:0 0 4px">1. Plan — Brief & Script</h2><p style="margin:0;color:var(--ink-muted)">Give editors everything they need before cutting.</p></div>
        <div class="st-field">
          <label>Creative Brief</label>
          <textarea class="js-plan-brief" rows="6">${esc(task.brief_md || "")}</textarea>
        </div>
        <div class="st-field">
          <label>Script / Shot List</label>
          <textarea class="js-plan-script" rows="10">${esc(task.script_md || "")}</textarea>
        </div>
        <div class="st-row"><button type="button" class="st-pill-btn primary js-save-plan">Save Brief & Script</button></div>
        ${task.brand_brain_md ? `<div class="st-ana-panel">
          <h4 style="margin:0 0 6px;color:var(--accent)">Brand Brain · ${esc(task.brand_name)}</h4>
          <pre style="white-space:pre-wrap;font-family:inherit;margin:0;font-size:12.5px;color:var(--ink-dim)">${esc(task.brand_brain_md)}</pre>
        </div>` : ""}
      </div>`;
    }

    function renderPublishStage(task) {
      const postDate = task.posting_at ? new Date(task.posting_at * 1000).toISOString().slice(0, 10) : "";
      return `<div class="st-stage-doc">
        <div><h2 style="margin:0 0 4px">3. Publish — Schedule & Distribution</h2><p style="margin:0;color:var(--ink-muted)">Finalize caption, target platform, and live post URL.</p></div>
        <div class="st-grid-2">
          <div class="st-field">
            <label>Platform</label>
            <select class="js-pub-platform">
              ${["", "instagram", "tiktok", "youtube", "linkedin", "facebook", "x"].map(p => `<option value="${p}" ${task.posted_platform === p ? "selected" : ""}>${p || "Choose platform"}</option>`).join("")}
            </select>
          </div>
          <div class="st-field">
            <label>Posting Date</label>
            <input type="date" class="js-pub-date" value="${postDate}">
          </div>
        </div>
        <div class="st-field">
          <label>Post Caption / Copy</label>
          <textarea class="js-pub-caption" rows="6">${esc(task.caption_text || "")}</textarea>
        </div>
        <div class="st-field">
          <label>Published Live URL</label>
          <input type="url" class="js-pub-url" value="${esc(task.posted_url || "")}" placeholder="https://instagram.com/reel/...">
        </div>
        <div class="st-row">
          <button type="button" class="st-pill-btn primary js-save-publish">Save Publish Details</button>
          <button type="button" class="st-pill-btn js-mark-posted">Mark as Posted 🔒</button>
        </div>
      </div>`;
    }

    function renderCommentsPane(list, task) {
      return `
        <div class="st-comment-filters">
          <div class="st-seg-pills">
            ${["all", "open", "resolved"].map(f => `<button type="button" class="${state.commentFilter === f ? "active" : ""} js-cf" data-f="${f}">${f[0].toUpperCase() + f.slice(1)}</button>`).join("")}
          </div>
          <input type="search" class="js-c-search" value="${esc(state.commentSearch)}" placeholder="Search…" style="width:110px;height:26px;background:var(--bg-input);border:1px solid var(--line);border-radius:7px;padding:0 7px;font-size:11.5px">
        </div>
        <div class="st-comments-list">
          ${list.length ? list.map(c => `<article class="st-comment-card ${c.visibility}-vis ${c.resolved ? "resolved" : ""} js-cmt-item" data-cid="${c.id}" data-ms="${c.timecode_start_ms != null ? c.timecode_start_ms : ""}">
            <div class="st-comment-hdr">
              <div class="st-row" style="gap:6px">
                <strong>${esc(c.author_name || "Member")}</strong>
                <span class="st-vis-tag ${esc(c.visibility)}">${c.visibility === "client" ? "Client" : "Internal"}</span>
              </div>
              <div class="st-row" style="gap:5px">
                ${c.timecode_start_ms != null ? `<span class="st-tc-badge">${esc(fmtMs(c.timecode_start_ms))}${c.timecode_end_ms != null ? "–" + esc(fmtMs(c.timecode_end_ms)) : ""}</span>` : ""}
                <button type="button" class="st-icon-btn js-cmt-resolve" data-cid="${c.id}" data-res="${c.resolved ? "0" : "1"}" title="${c.resolved ? "Reopen" : "Resolve"}" style="width:22px;height:22px">${c.resolved ? "↺" : "✓"}</button>
              </div>
            </div>
            ${c.body ? `<div style="font-size:12.5px;white-space:pre-wrap">${esc(c.body)}</div>` : ""}
            ${c.drawing ? `<div style="font-size:11px;color:var(--accent)">✏ Includes frame annotation (click to view)</div>` : ""}
            ${c.voice_url ? `<audio controls src="${esc(c.voice_url)}" style="width:100%;height:30px"></audio>` : ""}
          </article>`).join("") : `<div style="text-align:center;padding:38px 12px;color:var(--ink-muted)">
            <p style="margin:0 0 10px">No comments yet</p>
            <button type="button" class="st-pill-btn sm js-p-ctab" data-tab="brief">📄 Read brief</button>
          </div>`}
        </div>
        <form class="st-composer js-cmt-form">
          <div class="st-row" style="justify-content:space-between;font-size:11.5px">
            <div class="st-seg-pills">
              <button type="button" class="${state.visibility === "internal" ? "active" : ""} js-vis-btn" data-vis="internal">🔒 Internal</button>
              <button type="button" class="${state.visibility === "client" ? "active" : ""} js-vis-btn" data-vis="client">👁 Client</button>
            </div>
            <span style="color:var(--ink-muted)" id="st-cmt-tc-hint">${state.sectionStartMs != null ? `Section ${fmtMs(state.sectionStartMs)}${state.sectionEndMs != null ? "–" + fmtMs(state.sectionEndMs) : ""}` : "At current time"}</span>
          </div>
          <textarea class="js-cmt-input" placeholder="${state.visibility === "internal" ? "Leave an internal team note (hidden from client)…" : "Leave client-visible feedback…"}"></textarea>
          <div class="st-row" style="justify-content:space-between">
            <span style="font-size:11px;color:var(--ink-muted)">${state.draftShapes.length ? `✏ ${state.draftShapes.length} shape(s) attached` : ""}${state.voiceFileId ? " 🎙 Voice attached" : ""}</span>
            <button type="submit" class="st-pill-btn sm primary">Post Comment</button>
          </div>
        </form>`;
    }

    function renderBriefPane(task) {
      return `<div style="padding:14px;overflow-y:auto;display:flex;flex-direction:column;gap:12px">
        <div class="st-field">
          <label>Task Brief</label>
          <pre style="white-space:pre-wrap;font-family:inherit;background:var(--bg-input);padding:10px;border-radius:8px;border:1px solid var(--line);margin:0;font-size:12.5px">${esc(task.brief_md || "No brief added yet.")}</pre>
        </div>
        <div class="st-field">
          <label>Brand Brain (${esc(task.brand_name)})</label>
          <pre style="white-space:pre-wrap;font-family:inherit;background:var(--bg-input);padding:10px;border-radius:8px;border:1px solid var(--line);margin:0;font-size:12.5px">${esc(task.brand_brain_md || "No brand guidelines yet.")}</pre>
        </div>
        ${(task.brand_style_links || []).length ? `<div class="st-field"><label>Reference Links</label>${task.brand_style_links.map(l => `<a class="st-pill-btn sm" href="${esc(l.url)}" target="_blank" rel="noopener">↗ ${esc(l.label || l.url)}</a>`).join("")}</div>` : ""}
      </div>`;
    }

    function renderTranscriptPane(task) {
      return `<div style="padding:14px;overflow-y:auto;display:flex;flex-direction:column;gap:12px">
        <div class="st-field">
          <label>Transcript / Edit Notes</label>
          <textarea class="js-p-transcript" rows="14" placeholder="Paste transcript or editor handoff notes…">${esc(task.transcript_text || "")}</textarea>
        </div>
        <button type="button" class="st-pill-btn sm primary js-save-transcript">Save Notes</button>
      </div>`;
    }

    function wireEvents() {
      const video = root.querySelector("#st-video-main");
      const cmpVideo = root.querySelector("#st-video-cmp");
      const canvas = root.querySelector("#st-draw-canvas");
      const tcEl = root.querySelector("#st-timecode");
      const fillEl = root.querySelector("#st-scrubber-fill");

      function currentMs() {
        return video ? Math.round((video.currentTime || 0) * 1000) : (state.sectionStartMs || 0);
      }

      function syncTimeUI() {
        if (!video) return;
        const cur = video.currentTime || 0;
        const dur = video.duration || Number(currentVerObj(state.activeVersion)?.duration_sec || 0) || 1;
        if (tcEl) tcEl.textContent = `${fmtMs(cur * 1000)} / ${fmtMs(dur * 1000)}`;
        if (fillEl) fillEl.style.width = `${Math.min(100, (cur / dur) * 100)}%`;
      }

      if (video) {
        video.playbackRate = state.playbackRate;
        video.addEventListener("timeupdate", syncTimeUI);
        video.addEventListener("loadedmetadata", syncTimeUI);
        video.addEventListener("play", () => {
          const btn = root.querySelector(".js-p-play");
          if (btn) btn.textContent = "⏸";
          if (cmpVideo) { cmpVideo.currentTime = video.currentTime; cmpVideo.play().catch(() => {}); }
        });
        video.addEventListener("pause", () => {
          const btn = root.querySelector(".js-p-play");
          if (btn) btn.textContent = "▶";
          if (cmpVideo) cmpVideo.pause();
        });
      }

      if (canvas && state.draftShapes.length) renderStrokes(canvas, state.draftShapes);

      // Canvas freehand / box / arrow drawing
      if (canvas && state.drawMode) {
        let drawing = false;
        let currentShape = null;
        const norm = (ev) => {
          const r = canvas.getBoundingClientRect();
          return [
            Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)),
            Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height)),
          ];
        };
        canvas.addEventListener("pointerdown", ev => {
          if (video && !video.paused) video.pause();
          drawing = true;
          const [x, y] = norm(ev);
          if (state.drawTool === "path") currentShape = { type: "path", color: state.drawColor, points: [[x, y]] };
          else if (state.drawTool === "rect") currentShape = { type: "rect", color: state.drawColor, x, y, w: 0, h: 0 };
          else currentShape = { type: "arrow", color: state.drawColor, x1: x, y1: y, x2: x, y2: y };
        });
        canvas.addEventListener("pointermove", ev => {
          if (!drawing || !currentShape) return;
          const [x, y] = norm(ev);
          if (currentShape.type === "path") currentShape.points.push([x, y]);
          else if (currentShape.type === "rect") { currentShape.w = x - currentShape.x; currentShape.h = y - currentShape.y; }
          else { currentShape.x2 = x; currentShape.y2 = y; }
          renderStrokes(canvas, [...state.draftShapes, currentShape]);
        });
        const finish = () => {
          if (!drawing || !currentShape) return;
          drawing = false;
          state.draftShapes.push(currentShape);
          currentShape = null;
          renderStrokes(canvas, state.draftShapes);
        };
        canvas.addEventListener("pointerup", finish);
        canvas.addEventListener("pointerleave", finish);
      }

      // Scrubber click
      root.querySelector("#st-scrubber")?.addEventListener("click", ev => {
        if (!video || !video.duration) return;
        const r = ev.currentTarget.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width));
        video.currentTime = ratio * video.duration;
        if (cmpVideo) cmpVideo.currentTime = video.currentTime;
        syncTimeUI();
      });

      root.querySelectorAll(".js-pin-seek").forEach(pin => {
        pin.addEventListener("click", ev => {
          ev.stopPropagation();
          const ms = Number(pin.dataset.ms || 0);
          if (video) { video.currentTime = ms / 1000; video.pause(); }
          const c = state.data.comments.find(x => x.id === Number(pin.dataset.cid));
          if (c?.drawing && canvas) renderStrokes(canvas, c.drawing);
        });
      });

      root.querySelector(".js-p-close")?.addEventListener("click", () => closePlayer());
      root.querySelectorAll(".js-p-sib").forEach(btn => {
        btn.addEventListener("click", () => {
          const id = Number(btn.dataset.id);
          if (id) openPlayer(id, app);
        });
      });
      root.querySelectorAll(".js-p-details-toggle").forEach(el => {
        el.addEventListener("click", () => { state.detailsOpen = !state.detailsOpen; render(); });
      });
      root.querySelectorAll(".js-p-step").forEach(btn => {
        btn.addEventListener("click", () => { state.step = btn.dataset.step; render(); });
      });
      root.querySelectorAll(".js-p-ctab").forEach(btn => {
        btn.addEventListener("click", () => { state.collabTab = btn.dataset.tab; render(); });
      });
      root.querySelector(".js-p-ver")?.addEventListener("change", ev => {
        state.activeVersion = Number(ev.target.value);
        render();
      });
      root.querySelector(".js-p-cmp-ver")?.addEventListener("change", ev => {
        state.compareVersion = Number(ev.target.value);
        render();
      });
      root.querySelector(".js-p-compare")?.addEventListener("click", () => {
        state.compareMode = !state.compareMode;
        render();
      });

      // Title, status, details updates
      root.querySelector(".js-p-title")?.addEventListener("change", async ev => {
        const val = ev.target.value.trim();
        if (!val) return;
        const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", { title: val });
        state.data.task = res.task;
        app.refreshTasks();
      });
      root.querySelector(".js-p-status")?.addEventListener("change", async ev => {
        const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", { status: ev.target.value });
        state.data.task = res.task;
        app.toast("Status updated.");
        app.refreshBootstrapAndTasks();
      });
      root.querySelector(".js-p-deadline")?.addEventListener("change", async ev => {
        const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", { deadline_at: ev.target.value || null });
        state.data.task = res.task;
        app.refreshTasks();
      });
      root.querySelector(".js-p-prio")?.addEventListener("change", async ev => {
        const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", { priority: ev.target.value });
        state.data.task = res.task;
        app.refreshTasks();
      });
      root.querySelectorAll(".js-p-assignee").forEach(cb => {
        cb.addEventListener("change", async () => {
          const ids = [...root.querySelectorAll(".js-p-assignee:checked")].map(x => Number(x.value));
          const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", { assignee_ids: ids });
          state.data.task = res.task;
          app.refreshTasks();
        });
      });
      root.querySelector(".js-p-price")?.addEventListener("change", async ev => {
        const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", { price_cents: Math.round(Number(ev.target.value || 0) * 100) });
        state.data.task = res.task;
      });
      root.querySelector(".js-p-pay")?.addEventListener("change", async ev => {
        const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", { editor_pay_cents: Math.round(Number(ev.target.value || 0) * 100) });
        state.data.task = res.task;
      });

      // Upload next version (V2+)
      const verInput = root.querySelector(".js-p-ver-file");
      root.querySelector(".js-p-upload-ver")?.addEventListener("click", () => verInput?.click());
      verInput?.addEventListener("change", async () => {
        const file = verInput.files?.[0];
        if (!file) return;
        app.toast(`Uploading ${file.name}…`);
        try {
          const uploaded = await app.uploadFile(file, { project_id: state.data.task.project_id, brand_id: state.data.task.brand_id, asset_scope: "task" });
          const res = await app.api(`/api/studio/tasks/${taskId}/versions`, "POST", { file_id: uploaded.file_id, notes: `Uploaded ${file.name}` });
          app.toast(`Uploaded V${res.version_num} — auto-submit timer armed.`);
          state.data = await app.api(`/api/studio/tasks/${taskId}`);
          state.activeVersion = res.version_num;
          app.refreshBootstrapAndTasks();
          render();
        } catch (err) {
          app.toast(err.message || "Upload failed");
        }
      });

      // Share Client Review Link Modal
      root.querySelector(".js-p-share")?.addEventListener("click", () => {
        app.openShareModal("task", taskId, state.data.task.title, async () => {
          state.data = await app.api(`/api/studio/tasks/${taskId}`);
          render();
        });
      });

      // Player controls
      root.querySelector(".js-p-play")?.addEventListener("click", () => {
        if (!video) return;
        if (video.paused) video.play().catch(() => {}); else video.pause();
      });
      root.querySelector(".js-p-step-back")?.addEventListener("click", () => {
        if (video) { video.pause(); video.currentTime = Math.max(0, video.currentTime - 1 / 30); }
      });
      root.querySelector(".js-p-step-fwd")?.addEventListener("click", () => {
        if (video) { video.pause(); video.currentTime = Math.min(video.duration || 0, video.currentTime + 1 / 30); }
      });
      root.querySelector(".js-p-mute")?.addEventListener("click", ev => {
        if (!video) return;
        video.muted = !video.muted;
        ev.currentTarget.textContent = video.muted ? "🔇" : "🔊";
      });
      root.querySelector(".js-p-speed")?.addEventListener("click", () => {
        const speeds = [0.5, 1, 1.25, 1.5, 2];
        state.playbackRate = speeds[(speeds.indexOf(state.playbackRate) + 1) % speeds.length];
        if (video) video.playbackRate = state.playbackRate;
        render();
      });
      root.querySelector(".js-p-fs")?.addEventListener("click", () => {
        const box = root.querySelector("#st-primary-box");
        if (box?.requestFullscreen) box.requestFullscreen().catch(() => {});
      });

      // Section range marker
      root.querySelector(".js-p-section")?.addEventListener("click", () => {
        const ms = currentMs();
        if (state.sectionStartMs == null) {
          state.sectionStartMs = ms;
          state.sectionEndMs = null;
          app.toast(`Section start set at ${fmtMs(ms)} — scrub and click Section again for end.`);
        } else if (state.sectionEndMs == null) {
          state.sectionEndMs = Math.max(ms, state.sectionStartMs + 1000);
          app.toast(`Section ${fmtMs(state.sectionStartMs)}–${fmtMs(state.sectionEndMs)} attached to comment.`);
        } else {
          state.sectionStartMs = null;
          state.sectionEndMs = null;
        }
        render();
      });

      // Draw controls
      root.querySelector(".js-p-draw-toggle")?.addEventListener("click", () => {
        if (video && !video.paused) video.pause();
        state.drawMode = !state.drawMode;
        render();
      });
      root.querySelectorAll(".js-draw-tool").forEach(b => b.addEventListener("click", () => { state.drawTool = b.dataset.tool; render(); }));
      root.querySelectorAll(".js-draw-color").forEach(b => b.addEventListener("click", () => { state.drawColor = b.dataset.color; render(); }));
      root.querySelector(".js-draw-clear")?.addEventListener("click", () => { state.draftShapes = []; render(); });
      root.querySelector(".js-draw-done")?.addEventListener("click", () => { state.drawMode = false; render(); root.querySelector(".js-cmt-input")?.focus(); });

      // Voice note recorder
      root.querySelector(".js-p-voice")?.addEventListener("click", async () => {
        if (state.recording && state.mediaRecorder) {
          state.mediaRecorder.stop();
          return;
        }
        if (!navigator.mediaDevices?.getUserMedia) {
          app.toast("Voice recording is not available in this browser context.");
          return;
        }
        try {
          const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
          const rec = new MediaRecorder(stream);
          const chunks = [];
          rec.ondataavailable = e => chunks.push(e.data);
          rec.onstop = async () => {
            stream.getTracks().forEach(t => t.stop());
            state.recording = false;
            const blob = new Blob(chunks, { type: "audio/webm" });
            const file = new File([blob], `voice-${Date.now()}.webm`, { type: "audio/webm" });
            const up = await app.uploadFile(file, { project_id: state.data.task.project_id, asset_scope: "voice" });
            state.voiceFileId = up.file_id;
            app.toast("Voice note attached — post comment to save.");
            render();
          };
          state.mediaRecorder = rec;
          state.recording = true;
          rec.start();
          render();
        } catch {
          app.toast("Microphone permission was denied.");
        }
      });

      root.querySelector(".js-p-focus-cmt")?.addEventListener("click", () => {
        state.collabTab = "comments";
        render();
        root.querySelector(".js-cmt-input")?.focus();
      });

      // Comments filter / visibility / post / click-to-seek
      root.querySelectorAll(".js-cf").forEach(b => b.addEventListener("click", () => { state.commentFilter = b.dataset.f; render(); }));
      root.querySelector(".js-c-search")?.addEventListener("input", ev => { state.commentSearch = ev.target.value; render(); });
      root.querySelectorAll(".js-vis-btn").forEach(b => b.addEventListener("click", () => { state.visibility = b.dataset.vis; render(); }));
      root.querySelectorAll(".js-cmt-item").forEach(el => {
        el.addEventListener("click", ev => {
          if (ev.target.closest("button, audio")) return;
          const ms = el.dataset.ms;
          if (ms !== "" && video) { video.currentTime = Number(ms) / 1000; video.pause(); }
          const c = state.data.comments.find(x => x.id === Number(el.dataset.cid));
          if (canvas) renderStrokes(canvas, c?.drawing || []);
        });
      });
      root.querySelectorAll(".js-cmt-resolve").forEach(btn => {
        btn.addEventListener("click", async ev => {
          ev.stopPropagation();
          const res = await app.api(`/api/studio/comments/${btn.dataset.cid}/resolve`, "PATCH", { resolved: btn.dataset.res === "1" });
          const idx = state.data.comments.findIndex(x => x.id === res.comment.id);
          if (idx >= 0) state.data.comments[idx] = res.comment;
          render();
        });
      });
      root.querySelector(".js-cmt-form")?.addEventListener("submit", async ev => {
        ev.preventDefault();
        const body = root.querySelector(".js-cmt-input")?.value.trim() || "";
        if (!body && !state.draftShapes.length && !state.voiceFileId) return;
        const payload = {
          body,
          visibility: state.visibility,
          version_num: state.activeVersion,
          timecode_start_ms: state.sectionStartMs != null ? state.sectionStartMs : (video ? currentMs() : null),
          timecode_end_ms: state.sectionEndMs,
          drawing: state.draftShapes.length ? state.draftShapes : null,
          voice_file_id: state.voiceFileId,
        };
        const res = await app.api(`/api/studio/tasks/${taskId}/comments`, "POST", payload);
        state.data.comments.push(res.comment);
        state.draftShapes = [];
        state.sectionStartMs = null;
        state.sectionEndMs = null;
        state.voiceFileId = null;
        state.drawMode = false;
        render();
        app.refreshTasks();
      });

      // Plan / Publish / Transcript saves
      root.querySelector(".js-save-plan")?.addEventListener("click", async () => {
        const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", {
          brief_md: root.querySelector(".js-plan-brief")?.value || "",
          script_md: root.querySelector(".js-plan-script")?.value || "",
        });
        state.data.task = res.task;
        app.toast("Brief & script saved.");
      });
      root.querySelector(".js-save-publish")?.addEventListener("click", async () => {
        const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", {
          posted_platform: root.querySelector(".js-pub-platform")?.value || "",
          posting_at: root.querySelector(".js-pub-date")?.value || null,
          caption_text: root.querySelector(".js-pub-caption")?.value || "",
          posted_url: root.querySelector(".js-pub-url")?.value || "",
        });
        state.data.task = res.task;
        app.toast("Publish details saved.");
        app.refreshTasks();
      });
      root.querySelector(".js-mark-posted")?.addEventListener("click", async () => {
        const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", {
          status: "posted",
          posted_platform: root.querySelector(".js-pub-platform")?.value || state.data.task.posted_platform,
          posting_at: root.querySelector(".js-pub-date")?.value || state.data.task.posting_at,
          posted_url: root.querySelector(".js-pub-url")?.value || state.data.task.posted_url,
        });
        state.data.task = res.task;
        app.toast("Marked as Posted & locked.");
        app.refreshBootstrapAndTasks();
        render();
      });
      root.querySelector(".js-save-transcript")?.addEventListener("click", async () => {
        const res = await app.api(`/api/studio/tasks/${taskId}`, "PATCH", {
          transcript_text: root.querySelector(".js-p-transcript")?.value || "",
        });
        state.data.task = res.task;
        app.toast("Notes saved.");
      });
    }

    function onKey(ev) {
      if (ev.key === "Escape") {
        closePlayer();
        return;
      }
      if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
      const video = root.querySelector("#st-video-main");
      if (!video) return;
      if (ev.code === "Space" || ev.key === "k") {
        ev.preventDefault();
        if (video.paused) video.play().catch(() => {}); else video.pause();
      } else if (ev.key === "j") {
        video.currentTime = Math.max(0, video.currentTime - 5);
      } else if (ev.key === "l") {
        video.currentTime = Math.min(video.duration || 0, video.currentTime + 5);
      } else if (ev.key === ",") {
        video.pause();
        video.currentTime = Math.max(0, video.currentTime - 1 / 30);
      } else if (ev.key === ".") {
        video.pause();
        video.currentTime = Math.min(video.duration || 0, video.currentTime + 1 / 30);
      }
    }

    document.addEventListener("keydown", onKey);
    activeCleanup = () => {
      document.removeEventListener("keydown", onKey);
      if (state.mediaRecorder) {
        try {
          if (state.mediaRecorder.state !== "inactive") state.mediaRecorder.stop();
          state.mediaRecorder.stream?.getTracks().forEach(t => t.stop());
        } catch {}
        state.mediaRecorder = null;
      }
      releaseMediaElements(root);
      root.innerHTML = "";
      const cleanUrl = new URL(window.location.href);
      cleanUrl.searchParams.delete("task");
      window.history.replaceState({}, "", cleanUrl.toString());
    };

    render();
  }

  function closePlayer() {
    if (activeCleanup) {
      const fn = activeCleanup;
      activeCleanup = null;
      fn();
    }
  }

  window.GDStudioPlayer = { openPlayer, closePlayer, renderStrokes, fmtMs };
})();

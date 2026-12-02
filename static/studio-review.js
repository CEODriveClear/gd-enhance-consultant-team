/* GD Studio — Zero-Login Client Video Review & Approval Portal (/review/<token>) */
(function () {
  "use strict";

  const root = document.getElementById("review-root");
  const token = window.location.pathname.replace(/^\/review\//, "").split("/")[0];

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function fmtMs(ms) {
    if (ms == null || isNaN(ms)) return "";
    const s = Math.max(0, Math.floor(Number(ms) / 1000));
    return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
  }

  let toastTimer = null;
  function toast(msg) {
    const el = document.getElementById("st-toast");
    if (!el) return;
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 3500);
  }

  function drawShapes(canvas, shapes) {
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (!Array.isArray(shapes)) return;
    const W = canvas.width, H = canvas.height;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (const sh of shapes) {
      ctx.strokeStyle = sh.color || "#f59e0b";
      ctx.lineWidth = Math.max(2.5, W * 0.006);
      if (sh.type === "rect") ctx.strokeRect(sh.x * W, sh.y * H, sh.w * W, sh.h * H);
      else if (sh.type === "path" && sh.points?.length > 1) {
        ctx.beginPath();
        ctx.moveTo(sh.points[0][0] * W, sh.points[0][1] * H);
        for (let i = 1; i < sh.points.length; i++) ctx.lineTo(sh.points[i][0] * W, sh.points[i][1] * H);
        ctx.stroke();
      }
    }
  }

  const state = {
    payload: null,
    activeIdx: 0,
    activeVersion: null,
    drawMode: false,
    draftShapes: [],
    sectionStartMs: null,
    sectionEndMs: null,
    reviewerName: localStorage.getItem("gd_client_name") || "",
    reviewerEmail: localStorage.getItem("gd_client_email") || "",
  };

  async function load() {
    const res = await fetch(`/api/public/review/${encodeURIComponent(token)}`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      root.innerHTML = `<div class="st-public-card"><h2>Review Link Unavailable</h2><p style="color:var(--ink-dim)">${esc(data.error || "This review link is invalid or expired.")}</p></div>`;
      return;
    }
    state.payload = data;
    const task = data.tasks[state.activeIdx] || data.tasks[0];
    if (task && !state.activeVersion) state.activeVersion = task.versions[0]?.version_num || 1;
    render();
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

  function render() {
    const { agency, share, tasks } = state.payload;
    const task = tasks[state.activeIdx] || tasks[0];
    const ver = task.versions.find(v => v.version_num === state.activeVersion) || task.versions[0];
    const isVideo = ver?.mime_type?.startsWith("video/");
    const durSec = Number(ver?.duration_sec || 0);
    const approved = ["approved", "planned", "posted"].includes(task.status);

    releaseMediaElements(root);
    root.innerHTML = `
      <header class="st-player-top">
        <div class="st-player-top-left">
          <span class="st-logo-mark">GD</span>
          <div class="st-player-crumb">
            <span>${esc(agency)} · Client Review</span>
            <strong>${esc(task.brand_name)} — ${esc(task.title)}</strong>
          </div>
          ${task.versions.length > 1 ? `<select class="st-ver-select js-r-ver">
            ${task.versions.map(v => `<option value="${v.version_num}" ${v.version_num === ver?.version_num ? "selected" : ""}>V${v.version_num}</option>`).join("")}
          </select>` : `<span class="st-ver-select" style="display:inline-grid;place-items:center">V${ver?.version_num || 1}</span>`}
        </div>
        <div class="st-approve-bar">
          ${ver?.download_url ? (task.can_download
            ? `<a class="st-pill-btn sm" href="${esc(ver.download_url)}">↓ Download Final</a>`
            : `<span class="st-pill-btn sm" style="opacity:.6;cursor:not-allowed" title="Approve this cut to unlock download">🔒 Download Locked</span>`) : ""}
          ${share.allow_approval ? (
            task.can_undo
              ? `<button type="button" class="st-pill-btn sm js-r-undo">↺ Undo ${approved ? "Approval" : "Revision Request"}</button>`
              : ""
          ) : ""}
          ${share.allow_approval && !approved ? `
            <button type="button" class="st-btn-revise js-r-revise">Request Revisions</button>
            <button type="button" class="st-btn-approve js-r-approve">✓ Approve Cut</button>
          ` : approved ? `<span class="st-platform-pill" style="padding:5px 12px;font-weight:700">✓ Approved</span>` : ""}
        </div>
      </header>

      <div class="st-player-body" style="height:calc(100vh - 54px)">
        ${tasks.length > 1 ? `<aside class="st-filmstrip">
          ${tasks.map((t, idx) => `<button type="button" class="st-film-item ${idx === state.activeIdx ? "active" : ""} js-r-pick" data-idx="${idx}" title="${esc(t.title)}">
            ${t.versions[0]?.stream_url && String(t.versions[0]?.mime_type || "").startsWith("image/") ? `<img src="${esc(t.versions[0].stream_url)}" alt="" loading="lazy" decoding="async">` : "🎬"}
            <span class="st-film-v">V${t.active_version_num || 1}</span>
          </button>`).join("")}
        </aside>` : ""}

        <section class="st-stage">
          <div class="st-stage-media">
            <div class="st-video-box">
              ${isVideo
                ? `<video id="r-video" src="${esc(ver.stream_url)}" controls playsinline preload="metadata"></video>`
                : ver?.stream_url
                  ? `<img class="st-stage-img" src="${esc(ver.stream_url)}" alt="${esc(task.title)}" decoding="async">`
                  : `<div style="padding:40px;color:var(--ink-muted)">No preview file attached.</div>`
              }
              <canvas id="r-canvas" class="st-draw-canvas ${state.drawMode ? "drawing" : ""}" width="640" height="360"></canvas>
            </div>
          </div>
          <div class="st-player-controls">
            <div class="st-ctrl-row">
              <div class="st-ctrl-group">
                <span class="st-timecode" id="r-tc">0:00 / ${esc(fmtMs(durSec * 1000) || "0:00")}</span>
              </div>
              <div class="st-ctrl-group">
                <button type="button" class="st-pill-btn sm ${state.sectionStartMs != null ? "active" : ""} js-r-section">|-| Section${state.sectionStartMs != null ? ` (${fmtMs(state.sectionStartMs)}${state.sectionEndMs != null ? "–" + fmtMs(state.sectionEndMs) : "…"})` : ""}</button>
                <button type="button" class="st-pill-btn sm ${state.drawMode ? "active" : ""} js-r-draw">✏ Draw on Frame${state.draftShapes.length ? ` (${state.draftShapes.length})` : ""}</button>
                ${state.draftShapes.length ? `<button type="button" class="st-pill-btn sm js-r-draw-clear">Clear</button>` : ""}
              </div>
            </div>
          </div>
        </section>

        <aside class="st-collab">
          <div class="st-collab-tabs"><strong style="font-size:13px">💬 Feedback (${task.comments.length})</strong></div>
          <div class="st-comments-list">
            ${task.comments.length ? task.comments.map(c => `<article class="st-comment-card client-vis js-r-cmt" data-ms="${c.timecode_start_ms != null ? c.timecode_start_ms : ""}" data-cid="${c.id}">
              <div class="st-comment-hdr">
                <strong>${esc(c.author_name || "Reviewer")}</strong>
                ${c.timecode_start_ms != null ? `<span class="st-tc-badge">${esc(fmtMs(c.timecode_start_ms))}${c.timecode_end_ms != null ? "–" + esc(fmtMs(c.timecode_end_ms)) : ""}</span>` : ""}
              </div>
              <div style="font-size:12.5px;white-space:pre-wrap">${esc(c.body)}</div>
              ${c.drawing ? `<small style="color:var(--warn)">✏ Click to view frame annotation</small>` : ""}
            </article>`).join("") : `<p style="color:var(--ink-muted);text-align:center;padding:28px 10px">Drop time-coded feedback below, or click <strong>Approve Cut</strong> above when ready.</p>`}
          </div>
          ${share.allow_comments ? `<form class="st-composer js-r-form">
            <div class="st-grid-2">
              <input name="author_name" required placeholder="Your name" value="${esc(state.reviewerName)}" style="background:var(--bg-input);border:1px solid var(--line);border-radius:7px;padding:6px 8px;font-size:12px">
              <input name="author_email" type="email" placeholder="Email (optional)" value="${esc(state.reviewerEmail)}" style="background:var(--bg-input);border:1px solid var(--line);border-radius:7px;padding:6px 8px;font-size:12px">
            </div>
            <textarea name="body" placeholder="Leave frame-accurate feedback…"></textarea>
            <button type="submit" class="st-pill-btn primary sm" style="align-self:flex-end">Post Feedback</button>
          </form>` : ""}
        </aside>
      </div>`;

    wire(task, ver);
  }

  function wire(task, ver) {
    const video = document.getElementById("r-video");
    const canvas = document.getElementById("r-canvas");
    const tcEl = document.getElementById("r-tc");
    const curMs = () => (video ? Math.round((video.currentTime || 0) * 1000) : 0);

    if (video) {
      video.addEventListener("timeupdate", () => {
        if (tcEl) tcEl.textContent = `${fmtMs(video.currentTime * 1000)} / ${fmtMs((video.duration || 0) * 1000)}`;
      });
    }
    if (canvas && state.draftShapes.length) drawShapes(canvas, state.draftShapes);
    if (canvas && state.drawMode) {
      let down = false, cur = null;
      const pt = ev => {
        const r = canvas.getBoundingClientRect();
        return [Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)), Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height))];
      };
      canvas.addEventListener("pointerdown", ev => {
        if (video && !video.paused) video.pause();
        down = true;
        cur = { type: "path", color: "#f59e0b", points: [pt(ev)] };
      });
      canvas.addEventListener("pointermove", ev => {
        if (!down || !cur) return;
        cur.points.push(pt(ev));
        drawShapes(canvas, [...state.draftShapes, cur]);
      });
      const end = () => {
        if (!down || !cur) return;
        down = false;
        state.draftShapes.push(cur);
        cur = null;
        drawShapes(canvas, state.draftShapes);
      };
      canvas.addEventListener("pointerup", end);
      canvas.addEventListener("pointerleave", end);
    }

    root.querySelectorAll(".js-r-pick").forEach(btn => btn.addEventListener("click", () => {
      state.activeIdx = Number(btn.dataset.idx);
      state.activeVersion = state.payload.tasks[state.activeIdx]?.versions[0]?.version_num || 1;
      state.draftShapes = [];
      render();
    }));
    root.querySelector(".js-r-ver")?.addEventListener("change", ev => { state.activeVersion = Number(ev.target.value); render(); });
    root.querySelector(".js-r-draw")?.addEventListener("click", () => { state.drawMode = !state.drawMode; render(); });
    root.querySelector(".js-r-draw-clear")?.addEventListener("click", () => { state.draftShapes = []; render(); });
    root.querySelector(".js-r-section")?.addEventListener("click", () => {
      const ms = curMs();
      if (state.sectionStartMs == null) { state.sectionStartMs = ms; state.sectionEndMs = null; }
      else if (state.sectionEndMs == null) { state.sectionEndMs = Math.max(ms, state.sectionStartMs + 1000); }
      else { state.sectionStartMs = null; state.sectionEndMs = null; }
      render();
    });
    root.querySelectorAll(".js-r-cmt").forEach(el => el.addEventListener("click", () => {
      if (video && el.dataset.ms !== "") { video.currentTime = Number(el.dataset.ms) / 1000; video.pause(); }
      const c = task.comments.find(x => x.id === Number(el.dataset.cid));
      if (canvas) drawShapes(canvas, c?.drawing || []);
    }));

    async function sendDecision(decision, note = "") {
      const name = state.reviewerName || prompt("Enter your name to confirm:") || "Client";
      state.reviewerName = name;
      localStorage.setItem("gd_client_name", name);
      const res = await fetch(`/api/public/review/${encodeURIComponent(token)}/decision`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task_id: task.id, decision, author_name: name, note }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) { toast(data.error || "Could not submit decision."); return; }
      toast(decision === "approve" ? "Cut approved! Downloads are now unlocked." : decision === "undo" ? "Decision undone." : "Revision request sent to the editing team.");
      await load();
    }

    root.querySelector(".js-r-approve")?.addEventListener("click", () => sendDecision("approve"));
    root.querySelector(".js-r-revise")?.addEventListener("click", () => {
      const note = prompt("Quick summary of requested changes (optional):") || "";
      sendDecision("request_revisions", note);
    });
    root.querySelector(".js-r-undo")?.addEventListener("click", () => sendDecision("undo"));

    root.querySelector(".js-r-form")?.addEventListener("submit", async ev => {
      ev.preventDefault();
      const fd = new FormData(ev.currentTarget);
      const authorName = String(fd.get("author_name") || "").trim();
      const authorEmail = String(fd.get("author_email") || "").trim();
      const body = String(fd.get("body") || "").trim();
      if (!authorName || (!body && !state.draftShapes.length)) return;
      state.reviewerName = authorName;
      state.reviewerEmail = authorEmail;
      localStorage.setItem("gd_client_name", authorName);
      localStorage.setItem("gd_client_email", authorEmail);
      const res = await fetch(`/api/public/review/${encodeURIComponent(token)}/comments`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          task_id: task.id,
          version_num: ver?.version_num || 1,
          author_name: authorName,
          author_email: authorEmail,
          body,
          timecode_start_ms: state.sectionStartMs != null ? state.sectionStartMs : (video ? curMs() : null),
          timecode_end_ms: state.sectionEndMs,
          drawing: state.draftShapes.length ? state.draftShapes : null,
        }),
      });
      if (!res.ok) { const e = await res.json().catch(() => ({})); toast(e.error || "Failed to post feedback."); return; }
      state.draftShapes = [];
      state.sectionStartMs = null;
      state.sectionEndMs = null;
      state.drawMode = false;
      toast("Feedback posted!");
      await load();
    });
  }

  load();
})();

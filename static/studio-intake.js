/* GD Studio — Zero-Login Client Video Request Intake Form (/intake/<token>) */
(function () {
  "use strict";
  const root = document.getElementById("intake-root");
  const token = window.location.pathname.replace(/^\/intake\//, "").split("/")[0];
  const esc = s => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

  async function init() {
    const res = await fetch(`/api/public/intake/${encodeURIComponent(token)}`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      root.innerHTML = `<div class="st-public-card"><h2>Intake Form Unavailable</h2><p style="color:var(--ink-dim)">${esc(data.error || "Link is not active.")}</p></div>`;
      return;
    }
    root.innerHTML = `<form class="st-public-card" id="intake-form">
      <div class="st-row"><span class="st-logo-mark">GD</span><div><div style="font-size:11.5px;color:var(--ink-muted)">${esc(data.agency)}</div><h2 style="margin:0;font-size:18px">${esc(data.brand.name)} · New Video Request</h2></div></div>
      <p style="margin:0;color:var(--ink-dim);font-size:13px">Submit a new edit request or shoot brief directly to our production pipeline.</p>
      <div class="st-grid-2">
        <div class="st-field"><label>Your Name</label><input name="requester_name" required placeholder="Jane Smith"></div>
        <div class="st-field"><label>Email</label><input name="requester_email" type="email" placeholder="jane@company.com"></div>
      </div>
      <div class="st-field"><label>Deliverable Title</label><input name="title" required placeholder="e.g. Spring Promo Reel — 45s"></div>
      ${data.projects?.length ? `<div class="st-field"><label>Project</label><select name="project_id">${data.projects.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</select></div>` : ""}
      <div class="st-field"><label>Target Deadline (optional)</label><input type="date" name="desired_deadline"></div>
      <div class="st-field"><label>Brief, Talking Points & Footage Links</label><textarea name="brief_md" rows="5" required placeholder="Describe the hook, CTA, and paste any raw footage or reference links…"></textarea></div>
      <p id="intake-err" style="color:#fca5a5;margin:0" hidden></p>
      <button type="submit" class="st-pill-btn primary" style="justify-content:center;height:38px">Submit Request</button>
    </form>`;

    document.getElementById("intake-form").addEventListener("submit", async ev => {
      ev.preventDefault();
      const fd = new FormData(ev.currentTarget);
      const errEl = document.getElementById("intake-err");
      errEl.hidden = true;
      const r = await fetch(`/api/public/intake/${encodeURIComponent(token)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          requester_name: fd.get("requester_name"),
          requester_email: fd.get("requester_email"),
          title: fd.get("title"),
          project_id: fd.get("project_id") ? Number(fd.get("project_id")) : null,
          desired_deadline: fd.get("desired_deadline") || "",
          brief_md: fd.get("brief_md"),
        }),
      });
      const out = await r.json().catch(() => ({}));
      if (!r.ok) { errEl.textContent = out.error || "Submission failed."; errEl.hidden = false; return; }
      root.innerHTML = `<div class="st-public-card">
        <h2>✓ Request Submitted</h2>
        <p style="color:var(--ink-dim)">Thank you! Your brief has been delivered to ${esc(data.agency)}’s production pipeline.</p>
      </div>`;
    });
  }
  init();
})();

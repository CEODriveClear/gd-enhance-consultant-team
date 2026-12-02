/* GD Studio — Editor & Supervisor Onboarding Invite Acceptance (/invite/<token>) */
(function () {
  "use strict";
  const root = document.getElementById("invite-root");
  const token = window.location.pathname.replace(/^\/invite\//, "").split("/")[0];
  const esc = s => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

  async function init() {
    const res = await fetch(`/api/public/invite/${encodeURIComponent(token)}`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      root.innerHTML = `<div class="st-public-card"><h2>Invite Unavailable</h2><p style="color:var(--ink-dim)">${esc(data.error || "This invite link is invalid or expired.")}</p></div>`;
      return;
    }
    root.innerHTML = `<form class="st-public-card" id="inv-accept-form">
      <div class="st-row"><span class="st-logo-mark">GD</span><div><div style="font-size:11.5px;color:var(--ink-muted)">${esc(data.agency)} · Production Portal</div><h2 style="margin:0;font-size:18px">Join as ${esc(data.role)}</h2></div></div>
      <p style="margin:0;color:var(--ink-dim);font-size:13px">Create your Studio login${data.sub_role ? ` (${esc(data.sub_role)})` : ""}. Your assigned brands, projects, and SOP boards will be ready immediately.</p>
      <div class="st-grid-2">
        <div class="st-field"><label>Full Name</label><input name="name" required value="${esc(data.name || "")}" placeholder="Alex Rivera"></div>
        <div class="st-field"><label>Username</label><input name="username" required pattern="[a-z0-9][a-z0-9._-]{1,39}" placeholder="alex.edit"></div>
      </div>
      <div class="st-grid-2">
        <div class="st-field"><label>Email</label><input name="email" type="email" value="${esc(data.email || "")}" placeholder="alex@studio.com"></div>
        <div class="st-field"><label>WhatsApp / Phone (optional)</label><input name="whatsapp_phone" placeholder="+1 555 0100"></div>
      </div>
      <div class="st-field"><label>Password (min 8 characters)</label><input name="password" type="password" minlength="8" required autocomplete="new-password"></div>
      <p id="inv-err" style="color:#fca5a5;margin:0" hidden></p>
      <button type="submit" class="st-pill-btn primary" style="justify-content:center;height:38px">Complete Onboarding</button>
    </form>`;

    document.getElementById("inv-accept-form").addEventListener("submit", async ev => {
      ev.preventDefault();
      const fd = new FormData(ev.currentTarget);
      const errEl = document.getElementById("inv-err");
      errEl.hidden = true;
      const r = await fetch(`/api/public/invite/${encodeURIComponent(token)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(fd.entries())),
      });
      const out = await r.json().catch(() => ({}));
      if (!r.ok) { errEl.textContent = out.error || "Could not complete onboarding."; errEl.hidden = false; return; }
      root.innerHTML = `<div class="st-public-card">
        <h2>✓ Welcome to ${esc(data.agency)} Studio!</h2>
        <p style="color:var(--ink-dim)">Your account <strong>@${esc(out.user.username)}</strong> is ready. Sign in to open your assigned production queue.</p>
        <a class="st-pill-btn primary" href="/login" style="justify-content:center;height:38px">Sign in to Studio →</a>
      </div>`;
    });
  }
  init();
})();

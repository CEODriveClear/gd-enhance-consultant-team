"use strict";

(() => {
  const MODE_KEY = "gd_color_mode";
  const MODES = [
    {id: "light", name: "Light", desc: "White surfaces with dark text. Best in bright rooms."},
    {id: "dark", name: "Dark", desc: "Neutral grey surfaces. Easier on the eyes at night."},
  ];

  function currentMode() {
    return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
  }

  function syncThemeControls() {
    const mode = currentMode();
    for (const card of $$(".theme-card")) card.setAttribute("aria-pressed", String(card.dataset.themeId === mode));
    const next = mode === "dark" ? "light" : "dark";
    for (const btn of $$("[data-theme-toggle]")) {
      btn.setAttribute("aria-label", "Switch to " + next + " mode");
      btn.title = "Switch to " + next + " mode";
    }
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = mode === "dark" ? "#111113" : "#f6f6f7";
  }

  function applyTheme(id) {
    const mode = id === "dark" ? "dark" : "light";
    const changed = currentMode() !== mode;
    document.documentElement.dataset.theme = mode;
    try { localStorage.setItem(MODE_KEY, mode); } catch {}
    syncThemeControls();
    if (changed) document.dispatchEvent(new CustomEvent("gd:theme", {detail: mode}));
  }

  syncThemeControls();
  document.addEventListener("click", event => {
    if (event.target.closest("[data-theme-toggle]")) applyTheme(currentMode() === "dark" ? "light" : "dark");
  });

  const dialog = $("#workspace-settings-dialog");
  if (!dialog) {
    window.GDSettings = {applyTheme, open: () => {}};
    return;
  }

  function setSettingsTab(tab) {
    for (const btn of $$(".settings-tabs button", dialog)) {
      btn.setAttribute("aria-selected", String(btn.dataset.settingsTab === tab));
    }
    for (const pane of $$("[data-settings-pane]", dialog)) {
      pane.hidden = pane.dataset.settingsPane !== tab;
    }
    if (tab === "team") void loadUsers();
    if (tab === "mailboxes") void loadMailboxes();
  }

  function renderThemes() {
    const grid = $("#settings-theme-grid");
    if (!grid) return;
    grid.replaceChildren(...MODES.map(t => {
      const btn = node("button", undefined, "theme-card");
      btn.type = "button";
      btn.dataset.themeId = t.id;
      const preview = node("span", undefined, "theme-preview theme-preview-" + t.id);
      preview.setAttribute("aria-hidden", "true");
      preview.append(node("span"), node("span"), node("span"));
      btn.append(preview, node("strong", t.name), node("small", t.desc, "hint"));
      btn.addEventListener("click", () => applyTheme(t.id));
      return btn;
    }));
    syncThemeControls();
  }

  async function loadUsers() {
    const tbody = $("#settings-users-rows");
    if (!tbody) return;
    try {
      const res = await api("/api/users");
      tbody.replaceChildren();
      if (!res.users.length) {
        const tr = node("tr");
        const td = node("td", "Only the workspace owner (admin) exists yet. Add reps below.", "hint");
        td.colSpan = 5;
        tr.append(td);
        tbody.append(tr);
        return;
      }
      for (const u of res.users) {
        const tr = node("tr");
        const actions = node("div", undefined, "actions");
        const toggleBtn = node("button", u.active ? "Deactivate" : "Activate", "secondary unibox-btn-xs");
        toggleBtn.type = "button";
        toggleBtn.addEventListener("click", () => run(toggleBtn, async () => {
          await api("/api/users/update", {id: u.id, active: !u.active});
          await loadUsers();
          flash(`Updated ${u.username}.`);
        }));
        const delBtn = node("button", "Remove", "secondary danger-text unibox-btn-xs");
        delBtn.type = "button";
        delBtn.addEventListener("click", () => run(delBtn, async () => {
          if (!confirm(`Remove team member ${u.name}?`)) return;
          await api("/api/users/delete", {id: u.id});
          await loadUsers();
          flash(`Removed ${u.name}.`);
        }));
        actions.append(toggleBtn, delBtn);
        for (const val of [u.name, u.username, u.role.toUpperCase(), u.active ? "Active" : "Disabled", actions]) {
          const td = node("td");
          if (val instanceof Node) td.append(val);
          else td.textContent = val;
          tr.append(td);
        }
        tbody.append(tr);
      }
    } catch (err) {
      flash(err.message, true);
    }
  }

  async function loadMailboxes() {
    const tbody = $("#settings-mailboxes-rows");
    const capEl = $("#settings-mailboxes-cap");
    if (!tbody) return;
    try {
      const res = await api("/api/mailboxes");
      if (capEl) capEl.textContent = `Total rotating daily capacity: ${(res.total_cap || 0).toLocaleString()} emails/day`;
      tbody.replaceChildren();
      if (!res.mailboxes.length) {
        const tr = node("tr");
        const td = node("td", "No rotating mailboxes configured yet. Add one below to rotate sends & warm up automatically.", "hint");
        td.colSpan = 5;
        tr.append(td);
        tbody.append(tr);
        return;
      }
      for (const mb of res.mailboxes) {
        const tr = node("tr");
        const dnsWrap = node("div", undefined, "dns-pills");
        const dns = mb.dns || {};
        for (const key of ["spf", "dkim", "dmarc", "mx"]) {
          dnsWrap.append(node("span", key.toUpperCase(), "dns-pill" + (dns[key] ? "" : " is-miss")));
        }
        const acts = node("div", undefined, "actions");
        const checkBtn = node("button", "Check DNS", "secondary unibox-btn-xs");
        checkBtn.type = "button";
        checkBtn.addEventListener("click", () => run(checkBtn, async () => {
          const out = await api("/api/mailboxes/check-dns", {id: mb.id});
          await loadMailboxes();
          flash(out.dns?.summary || "DNS checked.");
        }));
        const delBtn = node("button", "Delete", "secondary danger-text unibox-btn-xs");
        delBtn.type = "button";
        delBtn.addEventListener("click", () => run(delBtn, async () => {
          if (!confirm(`Delete sending mailbox ${mb.email}?`)) return;
          await api("/api/mailboxes/delete", {id: mb.id});
          await loadMailboxes();
          await refresh();
          flash(`Removed ${mb.email}.`);
        }));
        acts.append(checkBtn, delBtn);
        const capText = `${mb.sent_today}/${mb.effective_cap}` + (mb.warmup_enabled ? ` (warmup → ${mb.daily_cap})` : "");
        const nameCell = node("div");
        nameCell.append(node("span", mb.email + (mb.is_primary ? " (primary)" : "")));
        if (mb.healthy === false) {
          const warn = node("small", "Out of rotation: " + (mb.health_error || "sending failed") +
            " Save this mailbox again after fixing it.", "danger-text");
          warn.style.display = "block";
          nameCell.append(warn);
        }
        for (const val of [nameCell, mb.provider, capText, dnsWrap, acts]) {
          const td = node("td");
          if (val instanceof Node) td.append(val);
          else td.textContent = val;
          tr.append(td);
        }
        tbody.append(tr);
      }
    } catch (err) {
      flash(err.message, true);
    }
  }

  for (const btn of $$(".settings-tabs button", dialog)) {
    btn.addEventListener("click", () => setSettingsTab(btn.dataset.settingsTab));
  }

  listen($("#settings-user-form"), async e => {
    await api("/api/users/create", {
      name: e.name.value,
      username: e.username.value,
      email: e.email.value,
      role: e.role.value,
      password: e.password.value,
      ct_agent_id: e.ct_agent_id.value,
    });
    $("#settings-user-form").reset();
    await loadUsers();
    flash("Team member created. They can now sign in with their own credentials.");
  });

  listen($("#settings-mailbox-form"), async e => {
    const res = await api("/api/mailboxes/save", {
      email: e.email.value,
      password: e.password.value,
      from_name: e.from_name.value,
      smtp_host: e.smtp_host.value,
      smtp_port: Number(e.smtp_port.value || 465),
      imap_host: e.imap_host.value,
      imap_port: Number(e.imap_port.value || 993),
      daily_cap: Number(e.daily_cap.value || 100),
      warmup_enabled: e.warmup_enabled.checked,
      warmup_increment: Number(e.warmup_increment.value || 5),
      is_primary: e.is_primary.checked,
    });
    $("#settings-mailbox-form").reset();
    await loadMailboxes();
    await refresh();
    flash(`Mailbox connected & added to rotation. ${res.dns?.summary || ""}`);
  });

  function openSettings(tab = "appearance") {
    renderThemes();
    setSettingsTab(tab);
    if (!dialog.open) dialog.showModal();
  }

  $("#global-settings-toggle")?.addEventListener("click", () => openSettings("appearance"));
  $("#sidebar-settings")?.addEventListener("click", () => openSettings("appearance"));
  window.GDSettings = {applyTheme, open: openSettings};
})();

"use strict";
// Shows a "Refresh" prompt when a new version of the site has been deployed while this page
// was open. The server's /version changes whenever the files the browser loads change.
// The page never reloads by itself, so nothing being typed is lost.
(() => {
  const EVERY = 2 * 60 * 1000;   // regular check
  const MIN_GAP = 20 * 1000;     // extra checks when the tab comes back into view
  let loaded = "";
  let lastCheck = 0;
  let shown = false;

  async function version() {
    const response = await fetch("/version", {cache: "no-store", credentials: "same-origin"});
    if (!response.ok) return "";
    const data = await response.json();
    return typeof data.version === "string" ? data.version : "";
  }

  function show() {
    if (shown) return;
    shown = true;
    const bar = document.createElement("div");
    bar.className = "update-notice";
    bar.setAttribute("role", "status");
    const text = document.createElement("span");
    text.textContent = "A new version of the site is ready.";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "primary";
    button.textContent = "Refresh to update";
    button.addEventListener("click", () => location.reload());
    const later = document.createElement("button");
    later.type = "button";
    later.className = "update-notice-close";
    later.setAttribute("aria-label", "Dismiss until later");
    later.textContent = "×";
    later.addEventListener("click", () => {
      bar.remove();
      // Ask again in a while rather than never.
      setTimeout(() => { shown = false; check(true); }, 15 * 60 * 1000);
    });
    bar.append(text, button, later);
    document.body.append(bar);
  }

  async function check(force = false) {
    const now = Date.now();
    if (!force && now - lastCheck < MIN_GAP) return;
    lastCheck = now;
    try {
      const current = await version();
      if (!current) return;
      if (!loaded) loaded = current;
      else if (current !== loaded) show();
    } catch {
      // Offline or the server is restarting during a deploy: try again next time.
    }
  }

  check(true);
  setInterval(() => check(true), EVERY);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") check(); });
  addEventListener("focus", () => check());
})();

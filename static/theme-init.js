"use strict";
// Runs before the stylesheets paint so the saved light or dark mode never flashes the other one.
(() => {
  let mode = "light";
  try { if (localStorage.getItem("gd_color_mode") === "dark") mode = "dark"; } catch {}
  document.documentElement.dataset.theme = mode;
})();

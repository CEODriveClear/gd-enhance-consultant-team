"use strict";
// Dot grid behind the CRM. The resting dots are a CSS background on <html> (see app.css);
// this canvas only repaints the dots near the pointer, which swell, take the accent color
// and lean away from it. The loop stops as soon as the dots settle.
(() => {
  const root = document.documentElement;
  root.dataset.dots = "";
  const fine = matchMedia("(hover: hover) and (pointer: fine)");
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  if (!fine.matches || still.matches) return;

  const GAP = 22;        // must match background-size in app.css
  const RADIUS = 150;    // reach of the pointer, in CSS pixels
  const DOT = 1.15;      // resting dot radius
  const canvas = document.createElement("canvas");
  canvas.className = "dot-field";
  canvas.setAttribute("aria-hidden", "true");
  document.body.prepend(canvas);
  const ctx = canvas.getContext("2d");

  let colors = {};
  let target = null;     // pointer position
  let pos = null;        // eased position the dots follow
  let strength = 0;      // 0..1, fades in when the pointer arrives and out when it leaves
  let want = 0;
  let frame = 0;
  let dirty = null;      // area painted last frame, cleared before the next one

  function readColors() {
    const css = getComputedStyle(root);
    colors = {
      dot: css.getPropertyValue("--dot").trim() || "rgba(24,24,27,.13)",
      bg: css.getPropertyValue("--bg").trim() || "#f6f6f7",
      accent: css.getPropertyValue("--accent").trim() || "#2563eb",
    };
  }

  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(innerWidth * dpr);
    canvas.height = Math.round(innerHeight * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    dirty = null;
    schedule();
  }

  function draw() {
    if (dirty) ctx.clearRect(dirty.x, dirty.y, dirty.w, dirty.h);
    dirty = null;
    if (!pos || strength < 0.01) return;
    const reach = RADIUS + 8;
    const x0 = Math.max(0, Math.floor((pos.x - reach) / GAP));
    const x1 = Math.floor((pos.x + reach) / GAP);
    const y0 = Math.max(0, Math.floor((pos.y - reach) / GAP));
    const y1 = Math.floor((pos.y + reach) / GAP);
    for (let i = x0; i <= x1; i++) {
      for (let j = y0; j <= y1; j++) {
        const cx = i * GAP + GAP / 2;
        const cy = j * GAP + GAP / 2;
        const dx = cx - pos.x;
        const dy = cy - pos.y;
        const dist = Math.hypot(dx, dy);
        if (dist >= RADIUS) continue;
        const t = 1 - dist / RADIUS;
        const e = t * t * (3 - 2 * t) * strength;
        const push = e * 5 / (dist || 1);
        const x = cx + dx * push;
        const y = cy + dy * push;
        // Cover the resting CSS dot, then draw the moved one on top.
        ctx.globalAlpha = 1;
        ctx.fillStyle = colors.bg;
        ctx.beginPath();
        ctx.arc(cx, cy, DOT + 0.9, 0, Math.PI * 2);
        ctx.fill();
        const r = DOT + e * 1.6;
        ctx.fillStyle = colors.dot;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
        ctx.globalAlpha = Math.min(1, e * 1.15);
        ctx.fillStyle = colors.accent;
        ctx.fill();
      }
    }
    ctx.globalAlpha = 1;
    dirty = {x: pos.x - reach - GAP, y: pos.y - reach - GAP, w: 2 * (reach + GAP), h: 2 * (reach + GAP)};
  }

  function tick() {
    frame = 0;
    if (target) {
      if (!pos) pos = {...target};
      pos.x += (target.x - pos.x) * 0.22;
      pos.y += (target.y - pos.y) * 0.22;
    }
    strength += (want - strength) * 0.12;
    draw();
    const moving = target && pos && Math.hypot(target.x - pos.x, target.y - pos.y) > 0.3;
    if (moving || Math.abs(want - strength) > 0.01) schedule();
    else if (want === 0) { strength = 0; draw(); }
  }

  function schedule() {
    if (!frame) frame = requestAnimationFrame(tick);
  }

  addEventListener("pointermove", event => {
    if (event.pointerType !== "mouse") return;
    target = {x: event.clientX, y: event.clientY};
    want = 1;
    schedule();
  }, {passive: true});
  document.addEventListener("pointerleave", () => { want = 0; schedule(); });
  addEventListener("blur", () => { want = 0; schedule(); });
  addEventListener("resize", resize);
  document.addEventListener("gd:theme", () => { readColors(); dirty = {x: 0, y: 0, w: innerWidth, h: innerHeight}; schedule(); });
  still.addEventListener?.("change", () => { if (still.matches) { want = 0; strength = 0; canvas.remove(); } });

  readColors();
  resize();
})();

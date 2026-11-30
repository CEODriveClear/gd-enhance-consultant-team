"use strict";

const RING = 2 * Math.PI * 52;
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
let paintedMission = false;
let countFrame = 0;
let particleFrame = 0;

function money(cents, digits = true) {
  const value = Math.trunc(Number(cents) || 0);
  const negative = value < 0;
  const absolute = Math.abs(value);
  const dollars = Math.floor(absolute / 100).toLocaleString("en-US");
  const remainder = String(absolute % 100).padStart(2, "0");
  return `${negative ? "−" : ""}$${dollars}${digits ? "." + remainder : ""}`;
}

function centsFromInput(value) {
  const cleaned = value.replace(/[$,\s]/g, "");
  if (!/^\d{1,9}(\.\d{1,2})?$/.test(cleaned)) throw Error("Enter a dollar amount with up to two decimals.");
  const [dollars, fraction = ""] = cleaned.split(".");
  return Number(dollars) * 100 + Number((fraction + "00").slice(0, 2));
}

function inputFromCents(cents) {
  if (cents == null) return "";
  const absolute = Math.abs(Math.trunc(cents));
  const remainder = absolute % 100;
  return remainder ? `${Math.floor(absolute / 100)}.${String(remainder).padStart(2, "0")}` : String(Math.floor(absolute / 100));
}

function formatDay(iso) {
  const [year, month, day] = iso.split("-").map(Number);
  return new Intl.DateTimeFormat("en-US", {month: "short", day: "numeric", year: "numeric", timeZone: "UTC"})
    .format(new Date(Date.UTC(year, month - 1, day)));
}

function animateFigure(element, cents, digits) {
  cancelAnimationFrame(countFrame);
  if (reducedMotion) {
    element.textContent = money(cents, digits);
    return;
  }
  const started = performance.now();
  const tick = now => {
    const progress = Math.min(1, (now - started) / 1300);
    const eased = 1 - (1 - progress) ** 3;
    element.textContent = money(Math.round(cents * eased), digits);
    if (progress < 1) countFrame = requestAnimationFrame(tick);
  };
  countFrame = requestAnimationFrame(tick);
}

function renderMission(animate) {
  const mission = state?.mission;
  if (!mission || $("#mission").hidden) return;
  const goalDigits = mission.target_cents % 100 !== 0;
  if (animate) animateFigure($("#mission-title"), mission.target_cents, goalDigits);
  else {
    cancelAnimationFrame(countFrame);
    $("#mission-title").textContent = money(mission.target_cents, goalDigits);
  }
  $("#mission-window").textContent = `${mission.day_count} day${mission.day_count === 1 ? "" : "s"}`;
  const ratio = mission.target_cents ? Math.max(0, Math.min(1, mission.revenue_cents / mission.target_cents)) : 0;
  const arc = $("#goal-arc");
  arc.style.strokeDasharray = RING.toFixed(2);
  arc.style.strokeDashoffset = (RING * (1 - ratio)).toFixed(2);
  $("#goal-percent").textContent = `${Math.round(ratio * 100)}%`;
  $("#goal-bar").style.width = `${ratio * 100}%`;
  $("#mission-revenue").textContent = money(mission.revenue_cents, true);
  $("#mission-remaining").textContent = String(mission.remaining_days);
  $("#mission-needed").textContent = mission.pace_needed_cents ? money(mission.pace_needed_cents, true) : mission.revenue_cents >= mission.target_cents ? "Goal met" : "—";
  $("#mission-actual").textContent = mission.pace_actual_cents == null ? "—" : money(mission.pace_actual_cents, true);
  const dayNumber = mission.phase === "scheduled" ? 0 : Math.min(mission.day_count, mission.elapsed_days + (mission.phase === "complete" ? 0 : 1));
  $("#mission-phase").textContent = mission.phase === "scheduled"
    ? `Starts ${formatDay(mission.start_date)}`
    : mission.phase === "complete"
      ? "Window complete"
      : `Day ${Math.max(dayNumber, 1)} of ${mission.day_count}`;
  $("#mission-kicker").textContent = `${state.business} · ends ${formatDay(mission.end_date)}`;
  const source = {
    none: "No USD payments recorded. Enter a figure if this revenue lives outside the CRM.",
    payments: `From ${mission.payment_count.toLocaleString()} recorded USD payment${mission.payment_count === 1 ? "" : "s"}.`,
    manual: "Entered manually. Switch back to recorded payments anytime.",
  }[mission.revenue_source];
  const other = mission.other_payment_count
    ? ` ${mission.other_payment_count.toLocaleString()} payment${mission.other_payment_count === 1 ? "" : "s"} in other currencies ${mission.other_payment_count === 1 ? "is" : "are"} not included.`
    : "";
  const won = mission.won
    ? ` ${mission.won.toLocaleString()} prospect${mission.won === 1 ? "" : "s"} marked won. That stage is not added to revenue.`
    : "";
  $("#mission-source").textContent = source + other;
  const pace = mission.phase === "scheduled"
    ? `${mission.day_count} days on the clock once ${formatDay(mission.start_date)} arrives.`
    : mission.elapsed_days === 0
      ? "Actual pace appears after the first day."
      : mission.phase === "complete"
        ? `The window ended ${formatDay(mission.end_date)}.`
        : `Through ${formatDay(mission.today)} in ${mission.timezone}.`;
  $("#mission-note").textContent = pace + won;
  const ahead = mission.pace_actual_cents != null && mission.pace_needed_cents != null && mission.revenue_cents < mission.target_cents;
  $("#mission-actual").classList.toggle("is-ahead", ahead && mission.pace_actual_cents >= mission.pace_needed_cents);
  $("#mission-actual").classList.toggle("is-behind", ahead && mission.pace_actual_cents < mission.pace_needed_cents);
}

function kpi(label, value) {
  const card = node("article", undefined, "map-kpi");
  card.append(node("span", label), node("strong", value));
  return card;
}

async function renderMissionMap() {
  if ($("#mission").hidden || state?.mode === "locked") return;
  const svg = $("#mission-svg");
  try {
    await GDMap.mountAtlas(svg);
    const data = await GDMap.territoryData({list_id: 0, q: "", niche: "", called: "", stage: ""}, false);
    GDMap.paintMap(svg, data, {});
    const countries = data.regions.filter(region => region.country === "CA").reduce((sum, region) => sum + region.total, 0);
    $("#mission-kpis").replaceChildren(
      kpi("On the map", data.located.toLocaleString()),
      kpi("Areas", data.regions.length.toLocaleString()),
      kpi("Canada", countries.toLocaleString()),
    );
  } catch (error) {
    $("#mission-kpis").replaceChildren(kpi("Map", error.message));
  }
}

function openGoalSettings() {
  const mission = state?.mission;
  if (!mission) return;
  const form = $("#mission-form");
  form.elements.target.value = inputFromCents(mission.target_cents);
  form.elements.days.value = mission.day_count;
  form.elements.start.value = mission.start_date;
  form.elements.mode.value = mission.revenue_mode;
  form.elements.manual.value = inputFromCents(mission.manual_cents ?? mission.revenue_cents);
  $("#manual-revenue").hidden = mission.revenue_mode !== "manual";
  $("#mission-form-error").hidden = true;
  $("#mission-settings").showModal();
}

function startParticles() {
  const canvas = $("#mission-particles");
  if (reducedMotion || canvas.dataset.live === "1") return;
  canvas.dataset.live = "1";
  const context = canvas.getContext("2d");
  const dots = Array.from({length: 42}, () => ({
    x: Math.random(), y: Math.random(), r: 0.6 + Math.random() * 1.6,
    v: 0.00008 + Math.random() * 0.00018, a: 0.15 + Math.random() * 0.35,
  }));
  const draw = () => {
    particleFrame = requestAnimationFrame(draw);
    if (document.hidden || $("#mission").hidden) return;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    context.clearRect(0, 0, width, height);
    for (const dot of dots) {
      dot.y -= dot.v;
      if (dot.y < 0) dot.y = 1;
      context.beginPath();
      context.fillStyle = `rgba(214, 196, 255, ${dot.a})`;
      context.arc(dot.x * width, dot.y * height, dot.r, 0, Math.PI * 2);
      context.fill();
    }
  };
  particleFrame = requestAnimationFrame(draw);
}

GDMap.bindMap($("#mission-svg"), {
  move(path, event) {
    const cached = territoryCache.get(JSON.stringify({list_id: 0, q: "", niche: "", called: "", stage: ""}));
    const info = cached?.regions?.find(region => region.id === path.dataset.id);
    const total = info?.total || 0;
    placeTooltip(event, path.dataset.name, total ? `${total.toLocaleString()} prospects` : "No prospects yet");
  },
  select(id) { location.hash = "territory/" + id; },
});

for (const button of $$(".js-goal-settings")) button.addEventListener("click", openGoalSettings);
$("#mission-settings-close").addEventListener("click", () => $("#mission-settings").close());
$("#mission-form").elements.mode.addEventListener("change", event => {
  $("#manual-revenue").hidden = event.target.value !== "manual";
});
$("#mission-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const error = $("#mission-form-error");
  error.hidden = true;
  const button = event.submitter;
  button.disabled = true;
  try {
    const manual = form.elements.mode.value === "manual" ? centsFromInput(form.elements.manual.value) : 0;
    state.mission = await api("/api/mission", {
      target_cents: centsFromInput(form.elements.target.value),
      day_count: Number.parseInt(form.elements.days.value, 10),
      start_date: form.elements.start.value,
      revenue_mode: form.elements.mode.value,
      manual_cents: manual,
    });
    $("#mission-settings").close();
    renderMission(true);
  } catch (failure) {
    error.textContent = failure.message;
    error.hidden = false;
  } finally {
    button.disabled = false;
  }
});

document.addEventListener("gd:navigate", event => {
  if (event.detail !== "mission") {
    tooltip.hidden = true;
    return;
  }
  const firstPaint = !paintedMission;
  paintedMission = true;
  renderMission(firstPaint);
  void renderMissionMap();
  startParticles();
});
document.addEventListener("gd:refresh", () => {
  if ($("#mission").hidden) return;
  renderMission(false);
  void renderMissionMap();
});

if (typeof state !== "undefined" && state?.mode !== "locked" && !$("#mission").hidden) {
  paintedMission = false;
  renderMission(true);
  void renderMissionMap();
  startParticles();
}

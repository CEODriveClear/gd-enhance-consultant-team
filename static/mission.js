"use strict";

const RING = 2 * Math.PI * 52;
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
let paintedMission = false;
let countFrame = 0;
const missionFilters = {list_id: 0, q: "", niche: "", called: "", stage: ""};
let missionMapRequest = 0;
let missionCity = null;
const tooltip = $("#map-tooltip");
let tooltipTitle = "";
let tooltipDetail = "";
let tooltipWidth = 0;
let tooltipHeight = 0;
let territoryCache = null;
let pendingTerritory = null;

// Prospect totals by city/region for the globe (one cached request at a time).
async function territoryData(filters) {
  const key = JSON.stringify(filters);
  if (territoryCache?.key === key) return territoryCache.data;
  if (pendingTerritory?.key === key) return pendingTerritory.promise;
  const promise = api("/api/territory", filters).then(data => {
    if (pendingTerritory?.promise === promise) territoryCache = {key, data};
    return data;
  }).finally(() => {
    if (pendingTerritory?.promise === promise) pendingTerritory = null;
  });
  pendingTerritory = {key, promise};
  return promise;
}

function invalidateTerritoryData() {
  territoryCache = null;
  pendingTerritory = null;
}

function placeTooltip(event, title, detail) {
  tooltip.hidden = false;
  if (title !== tooltipTitle || detail !== tooltipDetail) {
    tooltip.replaceChildren(node("strong", title), node("span", detail));
    tooltipTitle = title;
    tooltipDetail = detail;
    tooltipWidth = tooltip.offsetWidth;
    tooltipHeight = tooltip.offsetHeight;
  }
  const pad = 14;
  let x = event.clientX + 16;
  let y = event.clientY + 16;
  if (x + tooltipWidth > window.innerWidth - pad) x = event.clientX - tooltipWidth - 12;
  if (y + tooltipHeight > window.innerHeight - pad) y = event.clientY - tooltipHeight - 12;
  tooltip.style.transform = `translate(${Math.max(pad, x)}px, ${Math.max(pad, y)}px)`;
}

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

const missionDayFmt = new Intl.DateTimeFormat("en-US", {month: "short", day: "numeric", year: "numeric", timeZone: "UTC"});
function formatDay(iso) {
  const [year, month, day] = iso.split("-").map(Number);
  return missionDayFmt.format(new Date(Date.UTC(year, month - 1, day)));
}

function animateFigure(element, cents, digits) {
  cancelAnimationFrame(countFrame);
  if (reducedMotion) {
    element.textContent = money(cents, digits);
    return;
  }
  const started = performance.now();
  const tick = now => {
    const progress = Math.min(1, (now - started) / 600);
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
  const goal = money(mission.target_cents, goalDigits);
  const amountWidth = [...goal].reduce((width, character) => width + (/[,.]/.test(character) ? .27 : .59), .16);
  $(".mission-figure").style.setProperty("--amount-width", amountWidth.toFixed(2));
  if (animate) animateFigure($("#mission-title"), mission.target_cents, goalDigits);
  else {
    cancelAnimationFrame(countFrame);
    $("#mission-title").textContent = goal;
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
    none: "No USD payments recorded yet.",
    payments: `From ${mission.payment_count.toLocaleString()} recorded USD payment${mission.payment_count === 1 ? "" : "s"}.`,
    manual: "Manually recorded revenue.",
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

function missionCityKey(city) {
  return city ? city.region + ":" + city.city : "";
}

function selectMissionCity(city) {
  missionCity = city;
  tooltip.hidden = true;
  const locationCard = $("#mission-location");
  locationCard.hidden = !city;
  if (city) {
    const isArea = city.scope === "region" || city.scope === "country" || !city.region;
    const region = city.region ? city.region.split("-").at(-1) : "";
    $("#mission-location-name").textContent = isArea ? city.city : `${city.city}, ${region}`;
    $("#mission-location-count").textContent = `${city.total.toLocaleString()} ${city.total === 1 ? "prospect" : "prospects"}`;
  }
  for (const button of $$("#mission-hotspots button")) {
    button.setAttribute("aria-pressed", String(button.dataset.city === missionCityKey(city)));
  }
}

function showGlobeError(error) {
  const message = $("#mission-globe-error");
  message.textContent = error.message;
  message.hidden = false;
}

function mountMissionGlobe() {
  try {
    return GDMissionGlobe.mount($("#mission-globe"), {
      onSelect: selectMissionCity,
      onHover(city, event) {
        if (!city || !event) {
          tooltip.hidden = true;
          return;
        }
        placeTooltip(event, city.city, `${city.total.toLocaleString()} ${city.total === 1 ? "prospect" : "prospects"}`);
      },
      onSpin(spinning) { $("#mission-spin").setAttribute("aria-pressed", String(spinning)); },
      onError: showGlobeError,
    });
  } catch (error) {
    showGlobeError(error);
    for (const button of $$(".mission-globe-controls button")) button.disabled = true;
    return null;
  }
}

const missionGlobe = mountMissionGlobe();

$("#mission-spin").addEventListener("click", () => missionGlobe.toggleSpin());
$("#mission-zoom-in").addEventListener("click", () => missionGlobe.zoom(1));
$("#mission-zoom-out").addEventListener("click", () => missionGlobe.zoom(-1));
$("#mission-globe-reset").addEventListener("click", () => missionGlobe.reset());

$("#mission-location-dial")?.addEventListener("click", () => {
  if (!missionCity) return;
  const crit = {called: "uncalled", filters: {}};
  if (missionCity.region) crit.filters.region = [missionCity.region];
  if (missionCity.city && (!missionCity.scope || missionCity.scope === "city")) crit.q = missionCity.city;
  window.GDPowerDialer?.startFromCriteria(`${missionCity.city} Prospects`, crit);
});

$("#mission-location-campaign")?.addEventListener("click", () => {
  if (!missionCity) return;
  location.hash = "campaigns/assistant";
  window.setTimeout(() => {
    document.dispatchEvent(new CustomEvent("gd:studio-region", {
      detail: {region: missionCity.region || "", city: (!missionCity.scope || missionCity.scope === "city") ? (missionCity.city || "") : ""},
    }));
  }, 80);
});

async function renderMissionMap() {
  if ($("#mission").hidden || state?.mode === "locked") return;
  const token = ++missionMapRequest;
  const coverage = $("#mission-coverage");
  // Navigation and the initial state refresh can request the same map together.
  await Promise.resolve();
  if (token !== missionMapRequest || $("#mission").hidden) return;
  try {
    const data = await territoryData(missionFilters);
    if (token !== missionMapRequest || $("#mission").hidden) return;
    const cities = data.cities.filter(city => Number.isFinite(city.lon) && Number.isFinite(city.lat));
    const plotted = cities.reduce((sum, city) => sum + city.total, 0);
    $("#mission-kpis").replaceChildren(
      kpi("Prospects", data.total.toLocaleString()),
      kpi("Plotted", plotted.toLocaleString()),
      kpi("Areas", data.regions.length.toLocaleString()),
    );
    missionGlobe?.setData({cities});
    const realCities = cities.filter(city => !city.scope || city.scope === "city");
    const hotspotSource = realCities.length ? realCities : cities;
    const hotspots = $("#mission-hotspots");
    hotspots.replaceChildren(...hotspotSource.slice(0, 4).map(city => {
      const button = node("button", city.city);
      button.type = "button";
      button.dataset.city = missionCityKey(city);
      button.append(node("span", city.total.toLocaleString()));
      button.addEventListener("click", () => {
        selectMissionCity(city);
        missionGlobe?.focus(city.lon, city.lat);
      });
      return button;
    }));
    hotspots.hidden = hotspotSource.length === 0;
    selectMissionCity(cities.find(city => missionCityKey(city) === missionCityKey(missionCity)) || null);
    const areaFallbackTotal = cities
      .filter(city => city.scope === "region" || city.scope === "country")
      .reduce((sum, city) => sum + city.total, 0);
    const remaining = Math.max(0, data.total - plotted);
    if (cities.length) {
      const parts = [
        realCities.length
          ? `${realCities.length.toLocaleString()} ${realCities.length === 1 ? "city" : "cities"} plotted`
          : `${cities.length.toLocaleString()} ${cities.length === 1 ? "area" : "areas"} plotted`,
      ];
      if (realCities.length && areaFallbackTotal) {
        parts.push(`${areaFallbackTotal.toLocaleString()} via area center`);
      }
      if (remaining) {
        parts.push(`${remaining.toLocaleString()} without location data`);
      }
      coverage.textContent = parts.join(" · ");
    } else {
      coverage.textContent = data.total
        ? "No prospects have a location we can plot."
        : "Add prospects with locations to plot them on the globe.";
    }
  } catch (error) {
    if (token === missionMapRequest) coverage.textContent = error.message;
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
  const active = event.detail === "mission";
  missionGlobe?.setActive(active);
  if (!active) {
    cancelAnimationFrame(countFrame);
    missionMapRequest += 1;
    tooltip.hidden = true;
    $("#mission-hotspots")?.replaceChildren();
    $("#mission-kpis")?.replaceChildren();
    return;
  }
  renderMission(!paintedMission);
  paintedMission = true;
  void renderMissionMap();
});
document.addEventListener("gd:refresh", () => {
  invalidateTerritoryData();
  if ($("#mission").hidden) return;
  renderMission(false);
  void renderMissionMap();
});

if (state?.mode !== "locked" && !$("#mission").hidden) {
  paintedMission = true;
  missionGlobe?.setActive(true);
  renderMission(true);
  void renderMissionMap();
}
document.addEventListener("gd:prospect-updated", invalidateTerritoryData);

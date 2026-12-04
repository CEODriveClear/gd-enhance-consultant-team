"use strict";

const STAGE_LABELS = {
  new: "New", attempted: "Attempted", engaged: "Engaged", qualified: "Qualified",
  booked: "Booked", won: "Won", lost: "Closed", bad_email: "Bad email",
};
const CALL_LABELS = {
  connected: "Connected", voicemail: "Left voicemail", no_answer: "No answer",
  callback: "Callback requested", wrong_number: "Wrong number",
};
const SVG_NS = "http://www.w3.org/2000/svg";
const tooltip = $("#map-tooltip");
let atlasPromise;
const territoryCache = new Map();
const pendingTerritories = new Map();
let selectedRegion = "";
let prospectAfter = [0];
let territoryToken = 0;
let territorySearchTimer;
let focusTerritoryHeading = false;
let territoryPageFetch;
let lastTerritoryPaint;
let tooltipTitle = "";
let tooltipDetail = "";
let tooltipWidth = 0;
let tooltipHeight = 0;

function loadAtlas() {
  atlasPromise ??= fetch("/territory-atlas.json").then(response => {
    if (!response.ok) {
      atlasPromise = undefined;
      throw Error("The map failed to load.");
    }
    return response.json();
  }).catch(error => {
    atlasPromise = undefined;
    throw error;
  });
  return atlasPromise;
}

function mixColor(count, max) {
  if (!count || !max) return "#171a36";
  const t = Math.pow(count / max, 0.56);
  const stops = [[43, 42, 83], [64, 64, 135], [104, 88, 186], [151, 123, 230]];
  const scaled = t * (stops.length - 1);
  const index = Math.min(stops.length - 2, Math.floor(scaled));
  const local = scaled - index;
  const channel = position => Math.round(stops[index][position] + (stops[index + 1][position] - stops[index][position]) * local);
  return `rgb(${channel(0)} ${channel(1)} ${channel(2)})`;
}

const atlasMounts = new WeakMap();

function markerGradient(id, color) {
  const gradient = document.createElementNS(SVG_NS, "radialGradient");
  gradient.id = id;
  for (const [offset, opacity] of [[0, .96], [.54, .82], [.68, .25], [1, 0]]) {
    const stop = document.createElementNS(SVG_NS, "stop");
    stop.setAttribute("offset", offset);
    stop.setAttribute("stop-color", color);
    stop.setAttribute("stop-opacity", opacity);
    gradient.append(stop);
  }
  return gradient;
}

function mountAtlas(svg) {
  if (!atlasMounts.has(svg)) atlasMounts.set(svg, loadAtlas().then(atlas => {
    svg.setAttribute("viewBox", atlas.viewBox.join(" "));
    svg.replaceChildren();
    const shapes = document.createElementNS(SVG_NS, "g");
    shapes.dataset.layer = "shapes";
    const dots = document.createElementNS(SVG_NS, "g");
    dots.dataset.layer = "dots";
    for (const region of atlas.regions) {
      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("d", region.d);
      path.dataset.id = region.id;
      path.dataset.name = region.name;
      path.dataset.country = region.country;
      shapes.append(path);
    }
    const defs = document.createElementNS(SVG_NS, "defs");
    defs.append(markerGradient("territory-dot-glow", "#9ce9d7"), markerGradient("territory-dot-active", "#dafff1"));
    svg.append(defs, shapes, dots);
    for (const id of ["US-AK", "US-HI", "US-PR"]) {
      const path = shapes.querySelector(`[data-id="${id}"]`);
      if (!path) continue;
      const box = path.getBBox();
      const caption = document.createElementNS(SVG_NS, "text");
      caption.setAttribute("x", box.x + box.width / 2);
      caption.setAttribute("y", Math.min(atlas.viewBox[3] - 8, box.y + box.height + 16));
      caption.setAttribute("text-anchor", "middle");
      caption.dataset.caption = id;
      caption.textContent = path.dataset.name;
      svg.append(caption);
    }
    return atlas;
  }).catch(error => {
    atlasMounts.delete(svg);
    throw error;
  }));
  return atlasMounts.get(svg);
}

function paintMap(svg, data, options = {}) {
  const counts = new Map((data?.regions || []).map(region => [region.id, region]));
  const max = Math.max(0, ...[...counts.values()].map(region => region.total));
  for (const path of svg.querySelectorAll("path")) {
    const info = counts.get(path.dataset.id);
    const total = info?.total || 0;
    path.style.fill = mixColor(total, max);
    path.classList.toggle("is-selected", options.selected === path.dataset.id);
    path.classList.toggle("has-prospects", total > 0);
    const called = info?.called || 0;
    const prospectWord = total === 1 ? "prospect" : "prospects";
    path.setAttribute("aria-label", `${path.dataset.name}, ${total.toLocaleString()} ${prospectWord}, ${called.toLocaleString()} called`);
  }
  const dots = svg.querySelector('[data-layer="dots"]');
  const markers = document.createDocumentFragment();
  let drawn = 0;
  for (const city of data?.cities || []) {
    if (city.x == null || city.scope === "region" || city.scope === "country") continue;
    if (options.region && city.region !== options.region) continue;
    if (drawn >= 500) break;
    drawn += 1;
    const dot = document.createElementNS(SVG_NS, "circle");
    const scale = Math.min(5.5, 1.6 + Math.log2(city.total + 1) * 0.62);
    dot.setAttribute("cx", city.x);
    dot.setAttribute("cy", city.y);
    dot.setAttribute("r", (scale + 2).toFixed(2));
    dot.dataset.region = city.region;
    dot.dataset.city = city.city;
    dot.dataset.total = String(city.total);
    dot.classList.toggle("is-selected", city.city.toLowerCase() === options.query?.toLowerCase());
    markers.append(dot);
  }
  dots.replaceChildren(markers);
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

function bindMap(svg, handlers) {
  if (svg.dataset.bound === "1") return;
  svg.dataset.bound = "1";
  svg.addEventListener("pointermove", event => {
    const path = event.target.closest("path");
    const dot = event.target.closest("circle");
    if (dot) {
      placeTooltip(event, dot.dataset.city, `${Number(dot.dataset.total).toLocaleString()} prospects`);
      return;
    }
    if (!path) {
      tooltip.hidden = true;
      return;
    }
    handlers.move?.(path, event);
  });
  svg.addEventListener("pointerleave", () => { tooltip.hidden = true; });
  svg.addEventListener("click", event => {
    const dot = event.target.closest("circle");
    if (dot) {
      handlers.select?.(dot.dataset.region, dot.dataset.city);
      return;
    }
    const path = event.target.closest("path");
    if (path) handlers.select?.(path.dataset.id);
  });
}

function territoryFilters() {
  return {
    list_id: Number($("#territory-list").value || 0),
    q: $("#territory-search").value.trim(),
    niche_slug: $("#territory-niche").value,
    called: $("#territory-called").value,
    stage: $("#territory-stage").value,
  };
}

async function territoryData(filters) {
  const key = JSON.stringify(filters);
  if (territoryCache.has(key)) return territoryCache.get(key);
  if (pendingTerritories.has(key)) return pendingTerritories.get(key);
  const pending = api("/api/territory", filters).then(data => {
    if (pendingTerritories.get(key) === pending) {
      if (territoryCache.size >= 1) territoryCache.clear();
      territoryCache.set(key, data);
    }
    return data;
  }).finally(() => {
    if (pendingTerritories.get(key) === pending) pendingTerritories.delete(key);
  });
  pendingTerritories.set(key, pending);
  return pending;
}

function invalidateTerritoryData() {
  territoryCache.clear();
  pendingTerritories.clear();
}

function fillSelect(select, current, options) {
  const value = current;
  select.replaceChildren(...options);
  if ([...select.options].some(option => option.value === value)) select.value = value;
}

function syncTerritoryFilters(data) {
  fillSelect($("#territory-list"), $("#territory-list").value, [
    new Option("All lists", "0"),
    ...(state?.lists || []).map(list => new Option(list.name, list.id)),
  ]);
  fillSelect($("#territory-niche"), $("#territory-niche").value, [
    new Option("All niches", ""),
    ...data.options.niche.filter(entry => entry.value).map(entry => new Option(
      entry.label + " · " + entry.count.toLocaleString(), entry.value)),
  ]);
}

function regionRecord(data, id) {
  return data.regions.find(region => region.id === id);
}

function openTerritoryRegion(region, city) {
  if (city) $("#territory-search").value = city;
  focusTerritoryHeading = true;
  prospectAfter = [0];
  const target = "#territory/" + region;
  if (location.hash === target) void showTerritory();
  else location.hash = target;
}

function territoryCount(total, singular, plural = singular + "s") {
  return `${total.toLocaleString()} ${total === 1 ? singular : plural}`;
}

function renderRegionButtons(data) {
  const box = $("#territory-results");
  box.replaceChildren();
  $("#territory-pager").hidden = true;
  $("#territory-heading").textContent = "All regions";
  $("#territory-back").hidden = true;
  const ranked = data.regions.slice().sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
  if (!ranked.length) {
    const empty = node("p", "No state or province matched these filters.", "territory-empty");
    box.append(empty);
    return;
  }
  for (const region of ranked) {
    const button = node("button", undefined, "territory-region");
    button.type = "button";
    const copy = node("span", undefined, "territory-person-copy");
    copy.append(node("strong", region.name), node("small", `${region.called.toLocaleString()} called`));
    button.append(copy, node("span", region.total.toLocaleString(), "territory-region-total"), territoryChevron());
    button.addEventListener("click", () => openTerritoryRegion(region.id));
    box.append(button);
  }
}

function territoryChevron() {
  const icon = node("span", undefined, "icon i-chevron-right territory-chevron");
  icon.setAttribute("aria-hidden", "true");
  return icon;
}

function renderProspects(page) {
  const box = $("#territory-results");
  box.replaceChildren();
  $("#territory-heading").textContent = page.name;
  $("#territory-back").hidden = false;
  if (!page.records.length) {
    box.append(node("p", "No prospects in this area for the current filters.", "territory-empty"));
  }
  for (const record of page.records) {
    const button = node("button", undefined, "territory-person");
    button.type = "button";
    const tag = node("span", STAGE_LABELS[record.stage] || record.stage, "stage-tag");
    tag.dataset.stage = record.stage;
    const call = node("span", record.called ? (CALL_LABELS[record.last_outcome] || "Called") : "Not called", "call-tag" + (record.called ? " called" : ""));
    const copy = node("span", undefined, "territory-person-copy");
    const title = record.display_name;
    const company = record.display_kind === "company" || record.display_company.toLowerCase() === title.toLowerCase() ? "" : record.display_company;
    const location = [company, record.city].filter(Boolean).join(" · ");
    const contact = record.methods?.email?.address || record.methods?.sms?.address;
    const badges = node("span", undefined, "territory-person-badges");
    badges.append(tag, call);
    copy.append(node("strong", title));
    if (location) copy.append(node("small", location));
    if (contact) copy.append(node("small", contact, "territory-contact"));
    button.append(copy, badges, territoryChevron());
    button.addEventListener("click", () => document.dispatchEvent(new CustomEvent("gd:open-prospect", {
      detail: {id: record.id, trigger: button},
    })));
    box.append(button);
  }
  const pageNumber = prospectAfter.length;
  $("#territory-page").textContent = `Page ${pageNumber}`;
  $("#territory-pager").hidden = !page.next && pageNumber === 1;
  $("#territory-previous").disabled = pageNumber === 1;
  $("#territory-next").disabled = !page.next;
  $("#territory-next").dataset.next = page.next || "";
  box.scrollTop = 0;
}

async function showTerritory() {
  const token = ++territoryToken;
  territoryPageFetch?.abort();
  territoryPageFetch = undefined;
  const view = $('[data-view="territory"]');
  if (view.hidden || state?.mode === "locked") return;
  const svg = $("#territory-svg");
  const results = $("#territory-results");
  results.setAttribute("aria-busy", "true");
  try {
    await mountAtlas(svg);
    if (token !== territoryToken) return;
    const filters = territoryFilters();
    const data = await territoryData({...filters, options: true});
    if (token !== territoryToken) return;
    const hashRegion = location.hash.replace(/^#/, "").split("/")[1] || "";
    const knownRegion = /^(US|CA)-[A-Z]{2}$/.test(hashRegion) && svg.querySelector(`[data-id="${hashRegion}"]`);
    selectedRegion = knownRegion ? hashRegion : "";
    $("#territory-segment-actions").hidden = !selectedRegion && !filters.niche_slug;
    view.classList.toggle("has-selected-region", Boolean(selectedRegion));
    $("#territory-clear").hidden = !Object.entries(filters).some(([key, value]) => key === "list_id" ? value > 0 : Boolean(value));
    if (data !== lastTerritoryPaint?.data) syncTerritoryFilters(data);
    if (data !== lastTerritoryPaint?.data || selectedRegion !== lastTerritoryPaint.region) {
      paintMap(svg, data, {selected: selectedRegion, region: selectedRegion, query: filters.q});
      lastTerritoryPaint = {data, region: selectedRegion};
    }
    const reached = data.regions.length;
    const sentence = `${data.located.toLocaleString()} mapped across ${territoryCount(reached, "region")}`;
    const gap = data.unlocated ? ` · ${data.unlocated.toLocaleString()} without a region` : "";
    $("#territory-coverage").textContent = data.total ? sentence + gap : "No prospects match these filters.";
    const summary = $("#territory-summary");
    summary.replaceChildren();
    if (selectedRegion) {
      const region = regionRecord(data, selectedRegion);
      territoryPageFetch = new AbortController();
      const page = await api("/api/territory/prospects", {...filters, region: selectedRegion, after: prospectAfter.at(-1) || 0}, {
        signal: territoryPageFetch.signal,
      });
      if (token !== territoryToken) return;
      summary.replaceChildren(node("strong", territoryCount(page.total, "prospect")), node("span", `${(region?.called || 0).toLocaleString()} called`));
      renderProspects(page);
    } else {
      summary.append(node("strong", territoryCount(data.located, "mapped prospect")), node("span", territoryCount(reached, "region")));
      renderRegionButtons(data);
    }
    if (focusTerritoryHeading) {
      focusTerritoryHeading = false;
      // Keep keyboard focus attached to the new directory after a map/list selection.
      $("#territory-heading").focus({preventScroll: !matchMedia("(max-width: 980px)").matches});
    }
  } catch (error) {
    if (token === territoryToken) results.replaceChildren(node("p", error.message, "territory-empty"));
  } finally {
    if (token === territoryToken) {
      results.setAttribute("aria-busy", "false");
      territoryPageFetch = undefined;
    }
  }
}

function currentPage() {
  return location.hash.replace(/^#/, "").split("/")[0];
}

bindMap($("#territory-svg"), {
  move(path, event) {
    const filters = territoryFilters();
    const data = lastTerritoryPaint?.data
      || territoryCache.get(JSON.stringify({...filters, options: true}))
      || territoryCache.get(JSON.stringify(filters));
    const info = data?.regions.find(region => region.id === path.dataset.id);
    const total = info?.total || 0;
    const called = info?.called || 0;
    placeTooltip(event, path.dataset.name, total ? `${total.toLocaleString()} prospects · ${called.toLocaleString()} called` : "No prospects");
  },
  select: openTerritoryRegion,
});

const territorySelects = $$(".territory-filters select");

function refreshTerritoryFilters() {
  clearTimeout(territorySearchTimer);
  prospectAfter = [0];
  void showTerritory();
}

for (const select of territorySelects) select.addEventListener("change", refreshTerritoryFilters);
$("#territory-search").addEventListener("input", () => {
  clearTimeout(territorySearchTimer);
  territoryToken += 1;
  territoryPageFetch?.abort();
  territorySearchTimer = setTimeout(refreshTerritoryFilters, 220);
});
$("#territory-clear").addEventListener("click", () => {
  $("#territory-search").value = "";
  for (const select of territorySelects) select.selectedIndex = 0;
  refreshTerritoryFilters();
  $("#territory-search").focus();
});
$("#territory-back").addEventListener("click", () => {
  prospectAfter = [0];
  focusTerritoryHeading = true;
  location.hash = "territory";
});
function territoryAudience() {
  const {niche_slug, ...scope} = territoryFilters();
  const filters = {};
  if (niche_slug) filters.niche = [niche_slug];
  if (selectedRegion) filters.region = [selectedRegion];
  return {...scope, filters};
}

$("#territory-campaign").addEventListener("click", () => SegmentUI.useInCampaign({criteria: territoryAudience()}));
$("#territory-power-dial")?.addEventListener("click", () => {
  const label = $("#territory-heading")?.textContent || "Territory";
  window.GDPowerDialer?.startFromCriteria(`${label} Uncalled`, {...territoryAudience(), called: "uncalled"});
});
$("#territory-segment").addEventListener("click", () => SegmentUI.open(territoryAudience()));
$("#territory-next").addEventListener("click", () => {
  const next = Number($("#territory-next").dataset.next || 0);
  if (!next) return;
  prospectAfter.push(next);
  void showTerritory();
});
$("#territory-previous").addEventListener("click", () => {
  if (prospectAfter.length > 1) prospectAfter.pop();
  void showTerritory();
});
document.addEventListener("gd:navigate", event => {
  if (event.detail !== "territory") {
    clearTimeout(territorySearchTimer);
    territoryToken += 1;
    territoryPageFetch?.abort();
    territoryPageFetch = undefined;
    focusTerritoryHeading = false;
    tooltip.hidden = true;
    const svg = $("#territory-svg");
    if (svg && svg.childElementCount) {
      svg.replaceChildren();
      atlasMounts.delete(svg);
    }
    $("#territory-results")?.replaceChildren();
    lastTerritoryPaint = undefined;
    atlasPromise = undefined;
    if (event.detail !== "mission") invalidateTerritoryData();
    return;
  }
  const region = location.hash.split("/")[1] || "";
  if (region !== selectedRegion) prospectAfter = [0];
  void showTerritory();
});
document.addEventListener("gd:refresh", event => {
  if (event.detail?.initial) return;
  invalidateTerritoryData();
  if (currentPage() === "territory") void showTerritory();
});
document.addEventListener("gd:prospect-updated", () => {
  invalidateTerritoryData();
  if (currentPage() === "territory") void showTerritory();
});

var GDMap = {loadAtlas, mountAtlas, paintMap, bindMap, territoryData, mixColor};

if (typeof state !== "undefined" && state?.mode !== "locked" && !$('[data-view="territory"]').hidden) {
  void showTerritory();
}

"use strict";

const STAGE_LABELS = {
  new: "New", attempted: "Attempted", engaged: "Engaged", qualified: "Qualified",
  booked: "Booked", won: "Won", lost: "Closed",
};
const CALL_LABELS = {
  connected: "Connected", voicemail: "Left voicemail", no_answer: "No answer",
  callback: "Callback requested", wrong_number: "Wrong number",
};
const SVG_NS = "http://www.w3.org/2000/svg";
const tooltip = $("#map-tooltip");
let atlasPromise;
const territoryCache = new Map();
let selectedRegion = "";
let prospectAfter = [0];
let territoryToken = 0;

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
  if (!count || !max) return "rgba(86, 64, 150, 0.22)";
  const t = Math.pow(count / max, 0.62);
  const stops = [[48, 32, 92], [109, 78, 214], [198, 178, 255], [223, 245, 106]];
  const scaled = t * (stops.length - 1);
  const index = Math.min(stops.length - 2, Math.floor(scaled));
  const local = scaled - index;
  const channel = position => Math.round(stops[index][position] + (stops[index + 1][position] - stops[index][position]) * local);
  return `rgb(${channel(0)} ${channel(1)} ${channel(2)})`;
}

const atlasMounts = new WeakMap();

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
    svg.append(shapes, dots);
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
  dots.replaceChildren();
  for (const city of data?.cities || []) {
    if (city.x == null || (options.region && city.region !== options.region)) continue;
    const dot = document.createElementNS(SVG_NS, "circle");
    const scale = Math.min(7.5, 2.2 + Math.sqrt(city.total) * 1.15);
    dot.setAttribute("cx", city.x);
    dot.setAttribute("cy", city.y);
    dot.setAttribute("r", scale.toFixed(2));
    dot.dataset.region = city.region;
    dot.dataset.city = city.city;
    dot.dataset.total = String(city.total);
    dots.append(dot);
  }
}

function placeTooltip(event, title, detail) {
  tooltip.hidden = false;
  tooltip.replaceChildren(node("strong", title), node("span", detail));
  const pad = 14;
  const width = tooltip.offsetWidth;
  const height = tooltip.offsetHeight;
  let x = event.clientX + 16;
  let y = event.clientY + 16;
  if (x + width > window.innerWidth - pad) x = event.clientX - width - 12;
  if (y + height > window.innerHeight - pad) y = event.clientY - height - 12;
  tooltip.style.left = x + "px";
  tooltip.style.top = y + "px";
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
    const path = event.target.closest("path");
    if (path) handlers.select?.(path.dataset.id);
  });
}

function territoryFilters() {
  return {
    list_id: Number($("#territory-list").value || 0),
    q: "",
    niche: $("#territory-niche").value,
    called: $("#territory-called").value,
    stage: $("#territory-stage").value,
  };
}

async function territoryData(filters, fresh = false) {
  const key = JSON.stringify(filters);
  if (!fresh && territoryCache.has(key)) return territoryCache.get(key);
  const data = await api("/api/territory", filters);
  territoryCache.set(key, data);
  return data;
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
    ...data.niches.map(niche => new Option(niche, niche)),
  ]);
}

function regionRecord(data, id) {
  return data.regions.find(region => region.id === id);
}

function renderRegionButtons(data) {
  const box = $("#territory-results");
  box.replaceChildren();
  $("#territory-pager").hidden = true;
  $("#territory-kicker").textContent = "All regions";
  $("#territory-heading").textContent = data.total ? "Prospects by area" : "No prospects in this view";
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
    button.append(
      node("span", region.name, "territory-region-name"),
      node("strong", region.total.toLocaleString()),
      node("small", `${region.called.toLocaleString()} called`),
    );
    button.addEventListener("click", () => { location.hash = "territory/" + region.id; });
    box.append(button);
  }
}

function renderProspects(page) {
  const box = $("#territory-results");
  box.replaceChildren();
  $("#territory-kicker").textContent = page.name;
  $("#territory-heading").textContent = `${page.total.toLocaleString()} prospect${page.total === 1 ? "" : "s"}`;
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
    copy.append(node("strong", record.name || "Unnamed prospect"), node("small", [record.city, record.company].filter(Boolean).join(" · ") || "No city on file"));
    button.append(copy, tag, call);
    button.addEventListener("click", () => document.dispatchEvent(new CustomEvent("gd:open-prospect", {detail: record.id})));
    box.append(button);
  }
  const pageNumber = prospectAfter.length;
  $("#territory-page").textContent = page.next || pageNumber > 1 ? `Page ${pageNumber}` : "";
  $("#territory-pager").hidden = !page.next && pageNumber === 1;
  $("#territory-previous").disabled = pageNumber === 1;
  $("#territory-next").disabled = !page.next;
  $("#territory-next").dataset.next = page.next || "";
}

async function showTerritory(fresh = false) {
  const token = ++territoryToken;
  const view = $('[data-view="territory"]');
  if (view.hidden || state?.mode === "locked") return;
  const svg = $("#territory-svg");
  try {
    await mountAtlas(svg);
    if (token !== territoryToken) return;
    const filters = territoryFilters();
    const data = await territoryData(filters, fresh);
    if (token !== territoryToken) return;
    syncTerritoryFilters(data);
    const hashRegion = location.hash.replace(/^#/, "").split("/")[1] || "";
    selectedRegion = data.regions.some(region => region.id === hashRegion) ? hashRegion : "";
    paintMap(svg, data, {selected: selectedRegion, region: selectedRegion});
    const reached = data.regions.length;
    const sentence = `${data.located.toLocaleString()} placed · ${reached.toLocaleString()} ${reached === 1 ? "area" : "areas"} · ${data.unlocated.toLocaleString()} without a state or province`;
    $("#territory-coverage").textContent = data.unlocated && !data.located
      ? "None of these prospects have a state or province yet. Re-import the CSV with City, State, and Country columns, or put “City, State” in the location column."
      : sentence;
    const summary = $("#territory-summary");
    summary.replaceChildren();
    if (selectedRegion) {
      const region = regionRecord(data, selectedRegion);
      if (region) {
        summary.append(node("strong", region.total.toLocaleString()), node("span", `${region.called.toLocaleString()} called`));
      }
      const page = await api("/api/territory/prospects", {...filters, region: selectedRegion, after: prospectAfter.at(-1) || 0});
      if (token !== territoryToken) return;
      renderProspects(page);
    } else {
      const cities = new Set(data.cities.map(city => city.region + ":" + city.city)).size;
      summary.append(node("strong", data.total.toLocaleString()), node("span", `${cities.toLocaleString()} cities on the map`));
      renderRegionButtons(data);
    }
  } catch (error) {
    if (token === territoryToken) $("#territory-coverage").textContent = error.message;
  }
}

function currentPage() {
  return location.hash.replace(/^#/, "").split("/")[0];
}

bindMap($("#territory-svg"), {
  move(path, event) {
    const data = territoryCache.get(JSON.stringify(territoryFilters()));
    const info = data?.regions.find(region => region.id === path.dataset.id);
    const total = info?.total || 0;
    const called = info?.called || 0;
    placeTooltip(event, path.dataset.name, total ? `${total.toLocaleString()} prospects · ${called.toLocaleString()} called` : "No prospects");
  },
  select(id) {
    prospectAfter = [0];
    location.hash = "territory/" + id;
  },
});

for (const id of ["territory-list", "territory-niche", "territory-stage", "territory-called"]) {
  $("#" + id).addEventListener("change", () => {
    territoryCache.clear();
    prospectAfter = [0];
    if (location.hash.includes("/")) location.hash = "territory";
    else void showTerritory(true);
  });
}
$("#territory-back").addEventListener("click", () => {
  prospectAfter = [0];
  location.hash = "territory";
});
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
    tooltip.hidden = true;
    return;
  }
  const region = location.hash.split("/")[1] || "";
  if (region !== selectedRegion) prospectAfter = [0];
  void showTerritory();
});
document.addEventListener("gd:refresh", () => {
  territoryCache.clear();
  if (currentPage() === "territory" || currentPage() === "mission" || currentPage() === "") void showTerritory(true);
});
document.addEventListener("gd:prospect-updated", () => {
  territoryCache.clear();
  if (currentPage() === "territory") void showTerritory(true);
});

var GDMap = {loadAtlas, mountAtlas, paintMap, bindMap, territoryData, mixColor};

if (typeof state !== "undefined" && state?.mode !== "locked" && !$('[data-view="territory"]').hidden) {
  void showTerritory();
}

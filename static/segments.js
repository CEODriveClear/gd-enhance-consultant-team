"use strict";

const SegmentUI = (() => {
  const labels = {
    niche: "Niche", region: "State / Province", sub_niche: "Sub-niche", country: "Country",
    email_verification: "Email verification", outreach_status: "Outreach status", owner: "Owner", headcount: "Headcount",
  };
  const primaryFields = ["niche", "region"];
  const otherFields = Object.keys(labels).filter(key => !primaryFields.includes(key));
  const formatCount = value => Number(value || 0).toLocaleString();
  const valid = filters => Boolean(filters.niche?.length || filters.region?.length);
  const builder = $("#segment-builder");
  const form = $("#segment-form");
  const name = form.elements.name;
  const status = $("#segment-status");
  const save = $("#segment-save");
  const remove = $("#segment-delete");
  const rosterPanel = roster($("#segment-preview-roster"), {endpoint: "/api/segments/preview"});
  let editing, criteria, done, request, timer, named;
  let options = {};

  function badge(label, tone) {
    return node("span", label, "campaign-badge campaign-badge-" + tone);
  }

  function filterMenus(container, onChange, keys = Object.keys(labels), onOpen) {
    const entries = new Map();
    const selectedValues = key => selections[key] || [];
    let selections = {};

    for (const key of keys) {
      const menu = node("details", undefined, "facet-menu");
      const title = node("summary");
      const count = node("span", "All", "facet-selection");
      title.append(node("span", labels[key]), count);
      const pane = node("div", undefined, "facet-popover");
      menu.append(title, pane);
      container.append(menu);
      entries.set(key, {menu, count, pane});
      menu.addEventListener("toggle", () => {
        if (!menu.open) return;
        for (const entry of entries.values()) {
          if (entry.menu !== menu) entry.menu.open = false;
        }
        onOpen?.(key);
      });
      pane.addEventListener("change", event => {
        const option = event.target;
        if (option.type !== "checkbox") return;
        const values = new Set(selectedValues(key));
        if (option.checked) values.add(option.value);
        else values.delete(option.value);
        selections = {...selections, [key]: [...values]};
        count.textContent = values.size ? values.size + " selected" : "All";
        onChange(key, [...values]);
      });
      menu.addEventListener("keydown", event => {
        if (event.key !== "Escape" || !menu.open) return;
        event.preventDefault();
        menu.open = false;
        title.focus();
      });
    }
    document.addEventListener("click", event => {
      for (const {menu} of entries.values()) if (menu.open && !menu.contains(event.target)) menu.open = false;
    });
    return {
      render(options, filters) {
        selections = filters;
        for (const [key, {count, pane}] of entries) {
          const selected = selectedValues(key);
          count.textContent = selected.length ? selected.length + " selected" : "All";
          if (onOpen && !Object.hasOwn(options, key)) continue;
          const active = pane.contains(document.activeElement) ? document.activeElement.value : null;
          const scroll = pane.scrollTop;
          const result = [];
          let group = null;
          for (const option of options[key] || []) {
            if (option.group && option.group !== group) result.push(node("p", option.group, "facet-group"));
            group = option.group;
            const label = node("label");
            const input = node("input");
            input.type = "checkbox";
            input.value = option.value;
            input.checked = selected.includes(option.value);
            label.append(input, node("span", option.label), node("small", formatCount(option.count)));
            result.push(label);
          }
          pane.replaceChildren(...(result.length ? result : [node("p", "No options available.", "facet-group")]));
          pane.scrollTop = scroll;
          if (active !== null) $$("input", pane).find(input => input.value === active)?.focus({preventScroll: true});
        }
      },
      openKey() { return [...entries].find(([, {menu}]) => menu.open)?.[0]; },
      status(key, message, {keepOptions = false} = {}) {
        const {pane} = entries.get(key);
        if (!keepOptions || !$("input", pane)) pane.replaceChildren(node("p", message, "facet-group"));
      },
      close() { for (const {menu} of entries.values()) menu.open = false; },
    };
  }

  function roster(container, {endpoint = "/api/campaigns/contacts", onPage = () => {}} = {}) {
    container.append($("#campaign-roster-template").content.cloneNode(true));
    const summary = $("[data-roster-summary]", container);
    const list = $("[data-roster-list]", container);
    const body = $("tbody", list);
    const pager = $(".campaign-roster-pager", container);
    const previous = $("[data-roster-previous]", pager);
    const next = $("[data-roster-next]", pager);
    const statuses = {eligible: ["Eligible", "teal"], needs_consent: ["Needs consent", "warn"],
      suppressed: ["Opted out / suppressed", "muted"]};
    let selection, request, cursor, position;
    let pages;

    function controls() {
      pager.hidden = !cursor && position === 0;
      previous.disabled = Boolean(request) || position === 0;
      next.disabled = Boolean(request) || !cursor;
      $("[data-roster-page]", pager).textContent = "Page " + (position + 1);
    }

    function renderPage(data, index) {
      const {excludes: counts} = data;
      const channel = selection.channel === "sms" ? "phone numbers" : "email addresses";
      summary.textContent = [data.prospect_total == null ? "" : formatCount(data.prospect_total) + " prospects",
        formatCount(counts.channel_total) + " " + channel,
        formatCount(counts.eligible) + " eligible",
        selection.channel === "sms" ? formatCount(counts.needs_consent) + " without consent" : "",
        formatCount(counts.opted_out) + " suppressed"].filter(Boolean).join(" · ");
      body.replaceChildren(...data.contacts.map(contact => {
        const row = node("tr");
        const identity = node("td");
        const status = node("td");
        const name = contact.name || contact.company;
        if (name) identity.append(node("strong", name));
        if (contact.company && contact.company !== name) identity.append(node("small", contact.company));
        identity.append(node("span", contact.address, "campaign-roster-address"));
        status.append(badge(...statuses[contact.status]));
        row.append(identity, status);
        return row;
      }));
      list.hidden = data.contacts.length === 0;
      list.scrollTop = 0;
      cursor = data.next_contact;
      position = index;
      controls();
      onPage(data);
    }

    async function loadPage(index) {
      if (!selection || request) return;
      request = new AbortController();
      const {signal} = request;
      if (!body.childElementCount) summary.textContent = "Loading list contacts…";
      controls();
      try {
        const data = await api(endpoint, {...selection, after: pages[index]}, {signal});
        if (!signal.aborted) renderPage(data, index);
      } catch (error) {
        if (!signal.aborted) { summary.textContent = error.message; onPage(null); }
      } finally {
        if (!signal.aborted) {
          request = null;
          controls();
        }
      }
    }

    function clear() {
      request?.abort();
      request = null;
      selection = null;
      position = 0;
      cursor = null;
      pages = [0];
      body.replaceChildren();
      list.hidden = true;
      container.hidden = true;
    }

    previous.addEventListener("click", () => void loadPage(position - 1));
    next.addEventListener("click", () => {
      pages[position + 1] = cursor;
      void loadPage(position + 1);
    });
    return {
      clear,
      show(audience, initial) {
        clear();
        if (!audience) return;
        selection = audience;
        container.hidden = false;
        if (initial) renderPage(initial, 0);
        else void loadPage(0);
      },
    };
  }


  function withEngagement(scope, value) {
    const {engagement: _drop, ...rest} = scope;
    return value ? {...rest, engagement: value} : rest;
  }

  function withFilter(scope, key, values) {
    const filters = {...scope.filters};
    if (values.length) filters[key] = values;
    else delete filters[key];
    return {...scope, filters};
  }

  // Opens AI Campaign Studio with this audience: a saved segment ({segment_id}) or filters ({criteria}).
  function audienceToStudio(selection) {
    const handoff = selection.segment_id
      ? {mode: "segment", segmentId: Number(selection.segment_id), label: selection.label || ""}
      : {mode: "criteria", criteria: selection.criteria || {filters: {}}};
    window.__gdPendingStudioAudience = handoff;
    if (location.hash === "#campaigns/assistant") document.dispatchEvent(new CustomEvent("gd:studio-prospects", {detail: handoff}));
    else location.hash = "campaigns/assistant";
  }

  function defaultName() {
    const filters = criteria.filters;
    const describe = (key, plural) => {
      const values = filters[key] || [];
      if (values.length > 1) return values.length + " " + plural;
      if (!values.length) return "";
      return options[key]?.find(option => option.value === values[0])?.label || values[0] || labels[key];
    };
    const niche = describe("niche", "niches");
    const region = describe("region", "regions");
    return (niche && region ? niche + " in " + region : niche ? "All " + niche : region ? "All prospects in " + region : "").slice(0, 100);
  }

  async function preview() {
    request?.abort();
    request = new AbortController();
    const {signal} = request;
    save.disabled = true;
    status.textContent = "Loading segment…";
    try {
      const result = await api("/api/segments/preview", {criteria}, {signal});
      if (signal.aborted) return;
      options = result.options;
      primary.render(options, criteria.filters);
      more.render(options, criteria.filters);
      rosterPanel.show({criteria, options: false}, result);
      if (!named) name.value = defaultName();
      save.disabled = !valid(criteria.filters);
      status.textContent = save.disabled ? "Choose at least one niche or state / province." : "";
    } catch (error) {
      if (!signal.aborted) status.textContent = error.message;
    }
  }

  const engagement = $("#segment-engagement");
  engagement.addEventListener("change", () => {
    const {engagement: _drop, ...rest} = criteria;
    criteria = engagement.value ? {...rest, engagement: engagement.value} : rest;
    request?.abort();
    clearTimeout(timer);
    rosterPanel.clear();
    save.disabled = true;
    timer = setTimeout(preview, 125);
  });

  function change(key, values) {
    criteria = withFilter(criteria, key, values);
    request?.abort();
    clearTimeout(timer);
    rosterPanel.clear();
    save.disabled = true;
    timer = setTimeout(preview, 125);
  }

  const primary = filterMenus($("#segment-primary-filters"), change, primaryFields);
  const more = filterMenus($("#segment-more-filters"), change, otherFields);

  function open(scope = {}, onSave, record = null) {
    clearTimeout(timer);
    request?.abort();
    editing = record;
    done = onSave;
    criteria = {...(record?.criteria || scope), filters: {...(record?.criteria || scope).filters}};
    form.reset();
    engagement.value = criteria.engagement || "";
    form.querySelector("details.campaign-options").open = false;
    name.value = record?.name || "";
    named = Boolean(record);
    options = {};
    primary.close();
    more.close();
    primary.render({}, criteria.filters);
    more.render({}, criteria.filters);
    rosterPanel.clear();
    remove.hidden = !record;
    $("#segment-title").textContent = record ? "Edit segment" : "New segment";
    const inherited = $("#segment-inherited");
    const scopeLabel = [
      criteria.list_id ? "Selected customer list" : "",
      criteria.q ? "Search “" + criteria.q + "”" : "",
      criteria.stage ? "Pipeline stage: " + criteria.stage : "",
      criteria.called ? (criteria.called === "called" ? "Called prospects" : "Uncalled prospects") : "",
    ].filter(Boolean);
    inherited.textContent = scopeLabel.join(" · ");
    inherited.hidden = !scopeLabel.length;
    builder.showModal();
    void preview();
  }

  name.addEventListener("input", () => { named = true; });
  builder.addEventListener("close", () => {
    if (builder.open) return;
    request?.abort();
    clearTimeout(timer);
    rosterPanel.clear();
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (save.disabled || !valid(criteria.filters)) return;
    save.disabled = true;
    try {
      const saved = await api("/api/segments", {id: editing?.id || 0, name: name.value, criteria});
      builder.close();
      document.dispatchEvent(new Event("gd:segments-updated"));
      done?.(saved);
      flash("Segment saved.");
    } catch (error) {
      status.textContent = error.message;
      save.disabled = false;
    }
  });
  remove.addEventListener("click", async () => {
    if (!editing || !window.confirm("Delete this saved segment?")) return;
    remove.disabled = true;
    try {
      await api("/api/segments/delete", {id: editing.id});
      builder.close();
      document.dispatchEvent(new Event("gd:segments-updated"));
      done?.(null);
    } catch (error) {
      status.textContent = error.message;
    } finally {
      remove.disabled = false;
    }
  });

  return {filterMenus, roster, open, useInCampaign: audienceToStudio, withFilter, withEngagement, valid, primaryFields, otherFields};
})();

"use strict";

(() => {
  const boardContainer = $("#prospect-board-view");
  if (!boardContainer) return;

  let boardRequest = null;
  let draggedProspectId = 0;

  const fmtMoney = cents => {
    const val = Math.round((Number(cents) || 0) / 100);
    return "$" + val.toLocaleString("en-US");
  };

  async function loadBoard(criteria = {}) {
    if (!state || state.mode === "locked" || boardContainer.hidden) return;
    boardRequest?.abort();
    const ctrl = new AbortController();
    boardRequest = ctrl;
    boardContainer.setAttribute("aria-busy", "true");
    try {
      const data = await api("/api/pipeline/board", criteria, {signal: ctrl.signal});
      if (ctrl.signal.aborted) return;
      renderBoard(data);
    } catch (err) {
      if (!ctrl.signal.aborted) {
        boardContainer.replaceChildren(node("p", err.message || "Could not load pipeline board.", "hint"));
      }
    } finally {
      if (boardRequest === ctrl) boardContainer.setAttribute("aria-busy", "false");
    }
  }

  function renderBoard(data) {
    boardContainer.replaceChildren();
    const wrap = node("div", undefined, "kanban-wrap");

    const summary = node("div", undefined, "kanban-summary");
    const kpis = node("div", undefined, "kanban-kpis");
    const mkKpi = (label, val) => {
      const box = node("div");
      box.append(node("span", label), node("strong", val));
      return box;
    };
    kpis.append(
      mkKpi("Deals:", (data.total || 0).toLocaleString()),
      mkKpi("Active Pipeline:", fmtMoney(data.pipeline_cents)),
      mkKpi("Weighted Forecast:", fmtMoney(data.weighted_cents)),
      mkKpi("Won Value:", fmtMoney(data.won_cents)),
    );
    const hint = node("small", "Drag any card across columns to update stage.", "hint");
    summary.append(kpis, hint);

    const grid = node("div", undefined, "kanban-grid");
    for (const col of data.columns || []) {
      const colEl = node("section", undefined, "kanban-col");
      colEl.dataset.stage = col.id;

      const head = node("header", undefined, "kanban-col-head");
      const top = node("div", undefined, "kanban-col-head-top");
      top.append(node("strong", col.label), node("span", String(col.total), "kanban-col-cnt"));
      head.append(top);
      if (col.value_cents > 0) {
        head.append(node("span", fmtMoney(col.value_cents), "kanban-col-val"));
      }

      const cardsWrap = node("div", undefined, "kanban-cards");
      for (const card of col.cards || []) {
        const cardEl = node("article", undefined, "kanban-card");
        cardEl.draggable = true;
        cardEl.dataset.prospectId = String(card.id);

        cardEl.addEventListener("dragstart", ev => {
          draggedProspectId = card.id;
          cardEl.classList.add("is-dragging");
          ev.dataTransfer?.setData("text/plain", String(card.id));
        });
        cardEl.addEventListener("dragend", () => {
          cardEl.classList.remove("is-dragging");
          for (const c of $$(".kanban-col.is-drag-over", grid)) c.classList.remove("is-drag-over");
        });

        cardEl.append(node("div", card.display_name || "Prospect", "kanban-card-title"));
        const subParts = [card.display_company, card.niche, card.city || card.region_name].filter(Boolean);
        if (subParts.length) {
          cardEl.append(node("div", subParts.join(" · "), "kanban-card-sub"));
        }

        const foot = node("div", undefined, "kanban-card-foot");
        if (card.deal_value_cents > 0) {
          foot.append(node("span", fmtMoney(card.deal_value_cents), "kanban-deal-pill"));
        } else {
          foot.append(node("span", card.owner || (card.called ? "Called" : "Uncalled"), "kanban-card-sub"));
        }

        const acts = node("div", undefined, "kanban-card-actions");
        if (card.phone) {
          const callBtn = node("button", "Call", "kanban-mini-btn");
          callBtn.type = "button";
          callBtn.title = "Call " + card.phone;
          callBtn.addEventListener("click", ev => {
            ev.stopPropagation();
            document.dispatchEvent(new CustomEvent("gd:open-dialer", {
              detail: {phone: card.phone, name: card.display_name || "", contactId: 0, prospectId: card.id},
            }));
          });
          acts.append(callBtn);
        }
        const openBtn = node("button", "Open", "kanban-mini-btn");
        openBtn.type = "button";
        openBtn.addEventListener("click", ev => {
          ev.stopPropagation();
          document.dispatchEvent(new CustomEvent("gd:open-prospect", {detail: {id: card.id}}));
        });
        acts.append(openBtn);
        foot.append(acts);
        cardEl.append(foot);

        cardEl.addEventListener("click", () => {
          document.dispatchEvent(new CustomEvent("gd:open-prospect", {detail: {id: card.id}}));
        });
        cardsWrap.append(cardEl);
      }

      if (!col.cards?.length) {
        cardsWrap.append(node("p", "Drop here", "hint"));
      }

      colEl.addEventListener("dragover", ev => {
        ev.preventDefault();
        colEl.classList.add("is-drag-over");
      });
      colEl.addEventListener("dragleave", () => colEl.classList.remove("is-drag-over"));
      colEl.addEventListener("drop", async ev => {
        ev.preventDefault();
        colEl.classList.remove("is-drag-over");
        const pid = Number(ev.dataTransfer?.getData("text/plain") || draggedProspectId);
        if (!pid) return;
        try {
          await api("/api/prospects/stage", {prospect_id: pid, stage: col.id});
          flash(`Moved prospect to ${col.label}.`);
          await refresh();
          document.dispatchEvent(new CustomEvent("gd:board-refresh"));
        } catch (err) {
          flash(err.message, true);
        }
      });

      colEl.append(head, cardsWrap);
      grid.append(colEl);
    }

    wrap.append(summary, grid);
    boardContainer.replaceChildren(wrap);
  }

  function clearBoard() {
    boardRequest?.abort();
    boardRequest = null;
    boardContainer.replaceChildren();
  }

  window.GDKanban = {load: loadBoard, clear: clearBoard};
})();

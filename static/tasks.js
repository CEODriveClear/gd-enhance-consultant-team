"use strict";

(() => {
  const fmtMoney = cents => "$" + Math.round((Number(cents) || 0) / 100).toLocaleString("en-US");
  const dueDateFmt = new Intl.DateTimeFormat(undefined, {month: "short", day: "numeric"});
  const dueTimeFmt = new Intl.DateTimeFormat(undefined, {hour: "numeric", minute: "2-digit"});
  const fmtDue = ts => {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    return dueDateFmt.format(d) + " " + dueTimeFmt.format(d);
  };

  async function quickScheduleTask({title, kind = "call", prospectId = 0, contactId = 0, dueDays = 2, note = ""}) {
    const res = await api("/api/tasks/create", {
      title,
      kind,
      prospect_id: prospectId || 0,
      contact_id: contactId || 0,
      due_days: dueDays,
      note,
    });
    flash(`Follow-up scheduled: ${title} (in ${dueDays} day${dueDays === 1 ? "" : "s"}).`);
    void loadTodayMission();
    return res;
  }

  let todayInFlight = null;
  let todayLastMs = 0;

  async function loadTodayMission(force = false) {
    const strip = $("#mission-today");
    if (!strip || !state || state.mode === "locked") return;
    if (todayInFlight) return todayInFlight;
    if (!force && Date.now() - todayLastMs < 1500) return;
    todayInFlight = (async () => {
      try {
        const data = await api("/api/today");
        todayLastMs = Date.now();
        renderTodayStrip(strip, data);
        renderMissionPipelineBar(data.mission);
      } catch {
        // Non-fatal on initial load
      } finally {
        todayInFlight = null;
      }
    })();
    return todayInFlight;
  }

  function renderMissionPipelineBar(mission) {
    const bar = $("#mission-pipeline-bar");
    if (!bar || !mission) return;
    bar.replaceChildren();
    const mk = (label, value) => {
      const d = node("div");
      d.append(node("span", label), node("strong", value));
      return d;
    };
    bar.append(
      mk("Weighted pipeline", fmtMoney(mission.pipeline_weighted_cents || 0)),
      mk("Total pipeline", fmtMoney(mission.pipeline_total_cents || 0)),
      mk("Won deals", fmtMoney(mission.won_deals_cents || 0)),
    );
    bar.hidden = false;
  }

  function renderTodayStrip(strip, data) {
    strip.replaceChildren();
    strip.hidden = false;
    const nowSec = Math.floor(Date.now() / 1000);

    // Card 1: Follow-ups & Callbacks Due
    const taskCard = node("section", undefined, "today-card");
    const taskHead = node("div", undefined, "today-card-head");
    const dueLabel = data.overdue_count
      ? `${data.overdue_count} overdue · ${data.tasks.length} open`
      : `${data.tasks.length} open`;
    taskHead.append(node("h3", "Today's Tasks & Callbacks"), node("span", dueLabel, "pill"));
    const taskList = node("div", undefined, "today-list");
    if (!data.tasks.length) {
      taskList.append(node("p", "No pending follow-ups. Schedule callbacks from any call or prospect.", "hint"));
    } else {
      for (const t of data.tasks.slice(0, 6)) {
        const overdue = t.due_at < nowSec;
        const item = node("div", undefined, "today-item" + (overdue ? " is-overdue" : ""));
        const info = node("div", undefined, "today-item-info");
        info.append(
          node("strong", t.title),
          node("small", `${t.prospect_name || t.prospect_company || t.contact_name || "General"} · ${overdue ? "Overdue · " : ""}${fmtDue(t.due_at)}`),
        );
        const acts = node("div", undefined, "today-item-actions");
        if (t.phone) {
          const callBtn = node("button", "Call", "kanban-mini-btn");
          callBtn.type = "button";
          callBtn.title = "Call " + t.phone;
          callBtn.addEventListener("click", () => {
            document.dispatchEvent(new CustomEvent("gd:open-dialer", {
              detail: {phone: t.phone, name: t.prospect_name || t.contact_name || "", contactId: t.contact_id || 0},
            }));
          });
          acts.append(callBtn);
        }
        const doneBtn = node("button", "Done", "kanban-mini-btn");
        doneBtn.type = "button";
        doneBtn.title = "Mark done";
        doneBtn.addEventListener("click", () => run(doneBtn, async () => {
          await api("/api/tasks/toggle", {id: t.id, done: true});
          await loadTodayMission();
          flash("Task completed.");
        }));
        acts.append(doneBtn);
        item.append(info, acts);
        taskList.append(item);
      }
    }
    const dialTasksBtn = node("button", "Power Dial Callbacks", "secondary unibox-btn-xs");
    dialTasksBtn.type = "button";
    dialTasksBtn.hidden = !data.tasks.some(t => t.phone);
    dialTasksBtn.addEventListener("click", () => {
      const leads = data.tasks.filter(t => t.phone).map(t => ({
        id: t.prospect_id || 0,
        contact_id: t.contact_id || 0,
        display_name: t.prospect_name || t.contact_name || t.title,
        display_company: t.prospect_company || "",
        phone: t.phone,
        notes: t.note || t.title,
      }));
      window.GDPowerDialer?.startWithLeads("Due Callbacks", leads);
    });
    taskCard.append(taskHead, taskList, dialTasksBtn);

    // Card 2: Hot Replies Awaiting Response
    const replyCard = node("section", undefined, "today-card");
    const replyHead = node("div", undefined, "today-card-head");
    replyHead.append(
      node("h3", "Hot Replies & Unibox"),
      node("span", `${data.hot_replies.length} hot · ${data.sent_today}/${data.daily_cap} sent today`, "pill"),
    );
    const replyList = node("div", undefined, "today-list");
    if (!data.hot_replies.length) {
      replyList.append(node("p", "Inbox is clear — no Interested replies waiting.", "hint"));
    } else {
      for (const r of data.hot_replies.slice(0, 6)) {
        const item = node("div", undefined, "today-item");
        const info = node("div", undefined, "today-item-info");
        info.append(
          node("strong", r.name || r.address),
          node("small", `${(r.lead_status || "lead").replace("_", " ")} · ${r.subject || r.body || ""}`),
        );
        const openBtn = node("button", "Reply →", "kanban-mini-btn");
        openBtn.type = "button";
        openBtn.addEventListener("click", async () => {
          contactId = r.id;
          location.hash = "inbox";
          if (typeof openThread === "function") await openThread(r.id);
        });
        item.append(info, openBtn);
        replyList.append(item);
      }
    }
    replyCard.append(replyHead, replyList);

    // Card 3: Upcoming Meetings + Team Leaderboard
    const teamCard = node("section", undefined, "today-card");
    const teamHead = node("div", undefined, "today-card-head");
    teamHead.append(
      node("h3", data.leaderboard?.length ? "Meetings & Team Sprint" : "Upcoming Meetings"),
      node("span", `${data.upcoming_appointments.length} booked`, "pill"),
    );
    const teamList = node("div", undefined, "today-list");
    for (const appt of data.upcoming_appointments.slice(0, 3)) {
      const item = node("div", undefined, "today-item");
      const info = node("div", undefined, "today-item-info");
      info.append(node("strong", appt.name || appt.address || "Booked appointment"), node("small", fmtDue(appt.starts)));
      item.append(info, node("span", "Booked", "pill"));
      teamList.append(item);
    }
    for (const rep of (data.leaderboard || []).slice(0, 4)) {
      const item = node("div", undefined, "today-item");
      const info = node("div", undefined, "today-item-info");
      info.append(
        node("strong", rep.rep),
        node("small", `${rep.calls} calls · ${rep.booked} booked · ${rep.won} won`),
      );
      item.append(info, node("span", fmtMoney(rep.won_cents || rep.pipeline_cents || 0), "kanban-deal-pill"));
      teamList.append(item);
    }
    if (!teamList.childElementCount) {
      teamList.append(node("p", "Add appointment slots or assign owners to see team sprint stats.", "hint"));
    }
    teamCard.append(teamHead, teamList);

    strip.append(taskCard, replyCard, teamCard);
  }

  document.addEventListener("gd:navigate", ev => {
    if (ev.detail === "mission") {
      void loadTodayMission();
    } else {
      const strip = $("#mission-today");
      if (strip) {
        strip.replaceChildren();
        strip.hidden = true;
      }
    }
  });
  document.addEventListener("gd:refresh", () => {
    if (!$("#mission")?.hidden) void loadTodayMission();
  });

  window.GDTasks = {
    loadToday: loadTodayMission,
    quickSchedule: quickScheduleTask,
  };
})();

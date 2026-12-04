// Open the campaign report pages in Chromium against a seeded demo server.
// Run from the repository root: node tools/check_engagement_browser.js
// Checks the seeded numbers render with no console errors / failed requests / horizontal overflow and saves
// screenshots to docs/email-tracking/screenshots/.
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const fs = require("fs");
const net = require("net");
const os = require("os");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const SHOTS = path.join(ROOT, "docs", "email-tracking", "screenshots");

const freePort = () => new Promise((resolve) => {
  const s = net.createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => resolve(p)); });
});
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function main() {
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const work = fs.mkdtempSync(path.join(os.tmpdir(), "engagement-"));
  const server = spawn("python", ["app.py"], {
    cwd: ROOT, stdio: "inherit",
    env: { ...process.env, APP_MODE: "demo", APP_DB: path.join(work, "demo.sqlite3"), APP_PORT: String(port),
           APP_HOST: "127.0.0.1", PUBLIC_URL: base },
  });
  let browser;
  try {
    for (let i = 0; ; i++) {
      try { if ((await fetch(base + "/health")).ok) break; } catch (e) { /* not up yet */ }
      if (i > 100) throw new Error("demo server did not start");
      await sleep(100);
    }
    fs.mkdirSync(SHOTS, { recursive: true });
    browser = await chromium.launch({ executablePath: "/opt/pw-browsers/chromium", args: ["--no-sandbox"] });
    // A browser timezone far from the campaign timezone (America/Chicago) makes the axis/feed comparison meaningful.
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1, timezoneId: "Pacific/Auckland" });
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    const problems = [];
    page.on("pageerror", (e) => problems.push("pageerror: " + e.message));
    page.on("console", (m) => m.type() === "error" && problems.push("console: " + m.text()));
    page.on("requestfailed", (r) => problems.push("requestfailed: " + r.url()));
    page.on("response", (r) => r.status() >= 400 && problems.push(`http ${r.status()}: ${r.url()}`));
    const text = async (sel) => (await page.locator(sel).innerText());
    const waitFor = async (sel, needle) => {
      await page.waitForFunction(([s, n]) => (document.querySelector(s)?.innerText || "").toLowerCase().includes(n.toLowerCase()), [sel, needle]);
    };

    await page.goto(base + "/#campaigns/1");
    await waitFor("#campaign-engagement", "Open rate");
    
    const seq = await text("#campaign-engagement");
    for (const needle of ["50.0%", "20.0%", "40.0%", "Book a call", "2 machine opens"]) if (!seq.includes(needle)) problems.push("sequence report missing " + needle);
    await page.screenshot({ path: path.join(SHOTS, "report-sequence-desktop.png"), fullPage: true });

    // Item 1: each KPI appears once. Old "Open rate" / "Recipients opened|clicked" cards are gone, Send/Fail/Close stay.
    const countIn = async (sels, re) => {
      let n = 0;
      for (const sel of sels) n += ((await text(sel)).match(re) || []).length;
      return n;
    };
    const seqKpi = ["#campaign-report-rates", "#campaign-report-metrics", "#campaign-engagement .eng-kpis"];
    if ((await countIn(seqKpi, /open rate/gi)) !== 1) problems.push("sequence report: Open rate should appear exactly once");
    if ((await countIn(seqKpi, /recipients (opened|clicked)/gi)) !== 0) problems.push("sequence report: old Recipients opened/clicked cards remain");
    if ((await countIn(seqKpi, /reply rate/gi)) !== 1) problems.push("sequence report: Reply rate should appear exactly once");
    for (const needle of ["Send rate", "Fail rate", "Close rate", "Queued", "Delivery issues"]) {
      if ((await countIn(seqKpi, new RegExp(needle, "gi"))) === 0) problems.push("sequence report lost " + needle);
    }

    // Item 2: chart axis labels use the same timezone as the activity feed (campaign tz, not the browser's Auckland).
    const tz = await page.evaluate(() => state.timezone);
    const eng = await (await fetch(base + "/api/campaigns/1/engagement")).json();
    const {points, bucket} = eng.timeline;
    const expectLabel = (t) => new Intl.DateTimeFormat("en-US", { timeZone: tz, month: "short", day: "numeric",
      ...(bucket === "hour" ? { hour: "numeric" } : {}) }).format(new Date((bucket === "hour" ? t : t + 43200) * 1000));
    const axis = (await page.locator("#campaign-engagement .eng-axis").allTextContents()).filter((t) => /[A-Z][a-z]{2} \d/.test(t));
    if (!axis.length) problems.push("chart axis has no date labels");
    else if (axis[0] !== expectLabel(points[0].t)) problems.push(`chart axis "${axis[0]}" != campaign-timezone "${expectLabel(points[0].t)}"`);
    const feed = await text("#campaign-activity-rows");
    if (!/\b(CST|CDT)\b/.test(feed)) problems.push("activity feed is not in the campaign timezone");
    const browserTz = await page.evaluate(() => Intl.DateTimeFormat().resolvedOptions().timeZone);
    if (browserTz === tz) problems.push("timezone check is meaningless: browser tz equals campaign tz");

    // The Sequence Builder is gone: #planner (and #planner/123) land in AI Campaign Studio, and no UI links to it.
    for (const old of ["#planner", "#planner/123"]) {
      await page.goto(base + "/" + old);
      await page.waitForFunction(() => location.hash === "#campaigns/assistant");
      if (!(await page.locator("#campaign-assistant").isVisible())) problems.push(old + " did not open Studio");
    }
    if (await page.locator("#campaign-planner-form, [data-view=planner], #bulk-email, #bulk-email-open, a[href^='#planner']").count())
      problems.push("Sequence Builder / Bulk email markup is still in the page");

    await page.goto(base + "/#campaigns/bulk/1");
    await waitFor("#bulk-engagement", "Open rate");
    
    const bulk = await text("#bulk-engagement");
    for (const needle of ["40.0%", "20.0%", "50.0%", "Read the newsletter"]) if (!bulk.includes(needle)) problems.push("bulk report missing " + needle);
    await page.screenshot({ path: path.join(SHOTS, "report-bulk-desktop.png"), fullPage: true });
    const bulkKpi = ["#bulk-report-rates", "#bulk-report-metrics", "#bulk-engagement .eng-kpis"];
    if ((await countIn(bulkKpi, /open rate/gi)) !== 1) problems.push("bulk report: Open rate should appear exactly once");
    if (/\bOpened\b/.test(await text("#bulk-report-metrics"))) problems.push("bulk report: old Opened card remains");
    for (const needle of ["Send rate", "Fail rate"]) if (!(await text("#bulk-report-rates")).includes(needle)) problems.push("bulk report lost " + needle);

    // Studio launch step: tracking checkboxes (default on) are sent to /schedule, shown in the review and the success summary.
    await page.goto(base + "/#campaigns/assistant");
    await page.locator("#assistant-manual").click();
    await page.selectOption("#af-list", { index: 1 });
    await page.locator("[data-stage-tab=message]").click();
    await page.locator("#assistant-draft [name=name]").fill("Browser check · tracking off");
    await page.locator("#assistant-draft [name=subject]").fill("Quick question");
    await page.locator("#assistant-draft [name=body]").fill("Hi {first_name}, can I send you a short idea? https://example.com/idea");
    await page.locator("[data-stage-tab=delivery]").click();
    await page.locator("#assistant-timing-form [name=track_opens]").waitFor();
    const studioOpens = page.locator("#assistant-timing-form [name=track_opens]"), studioClicks = page.locator("#assistant-timing-form [name=track_clicks]");
    if (!(await studioOpens.isChecked()) || !(await studioClicks.isChecked())) problems.push("Studio tracking checkboxes should default to checked");
    await waitFor("#assistant-facts", "Tracking");
    if (!(await text("#assistant-facts")).includes("Opens and link clicks")) problems.push("Studio review does not show the tracking choice");
    await studioOpens.uncheck();
    if (!(await text("#assistant-facts")).includes("Link clicks only")) problems.push("Studio review did not update after unchecking opens");
    await page.screenshot({ path: path.join(SHOTS, "studio-launch-tracking.png"), fullPage: true });
    const scheduled = page.waitForRequest((r) => r.method() === "POST" && /\/api\/campaigns\/bulk\/schedule$/.test(r.url()), { timeout: 8000 }).catch(() => null);
    await page.locator("#assistant-send").click();
    const scheduleRequest = await scheduled;
    const sentTracking = scheduleRequest && JSON.parse(scheduleRequest.postData() || "{}").tracking;
    if (!sentTracking || sentTracking.opens !== false || sentTracking.clicks !== true) problems.push("/schedule tracking is " + JSON.stringify(sentTracking));
    await waitFor("#assistant-success-summary", "Tracking");
    if (!(await text("#assistant-success-summary")).toLowerCase().includes("link clicks only")) problems.push("success summary does not show the tracking choice");

    // The success screen opens the Studio Results report, not the old bulk page.
    await page.locator("#assistant-report").click();
    await page.waitForFunction(() => /^#campaigns\/assistant\/results\/\d+$/.test(location.hash));
    await waitFor("#assistant-report-engagement", "Open rate");
    if (!(await text("#assistant-report-engagement")).includes("Off")) problems.push("Studio report should show Off for the campaign sent without open tracking");
    await page.screenshot({ path: path.join(SHOTS, "studio-results-report.png"), fullPage: true });

    // Studio Results list: every Studio campaign, rates, "Off" where tracking was disabled.
    await page.locator("#assistant-view-tabs [data-studio-view=results]").click();
    await page.waitForFunction(() => location.hash === "#campaigns/assistant/results");
    await waitFor("#assistant-results-rows", "tracking off");
    const resultsText = await text("#assistant-results-rows");
    for (const needle of ["Browser check", "Off", "%"]) if (!resultsText.includes(needle)) problems.push("Studio results list missing " + needle);
    for (const head of ["Sent", "Open rate", "Click rate", "Click-to-open", "Reply rate", "Status"])
      if (!(await text(".studio-results-table thead")).toLowerCase().includes(head.toLowerCase())) problems.push("Studio results list lacks column " + head);
    if ((await page.locator("#assistant-results-rows tr").count()) < 2) problems.push("Studio results list should list the seeded and new campaigns");
    await page.screenshot({ path: path.join(SHOTS, "studio-results-list.png"), fullPage: true });
    // Open the seeded campaign from the list and see its full report inside Studio; the bulk URL keeps working.
    await page.locator("#assistant-results-rows a", { hasText: /^(?!Browser check)/ }).first().click();
    await waitFor("#assistant-report-engagement", "Top links");
    if (!(await page.locator("#assistant-report-full").getAttribute("href")).startsWith("#campaigns/bulk/")) problems.push("report is missing the delivery-details link");

    // A saved segment sent to Studio ("use in campaign") arrives selected as the audience.
    const segment = await page.evaluate(() => api("/api/segments", { name: "Browser check segment", criteria: { filters: { region: ["US-OK"] } } }));
    await page.goto(base + "/#overview");
    await page.waitForFunction(() => typeof SegmentUI !== "undefined" && state);
    await page.evaluate((id) => SegmentUI.useInCampaign({ segment_id: id }), segment.id);
    await page.waitForFunction(() => location.hash === "#campaigns/assistant");
    await page.waitForFunction(() => document.querySelector("[data-aud-mode=segment]")?.getAttribute("aria-pressed") === "true");
    await page.waitForFunction((id) => document.querySelector("#assistant-segment-select")?.value === String(id), segment.id);

    await page.setViewportSize({ width: 375, height: 820 });
    await page.goto(base + "/#campaigns/1");
    await waitFor("#campaign-engagement", "Open rate");
    // Item 6: neither the report nor the workspace top bar (previously ~80px too wide) may overflow at 375px.
    const overflow = await page.evaluate(() => { const r = document.querySelector("#campaign-engagement"); return r.scrollWidth - r.clientWidth; });
    const pageOverflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    const barOverflow = await page.evaluate(() => { const b = document.querySelector(".workspace-bar"); return b.scrollWidth - b.clientWidth; });
    if (pageOverflow > 0) problems.push(`page overflowed by ${pageOverflow}px at 375px`);
    if (barOverflow > 0) problems.push(`workspace bar overflowed by ${barOverflow}px at 375px`);
    await page.screenshot({ path: path.join(SHOTS, "report-sequence-mobile.png"), fullPage: true });

    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto(base + "/#campaigns");
    await waitFor("body", "Click rate");
    await page.screenshot({ path: path.join(SHOTS, "campaigns-list-desktop.png"), fullPage: true });

    if (overflow > 0) problems.push(`engagement report overflowed by ${overflow}px at 375px`);
    if (problems.length) { console.error("PROBLEMS:\n" + problems.join("\n")); process.exitCode = 1; }
    else console.log("Engagement report browser check passed.");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
}
main().catch((e) => { console.error(e); process.exitCode = 1; });

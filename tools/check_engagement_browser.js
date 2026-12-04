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

    // Item 4: tracking checkboxes in the sequence builder are saved with the draft payload (and launch).
    await page.goto(base + "/#planner");
    await page.locator("#campaign-schedule-tab").click();
    const opens = page.locator("#campaign-planner-form [name=track_opens]"), clicks = page.locator("#campaign-planner-form [name=track_clicks]");
    if (!(await opens.isVisible()) || !(await clicks.isVisible())) problems.push("tracking checkboxes are not visible in the builder");
    else if (!(await opens.isChecked()) || !(await clicks.isChecked())) problems.push("tracking checkboxes should default to checked");
    else {
      await opens.uncheck();
      const saved = page.waitForRequest((r) => r.method() === "POST" && /\/api\/campaigns\/draft$/.test(r.url()), { timeout: 4000 }).catch(() => null);
      await page.locator("#campaign-save").click();
      const request = await saved;
      const tracking = request && JSON.parse(request.postData() || "{}").payload?.tracking;
      if (!tracking || tracking.opens !== false || tracking.clicks !== true) problems.push("draft payload tracking is " + JSON.stringify(tracking));
    }
    await page.screenshot({ path: path.join(SHOTS, "builder-tracking-toggle.png"), fullPage: true });

    await page.goto(base + "/#campaigns/bulk/1");
    await waitFor("#bulk-engagement", "Open rate");
    
    const bulk = await text("#bulk-engagement");
    for (const needle of ["40.0%", "20.0%", "50.0%", "Read the newsletter"]) if (!bulk.includes(needle)) problems.push("bulk report missing " + needle);
    await page.screenshot({ path: path.join(SHOTS, "report-bulk-desktop.png"), fullPage: true });
    const bulkKpi = ["#bulk-report-rates", "#bulk-report-metrics", "#bulk-engagement .eng-kpis"];
    if ((await countIn(bulkKpi, /open rate/gi)) !== 1) problems.push("bulk report: Open rate should appear exactly once");
    if (/\bOpened\b/.test(await text("#bulk-report-metrics"))) problems.push("bulk report: old Opened card remains");
    for (const needle of ["Send rate", "Fail rate"]) if (!(await text("#bulk-report-rates")).includes(needle)) problems.push("bulk report lost " + needle);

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

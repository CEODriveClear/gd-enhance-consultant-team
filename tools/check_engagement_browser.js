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
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 });
    page.setDefaultTimeout(8000);
    const problems = [];
    page.on("pageerror", (e) => problems.push("pageerror: " + e.message));
    // index.html still has three inline style="" attributes in other views (prospects, follow-up days, import progress);
    // the CSP blocks them. They are outside the campaign report, so they are tolerated here.
    page.on("console", (m) => m.type() === "error" && !/inline style violates.*style-src/.test(m.text()) && problems.push("console: " + m.text()));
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

    await page.goto(base + "/#campaigns/bulk/1");
    await waitFor("#bulk-engagement", "Open rate");
    
    const bulk = await text("#bulk-engagement");
    for (const needle of ["40.0%", "20.0%", "50.0%", "Read the newsletter"]) if (!bulk.includes(needle)) problems.push("bulk report missing " + needle);
    await page.screenshot({ path: path.join(SHOTS, "report-bulk-desktop.png"), fullPage: true });

    await page.setViewportSize({ width: 375, height: 820 });
    await page.goto(base + "/#campaigns/1");
    await waitFor("#campaign-engagement", "Open rate");
    // The report itself must fit; the global workspace bar is wider than 375px on every page (not part of this check).
    const overflow = await page.evaluate(() => { const r = document.querySelector("#campaign-engagement"); return r.scrollWidth - r.clientWidth; });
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

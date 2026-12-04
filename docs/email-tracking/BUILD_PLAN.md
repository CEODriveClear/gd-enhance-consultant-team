# Email engagement tracking — build plan

Goal: every campaign email we send reports **opens, clicks, click-to-open,
replies, unsubscribes, bounces and complaints** — unique and total, per
campaign, per step, per A/B variant, per link and over time — with bot and
privacy-proxy traffic filtered out.

Status file: `docs/email-tracking/STATUS.md` (each task appends a line when done).

---

## 1. What exists today (recon, 2026-12-04)

| Send path | Code | Opens | Clicks | Bounce / complaint |
| --- | --- | --- | --- | --- |
| Campaign Studio / bulk via **SMTP** (`SmtpBulk`) | `bulk_campaigns.py` → `mailbox.py:1262` | Own pixel `/o/{attempt}-{sig}.gif` (`bulk_campaigns.py:1715-1738`, `app.py:394`) | **None** | None (SMTP gives no feedback) |
| Campaign Studio / bulk via **SES** (`SesBulk`) | `ses_bulk.py:286` | **None** — SES send is text-only, `html_body` (and pixel) is dropped | **None** | Yes, via SNS (`bulk_campaigns.py:1980`) |
| Sequence-builder campaigns via **workspace mailbox SMTP** | `providers.py:103-118` | **None** | **None** | None |
| Sequence-builder campaigns via **Postmark** | `providers.py:119-135`, webhook `app.py:1132` | Postmark native, only if `TRACK_EMAIL_OPENS=true` (default false) | Postmark native, only if `TRACK_EMAIL_CLICKS=true` (default false) | Yes |

Data today: `messages.opened` / `messages.clicked` hold one first-event
timestamp. No event log, no totals, no per-link data, no bot filtering.
`campaign_metrics.py` already computes `open_rate`; there is no `click_rate`.
UI: `static/campaigns.js` shows open rate only.

## 2. Design

**One self-hosted tracking engine for every send path.** We instrument the
HTML ourselves right before handing it to any sender, and serve the pixel and
link redirects from our own app. Postmark's native tracking is switched off when
ours is on, so nothing is double-counted.

```
render_email() ──► tracking.instrument(html, text, ref) ──► sender (SMTP / SES / Postmark)
                     │ adds pixel <img src=/t/o/...>
                     │ rewrites <a href> → /t/c/...   (stores originals in email_links)
                     │ adds 1 hidden honeypot link
                     ▼
recipient opens/clicks ──► GET /t/o/... or /t/c/... ──► tracking.record(...)
                                                          │ verifies HMAC
                                                          │ classifies bot / proxy / human
                                                          │ inserts email_events row
                                                          │ updates messages.opened/clicked (first HUMAN event only)
                                                          ▼
campaign_metrics.engagement(...) ──► /api/campaigns/.../engagement ──► campaigns.js
```

### 2.1 Tracking refs and tokens

A **ref** names the email being tracked. Two kinds, because bulk inserts its
`messages` row *after* the send (`bulk_campaigns.py:1963`):

- `m{messages.id}` — sequence campaigns (row exists before send)
- `b{bulk_attempts.id}` — bulk/Studio sends (resolved via `messages.source_id = 'bulk-attempt:{id}'`)

Tokens (URL-safe, no user data in them):

- Open pixel: `/t/o/{ref}.{sig}.gif` where `sig = hex(HMAC-SHA256(key, "o:"+ref))[:32]`
- Click: `/t/c/{ref}.{idx}.{sig}` where `sig = hex(HMAC-SHA256(key, f"c:{ref}:{idx}"))[:32]`
- Key: random 32 bytes stored in new table `tracking_state(id=1, key TEXT)`, created on first use.
- The legacy `/o/{attempt}-{sig}.gif` route keeps working forever (old emails are in inboxes).

Click redirects go **only** to the URL stored in `email_links` for that
`(ref, idx)`. Invalid token → 404. Never accept a URL from the query string
(no open redirect).

### 2.2 Schema (add to `schema.sql` + `Desk.migrate()`)

```sql
CREATE TABLE IF NOT EXISTS tracking_state (id INTEGER PRIMARY KEY CHECK(id=1), key TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS email_links (
    ref TEXT NOT NULL,            -- 'm123' or 'b456'
    idx INTEGER NOT NULL,         -- 0..n-1 in document order; honeypot uses idx 999
    url TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',   -- anchor text, trimmed to 120 chars
    PRIMARY KEY (ref, idx)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS email_events (
    id INTEGER PRIMARY KEY,
    ref TEXT NOT NULL,
    message_id INTEGER,           -- filled when resolvable (may be NULL briefly for 'b' refs)
    contact_id INTEGER,
    campaign_id INTEGER,
    bulk_run_id INTEGER,
    step INTEGER NOT NULL DEFAULT 0,
    variant TEXT NOT NULL DEFAULT 'A',
    kind TEXT NOT NULL CHECK (kind IN ('open','click')),
    link_idx INTEGER,             -- clicks only
    at INTEGER NOT NULL,
    agent TEXT NOT NULL DEFAULT 'human' CHECK (agent IN ('human','proxy','bot')),
    agent_reason TEXT NOT NULL DEFAULT '',  -- 'apple_mpp','scanner_ua','too_fast','honeypot','burst','head', ...
    ua_class TEXT NOT NULL DEFAULT '',      -- 'gmail_proxy','apple_mail','outlook','browser','unknown'
    ip_hash TEXT NOT NULL DEFAULT ''        -- sha256(ip + daily salt)[:16]; raw IP never stored
);
CREATE INDEX IF NOT EXISTS email_event_ref ON email_events(ref, kind, at);
CREATE INDEX IF NOT EXISTS email_event_campaign ON email_events(campaign_id, kind, agent) WHERE campaign_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS email_event_bulk ON email_events(bulk_run_id, kind, agent) WHERE bulk_run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS email_event_contact ON email_events(contact_id, at DESC);
```

Add `messages.track_ref TEXT NOT NULL DEFAULT ''` so a `messages` row can be
joined to its events (bulk writes `b{attempt}`, sequence writes `m{id}`).

`messages.opened` / `messages.clicked` stay, as a cache of the **first human**
open/click. Existing queries keep working.

### 2.3 Bot / proxy classification (`tracking.classify`)

| Signal | Result |
| --- | --- |
| `HEAD` request | `bot` / `head` (redirect still served, nothing counted as human) |
| Empty UA, or UA matches scanner list (Barracuda, Mimecast, Proofpoint, Symantec, Microsoft Defender/ATP "SafeLinks", Cisco IronPort, FireEye, Trend Micro, `python-`, `curl`, `Go-http-client`, `Java/`, `HeadlessChrome`, `bot`, `crawler`, `spider`) | `bot` / `scanner_ua` |
| Open from Apple Mail Privacy Protection (UA exactly `Mozilla/5.0` with no other tokens, or Apple proxy fingerprint) | `proxy` / `apple_mpp` |
| `GoogleImageProxy`, Yahoo/Outlook image proxies | `human` (these fetch on real open) |
| Click < 10 s after the send time | `bot` / `too_fast` |
| ≥ 3 different links on the same ref clicked within 2 s | all of them `bot` / `burst` |
| Honeypot link (idx 999, hidden) clicked | `bot` / `honeypot`; also re-flag that ref's events within ±10 s as `bot` |

A **human click implies an open**: if a ref has a human click but no human open,
metrics count it as opened (and `messages.opened` is set).

Dedup: ignore an event if the same `(ref, kind, link_idx, ip_hash)` was recorded
in the last 60 s.

### 2.4 Metric definitions (single source of truth: `campaign_metrics.py`)

Denominator for every rate is **`sent`** = accepted minus bounced/failed/rejected
(already computed in `finalize`). Unique counts are distinct contacts.

| Field | Meaning |
| --- | --- |
| `opened` | contacts with a human open **or** human click |
| `opens_total` | human open events |
| `machine_opens` | `proxy` open events (Apple MPP) — shown separately, not in rates |
| `clicked` | contacts with a human click |
| `clicks_total` | human click events |
| `open_rate` | opened / sent |
| `click_rate` | clicked / sent |
| `ctor` (click-to-open) | clicked / opened |
| `reply_rate` | replied / sent |
| `unsubscribed`, `unsubscribe_rate` | contacts opted out after this campaign's send / sent |
| `bounce_rate`, `complaint_rate` | bounced or complained messages / attempts |

> Decision: `open_rate` and `reply_rate` move from `/reached` to `/sent` to match
> industry convention. Update the docstring and `test_campaign_metrics.py`.

### 2.5 API contract (T4 builds it, T5 consumes it — build against this exactly)

`GET /api/campaigns/{id}/engagement` (sequence campaign) and
`GET /api/campaigns/bulk/{id}/engagement` (Studio/bulk run). Optional
`?bucket=hour|day` (default: `hour` if first send < 72 h ago, else `day`).

```json
{
  "tracking": {"opens": true, "clicks": true},
  "totals": {"sent": 0, "delivered": 0, "opened": 0, "opens_total": 0, "machine_opens": 0,
             "clicked": 0, "clicks_total": 0, "replied": 0, "unsubscribed": 0,
             "bounced": 0, "complained": 0,
             "open_rate": 0.0, "click_rate": 0.0, "ctor": 0.0, "reply_rate": 0.0,
             "unsubscribe_rate": 0.0, "bounce_rate": 0.0, "complaint_rate": 0.0},
  "steps":    [{"step": 0, "...same keys as totals": 0}],
  "variants": {"A": {"...same keys as totals": 0}, "B": {"...": 0}},
  "links":    [{"url": "https://...", "label": "Book a call", "clicked": 0, "clicks_total": 0, "share": 0.0}],
  "timeline": {"bucket": "hour", "points": [{"t": 1764806400, "opens": 0, "clicks": 0}]},
  "recent":   [{"at": 1764806400, "kind": "click", "contact_id": 1, "name": "Alice",
                "email": "alice@acme.test", "url": "https://...", "agent": "human"}]
}
```

`recent` = last 50 events, humans first-class, bots included only with `?include_bots=1`.
`GET /api/contacts/{id}/engagement` returns that contact's `recent`-style list (last 100).
Existing `/api/campaigns/performance` gains `clicked`, `click_rate`, `ctor`,
`unsubscribe_rate` in every metrics dict.

### 2.6 Settings

In `desk.py` `Settings`:

- `TRACK_EMAIL_OPENS` (default **true** now) and `TRACK_EMAIL_CLICKS` (default **true**) — global switches for all paths. `TRACK_BULK_OPENS` stays as an alias read for backward compatibility.
- `TRACKING_BASE_URL` (default `PUBLIC_URL`) — lets us point a custom tracking domain (CNAME, e.g. `t.ourdomain.com`) at the app for better deliverability.
- `TRACK_PERSONAL_EMAILS` (default false) — Unibox 1:1 replies are not tracked unless on.
- `TRACKING_RETENTION_DAYS` (default 395) — nightly purge of older `email_events`; `messages.opened/clicked` caches remain.
- Per-campaign override: `campaigns.tracking_json` / `bulk_runs.tracking_json` = `{"opens": bool, "clicks": bool}` (default `{}` = follow global).

Postmark: when our engine is on, send `TrackOpens: false`, `TrackLinks: "None"`.
Keep handling Postmark `Open`/`Click` webhooks (old mail) by calling `tracking.record_external(...)`.

### 2.7 Instrumentation rules (`tracking.instrument`)

- Rewrite only `href` values starting `http://` or `https://`.
- Never rewrite: `mailto:`, `tel:`, `#anchors`, the unsubscribe URL, links already under `/t/c/`, and anything inside `<head>`.
- Preserve every other attribute and the original anchor text exactly.
- Same URL appearing twice gets two indexes (so we know *which* button was clicked).
- Plain-text part: replace bare `http(s)://` URLs with the tracked URL for the same idx; do not touch the `Unsubscribe:` line.
- Append the pixel just before `</body>` (or at end if none) and the honeypot link
  `<a href="{tracked idx 999}" style="display:none!important;max-height:0;overflow:hidden" aria-hidden="true" tabindex="-1"></a>`.
- Use `html.parser` (stdlib) or careful regex on `<a ... href="...">` — no new dependencies.
- Must be idempotent (instrumenting twice changes nothing).

---

## 3. Tasks

Waves run in order. Tasks inside a wave run in parallel. Each task: own branch
off `main` (after the previous wave is merged), own tests, all existing tests
green (`python -m unittest discover -p "test_*.py"`), then append to `STATUS.md`.
**Only touch the files listed under "Owns".** If you need a change in another
task's file, note it in your PR description instead of making it.

### Wave 1 — Foundation (1 agent, must merge before Wave 2)

**T1 · Tracking core**
- Owns: new `tracking.py`, new `test_tracking.py`, `schema.sql`, `desk.py` (`migrate()` and `Settings` only).
- Build: §2.1 tokens, §2.2 schema + migration, §2.3 `classify`, §2.7 `instrument`, and `record` / `record_external` / `resolve_ref` / `purge_old`.
- Public interface (others code against this — do not change names):
  ```python
  class Tracker:
      def __init__(self, desk): ...
      def enabled(self, kind, overrides=None) -> bool          # kind: 'opens'|'clicks'
      def instrument(self, ref, html, text, *, unsubscribe_url="", opens=True, clicks=True) -> tuple[str, str]
      def open_url(self, ref) -> str
      def record(self, kind, token, *, method, user_agent, ip, at=None) -> str | None   # returns redirect URL for clicks, None if invalid
      def record_external(self, message_id, kind, *, at=None, url="", user_agent="")    # Postmark webhooks
      def legacy_open(self, token, *, user_agent, ip) -> bool                           # old /o/{attempt}-{sig}.gif
      def resolve_ref(self, db, ref) -> dict | None   # {message_id, contact_id, campaign_id, bulk_run_id, step, variant, sent_at}
      def purge_old(self) -> int
  ```
  Attach as `desk.tracking = Tracker(desk)` in `Desk.__init__`.
- Tests: token tamper → rejected; instrument keeps unsubscribe/mailto untouched; idempotent; every bot rule; dedup window; click-implies-open; `messages.opened/clicked` only set by human events; `b`-ref resolves after the bulk message row exists and backfills `message_id` on earlier events.

### Wave 2 — Wiring, metrics, UI (4 agents in parallel)

**T2 · Public endpoints**
- Owns: `app.py` (public route block near line 394 and `postmark_event` only), new `test_tracking_http.py`.
- Add `GET|HEAD /t/o/{ref}.{sig}.gif` and `GET|HEAD /t/c/{ref}.{idx}.{sig}`. Keep `/o/...` working via `tracker.legacy_open`.
- Pixel: always 200 + GIF, headers `Cache-Control: no-store, no-cache, must-revalidate, private`, `Pragma: no-cache`.
- Click: 302 to stored URL, `Cache-Control: no-store`, `Referrer-Policy: no-referrer`; bad token → 404 page, never a redirect.
- Pass `self.command`, UA and client IP (respect existing proxy/forwarded-IP handling in `app.py`) to `record`. Per-IP rate limit: > 120 hits/min → still serve, but skip recording.
- Route Postmark `Open`/`Click` webhooks through `tracker.record_external`.
- Tests: real HTTP server like `test_studio_http.py`.

**T3 · Send-path wiring**
- Owns: `bulk_campaigns.py` (send function ~line 1900-1970 only; do **not** touch report code ~1620-1700), `ses_bulk.py`, `mailbox.py` (`SmtpBulk` only), `providers.py`, `desk.py` (render/dispatch around lines 1240-1360 only), `test_tracking_send.py`.
- Replace `with_pixel` / `open_pixel` use with `desk.tracking.instrument(...)` (keep the old methods for legacy tests or delete them and update their tests).
- **SES:** send `Body.Html` as well as `Body.Text` (pass `html_body` through `SesBulk.send`). This is what turns on SES open/click tracking at all.
- Sequence campaigns: instrument with `m{message_id}` before `providers.send`; store `messages.track_ref`. Bulk: `b{attempt}`; set `track_ref` when inserting the message row.
- Store the **un-instrumented** HTML in `messages.body_html` (so the CRM preview never fires the pixel), as bulk already does with `stored_html`.
- Postmark: `TrackOpens` false / `TrackLinks` `"None"` when our engine is enabled.
- Skip instrumentation for: test sends, Unibox personal replies (unless `TRACK_PERSONAL_EMAILS`), and campaigns whose `tracking_json` turns it off.
- Tests: each sender (fake SMTP, stubbed SES client, stubbed Postmark) receives instrumented HTML; preview/stored HTML is clean; A/B variant B instrumented; test sends untouched.

**T4 · Metrics + API**
- Owns: `campaign_metrics.py`, `campaigns.py` (`report` only), `bulk_campaigns.py` (report code ~1620-1700 only), `app.py` (`/api/...engagement` routes only), `test_campaign_metrics.py`, new `test_engagement_api.py`.
- Implement §2.4 in `finalize` + `desk_metrics` + `bulk_metrics`, and a new `engagement(db, *, campaign_id=None, bulk_run_id=None, bucket=None, include_bots=False)` returning §2.5 exactly. Add `contact_engagement(db, contact_id)`.
- Count from `email_events` (agent='human'); fall back to `messages.opened/clicked` for messages with no events (pre-launch history).
- Performance: seed 200k events + 50k messages in a test; `engagement()` for one campaign must finish < 300 ms. Add indexes in a note for T1's file if needed (or a migration in your own module).

**T5 · Campaign analytics UI**
- Owns: `static/campaigns.js`, `static/campaigns.css`, `static/index.html` (campaign report section only).
- Build against §2.5 (use a hard-coded fixture until T4 merges; delete it before finishing).
- Report page: KPI row (Sent, Open rate, Click rate, CTOR, Reply rate, Unsubscribe rate, Bounce rate) each with the raw count under it; "Machine opens (Apple Privacy)" shown as a muted note, not a rate.
- Opens & clicks over time chart (two series, hour/day toggle), per-step table, A vs B comparison with the leader highlighted when both have ≥ 100 sent, top-links table (label, URL, clickers, total, share bar), recent-activity feed with "Show bot traffic" toggle.
- Campaigns list: add Click rate column next to Open rate. Show "Off" when tracking is disabled for that campaign (pattern already at `campaigns.js:211`).
- Follow existing CSP rules (no inline scripts/styles), existing design tokens in `static/tokens.css`. Read the `dataviz` skill before drawing the chart.

### Wave 3 — Finish (2 agents in parallel)

**T6 · Settings, contact timeline, lead signals**
- Owns: `static/desk.js` + `static/index.html` (Settings view only, near `settings-mailboxes`), `static/bulk-campaigns.js` (launch form toggle only), `static/unibox.js`/`unibox.py` (contact activity panel only), `segments.py`, `desk.py` (nightly job hook only), `test_tracking_settings.py`.
- Note: T5 also edits `static/index.html` (campaign report section). Different sections, so the merge is clean; rebase on `main` before opening the PR.
- Settings panel: global open/click toggles, tracking domain field with a CNAME check, retention days. Per-campaign toggles in the campaign builder + Studio launch form (writes `tracking_json`).
- Contact view / Unibox side panel: engagement timeline from `/api/contacts/{id}/engagement`.
- Lead signal: mark contact "hot" (existing lead-status/tag mechanism — do not invent a new one) when, within 7 days, they have ≥ 3 human opens or any human click on a non-unsubscribe link. Add "Opened", "Clicked", "Did not open" as segment filters in `segments.py`.
- Nightly: call `tracking.purge_old()`.

**T7 · Integration QA + docs**
- Owns: `README.md` (tracking section), `docs/email-tracking/STATUS.md`, `demo_data.py`, new `test_tracking_e2e.py`.
- Demo data: seed realistic opens/clicks/bots so the UI is populated in demo mode; extend `demo_open` with a demo click.
- E2E test: launch a bulk run and a sequence campaign in demo mode → fetch the pixel and a click URL over HTTP → hit with a scanner UA and Apple MPP UA → assert `/engagement` numbers exactly.
- Playwright smoke: report page renders with demo data, no console errors (Chromium is preinstalled; see repo `tools/check_people_search_browser.py` for the pattern).
- README: how tracking works, what counts as an open/click, why Apple opens are separate, custom tracking domain setup, privacy/retention, how to turn it off.

---

## 4. Definition of done

- All four send paths produce opens and clicks in `email_events` (verified by T3 + T7 tests).
- Campaign report shows open rate, click rate, CTOR, reply, unsubscribe, bounce, complaint; per step, per variant, per link, over time.
- Scanner and Apple MPP traffic do not inflate rates; a test proves each rule.
- No open redirect; tampered tokens 404; raw IPs never stored.
- Old emails' `/o/...gif` pixels still record.
- Full test suite green.

## 5. Out of scope (later)

Revenue attribution per link, geo/device breakdowns, AMP email, SMS link tracking,
external ESP webhooks beyond Postmark/SES.

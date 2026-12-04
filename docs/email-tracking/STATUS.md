# Status

## Completed

- Plan written (`BUILD_PLAN.md`)
- T1 · Tracking core: `tracking.py` (`Tracker` + `classify`), tracking schema/migrations, tracking `Settings`, `desk.tracking` attached; 64 tests in `test_tracking.py`.
- T2 · Public endpoints: `/t/o`, `/t/c` (GET/HEAD), legacy `/o` via `legacy_open`, per-IP rate limit, Postmark Open/Click via `record_external` (`app.py`); 13 tests in `test_tracking_http.py`.
- T3 · Send-path wiring: `Tracker.instrument` now runs before every sender (SMTP bulk, SES bulk, sequence via mailbox SMTP / Postmark); SES sends `Body.Html`; `messages.track_ref` set (`m{id}` / `b{attempt}`); stored HTML stays clean; Postmark native tracking off; personal/test mail and `tracking_json` opt-outs honoured; 17 tests in `test_tracking_send.py`.
- T4 · Metrics + API: `campaign_metrics.py` (`finalize` rates on `sent`, `engagement()`, `contact_engagement()`, `breakdown()`, report indexes), `GET /api/campaigns/{id}/engagement`, `/api/campaigns/bulk/{id}/engagement`, `/api/contacts/{id}/engagement`, `/api/campaigns/performance` gains `clicked`/`click_rate`/`ctor`/`unsubscribe_rate`; campaign + bulk `report` use event-based opens/clicks; 24 tests in `test_engagement_api.py`; `engagement()` ≈ 215 ms on 200k events / 50k messages.
- T5 · Campaign analytics UI: engagement KPIs, opens/clicks chart (hour/day + table view), per-step, A vs B, top links, recent feed with bot toggle on both report pages; Click rate column in the campaigns list. 

- Wave 2 integrated: T2–T5 merged; T5 fixture removed (UI now calls the real `/engagement` API); T4 report indexes moved into `schema.sql`. 231 tests pass.
- T6 · Settings, contact timeline, lead signals: `tracking_settings.py` (DB-persisted tracking settings over env defaults, per-campaign `tracking_json` writer, CNAME check, hot-lead marking via `lead_status='interested'`, nightly purge hook `Desk.tracking_nightly`); Settings → Email Tracking tab, Studio launch toggles, Unibox contact email-activity timeline; Opened / Clicked / Did-not-open predicates in `segments.py`; 23 tests in `test_tracking_settings.py` (254 total pass).
- T7 · Integration QA + docs: `test_tracking_e2e.py` (4 tests: bulk and sequence sends → pixel/click over HTTP as human, scanner and Apple MPP → exact `/engagement` numbers), `demo_data.seed_engagement` (sample campaign + Studio run with opens/clicks/proxy/bot traffic), `tools/check_engagement_browser.js` (Playwright: both report pages render, no console errors, no overflow at 375px; screenshots in `docs/email-tracking/screenshots/`), README tracking section. No UI bugs found in `campaigns.js`/`campaigns.css`.

- Wave 3 integrated: T6 + T7 merged. Bulk per-run tracking choice now saved atomically with the run (was a follow-up call that could race the first sends). 259 tests pass.

- Follow-ups (T8):
  - Report KPIs consolidated: sequence and Studio report pages no longer repeat Open rate / Reply rate or the Recipients opened / clicked / replied cards; the engagement row (denominator `sent`) owns them. Send, Fail, Close, Queued, Opted out, Delivery issues stay. Overview summary unchanged.
  - Chart axis, table and tooltips use `campaignDate` (same timezone as the activity feed, `state.timezone`). Day buckets are UTC-aligned and labelled at midday.
  - Engagement audience filter (Opened / Clicked / Did not open): `criteria.engagement` via `desk.prospect_criteria` → `audience_source` (sequence campaigns, Studio, saved segments); selector in the segment builder and the sequence builder's inline filters; scale roll-ups are bypassed when it is set.
  - Sequence builder "Track opens" / "Track link clicks": sent in the draft payload and written to `campaigns.tracking_json` inside the launch transaction (`queue_campaign`), no follow-up call.
  - `Desk.demo_open(message_id, click=True)` / `POST /api/demo/open {click: true}` simulates a human click on the first tracked link; "Simulate click" button in the demo thread view.
  - Inline `style=""` removed from `index.html` (classes in `style.css`); workspace bar wraps at narrow widths (no overflow at 375px).
  - Tests: `test_tracking_followups.py` (9); `tools/check_engagement_browser.js` covers items 1, 2, 4, 6.

## Studio-only campaigns (branch `claude/studio-only-campaigns`)

- Tracking in Studio: **Track opens** / **Track link clicks** (default on) on the Domain & Launch step, sent as `tracking` to `POST /api/campaigns/bulk/schedule` (`{}` when both are on), shown in the delivery review and the success summary.
- Studio **Results** view (`#campaigns/assistant/results`, `static/campaign-results.js`): all Studio campaigns with sent, open/click/click-to-open/reply rate and status ("Off" where tracking was disabled); `#campaigns/assistant/results/{id}` shows the full engagement report via `window.CampaignEngagement.mount` (the same `mountEngagement` as the legacy report pages). The success screen's "View campaign & stats" opens it. `#campaigns/bulk/{id}` still works.
- Removed UI: Sequence Builder (`#planner` page, nav links, command-palette entry, planner code in `campaigns.js`) and the Bulk email pop-up (`#bulk-email`, `bulk-campaigns.js`). `#planner` and `#planner/...` redirect to Studio. Territory "Use in campaign" and `SegmentUI.useInCampaign({segment_id | criteria})` open Studio with that audience selected.
- Kept: sequence campaign backend, desk dispatch of queued follow-ups, `/api/campaigns/{id}` report and the read-only report page. No tables or rows were deleted. The sequence-builder tracking toggle noted under T8 now lives only in the backend (`tracking_json` on `campaigns`).
- Tests: `test_studio_only_campaigns.py` (markup/script consistency); `tools/check_engagement_browser.js` now covers the Studio launch checkboxes, the `/schedule` payload, Results list and report, segment handoff and the `#planner` redirect.

## Remaining (follow-ups)

- Remove the sequence-builder backend that no UI reaches any more once no sequence campaign has queued follow-ups (list in the branch summary).

## Code review fixes

- Open/click/reply/unsubscribe rates now divide by unique recipients, not messages (a 3-step sequence no longer shows a third of the real rate).
- "Did not open" excludes contacts whose only tracked emails failed or bounced.
- Rate limit is per IP + email, so shared Gmail/Apple/Outlook image-proxy IPs no longer drop real opens.
- Yahoo Slurp (a crawler) is classed as a bot, not a human proxy.
- Demo "Simulate open" writes a real tracking event.
- Nightly purge retries if it fails (timestamp set only after success).
- Campaigns list shows "Off" for campaigns with tracking turned off.
- HEAD on an unknown tracked link returns no body.
- Retention: link destinations are kept on purpose so links in old emails still work (documented).


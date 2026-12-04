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

## Remaining

- Wave 3: T6, T7

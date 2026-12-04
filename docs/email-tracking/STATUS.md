# Status

## Completed

- Plan written (`BUILD_PLAN.md`)
- T1 · Tracking core: `tracking.py` (`Tracker` + `classify`), tracking schema/migrations, tracking `Settings`, `desk.tracking` attached; 64 tests in `test_tracking.py`.
- T2 · Public endpoints: `/t/o`, `/t/c` (GET/HEAD), legacy `/o` via `legacy_open`, per-IP rate limit, Postmark Open/Click via `record_external` (`app.py`); 13 tests in `test_tracking_http.py`.
- T3 · Send-path wiring: `Tracker.instrument` now runs before every sender (SMTP bulk, SES bulk, sequence via mailbox SMTP / Postmark); SES sends `Body.Html`; `messages.track_ref` set (`m{id}` / `b{attempt}`); stored HTML stays clean; Postmark native tracking off; personal/test mail and `tracking_json` opt-outs honoured; 17 tests in `test_tracking_send.py`.
- T4 · Metrics + API: `campaign_metrics.py` (`finalize` rates on `sent`, `engagement()`, `contact_engagement()`, `breakdown()`, report indexes), `GET /api/campaigns/{id}/engagement`, `/api/campaigns/bulk/{id}/engagement`, `/api/contacts/{id}/engagement`, `/api/campaigns/performance` gains `clicked`/`click_rate`/`ctor`/`unsubscribe_rate`; campaign + bulk `report` use event-based opens/clicks; 24 tests in `test_engagement_api.py`; `engagement()` ≈ 215 ms on 200k events / 50k messages.

## Remaining

- Wave 2: T2, T3, T4, T5
- Wave 3: T6, T7

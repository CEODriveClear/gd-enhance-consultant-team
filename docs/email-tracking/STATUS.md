# Status

## Completed

- Plan written (`BUILD_PLAN.md`)
- T1 · Tracking core: `tracking.py` (`Tracker` + `classify`), tracking schema/migrations, tracking `Settings`, `desk.tracking` attached; 64 tests in `test_tracking.py`.
- T4 · Metrics + API: `campaign_metrics.py` (`finalize` rates on `sent`, `engagement()`, `contact_engagement()`, `breakdown()`, report indexes), `GET /api/campaigns/{id}/engagement`, `/api/campaigns/bulk/{id}/engagement`, `/api/contacts/{id}/engagement`, `/api/campaigns/performance` gains `clicked`/`click_rate`/`ctor`/`unsubscribe_rate`; campaign + bulk `report` use event-based opens/clicks; 24 tests in `test_engagement_api.py`; `engagement()` ≈ 215 ms on 200k events / 50k messages.

## Remaining

- Wave 2: T2, T3, T4, T5
- Wave 3: T6, T7

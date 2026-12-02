# Studio Production Portal — Repository Map

This document maps how the separate **Production Pipeline Portal** (`/studio`) integrates into the existing GD Enhance Consultant Team repository without coupling to or leaking sales CRM data.

## Existing CRM Architecture
- **HTTP server & router:** Python 3.11 standard-library `ThreadingHTTPServer` in [app.py](../../app.py).
- **Database:** SQLite with WAL mode, serialized write lock, and additive startup migrations managed in [desk.py](../../desk.py) from [schema.sql](../../schema.sql).
- **Accounts & sessions:** Multi-user accounts in [users.py](../../users.py) backed by `users` and `sessions` tables in [schema.sql](../../schema.sql) with HttpOnly `ADMIN_COOKIE` sessions.
- **Public tokenized links:** Existing unauthenticated token routes (`/book/<token>`, `/pay/<token>`, `/unsubscribe/<token>`) in [app.py](../../app.py) establish the exact pattern for zero-login client review links (`/review/<token>`) and client intake forms (`/intake/<token>`).
- **Frontend:** Plain HTML, CSS, and deferred JavaScript in `static/`, sharing design tokens in [static/tokens.css](../../static/tokens.css) and [static/workspace-brand.css](../../static/workspace-brand.css), with no frontend build step required.
- **Background workers:** Daemon threads backed by persistent SQLite queues in `app.py` (CSV import, outreach queue, discovery, people search). Studio automation timers and media thumbnail/transcode jobs follow the exact same worker pattern.

## Portal Separation Strategy

The Studio Portal lives in the **same Git repository and SQLite database** (so won CRM prospects can convert into Studio Brands in one click), while operating as a **strictly separate portal** at `/studio`:

| Component | Path & Integration |
| --- | --- |
| Portal entry & shell | `/studio` → `static/studio.html`, `static/studio.css`, `static/studio-app.js` |
| Pipeline views | `static/studio-list.js`, `static/studio-board.js`, `static/studio-files.js`, `static/studio-workload.js`, `static/studio-calendar.js`, `static/studio-projects.js`, `static/studio-analytics.js` |
| Task & video review player | `static/studio-player.js`, `static/studio-player.css` (frame-accurate timeline, canvas draw, version compare, brief & comments) |
| Zero-login client portal | `/review/<token>` → `static/studio-review.html`, `static/studio-review.js`; `/intake/<token>` → `static/studio-intake.html` |
| Backend package | `studio/` (`service.py`, `pipeline.py`, `review.py`, `media.py`, `automations.py`, `acl.py`, `onboarding.py`) |
| HTTP & auth wiring | Dedicated `/studio`, `/review/<token>`, `/intake/<token>`, and `/api/studio/*` routes in [app.py](../../app.py) |
| Role enforcement | Extend `users.role` in [users.py](../../users.py) and [schema.sql](../../schema.sql) to `('admin','rep','supervisor','editor')` plus `sub_role` and `studio_project_acl` |
| Database tables | Additive `studio_*` tables in [schema.sql](../../schema.sql) |
| Background worker | `studio/automations.py` timer loop + optional `studio/media.py` thumbnail/HLS worker registered alongside existing daemons in [app.py](../../app.py) |
| Automated tests | `test_studio_pipeline.py`, `test_studio_acl.py`, `test_studio_review.py` using Python `unittest` + `node --check` on `static/studio-*.js` |

## Access Boundary Rules
1. **Admins** can switch freely between the Sales CRM (`/`) and the Studio Portal (`/studio`) via a top-bar portal switcher.
2. **Sales Reps (`rep`)** remain scoped to the Sales CRM (`/`) and can trigger "Handoff to Studio" on closed-won prospects.
3. **Supervisors (`supervisor`)** land in `/studio`, can manage brands, projects, tasks, editor assignments, internal approvals, and client share links, and are blocked (`403`) from Sales CRM routes (`/api/prospects`, `/api/campaigns`, `/api/unibox`, `/api/leadfinder/*`).
4. **Editors (`editor`)** land in `/studio`, see **only** the brands/projects/tasks granted via `studio_project_acl` or direct task assignment, cannot see client pricing/retainers or internal HQ boards unless explicitly granted, and are blocked (`403`) from all Sales CRM routes.
5. **Clients / Guests** require **zero login** for review links (`/review/<token>`) and intake forms (`/intake/<token>`). They see only shared cuts/versions, client-visible comments, and Approve / Request Revisions actions — never internal chats, internal-only comments, editor identities (configurable), or other clients' brands.

# Lead Finder repository map

Python 3.11 standard-library HTTP server and REST router live in `app.py`.
The browser uses plain HTML, CSS and deferred JavaScript, with hash routing
and the authenticated request wrapper in `static/desk.js`. Components share the
CRM theme in `static/workspace-brand.css`. There is no frontend state dependency.

One installation is one shared workspace. `app.py` authenticates a shared admin
in production and isolates local demo access. There are no per-user accounts.
`desk.py` manages SQLite connections and additive startup migrations from
`schema.sql`. Its write context uses a serialized SQLite transaction.
The app runs daemon workers with persistent SQLite queues for CSV imports,
campaign messages and business discovery. Follow the existing worker lifecycle
with a separate table and worker for People Search jobs.

| Component | Path and integration |
| --- | --- |
| Search UI, filters, results, conversion | `static/people-finder.js`, `static/people-finder.css`, `static/index.html` |
| REST and authorization | `app.py`, `people_search/service.py` |
| Filter state and taxonomy | `people_search/filters.py`, `docs/leadfinder/filter-taxonomy.json` |
| Search provider, hosted waterfall contract | `people_search/providers.py`, mock and public API adapters |
| AI filters and place resolution | `people_search/assist.py` |
| Credit ledger, job queue, histories, suppression | Additive tables in `schema.sql` |
| Ledger transitions and worker | `people_search/imports.py`, existing thread lifecycle from `app.py` |
| Destination lists and contacts | Existing `lists`, `prospects`, `prospect_profiles`, `contacts`, `list_members` and `prospect_lists` |
| Campaigns | Existing `campaigns.py` and `campaign_drafts` |
| Enrichment and demo waterfall | `people_search/enrichment.py`, hosted waterfall in live mode |
| Automated tests | Existing Python `unittest` discovery and Node syntax checks for browser JS |

The current business search stays available. People Search uses the new
`/api/leadfinder` namespace, alongside the existing `/api/lead-finder` routes.

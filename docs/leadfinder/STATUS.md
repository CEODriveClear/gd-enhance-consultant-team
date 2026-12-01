# Status

## Completed

- Phase 0 — CRM integration and workspace recon
- Phase 1 — validated filters and URL state
- Phase 2 — mock catalog and public API preview adapter
- Phase 3 — People Search workspace and result selection
- Phase 4 — conversion, destination and estimate controls
- Phase 5 — transactional mock credit ledger
- Phase 6 — background import, CRM list write, and deduplication
- Phase 7 — saved, recent, suggested and AI-assisted searches
- Phase 8 — provider ordering, mock list enrichments, history, and AI columns
- Phase 11 — suppression, scoped deletion, limits, metrics, and verification

## Remaining

No mock-build phases remain. Phases 9 and 10 were skipped as requested. Local and creator search, company-list builds and campaign agents were part of Phase 10.

## Live verification

The public v2 adapter was exercised with stubbed HTTP responses. Preview, Places, AI, credit settlement and list enrichment were tested without reaching paid services. Before enabling live mode for regular use, verify the key scopes with a free preview and run one one-profile conversion. Compare the resulting profile and provider charge.

The public API has no documented exact-row selection, job-listing exclusion, lead-quality filters or current paid-balance endpoint. Those controls use mock mode. Post-import enrichment and its auto-update use simulated list data. The live adapter configures email waterfall, company details and optional AI output at conversion. Existing mixed CRM lists do not sync to the provider.

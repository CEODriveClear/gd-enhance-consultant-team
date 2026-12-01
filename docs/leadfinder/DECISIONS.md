# Decisions

- Workspace identity — use the existing installation and admin login because the CRM has a shared workspace and no per-user accounts.
- Queue — use an additive SQLite queue with the existing worker lifecycle because the app already runs persistent jobs that way.
- Existing Lead Finder — add People Search alongside Business Search because the current search and its saved data must remain usable.
- Provider contract — use the public v2 documentation at developer.instantly.ai. Job-listing exclusions, lead-quality counts, and exact selected-row conversion are mock-only because those controls lack public SuperSearch parameters.
- Search links — keep state after the CRM hash route at #leads/people?q=… because the existing app uses a hash router and this keeps history navigation intact.
- Destinations — reuse customer lists, and make the campaign option create an unsent CRM draft pointing at that list. Campaign agents belong to skipped Phase 10.
- Demo billing — store quarter-credit units and reserve the maximum possible charge up front because a partner hit can cost more than the indicative 1.5-credit email quote. Production billing stays with the provider.
- Import records — leave new email addresses unconsented, preserve existing permission, and create no sends. Resume read operations after a restart. Require review if a live creation request may have been accepted before the response was saved.
- Search library — save filters in the shared workspace and retain 25 recent unique queries. The CRM has no separate user records.
- AI and places — mock mode always uses canned fixtures. Live mode optionally uses OPENAI_API_KEY and GOOGLE_PLACES_API_KEY with server-side validation and the existing model setting.
- Existing-list enrichment — run it on local sample fixtures and store simulated outputs separately from CRM contact details. Live enrichment runs at conversion because CRM lists can mix local profiles and multiple remote lists and the public API targets a remote resource.
- Waterfall — retain the order and enabled state centrally, and snapshot the enabled steps into each conversion. Demo waterfalls only return reserved .example addresses.
- Live credits — use the provider as the paid billing authority. The public v2 reference does not document the balance endpoint from the study, so the CRM tracks demo balances and exposes live import activity without presenting an unverified paid balance.
- Deletion — remove People Search data and block future imports using hashed identifiers. Remove a CRM prospect only when this feature created it and there is no independent contact permission or CRM history to retain.
- Rate limiting — apply rolling request windows to the existing shared workspace and expose aggregate telemetry in Customer lists → People Search settings. Keep personal data out of audit events.
- Verification — run the existing unittest suite and a Playwright browser flow on a temporary SQLite database. No production dependency was added.

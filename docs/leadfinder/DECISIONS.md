# Decisions

- Workspace identity — use the existing installation and admin login because the CRM has a shared workspace and no per-user accounts.
- Queue — use an additive SQLite queue with the existing worker lifecycle because the app already runs persistent jobs that way.
- Existing Lead Finder — add People Search alongside Business Search because the current search and its saved data must remain usable.

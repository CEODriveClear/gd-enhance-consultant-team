# Lead Finder for our CRM ‚Äî build plan (for Codex)

Goal: add a lead-search and lead-buying feature to our CRM that matches Instantly's
Lead Finder feature for feature: same filters, same search ‚Üí preview ‚Üí convert flow,
same credit logic, same waterfall email enrichment.

Companion file: `filter-taxonomy.json` (every dropdown option list, taken from
Instantly's public API reference).

Studied on 2026-11-30 from three sources. Each claim below is tagged:

- **[UI]** seen in the live app at `app.instantly.ai/app/leadfinder`
- **[NET]** seen in the live app's network requests
- **[API]** stated in the public API v2 reference (`developer.instantly.ai`)
- **[HELP]** stated in the public help center
- **[GUESS]** inferred, not confirmed

---

## 1. The one decision to make before building

Lead Finder is a thin screen on top of a large licensed contact database
("450M+ B2B contacts" [UI]). The screen, the filters, the credit ledger and the
enrichment pipeline can all be rebuilt. **The database cannot be copied.** Pick
where the data comes from:

| Option | What it is | Parity | Cost / risk |
| --- | --- | --- | --- |
| **A. Instantly API v2 as the engine** | Our CRM calls Instantly's public `supersearch-enrichment` endpoints with our API key. | Exact. The live app calls the very same routes [NET]. | Uses our Instantly credits. Needs a plan that allows these scopes. Fine for our own team's use; check Instantly's terms before offering it to outside customers. |
| **B. Own data stack** | A people/company data API for search, plus email-finder vendors for the waterfall. | Close, not identical (different records, different filter coverage). | Per-record data fees, more build work, data-licence terms to check per vendor. |
| **C. Adapter (recommended)** | Build against a `LeadSearchProvider` interface. Ship with A. Add B later without touching the UI. | Exact on day one. | Small extra design cost. |

This plan assumes **C, starting with A**. Everything outside the provider adapters
is identical under A and B.

Rules that hold either way:

- Use only the documented public API (`https://api.instantly.ai/api/v2/...`, bearer
  API key). Never call `app.instantly.ai/backend-alt/...` from our code; those are
  private session routes.
- Rebuild the behaviour, not the brand. No Instantly logos, names, copy or
  screenshots in our product. Write our own wording for labels where it is not a
  generic term.
- Lead data is personal data. Keep a suppression list, honour deletion requests,
  and follow the email laws for the regions we contact.

---

## 2. How Lead Finder works

### 2.1 Screen layout [UI]

```
‚îå icon rail ‚î¨ sidebar (filters) ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚î¨ main ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îê
‚îÇ global    ‚îÇ "Lead Finder"  [collapse]‚îÇ tabs: Find | Leads | Website Visitors     ‚îÇ
‚îÇ nav       ‚îÇ [People][Local][Creators]‚îÇ                                           ‚îÇ
‚îÇ           ‚îÇ FILTERS  (7 √ó)           ‚îÇ LANDING: eyebrow, H1, AI search box,      ‚îÇ
‚îÇ           ‚îÇ Targeting                ‚îÇ          "+" add companies/file,          ‚îÇ
‚îÇ           ‚îÇ  ‚ñ∏ Job Titles ‚Ä¢          ‚îÇ          Start from: For You|Recent|Saved ‚îÇ
‚îÇ           ‚îÇ  ‚ñ∏ Location ‚Ä¢            ‚îÇ                                           ‚îÇ
‚îÇ           ‚îÇ  ‚ñ∏ ‚Ä¶ 18 filters          ‚îÇ RESULTS: ‚Üê Back, "N results found",       ‚îÇ
‚îÇ           ‚îÇ LEAD QUALITY (3 toggles) ‚îÇ          table (first 50), footer note,   ‚îÇ
‚îÇ           ‚îÇ ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ    ‚îÇ          floating bar: count + Convert    ‚îÇ
‚îÇ           ‚îÇ ‚óã Skip already owned     ‚îÇ                                           ‚îÇ
‚îÇ           ‚îÇ ‚óã One lead per company   ‚îÇ                                           ‚îÇ
‚îÇ           ‚îÇ [Load] [Save]            ‚îÇ                                           ‚îÇ
‚îî‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚î¥‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚î¥‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îÄ‚îò
```

- Three modes in one page: **People** (default), **Local** (`?mode=local`),
  **Creators** (`?mode=creators`). Each mode swaps the filter list and landing
  headline.
- A dot after a filter label means that filter is active. The chip next to
  "FILTERS" shows the active count and clears all on click.
- The whole filter state lives in the URL: `?q=<URL-encoded JSON>`. Reload, back
  button and shared links all restore the search. [UI]

### 2.2 Landing state [UI]

- Eyebrow "People ¬∑ 450M+ B2B contacts", headline "Who do you want to reach?".
- One text box with an example placeholder, a "+" button ("Add companies or a
  file"; the help center lists "Start from Companies" and "Upload a CSV" [HELP]),
  and an "AI Search" button. Enter submits.
- "Start from" with three tabs: For You (suggested searches; asks for our website
  first), Recent (title = joined keywords, meta = "Recent ¬∑ 7 filters ¬∑ Nov 27",
  hover action "Save this search"), Saved. Link "View all searches".

### 2.3 AI search [NET]

1. `POST /ai-platform/super-search-filters-generation` with the sentence.
2. Response is a **filter-state JSON** (not leads). Example for "Marketing
   directors at software companies in Texas with 50 to 200 employees":
   `title.include = {"Marketing Director": true}`, `level = {"Director": true}`,
   `department = {"Marketing": true}`, `industry.industries.include =
   {"Software & Internet": true}`, `selectedLocations.include = [{placeId, label:
   "Texas, United States"}]`, `employeeCount = [{op: "between", min: 50, max: 200}]`.
3. The UI loads that state into the sidebar, puts it in the URL, then runs the
   normal preview call. The user can then edit any filter by hand.

So AI search = "LLM turns a sentence into the same filter object", constrained to
the fixed option lists. Location strings are resolved to Google Place IDs.

### 2.4 Search and preview [NET][API]

- Every filter change fires `POST /supersearch-enrichment/preview-leads-from-supersearch`
  with `{search_filters, skip_owned_leads, show_one_lead_per_company}`.
- Response: `number_of_leads` (capped at 1,000,000; shown as "Over 1,000,000"),
  `number_of_redacted_results` (trial accounts), and `leads[]` with exactly:
  `firstName, lastName, fullName, jobTitle, location, linkedIn, companyName,
  companyLogo, companyId, isOwned, identityHidden`.
- No separate count call was seen in the UI; the count comes from the preview
  response. A count-only endpoint exists for API users [API].
- Right after, `POST /supersearch-enrichment/lead-quality-counts` returns
  `{total, skip_overcontacted:{removed}, never_been_emailed:{matching, approximate},
  has_replied_to_cold_email:{matching, approximate}}`. These feed the "N+ match"
  labels on the Lead Quality toggles.
- Searching is free. No email or phone is ever shown before conversion.

### 2.5 Results table [UI]

- Columns: checkbox, Full name, Title, Company (logo + name), Location, LinkedIn.
- A green "Acquired" badge sits next to the name when `isOwned` is true.
- First 50 rows only, no pagination. Note under the table says so.
- Floating bar, bottom centre: "{count} results" + "Convert into leads". With rows
  ticked it becomes "{n} selected ¬∑ Clear selection ¬∑ Convert selected".
  (The help center says there is no manual selection; the live app has it.)

### 2.6 Convert flow [UI]

**Dialog (about 640px):**

- Title "Find emails for [25 ‚ñæ] leads".
- Count options, each with its estimate: 25 (Suggested), 50, 100, 250, 500,
  "All we find", Custom.
- Line: "{count} results ¬∑ {search name}".
- Summary: "Verified work email + company details ¬∑ saved to a new list" +
  "Customize" link.
- Footer: "2 credits per lead ‚Äî Only charged when we find an email" (info icon
  opens a cost breakdown) and the primary button "Find emails ¬∑ ~50 credits".
- Estimate = count √ó per-lead rate. Default rate is 2 (1.5 email + 0.5 profile).

**Customize drawer (right side, about 560px), "What each lead gets":**

- "Already in your results ‚Äî name, job title, company, location, LinkedIn ‚Äî Free".
- ‚òë Work email ‚Äî 1.5 / lead ‚Äî provider icons ‚Äî "Tried in order, first verified hit
  wins" ‚Äî "Edit order".
- ‚òë Full profile ‚Äî 0.5 / lead ‚Äî company size, industry, department, company and
  contact descriptions.
- "+ Add an AI column ‚Äî from 0.5".
- "Send to": type select (List | Campaign | Agent) + target select ("+ Create new
  list" or an existing one) + name field prefilled with the search name.
- Status line: "Including leads you already own ¬∑ one lead per company is off" +
  "Filters" link.
- Footer: running total "~50 for 25 leads" + "Done".

**Provider order editor ("Edit order"):**

- "Drag these actions to rearrange the order. Toggling off a step skips it."
- Default order and price: Instantly (1 / row), FindyMail, LeadMagic, IcyPeas,
  Prospeo, Wiza, ContactOut (2 / row each). Each row: drag handle, toggle, remove.
  "+ Add action" appends another provider. "Configure" saves.
- API ids: `instantly, findymail, leadmagic, icypeas, prospeo, contactout, wiza,
  bettercontact` [API].

**AI column picker:**

- Tabs Actions | Templates, search box.
- Starter cards: Write an email (0.5 / row), Write an opening line (0.5),
  Research a company (1), Clean or reformat data (0.5), "Write your own prompt".
- "All actions (13)" and a "Your favourites" list.

### 2.7 What happens on confirm [API]

`POST /supersearch-enrichment/enrich-leads-from-supersearch` with:

```
search_filters, limit (1..1,000,000)            required
search_name, list_name, resource_id             destination (list auto-created if absent)
work_email_enrichment, fully_enriched_profile   booleans
custom_flow: ["instantly","findymail",...]      ordered waterfall
signal_enrichment: [...]                        optional signal categories
ai_enrichment: { "<column name>": {...} }       optional AI columns
auto_update, skip_rows_without_email            booleans
```

It returns at once with an enrichment id, the list id and a `background_job_id`.
Leads then appear in the list as the job runs. Credits are charged per email
actually found, not per lead requested [HELP].

Errors worth copying: `400` names the offending filter with `field, size, limit,
unit`; `402` when credits run out; `429` with `Retry-After`.

### 2.8 Waterfall enrichment [HELP][UI]

For each lead, try provider 1; if it returns a verified email, stop and charge that
provider's price; otherwise try provider 2, and so on. No hit across all providers
= no charge. In the list view a "Show providers" control and a hover card reveal
what each provider returned.

### 2.9 Credit prices [HELP][UI]

| Action | Credits |
| --- | --- |
| Search / preview | 0 |
| Verified work email | 1 (own data) or 2 (partner); UI estimates 1.5 |
| Full profile | 0.5 / row |
| AI column | from 0.5 / row (research: 1) |
| Job listings | 1 / row |
| Technologies, News, Funding type | 0.5 / row each |
| Signals | 1 / signal / row |
| Email verification | 0.25 / lead |
| Local business lead | 2 / lead with a verified email |
| Creator email | 25 (+35 audience insights, +15 brand collaborations) |

The balance is read from `GET /workspaces/current/instantly-credits` ‚Üí
`{balance}` and refreshed after every action [NET].

### 2.10 After conversion [API][HELP]

- Leads land in a **list** (or straight into a campaign or agent).
- Enrichments attach to a list or campaign, not to one lead. Types:
  `work_email_enrichment, fully_enriched_profile, email_verification, joblisting,
  technologies, news, funding, engagement_score, ai_enrichment, custom_flow`.
- `auto_update: true` re-runs the same enrichment on leads added later.
- AI enrichment = `output_column` + `input_columns` + `prompt` with `{{variables}}`
  (or a `template_id`) + `model_version` + `overwrite` + `limit` + row filters.
  It can run on Instantly's LLM account or on our own LLM API key.
- Saved searches: create, list, get, rename/replace, delete.
- Lead Finder Agent: keeps a campaign topped up. Settings: `search_filters`,
  `min_active_leads` (10‚Äì10,000), `on_exhaustion` = `pause | fallback | broaden`,
  optional `fallback_search_filters`.

### 2.11 Still unknown

- The request body sent by "Find emails" in the live app (not triggered; it spends
  credits). Assumed equal to the public enrich endpoint.
- The Save-search dialog, and the options behind each provider's dropdown in the
  order editor.
- How the index is built and ranked [GUESS: a search index over joined
  person + company records; the 1,000,000 cap and contains/exact modes point that way].
- Plan gating details for the three "Lead Quality" toggles (shown with a "Hyper" badge).

---

## 3. People filters ‚Äî UI control, UI state, API field

All option lists are in `filter-taxonomy.json`.

| # | Filter | Control [UI] | API `search_filters` key [API] |
| --- | --- | --- | --- |
| 1 | Job Titles | "Is any of" tag input, "Is not any of" tag input, Management Levels multi-select, Department multi-select | `title{include[],exclude[],includeMode,excludeMode}` (CONTAINS default, or EXACT), `level[]`, `department[]` |
| 2 | Location | include + exclude place autocomplete; tabs Contact / Company HQ | `locations{include[],exclude[]}` items `{place_id,label}` or `{city,state,country}`; `location_mode` |
| 3 | Industries | include + exclude multi-select, two levels | `industry{include[],exclude[]}`, `subIndustry{include[],exclude[]}` |
| 4 | Business type | include + exclude | `businessType{include[],exclude[]}` |
| 5 | Customer type | include + exclude | `customerType{include[],exclude[]}` |
| 6 | Keywords | include tags with Any / All switch, exclude tags | `keyword_filter{include,exclude,include_mode}` |
| 7 | Employees | preset ranges + custom min/max | `employeeCount[]` presets or `{op: gte|lte|between, min, max}` |
| 8 | Revenue | preset ranges | `revenue[]` |
| 9 | Lookalike Domain | one domain field | `look_alike` |
| 10 | Domains | paste / CSV / sheet upload | `domains[]` |
| 11 | Website Visitors | on/off, needs tracking pixel | `website_visitors` |
| 12 | Job Listing | include + exclude tags | `jobListing[]` |
| 13 | Name | text | `name[]` |
| 14 | Company Name | include + exclude | `company_name{include[],exclude[]}` |
| 15 | Technologies | multi-select | `technologies[]` |
| 16 | Signals | "Add signal" rows: category, freshness days (default 30), keywords | `signals[]` string or `{key, period_days, keywords}` |
| 17 | News | multi-select | `news[]` |
| 18 | Funding Type | multi-select | `funding_type[]` |
| ‚Äî | Lead quality | 3 toggles with match counts | (in-app only; not in public reference) |
| ‚Äî | Skip already owned | toggle | `skip_owned_leads` |
| ‚Äî | One lead per company | toggle | `show_one_lead_per_company` |
| ‚Äî | Company list boundary | from "Start from Companies" | `company_list_id` |

Include lists are OR within a filter. Different filters are AND. Excludes remove.

**UI state shape (what goes in the URL).** Multi-selects are maps of
`value ‚Üí true`, which makes toggling and de-duplication trivial:

```json
{
  "title": {"include": {"Marketing Director": true}, "exclude": {}},
  "level": {"Director": true},
  "department": {"Marketing": true},
  "location": {"include": {"Texas, United States": {"label": "Texas, United States", "place_id": "‚Ä¶"}}, "exclude": {}, "mode": "contact"},
  "industry": {"include": {"Software & Internet": true}, "exclude": {}},
  "businessType": {"include": {}, "exclude": {}},
  "customerType": {"include": {}, "exclude": {}},
  "keywords": {"include": {}, "exclude": {}, "includeMode": "ANY"},
  "employees": {"include": {}, "exclude": {}, "customRanges": [{"op": "between", "min": 50, "max": 200}]},
  "revenue": {}, "name": {}, "technologies": {}, "news": {}, "fundingType": {}, "signals": {},
  "lookalikeDomain": {"lookalike": "", "lookalikeMode": ""},
  "domains": {"include": {}, "exclude": {}},
  "jobListing": {"include": {}, "exclude": {}},
  "companyName": {"include": {}, "exclude": {}},
  "websiteVisitors": false,
  "neverBeenEmailed": false, "hasRepliedToColdEmail": false,
  "excludeOversaturated": false, "excludeNeverResponders": false,
  "showOneLeadPerCompany": false, "skipOwnedLeads": false
}
```

One pure function, `toSearchFilters(uiState)`, converts this to the API object
(maps ‚Üí arrays, drop empty keys). One inverse, `fromSearchFilters()`, loads saved
searches and AI results. Both get exhaustive unit tests.

---

## 4. Architecture

```
UI (filters, table, convert dialog)
   ‚îÇ  our own REST routes  /api/leadfinder/*
   ‚ñº
LeadFinder service ‚îÄ‚îÄ CreditLedger ‚îÄ‚îÄ Lists / Leads tables (existing CRM)
   ‚îÇ        ‚îÇ
   ‚îÇ        ‚îî‚îÄ JobQueue ‚îÄ‚îÄ ImportWorker ‚îÄ‚îÄ WaterfallEngine ‚îÄ‚îÄ EmailFinderProvider[]
   ‚ñº
LeadSearchProvider  (InstantlyProvider first; OwnDataProvider later)
AiFilterGenerator   (LLM with JSON-schema output ‚Üí UI filter state)
PlacesResolver      (location autocomplete ‚Üí place_id + label)
```

**Interfaces (write these first; everything else hangs off them):**

```ts
interface LeadSearchProvider {
  preview(f: SearchFilters, o: SearchOpts): Promise<{ total: number; redacted: number; leads: PreviewLead[] }>;
  count(f: SearchFilters, o: SearchOpts): Promise<number>;
  startImport(req: ImportRequest): Promise<{ providerJobId: string; listRef?: string }>;
  getImportStatus(providerJobId: string): Promise<ImportStatus>;
  capabilities(): ProviderCapabilities; // which filters / enrichments it supports
}

interface EmailFinderProvider {
  id: string; pricePerHit: number;
  find(input: { firstName: string; lastName: string; domain?: string; linkedinUrl?: string }):
    Promise<{ email?: string; status: "verified" | "risky" | "not_found"; raw: unknown }>;
}
```

Under option A the Instantly provider runs the waterfall on its side
(`custom_flow`), so our `WaterfallEngine` is only needed for option B. Build the
interface now, the engine in phase 9.

**Our routes** (mirror the public API so the adapter stays thin):

| Route | Purpose |
| --- | --- |
| `POST /api/leadfinder/preview` | filters ‚Üí total + first 50 |
| `POST /api/leadfinder/quality-counts` | optional; lead-quality numbers |
| `POST /api/leadfinder/ai-filters` | sentence ‚Üí UI filter state |
| `GET /api/leadfinder/places?q=` | location autocomplete |
| `GET /api/leadfinder/taxonomy` | serves `filter-taxonomy.json` |
| `POST /api/leadfinder/estimate` | count + options ‚Üí credit estimate breakdown |
| `POST /api/leadfinder/convert` | start import job (idempotency key required) |
| `GET /api/leadfinder/jobs/:id` | job progress |
| `GET/POST/PATCH/DELETE /api/leadfinder/saved-searches` | saved searches |
| `GET /api/leadfinder/recent-searches` | last N searches per user |
| `GET /api/credits` | balance |
| `GET/PUT /api/leadfinder/waterfall` | provider order + toggles |

**Tables** (rename to match CRM conventions; reuse existing lead/list tables if present):

```
lead_search_saved   id, workspace_id, user_id, name, ui_state jsonb, created_at
lead_search_recent  id, workspace_id, user_id, title, filter_count, ui_state jsonb, created_at
lead_lists          id, workspace_id, name, source, created_at            (reuse if exists)
leads               ‚Ä¶ existing ‚Ä¶ + source, source_ref, linkedin_url, owned_at, enrichment jsonb
lead_import_jobs    id, workspace_id, user_id, idempotency_key UNIQUE, provider, provider_job_id,
                    filters jsonb, options jsonb, requested, found, charged_credits,
                    status (queued|running|done|failed|cancelled), error, created_at, finished_at
enrichment_configs  id, workspace_id, resource_type (list|campaign), resource_id, type,
                    payload jsonb, auto_update, created_at
enrichment_runs     id, config_id, lead_id, provider_id, status, cost, result jsonb, created_at
waterfall_settings  workspace_id PK, steps jsonb  -- [{providerId, enabled}] in order
credit_ledger       id, workspace_id, job_id, kind (reserve|charge|release|topup|adjust),
                    amount numeric, balance_after numeric, meta jsonb, created_at
ai_columns          id, workspace_id, resource_id, output_column, input_columns jsonb,
                    prompt, template_id, model, overwrite, auto_update, created_at
suppression         workspace_id, email_or_domain, reason, created_at
```

**Credit rules:**

1. `estimate = count √ó Œ£(enabled per-lead rates)`; show with "~".
2. On convert: check balance ‚â• cost of one lead, else refuse with a top-up prompt.
   Write a `reserve` entry for the estimate.
3. Worker writes a `charge` per real hit (email found, profile filled, AI row done).
4. On job end write `release` for the unused reserve. Balance never goes negative.
5. Same idempotency key = same job, no second charge.
6. Under option A, treat Instantly's balance as the source of truth and mirror it;
   our ledger is then an audit log.

---

## 5. Phases

Each phase ends with passing tests and a short demo. Do not start a phase until
the one before it is green.

**Phase 0 ‚Äî Recon (no feature code)**
- Read the CRM repo. Write `docs/leadfinder/RECON.md`: framework, router, UI kit,
  state library, DB + migration tool, auth/workspace model, job queue, existing
  leads/lists/campaign tables, test runner.
- Decide naming and folder layout to match the repo. List every existing piece to
  reuse. Stop and ask if there is no job queue or no workspace concept.
- Done when: RECON.md exists and maps every box in section 4 to a real path.

**Phase 1 ‚Äî Filter model**
- Types for `UiFilterState` and `SearchFilters`. Load `filter-taxonomy.json`.
- `toSearchFilters`, `fromSearchFilters`, `countActiveFilters`, `searchTitle`
  (joined keywords/titles, used as default list name), URL encode/decode.
- Done when: round-trip tests pass for every filter; unknown enum values are
  rejected; empty state serialises to `{}`.

**Phase 2 ‚Äî Search provider + preview route**
- `LeadSearchProvider` interface, `InstantlyProvider` (server side only, API key
  from env, never sent to the browser), `MockProvider` with fixtures for tests.
- `/preview`, `/taxonomy`, `/places`. Map upstream 400/402/403/429 to our errors;
  honour `Retry-After`; cache identical preview requests for 60 seconds.
- Done when: a filter object returns total + ‚â§50 rows through our route, with the
  cap shown as "Over 1,000,000".

**Phase 3 ‚Äî Sidebar and results UI**
- Page shell, mode switch (People only enabled), filter accordion with all 18
  filters, active dots, count chip with clear-all, two footer toggles.
- Debounce 400 ms; cancel stale requests; skeleton rows while loading.
- Results table with the six columns, owned badge, hidden-identity rows, empty
  state, error state, the "first 50" note, floating count bar, row selection.
- URL sync both ways. Back link returns to landing.
- Done when: every filter in section 3 changes the request correctly and survives
  reload; keyboard and screen-reader pass on the sidebar.

**Phase 4 ‚Äî Lists and the convert dialog**
- Lists table/view if the CRM lacks one. Convert dialog with count picker and live
  estimate. Customize drawer with the two checkboxes, destination picker, name field.
- `/estimate`. No spending yet: confirm button calls a stub.
- Done when: the estimate matches the price table for every option combination.

**Phase 5 ‚Äî Credits**
- `credit_ledger`, balance endpoint, header balance display, reserve/charge/release,
  insufficient-credit state, admin top-up.
- Done when: concurrent convert requests cannot overdraw (test with parallel calls).

**Phase 6 ‚Äî Import job**
- `/convert` with idempotency key ‚Üí `lead_import_jobs` ‚Üí worker ‚Üí provider
  `startImport` ‚Üí poll status ‚Üí upsert leads into the list (dedupe on LinkedIn URL,
  then email) ‚Üí settle ledger ‚Üí mark owned.
- Progress UI: toast + list page progress bar; "Acquired" badge appears on re-search;
  "Skip already owned" now works.
- Done when: a 25-lead test import lands in a list with correct charges, and a
  retry with the same key creates nothing new. Use a tiny limit for live tests.

**Phase 7 ‚Äî Saved, recent, AI search**
- Saved searches CRUD + Load drawer + Save dialog. Recent searches auto-logged.
- `AiFilterGenerator`: LLM call with a JSON schema built from the taxonomy enums,
  so it can only emit valid options; resolve place names through `PlacesResolver`;
  validate, then load into the sidebar. Show the parsed filters so the user can fix them.
- Done when: 20 fixture sentences produce the expected filter states.

**Phase 8 ‚Äî Enrichment on lists**
- Waterfall order editor (drag, toggle, remove, add) saved per workspace and sent
  as `custom_flow`. Per-provider result hover card in the list view.
- "Enrich" menu on a list: email verification, job listings, technologies, news,
  funding, signals. `auto_update` switch. Enrichment history view.
- AI columns: picker with starter actions, own-prompt editor with `{{variable}}`
  insert, model choice, overwrite switch, row limit, run on first 10 rows as a test.
- Done when: each enrichment type runs on a 5-row list and charges match the table.

**Phase 9 ‚Äî Own data stack (only if option B is wanted)**
- `OwnDataProvider` for search; our own `WaterfallEngine` with one
  `EmailFinderProvider` per vendor; verification step; capability flags hide
  filters the data source cannot serve.
- Done when: the provider contract test suite passes for both providers.

**Phase 10 ‚Äî Extras**
- Lead Finder Agent (campaign top-up with threshold and exhaustion rule).
- "Start from Companies" / CSV domain upload / company lists.
- Local mode: filters Category, Location + radius, Rating, Reviews, Number of
  locations, Keywords, Opened, Data updated; map view; convert.
- Creators mode: filters Followers, Location, Minimum engagement, Audience
  location, Languages, Average views, Hashtags, Bio keywords, Audience language,
  Posted within days, Minimum follower growth, Minimum posts per month, Minimum
  authenticity, Verified only; card grid with per-card Select.

**Phase 11 ‚Äî Hardening**
- Rate limits per workspace, audit log, suppression list enforced at import,
  data-deletion path, metrics (searches, conversions, hit rate, credits per lead),
  end-to-end tests for search ‚Üí convert ‚Üí list.

---

## 6. Parity checklist (final acceptance)

- [ ] 18 People filters, each with include/exclude where the original has it
- [ ] Title match modes, keyword Any/All, contact vs company-HQ location
- [ ] Active dots, filter count chip, clear all
- [ ] State in URL; reload and share restore the search
- [ ] Free preview, first 50, capped total wording
- [ ] Owned badge; skip owned; one per company
- [ ] Row selection ‚Üí "Convert selected"
- [ ] Count picker 25 / 50 / 100 / 250 / 500 / all / custom with live estimates
- [ ] Customize: email, profile, AI column, destination list / campaign / agent
- [ ] Waterfall order editor; charge only on hit
- [ ] Idempotent background import with progress
- [ ] Credit balance, reserve, settle, insufficient-credit state
- [ ] Saved, recent and suggested searches
- [ ] AI sentence ‚Üí editable filters
- [ ] List enrichments + AI columns + auto-update

---

## 7. Kickoff prompt for Codex

Put this folder in the CRM repo as `docs/leadfinder/`, add one line to `AGENTS.md`
("Lead Finder work follows docs/leadfinder/BUILD_PLAN.md"), then start Codex with:

```
Read docs/leadfinder/BUILD_PLAN.md and docs/leadfinder/filter-taxonomy.json in full.
Do Phase 0 only: inspect this repo and write docs/leadfinder/RECON.md as specified.
Do not write feature code yet. List open questions at the end of RECON.md and stop.
```

Then one phase per Codex task:

```
Implement Phase <N> of docs/leadfinder/BUILD_PLAN.md, following RECON.md for paths and
conventions. Write tests first for the "Done when" criteria. Use MockProvider in tests;
never call the live Instantly API from tests. Do not start Phase <N+1>.
Finish with: files changed, tests run + results, anything that deviates from the plan.
```

Secrets Codex must not hard-code: `INSTANTLY_API_KEY` (scopes
`supersearch_enrichments:all`, plus lead-list and campaign scopes), the Places API
key, the LLM API key. Server-side env only.


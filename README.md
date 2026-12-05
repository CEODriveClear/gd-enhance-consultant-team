# GD Enhance Consultant Team

A self-hosted workspace for public business email research, outreach, AI-assisted customer conversations, appointment booking, and optional payment attribution.

## Run the demo on Windows

Extract the ZIP. Open its folder in PowerShell and run:

```powershell
py -3 -m pip install -r requirements.txt
py -3 app.py
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). Python 3.11 or later is required. On macOS and Linux, use `python3`; systems without an IANA timezone database also need `tzdata`.

1. Open **Customer lists** and select **Import sample list**.
2. Under **Appointments**, add one or two future slots.
3. Open **Campaigns → New campaign** to launch **AI Campaign Studio**. Choose the sample list, write or generate the first email (and any follow-ups), and on **Domain & Launch** leave **Track opens** and **Track link clicks** on. Schedule it; leave the start time blank to send immediately in demo mode. Use **Results** in Studio to see opens, clicks and replies.
4. Open a conversation in **Inbox** and simulate the response “Send me the details,” followed by “Can I book a time?” Refresh after each reply and open the booking link to reserve a slot.
5. Try “Can you send proof?” on an offer without proof to see it go to team review. Try “STOP” to opt out of that channel. You can also simulate an email open or a payment.
6. Open **Email finder** to scan the public HTTPS websites you enter. Website scans make real network requests. Demo email, SMS, replies, payments, and open events are simulated.

To import your own list, download the template. Upload UTF-8 CSV files up to 250 MB each. The dashboard shows records checked, contact channels processed, and up to 25 example issues. The app commits progress in batches and resumes a pending import after restart. If a malformed file stops partway through, completed batches stay in the list. Correct an import marked Needs review before using its partial results. Multiple files with the same list name merge into that list.

All new campaigns are built in **AI Campaign Studio** (**Campaigns → New campaign**, or `#campaigns/assistant`): pick a list, saved segment or filters, write or generate the email and up to several follow-ups, optionally A/B test the first message, then review the delivery estimate and schedule it. A/B campaigns split the first message across eligible contacts and share later steps. The older Sequence Builder (and its SMS option) has been removed from the interface; `#planner` links open Studio instead. Sequence campaigns that were already launched keep sending their queued follow-ups and stay viewable, read-only, in **Campaigns** with their stats.

Valid email addresses in the selected audience are eligible unless suppressed. SMS requires documented opt-in. To import documented opt-ins, include the dated consent source and check the optional consent box, or use **Record permission** on a prospect’s contact method. The app deduplicates normalized addresses by channel and preserves suppressions through re-import. The live database is separate from the demo database.

## Texting (SMS)

- **Prospects → Phone numbers** lists every imported phone number with totals: on file, ready to text, needs permission, opted out, texted and replied. Search, filter by list or status, and text or call any row. Phone columns named `phone`, `mobile`, `cell`, `cell phone`, `telephone`, `phone number` and similar are all recognized.
- **Record permission** marks numbers as opted in, for selected rows or a whole list, with the opt-in source and date. Numbers that replied STOP stay blocked.
- **Inbox** switches between **Emails** and **SMS** at the top. On SMS, **+ New text** sends a one-to-one text to any number.
- **Campaigns → New SMS campaign** walks through Audience → Message (with AI writing and a live phone preview) → Follow-ups (up to 3, sent only if no reply) → Schedule (days, hours, daily cap) → Review, test and launch. One campaign can reach up to 10,000 numbers.
- Every text starts with the business name and ends with "Reply STOP to unsubscribe." Live sending needs `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_MESSAGING_SERVICE_SID`, plus A2P 10DLC registration for US numbers.

## Run and edit on a Mac

From the GitHub repository, select **Code**, copy the HTTPS clone URL, and run
`git clone` with that URL in Terminal. Open the cloned folder and run:

```sh
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

Use Python 3.11 or newer. Open [http://127.0.0.1:8765](http://127.0.0.1:8765).
The demo runs with sample contacts and simulated messages. Use **Import sample list**
under **Customer lists** to try a campaign.

To make changes, start a branch, commit your edits, and push the branch:

```sh
git switch -c my-change
git add <changed-files>
git commit -m "Describe the change"
git push -u origin my-change
```

Then open a pull request on GitHub. Keep real customer exports, live databases, and
provider credentials outside Git. Put live settings in your local `.env` or the
host's secret manager.

## Mission control and territory map

Signing in opens a full-screen sprint: a $100,000 goal across 45 days, with recorded revenue, the daily pace, and a map of the United States and Canada. The goal is stored in the CRM database the first time this version opens it. The start date is that day. Change the goal, the length, the start date, or the recorded revenue from **Adjust goal**. No new environment variable is required.

Recorded revenue is the sum of USD payments already stored by the app. Payments in other currencies are counted but not converted. A prospect marked won is not treated as revenue. Choose **Enter a figure** when the number lives outside the CRM. An empty database shows $0.00, not an estimate.

**Territory** shades each state and province by prospect count. Hover for the total, then click for the people in that area and, when the city is known, a dot. Filter by list, niche, stage, or whether a call was logged. City, State, and Country columns on a CSV are saved, including full names such as California and abbreviations such as CA. A location written as `City, State` or `City, State, Country` is read the same way. Lists imported before those columns were stored can be imported again; matching emails and phone numbers keep their history and gain a place. Rows that still have no state or province stay in the “without a state or province” count.

Demo mode loads sample prospects the first time its database is empty. They are opted out, so they are not eligible for outreach, and they do not create revenue. Live mode does not load them.

The app has no Railway config file in the repository. Merging to the connected branch deploys only when that Railway service is set to auto-deploy. The goal and the map read the same SQLite file as the rest of the CRM, so the database needs the persistent disk the app already uses.

## Prospect map

Imported lists appear on the home page automatically. Click a stage branch or search by name, company, email, or phone. Filter by list or call status, then open a prospect to log a call outcome and notes, check recent messages and bookings, or choose a manual stage. Automatic tracking reflects accepted outreach, customer replies, logged calls, and booked appointments. Choose **Automatic tracking** to clear a manual stage. The map counts every matching prospect and loads individual records in pages.

CSV files can include optional `last_name` and `company` columns. New rows with both an email and a phone share a prospect record. Contacts from older imports lacked a shared identity and are kept as independent records during migration. Outreach history and consent remain tied to each channel.

## Email finder

Paste up to five public company website URLs per scan. The finder reads allowed public home, contact, about, or related pages. It prefers addresses such as `sales@` or `info@`. You can include named business emails that the company publicly posts on its own website. Sites that require JavaScript to render addresses may yield fewer results.

Results include the published source, whether the address exists in the contact database, and the domain’s DNS mail status. A positive MX result means the domain advertises mail servers. Individual inbox activity is unverified. The finder uses public website pages and Google's public DNS resolver for MX checks, and does not probe mailboxes.

Export a review CSV if useful. New findings enter the CSV with `email_opt_in=no`, which records that the finder has no opt-in documentation.

## Planned outreach and execution

[Open the outreach plan](Outreach-Plan.md) for the send calendar, example copy, and the customer response rules.

## Connect live channels

With `ALLOW_PUBLIC_DASHBOARD=true`, the homepage shell is visible to visitors. Contact lists, messages, prospect records, call notes, and all changes require admin sign-in. Set `ADMIN_PASSWORD` in Railway to a unique password at least 24 characters long, then choose **Sign in** with username `admin`. An unset password leaves records locked.

Use provider accounts that you control. Copy `.env.example` to `.env`, set `APP_MODE=live`, add a strong unique `ADMIN_PASSWORD` of at least 24 characters, and set `PUBLIC_URL` to your HTTPS hostname. Sign in as `admin`. Keep the app listening on localhost behind an HTTPS reverse proxy, with request timeouts suitable for the website finder and a request body limit of at least 250 MB for large CSV uploads. Use persistent storage for the database and backups. The Python process must stay running to send scheduled messages and process replies.

| Capability | Provider setup |
| --- | --- |
| SMS | Add a two-way number to your Twilio Messaging Service and complete the applicable sender registration. Enable **Advanced Opt-Out**. Set the inbound integration to POST to `PUBLIC_URL/webhooks/twilio`. The CRM includes a signed status callback URL in each campaign send. |
| Email | Verify your Postmark sender. Use a broadcast stream with Postmark-managed unsubscribes and an inbound address for `EMAIL_REPLY_TO`. Configure JSON webhooks at `/webhooks/postmark/inbound` and `/webhooks/postmark/events` with Basic Auth username `postmark` and `POSTMARK_WEBHOOK_PASSWORD`. Enable delivery and subscription changes on the broadcast stream. To track opens or clicks, also enable the matching webhook and `TRACK_EMAIL_OPENS` or `TRACK_EMAIL_CLICKS`. |
| AI drafting and reply handling | Set `OPENAI_API_KEY` and a Responses API model that supports Structured Outputs. Studio generates editable copy from your brief and offer facts. If you enable reply automation for a campaign, the app classifies replies and builds answers from approved facts and booking availability. |
| Payments | Use a fixed Stripe Payment Link for an agreed service and fill in its URL, `plink_…` identifier and signing secret. Subscribe the endpoint `/webhooks/stripe` to `checkout.session.completed` and `checkout.session.async_payment_succeeded`. Enable automatic payment links per campaign only if that specific link is appropriate. |

Use **Campaigns → Sender setup** to check which services are configured. Use **Send a test** with a destination you control before launching. The report distinguishes provider acceptance from confirmed delivery. Email opens are approximate signals. Pause holds pending outreach and cancel skips the remaining queue. Verify uncertain sends in the provider log before trying again.

Customer lists, conversations, and campaign facts are stored in SQLite on the host. Back up the live database using SQLite’s backup function or while the app is stopped. A single team-admin workspace is included. Keep the database and `.env` private.

## Bulk email with Amazon SES

In **Campaigns → New campaign** (AI Campaign Studio), select a customer list, saved segment or filters, add your message and any follow-ups, then open **Domain & Launch**. The review shows the eligible audience, exclusions, expected sends, base SES cost, and effective rolling 24-hour cap. Choose **Schedule campaign** to queue the reviewed audience and follow progress under Studio → **Results**. Follow-up delays are measured from each recipient’s sends. New audience members require a new campaign. The queue checks for suppressions again just before dispatch.

Pause holds pending messages. An in-flight request may still complete. The CRM resumes pending work after a restart and backs off on SES throttling. If SES acceptance is uncertain, the affected attempt stays out of automatic retries. A later verified SES event can update the outcome. The CRM records delivery, permanent bounces, spam complaints, and rejections. A signed unsubscribe link works without CRM sign-in, and confirmed unsubscribes, hard bounces, and complaints suppress the address in the CRM. Replies go to the sender’s mailbox or the optional `SES_REPLY_TO` address.

### Connect SES on Railway

1. In the AWS Region that will send the campaign, create a domain identity in SES and publish its DKIM records. Configure a custom MAIL FROM subdomain with the SES-provided MX and SPF records. Set MX failure behavior to **Reject message**. Publish DMARC on the From domain. Request production access in that same region. [Production access](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html) · [Custom MAIL FROM](https://docs.aws.amazon.com/ses/latest/dg/mail-from.html)
2. Create an SES configuration set with an enabled SNS event destination for **Send**, **Delivery**, **Bounce**, **Complaint**, and **Reject**. Subscribe a dedicated standard SQS queue to the topic with raw delivery and filtering disabled. Grant the SNS topic permission to send to the queue with an exact `aws:SourceArn` condition. Set a dead-letter queue and monitor it. Consider enabling the SES account-level suppression list for bounces and complaints. [SES event publishing](https://docs.aws.amazon.com/ses/latest/dg/monitor-using-event-publishing.html)
3. Add the variables from `.env.example` in Railway **Variables**. Keep `APP_DB` on the persistent volume, and set `PUBLIC_URL` and `BUSINESS_MAILING_ADDRESS`. Supply an AWS role or scoped AWS credentials through the AWS SDK credential chain and mark secret values as secrets. Scope `ses:SendEmail` and `ses:GetEmailIdentity` to the sending identity as applicable. The readiness checks also use `ses:GetAccount`, `ses:GetConfigurationSetEventDestinations`, `sns:ListSubscriptionsByTopic`, `sns:GetSubscriptionAttributes`, and `sqs:GetQueueAttributes`. The worker uses `sqs:ReceiveMessage` and `sqs:DeleteMessage` on the feedback queue.
4. Check the connection in Studio’s **Domain & Launch** step. The worker uses the lower of the configured app caps and the current approved SES rate and quota. Start with a small, documented opt-in list and verify delivery and unsubscribe from the received message before scheduling a larger audience. [SES sending limits](https://docs.aws.amazon.com/ses/latest/dg/manage-sending-quotas.html)

The estimate uses $0.10 per 1,000 outbound emails before add-ons. Each follow-up counts toward the estimated cost and sending budget. [SES pricing](https://aws.amazon.com/ses/pricing/)

### Draft with Claude

Add `ANTHROPIC_API_KEY` as a Railway secret to enable **Draft with Claude**. `ANTHROPIC_MODEL` defaults to `claude-haiku-4-5`. Provide the offer, call to action, audience description, tone, and optional follow-up count. Choose which suggested fields to apply and edit them before review. Claude receives the brief and audience description you enter. The CRM keeps recipient records, scheduling, and permission checks out of the Claude request. [Claude API keys](https://platform.claude.com/settings/keys)

## Email engagement tracking

Every campaign email (Campaign Studio via SMTP or SES, and sequence campaigns via the workspace mailbox or Postmark) is instrumented by the app itself right before it is sent, so all paths report the same way. Studio's **Results** view lists every Studio campaign with sent, open rate, click rate, click-to-open, reply rate and status ("Off" where tracking was disabled). Click a campaign for its full engagement report: opens, clicks, click-to-open, replies, unsubscribes, bounces and complaints per step, A/B variant and link, plus an opens-and-clicks timeline and a recent-activity feed. Older sequence campaigns show the same report on their read-only page under **Campaigns**. Demo mode loads a sample sequence campaign and Studio run so the report pages are populated.

**How it works.** A 1x1 pixel (`/t/o/...gif`) is added to the HTML and each `http(s)` link is rewritten to `/t/c/...`, which records the click and redirects to the original URL. Tokens are HMAC-signed, so a tampered link returns 404 and the redirect only ever goes to the URL stored for that link (no open redirect). Unsubscribe links, `mailto:` and `tel:` links are never rewritten. The copy stored in the CRM is the clean, un-instrumented HTML, so previewing a message never counts as an open. Old `/o/...gif` pixels in earlier emails keep working.

**What counts.**
- **Open**: a human fetched the pixel. A human **click** also counts as an open, because many clients block images.
- **Click**: a human followed a tracked link. Unique counts are distinct contacts; totals are events.
- **Rates** use *sent* (accepted, minus bounced or failed) as the denominator. Click-to-open is clicked / opened.
- **Not counted**: `HEAD` requests, security scanners (Barracuda, Mimecast, Proofpoint, Defender Safe Links and similar, plus empty or script user agents), clicks within 10 seconds of sending, three or more different links within 2 seconds, and a hidden honeypot link in every email. They are stored as `bot` and shown only with **Show bot traffic**.
- **Apple Mail Privacy Protection** downloads images for every message whether or not it was read, so those fetches are stored as `proxy` and shown as a separate "machine opens" note, never in the open rate. Because of this, open rate is a lower bound for Apple Mail readers; click rate is the more reliable signal.

**Custom tracking domain.** Set `TRACKING_BASE_URL` (default `PUBLIC_URL`) to a hostname such as `https://t.example.com`: add a CNAME from that hostname to the app's host, make sure it serves HTTPS, and restart. A branded domain matching your sending domain usually helps deliverability. Links already sent keep their original domain.

**Privacy and retention.** Raw IP addresses are never stored, only a short daily-salted hash used for 60-second de-duplication. Events older than `TRACKING_RETENTION_DAYS` (default 395) are purged nightly; the first-open and first-click times kept on each message remain. The stored link destinations are kept so links in old emails keep working. One-to-one Unibox replies are not tracked unless `TRACK_PERSONAL_EMAILS=true`.

**Turn it off.** Set `TRACK_EMAIL_OPENS=false` and/or `TRACK_EMAIL_CLICKS=false` for everything, or untick **Track opens** / **Track link clicks** on Studio's **Domain & Launch** step for a single campaign (stored with the run as `tracking_json`, for example `{"opens": false, "clicks": true}`; both ticked sends `{}` and uses the workspace defaults). Reports then show "Off". Postmark's own tracking is switched off whenever ours is on, so nothing is double counted.

Checks: `python -m unittest test_tracking_e2e` (sends, hits the URLs as a person, a scanner and Apple's proxy, asserts the exact `/engagement` numbers) and `node tools/check_engagement_browser.js` (Chromium against the seeded demo: Studio launch checkboxes, Studio Results and report, the `#planner` redirect, no console errors).

## Source and usage

This package contains the editable app, templates, data schema, and setup instructions. It uses an original interface and original campaign copy. The messaging approach is informed by [Alex Hormozi’s Value Equation](https://www.acquisition.com/training/offers4). The campaign workflow was informed by [LukeProof’s video](https://www.youtube.com/watch?v=aZOxxhUlnYY).

As between you and OpenAI, you own the generated output to the extent permitted by applicable law and the [OpenAI Terms of Use](https://openai.com/policies/terms-of-use/). The provider APIs, third-party services and cited training materials remain subject to their own terms.

## Prospect Map and Lead Finder

- Use **Expand map** to keep the entire pipeline, search, and stage legend in view. Select a stage or cluster to zoom in, or search for a name, company, email, or phone to focus a prospect. **List view** uses the same filters and opens automatically on narrow screens or when WebGL is unavailable.
- Map positions load in pages of 2,500, with a 20,000-point browser limit. The application calculates stages using the existing CRM records. The layout runs in a worker and uses WebGL for clusters and individual points. Call logging and stage changes continue to use SQLite. Optional CSV columns **niche** (or **industry**) and **location** enable additional grouping.
- **Lead Finder** uses an installed [Overture Places extract](https://docs.overturemaps.org/guides/places/) for business locations. Search by city, state, or the region or metro label assigned to the extract. The optional radius measures distance from the catalog center for the chosen area. Results depend on the extract’s coverage. Rows show their source and retain attribution in exports. [Overture licensing](https://docs.overturemaps.org/attribution/)
- Hunter Discover searches companies by headquarters. The first page can return up to 25 matches. The interface marks partial results. Website enrichment uses public role inboxes. Hunter Domain Search and Email Verifier are optional. Review the credit estimate in the app before starting paid enrichment. [Hunter API](https://hunter.io/api-documentation/v2/)
- Saving matches by directory ID, domain and location, or normalized contact channel. Existing stage and consent entries are preserved. Newly discovered addresses and phone numbers are saved with no outreach opt-in. Review or resume interrupted jobs from **Recent searches**. An interrupted paid request is marked for review before another attempt.

### Live setup on Railway

| Variable | Set it to |
|---|---|
| LEAD_PLACES_FILE | Absolute path to an indexed Overture extract, such as /data/dfw-places.sqlite3. Use a separate file from the CRM database. |
| HUNTER_API_KEY | Your Hunter API key for headquarters search and optional paid email lookup and verification. |

To prepare a Dallas–Fort Worth catalog, install the official Overture CLI on the machine preparing the extract and run these commands. [Overture download guide](https://docs.overturemaps.org/getting-data/)

```sh
overturemaps download --bbox=-97.45,32.52,-96.65,33.12 --type place -f geojsonseq -o dfw-places.geojsonl
python -m lead_catalog dfw-places.geojsonl dfw-places.sqlite3 --area "Dallas–Fort Worth, TX" --bounds -97.45 32.52 -96.65 33.12
```

Place the indexed catalog on the Railway volume and set its path in **Variables**. The CRM applies additive tables when it opens its existing SQLite database. Demo mode uses synthetic lead results.

Run the backend checks with `python -m unittest -v test_crm_features`. They use temporary databases, reconcile seven stages with 12,000 sample records, load a 40,000-record graph, and exercise directory loading, timeout, cancellation, retry, missing configuration, deduplication, and credit approval.

## Operating a large prospect catalog

The CRM uses the same SQLite database and volume. On first startup after this
upgrade, the server creates empty read models and fills them in background
transactions. It logs when the rebuild starts and when the models are ready.
The rebuild resumes from its SQLite checkpoint after a restart. Reads use the
original exact queries until the rebuild completes. Normal imports and changes
maintain the models in their source transaction. On the five-million-prospect
benchmark database, the rebuild finished in 3 minutes 38 seconds.

The checkpointed SQLite database used about 0.75 GB per million prospects,
including indexes. For four million prospects, budget about 3.0 GB for the
database plus space for the WAL, pending uploads, backups, and growth.

The directory uses a keyset cursor for the default and name sorts in ascending
order. Other sorts and older offset-based clients use the existing paging path.
The browser plots up to 20,000 map points to bound download and rendering work.
The stage totals remain exact, and the directory pages through every match.
FTS5 accelerates substring lookup on SQLite builds with the trigram tokenizer.
Short queries and builds without that tokenizer use the original exact lookup.

Run the synthetic benchmark against an isolated database:

```sh
python tools/bench_prospects.py --rows 1000000 5000000 --runs 5 --explain --output /tmp/prospect-bench.json
```

The script starts a loopback server with a generated password and uses the
actual CSV upload endpoint. It measures the request median and p95, import
throughput and checkpointed SQLite bytes. Use `--app-dir` with an extracted
checkout to measure an earlier revision. See
[prospect scaling measurements](docs/prospect-scaling.md) for the performance
table, volume sizing and migration timing.

## Studio Production Pipeline Portal (`/studio`)

A separate production pipeline, editor onboarding, and client video-review portal lives inside the same repository at `/studio` (full architecture in [docs/studio/BUILD_PLAN.md](docs/studio/BUILD_PLAN.md) and [docs/studio/RECON.md](docs/studio/RECON.md)):

- **Portal Separation & Roles:** Admins can switch between the Sales CRM (`/`) and Studio (`/studio`) from the top bar and convert won prospects into Studio Brands via **Onboard to Studio** in the prospect drawer. Accounts with role `editor` or `supervisor` land directly in `/studio` and are blocked (`403`) from Sales CRM routes. Editors only see brands, projects, and tasks assigned to them and never see client pricing.
- **9-Stage Production Pipeline & 6 Views:** `To Be Edited → Needs Review → Revisions Requested → Internal Approval → Awaiting Client Review → Approved → Planned → Posted (Locked) → Archive`, across **List**, **Board (Kanban)**, **Files**, **Workload**, **Calendar**, **Analytics**, and **Project-level** (`Pre-production → Delivered`) views, plus 2-pane **Filter**, **Display / Saved Views**, and **Variant Child Cuts**.
- **Frame-Accurate Video Review Player (`?task=<id>`):** Version switcher (`V1 ▾` / `↑ V2`), `1 Plan — 2 Review — 3 Publish` stepper, sibling filmstrip, side-by-side version compare, `|-| Section` timecode ranges, `<canvas>` frame drawing annotations, voice notes, and strict **Internal vs Client** comment separation.
- **Zero-Login Client Portals:** Share links at `/review/<token>` let clients review, draw, comment, approve, or request revisions (with grace-window undo and download locked until approved) without an account. Client request forms live at `/intake/<token>`, and editor self-onboarding links live at `/invite/<token>`.
- **Demo Mode:** Starts with sample brands, projects, tasks across all 9 statuses, HQ SOP boards, and a demo client review link at `http://127.0.0.1:8765/review/demo-client-review-link`.
- **Media Storage:** Uses local disk (`STUDIO_MEDIA_DIR`) with HTTP Range (`206`) video streaming by default, and automatically uses S3-compatible presigned uploads/downloads (Cloudflare R2, AWS S3, or Railway Bucket) when `STUDIO_S3_BUCKET`, `STUDIO_S3_ACCESS_KEY`, and `STUDIO_S3_SECRET_KEY` are configured.

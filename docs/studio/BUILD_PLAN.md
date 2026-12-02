# Studio Production Pipeline Portal — 1:1 Build Plan

Goal: build a dedicated **Production Pipeline & Editor/Client Portal** (`/studio`) inside our CRM repository that replicates Timeliner's core video-agency production pipeline 1:1 — covering workspace/brand/project/task hierarchy, multi-view pipeline management (List, Board, Files, Workload, Calendar, Analytics, Project-level), frame-accurate video review & versioning, built-in pipeline automations, editor onboarding/ACLs, and zero-login client approval links.

Companion file: [RECON.md](RECON.md) (how `/studio` fits into `app.py`, `schema.sql`, `users.py`, and `static/`).

Studied on 2026-12-02 via live authenticated inspection (DOM, visual layout, interactive flows, and network/API traffic). Each claim below is tagged:
- **[UI]** directly observed in the live authenticated app (`timeliner.io/app`)
- **[NET]** directly observed in live REST/RPC/HLS traffic (`timeliner.io/api/*` and `platform.timeliner.io/rest/v1/*`)
- **[HELP]** stated in public product documentation
- **[DESIGN]** clean-room adaptation for our Python + SQLite + vanilla JS CRM

Clean-room rules:
- Rebuild behavior, UX ergonomics, and workflow semantics — **not** Timeliner's brand, copy, logos, or proprietary code.
- Store zero third-party client names, credentials, or external media links in this repository.
- Keep Sales CRM data strictly isolated from `editor` and `supervisor` roles.

---

## 1. Architecture Decisions to Confirm Before Coding

### 1.1 Media Storage & Video Streaming Adapter
Video deliverables are large (100 MB – 4+ GB per cut observed in `[UI]`), and Timeliner serves adaptive HLS playlists (`/api/hls/<file_id>/master.m3u8` → `2160p/playlist.m3u8` → signed CDN segments `[NET]`).

| Option | How it works | Pros / Tradeoffs |
| --- | --- | --- |
| **A. S3-Compatible Object Storage (Cloudflare R2 / AWS S3 / Railway Bucket) (Recommended)** | Browser uploads directly via presigned multipart URLs; server stores metadata + streams via signed URLs (and optional `ffmpeg` HLS/thumbnail worker). Zero egress fees on R2. | Production-ready for multi-GB camera files; doesn't bloat Railway disk or block Python HTTP threads. |
| **B. Local Volume + External Links (Dev / Demo Mode)** | Local disk directory (`STUDIO_MEDIA_DIR`) for small uploads/demo clips + direct support for external media URLs (Google Drive / Dropbox / direct MP4). | Zero external credentials needed locally; easy to test and demo immediately. |
| **C. Storage Adapter Interface (Build Plan Default)** | Implement `studio/media.py` behind a `MediaStore` interface shipping with **LocalStore** (dev/demo) + **S3Store** (R2/S3/Railway Bucket in live mode). | Fast local development with exact production parity when bucket credentials are added. |

### 1.2 Rollout Scope
- **Phase 1 (Core Pipeline + Onboarding — Ship First):** Separate `/studio` portal, Role & Project ACLs, Brand/Project/Sub-folder hierarchy, List + Board + Project-level views, Filter/Display/Saved Views, Task creation (Media / Document / Task with Variants), Full Video Review Player (versions, frame-accurate comments, range sections, canvas draw, Approve / Request Revisions), Zero-Login Client Review Portal (`/review/<token>`), and core built-in automations.
- **Phase 2 (Capacity, Assets & Intake):** Files view (`Brand assets` + `Workspace assets` + storage meter), Workload capacity drag-and-drop scheduler, Calendar view, Analytics dashboard, HQ internal SOP boards, Client Intake Form (`/intake/<token>`), and Video Type Templates (badges + pay rates).
- **Phase 3 (Optional Agency Ops):** Editor payout tracking (`ProjectMemberPay`, `MemberCompensation`), Client retainers/charges, WhatsApp/Slack/Email bundled notifications, and direct social publishing/captions.

---

## 2. Exact Product Hierarchy & Data Model

Timeliner models agency production with a strict 5-level tree `[UI][NET]`:

```
Workspace
 ├─ Folder Groups (e.g., Internal Brand, Marketing Clients)  [UserNode]
 │   └─ Brands (Clients; optionally linked to won CRM prospect)
 │       ├─ Brand Assets ("Brand Brain": logos, fonts, LUTs, guidelines)
 │       └─ Projects (e.g., "Shoot 1", "Organic Content", "Video Ads")  [UserProject]
 │           ├─ Sub-folders (optional grouping inside a project)
 │           └─ Tasks (Deliverables: Media | Document | Parent Task w/ Variant Cuts)  [Task]
 │               ├─ Variant Children (sub-cuts / aspect ratios / slides)
 │               ├─ Versions (V1, V2, V3… each linked to a File + HLS/thumb)  [TaskVersionWithFile]
 │               ├─ Comments (Internal team + Share/Client timecoded comments)  [TaskCommentWithUser, ShareComment]
 │               └─ Status History + Time Logs + Workload Blocks
 └─ HQ (Internal-only boards: SOPs, Editing Style Guides, B-Roll — never visible to clients)
```

### 2.1 Additive SQLite Schema (`schema.sql`) `[DESIGN]`

All new tables use the `studio_` prefix so they coexist cleanly with Sales CRM tables:

1. **`studio_folders`**: `id, name, sort_order, collapsed_default, created`
2. **`studio_brands`**: `id, folder_id REFERENCES studio_folders(id), prospect_id REFERENCES prospects(id), name, slug UNIQUE, kind CHECK(kind IN ('client','internal')), avatar_url, brand_brain_md, style_links_json, default_revision_limit, active, sort_order, created, updated`
3. **`studio_projects`**: `id, brand_id REFERENCES studio_brands(id) ON DELETE CASCADE, name, stage CHECK(stage IN ('pre_production','production','post_production','distribution','delivered','no_stage')) DEFAULT 'no_stage', health CHECK(health IN ('on_track','at_risk','behind','none')) DEFAULT 'none', start_date, due_date, end_client_enabled INTEGER DEFAULT 0, storage_bytes INTEGER DEFAULT 0, sort_order, archived INTEGER DEFAULT 0, created, updated`
4. **`studio_subfolders`**: `id, project_id REFERENCES studio_projects(id) ON DELETE CASCADE, name, sort_order, created`
5. **`studio_tasks`**:
   - `id, project_id REFERENCES studio_projects(id) ON DELETE CASCADE, subfolder_id REFERENCES studio_subfolders(id) ON DELETE SET NULL, parent_task_id REFERENCES studio_tasks(id) ON DELETE CASCADE`
   - `task_kind CHECK(task_kind IN ('media','document','variant_parent','variant')) DEFAULT 'media'`
   - `title, brief_md, script_md, caption_text`
   - `status CHECK(status IN ('to_be_edited','needs_review','revisions_requested','internal_approval','awaiting_client_review','approved','planned','posted','archive')) DEFAULT 'to_be_edited'`
   - `priority CHECK(priority IN ('none','low','medium','high','urgent')) DEFAULT 'none'`
   - `deadline_at INTEGER, posting_at INTEGER, posted_url TEXT, posted_platform TEXT`
   - `revision_count INTEGER DEFAULT 0, revision_limit INTEGER DEFAULT 0`
   - `time_estimate_min INTEGER DEFAULT 0, price_cents INTEGER DEFAULT 0, editor_pay_cents INTEGER DEFAULT 0`
   - `template_id INTEGER, active_version_num INTEGER DEFAULT 1`
   - `locked INTEGER DEFAULT 0` (auto-locked when `posted`)
   - `approved_at INTEGER, approved_by TEXT, deleted_at INTEGER` (soft delete for Trash)
   - `sort_order INTEGER DEFAULT 0, created INTEGER, updated INTEGER`
6. **`studio_task_assignees`**: `(task_id, user_id, role_tag)` PRIMARY KEY `(task_id, user_id)`
7. **`studio_files`**: `id, brand_id, project_id, storage_key, original_name, mime_type, file_kind CHECK(file_kind IN ('video','audio','image','document','other')), size_bytes, duration_sec, width, height, aspect_ratio, thumb_key, hls_manifest_key, external_url, uploaded_by, created`
8. **`studio_task_versions`**: `id, task_id REFERENCES studio_tasks(id) ON DELETE CASCADE, version_num INTEGER, file_id REFERENCES studio_files(id), notes TEXT, uploaded_by INTEGER, created INTEGER, UNIQUE(task_id, version_num)`
9. **`studio_comments`**:
   - `id, task_id REFERENCES studio_tasks(id) ON DELETE CASCADE, version_num INTEGER, parent_comment_id REFERENCES studio_comments(id) ON DELETE CASCADE`
   - `visibility CHECK(visibility IN ('internal','client')) DEFAULT 'internal'` (strict boundary: clients never receive `internal` rows)
   - `author_user_id INTEGER, author_guest_name TEXT, author_guest_email TEXT, share_link_id INTEGER`
   - `body TEXT, timecode_start_ms INTEGER, timecode_end_ms INTEGER` (supports single-frame pin AND `|-| Section` range `[UI]`)
   - `drawing_json TEXT` (normalized 0..1 vector strokes/arrows/boxes rendered over paused frame `[UI]`)
   - `voice_file_id INTEGER` (optional audio voice note `[UI]`)
   - `mentions_json TEXT` (drives `@ 1` purple mention pill on cards `[UI]`)
   - `resolved_at INTEGER, resolved_by INTEGER, created INTEGER`
10. **`studio_comment_reads`**: `(task_id, user_id, last_read_at)` for unread chat badges `[NET: TaskCommentThreadRead]`.
11. **`studio_status_history`**: `id, task_id, from_status, to_status, actor_user_id, actor_label, reason, undo_expires_at, created` `[NET: TaskStatusHistory]`.
12. **`studio_project_acl`**: `(project_id, user_id, access_level)` + **`studio_brand_acl`**: `(brand_id, user_id)` — controls which brands/projects each editor or supervisor sees `[NET: ProjectACL]`.
13. **`studio_share_links`**: `token PRIMARY KEY, scope CHECK(scope IN ('task','project','brand')), scope_id INTEGER, allow_comments INTEGER DEFAULT 1, allow_approval INTEGER DEFAULT 1, lock_download_until_approved INTEGER DEFAULT 1, show_previous_versions INTEGER DEFAULT 0, password_hash TEXT, expires_at INTEGER, created_by INTEGER, created INTEGER`.
14. **`studio_workload_blocks`**: `id, user_id, task_id, work_date TEXT (YYYY-MM-DD), hours REAL, notes TEXT, created` `[NET: WorkloadBlock]`.
15. **`studio_saved_views`**: `id, user_id, scope_type, name, view_mode, filters_json, display_json, is_shared INTEGER DEFAULT 0, created, updated`.
16. **`studio_automations`**: `key PRIMARY KEY, name, description, category CHECK(category IN ('builtin','classic')), enabled INTEGER DEFAULT 1, config_json TEXT, updated INTEGER` + **`studio_automation_timers`**: pending timer queue (`id, task_id, rule_key, fires_at, payload_json, status`).
17. **`studio_video_templates`**: `id, name, description, badge_color, default_price_cents, default_editor_pay_cents, default_brief_md, created` `[UI: Workflow -> Video Type Templates]`.
18. **`studio_hq_boards`** & **`studio_hq_items`**: internal-only SOPs, editing style guides, B-roll libraries (never exposed to client links) `[UI: HQ]`.
19. **`studio_invites`**: `token PRIMARY KEY, email, role, sub_role, brand_ids_json, project_ids_json, invited_by, accepted_at, expires_at, created` `[UI: Invite link / Invite Member]`.
20. **`studio_intake_requests`**: `id, brand_id, project_id, requester_name, requester_email, title, brief_md, reference_urls_json, desired_deadline, status CHECK(status IN ('pending','approved','rejected')), created_task_id, created` `[UI: Clients & portal -> Client intake]`.

### 2.2 Extension to Existing `users` Table
Additive columns on `users` in [schema.sql](../../schema.sql) and [users.py](../../users.py):
- Expand role constraint to `('admin','rep','supervisor','editor')`
- Add `sub_role TEXT DEFAULT ''` (e.g. `Video Editor`, `Colorist`, `Scriptwriter`, `Thumbnail Designer`, `Motion Designer` `[UI]`)
- Add `whatsapp_phone TEXT DEFAULT ''`, `avatar_url TEXT DEFAULT ''`, `weekly_capacity_hours REAL DEFAULT 40.0`, `timezone TEXT DEFAULT 'America/Chicago'`

---

## 3. Exact 1:1 Pipeline State Machine & Built-In Automations

### 3.1 Task-Level Pipeline Statuses (Exact 9 Columns Observed `[UI]`)

| Order | Key | Display Label | Dot Color | Role / Behavior |
| --- | --- | --- | --- | --- |
| 1 | `to_be_edited` | **To Be Edited** | Gray (`#71717a`) | Raw footage / script assigned to editor; default entry status for new media/tasks. |
| 2 | `needs_review` | **Needs Review** | Blue (`#3b82f6`) | Editor uploaded cut (`V2+`) and submitted for review. |
| 3 | `revisions_requested` | **Revisions Requested** | Orange (`#f97316`) | Supervisor or client requested changes; increments `revision_count`; notifies assigned editor. |
| 4 | `internal_approval` | **Internal Approval** | Teal (`#06b6d4`) | Internal QC gate before client exposure; clients do not see tasks here. |
| 5 | `awaiting_client_review` | **Awaiting Client Review** | Amber (`#f59e0b`) | Exposed in client review portal; triggers client notification; shows Approve / Request Revisions CTAs. |
| 6 | `approved` | **Approved** | Green (`#22c55e`) | Client signed off; unlocks download on client portal; notifies team. |
| 7 | `planned` | **Planned** | Purple (`#a855f7`) | Approved deliverable scheduled with a posting date/platform (purple card outline `[UI]`). |
| 8 | `posted` | **Posted** | Pink (`#ec4899`) + Lock 🔒 | Published deliverable with live platform link pill (e.g. `IG Nov 16 🔗`); locked from accidental edits `[UI]`. |
| 9 | `archive` | **Archive** | Slate (`#64748b`) | Completed/shelved scripts or old deliverables. |

### 3.2 Project-Level Pipeline Stages (Exact 6 Stages Observed `[UI]`)
Used when toggling the bottom-left **`Project level`** mode:
1. **Pre-production** (Blue)
2. **Production** (Purple)
3. **Post-production** (Amber)
4. **Distribution** (Pink)
5. **Delivered** (Green)
6. **No stage** (Gray)

Top KPI strip in Project-level mode `[UI]`:
- `N projects in the pipeline` (with inline breakdown dots for all 6 stages)
- `Past-due tasks` (red counter)
- `Due this week`
- `Behind or at risk` (red counter)

### 3.3 Built-In Pipeline Automations (Observed in `Automations → Built in` `[UI]`)

The background timer worker (`studio/automations.py`) evaluates these toggleable built-in rules:
1. **`auto_submit_after_upload`** *(Default ON)*: When an editor uploads a new version (`V2+`) on a `to_be_edited` or `revisions_requested` task and nobody changes status within `N` minutes (e.g. 5 min), automatically advance to `needs_review` (or `awaiting_client_review` if `skip_supervisor_after_first_round` is ON).
2. **`send_back_on_new_comments`** *(Default ON)*: When a reviewer/client posts comments on a cut under review and doesn't manually click Approve/Revisions within the timer window, automatically move the task to `revisions_requested`.
3. **`cuts_decide_parent`** *(Default ON)*: For `variant_parent` tasks with child cuts, automatically roll up status — if any child enters `revisions_requested`, parent moves to `revisions_requested`; when all children reach `approved`, parent moves to `approved`.
4. **`client_undo_revision_window`** *(Default ON)*: Clients can undo a revision request within `N` minutes via `/review/<token>`; after that only internal team members can change it.
5. **`client_undo_approval_window`** *(Default OFF)*: Optional grace period for clients to undo an approval; when OFF, approval is final.
6. **`skip_supervisor_after_first_round`** *(Default OFF)*: After Round 1 passes internal approval, subsequent editor uploads (`V3+`) go straight to `awaiting_client_review`.
7. **`count_revision_rounds`** *(Default OFF)*: Tracks revision rounds against `revision_limit` and flags cards in amber/red when the client's included rounds are exhausted.
8. **`approve_on_silence`** *(Default OFF)*: Auto-approves tasks in `awaiting_client_review` after `N` days with no client response.
9. **`new_supervisors_get_every_brand`** *(Default ON)*: Automatically grants every active brand to newly invited `supervisor` accounts.
10. **`stage_notifications`** *(Default ON)*: Queues bundled in-app/email notifications on `internal_approval`, `revisions_requested`, `awaiting_client_review`, `approved`, upload bursts (debounced into 1 summary), and daily deadline reminders.
11. **`auto_approve_intake`** *(Default OFF)*: Immediately converts client intake submissions into `to_be_edited` tasks without manual triage.

---

## 4. Exact 1:1 Screen Layout & Interaction Spec `[UI]`

### 4.1 Portal Shell (`/studio`)
```
┌ rail (56px) ┬ tree sidebar (230px) ────────┬ main workspace ─────────────────────────────────────────┐
│ [Logo]      │ [🔍] [ All brands ] [ + ]    │ Topbar: Workspace name │ Global 🔍 │ 🔔 │ 🌙/☀️ │ ⊞ CRM │
│ ⊞ Workspace │ ▾ Internal Brand             ├─────────────────────────────────────────────────────────┤
│ 🏢 HQ       │   ▸ Long Form                │ Header: [Icon] All brands · N brands · N tasks · [Overdue]│
│ 💬 Chat     │   📁 Organic Content         │         Right mode: [Timeline] [Chat] [Overview]        │
│             │ ▾ Marketing Clients          ├─────────────────────────────────────────────────────────┤
│             │   ▾ Client Brand A           │ Toolbar: [New Task +] [Search] [Filter] [Display (N)]   │
│             │     📁 Brand assets          │          Views: [List][Board][Files][Workload][Cal][Ana]│
│             │     📁 Shoot 1               ├─────────────────────────────────────────────────────────┤
│             │ ──────────────────────────── │                                                         │
│ ⚡ Auto     │ [Task level | Project level] │               Active Pipeline View Canvas               │
│ 🗑 Trash    │ [Storage bar: X GB / Y GB]   │                                                         │
│ ⚙ Settings  │ [Sort: Custom]   [Collapse]  │                                                         │
│ [Avatar]    │                              │                                                         │
└─────────────┴──────────────────────────────┴─────────────────────────────────────────────────────────┘
```
- Top-right `⊞` portal switcher lets `admin` users jump cleanly between **Sales CRM (`/`)** and **Studio Portal (`/studio`)**.
- Selecting a **Folder**, **Brand**, **Project**, or **Sub-folder** in the left tree scopes every view (List, Board, Files, Workload, Calendar, Analytics) and updates the header breadcrumb + task/overdue counters.

### 4.2 Toolbar & Controls (Identical Across Views)
1. **`New Task +` Popover `[UI]`**:
   - Drag-and-drop upload dropzone ("Drop files here, or click to browse") — picks target Brand/Project if currently on `All brands`.
   - Three creation modes:
     - **Media** (*Videos, images & audio*)
     - **Document** (*Scripts, captions & text posts*)
     - **Task with variants** (*Several cuts, sizes or slides in one task*)
2. **Search**: Instant filter by task title, brand, project, filename, or assignee.
3. **2-Pane `Filter` Popover `[UI]`**:
   - Left categories: `Editor` (includes `Me` + `None Assigned` + member list), `Deadline`, `File Type`, `Task Type`, `File`, `Task creation date`, `Approval date`, `Versions`.
   - Footer toggle: **`Keep filters on every brand and project`** (persists filter state across sidebar tree clicks).
4. **`Display` Popover `[UI]`**:
   - 3 tabs: **`Columns`** | **`Sort`** | **`Group`**.
   - Toggleable columns: `Task` (locked), `Chat`, `Brand`, `Project`, `Sub-folder`, `Deadline`, `Assignees`, `Pricing` *(hidden from Editors)*, `Revisions`, `Posting time`, `Priority`, `Time est.`, `Time tracking`.
   - **`Cut columns`** section (columns shown inline on expanded variant child rows): `Status`, `Assignees`, `Deadline`.
   - **`Saved views ▾`** dropdown to save/load personal or team-shared filter+display presets.

### 4.3 Six Pipeline Views
1. **List View `[UI]`**:
   - Collapsible status accordions (`▾ [checkbox] [dot] To Be Edited  67`) with bulk selection bar (bulk status change, bulk assign editor, bulk set deadline, bulk move project, bulk delete).
   - Row cells: checkbox, square media thumbnail, inline-editable title + sub-meta (`MM/DD · 1.9 GB · V1`), Chat unread/mention badge, Brand pill (avatar + name), Project, Sub-folder, inline Deadline picker (overdue in red pill), Assignee avatar stack, Pricing (`$`), Revisions counter, Posting time + platform icon, Priority flag.
   - Variant parents show a chevron to expand child cuts directly beneath the parent row.
2. **Board (Kanban) View `[UI]`**:
   - Horizontal scrollable columns for all 9 statuses (drag-and-drop cards between columns triggers status transition + automation hooks).
   - Column header: `+` quick-add task in that status, color dot, status name, count, column select-all checkbox.
   - Rich video cards: 16:9 blurred-backdrop preview thumbnail with hover-scrub preview, duration badge (`1:07`), comment badge (`💬 1`), inline-renamable title + `⋮` menu, meta line (`Updated X ago · 200 MB · 1:07 · 9:16 · V2`), Brand avatar + Project name, 2×2 quick-edit grid (`CHAT` with purple `@ 1` mention pill, `DEADLINE`, `ASSIGNEES`, `PRICING`), and collapsible `⌄ +3 more fields`.
3. **Files View `[UI]`**:
   - Folder-style media explorer showing `Workspace assets`, brand folders with 2-up video collage thumbnails, item count, total GB, status breakdown (`• 5 to be edited & 215 more`), member count, and per-brand `Brand assets` folders.
4. **Workload View `[UI]`**:
   - Left **Backlog rail** ("Drag onto a member's day to book it") with search, member filter, status filter, and sort (`Earliest deadline first`).
   - Right **Team Capacity Grid**: one row per team member showing avatar, name, role badge (`Admin`, `Supervisor`, `Editor`), weekly utilization bar (`Xh of 40h this week`), scoped brand pills, and day/week drop targets.
5. **Calendar View**:
   - Month/week grid plotting tasks by `deadline_at` or `posting_at` with drag-to-reschedule and status color chips.
6. **Analytics View**:
   - Throughput (approved/posted per week), average turnaround time (To Be Edited → Needs Review → Approved), revision rate per editor/brand, and overdue bottleneck list.

### 4.4 Full-Screen Video Review & Task Player (`?task=<id>`) `[UI]`
Opening any task launches the 4-zone review studio:
1. **Top Bar**:
   - Left: `< Back`, Brand / Project breadcrumb, Task Title, **Version Dropdown (`V1 ▾`)**, **`↑ V2` Upload Next Version** button, `⋮` actions.
   - Center: **3-Step Lifecycle Stepper**: `(1) Plan` (Brief/Script/Assets) — `(2) Review` (Video Player & Comments) — `(3) Publish` (Caption, Platform, Posting Time, Final URL).
   - Right: Status dropdown (`• Needs Review ▾`), **Side-by-Side Version Compare** toggle (syncs two `<video>` elements frame-for-frame), **Download** button, **`🔗 Share`** modal (generates/copies zero-login `/review/<token>` link with toggleable download lock & expiry).
2. **Far-Left Vertical Filmstrip + Collapsible Details Rail**:
   - `^ / v` next/prev buttons + scrollable thumbnails of all sibling tasks in the current project (`V2`, `V1`, …) for rapid batch review.
   - Collapsible **`DETAILS`** drawer (Brand, Project, Sub-folder, Assignees, Deadline, Revisions, Priority, Time Tracking, File specs: resolution, aspect ratio, duration, size).
3. **Center Frame-Accurate Video Stage**:
   - `<video>` player (HLS.js for `.m3u8` + native MP4 fallback) overlaid with a synchronized `<canvas>` layer for freehand/arrow/rectangle annotations.
   - Timeline scrubber bar with **comment marker pins** and **section range highlights** mapped to exact milliseconds.
   - Bottom control bar: Frame-back/Rewind, Play/Pause, Volume, Timecode (`0:00 / 1:39`), **`|-| Section`** (in/out timecode range comment), **`💬 Comment`** (frame pin), **`✏️ Draw`** (annotation pen/arrow/box + color picker), **`🎙️ Voice`** (MediaRecorder audio note), Keyboard shortcuts (`Space`, `J/K/L`, `,`/`.` single-frame step), Zoom, Playback speed (`0.5x–2x`), Quality selector, Fullscreen.
4. **Right Collaboration Panel**:
   - Tab 1 **`Comments`**: Visibility toggle (`Internal Team` vs `Client Visible` — internal comments visually badged and never leaked to clients), filter pills (`All | Open | Resolved`), search, sort, click any comment to seek the video to its exact `timecode_start_ms` and render its saved `drawing_json` overlay, reply threading, `@mentions`, and Resolve checkbox.
   - Tab 2 **`Brief / Script`**: Editable task brief, brand guidelines quick-view, and script doc.
   - Tab 3 **`Transcript / Notes`**: Optional transcript or caption draft.

### 4.5 Editor Onboarding, Team Permissions & Client Portal `[UI]`
- **Settings → `Team & permissions`**:
  - `Members` tab vs `Guests` tab.
  - **`🔗 Invite link`** (reusable role-scoped signup link) + **`👤+ Invite Member`** (creates account/invite with Role: `Admin` | `Supervisor` | `Editor`, Sub-Role tag, Brand/Project ACL checkboxes, and weekly hours capacity).
  - Onboarding checklist for newly added editors: accept invite → set profile/timezone/WhatsApp → view assigned Brands & HQ SOPs/Editing Style board → see only assigned tasks in `/studio`.
- **Settings → `Clients & portal`**:
  - Branded zero-login review page (`/review/<token>`): agency logo/colors, clean video player + sibling cut strip, Client-only comment composer (text, timecode pin, section range, draw, voice note), prominent **`Approve`** and **`Request Revisions`** buttons, undo toast during grace window, and **Download locked until Approved** enforcement.
  - Optional **Client Intake** form (`/intake/<token>`) letting clients submit new video briefs directly into a project's queue.
- **CRM → Studio One-Click Handoff `[DESIGN]`**:
  - On any closed-won prospect in the Sales CRM, an **"Onboard to Studio"** button creates a `studio_brand` linked via `prospect_id`, provisions a default `Shoot 1` project + `Brand assets` folder, and opens the Brand Onboarding / Editor Assignment modal.

---

## 5. REST API Contract (`/api/studio/*` + Public Portals) `[DESIGN]`

All authenticated `/api/studio/*` endpoints enforce session auth + `X-GD-Request: 1` (matching [app.py](../../app.py)) and strict role/ACL filtering inside `studio/acl.py`.

| Group | Endpoints |
| --- | --- |
| **Bootstrap & Nav** | `GET /api/studio/bootstrap` (workspace summary, folders, brands, projects, subfolders, team members, status definitions, counters, unread counts, storage usage) |
| **Hierarchy** | `POST /api/studio/folders`, `POST /api/studio/brands`, `PATCH /api/studio/brands/<id>`, `POST /api/studio/brands/from-prospect`, `POST /api/studio/projects`, `PATCH /api/studio/projects/<id>`, `POST /api/studio/subfolders` |
| **Pipeline & Tasks** | `GET /api/studio/tasks` (filter by brand/project/status/assignee/deadline/file_type/task_kind/search + sort + pagination), `POST /api/studio/tasks`, `GET /api/studio/tasks/<id>` (full task + versions + sibling strip + comments + status history), `PATCH /api/studio/tasks/<id>`, `POST /api/studio/tasks/bulk`, `DELETE /api/studio/tasks/<id>` (soft delete → Trash), `POST /api/studio/tasks/<id>/restore` |
| **Media & Versions** | `POST /api/studio/media/upload-init` (returns local upload target or S3/R2 presigned URL), `POST /api/studio/media/upload-complete`, `POST /api/studio/tasks/<id>/versions`, `GET /api/studio/media/<file_id>` (Range-supported video streaming + ACL check), `GET /api/studio/files` (Files view tree + storage breakdown) |
| **Comments & Review** | `GET /api/studio/tasks/<id>/comments`, `POST /api/studio/tasks/<id>/comments`, `PATCH /api/studio/comments/<id>/resolve`, `POST /api/studio/tasks/<id>/read` |
| **Views & Workload** | `GET /api/studio/workload`, `POST /api/studio/workload/blocks`, `DELETE /api/studio/workload/blocks/<id>`, `GET /api/studio/calendar`, `GET /api/studio/analytics`, `GET/POST/DELETE /api/studio/views` |
| **Team, ACLs & Onboarding** | `GET /api/studio/team`, `POST /api/studio/invites`, `GET/POST /invite/<token>` (editor self-onboarding), `PUT /api/studio/acl/project/<id>`, `PUT /api/studio/acl/brand/<id>` |
| **Settings, HQ & Automations** | `GET/PATCH /api/studio/automations`, `GET/POST/DELETE /api/studio/templates`, `GET/POST/PATCH /api/studio/hq/boards`, `POST /api/studio/share-links` |
| **Zero-Login Client Portals** | `GET /review/<token>` (HTML shell), `GET /api/public/review/<token>`, `POST /api/public/review/<token>/comments`, `POST /api/public/review/<token>/decision` (`approve` / `request_revisions` / `undo`), `GET /api/public/review/<token>/download/<file_id>` (403 unless approved or unlocked); `GET /intake/<token>`, `POST /api/public/intake/<token>` |

---

## 6. Phased Implementation Plan

### Milestone 1 — Separate Portal Shell, Auth/ACL Isolation & Hierarchy
- Add `studio_*` tables to [schema.sql](../../schema.sql) and role extensions (`supervisor`, `editor`, `sub_role`, `weekly_capacity_hours`) to [users.py](../../users.py).
- Create `studio/acl.py` and enforce strict portal separation in [app.py](../../app.py) (editors/supervisors land on `/studio` and receive `403` on Sales CRM routes; admins get top-bar portal switcher).
- Ship `/studio` shell (`static/studio.html`, `static/studio.css`, `static/studio-app.js`) with far-left icon rail, Brand/Project/Sub-folder tree, `Task level | Project level` switcher, and `Onboard from CRM` action.
- **Verification:** `test_studio_acl.py` proves an editor cannot read unassigned projects, client pricing, HQ boards, or any `/api/prospects` / `/api/campaigns` endpoint.

### Milestone 2 — 1:1 Pipeline Views (List, Board, Project-Level, Filters, Display, Bulk)
- Implement `studio/pipeline.py` with all 9 task statuses, 6 project stages, variant parent/child cuts, and bulk actions.
- Build **List view** (`static/studio-list.js`), **Board Kanban view** with drag-and-drop (`static/studio-board.js`), **Project-level view** (`static/studio-projects.js`), **New Task** popover, 2-pane **Filter** popover (with sticky toggle), and **Display** (Columns/Sort/Group/Cut columns/Saved views).
- **Verification:** `test_studio_pipeline.py` tests status transitions, variant rollup, filtering, saved views, and soft delete/restore.

### Milestone 3 — Media Storage, Full Video Review Player & Zero-Login Client Portal
- Build `studio/media.py` (`MediaStore` interface with `LocalStore` HTTP Range streaming + `S3Store` presigned multipart upload/download for R2/S3/Railway Bucket).
- Build `static/studio-player.js` (`?task=<id>`): version dropdown (`V1 ▾` / `↑ V2`), `1 Plan — 2 Review — 3 Publish` stepper, sibling filmstrip, collapsible Details drawer, frame-accurate HTML5 video player, `|-| Section` range comments, `<canvas>` drawing overlay, voice notes, side-by-side version compare, and Internal vs Client comment visibility separation.
- Build zero-login `/review/<token>` portal (`static/studio-review.html`, `static/studio-review.js`) with Approve / Request Revisions, grace-window Undo, and Download-locked-until-Approved enforcement.
- **Verification:** `test_studio_review.py` proves internal comments never appear in `/api/public/review/<token>`, downloads return `403` before approval and `200` after approval, and undo respects the time window.

### Milestone 4 — Built-In Automations, Editor Onboarding & HQ
- Implement `studio/automations.py` background worker for the 11 built-in pipeline rules (auto-submit after upload timer, send back on new comments timer, cuts-decide-parent rollup, revision round counter, undo windows, supervisor auto-brand grant).
- Build Settings modal (`Team & permissions`, `Invite link` / `Invite Member`, `/invite/<token>` onboarding flow, `Clients & portal` intake form `/intake/<token>`, `Workflow` Video Type Templates) and internal-only **HQ** SOP boards.
- **Verification:** Unit tests covering timer expiry transitions, parent/variant rollups, invite token redemption, and intake request → task conversion.

### Milestone 5 — Files, Workload Capacity, Calendar & Analytics Views
- Build **Files view** (`Brand assets` + `Workspace assets` + storage usage meter), **Workload view** (Backlog drag-and-drop onto editor days + 40h/week capacity bars), **Calendar view** (deadlines & posting dates), and **Analytics view** (throughput, turnaround time, revision rate, overdue bottlenecks).
- Add demo seed data (`STUDIO_DEMO_SEED` in demo mode) so the entire `/studio` portal can be previewed and verified locally on `http://127.0.0.1:8765/studio`.

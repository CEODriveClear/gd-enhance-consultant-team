"""Clean-room demo seed data for the GD Studio Production Pipeline Portal."""
from __future__ import annotations

import json
import secrets
import time

from security import hash_password
from studio.automations import ensure_automations


def _poster_svg(title, subtitle, accent="#8b5cf6", ratio="9:16"):
    w, h = (540, 960) if ratio == "9:16" else (960, 540)
    safe_t = (title or "")[:36].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_s = (subtitle or "")[:44].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
        f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0%" stop-color="#11101d"/><stop offset="55%" stop-color="{accent}" stop-opacity="0.35"/>'
        f'<stop offset="100%" stop-color="#090910"/></linearGradient></defs>'
        f'<rect width="100%" height="100%" fill="url(#g)"/>'
        f'<circle cx="{w//2}" cy="{h//2 - 20}" r="42" fill="rgba(255,255,255,0.12)" stroke="{accent}" stroke-width="2"/>'
        f'<polygon points="{w//2 - 12},{h//2 - 36} {w//2 - 12},{h//2 - 4} {w//2 + 18},{h//2 - 20}" fill="#f8f7ff"/>'
        f'<text x="{w//2}" y="{h - 86}" text-anchor="middle" fill="#f8f7ff" font-family="system-ui,sans-serif" font-size="24" font-weight="700">{safe_t}</text>'
        f'<text x="{w//2}" y="{h - 52}" text-anchor="middle" fill="#a7a3bd" font-family="system-ui,sans-serif" font-size="16">{safe_s}</text>'
        f'</svg>'
    )
    return svg.encode("utf-8")


def seed_studio_demo(desk, media_store):
    """Idempotently seed a rich, clean-room agency production workspace for demo mode."""
    ts = int(time.time())
    with desk.db(True) as db:
        ensure_automations(db)
        if db.execute("SELECT COUNT(*) FROM studio_brands").fetchone()[0] > 0:
            return 0

        # Seed demo team members (supervisor + 2 editors) if users table has no studio roles yet
        demo_users = [
            ("maya.sup", "maya@gdenhance.demo", "Maya Lin", "supervisor", "Creative Director", 40.0, "demo-studio-pass1"),
            ("alex.edit", "alex@gdenhance.demo", "Alex Rivera", "editor", "Short-Form Editor", 40.0, "demo-studio-pass1"),
            ("devon.edit", "devon@gdenhance.demo", "Devon Brooks", "editor", "Long-Form & Colorist", 35.0, "demo-studio-pass1"),
        ]
        user_ids = {}
        for uname, email, name, role, sub_role, cap, pw in demo_users:
            row = db.execute("SELECT id FROM users WHERE lower(username)=?", (uname,)).fetchone()
            if row:
                user_ids[uname] = row["id"]
            else:
                uid = db.execute(
                    """INSERT INTO users(username, email, name, role, sub_role, weekly_capacity_hours, password_hash, active, created)
                       VALUES (?,?,?,?,?,?,?,1,?)""",
                    (uname, email, name, role, sub_role, cap, hash_password(pw), ts),
                ).lastrowid
                user_ids[uname] = uid

        sup_id = user_ids["maya.sup"]
        ed1_id = user_ids["alex.edit"]
        ed2_id = user_ids["devon.edit"]

        # Folders
        f_internal = db.execute(
            "INSERT INTO studio_folders(name, sort_order, created) VALUES ('Internal Studio', 0, ?)", (ts,)
        ).lastrowid
        f_clients = db.execute(
            "INSERT INTO studio_folders(name, sort_order, created) VALUES ('Client Accounts', 1, ?)", (ts,)
        ).lastrowid

        # Brands (100% fictional clean-room brands)
        brands_spec = [
            (
                f_internal, "GD Enhance Brand", "gd-enhance-brand", "internal", "#8b5cf6",
                "## Voice & Style\n- High-contrast captions (Geist Bold, white w/ subtle purple highlight)\n- Fast 1.8s visual hooks, tight J-cuts, clean room tone.\n- Export: 1080x1920 60fps H.264 @ 18Mbps.",
                [{"label": "Brand Fonts & LUTs", "url": "https://example.com/brand-kit"}, {"label": "Intro/Outro Pack", "url": "https://example.com/motion"}],
                3,
            ),
            (
                f_clients, "Apex Dental Group", "apex-dental-group", "client", "#06b6d4",
                "## Client Guidelines\n- Warm clinical trust tone — avoid aggressive sales claims.\n- Lower-third: Dr. Elena Vance, DDS · Austin, TX.\n- Caption font: Plus Jakarta Sans Bold, teal keyword accent.",
                [{"label": "Logo Pack & Color Spec", "url": "https://example.com/apex-kit"}],
                2,
            ),
            (
                f_clients, "Summit Injury Law", "summit-injury-law", "client", "#f59e0b",
                "## Client Guidelines\n- Authoritative Q&A hooks for personal injury & auto claims.\n- Mandatory subtle disclaimer footer on ad creatives.\n- B-roll: courtroom, highway dashcam, office consults.",
                [{"label": "Compliance Checklist", "url": "https://example.com/summit-rules"}],
                2,
            ),
            (
                f_clients, "Northstar Aesthetics", "northstar-aesthetics", "client", "#ec4899",
                "## Client Guidelines\n- Luxury editorial pacing, soft skin-tone LUT, minimal serif subtitles.\n- Always send to Internal Approval before client review.",
                [{"label": "Editorial LUT & Typography", "url": "https://example.com/northstar-lut"}],
                2,
            ),
        ]
        brand_ids = {}
        for fid, name, slug, kind, color, brain, links, rev_lim in brands_spec:
            bid = db.execute(
                """INSERT INTO studio_brands(
                       folder_id, name, slug, kind, avatar_color, brand_brain_md, style_links_json,
                       default_revision_limit, intake_enabled, intake_token, active, sort_order, created, updated
                   ) VALUES (?,?,?,?,?,?,?,?,1,?,1,?,?,?)""",
                (fid, name, slug, kind, color, brain, json.dumps(links), rev_lim, secrets.token_urlsafe(18), len(brand_ids), ts, ts),
            ).lastrowid
            brand_ids[slug] = bid
            # Grant supervisor access to all brands
            db.execute(
                "INSERT OR IGNORE INTO studio_brand_acl(brand_id, user_id, access_level, created) VALUES (?,?,'supervisor',?)",
                (bid, sup_id, ts),
            )

        # Grant editor ACLs cleanly (Alex gets Apex + Summit + GD; Devon gets Northstar + GD)
        for slug in ("gd-enhance-brand", "apex-dental-group", "summit-injury-law"):
            db.execute("INSERT OR IGNORE INTO studio_brand_acl(brand_id, user_id, access_level, created) VALUES (?,?,'editor',?)", (brand_ids[slug], ed1_id, ts))
        for slug in ("gd-enhance-brand", "northstar-aesthetics"):
            db.execute("INSERT OR IGNORE INTO studio_brand_acl(brand_id, user_id, access_level, created) VALUES (?,?,'editor',?)", (brand_ids[slug], ed2_id, ts))

        # Projects across all 6 stages
        projects_spec = [
            ("gd-enhance-brand", "Organic Shorts", "post_production", "on_track"),
            ("gd-enhance-brand", "YouTube Long Form", "production", "on_track"),
            ("apex-dental-group", "Shoot 1 — Implant Series", "post_production", "on_track"),
            ("apex-dental-group", "Shoot 2 — Q1 Paid Ads", "pre_production", "at_risk"),
            ("summit-injury-law", "Shoot 3 — Auto Claims", "post_production", "behind"),
            ("summit-injury-law", "Shoot 2 — Testimonials", "delivered", "on_track"),
            ("northstar-aesthetics", "Launch Campaign", "distribution", "on_track"),
        ]
        proj_ids = {}
        for idx, (bslug, pname, stage, health) in enumerate(projects_spec):
            pid = db.execute(
                """INSERT INTO studio_projects(brand_id, name, stage, health, start_date, due_date, sort_order, created, updated)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (brand_ids[bslug], pname, stage, health, "2026-12-01", "2026-12-20", idx, ts, ts),
            ).lastrowid
            proj_ids[(bslug, pname)] = pid

        # Subfolders
        sf_hooks = db.execute(
            "INSERT INTO studio_subfolders(project_id, name, sort_order, created) VALUES (?,'Hook Variations',0,?)",
            (proj_ids[("apex-dental-group", "Shoot 1 — Implant Series")], ts),
        ).lastrowid

        # Video Type Templates (Workflow Badges)
        templates = [
            ("Short-Form Reel (9:16)", "30–60s vertical organic cut with dynamic captions & b-roll.", "#8b5cf6", 35000, 7500),
            ("Direct-Response Video Ad", "Hook + problem/solution + CTA with 3 opening hook variants.", "#f59e0b", 60000, 12500),
            ("YouTube Talking Head (16:9)", "8–15 min long-form edit with motion graphics & sound design.", "#06b6d4", 120000, 30000),
        ]
        tpl_ids = []
        for tname, tdesc, tcol, price_c, pay_c in templates:
            tpl_ids.append(
                db.execute(
                    """INSERT INTO studio_video_templates(name, description, badge_color, default_price_cents, default_editor_pay_cents, created)
                       VALUES (?,?,?,?,?,?)""",
                    (tname, tdesc, tcol, price_c, pay_c, ts),
                ).lastrowid
            )

        # Seed Brand Assets + Workspace Assets
        for bslug, fname, fkind, sz in [
            ("apex-dental-group", "Apex_Brand_Guidelines_2026.pdf", "document", 4_200_000),
            ("apex-dental-group", "Apex_Lower_Third_Template.png", "image", 1_850_000),
            ("summit-injury-law", "Summit_Legal_Disclaimer_Overlay.png", "image", 920_000),
            ("northstar-aesthetics", "Northstar_Editorial_LUT.cube", "other", 640_000),
        ]:
            key = media_store.new_key(fname, prefix="assets")
            media_store.write_local_bytes(key, _poster_svg(fname, bslug, "#06b6d4", "16:9"))
            db.execute(
                """INSERT INTO studio_files(brand_id, asset_scope, storage_backend, storage_key, original_name, mime_type, file_kind, size_bytes, uploaded_by, created)
                   VALUES (?,'brand_asset','local',?,?,'image/svg+xml',?,?,0,?)""",
                (brand_ids[bslug], key, fname, fkind, sz, ts - 86400 * 3),
            )

        # Seed Tasks across ALL 9 statuses
        day = 86400
        tasks_spec = [
            # (bslug, pname, title, kind, status, priority, deadline_off, posting_off, assignee, price, pay, rev_cnt, versions, ratio, dur, size_mb, sf_id, platform)
            ("apex-dental-group", "Shoot 1 — Implant Series", "CAM_A_0014_Implant_Myth", "media", "to_be_edited", "high", 2, None, ed1_id, 35000, 7500, 0, 1, "9:16", 68, 1840, None, ""),
            ("summit-injury-law", "Shoot 3 — Auto Claims", "CAM_B_0108_RearEnd_Steps", "media", "to_be_edited", "urgent", -1, None, ed1_id, 60000, 12500, 0, 1, "9:16", 94, 3120, None, ""),
            ("gd-enhance-brand", "YouTube Long Form", "Agency_Pipeline_Breakdown_Raw", "media", "to_be_edited", "medium", 5, None, ed2_id, 0, 30000, 0, 1, "16:9", 742, 4210, None, "youtube"),
            ("apex-dental-group", "Shoot 1 — Implant Series", "3 Signs You Need a Crown", "media", "needs_review", "high", 1, None, ed1_id, 35000, 7500, 0, 2, "9:16", 54, 188, sf_hooks, "instagram"),
            ("northstar-aesthetics", "Launch Campaign", "HydraFacial Before & After", "media", "needs_review", "medium", 3, None, ed2_id, 60000, 12500, 0, 2, "9:16", 46, 164, None, "instagram"),
            ("summit-injury-law", "Shoot 3 — Auto Claims", "Never Say This to Adjusters", "media", "revisions_requested", "urgent", -2, None, ed1_id, 60000, 12500, 1, 2, "9:16", 49, 174, None, "tiktok"),
            ("northstar-aesthetics", "Launch Campaign", "Founder Story — Studio Tour", "media", "internal_approval", "medium", 2, None, ed2_id, 60000, 12500, 0, 2, "9:16", 62, 215, None, "instagram"),
            ("apex-dental-group", "Shoot 1 — Implant Series", "Electric vs Manual Brush Test", "media", "awaiting_client_review", "high", 1, 4, ed1_id, 35000, 7500, 0, 2, "9:16", 41, 142, sf_hooks, "instagram"),
            ("summit-injury-law", "Shoot 3 — Auto Claims", "Q1 Script Batch (15 Hooks)", "document", "awaiting_client_review", "medium", 0, None, sup_id, 25000, 5000, 0, 1, "16:9", 0, 0.2, None, ""),
            ("apex-dental-group", "Shoot 1 — Implant Series", "Patient Smile Reveal — Maria", "media", "approved", "low", -1, 3, ed1_id, 35000, 7500, 0, 2, "9:16", 38, 128, None, "instagram"),
            ("northstar-aesthetics", "Launch Campaign", "Spring Glow Ad Pack", "variant_parent", "approved", "high", 1, 5, ed2_id, 95000, 18000, 0, 2, "9:16", 35, 118, None, "instagram"),
            ("gd-enhance-brand", "Organic Shorts", "Why Agencies Lose Editors", "media", "planned", "medium", 2, 3, ed1_id, 0, 7500, 0, 2, "9:16", 52, 161, None, "tiktok"),
            ("summit-injury-law", "Shoot 2 — Testimonials", "Case Win — 6-Figure Settlement", "media", "posted", "none", -5, -2, ed1_id, 60000, 12500, 1, 3, "9:16", 58, 192, None, "instagram"),
            ("gd-enhance-brand", "Organic Shorts", "Q4 Master Script Archive", "document", "archive", "none", -14, None, sup_id, 0, 0, 0, 1, "16:9", 0, 0.1, None, ""),
        ]

        created_tasks = {}
        first_review_task_id = None
        for idx, spec in enumerate(tasks_spec):
            (bslug, pname, title, kind, status, prio, dl_off, post_off, assignee, price, pay, rev_cnt, ver_cnt, ratio, dur, size_mb, sf_id, plat) = spec
            pid = proj_ids[(bslug, pname)]
            bid = brand_ids[bslug]
            dl_ts = ts + dl_off * day if dl_off is not None else None
            post_ts = ts + post_off * day if post_off is not None else None
            locked = 1 if status == "posted" else 0
            approved_at = ts - day if status in ("approved", "planned", "posted") else None
            posted_url = "https://instagram.com/reel/demo-posted-cut" if status == "posted" else ""
            tid = db.execute(
                """INSERT INTO studio_tasks(
                       project_id, subfolder_id, task_kind, title, brief_md, script_md, caption_text,
                       status, priority, deadline_at, posting_at, posted_url, posted_platform,
                       revision_count, revision_limit, time_estimate_min, price_cents, editor_pay_cents,
                       template_id, active_version_num, locked, approved_at, approved_by, sort_order, created, updated
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    pid, sf_id, kind, title,
                    f"Deliver a crisp {ratio} cut matching brand pacing and caption styling. Keep intro hook under 2.5 seconds.",
                    f"[00:00] HOOK: Most people make this mistake...\n[00:08] VALUE: Walk through 3 concrete steps.\n[00:35] CTA: Comment 'GUIDE' for the checklist.",
                    f"{title} — drop a comment below if you want the full breakdown. #production",
                    status, prio, dl_ts, post_ts, posted_url, plat,
                    rev_cnt, 2, 90 if kind != "document" else 30, price, pay,
                    tpl_ids[0] if ratio == "9:16" else tpl_ids[2], ver_cnt, locked,
                    approved_at, "Client Reviewer" if approved_at else "", idx, ts - (14 - idx % 10) * day, ts - (idx % 5) * 3600,
                ),
            ).lastrowid
            created_tasks[title] = tid
            if status == "awaiting_client_review" and first_review_task_id is None and kind == "media":
                first_review_task_id = tid
            db.execute(
                "INSERT INTO studio_task_assignees(task_id, user_id, role_tag, assigned_at) VALUES (?,?,?,?)",
                (tid, assignee, "Editor", ts),
            )
            # Create version records + clean SVG poster files so every card/player renders crisply
            accent = {"apex-dental-group": "#06b6d4", "summit-injury-law": "#f59e0b", "northstar-aesthetics": "#ec4899"}.get(bslug, "#8b5cf6")
            for v in range(1, ver_cnt + 1):
                fname = f"{title.replace(' ', '_')}_V{v}.svg"
                key = media_store.new_key(fname, prefix="posters")
                media_store.write_local_bytes(key, _poster_svg(title, f"Version {v} · {ratio} · {dur}s", accent, ratio))
                fkind = "document" if kind == "document" else "video"
                fid = db.execute(
                    """INSERT INTO studio_files(
                           brand_id, project_id, asset_scope, storage_backend, storage_key, original_name,
                           mime_type, file_kind, size_bytes, duration_sec, width, height, aspect_ratio,
                           thumb_key, uploaded_by, created
                       ) VALUES (?,?,'task','local',?,?,'image/svg+xml',?,?,?,?,?,?,?,?,?)""",
                    (
                        bid, pid, key, fname, fkind, int(size_mb * 1024 * 1024), float(dur),
                        1080 if ratio == "9:16" else 1920, 1920 if ratio == "9:16" else 1080,
                        ratio, key, assignee, ts - (ver_cnt - v) * 43200,
                    ),
                ).lastrowid
                db.execute(
                    """INSERT INTO studio_task_versions(task_id, version_num, file_id, notes, uploaded_by, uploaded_by_name, created)
                       VALUES (?,?,?,?,?,?,?)""",
                    (tid, v, fid, "Initial ingest" if v == 1 else f"Cut V{v} ready for review", assignee, "Alex Rivera" if assignee == ed1_id else "Devon Brooks", ts - (ver_cnt - v) * 43200),
                )

        # Add variant child cuts under "Spring Glow Ad Pack"
        parent_id = created_tasks["Spring Glow Ad Pack"]
        for c_idx, (ctitle, cstatus) in enumerate([
            ("Spring Glow — Hook A (9:16)", "approved"),
            ("Spring Glow — Hook B (9:16)", "approved"),
            ("Spring Glow — Square Feed (1:1)", "approved"),
        ]):
            db.execute(
                """INSERT INTO studio_tasks(
                       project_id, parent_task_id, task_kind, title, status, priority,
                       active_version_num, sort_order, created, updated
                   ) VALUES (?,?,'variant',?,?,'medium',2,?,?,?)""",
                (proj_ids[("northstar-aesthetics", "Launch Campaign")], parent_id, ctitle, cstatus, c_idx, ts - day, ts),
            )

        # Seed realistic internal & client timecoded comments (including a drawing annotation and range section!)
        rev_tid = created_tasks["Never Say This to Adjusters"]
        db.execute(
            """INSERT INTO studio_comments(
                   task_id, version_num, visibility, author_user_id, author_name, body,
                   timecode_start_ms, timecode_end_ms, drawing_json, mentions_json, created
               ) VALUES (?,2,'internal',?,?,'Tighten the pause between 0:04 and 0:07 and boost music bed +2dB. @Alex',
                         4000,7000,?,?,?)""",
            (
                rev_tid, sup_id, "Maya Lin",
                json.dumps([{"type": "rect", "color": "#f97316", "x": 0.15, "y": 0.62, "w": 0.70, "h": 0.18}]),
                json.dumps(["Alex Rivera"]),
                ts - 5400,
            ),
        )
        db.execute(
            """INSERT INTO studio_comments(
                   task_id, version_num, visibility, author_name, author_email, body,
                   timecode_start_ms, created
               ) VALUES (?,2,'client','Client Reviewer','client@summit-demo.test',
                         'Love the opening hook! Please update the phone number on the end card.',42000,?)""",
            (rev_tid, ts - 3600),
        )

        # Seed a ready-to-open zero-login Client Share Link for the Awaiting Client Review task
        if first_review_task_id:
            db.execute(
                """INSERT INTO studio_share_links(
                       token, scope, scope_id, label, allow_comments, allow_approval,
                       lock_download_until_approved, show_previous_versions, created_by, created
                   ) VALUES ('demo-client-review-link','task',?,'Client Review — Electric vs Manual Brush',1,1,1,1,0,?)""",
                (first_review_task_id, ts),
            )

        # Seed Workload Blocks for current week
        today_str = time.strftime("%Y-%m-%d", time.localtime(ts))
        tmrw_str = time.strftime("%Y-%m-%d", time.localtime(ts + day))
        db.execute(
            "INSERT INTO studio_workload_blocks(user_id, task_id, work_date, hours, notes, created) VALUES (?,?,?,?,?,?)",
            (ed1_id, created_tasks["CAM_A_0014_Implant_Myth"], today_str, 4.0, "First assembly + captions", ts),
        )
        db.execute(
            "INSERT INTO studio_workload_blocks(user_id, task_id, work_date, hours, notes, created) VALUES (?,?,?,?,?,?)",
            (ed1_id, created_tasks["Never Say This to Adjusters"], tmrw_str, 2.5, "Revision round 2 + end card fix", ts),
        )
        db.execute(
            "INSERT INTO studio_workload_blocks(user_id, task_id, work_date, hours, notes, created) VALUES (?,?,?,?,?,?)",
            (ed2_id, created_tasks["Agency_Pipeline_Breakdown_Raw"], today_str, 6.0, "Long-form rough cut", ts),
        )

        # Seed Internal HQ Boards (strictly hidden from clients)
        hq_sops = db.execute(
            """INSERT INTO studio_hq_boards(name, icon, color, description, content_md, restricted_roles, updated, created)
               VALUES ('Editor Onboarding & SOPs','book','#8b5cf6','Export settings, folder naming, and QC checklist.',
                       '# Editor Onboarding Checklist\n1. Pull raw footage from the assigned Brand project.\n2. Check **Brand Assets** for fonts, LUTs, and lower-thirds.\n3. Upload V2 cut directly onto the task — auto-submit moves it to **Needs Review**.\n4. Resolve every pinned timestamp comment before submitting V3.',
                       'admin,supervisor,editor',?,?)""",
            (ts, ts),
        ).lastrowid
        db.execute(
            """INSERT INTO studio_hq_items(board_id, title, body_md, link_url, sort_order, created, updated)
               VALUES (?,'Export Preset — 9:16 Reels & TikTok','1080x1920, 60fps, H.264, 18Mbps CBR, -14 LUFS integrated loudness.','',0,?,?)""",
            (hq_sops, ts, ts),
        )
        db.execute(
            """INSERT INTO studio_hq_boards(name, icon, color, description, content_md, restricted_roles, updated, created)
               VALUES ('Organic Editing Style','sparkles','#ec4899','Reference pacing, sound effects, and caption animation examples.',
                       '# Organic Retention Formula\n- Cut dead air aggressively.\n- Visual pattern interrupt every 3–4 seconds.\n- Keep captions centered above safe zone.',
                       'admin,supervisor,editor',?,?)""",
            (ts, ts),
        )
        db.execute(
            """INSERT INTO studio_hq_boards(name, icon, color, description, content_md, restricted_roles, updated, created)
               VALUES ('Client Ops & Retainers (Internal)','shield','#f59e0b','Admin & Supervisor internal client playbooks.',
                       '# Internal Client Playbook\nHidden from Editors and Clients.',
                       'admin,supervisor',?,?)""",
            (ts, ts),
        )

        return len(created_tasks)

"""Complete Studio Production Pipeline service & REST router."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import re
import secrets
import time

from security import hash_password
from studio.acl import (
    accessible_brand_ids,
    accessible_project_ids,
    can_access_hq_board,
    can_access_studio,
    can_access_task,
    can_manage_workspace,
    can_see_pricing,
    is_admin,
    user_id_of,
    user_role,
)
from studio.automations import (
    ensure_automations,
    get_rule,
    on_comment_created,
    on_new_supervisor_created,
    on_version_uploaded,
    process_due_timers,
    rule_enabled,
    transition_task_status,
)
from studio.constants import (
    AVATAR_PALETTE,
    PLATFORMS,
    PRIORITY_KEYS,
    PROJECT_HEALTH_KEYS,
    PROJECT_STAGE_KEYS,
    PROJECT_STAGES,
    TASK_KINDS,
    TASK_STATUS_KEYS,
    TASK_STATUS_MAP,
    TASK_STATUSES,
)
from studio.media import MediaStore, classify_file_kind, guess_mime
from studio.seed import seed_studio_demo


class StudioError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _now():
    return int(time.time())


def _slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:60] or "brand"


def _str(data, key, limit=200, required=False, default=""):
    val = data.get(key, default)
    if val is None:
        val = default
    if not isinstance(val, str):
        raise StudioError(400, f"{key} must be text.")
    val = val.strip()
    if len(val) > limit:
        raise StudioError(400, f"{key} must be at most {limit} characters.")
    if required and not val:
        raise StudioError(400, f"{key} is required.")
    return val


def _int(data, key, low=0, high=2**53 - 1, default=None):
    val = data.get(key, default)
    if val is None or val == "":
        return default
    try:
        iv = int(val)
    except (TypeError, ValueError) as exc:
        raise StudioError(400, f"{key} must be an integer.") from exc
    if not low <= iv <= high:
        raise StudioError(400, f"{key} out of range.")
    return iv


def _q1(query, key, default=""):
    vals = query.get(key)
    return vals[0] if vals else default


def _parse_date_ts(raw):
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    text = str(raw).strip()
    if re.fullmatch(r"\d{9,12}", text):
        return int(text)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            dt = datetime.strptime(text, "%Y-%m-%d")
            return int(dt.timestamp())
        except ValueError as exc:
            raise StudioError(400, "Invalid date format (use YYYY-MM-DD).") from exc
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return int(dt.timestamp())
    except ValueError as exc:
        raise StudioError(400, "Invalid date/time value.") from exc


class StudioService:
    def __init__(self, desk):
        self.desk = desk
        self.media = MediaStore(desk.s)
        with self.desk.db(True) as db:
            ensure_automations(db)

    def seed_demo_if_empty(self):
        return seed_studio_demo(self.desk, self.media)

    def step_automations(self, current_time=None):
        return process_due_timers(self.desk, current_time=current_time)

    # ------------------------------------------------------------------
    # Authenticated Router (/api/studio/*)
    # ------------------------------------------------------------------
    def route(self, method, path, query, data, user):
        if not can_access_studio(user):
            # Allow CRM reps to trigger brand handoff from a won prospect only
            if not (method == "POST" and path == "/api/studio/brands/from-prospect" and user_role(user) == "rep"):
                raise StudioError(403, "Studio portal access requires an admin, supervisor, or editor role.")
        data = data if isinstance(data, dict) else {}

        # Bootstrap & Notifications
        if method == "GET" and path == "/api/studio/bootstrap":
            return self.bootstrap(user)
        if method == "GET" and path == "/api/studio/notifications":
            return self.list_notifications(user)
        if method == "POST" and path == "/api/studio/notifications/read":
            return self.mark_notifications_read(user, data)

        # Folders
        if method == "POST" and path == "/api/studio/folders":
            self._require_manager(user)
            return self.create_folder(data)
        if m := re.fullmatch(r"/api/studio/folders/(\d+)", path):
            self._require_manager(user)
            if method == "PATCH":
                return self.update_folder(int(m[1]), data)
            if method == "DELETE":
                return self.delete_folder(int(m[1]))

        # Brands
        if method == "POST" and path == "/api/studio/brands":
            self._require_manager(user)
            return self.create_brand(data, user)
        if method == "POST" and path == "/api/studio/brands/from-prospect":
            return self.create_brand_from_prospect(data, user)
        if m := re.fullmatch(r"/api/studio/brands/(\d+)", path):
            bid = int(m[1])
            if method == "GET":
                return self.get_brand(bid, user)
            if method == "PATCH":
                self._require_manager(user)
                return self.update_brand(bid, data)
            if method == "DELETE":
                self._require_manager(user)
                return self.delete_brand(bid)

        # Projects
        if method == "POST" and path == "/api/studio/projects":
            self._require_manager(user)
            return self.create_project(data, user)
        if m := re.fullmatch(r"/api/studio/projects/(\d+)", path):
            pid = int(m[1])
            if method == "PATCH":
                self._require_manager(user)
                return self.update_project(pid, data)
            if method == "DELETE":
                self._require_manager(user)
                return self.delete_project(pid)

        # Subfolders
        if method == "POST" and path == "/api/studio/subfolders":
            self._require_manager(user)
            return self.create_subfolder(data)

        # Tasks
        if method == "GET" and path == "/api/studio/tasks":
            return self.list_tasks(query, user)
        if method == "POST" and path == "/api/studio/tasks":
            return self.create_task(data, user)
        if method == "POST" and path == "/api/studio/tasks/bulk":
            return self.bulk_tasks(data, user)
        if m := re.fullmatch(r"/api/studio/tasks/(\d+)", path):
            tid = int(m[1])
            if method == "GET":
                return self.get_task_detail(tid, user)
            if method == "PATCH":
                return self.update_task(tid, data, user)
            if method == "DELETE":
                return self.delete_task(tid, user, permanent=_q1(query, "permanent") == "1")
        if m := re.fullmatch(r"/api/studio/tasks/(\d+)/restore", path):
            if method == "POST":
                return self.restore_task(int(m[1]), user)
        if m := re.fullmatch(r"/api/studio/tasks/(\d+)/versions", path):
            if method == "POST":
                return self.add_task_version(int(m[1]), data, user)
        if m := re.fullmatch(r"/api/studio/tasks/(\d+)/comments", path):
            tid = int(m[1])
            if method == "GET":
                return self.list_comments(tid, user, version=_q1(query, "version"))
            if method == "POST":
                return self.create_comment(tid, data, user)
        if m := re.fullmatch(r"/api/studio/tasks/(\d+)/read", path):
            if method == "POST":
                return self.mark_task_read(int(m[1]), user)
        if m := re.fullmatch(r"/api/studio/comments/(\d+)/resolve", path):
            if method == "PATCH":
                return self.toggle_resolve_comment(int(m[1]), data, user)

        # Media upload init/complete & Files view
        if method == "POST" and path == "/api/studio/media/upload-init":
            return self.media_upload_init(data, user)
        if method == "POST" and path == "/api/studio/media/upload-complete":
            return self.media_upload_complete(data, user)
        if method == "GET" and path == "/api/studio/files":
            return self.files_view(query, user)

        # Share Links
        if method == "GET" and path == "/api/studio/share-links":
            return self.list_share_links(query, user)
        if method == "POST" and path == "/api/studio/share-links":
            self._require_manager(user)
            return self.create_share_link(data, user)
        if m := re.fullmatch(r"/api/studio/share-links/([a-zA-Z0-9_-]{8,64})", path):
            if method == "DELETE":
                self._require_manager(user)
                return self.revoke_share_link(m[1])

        # Workload, Calendar, Analytics, Saved Views
        if method == "GET" and path == "/api/studio/workload":
            return self.workload_view(query, user)
        if method == "POST" and path == "/api/studio/workload/blocks":
            self._require_manager(user)
            return self.create_workload_block(data)
        if m := re.fullmatch(r"/api/studio/workload/blocks/(\d+)", path):
            if method == "DELETE":
                self._require_manager(user)
                return self.delete_workload_block(int(m[1]))
        if method == "GET" and path == "/api/studio/calendar":
            return self.calendar_view(query, user)
        if method == "GET" and path == "/api/studio/analytics":
            return self.analytics_view(query, user)
        if method == "GET" and path == "/api/studio/views":
            return self.list_saved_views(user)
        if method == "POST" and path == "/api/studio/views":
            return self.save_view(data, user)
        if m := re.fullmatch(r"/api/studio/views/(\d+)", path):
            if method == "DELETE":
                return self.delete_saved_view(int(m[1]), user)

        # Team, Invites, ACLs
        if method == "GET" and path == "/api/studio/team":
            return self.team_overview(user)
        if method == "POST" and path == "/api/studio/invites":
            self._require_manager(user)
            return self.create_invite(data, user)
        if m := re.fullmatch(r"/api/studio/invites/([a-zA-Z0-9_-]{8,64})", path):
            if method == "DELETE":
                self._require_manager(user)
                return self.delete_invite(m[1])
        if m := re.fullmatch(r"/api/studio/acl/brand/(\d+)", path):
            if method == "PUT":
                self._require_manager(user)
                return self.set_brand_acl(int(m[1]), data)
        if m := re.fullmatch(r"/api/studio/acl/project/(\d+)", path):
            if method == "PUT":
                self._require_manager(user)
                return self.set_project_acl(int(m[1]), data)

        # Automations, Video Type Templates, HQ Boards, Intake Triage
        if method == "GET" and path == "/api/studio/automations":
            return self.list_automations()
        if method == "PATCH" and path == "/api/studio/automations":
            self._require_manager(user)
            return self.update_automation(data)
        if method == "GET" and path == "/api/studio/templates":
            return self.list_templates()
        if method == "POST" and path == "/api/studio/templates":
            self._require_manager(user)
            return self.create_template(data)
        if m := re.fullmatch(r"/api/studio/templates/(\d+)", path):
            if method == "DELETE":
                self._require_manager(user)
                return self.delete_template(int(m[1]))
        if method == "GET" and path == "/api/studio/hq/boards":
            return self.list_hq_boards(user)
        if method == "POST" and path == "/api/studio/hq/boards":
            self._require_manager(user)
            return self.create_hq_board(data)
        if m := re.fullmatch(r"/api/studio/hq/boards/(\d+)", path):
            bid = int(m[1])
            if method == "PATCH":
                self._require_manager(user)
                return self.update_hq_board(bid, data)
            if method == "DELETE":
                self._require_manager(user)
                return self.delete_hq_board(bid)
        if m := re.fullmatch(r"/api/studio/hq/boards/(\d+)/items", path):
            if method == "POST":
                self._require_manager(user)
                return self.create_hq_item(int(m[1]), data)
        if method == "GET" and path == "/api/studio/intake":
            self._require_manager(user)
            return self.list_intake_requests()
        if m := re.fullmatch(r"/api/studio/intake/(\d+)/decision", path):
            if method == "POST":
                self._require_manager(user)
                return self.decide_intake_request(int(m[1]), data, user)

        raise StudioError(404, "Studio endpoint not found.")

    # ------------------------------------------------------------------
    # Public Zero-Login Router (/api/public/review/*, /api/public/intake/*, /api/public/invite/*)
    # ------------------------------------------------------------------
    def route_public(self, method, path, query, data):
        data = data if isinstance(data, dict) else {}
        if m := re.fullmatch(r"/api/public/review/([a-zA-Z0-9_-]{8,64})", path):
            if method == "GET":
                return self.public_review_payload(m[1])
        if m := re.fullmatch(r"/api/public/review/([a-zA-Z0-9_-]{8,64})/comments", path):
            if method == "POST":
                return self.public_review_comment(m[1], data)
        if m := re.fullmatch(r"/api/public/review/([a-zA-Z0-9_-]{8,64})/decision", path):
            if method == "POST":
                return self.public_review_decision(m[1], data)
        if m := re.fullmatch(r"/api/public/intake/([a-zA-Z0-9_-]{8,64})", path):
            if method == "GET":
                return self.public_intake_info(m[1])
            if method == "POST":
                return self.public_intake_submit(m[1], data)
        if m := re.fullmatch(r"/api/public/invite/([a-zA-Z0-9_-]{8,64})", path):
            if method == "GET":
                return self.public_invite_info(m[1])
            if method == "POST":
                return self.public_invite_accept(m[1], data)
        raise StudioError(404, "Public Studio endpoint not found.")

    # ------------------------------------------------------------------
    # Direct Media Upload & Stream Access Helpers (called by app.py)
    # ------------------------------------------------------------------
    def save_uploaded_media_bytes(self, file_id, raw_bytes, user):
        if not can_access_studio(user):
            raise StudioError(403, "Forbidden.")
        with self.desk.db(True) as db:
            row = db.execute("SELECT * FROM studio_files WHERE id=?", (int(file_id),)).fetchone()
            if not row:
                raise StudioError(404, "Upload record not found.")
            if row["storage_backend"] != "local":
                raise StudioError(400, "This upload targets S3 directly.")
            written = self.media.write_local_bytes(row["storage_key"], raw_bytes)
            db.execute("UPDATE studio_files SET size_bytes=? WHERE id=?", (written, row["id"]))
        return {"ok": True, "file_id": int(file_id), "size_bytes": written}

    def resolve_media_for_user(self, file_id, user):
        if not can_access_studio(user):
            raise StudioError(403, "Forbidden.")
        with self.desk.db() as db:
            row = db.execute("SELECT * FROM studio_files WHERE id=?", (int(file_id),)).fetchone()
            if not row:
                raise StudioError(404, "File not found.")
            if not is_admin(user):
                if row["project_id"]:
                    allowed_p = accessible_project_ids(db, user)
                    if allowed_p is not None and row["project_id"] not in allowed_p:
                        raise StudioError(403, "You do not have access to this file.")
                elif row["brand_id"]:
                    allowed_b = accessible_brand_ids(db, user)
                    if allowed_b is not None and row["brand_id"] not in allowed_b:
                        raise StudioError(403, "You do not have access to this file.")
            return dict(row)

    def resolve_media_for_share(self, token, file_id, download=False):
        with self.desk.db() as db:
            link = self._load_active_share(db, token)
            task_ids = self._share_task_ids(db, link)
            if not task_ids:
                raise StudioError(404, "No deliverables found for this share link.")
            marks = ",".join("?" for _ in task_ids)
            ver = db.execute(
                f"""SELECT v.task_id, t.status, f.*
                    FROM studio_task_versions v
                    JOIN studio_tasks t ON t.id=v.task_id
                    JOIN studio_files f ON f.id=v.file_id
                    WHERE v.file_id=? AND v.task_id IN ({marks})""",
                (int(file_id), *task_ids),
            ).fetchone()
            if not ver:
                raise StudioError(404, "File is not part of this share link.")
            if download and link["lock_download_until_approved"] and ver["status"] not in ("approved", "planned", "posted"):
                raise StudioError(403, "Downloads are locked until this cut is approved.")
            return dict(ver)

    def _require_manager(self, user):
        if not can_manage_workspace(user):
            raise StudioError(403, "Only admins and supervisors can perform this action.")

    # ------------------------------------------------------------------
    # Bootstrap
    # ------------------------------------------------------------------
    def bootstrap(self, user):
        uid = user_id_of(user)
        show_pricing = can_see_pricing(user)
        with self.desk.db() as db:
            allowed_brands = accessible_brand_ids(db, user)
            allowed_projects = accessible_project_ids(db, user)

            folders = [dict(r) for r in db.execute("SELECT * FROM studio_folders ORDER BY sort_order, id").fetchall()]
            brands_raw = db.execute("SELECT * FROM studio_brands WHERE active=1 ORDER BY sort_order, name COLLATE NOCASE").fetchall()
            brands = []
            brand_set = set()
            for r in brands_raw:
                if allowed_brands is not None and r["id"] not in allowed_brands:
                    continue
                item = dict(r)
                try:
                    item["style_links"] = json.loads(item.pop("style_links_json") or "[]")
                except Exception:
                    item["style_links"] = []
                item["intake_enabled"] = bool(item["intake_enabled"])
                brands.append(item)
                brand_set.add(item["id"])

            proj_raw = db.execute("SELECT * FROM studio_projects WHERE archived=0 ORDER BY sort_order, id").fetchall()
            projects = []
            proj_set = set()
            for r in proj_raw:
                if r["brand_id"] not in brand_set:
                    continue
                if allowed_projects is not None and r["id"] not in allowed_projects:
                    continue
                projects.append(dict(r))
                proj_set.add(r["id"])

            subfolders = []
            if proj_set:
                marks = ",".join("?" for _ in proj_set)
                subfolders = [
                    dict(r)
                    for r in db.execute(
                        f"SELECT * FROM studio_subfolders WHERE project_id IN ({marks}) ORDER BY sort_order, id",
                        tuple(proj_set),
                    ).fetchall()
                ]

            # Task counts & overdue counts scoped to visible projects
            task_where = "t.deleted_at IS NULL AND t.parent_task_id IS NULL"
            params = []
            if allowed_projects is not None:
                if not proj_set:
                    task_where += " AND 1=0"
                else:
                    marks = ",".join("?" for _ in proj_set)
                    task_where += f" AND t.project_id IN ({marks})"
                    params.extend(proj_set)

            now_ts = _now()
            counts_row = db.execute(
                f"""SELECT COUNT(*) AS total,
                           SUM(CASE WHEN t.deadline_at IS NOT NULL AND t.deadline_at < ?
                                     AND t.status NOT IN ('approved','planned','posted','archive')
                                    THEN 1 ELSE 0 END) AS overdue,
                           SUM(CASE WHEN t.deadline_at IS NOT NULL AND t.deadline_at >= ? AND t.deadline_at <= ?
                                     AND t.status NOT IN ('approved','planned','posted','archive')
                                    THEN 1 ELSE 0 END) AS due_week
                    FROM studio_tasks t WHERE {task_where}""",
                (now_ts, now_ts, now_ts + 7 * 86400, *params),
            ).fetchone()

            by_status = {s["key"]: 0 for s in TASK_STATUSES}
            for row in db.execute(
                f"SELECT t.status, COUNT(*) AS c FROM studio_tasks t WHERE {task_where} GROUP BY t.status",
                tuple(params),
            ).fetchall():
                by_status[row["status"]] = int(row["c"])

            by_project = {}
            for row in db.execute(
                f"""SELECT t.project_id, COUNT(*) AS total,
                           SUM(CASE WHEN t.status='to_be_edited' THEN 1 ELSE 0 END) AS to_be_edited,
                           SUM(CASE WHEN t.deadline_at IS NOT NULL AND t.deadline_at < ?
                                     AND t.status NOT IN ('approved','planned','posted','archive')
                                    THEN 1 ELSE 0 END) AS overdue
                    FROM studio_tasks t WHERE {task_where} GROUP BY t.project_id""",
                (now_ts, *params),
            ).fetchall():
                by_project[row["project_id"]] = {
                    "total": int(row["total"]),
                    "to_be_edited": int(row["to_be_edited"] or 0),
                    "overdue": int(row["overdue"] or 0),
                }

            for p in projects:
                p["counts"] = by_project.get(p["id"], {"total": 0, "to_be_edited": 0, "overdue": 0})

            storage_bytes = int(db.execute("SELECT COALESCE(SUM(size_bytes),0) FROM studio_files").fetchone()[0] or 0)
            trash_count = int(
                db.execute(
                    f"SELECT COUNT(*) FROM studio_tasks t WHERE t.deleted_at IS NOT NULL"
                    + (f" AND t.project_id IN ({','.join('?' for _ in proj_set)})" if allowed_projects is not None and proj_set else (" AND 1=0" if allowed_projects is not None else "")),
                    tuple(proj_set) if (allowed_projects is not None and proj_set) else (),
                ).fetchone()[0]
            )
            unread_notifs = int(
                db.execute("SELECT COUNT(*) FROM studio_notifications WHERE user_id=? AND read_at IS NULL", (uid,)).fetchone()[0]
            )

            members = [
                {
                    "id": 0,
                    "username": "admin",
                    "name": "Admin",
                    "email": "",
                    "role": "admin",
                    "sub_role": "Owner",
                    "weekly_capacity_hours": 40.0,
                    "active": True,
                }
            ]
            for r in db.execute(
                """SELECT id, username, name, email, role, sub_role, whatsapp_phone, avatar_url,
                          weekly_capacity_hours, timezone, active
                   FROM users WHERE active=1 ORDER BY role='admin' DESC, role='supervisor' DESC, name COLLATE NOCASE"""
            ).fetchall():
                members.append({
                    "id": r["id"],
                    "username": r["username"],
                    "name": r["name"] or r["username"],
                    "email": r["email"] if show_pricing else "",
                    "role": r["role"],
                    "sub_role": r["sub_role"] or "",
                    "whatsapp_phone": r["whatsapp_phone"] if show_pricing else "",
                    "avatar_url": r["avatar_url"] or "",
                    "weekly_capacity_hours": float(r["weekly_capacity_hours"] or 40.0),
                    "timezone": r["timezone"] or "America/Chicago",
                    "active": bool(r["active"]),
                })

            templates = [dict(r) for r in db.execute("SELECT * FROM studio_video_templates ORDER BY id").fetchall()]
            saved_views = [
                self._format_saved_view(r)
                for r in db.execute(
                    "SELECT * FROM studio_saved_views WHERE user_id=? OR is_shared=1 ORDER BY id DESC",
                    (uid,),
                ).fetchall()
            ]

        return {
            "business": self.desk.s.business,
            "mode": "live" if self.desk.s.live else "demo",
            "storage_backend": self.media.backend,
            "user": {
                "id": uid,
                "username": user.get("username", "admin"),
                "name": user.get("name", "Admin"),
                "role": user_role(user),
                "can_manage": can_manage_workspace(user),
                "can_see_pricing": show_pricing,
                "can_access_crm": user_role(user) in ("admin", "rep"),
            },
            "statuses": TASK_STATUSES,
            "project_stages": PROJECT_STAGES,
            "folders": folders,
            "brands": brands,
            "projects": projects,
            "subfolders": subfolders,
            "members": members,
            "templates": templates,
            "saved_views": saved_views,
            "counts": {
                "brands": len(brands),
                "projects": len(projects),
                "tasks": int(counts_row["total"] or 0),
                "overdue": int(counts_row["overdue"] or 0),
                "due_week": int(counts_row["due_week"] or 0),
                "trash": trash_count,
                "unread_notifications": unread_notifs,
                "by_status": by_status,
            },
            "storage": {
                "used_bytes": storage_bytes,
                "quota_bytes": self.desk.s.studio_storage_quota_gb * (1024 ** 3),
                "quota_gb": self.desk.s.studio_storage_quota_gb,
            },
        }

    # ------------------------------------------------------------------
    # Folders, Brands, Projects, Subfolders
    # ------------------------------------------------------------------
    def create_folder(self, data):
        name = _str(data, "name", 80, required=True)
        ts = _now()
        with self.desk.db(True) as db:
            order = int(db.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM studio_folders").fetchone()[0])
            fid = db.execute("INSERT INTO studio_folders(name, sort_order, created) VALUES (?,?,?)", (name, order, ts)).lastrowid
            row = dict(db.execute("SELECT * FROM studio_folders WHERE id=?", (fid,)).fetchone())
        return {"folder": row}

    def update_folder(self, fid, data):
        with self.desk.db(True) as db:
            row = db.execute("SELECT * FROM studio_folders WHERE id=?", (fid,)).fetchone()
            if not row:
                raise StudioError(404, "Folder not found.")
            name = _str({"name": row["name"], **data}, "name", 80, required=True)
            db.execute("UPDATE studio_folders SET name=? WHERE id=?", (name, fid))
            updated = dict(db.execute("SELECT * FROM studio_folders WHERE id=?", (fid,)).fetchone())
        return {"folder": updated}

    def delete_folder(self, fid):
        with self.desk.db(True) as db:
            db.execute("UPDATE studio_brands SET folder_id=NULL WHERE folder_id=?", (fid,))
            db.execute("DELETE FROM studio_folders WHERE id=?", (fid,))
        return {"ok": True}

    def create_brand(self, data, user):
        name = _str(data, "name", 120, required=True)
        kind = _str({"kind": "client", **data}, "kind", 20)
        if kind not in ("client", "internal"):
            raise StudioError(400, "Brand kind must be client or internal.")
        folder_id = _int(data, "folder_id", 1)
        prospect_id = _int(data, "prospect_id", 1)
        color = _str({"avatar_color": AVATAR_PALETTE[hash(name) % len(AVATAR_PALETTE)], **data}, "avatar_color", 24)
        brain = _str(data, "brand_brain_md", 20000)
        links = data.get("style_links") if isinstance(data.get("style_links"), list) else []
        rev_limit = _int(data, "default_revision_limit", 0, 50, default=2)
        default_project = _str(data, "default_project_name", 100, default="Shoot 1")
        ts = _now()
        base_slug = _slugify(name)
        with self.desk.db(True) as db:
            slug = base_slug
            suffix = 2
            while db.execute("SELECT 1 FROM studio_brands WHERE lower(slug)=lower(?)", (slug,)).fetchone():
                slug = f"{base_slug}-{suffix}"
                suffix += 1
            bid = db.execute(
                """INSERT INTO studio_brands(
                       folder_id, prospect_id, name, slug, kind, avatar_color, brand_brain_md,
                       style_links_json, default_revision_limit, intake_enabled, intake_token, active, sort_order, created, updated
                   ) VALUES (?,?,?,?,?,?,?,?,?,1,?,1,0,?,?)""",
                (folder_id, prospect_id, name, slug, kind, color, brain, json.dumps(links[:20]), rev_limit, secrets.token_urlsafe(18), ts, ts),
            ).lastrowid
            # Auto-grant all active supervisors
            if rule_enabled(db, "new_supervisors_get_every_brand"):
                for sup in db.execute("SELECT id FROM users WHERE role='supervisor' AND active=1").fetchall():
                    db.execute("INSERT OR IGNORE INTO studio_brand_acl(brand_id, user_id, access_level, created) VALUES (?,?,'supervisor',?)", (bid, sup["id"], ts))
            # Optional initial editor assignments
            for eid in (data.get("editor_ids") or []):
                try:
                    db.execute("INSERT OR IGNORE INTO studio_brand_acl(brand_id, user_id, access_level, created) VALUES (?,?,'editor',?)", (bid, int(eid), ts))
                except (TypeError, ValueError):
                    pass
            proj_id = None
            if default_project:
                proj_id = db.execute(
                    "INSERT INTO studio_projects(brand_id, name, stage, health, sort_order, created, updated) VALUES (?,?,'pre_production','on_track',0,?,?)",
                    (bid, default_project, ts, ts),
                ).lastrowid
            brand = dict(db.execute("SELECT * FROM studio_brands WHERE id=?", (bid,)).fetchone())
        return {"brand": brand, "default_project_id": proj_id}

    def create_brand_from_prospect(self, data, user):
        """One-click handoff from a Sales CRM prospect into a Studio Brand + default Shoot 1 project."""
        pid = _int(data, "prospect_id", 1)
        if not pid:
            raise StudioError(400, "prospect_id is required.")
        with self.desk.db() as db:
            p = db.execute(
                """SELECT p.id, p.name, p.company, p.stage, pp.website, pp.niche
                   FROM prospects p LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
                   WHERE p.id=?""",
                (pid,),
            ).fetchone()
            if not p:
                raise StudioError(404, "Prospect not found.")
            existing = db.execute("SELECT * FROM studio_brands WHERE prospect_id=?", (pid,)).fetchone()
            if existing:
                return {"brand": dict(existing), "already_existed": True, "studio_url": f"/studio#brand/{existing['id']}"}
            client_folder = db.execute("SELECT id FROM studio_folders WHERE lower(name) LIKE '%client%' ORDER BY id LIMIT 1").fetchone()
            folder_id = client_folder["id"] if client_folder else None
        brand_name = (p["company"] or p["name"] or f"Client #{pid}").strip()
        notes = f"## Client Onboarding\n- Contact: {p['name'] or brand_name}\n"
        if p["niche"]:
            notes += f"- Niche: {p['niche']}\n"
        if p["website"]:
            notes += f"- Website: {p['website']}\n"
        res = self.create_brand(
            {
                "name": brand_name,
                "folder_id": folder_id,
                "prospect_id": pid,
                "kind": "client",
                "brand_brain_md": notes,
                "default_project_name": data.get("project_name") or "Shoot 1 — Onboarding",
                "editor_ids": data.get("editor_ids") or [],
            },
            user,
        )
        res["already_existed"] = False
        res["studio_url"] = f"/studio#brand/{res['brand']['id']}"
        return res

    def get_brand(self, bid, user):
        with self.desk.db() as db:
            allowed = accessible_brand_ids(db, user)
            if allowed is not None and bid not in allowed:
                raise StudioError(403, "Brand access denied.")
            row = db.execute("SELECT * FROM studio_brands WHERE id=?", (bid,)).fetchone()
            if not row:
                raise StudioError(404, "Brand not found.")
            brand = dict(row)
            brand["style_links"] = json.loads(brand.pop("style_links_json") or "[]")
            brand["intake_enabled"] = bool(brand["intake_enabled"])
            assets = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM studio_files WHERE brand_id=? AND asset_scope='brand_asset' ORDER BY created DESC",
                    (bid,),
                ).fetchall()
            ]
            acl = [
                dict(r)
                for r in db.execute(
                    """SELECT ba.user_id, ba.access_level, u.name, u.username, u.role, u.sub_role
                       FROM studio_brand_acl ba JOIN users u ON u.id=ba.user_id
                       WHERE ba.brand_id=?""",
                    (bid,),
                ).fetchall()
            ]
        return {"brand": brand, "assets": assets, "members": acl}

    def update_brand(self, bid, data):
        with self.desk.db(True) as db:
            row = db.execute("SELECT * FROM studio_brands WHERE id=?", (bid,)).fetchone()
            if not row:
                raise StudioError(404, "Brand not found.")
            name = _str({"name": row["name"], **data}, "name", 120, required=True)
            folder_id = data["folder_id"] if "folder_id" in data else row["folder_id"]
            color = _str({"avatar_color": row["avatar_color"], **data}, "avatar_color", 24)
            brain = _str({"brand_brain_md": row["brand_brain_md"], **data}, "brand_brain_md", 20000)
            links_json = json.dumps(data["style_links"][:20]) if isinstance(data.get("style_links"), list) else row["style_links_json"]
            rev_lim = _int(data, "default_revision_limit", 0, 50, default=row["default_revision_limit"])
            intake_on = int(bool(data["intake_enabled"])) if "intake_enabled" in data else row["intake_enabled"]
            intake_token = row["intake_token"] or secrets.token_urlsafe(18)
            db.execute(
                """UPDATE studio_brands
                   SET name=?, folder_id=?, avatar_color=?, brand_brain_md=?, style_links_json=?,
                       default_revision_limit=?, intake_enabled=?, intake_token=?, updated=?
                   WHERE id=?""",
                (name, folder_id, color, brain, links_json, rev_lim, intake_on, intake_token, _now(), bid),
            )
            brand = dict(db.execute("SELECT * FROM studio_brands WHERE id=?", (bid,)).fetchone())
        return {"brand": brand}

    def delete_brand(self, bid):
        with self.desk.db(True) as db:
            db.execute("DELETE FROM studio_brands WHERE id=?", (bid,))
        return {"ok": True}

    def create_project(self, data, user):
        brand_id = _int(data, "brand_id", 1)
        if not brand_id:
            raise StudioError(400, "brand_id is required.")
        name = _str(data, "name", 120, required=True)
        stage = _str({"stage": "pre_production", **data}, "stage", 30)
        if stage not in PROJECT_STAGE_KEYS:
            raise StudioError(400, "Invalid project stage.")
        health = _str({"health": "on_track", **data}, "health", 20)
        if health not in PROJECT_HEALTH_KEYS:
            raise StudioError(400, "Invalid project health.")
        start_date = _str(data, "start_date", 20)
        due_date = _str(data, "due_date", 20)
        ts = _now()
        with self.desk.db(True) as db:
            if not db.execute("SELECT 1 FROM studio_brands WHERE id=?", (brand_id,)).fetchone():
                raise StudioError(404, "Brand not found.")
            pid = db.execute(
                """INSERT INTO studio_projects(brand_id, name, stage, health, start_date, due_date, sort_order, created, updated)
                   VALUES (?,?,?,?,?,?,0,?,?)""",
                (brand_id, name, stage, health, start_date, due_date, ts, ts),
            ).lastrowid
            proj = dict(db.execute("SELECT * FROM studio_projects WHERE id=?", (pid,)).fetchone())
        return {"project": proj}

    def update_project(self, pid, data):
        with self.desk.db(True) as db:
            row = db.execute("SELECT * FROM studio_projects WHERE id=?", (pid,)).fetchone()
            if not row:
                raise StudioError(404, "Project not found.")
            name = _str({"name": row["name"], **data}, "name", 120, required=True)
            stage = _str({"stage": row["stage"], **data}, "stage", 30)
            if stage not in PROJECT_STAGE_KEYS:
                raise StudioError(400, "Invalid project stage.")
            health = _str({"health": row["health"], **data}, "health", 20)
            if health not in PROJECT_HEALTH_KEYS:
                raise StudioError(400, "Invalid project health.")
            start_date = _str({"start_date": row["start_date"], **data}, "start_date", 20)
            due_date = _str({"due_date": row["due_date"], **data}, "due_date", 20)
            archived = int(bool(data["archived"])) if "archived" in data else row["archived"]
            db.execute(
                """UPDATE studio_projects SET name=?, stage=?, health=?, start_date=?, due_date=?, archived=?, updated=?
                   WHERE id=?""",
                (name, stage, health, start_date, due_date, archived, _now(), pid),
            )
            proj = dict(db.execute("SELECT * FROM studio_projects WHERE id=?", (pid,)).fetchone())
        return {"project": proj}

    def delete_project(self, pid):
        with self.desk.db(True) as db:
            db.execute("DELETE FROM studio_projects WHERE id=?", (pid,))
        return {"ok": True}

    def create_subfolder(self, data):
        pid = _int(data, "project_id", 1)
        if not pid:
            raise StudioError(400, "project_id is required.")
        name = _str(data, "name", 100, required=True)
        with self.desk.db(True) as db:
            sid = db.execute(
                "INSERT INTO studio_subfolders(project_id, name, sort_order, created) VALUES (?,?,0,?)",
                (pid, name, _now()),
            ).lastrowid
            sf = dict(db.execute("SELECT * FROM studio_subfolders WHERE id=?", (sid,)).fetchone())
        return {"subfolder": sf}

    # ------------------------------------------------------------------
    # Tasks & Pipeline Views
    # ------------------------------------------------------------------
    def _enrich_tasks(self, db, rows, user, include_variants=True):
        if not rows:
            return []
        uid = user_id_of(user)
        show_pricing = can_see_pricing(user)
        ids = [r["id"] for r in rows]
        marks = ",".join("?" for _ in ids)

        # Assignees
        assignees_map = {tid: [] for tid in ids}
        for ar in db.execute(
            f"""SELECT ta.task_id, ta.user_id, ta.role_tag,
                       COALESCE(u.name, CASE WHEN ta.user_id=0 THEN 'Admin' ELSE 'Member' END) AS name,
                       COALESCE(u.role, 'admin') AS role,
                       COALESCE(u.sub_role, '') AS sub_role
                FROM studio_task_assignees ta
                LEFT JOIN users u ON u.id=ta.user_id
                WHERE ta.task_id IN ({marks})""",
            tuple(ids),
        ).fetchall():
            assignees_map[ar["task_id"]].append(dict(ar))

        # Latest version file metadata
        ver_map = {}
        for vr in db.execute(
            f"""SELECT v.task_id, v.version_num, f.id AS file_id, f.original_name, f.mime_type,
                       f.file_kind, f.size_bytes, f.duration_sec, f.aspect_ratio, f.thumb_key, f.external_url
                FROM studio_task_versions v
                LEFT JOIN studio_files f ON f.id=v.file_id
                WHERE v.task_id IN ({marks})
                ORDER BY v.version_num DESC""",
            tuple(ids),
        ).fetchall():
            if vr["task_id"] not in ver_map:
                ver_map[vr["task_id"]] = dict(vr)

        # Comment & unread & mention counts
        comment_map = {}
        for cr in db.execute(
            f"""SELECT c.task_id,
                       COUNT(*) AS total,
                       SUM(CASE WHEN c.resolved_at IS NULL THEN 1 ELSE 0 END) AS open_count,
                       SUM(CASE WHEN c.created > COALESCE(r.last_read_at, 0) THEN 1 ELSE 0 END) AS unread_count,
                       SUM(CASE WHEN c.mentions_json != '[]' AND c.resolved_at IS NULL THEN 1 ELSE 0 END) AS mention_count
                FROM studio_comments c
                LEFT JOIN studio_comment_reads r ON r.task_id=c.task_id AND r.user_id=?
                WHERE c.task_id IN ({marks})
                GROUP BY c.task_id""",
            (uid, *ids),
        ).fetchall():
            comment_map[cr["task_id"]] = {
                "total": int(cr["total"] or 0),
                "open": int(cr["open_count"] or 0),
                "unread": int(cr["unread_count"] or 0),
                "mentions": int(cr["mention_count"] or 0),
            }

        # Variant children
        variants_map = {tid: [] for tid in ids}
        if include_variants:
            child_rows = db.execute(
                f"""SELECT t.*, p.name AS project_name, p.brand_id, b.name AS brand_name, b.avatar_color AS brand_color,
                           sf.name AS subfolder_name
                    FROM studio_tasks t
                    JOIN studio_projects p ON p.id=t.project_id
                    JOIN studio_brands b ON b.id=p.brand_id
                    LEFT JOIN studio_subfolders sf ON sf.id=t.subfolder_id
                    WHERE t.parent_task_id IN ({marks}) AND t.deleted_at IS NULL
                    ORDER BY t.sort_order, t.id""",
                tuple(ids),
            ).fetchall()
            if child_rows:
                enriched_children = self._enrich_tasks(db, child_rows, user, include_variants=False)
                for ch in enriched_children:
                    variants_map[ch["parent_task_id"]].append(ch)

        out = []
        now_ts = _now()
        for r in rows:
            item = dict(r)
            item["locked"] = bool(item["locked"])
            if not show_pricing:
                item["price_cents"] = None
                item["editor_pay_cents"] = None
            item["assignees"] = assignees_map.get(item["id"], [])
            item["media"] = ver_map.get(item["id"])
            item["comments"] = comment_map.get(item["id"], {"total": 0, "open": 0, "unread": 0, "mentions": 0})
            item["variants"] = variants_map.get(item["id"], [])
            item["overdue"] = bool(
                item["deadline_at"] and item["deadline_at"] < now_ts
                and item["status"] not in ("approved", "planned", "posted", "archive")
            )
            item["revision_over_limit"] = bool(
                item["revision_limit"] and item["revision_count"] >= item["revision_limit"]
            )
            out.append(item)
        return out

    def list_tasks(self, query, user):
        uid = user_id_of(user)
        trash = _q1(query, "trash") == "1"
        folder_id = _q1(query, "folder_id")
        brand_id = _q1(query, "brand_id")
        project_id = _q1(query, "project_id")
        subfolder_id = _q1(query, "subfolder_id")
        status = _q1(query, "status")
        editor = _q1(query, "editor")
        deadline = _q1(query, "deadline")
        file_type = _q1(query, "file_type")
        task_kind = _q1(query, "task_kind")
        version_filter = _q1(query, "versions")
        search = _q1(query, "search").strip().lower()
        sort = _q1(query, "sort", "custom")

        with self.desk.db() as db:
            allowed_projects = accessible_project_ids(db, user)
            where = ["t.parent_task_id IS NULL"]
            params = []
            if trash:
                where.append("t.deleted_at IS NOT NULL")
            else:
                where.append("t.deleted_at IS NULL")

            if allowed_projects is not None:
                if not allowed_projects:
                    return {"tasks": [], "total": 0}
                marks = ",".join("?" for _ in allowed_projects)
                where.append(f"t.project_id IN ({marks})")
                params.extend(allowed_projects)
                if user_role(user) == "editor":
                    # Editors with brand/project ACL see project tasks, or tasks assigned to them.
                    pass

            if folder_id.isdigit():
                where.append("b.folder_id=?")
                params.append(int(folder_id))
            if brand_id.isdigit():
                where.append("p.brand_id=?")
                params.append(int(brand_id))
            if project_id.isdigit():
                where.append("t.project_id=?")
                params.append(int(project_id))
            if subfolder_id.isdigit():
                where.append("t.subfolder_id=?")
                params.append(int(subfolder_id))
            if status and status in TASK_STATUS_KEYS:
                where.append("t.status=?")
                params.append(status)
            if task_kind and task_kind in TASK_KINDS:
                where.append("t.task_kind=?")
                params.append(task_kind)
            if editor:
                if editor == "me":
                    where.append("EXISTS (SELECT 1 FROM studio_task_assignees ta WHERE ta.task_id=t.id AND ta.user_id=?)")
                    params.append(uid)
                elif editor == "none":
                    where.append("NOT EXISTS (SELECT 1 FROM studio_task_assignees ta WHERE ta.task_id=t.id)")
                elif editor.isdigit():
                    where.append("EXISTS (SELECT 1 FROM studio_task_assignees ta WHERE ta.task_id=t.id AND ta.user_id=?)")
                    params.append(int(editor))
            now_ts = _now()
            if deadline == "overdue":
                where.append("t.deadline_at IS NOT NULL AND t.deadline_at < ? AND t.status NOT IN ('approved','planned','posted','archive')")
                params.append(now_ts)
            elif deadline == "today":
                where.append("t.deadline_at IS NOT NULL AND t.deadline_at >= ? AND t.deadline_at < ?")
                params.extend([now_ts - 43200, now_ts + 86400])
            elif deadline == "week":
                where.append("t.deadline_at IS NOT NULL AND t.deadline_at >= ? AND t.deadline_at <= ?")
                params.extend([now_ts, now_ts + 7 * 86400])
            elif deadline == "none":
                where.append("t.deadline_at IS NULL")
            if file_type in ("video", "audio", "image", "document"):
                where.append(
                    "EXISTS (SELECT 1 FROM studio_task_versions v JOIN studio_files f ON f.id=v.file_id WHERE v.task_id=t.id AND f.file_kind=?)"
                )
                params.append(file_type)
            if version_filter == "v1":
                where.append("t.active_version_num = 1")
            elif version_filter == "v2plus":
                where.append("t.active_version_num >= 2")
            if search:
                like = f"%{search}%"
                where.append("(lower(t.title) LIKE ? OR lower(b.name) LIKE ? OR lower(p.name) LIKE ?)")
                params.extend([like, like, like])

            order_sql = {
                "deadline": "COALESCE(t.deadline_at, 9999999999) ASC, t.id DESC",
                "newest": "t.created DESC, t.id DESC",
                "updated": "t.updated DESC, t.id DESC",
                "title": "t.title COLLATE NOCASE ASC",
                "priority": "CASE t.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END ASC, t.id DESC",
            }.get(sort, "t.sort_order ASC, t.updated DESC, t.id DESC")

            rows = db.execute(
                f"""SELECT t.*, p.name AS project_name, p.brand_id,
                           b.name AS brand_name, b.avatar_color AS brand_color,
                           sf.name AS subfolder_name
                    FROM studio_tasks t
                    JOIN studio_projects p ON p.id=t.project_id
                    JOIN studio_brands b ON b.id=p.brand_id
                    LEFT JOIN studio_subfolders sf ON sf.id=t.subfolder_id
                    WHERE {' AND '.join(where)}
                    ORDER BY {order_sql}
                    LIMIT 500""",
                tuple(params),
            ).fetchall()
            tasks = self._enrich_tasks(db, rows, user)
        return {"tasks": tasks, "total": len(tasks)}

    def create_task(self, data, user):
        project_id = _int(data, "project_id", 1)
        if not project_id:
            raise StudioError(400, "Choose a project for this task.")
        title = _str(data, "title", 180, required=True)
        task_kind = _str({"task_kind": "media", **data}, "task_kind", 30)
        if task_kind not in TASK_KINDS:
            raise StudioError(400, "Invalid task_kind.")
        status = _str({"status": "to_be_edited", **data}, "status", 40)
        if status not in TASK_STATUS_KEYS:
            raise StudioError(400, "Invalid status.")
        priority = _str({"priority": "none", **data}, "priority", 20)
        if priority not in PRIORITY_KEYS:
            raise StudioError(400, "Invalid priority.")
        subfolder_id = _int(data, "subfolder_id", 1)
        parent_task_id = _int(data, "parent_task_id", 1)
        brief_md = _str(data, "brief_md", 20000)
        script_md = _str(data, "script_md", 50000)
        deadline_at = _parse_date_ts(data.get("deadline_at"))
        posting_at = _parse_date_ts(data.get("posting_at"))
        template_id = _int(data, "template_id", 1)
        price_cents = _int(data, "price_cents", 0, default=0) if can_see_pricing(user) else 0
        editor_pay_cents = _int(data, "editor_pay_cents", 0, default=0) if can_see_pricing(user) else 0
        time_est = _int(data, "time_estimate_min", 0, 10000, default=60)
        ts = _now()
        with self.desk.db(True) as db:
            allowed_p = accessible_project_ids(db, user)
            if allowed_p is not None and project_id not in allowed_p:
                raise StudioError(403, "You do not have access to this project.")
            proj = db.execute("SELECT id, brand_id FROM studio_projects WHERE id=?", (project_id,)).fetchone()
            if not proj:
                raise StudioError(404, "Project not found.")
            brand = db.execute("SELECT default_revision_limit FROM studio_brands WHERE id=?", (proj["brand_id"],)).fetchone()
            rev_lim = _int(data, "revision_limit", 0, 50, default=int(brand["default_revision_limit"] if brand else 2))
            if template_id:
                tpl = db.execute("SELECT * FROM studio_video_templates WHERE id=?", (template_id,)).fetchone()
                if tpl:
                    if not price_cents:
                        price_cents = int(tpl["default_price_cents"] or 0)
                    if not editor_pay_cents:
                        editor_pay_cents = int(tpl["default_editor_pay_cents"] or 0)
                    if not brief_md and tpl["default_brief_md"]:
                        brief_md = tpl["default_brief_md"]

            tid = db.execute(
                """INSERT INTO studio_tasks(
                       project_id, subfolder_id, parent_task_id, task_kind, title, brief_md, script_md,
                       status, priority, deadline_at, posting_at, revision_limit, time_estimate_min,
                       price_cents, editor_pay_cents, template_id, active_version_num, locked, sort_order, created, updated
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,0,?,?)""",
                (
                    project_id, subfolder_id, parent_task_id, task_kind, title, brief_md, script_md,
                    status, priority, deadline_at, posting_at, rev_lim, time_est,
                    price_cents, editor_pay_cents, template_id, 1 if status == "posted" else 0, ts, ts,
                ),
            ).lastrowid

            # Assignees
            assignee_ids = data.get("assignee_ids") if isinstance(data.get("assignee_ids"), list) else []
            if user_role(user) == "editor" and user_id_of(user) not in assignee_ids:
                assignee_ids = [user_id_of(user), *assignee_ids]
            for aid in assignee_ids:
                try:
                    db.execute(
                        "INSERT OR IGNORE INTO studio_task_assignees(task_id, user_id, role_tag, assigned_at) VALUES (?,?,'Editor',?)",
                        (tid, int(aid), ts),
                    )
                except (TypeError, ValueError):
                    pass

            # Attach initial uploaded file as V1 if provided
            file_id = _int(data, "file_id", 1)
            if file_id:
                db.execute(
                    """INSERT INTO studio_task_versions(task_id, version_num, file_id, notes, uploaded_by, uploaded_by_name, created)
                       VALUES (?,1,?,'Initial upload',?,?,?)""",
                    (tid, file_id, user_id_of(user), user.get("name", "User"), ts),
                )

            # Create child cuts if task_kind == 'variant_parent' and variant_titles supplied
            if task_kind == "variant_parent":
                for idx, vtitle in enumerate(data.get("variant_titles") or ["Cut A (9:16)", "Cut B (9:16)"]):
                    vt = str(vtitle).strip()[:160]
                    if vt:
                        db.execute(
                            """INSERT INTO studio_tasks(
                                   project_id, subfolder_id, parent_task_id, task_kind, title, status, priority,
                                   active_version_num, sort_order, created, updated
                               ) VALUES (?,?,?,'variant',?,?,?,1,?,?,?)""",
                            (project_id, subfolder_id, tid, vt, status, priority, idx, ts, ts),
                        )

            db.execute(
                """INSERT INTO studio_status_history(task_id, from_status, to_status, actor_user_id, actor_label, reason, created)
                   VALUES (?,'',?,?,?,'Created',?)""",
                (tid, status, user_id_of(user), user.get("name", "User"), ts),
            )
            row = db.execute(
                """SELECT t.*, p.name AS project_name, p.brand_id, b.name AS brand_name, b.avatar_color AS brand_color,
                          sf.name AS subfolder_name
                   FROM studio_tasks t
                   JOIN studio_projects p ON p.id=t.project_id
                   JOIN studio_brands b ON b.id=p.brand_id
                   LEFT JOIN studio_subfolders sf ON sf.id=t.subfolder_id
                   WHERE t.id=?""",
                (tid,),
            ).fetchone()
            enriched = self._enrich_tasks(db, [row], user)[0]
        return {"task": enriched}

    def get_task_detail(self, tid, user):
        with self.desk.db() as db:
            if not can_access_task(db, user, tid):
                raise StudioError(403, "You do not have access to this task.")
            row = db.execute(
                """SELECT t.*, p.name AS project_name, p.brand_id, b.name AS brand_name, b.avatar_color AS brand_color,
                          b.brand_brain_md, b.style_links_json, sf.name AS subfolder_name
                   FROM studio_tasks t
                   JOIN studio_projects p ON p.id=t.project_id
                   JOIN studio_brands b ON b.id=p.brand_id
                   LEFT JOIN studio_subfolders sf ON sf.id=t.subfolder_id
                   WHERE t.id=?""",
                (tid,),
            ).fetchone()
            if not row:
                raise StudioError(404, "Task not found.")
            task = self._enrich_tasks(db, [row], user)[0]
            try:
                task["brand_style_links"] = json.loads(row["style_links_json"] or "[]")
            except Exception:
                task["brand_style_links"] = []

            versions = [
                dict(v)
                for v in db.execute(
                    """SELECT v.*, f.original_name, f.mime_type, f.file_kind, f.size_bytes,
                              f.duration_sec, f.width, f.height, f.aspect_ratio, f.storage_backend,
                              f.storage_key, f.thumb_key, f.external_url
                       FROM studio_task_versions v
                       LEFT JOIN studio_files f ON f.id=v.file_id
                       WHERE v.task_id=?
                       ORDER BY v.version_num DESC""",
                    (tid,),
                ).fetchall()
            ]
            for v in versions:
                v["stream_url"] = self._media_url_for(v) if v.get("file_id") else ""

            comments = [
                self._format_comment(c)
                for c in db.execute(
                    "SELECT * FROM studio_comments WHERE task_id=? ORDER BY created ASC, id ASC",
                    (tid,),
                ).fetchall()
            ]
            history = [
                dict(h)
                for h in db.execute(
                    "SELECT * FROM studio_status_history WHERE task_id=? ORDER BY created DESC LIMIT 30",
                    (tid,),
                ).fetchall()
            ]
            # Sibling filmstrip in same project
            siblings = [
                dict(s)
                for s in db.execute(
                    """SELECT t.id, t.title, t.status, t.active_version_num, t.task_kind,
                              v.file_id AS file_id, f.file_kind AS file_kind, f.mime_type AS mime_type
                       FROM studio_tasks t
                       LEFT JOIN studio_task_versions v
                         ON v.id = (SELECT v2.id FROM studio_task_versions v2 WHERE v2.task_id=t.id ORDER BY v2.version_num DESC LIMIT 1)
                       LEFT JOIN studio_files f ON f.id = v.file_id
                       WHERE t.project_id=? AND t.deleted_at IS NULL AND t.parent_task_id IS NULL
                       ORDER BY t.sort_order, t.id
                       LIMIT 60""",
                    (row["project_id"],),
                ).fetchall()
            ]
            share_links = [
                dict(sl)
                for sl in db.execute(
                    "SELECT * FROM studio_share_links WHERE scope='task' AND scope_id=? AND revoked=0 ORDER BY created DESC",
                    (tid,),
                ).fetchall()
            ]
        return {
            "task": task,
            "versions": versions,
            "comments": comments,
            "history": history,
            "siblings": siblings,
            "share_links": share_links,
        }

    def update_task(self, tid, data, user):
        with self.desk.db(True) as db:
            if not can_access_task(db, user, tid):
                raise StudioError(403, "You do not have access to this task.")
            row = db.execute("SELECT * FROM studio_tasks WHERE id=?", (tid,)).fetchone()
            if not row:
                raise StudioError(404, "Task not found.")
            if row["locked"] and not can_manage_workspace(user) and data.get("status") != row["status"]:
                raise StudioError(403, "Posted tasks are locked. Only an admin or supervisor can unlock them.")

            ts = _now()
            updates = {}
            if "title" in data:
                updates["title"] = _str(data, "title", 180, required=True)
            if "brief_md" in data:
                updates["brief_md"] = _str(data, "brief_md", 20000)
            if "script_md" in data:
                updates["script_md"] = _str(data, "script_md", 50000)
            if "caption_text" in data:
                updates["caption_text"] = _str(data, "caption_text", 10000)
            if "transcript_text" in data:
                updates["transcript_text"] = _str(data, "transcript_text", 80000)
            if "priority" in data:
                prio = _str(data, "priority", 20)
                if prio not in PRIORITY_KEYS:
                    raise StudioError(400, "Invalid priority.")
                updates["priority"] = prio
            if "deadline_at" in data:
                updates["deadline_at"] = _parse_date_ts(data["deadline_at"])
            if "posting_at" in data:
                updates["posting_at"] = _parse_date_ts(data["posting_at"])
            if "posted_url" in data:
                updates["posted_url"] = _str(data, "posted_url", 500)
            if "posted_platform" in data:
                plat = _str(data, "posted_platform", 30).lower()
                if plat not in PLATFORMS:
                    raise StudioError(400, "Invalid platform.")
                updates["posted_platform"] = plat
            if "subfolder_id" in data:
                updates["subfolder_id"] = _int(data, "subfolder_id", 1)
            if "project_id" in data and can_manage_workspace(user):
                updates["project_id"] = _int(data, "project_id", 1)
            if "time_estimate_min" in data:
                updates["time_estimate_min"] = _int(data, "time_estimate_min", 0, 10000, default=0)
            if "time_tracked_min" in data:
                updates["time_tracked_min"] = _int(data, "time_tracked_min", 0, 50000, default=0)
            if can_see_pricing(user):
                if "price_cents" in data:
                    updates["price_cents"] = _int(data, "price_cents", 0, default=0)
                if "editor_pay_cents" in data:
                    updates["editor_pay_cents"] = _int(data, "editor_pay_cents", 0, default=0)
                if "revision_limit" in data:
                    updates["revision_limit"] = _int(data, "revision_limit", 0, 50, default=0)
            if "locked" in data and can_manage_workspace(user):
                updates["locked"] = 1 if data["locked"] else 0

            if updates:
                updates["updated"] = ts
                cols = ", ".join(f"{k}=?" for k in updates)
                db.execute(f"UPDATE studio_tasks SET {cols} WHERE id=?", (*updates.values(), tid))

            if "assignee_ids" in data and isinstance(data["assignee_ids"], list):
                if not can_manage_workspace(user):
                    raise StudioError(403, "Only admins and supervisors can reassign editors.")
                db.execute("DELETE FROM studio_task_assignees WHERE task_id=?", (tid,))
                for aid in data["assignee_ids"]:
                    try:
                        db.execute(
                            "INSERT OR IGNORE INTO studio_task_assignees(task_id, user_id, role_tag, assigned_at) VALUES (?,?,'Editor',?)",
                            (tid, int(aid), ts),
                        )
                    except (TypeError, ValueError):
                        pass

            transition = None
            if "status" in data and data["status"] != row["status"]:
                new_status = _str(data, "status", 40)
                if new_status not in TASK_STATUS_KEYS:
                    raise StudioError(400, "Invalid status.")
                if user_role(user) == "editor" and new_status in ("approved", "planned", "posted"):
                    raise StudioError(403, "Editors can submit for review but cannot approve or publish deliverables.")
                transition = transition_task_status(
                    db,
                    tid,
                    new_status,
                    actor_user_id=user_id_of(user),
                    actor_label=user.get("name", "User"),
                    reason=_str(data, "reason", 200),
                )

            refreshed = db.execute(
                """SELECT t.*, p.name AS project_name, p.brand_id, b.name AS brand_name, b.avatar_color AS brand_color,
                          sf.name AS subfolder_name
                   FROM studio_tasks t
                   JOIN studio_projects p ON p.id=t.project_id
                   JOIN studio_brands b ON b.id=p.brand_id
                   LEFT JOIN studio_subfolders sf ON sf.id=t.subfolder_id
                   WHERE t.id=?""",
                (tid,),
            ).fetchone()
            enriched = self._enrich_tasks(db, [refreshed], user)[0]
        return {"task": enriched, "transition": transition}

    def bulk_tasks(self, data, user):
        ids = [int(i) for i in (data.get("ids") or []) if str(i).isdigit()]
        action = _str(data, "action", 40, required=True)
        if not ids:
            raise StudioError(400, "Select at least one task.")
        updated = 0
        with self.desk.db(True) as db:
            for tid in ids:
                if not can_access_task(db, user, tid):
                    continue
                if action == "status":
                    st = _str(data, "status", 40, required=True)
                    if st not in TASK_STATUS_KEYS:
                        raise StudioError(400, "Invalid status.")
                    transition_task_status(db, tid, st, actor_user_id=user_id_of(user), actor_label=user.get("name", "User"), reason="Bulk update")
                    updated += 1
                elif action == "assign":
                    self._require_manager(user)
                    aid = _int(data, "assignee_id", 0)
                    if aid is not None:
                        db.execute("INSERT OR IGNORE INTO studio_task_assignees(task_id, user_id, role_tag, assigned_at) VALUES (?,?,'Editor',?)", (tid, aid, _now()))
                        updated += 1
                elif action == "deadline":
                    dl = _parse_date_ts(data.get("deadline_at"))
                    db.execute("UPDATE studio_tasks SET deadline_at=?, updated=? WHERE id=?", (dl, _now(), tid))
                    updated += 1
                elif action == "delete":
                    db.execute("UPDATE studio_tasks SET deleted_at=?, updated=? WHERE id=?", (_now(), _now(), tid))
                    updated += 1
                elif action == "restore":
                    db.execute("UPDATE studio_tasks SET deleted_at=NULL, updated=? WHERE id=?", (_now(), tid))
                    updated += 1
        return {"ok": True, "updated": updated}

    def delete_task(self, tid, user, permanent=False):
        with self.desk.db(True) as db:
            if not can_access_task(db, user, tid):
                raise StudioError(403, "Forbidden.")
            if permanent:
                self._require_manager(user)
                db.execute("DELETE FROM studio_tasks WHERE id=?", (tid,))
            else:
                db.execute("UPDATE studio_tasks SET deleted_at=?, updated=? WHERE id=?", (_now(), _now(), tid))
        return {"ok": True}

    def restore_task(self, tid, user):
        with self.desk.db(True) as db:
            if not can_access_task(db, user, tid):
                raise StudioError(403, "Forbidden.")
            db.execute("UPDATE studio_tasks SET deleted_at=NULL, updated=? WHERE id=?", (_now(), tid))
        return {"ok": True}

    def add_task_version(self, tid, data, user):
        file_id = _int(data, "file_id", 1)
        notes = _str(data, "notes", 500)
        ts = _now()
        with self.desk.db(True) as db:
            if not can_access_task(db, user, tid):
                raise StudioError(403, "Forbidden.")
            row = db.execute("SELECT * FROM studio_tasks WHERE id=?", (tid,)).fetchone()
            if not row:
                raise StudioError(404, "Task not found.")
            max_ver = int(
                db.execute("SELECT COALESCE(MAX(version_num), 0) FROM studio_task_versions WHERE task_id=?", (tid,)).fetchone()[0]
            )
            next_v = max(max_ver, int(row["active_version_num"] or 0)) + 1
            db.execute(
                """INSERT INTO studio_task_versions(task_id, version_num, file_id, notes, uploaded_by, uploaded_by_name, created)
                   VALUES (?,?,?,?,?,?,?)""",
                (tid, next_v, file_id, notes, user_id_of(user), user.get("name", "User"), ts),
            )
            db.execute("UPDATE studio_tasks SET active_version_num=?, updated=? WHERE id=?", (next_v, ts, tid))
            on_version_uploaded(db, tid, next_v, actor_label=user.get("name", "User"))
        return {"ok": True, "version_num": next_v}

    # ------------------------------------------------------------------
    # Comments & Unread Tracking
    # ------------------------------------------------------------------
    def _format_comment(self, row):
        item = dict(row)
        try:
            item["drawing"] = json.loads(item.pop("drawing_json") or "null") if item.get("drawing_json") else None
        except Exception:
            item["drawing"] = None
        try:
            item["mentions"] = json.loads(item.pop("mentions_json") or "[]")
        except Exception:
            item["mentions"] = []
        item["resolved"] = bool(item["resolved_at"])
        item["voice_url"] = f"/api/studio/media/{item['voice_file_id']}" if item.get("voice_file_id") else ""
        return item

    def list_comments(self, tid, user, version=""):
        with self.desk.db() as db:
            if not can_access_task(db, user, tid):
                raise StudioError(403, "Forbidden.")
            sql = "SELECT * FROM studio_comments WHERE task_id=?"
            params = [tid]
            if version.isdigit():
                sql += " AND version_num=?"
                params.append(int(version))
            sql += " ORDER BY created ASC, id ASC"
            rows = db.execute(sql, tuple(params)).fetchall()
        return {"comments": [self._format_comment(r) for r in rows]}

    def create_comment(self, tid, data, user):
        body = _str(data, "body", 4000)
        drawing = data.get("drawing")
        voice_file_id = _int(data, "voice_file_id", 1)
        if not body and not drawing and not voice_file_id:
            raise StudioError(400, "Enter a comment, drawing, or voice note.")
        visibility = _str({"visibility": "internal", **data}, "visibility", 20)
        if visibility not in ("internal", "client"):
            raise StudioError(400, "Visibility must be internal or client.")
        version_num = _int(data, "version_num", 1, 999, default=1)
        parent_comment_id = _int(data, "parent_comment_id", 1)
        tc_start = _int(data, "timecode_start_ms", 0, 86400000)
        tc_end = _int(data, "timecode_end_ms", 0, 86400000)
        if tc_start is not None and tc_end is not None and tc_end < tc_start:
            tc_start, tc_end = tc_end, tc_start
        mentions = re.findall(r"@([A-Za-z0-9._-]{2,40})", body)
        ts = _now()
        with self.desk.db(True) as db:
            if not can_access_task(db, user, tid):
                raise StudioError(403, "Forbidden.")
            cid = db.execute(
                """INSERT INTO studio_comments(
                       task_id, version_num, parent_comment_id, visibility, author_user_id,
                       author_name, author_email, body, timecode_start_ms, timecode_end_ms,
                       drawing_json, voice_file_id, mentions_json, created
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    tid, version_num, parent_comment_id, visibility, user_id_of(user),
                    user.get("name", "User"), user.get("email", ""), body, tc_start, tc_end,
                    json.dumps(drawing) if drawing else "", voice_file_id, json.dumps(mentions), ts,
                ),
            ).lastrowid
            db.execute("UPDATE studio_tasks SET updated=? WHERE id=?", (ts, tid))
            on_comment_created(db, tid, visibility=visibility, actor_label=user.get("name", "User"))
            row = db.execute("SELECT * FROM studio_comments WHERE id=?", (cid,)).fetchone()
        return {"comment": self._format_comment(row)}

    def toggle_resolve_comment(self, cid, data, user):
        with self.desk.db(True) as db:
            row = db.execute("SELECT * FROM studio_comments WHERE id=?", (cid,)).fetchone()
            if not row:
                raise StudioError(404, "Comment not found.")
            if not can_access_task(db, user, row["task_id"]):
                raise StudioError(403, "Forbidden.")
            resolved = bool(data.get("resolved", row["resolved_at"] is None))
            db.execute(
                "UPDATE studio_comments SET resolved_at=?, resolved_by=? WHERE id=?",
                (_now() if resolved else None, user_id_of(user) if resolved else None, cid),
            )
            refreshed = db.execute("SELECT * FROM studio_comments WHERE id=?", (cid,)).fetchone()
        return {"comment": self._format_comment(refreshed)}

    def mark_task_read(self, tid, user):
        with self.desk.db(True) as db:
            if not can_access_task(db, user, tid):
                raise StudioError(403, "Forbidden.")
            db.execute(
                "INSERT INTO studio_comment_reads(task_id, user_id, last_read_at) VALUES (?,?,?) "
                "ON CONFLICT(task_id, user_id) DO UPDATE SET last_read_at=excluded.last_read_at",
                (tid, user_id_of(user), _now()),
            )
        return {"ok": True}

    # ------------------------------------------------------------------
    # Media Upload & Files View
    # ------------------------------------------------------------------
    def _media_url_for(self, file_row):
        if not file_row:
            return ""
        if file_row.get("storage_backend") == "external" and file_row.get("external_url"):
            return file_row["external_url"]
        if file_row.get("storage_backend") == "s3" and self.media.s3_ready:
            return self.media.presign_download(file_row["storage_key"], file_row.get("original_name", "")) or ""
        fid = file_row.get("file_id") or file_row.get("id")
        return f"/api/studio/media/{fid}" if fid else ""

    def media_upload_init(self, data, user):
        original_name = _str(data, "original_name", 240, required=True)
        mime_type = guess_mime(original_name, _str(data, "mime_type", 120))
        file_kind = classify_file_kind(mime_type, original_name)
        size_bytes = _int(data, "size_bytes", 0, 10 * 1024 ** 3, default=0)
        duration_sec = float(data.get("duration_sec") or 0)
        width = _int(data, "width", 0, 16000, default=0)
        height = _int(data, "height", 0, 16000, default=0)
        aspect_ratio = _str(data, "aspect_ratio", 20)
        if not aspect_ratio and width and height:
            aspect_ratio = "9:16" if height > width else ("1:1" if width == height else "16:9")
        asset_scope = _str({"asset_scope": "task", **data}, "asset_scope", 30)
        if asset_scope not in ("task", "brand_asset", "workspace_asset", "voice", "hq"):
            asset_scope = "task"
        brand_id = _int(data, "brand_id", 1)
        project_id = _int(data, "project_id", 1)
        external_url = _str(data, "external_url", 1000)

        backend = "external" if external_url else self.media.backend
        key = "" if backend == "external" else self.media.new_key(original_name, prefix=asset_scope)
        ts = _now()
        with self.desk.db(True) as db:
            if project_id and not brand_id:
                p = db.execute("SELECT brand_id FROM studio_projects WHERE id=?", (project_id,)).fetchone()
                if p:
                    brand_id = p["brand_id"]
            fid = db.execute(
                """INSERT INTO studio_files(
                       brand_id, project_id, asset_scope, storage_backend, storage_key, original_name,
                       mime_type, file_kind, size_bytes, duration_sec, width, height, aspect_ratio,
                       external_url, uploaded_by, created
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    brand_id, project_id, asset_scope, backend, key, original_name,
                    mime_type, file_kind, size_bytes, duration_sec, width, height, aspect_ratio,
                    external_url, user_id_of(user), ts,
                ),
            ).lastrowid

        upload_url = ""
        upload_method = "POST"
        if backend == "s3":
            upload_url = self.media.presign_upload(key, mime_type) or ""
            upload_method = "PUT"
        elif backend == "local":
            upload_url = f"/api/studio/media/upload/{fid}"
            upload_method = "POST"

        return {
            "file_id": fid,
            "backend": backend,
            "upload_url": upload_url,
            "upload_method": upload_method,
            "mime_type": mime_type,
            "file_kind": file_kind,
            "stream_url": external_url or f"/api/studio/media/{fid}",
        }

    def media_upload_complete(self, data, user):
        fid = _int(data, "file_id", 1)
        if not fid:
            raise StudioError(400, "file_id is required.")
        size_bytes = _int(data, "size_bytes", 0, 10 * 1024 ** 3)
        duration_sec = data.get("duration_sec")
        width = _int(data, "width", 0, 16000)
        height = _int(data, "height", 0, 16000)
        with self.desk.db(True) as db:
            row = db.execute("SELECT * FROM studio_files WHERE id=?", (fid,)).fetchone()
            if not row:
                raise StudioError(404, "File not found.")
            new_size = size_bytes if size_bytes is not None else row["size_bytes"]
            new_dur = float(duration_sec) if duration_sec is not None else row["duration_sec"]
            new_w = width if width is not None else row["width"]
            new_h = height if height is not None else row["height"]
            ratio = row["aspect_ratio"]
            if not ratio and new_w and new_h:
                ratio = "9:16" if new_h > new_w else ("1:1" if new_w == new_h else "16:9")
            db.execute(
                "UPDATE studio_files SET size_bytes=?, duration_sec=?, width=?, height=?, aspect_ratio=? WHERE id=?",
                (new_size, new_dur, new_w, new_h, ratio, fid),
            )
            refreshed = dict(db.execute("SELECT * FROM studio_files WHERE id=?", (fid,)).fetchone())
        refreshed["stream_url"] = self._media_url_for(refreshed)
        return {"file": refreshed}

    def files_view(self, query, user):
        brand_id = _q1(query, "brand_id")
        project_id = _q1(query, "project_id")
        scope = _q1(query, "scope")
        with self.desk.db() as db:
            allowed_b = accessible_brand_ids(db, user)
            allowed_p = accessible_project_ids(db, user)

            # Brand folder summary cards (Timeliner Files view)
            brand_cards = []
            for b in db.execute("SELECT * FROM studio_brands WHERE active=1 ORDER BY sort_order, name COLLATE NOCASE").fetchall():
                if allowed_b is not None and b["id"] not in allowed_b:
                    continue
                stats = db.execute(
                    """SELECT COUNT(*) AS items, COALESCE(SUM(size_bytes),0) AS bytes, MAX(created) AS last_at
                       FROM studio_files WHERE brand_id=?""",
                    (b["id"],),
                ).fetchone()
                tstats = db.execute(
                    """SELECT COUNT(*) AS total,
                              SUM(CASE WHEN t.status='to_be_edited' THEN 1 ELSE 0 END) AS to_be_edited
                       FROM studio_tasks t JOIN studio_projects p ON p.id=t.project_id
                       WHERE p.brand_id=? AND t.deleted_at IS NULL""",
                    (b["id"],),
                ).fetchone()
                thumbs = [
                    r["id"]
                    for r in db.execute(
                        "SELECT id FROM studio_files WHERE brand_id=? AND file_kind='image' ORDER BY created DESC LIMIT 4",
                        (b["id"],),
                    ).fetchall()
                ]
                members_c = int(db.execute("SELECT COUNT(*) FROM studio_brand_acl WHERE brand_id=?", (b["id"],)).fetchone()[0]) + 1
                brand_cards.append({
                    "id": b["id"],
                    "name": b["name"],
                    "kind": b["kind"],
                    "avatar_color": b["avatar_color"],
                    "items": int(stats["items"] or 0),
                    "size_bytes": int(stats["bytes"] or 0),
                    "last_at": int(stats["last_at"] or b["updated"]),
                    "tasks_total": int(tstats["total"] or 0),
                    "to_be_edited": int(tstats["to_be_edited"] or 0),
                    "member_count": members_c,
                    "thumb_file_ids": thumbs,
                })

            where = ["1=1"]
            params = []
            if brand_id.isdigit():
                if allowed_b is not None and int(brand_id) not in allowed_b:
                    raise StudioError(403, "Forbidden.")
                where.append("f.brand_id=?")
                params.append(int(brand_id))
            if project_id.isdigit():
                if allowed_p is not None and int(project_id) not in allowed_p:
                    raise StudioError(403, "Forbidden.")
                where.append("f.project_id=?")
                params.append(int(project_id))
            if scope in ("brand_asset", "workspace_asset", "task"):
                where.append("f.asset_scope=?")
                params.append(scope)
            elif allowed_b is not None:
                if allowed_b:
                    marks = ",".join("?" for _ in allowed_b)
                    where.append(f"(f.brand_id IN ({marks}) OR f.asset_scope='workspace_asset')")
                    params.extend(allowed_b)
                else:
                    where.append("f.asset_scope='workspace_asset'")

            files = []
            for r in db.execute(
                f"""SELECT f.*, b.name AS brand_name, p.name AS project_name
                    FROM studio_files f
                    LEFT JOIN studio_brands b ON b.id=f.brand_id
                    LEFT JOIN studio_projects p ON p.id=f.project_id
                    WHERE {' AND '.join(where)}
                    ORDER BY f.created DESC LIMIT 200""",
                tuple(params),
            ).fetchall():
                item = dict(r)
                item["stream_url"] = self._media_url_for(item)
                files.append(item)

            ws_assets_count = int(db.execute("SELECT COUNT(*) FROM studio_files WHERE asset_scope='workspace_asset'").fetchone()[0])
        return {"brand_cards": brand_cards, "files": files, "workspace_assets_count": ws_assets_count}

    # ------------------------------------------------------------------
    # Share Links & Zero-Login Client Review Portal
    # ------------------------------------------------------------------
    def create_share_link(self, data, user):
        scope = _str({"scope": "task", **data}, "scope", 20)
        if scope not in ("task", "project", "brand"):
            raise StudioError(400, "Share scope must be task, project, or brand.")
        scope_id = _int(data, "scope_id", 1)
        if not scope_id:
            raise StudioError(400, "scope_id is required.")
        token = secrets.token_urlsafe(24)
        label = _str(data, "label", 140)
        allow_comments = 1 if data.get("allow_comments", True) else 0
        allow_approval = 1 if data.get("allow_approval", True) else 0
        lock_dl = 1 if data.get("lock_download_until_approved", True) else 0
        show_prev = 1 if data.get("show_previous_versions", False) else 0
        expires_days = _int(data, "expires_days", 1, 365)
        ts = _now()
        expires_at = ts + expires_days * 86400 if expires_days else None
        with self.desk.db(True) as db:
            db.execute(
                """INSERT INTO studio_share_links(
                       token, scope, scope_id, label, allow_comments, allow_approval,
                       lock_download_until_approved, show_previous_versions, expires_at, revoked, created_by, created
                   ) VALUES (?,?,?,?,?,?,?,?,?,0,?,?)""",
                (token, scope, scope_id, label, allow_comments, allow_approval, lock_dl, show_prev, expires_at, user_id_of(user), ts),
            )
            link = dict(db.execute("SELECT * FROM studio_share_links WHERE token=?", (token,)).fetchone())
        link["url"] = f"{self.desk.s.base_url}/review/{token}"
        return {"share_link": link}

    def list_share_links(self, query, user):
        scope = _q1(query, "scope")
        scope_id = _q1(query, "scope_id")
        with self.desk.db() as db:
            where = ["revoked=0"]
            params = []
            if scope in ("task", "project", "brand"):
                where.append("scope=?")
                params.append(scope)
            if scope_id.isdigit():
                where.append("scope_id=?")
                params.append(int(scope_id))
            rows = [dict(r) for r in db.execute(f"SELECT * FROM studio_share_links WHERE {' AND '.join(where)} ORDER BY created DESC LIMIT 50", tuple(params)).fetchall()]
        for r in rows:
            r["url"] = f"{self.desk.s.base_url}/review/{r['token']}"
        return {"share_links": rows}

    def revoke_share_link(self, token):
        with self.desk.db(True) as db:
            db.execute("UPDATE studio_share_links SET revoked=1 WHERE token=?", (token,))
        return {"ok": True}

    def _load_active_share(self, db, token):
        row = db.execute("SELECT * FROM studio_share_links WHERE token=? AND revoked=0", (token,)).fetchone()
        if not row:
            raise StudioError(404, "This review link is invalid or has been revoked.")
        if row["expires_at"] and row["expires_at"] < _now():
            raise StudioError(410, "This review link has expired.")
        return dict(row)

    def _share_task_ids(self, db, link):
        if link["scope"] == "task":
            r = db.execute("SELECT id FROM studio_tasks WHERE id=? AND deleted_at IS NULL", (link["scope_id"],)).fetchone()
            return [r["id"]] if r else []
        if link["scope"] == "project":
            return [
                r["id"]
                for r in db.execute(
                    "SELECT id FROM studio_tasks WHERE project_id=? AND deleted_at IS NULL AND parent_task_id IS NULL ORDER BY sort_order, id",
                    (link["scope_id"],),
                ).fetchall()
            ]
        return [
            r["id"]
            for r in db.execute(
                """SELECT t.id FROM studio_tasks t JOIN studio_projects p ON p.id=t.project_id
                   WHERE p.brand_id=? AND t.deleted_at IS NULL AND t.parent_task_id IS NULL
                   ORDER BY p.sort_order, t.sort_order, t.id""",
                (link["scope_id"],),
            ).fetchall()
        ]

    def public_review_payload(self, token):
        """Strict zero-login client view: NEVER returns internal comments, editor pay, pricing, or internal team notes."""
        with self.desk.db() as db:
            link = self._load_active_share(db, token)
            task_ids = self._share_task_ids(db, link)
            if not task_ids:
                raise StudioError(404, "No deliverables are available on this review link.")
            marks = ",".join("?" for _ in task_ids)
            tasks_raw = db.execute(
                f"""SELECT t.id, t.title, t.status, t.task_kind, t.brief_md, t.script_md,
                           t.active_version_num, t.revision_count, t.revision_limit, t.approved_at, t.approved_by,
                           t.deadline_at, t.posting_at, p.name AS project_name,
                           b.name AS brand_name, b.avatar_color AS brand_color
                    FROM studio_tasks t
                    JOIN studio_projects p ON p.id=t.project_id
                    JOIN studio_brands b ON b.id=p.brand_id
                    WHERE t.id IN ({marks})""",
                tuple(task_ids),
            ).fetchall()

            now_ts = _now()
            tasks_out = []
            for r in tasks_raw:
                t = dict(r)
                vers_raw = db.execute(
                    """SELECT v.id, v.version_num, v.notes, v.created, v.file_id,
                              f.original_name, f.mime_type, f.file_kind, f.size_bytes, f.duration_sec, f.aspect_ratio
                       FROM studio_task_versions v
                       LEFT JOIN studio_files f ON f.id=v.file_id
                       WHERE v.task_id=?
                       ORDER BY v.version_num DESC""",
                    (t["id"],),
                ).fetchall()
                if not link["show_previous_versions"] and vers_raw:
                    vers_raw = [vers_raw[0]]
                versions = []
                for v in vers_raw:
                    vd = dict(v)
                    vd["stream_url"] = f"/api/public/review/{token}/media/{vd['file_id']}" if vd.get("file_id") else ""
                    vd["download_url"] = f"/api/public/review/{token}/download/{vd['file_id']}" if vd.get("file_id") else ""
                    versions.append(vd)

                # STRICT BOUNDARY: visibility='client' ONLY!
                comments = [
                    self._format_comment(c)
                    for c in db.execute(
                        """SELECT id, task_id, version_num, parent_comment_id, visibility, author_name,
                                  body, timecode_start_ms, timecode_end_ms, drawing_json, voice_file_id,
                                  mentions_json, resolved_at, created
                           FROM studio_comments
                           WHERE task_id=? AND visibility='client'
                           ORDER BY created ASC, id ASC""",
                        (t["id"],),
                    ).fetchall()
                ]

                last_hist = db.execute(
                    "SELECT from_status, to_status, undo_expires_at FROM studio_status_history WHERE task_id=? ORDER BY id DESC LIMIT 1",
                    (t["id"],),
                ).fetchone()
                can_undo = bool(last_hist and last_hist["undo_expires_at"] and last_hist["undo_expires_at"] > now_ts)
                can_download = (not link["lock_download_until_approved"]) or (t["status"] in ("approved", "planned", "posted"))

                t["versions"] = versions
                t["comments"] = comments
                t["can_download"] = can_download
                t["can_undo"] = can_undo
                t["undo_expires_at"] = last_hist["undo_expires_at"] if can_undo else None
                t["undo_target_status"] = last_hist["from_status"] if can_undo else None
                tasks_out.append(t)

        return {
            "agency": self.desk.s.business,
            "share": {
                "token": token,
                "label": link["label"],
                "scope": link["scope"],
                "allow_comments": bool(link["allow_comments"]),
                "allow_approval": bool(link["allow_approval"]),
                "lock_download_until_approved": bool(link["lock_download_until_approved"]),
            },
            "tasks": tasks_out,
        }

    def public_review_comment(self, token, data):
        with self.desk.db(True) as db:
            link = self._load_active_share(db, token)
            if not link["allow_comments"]:
                raise StudioError(403, "Comments are disabled on this review link.")
            task_ids = self._share_task_ids(db, link)
            tid = _int(data, "task_id", 1) or (task_ids[0] if task_ids else None)
            if tid not in task_ids:
                raise StudioError(404, "Task not found on this review link.")
            author_name = _str(data, "author_name", 100, required=True)
            author_email = _str(data, "author_email", 200)
            body = _str(data, "body", 4000)
            drawing = data.get("drawing")
            if not body and not drawing:
                raise StudioError(400, "Enter feedback or draw an annotation.")
            version_num = _int(data, "version_num", 1, 999, default=1)
            tc_start = _int(data, "timecode_start_ms", 0, 86400000)
            tc_end = _int(data, "timecode_end_ms", 0, 86400000)
            ts = _now()
            cid = db.execute(
                """INSERT INTO studio_comments(
                       task_id, version_num, visibility, author_name, author_email, share_token,
                       body, timecode_start_ms, timecode_end_ms, drawing_json, mentions_json, created
                   ) VALUES (?,?,'client',?,?,?,?,?,?,?,'[]',?)""",
                (tid, version_num, author_name, author_email, token, body, tc_start, tc_end, json.dumps(drawing) if drawing else "", ts),
            ).lastrowid
            on_comment_created(db, tid, visibility="client", actor_label=author_name)
            row = db.execute("SELECT * FROM studio_comments WHERE id=?", (cid,)).fetchone()
        return {"comment": self._format_comment(row)}

    def public_review_decision(self, token, data):
        decision = _str(data, "decision", 30, required=True).lower()
        reviewer = _str({"author_name": "Client", **data}, "author_name", 100)
        note = _str(data, "note", 1000)
        with self.desk.db(True) as db:
            link = self._load_active_share(db, token)
            if not link["allow_approval"]:
                raise StudioError(403, "Approval actions are disabled on this link.")
            task_ids = self._share_task_ids(db, link)
            tid = _int(data, "task_id", 1) or (task_ids[0] if task_ids else None)
            if tid not in task_ids:
                raise StudioError(404, "Task not found on this review link.")

            if decision == "undo":
                last = db.execute(
                    "SELECT * FROM studio_status_history WHERE task_id=? ORDER BY id DESC LIMIT 1",
                    (tid,),
                ).fetchone()
                if not last or not last["undo_expires_at"] or last["undo_expires_at"] < _now():
                    raise StudioError(403, "The undo window has closed. Please contact the team to change status.")
                target = last["from_status"] or "awaiting_client_review"
                res = transition_task_status(db, tid, target, actor_label=f"{reviewer} (Undo)", reason="Client undid decision within grace window")
                return {"ok": True, "transition": res}

            if decision == "approve":
                res = transition_task_status(
                    db, tid, "approved", actor_label=reviewer, reason=note or "Approved via client review portal", is_client_action=True
                )
                return {"ok": True, "transition": res}
            if decision == "request_revisions":
                if note:
                    db.execute(
                        """INSERT INTO studio_comments(task_id, version_num, visibility, author_name, share_token, body, created)
                           VALUES (?, (SELECT active_version_num FROM studio_tasks WHERE id=?), 'client', ?, ?, ?, ?)""",
                        (tid, tid, reviewer, token, note, _now()),
                    )
                res = transition_task_status(
                    db, tid, "revisions_requested", actor_label=reviewer, reason=note or "Revisions requested via client portal", is_client_action=True
                )
                return {"ok": True, "transition": res}
            raise StudioError(400, "Decision must be approve, request_revisions, or undo.")

    # ------------------------------------------------------------------
    # Workload, Calendar, Analytics, Saved Views
    # ------------------------------------------------------------------
    def workload_view(self, query, user):
        start_str = _q1(query, "start")
        today = datetime.now().date()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", start_str):
            start_date = datetime.strptime(start_str, "%Y-%m-%d").date()
        else:
            start_date = today - timedelta(days=today.weekday())
        days = [(start_date + timedelta(days=i)).isoformat() for i in range(14)]
        with self.desk.db() as db:
            allowed_p = accessible_project_ids(db, user)
            members = [
                {
                    "id": r["id"],
                    "name": r["name"] or r["username"],
                    "role": r["role"],
                    "sub_role": r["sub_role"] or "",
                    "weekly_capacity_hours": float(r["weekly_capacity_hours"] or 40.0),
                }
                for r in db.execute(
                    "SELECT id, username, name, role, sub_role, weekly_capacity_hours FROM users WHERE active=1 AND role IN ('admin','supervisor','editor') ORDER BY role='supervisor' DESC, name COLLATE NOCASE"
                ).fetchall()
            ]
            # Brand pills per member
            for m in members:
                bnames = [
                    br["name"]
                    for br in db.execute(
                        "SELECT b.name FROM studio_brand_acl ba JOIN studio_brands b ON b.id=ba.brand_id WHERE ba.user_id=? ORDER BY b.name",
                        (m["id"],),
                    ).fetchall()
                ]
                m["brands"] = bnames

            blocks = [
                dict(b)
                for b in db.execute(
                    """SELECT wb.*, t.title AS task_title, t.status AS task_status, b.name AS brand_name, b.avatar_color AS brand_color
                       FROM studio_workload_blocks wb
                       LEFT JOIN studio_tasks t ON t.id=wb.task_id
                       LEFT JOIN studio_projects p ON p.id=t.project_id
                       LEFT JOIN studio_brands b ON b.id=p.brand_id
                       WHERE wb.work_date >= ? AND wb.work_date <= ?
                       ORDER BY wb.work_date, wb.id""",
                    (days[0], days[-1]),
                ).fetchall()
            ]

            where = "t.deleted_at IS NULL AND t.parent_task_id IS NULL AND t.status IN ('to_be_edited','revisions_requested','needs_review')"
            params = []
            if allowed_p is not None:
                if not allowed_p:
                    where += " AND 1=0"
                else:
                    where += f" AND t.project_id IN ({','.join('?' for _ in allowed_p)})"
                    params.extend(allowed_p)
            backlog = [
                dict(r)
                for r in db.execute(
                    f"""SELECT t.id, t.title, t.status, t.deadline_at, t.time_estimate_min, t.priority,
                               b.name AS brand_name, b.avatar_color AS brand_color, p.name AS project_name
                        FROM studio_tasks t
                        JOIN studio_projects p ON p.id=t.project_id
                        JOIN studio_brands b ON b.id=p.brand_id
                        WHERE {where}
                          AND NOT EXISTS (SELECT 1 FROM studio_workload_blocks wb WHERE wb.task_id=t.id AND wb.work_date >= ?)
                        ORDER BY COALESCE(t.deadline_at, 9999999999) ASC LIMIT 100""",
                    (*params, days[0]),
                ).fetchall()
            ]
        return {"days": days, "members": members, "blocks": blocks, "backlog": backlog}

    def create_workload_block(self, data):
        uid = _int(data, "user_id", 0)
        if uid is None:
            raise StudioError(400, "user_id is required.")
        task_id = _int(data, "task_id", 1)
        work_date = _str(data, "work_date", 20, required=True)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", work_date):
            raise StudioError(400, "work_date must be YYYY-MM-DD.")
        try:
            hours = max(0.25, min(24.0, float(data.get("hours", 2.0))))
        except (TypeError, ValueError) as exc:
            raise StudioError(400, "hours must be numeric.") from exc
        notes = _str(data, "notes", 240)
        with self.desk.db(True) as db:
            bid = db.execute(
                "INSERT INTO studio_workload_blocks(user_id, task_id, work_date, hours, notes, created) VALUES (?,?,?,?,?,?)",
                (uid, task_id, work_date, hours, notes, _now()),
            ).lastrowid
            if task_id:
                db.execute(
                    "INSERT OR IGNORE INTO studio_task_assignees(task_id, user_id, role_tag, assigned_at) VALUES (?,?,'Editor',?)",
                    (task_id, uid, _now()),
                )
            block = dict(db.execute("SELECT * FROM studio_workload_blocks WHERE id=?", (bid,)).fetchone())
        return {"block": block}

    def delete_workload_block(self, bid):
        with self.desk.db(True) as db:
            db.execute("DELETE FROM studio_workload_blocks WHERE id=?", (bid,))
        return {"ok": True}

    def calendar_view(self, query, user):
        mode = _q1(query, "mode", "deadline")
        brand_id = _q1(query, "brand_id")
        project_id = _q1(query, "project_id")
        col = "t.posting_at" if mode == "posting" else "t.deadline_at"
        with self.desk.db() as db:
            allowed_p = accessible_project_ids(db, user)
            where = [f"t.deleted_at IS NULL AND t.parent_task_id IS NULL AND {col} IS NOT NULL"]
            params = []
            if allowed_p is not None:
                if not allowed_p:
                    return {"events": []}
                where.append(f"t.project_id IN ({','.join('?' for _ in allowed_p)})")
                params.extend(allowed_p)
            if brand_id.isdigit():
                where.append("p.brand_id=?")
                params.append(int(brand_id))
            if project_id.isdigit():
                where.append("t.project_id=?")
                params.append(int(project_id))
            rows = [
                dict(r)
                for r in db.execute(
                    f"""SELECT t.id, t.title, t.status, t.priority, t.deadline_at, t.posting_at, t.posted_platform,
                               b.name AS brand_name, b.avatar_color AS brand_color, p.name AS project_name
                        FROM studio_tasks t
                        JOIN studio_projects p ON p.id=t.project_id
                        JOIN studio_brands b ON b.id=p.brand_id
                        WHERE {' AND '.join(where)}
                        ORDER BY {col} ASC LIMIT 300""",
                    tuple(params),
                ).fetchall()
            ]
        return {"events": rows, "mode": mode}

    def analytics_view(self, query, user):
        with self.desk.db() as db:
            allowed_p = accessible_project_ids(db, user)
            where = "t.deleted_at IS NULL AND t.parent_task_id IS NULL"
            params = []
            if allowed_p is not None:
                if not allowed_p:
                    return {"summary": {}, "by_status": [], "editors": [], "brands": []}
                where += f" AND t.project_id IN ({','.join('?' for _ in allowed_p)})"
                params.extend(allowed_p)
            now_ts = _now()
            summary = dict(
                db.execute(
                    f"""SELECT COUNT(*) AS total_tasks,
                               SUM(CASE WHEN t.status IN ('approved','planned','posted') THEN 1 ELSE 0 END) AS approved_plus,
                               SUM(CASE WHEN t.status='posted' THEN 1 ELSE 0 END) AS posted,
                               SUM(CASE WHEN t.deadline_at IS NOT NULL AND t.deadline_at < ? AND t.status NOT IN ('approved','planned','posted','archive') THEN 1 ELSE 0 END) AS overdue,
                               COALESCE(AVG(t.revision_count), 0) AS avg_revisions,
                               COALESCE(SUM(CASE WHEN t.status IN ('approved','planned','posted') THEN t.price_cents ELSE 0 END), 0) AS approved_revenue_cents,
                               COALESCE(SUM(t.editor_pay_cents), 0) AS editor_pay_cents
                        FROM studio_tasks t WHERE {where}""",
                    (now_ts, *params),
                ).fetchone()
            )
            if not can_see_pricing(user):
                summary["approved_revenue_cents"] = None
                summary["editor_pay_cents"] = None
            by_status = [
                {"status": r["status"], "count": int(r["c"])}
                for r in db.execute(f"SELECT t.status, COUNT(*) AS c FROM studio_tasks t WHERE {where} GROUP BY t.status", tuple(params)).fetchall()
            ]
            editors = [
                dict(r)
                for r in db.execute(
                    f"""SELECT u.id, COALESCE(u.name, u.username) AS name, u.role, u.sub_role,
                               COUNT(DISTINCT ta.task_id) AS assigned,
                               SUM(CASE WHEN t.status IN ('approved','planned','posted') THEN 1 ELSE 0 END) AS completed,
                               SUM(CASE WHEN t.status='revisions_requested' THEN 1 ELSE 0 END) AS in_revisions,
                               COALESCE(AVG(t.revision_count), 0) AS avg_revisions
                        FROM users u
                        LEFT JOIN studio_task_assignees ta ON ta.user_id=u.id
                        LEFT JOIN studio_tasks t ON t.id=ta.task_id AND {where}
                        WHERE u.active=1 AND u.role IN ('editor','supervisor')
                        GROUP BY u.id ORDER BY assigned DESC""",
                    tuple(params),
                ).fetchall()
            ]
            brands = [
                dict(r)
                for r in db.execute(
                    f"""SELECT b.id, b.name, b.avatar_color, COUNT(t.id) AS tasks,
                               SUM(CASE WHEN t.status IN ('approved','planned','posted') THEN 1 ELSE 0 END) AS approved,
                               SUM(CASE WHEN t.status='revisions_requested' THEN 1 ELSE 0 END) AS revisions
                        FROM studio_brands b
                        LEFT JOIN studio_projects p ON p.brand_id=b.id
                        LEFT JOIN studio_tasks t ON t.project_id=p.id AND {where}
                        WHERE b.active=1
                        GROUP BY b.id ORDER BY tasks DESC LIMIT 20""",
                    tuple(params),
                ).fetchall()
            ]
        return {"summary": summary, "by_status": by_status, "editors": editors, "brands": brands}

    def _format_saved_view(self, r):
        d = dict(r)
        d["is_shared"] = bool(d["is_shared"])
        try:
            d["filters"] = json.loads(d.pop("filters_json") or "{}")
        except Exception:
            d["filters"] = {}
        try:
            d["display"] = json.loads(d.pop("display_json") or "{}")
        except Exception:
            d["display"] = {}
        return d

    def list_saved_views(self, user):
        uid = user_id_of(user)
        with self.desk.db() as db:
            rows = db.execute("SELECT * FROM studio_saved_views WHERE user_id=? OR is_shared=1 ORDER BY id DESC", (uid,)).fetchall()
        return {"views": [self._format_saved_view(r) for r in rows]}

    def save_view(self, data, user):
        name = _str(data, "name", 80, required=True)
        mode = _str({"view_mode": "list", **data}, "view_mode", 30)
        filters = data.get("filters") if isinstance(data.get("filters"), dict) else {}
        display = data.get("display") if isinstance(data.get("display"), dict) else {}
        shared = 1 if (data.get("is_shared") and can_manage_workspace(user)) else 0
        ts = _now()
        with self.desk.db(True) as db:
            vid = db.execute(
                """INSERT INTO studio_saved_views(user_id, name, view_mode, filters_json, display_json, is_shared, created, updated)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (user_id_of(user), name, mode, json.dumps(filters), json.dumps(display), shared, ts, ts),
            ).lastrowid
            row = db.execute("SELECT * FROM studio_saved_views WHERE id=?", (vid,)).fetchone()
        return {"view": self._format_saved_view(row)}

    def delete_saved_view(self, vid, user):
        with self.desk.db(True) as db:
            row = db.execute("SELECT user_id FROM studio_saved_views WHERE id=?", (vid,)).fetchone()
            if row and (row["user_id"] == user_id_of(user) or can_manage_workspace(user)):
                db.execute("DELETE FROM studio_saved_views WHERE id=?", (vid,))
        return {"ok": True}

    # ------------------------------------------------------------------
    # Team, Invites, Onboarding, ACLs
    # ------------------------------------------------------------------
    def team_overview(self, user):
        with self.desk.db() as db:
            members = [
                dict(r)
                for r in db.execute(
                    """SELECT id, username, email, name, role, sub_role, whatsapp_phone, weekly_capacity_hours, timezone, active, created
                       FROM users ORDER BY role='admin' DESC, role='supervisor' DESC, name COLLATE NOCASE"""
                ).fetchall()
            ]
            for m in members:
                m["active"] = bool(m["active"])
                m["brand_ids"] = [r["brand_id"] for r in db.execute("SELECT brand_id FROM studio_brand_acl WHERE user_id=?", (m["id"],)).fetchall()]
                m["project_ids"] = [r["project_id"] for r in db.execute("SELECT project_id FROM studio_project_acl WHERE user_id=?", (m["id"],)).fetchall()]
            invites = []
            if can_manage_workspace(user):
                for inv in db.execute("SELECT * FROM studio_invites ORDER BY created DESC LIMIT 40").fetchall():
                    d = dict(inv)
                    d["brand_ids"] = json.loads(d.pop("brand_ids_json") or "[]")
                    d["project_ids"] = json.loads(d.pop("project_ids_json") or "[]")
                    d["reusable"] = bool(d["reusable"])
                    d["invite_url"] = f"{self.desk.s.base_url}/invite/{d['token']}"
                    invites.append(d)
            guests = [
                dict(g)
                for g in db.execute(
                    """SELECT author_name AS name, author_email AS email, COUNT(*) AS comments, MAX(created) AS last_active
                       FROM studio_comments WHERE visibility='client' AND author_user_id IS NULL
                       GROUP BY lower(COALESCE(NULLIF(author_email,''), author_name))
                       ORDER BY last_active DESC LIMIT 50"""
                ).fetchall()
            ]
        return {"members": members, "invites": invites, "guests": guests}

    def create_invite(self, data, user):
        role = _str({"role": "editor", **data}, "role", 20).lower()
        if role not in ("admin", "supervisor", "editor", "rep"):
            raise StudioError(400, "Invalid role.")
        if role == "admin" and not is_admin(user):
            raise StudioError(403, "Only admins can invite new admins.")
        email = _str(data, "email", 254).lower()
        name = _str(data, "name", 100)
        sub_role = _str(data, "sub_role", 60)
        brand_ids = [int(x) for x in (data.get("brand_ids") or []) if str(x).isdigit()]
        project_ids = [int(x) for x in (data.get("project_ids") or []) if str(x).isdigit()]
        reusable = 1 if data.get("reusable") else 0
        token = secrets.token_urlsafe(24)
        ts = _now()
        expires_at = ts + 14 * 86400
        with self.desk.db(True) as db:
            db.execute(
                """INSERT INTO studio_invites(
                       token, email, name, role, sub_role, brand_ids_json, project_ids_json,
                       reusable, invited_by, expires_at, created
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (token, email, name, role, sub_role, json.dumps(brand_ids), json.dumps(project_ids), reusable, user_id_of(user), expires_at, ts),
            )
            inv = dict(db.execute("SELECT * FROM studio_invites WHERE token=?", (token,)).fetchone())
        inv["invite_url"] = f"{self.desk.s.base_url}/invite/{token}"
        return {"invite": inv}

    def delete_invite(self, token):
        with self.desk.db(True) as db:
            db.execute("DELETE FROM studio_invites WHERE token=?", (token,))
        return {"ok": True}

    def public_invite_info(self, token):
        with self.desk.db() as db:
            inv = db.execute("SELECT * FROM studio_invites WHERE token=?", (token,)).fetchone()
            if not inv:
                raise StudioError(404, "Invite link not found.")
            if not inv["reusable"] and inv["accepted_at"]:
                raise StudioError(410, "This invite link has already been used.")
            if inv["expires_at"] and inv["expires_at"] < _now():
                raise StudioError(410, "This invite link has expired.")
        return {
            "agency": self.desk.s.business,
            "role": inv["role"],
            "sub_role": inv["sub_role"],
            "email": inv["email"],
            "name": inv["name"],
        }

    def public_invite_accept(self, token, data):
        username = _str(data, "username", 40, required=True).lower()
        if username == "admin" or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,39}", username):
            raise StudioError(400, "Username must be 2–40 lowercase letters, numbers, dots, underscores, or hyphens.")
        name = _str(data, "name", 100, required=True)
        email = _str(data, "email", 254).lower()
        password = data.get("password") or ""
        if not isinstance(password, str) or len(password) < 8 or len(password) > 200:
            raise StudioError(400, "Password must be at least 8 characters long.")
        whatsapp = _str(data, "whatsapp_phone", 40)
        ts = _now()
        with self.desk.db(True) as db:
            inv = db.execute("SELECT * FROM studio_invites WHERE token=?", (token,)).fetchone()
            if not inv:
                raise StudioError(404, "Invite link not found.")
            if not inv["reusable"] and inv["accepted_at"]:
                raise StudioError(410, "This invite link has already been used.")
            if inv["expires_at"] and inv["expires_at"] < ts:
                raise StudioError(410, "This invite link has expired.")
            if db.execute("SELECT 1 FROM users WHERE lower(username)=?", (username,)).fetchone():
                raise StudioError(409, f"Username '{username}' is already taken.")

            uid = db.execute(
                """INSERT INTO users(username, email, name, role, sub_role, whatsapp_phone, password_hash, active, created)
                   VALUES (?,?,?,?,?,?,?,1,?)""",
                (username, email or inv["email"], name, inv["role"], inv["sub_role"], whatsapp, hash_password(password), ts),
            ).lastrowid

            acl_level = "supervisor" if inv["role"] == "supervisor" else "editor"
            for bid in json.loads(inv["brand_ids_json"] or "[]"):
                db.execute("INSERT OR IGNORE INTO studio_brand_acl(brand_id, user_id, access_level, created) VALUES (?,?,?,?)", (int(bid), uid, acl_level, ts))
            for pid in json.loads(inv["project_ids_json"] or "[]"):
                db.execute("INSERT OR IGNORE INTO studio_project_acl(project_id, user_id, access_level, created) VALUES (?,?,?,?)", (int(pid), uid, acl_level, ts))
            if inv["role"] == "supervisor":
                on_new_supervisor_created(db, uid)
            if not inv["reusable"]:
                db.execute("UPDATE studio_invites SET accepted_by=?, accepted_at=? WHERE token=?", (uid, ts, token))
        return {
            "ok": True,
            "user": {"id": uid, "username": username, "name": name, "role": inv["role"]},
            "redirect": "/studio" if inv["role"] in ("editor", "supervisor") else "/",
        }

    def set_brand_acl(self, brand_id, data):
        user_ids = [int(x) for x in (data.get("user_ids") or []) if str(x).isdigit()]
        ts = _now()
        with self.desk.db(True) as db:
            db.execute("DELETE FROM studio_brand_acl WHERE brand_id=?", (brand_id,))
            for uid in user_ids:
                u = db.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()
                lvl = "supervisor" if (u and u["role"] == "supervisor") else "editor"
                db.execute("INSERT OR IGNORE INTO studio_brand_acl(brand_id, user_id, access_level, created) VALUES (?,?,?,?)", (brand_id, uid, lvl, ts))
        return {"ok": True, "brand_id": brand_id, "user_ids": user_ids}

    def set_project_acl(self, project_id, data):
        user_ids = [int(x) for x in (data.get("user_ids") or []) if str(x).isdigit()]
        ts = _now()
        with self.desk.db(True) as db:
            db.execute("DELETE FROM studio_project_acl WHERE project_id=?", (project_id,))
            for uid in user_ids:
                u = db.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()
                lvl = "supervisor" if (u and u["role"] == "supervisor") else "editor"
                db.execute("INSERT OR IGNORE INTO studio_project_acl(project_id, user_id, access_level, created) VALUES (?,?,?,?)", (project_id, uid, lvl, ts))
        return {"ok": True, "project_id": project_id, "user_ids": user_ids}

    # ------------------------------------------------------------------
    # Automations, Templates, HQ Boards, Notifications, Client Intake
    # ------------------------------------------------------------------
    def list_automations(self):
        with self.desk.db() as db:
            rows = []
            for r in db.execute("SELECT * FROM studio_automations ORDER BY category, key").fetchall():
                d = dict(r)
                d["enabled"] = bool(d["enabled"])
                d["config"] = json.loads(d.pop("config_json") or "{}")
                rows.append(d)
            timers = [
                dict(t)
                for t in db.execute(
                    """SELECT tm.*, tk.title AS task_title FROM studio_automation_timers tm
                       LEFT JOIN studio_tasks tk ON tk.id=tm.task_id
                       ORDER BY tm.created DESC LIMIT 30"""
                ).fetchall()
            ]
        return {"automations": rows, "history": timers}

    def update_automation(self, data):
        key = _str(data, "key", 80, required=True)
        with self.desk.db(True) as db:
            row = db.execute("SELECT * FROM studio_automations WHERE key=?", (key,)).fetchone()
            if not row:
                raise StudioError(404, "Automation rule not found.")
            enabled = int(bool(data["enabled"])) if "enabled" in data else row["enabled"]
            cfg_json = json.dumps(data["config"]) if isinstance(data.get("config"), dict) else row["config_json"]
            db.execute("UPDATE studio_automations SET enabled=?, config_json=?, updated=? WHERE key=?", (enabled, cfg_json, _now(), key))
        return self.list_automations()

    def list_templates(self):
        with self.desk.db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM studio_video_templates ORDER BY id").fetchall()]
        return {"templates": rows}

    def create_template(self, data):
        name = _str(data, "name", 100, required=True)
        desc = _str(data, "description", 400)
        color = _str({"badge_color": "#8b5cf6", **data}, "badge_color", 24)
        price_c = _int(data, "default_price_cents", 0, default=0)
        pay_c = _int(data, "default_editor_pay_cents", 0, default=0)
        brief = _str(data, "default_brief_md", 8000)
        with self.desk.db(True) as db:
            tid = db.execute(
                """INSERT INTO studio_video_templates(name, description, badge_color, default_price_cents, default_editor_pay_cents, default_brief_md, created)
                   VALUES (?,?,?,?,?,?,?)""",
                (name, desc, color, price_c, pay_c, brief, _now()),
            ).lastrowid
            tpl = dict(db.execute("SELECT * FROM studio_video_templates WHERE id=?", (tid,)).fetchone())
        return {"template": tpl}

    def delete_template(self, tid):
        with self.desk.db(True) as db:
            db.execute("DELETE FROM studio_video_templates WHERE id=?", (tid,))
        return {"ok": True}

    def list_hq_boards(self, user):
        with self.desk.db() as db:
            boards = []
            for r in db.execute("SELECT * FROM studio_hq_boards ORDER BY updated DESC, id DESC").fetchall():
                if not can_access_hq_board(user, r["restricted_roles"]):
                    continue
                b = dict(r)
                b["items"] = [
                    dict(it)
                    for it in db.execute("SELECT * FROM studio_hq_items WHERE board_id=? ORDER BY sort_order, id", (b["id"],)).fetchall()
                ]
                boards.append(b)
        return {"boards": boards}

    def create_hq_board(self, data):
        name = _str(data, "name", 120, required=True)
        icon = _str({"icon": "book", **data}, "icon", 30)
        color = _str({"color": "#8b5cf6", **data}, "color", 24)
        desc = _str(data, "description", 400)
        content_md = _str(data, "content_md", 40000)
        roles = _str({"restricted_roles": "admin,supervisor,editor", **data}, "restricted_roles", 80)
        ts = _now()
        with self.desk.db(True) as db:
            bid = db.execute(
                """INSERT INTO studio_hq_boards(name, icon, color, description, content_md, restricted_roles, updated, created)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (name, icon, color, desc, content_md, roles, ts, ts),
            ).lastrowid
            board = dict(db.execute("SELECT * FROM studio_hq_boards WHERE id=?", (bid,)).fetchone())
            board["items"] = []
        return {"board": board}

    def update_hq_board(self, bid, data):
        with self.desk.db(True) as db:
            row = db.execute("SELECT * FROM studio_hq_boards WHERE id=?", (bid,)).fetchone()
            if not row:
                raise StudioError(404, "HQ board not found.")
            name = _str({"name": row["name"], **data}, "name", 120, required=True)
            desc = _str({"description": row["description"], **data}, "description", 400)
            content_md = _str({"content_md": row["content_md"], **data}, "content_md", 40000)
            roles = _str({"restricted_roles": row["restricted_roles"], **data}, "restricted_roles", 80)
            db.execute(
                "UPDATE studio_hq_boards SET name=?, description=?, content_md=?, restricted_roles=?, updated=? WHERE id=?",
                (name, desc, content_md, roles, _now(), bid),
            )
            board = dict(db.execute("SELECT * FROM studio_hq_boards WHERE id=?", (bid,)).fetchone())
        return {"board": board}

    def delete_hq_board(self, bid):
        with self.desk.db(True) as db:
            db.execute("DELETE FROM studio_hq_boards WHERE id=?", (bid,))
        return {"ok": True}

    def create_hq_item(self, board_id, data):
        title = _str(data, "title", 160, required=True)
        body_md = _str(data, "body_md", 20000)
        link_url = _str(data, "link_url", 500)
        ts = _now()
        with self.desk.db(True) as db:
            iid = db.execute(
                "INSERT INTO studio_hq_items(board_id, title, body_md, link_url, sort_order, created, updated) VALUES (?,?,?,?,0,?,?)",
                (board_id, title, body_md, link_url, ts, ts),
            ).lastrowid
            db.execute("UPDATE studio_hq_boards SET updated=? WHERE id=?", (ts, board_id))
            item = dict(db.execute("SELECT * FROM studio_hq_items WHERE id=?", (iid,)).fetchone())
        return {"item": item}

    def list_notifications(self, user):
        uid = user_id_of(user)
        with self.desk.db() as db:
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM studio_notifications WHERE user_id=? ORDER BY created DESC LIMIT 40",
                    (uid,),
                ).fetchall()
            ]
        return {"notifications": rows}

    def mark_notifications_read(self, user, data):
        uid = user_id_of(user)
        nid = _int(data, "id", 1)
        with self.desk.db(True) as db:
            if nid:
                db.execute("UPDATE studio_notifications SET read_at=? WHERE id=? AND user_id=?", (_now(), nid, uid))
            else:
                db.execute("UPDATE studio_notifications SET read_at=? WHERE user_id=? AND read_at IS NULL", (_now(), uid))
        return {"ok": True}

    # Client Intake Form (/intake/<token>)
    def public_intake_info(self, token):
        with self.desk.db() as db:
            b = db.execute(
                "SELECT id, name, avatar_color, intake_enabled FROM studio_brands WHERE intake_token=? AND active=1",
                (token,),
            ).fetchone()
            if not b or not b["intake_enabled"]:
                raise StudioError(404, "Client intake form is not active for this link.")
            projects = [
                {"id": r["id"], "name": r["name"]}
                for r in db.execute("SELECT id, name FROM studio_projects WHERE brand_id=? AND archived=0 ORDER BY sort_order, id", (b["id"],)).fetchall()
            ]
        return {"agency": self.desk.s.business, "brand": dict(b), "projects": projects}

    def public_intake_submit(self, token, data):
        requester_name = _str(data, "requester_name", 100, required=True)
        requester_email = _str(data, "requester_email", 200)
        title = _str(data, "title", 180, required=True)
        brief_md = _str(data, "brief_md", 15000)
        desired_deadline = _str(data, "desired_deadline", 30)
        refs = [str(u).strip()[:500] for u in (data.get("reference_urls") or []) if str(u).strip()][:10]
        project_id = _int(data, "project_id", 1)
        ts = _now()
        with self.desk.db(True) as db:
            b = db.execute("SELECT * FROM studio_brands WHERE intake_token=? AND active=1 AND intake_enabled=1", (token,)).fetchone()
            if not b:
                raise StudioError(404, "Client intake form is not active.")
            if not project_id:
                p = db.execute("SELECT id FROM studio_projects WHERE brand_id=? AND archived=0 ORDER BY id LIMIT 1", (b["id"],)).fetchone()
                project_id = p["id"] if p else None
            auto_approve = rule_enabled(db, "auto_approve_intake")
            created_task_id = None
            status = "pending"
            if auto_approve and project_id:
                created_task_id = db.execute(
                    """INSERT INTO studio_tasks(project_id, task_kind, title, brief_md, status, deadline_at, active_version_num, created, updated)
                       VALUES (?,'media',?,?,'to_be_edited',?,1,?,?)""",
                    (project_id, title, brief_md, _parse_date_ts(desired_deadline) if desired_deadline else None, ts, ts),
                ).lastrowid
                status = "approved"
            rid = db.execute(
                """INSERT INTO studio_intake_requests(
                       brand_id, project_id, requester_name, requester_email, title, brief_md,
                       reference_urls_json, desired_deadline, status, created_task_id, created
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (b["id"], project_id, requester_name, requester_email, title, brief_md, json.dumps(refs), desired_deadline, status, created_task_id, ts),
            ).lastrowid
        return {"ok": True, "request_id": rid, "status": status, "created_task_id": created_task_id}

    def list_intake_requests(self):
        with self.desk.db() as db:
            rows = []
            for r in db.execute(
                """SELECT ir.*, b.name AS brand_name, p.name AS project_name
                   FROM studio_intake_requests ir
                   JOIN studio_brands b ON b.id=ir.brand_id
                   LEFT JOIN studio_projects p ON p.id=ir.project_id
                   ORDER BY ir.status='pending' DESC, ir.created DESC LIMIT 100"""
            ).fetchall():
                d = dict(r)
                d["reference_urls"] = json.loads(d.pop("reference_urls_json") or "[]")
                rows.append(d)
        return {"requests": rows}

    def decide_intake_request(self, rid, data, user):
        decision = _str(data, "decision", 20, required=True).lower()
        if decision not in ("approve", "reject"):
            raise StudioError(400, "Decision must be approve or reject.")
        ts = _now()
        with self.desk.db(True) as db:
            row = db.execute("SELECT * FROM studio_intake_requests WHERE id=?", (rid,)).fetchone()
            if not row:
                raise StudioError(404, "Intake request not found.")
            if decision == "reject":
                db.execute("UPDATE studio_intake_requests SET status='rejected' WHERE id=?", (rid,))
                return {"ok": True, "status": "rejected"}
            pid = _int(data, "project_id", 1) or row["project_id"]
            if not pid:
                p = db.execute("SELECT id FROM studio_projects WHERE brand_id=? ORDER BY id LIMIT 1", (row["brand_id"],)).fetchone()
                pid = p["id"] if p else db.execute("INSERT INTO studio_projects(brand_id, name, stage, created, updated) VALUES (?,'Client Requests','pre_production',?,?)", (row["brand_id"], ts, ts)).lastrowid
            tid = db.execute(
                """INSERT INTO studio_tasks(project_id, task_kind, title, brief_md, status, deadline_at, active_version_num, created, updated)
                   VALUES (?,'media',?,?,'to_be_edited',?,1,?,?)""",
                (pid, row["title"], row["brief_md"], _parse_date_ts(row["desired_deadline"]) if row["desired_deadline"] else None, ts, ts),
            ).lastrowid
            db.execute("UPDATE studio_intake_requests SET status='approved', created_task_id=?, project_id=? WHERE id=?", (tid, pid, rid))
        return {"ok": True, "status": "approved", "task_id": tid}

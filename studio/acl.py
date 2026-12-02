"""Role-based portal isolation and per-brand / per-project access control."""
from __future__ import annotations

STUDIO_ONLY_ROLES = frozenset({"supervisor", "editor"})
STUDIO_ROLES = frozenset({"admin", "supervisor", "editor"})
CRM_ROLES = frozenset({"admin", "rep"})


def user_role(user):
    if not isinstance(user, dict):
        return ""
    return (user.get("role") or "").strip().lower()


def user_id_of(user):
    if not isinstance(user, dict):
        return 0
    try:
        return int(user.get("id") or 0)
    except (TypeError, ValueError):
        return 0


def is_studio_only_role(user):
    return user_role(user) in STUDIO_ONLY_ROLES


def can_access_crm(user):
    return user_role(user) in CRM_ROLES


def can_access_studio(user):
    return user_role(user) in STUDIO_ROLES


def can_manage_workspace(user):
    return user_role(user) in {"admin", "supervisor"}


def can_see_pricing(user):
    return user_role(user) in {"admin", "supervisor"}


def is_admin(user):
    return user_role(user) == "admin"


def is_editor(user):
    return user_role(user) == "editor"


def accessible_brand_ids(db, user):
    """Return None for unrestricted access (admin), or a set of permitted brand IDs."""
    role = user_role(user)
    if role == "admin":
        return None
    uid = user_id_of(user)
    if role == "supervisor":
        # Supervisors see all active brands unless explicitly restricted via brand_acl,
        # or if brand_acl rows exist they see those + any project_acl brands.
        rows = db.execute("SELECT brand_id FROM studio_brand_acl WHERE user_id=?", (uid,)).fetchall()
        proj_brands = db.execute(
            """SELECT DISTINCT p.brand_id FROM studio_project_acl pa
               JOIN studio_projects p ON p.id=pa.project_id WHERE pa.user_id=?""",
            (uid,),
        ).fetchall()
        if not rows and not proj_brands:
            return None
        return {r["brand_id"] for r in rows} | {r["brand_id"] for r in proj_brands}
    if role == "editor":
        brand_rows = db.execute("SELECT brand_id FROM studio_brand_acl WHERE user_id=?", (uid,)).fetchall()
        proj_rows = db.execute(
            """SELECT DISTINCT p.brand_id FROM studio_project_acl pa
               JOIN studio_projects p ON p.id=pa.project_id WHERE pa.user_id=?""",
            (uid,),
        ).fetchall()
        task_rows = db.execute(
            """SELECT DISTINCT p.brand_id FROM studio_task_assignees ta
               JOIN studio_tasks t ON t.id=ta.task_id
               JOIN studio_projects p ON p.id=t.project_id
               WHERE ta.user_id=? AND t.deleted_at IS NULL""",
            (uid,),
        ).fetchall()
        return {r["brand_id"] for r in brand_rows} | {r["brand_id"] for r in proj_rows} | {r["brand_id"] for r in task_rows}
    return set()


def accessible_project_ids(db, user):
    """Return None for unrestricted access (admin/unrestricted supervisor), or a set of permitted project IDs."""
    role = user_role(user)
    if role == "admin":
        return None
    uid = user_id_of(user)
    if role == "supervisor":
        b_ids = accessible_brand_ids(db, user)
        if b_ids is None:
            return None
        p_from_b = set()
        if b_ids:
            marks = ",".join("?" for _ in b_ids)
            p_from_b = {
                r["id"]
                for r in db.execute(f"SELECT id FROM studio_projects WHERE brand_id IN ({marks})", tuple(b_ids)).fetchall()
            }
        p_direct = {
            r["project_id"]
            for r in db.execute("SELECT project_id FROM studio_project_acl WHERE user_id=?", (uid,)).fetchall()
        }
        return p_from_b | p_direct
    if role == "editor":
        p_direct = {
            r["project_id"]
            for r in db.execute("SELECT project_id FROM studio_project_acl WHERE user_id=?", (uid,)).fetchall()
        }
        b_direct = {
            r["brand_id"]
            for r in db.execute("SELECT brand_id FROM studio_brand_acl WHERE user_id=?", (uid,)).fetchall()
        }
        p_from_b = set()
        if b_direct:
            marks = ",".join("?" for _ in b_direct)
            p_from_b = {
                r["id"]
                for r in db.execute(f"SELECT id FROM studio_projects WHERE brand_id IN ({marks})", tuple(b_direct)).fetchall()
            }
        p_from_tasks = {
            r["project_id"]
            for r in db.execute(
                """SELECT DISTINCT t.project_id FROM studio_task_assignees ta
                   JOIN studio_tasks t ON t.id=ta.task_id
                   WHERE ta.user_id=? AND t.deleted_at IS NULL""",
                (uid,),
            ).fetchall()
        }
        return p_direct | p_from_b | p_from_tasks
    return set()


def can_access_task(db, user, task_id):
    role = user_role(user)
    if role == "admin":
        return True
    row = db.execute("SELECT id, project_id FROM studio_tasks WHERE id=?", (int(task_id),)).fetchone()
    if not row:
        return False
    uid = user_id_of(user)
    if role == "supervisor":
        allowed_projects = accessible_project_ids(db, user)
        return allowed_projects is None or row["project_id"] in allowed_projects
    if role == "editor":
        # Editors can open a task if directly assigned OR granted explicit project/brand ACL.
        if db.execute(
            "SELECT 1 FROM studio_task_assignees WHERE task_id=? AND user_id=?",
            (row["id"], uid),
        ).fetchone():
            return True
        if db.execute(
            "SELECT 1 FROM studio_project_acl WHERE project_id=? AND user_id=?",
            (row["project_id"], uid),
        ).fetchone():
            return True
        proj = db.execute("SELECT brand_id FROM studio_projects WHERE id=?", (row["project_id"],)).fetchone()
        if proj and db.execute(
            "SELECT 1 FROM studio_brand_acl WHERE brand_id=? AND user_id=?",
            (proj["brand_id"], uid),
        ).fetchone():
            return True
        return False
    return False


def can_access_hq_board(user, restricted_roles_csv):
    role = user_role(user)
    if role == "admin":
        return True
    allowed = {part.strip().lower() for part in (restricted_roles_csv or "").split(",") if part.strip()}
    return role in allowed

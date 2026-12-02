"""Built-in Studio pipeline automation engine and background timer worker."""
from __future__ import annotations

import json
import time

from studio.constants import BUILTIN_AUTOMATIONS, TASK_STATUS_MAP


def now():
    return int(time.time())


def ensure_automations(db):
    """Seed built-in automation rows idempotently."""
    stamp = now()
    for rule in BUILTIN_AUTOMATIONS:
        db.execute(
            """INSERT OR IGNORE INTO studio_automations(key, name, description, category, enabled, config_json, updated)
               VALUES (?,?,?,?,?,?,?)""",
            (
                rule["key"],
                rule["name"],
                rule["description"],
                rule["category"],
                int(rule["enabled"]),
                json.dumps(rule["config"]),
                stamp,
            ),
        )


def get_rule(db, key):
    row = db.execute("SELECT * FROM studio_automations WHERE key=?", (key,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["enabled"] = bool(item["enabled"])
    try:
        item["config"] = json.loads(item.pop("config_json") or "{}")
    except Exception:
        item["config"] = {}
    return item


def rule_enabled(db, key):
    r = get_rule(db, key)
    return bool(r and r["enabled"])


def bump_rule_run(db, key, stamp=None):
    ts = stamp or now()
    db.execute(
        "UPDATE studio_automations SET run_count=run_count+1, last_run_at=? WHERE key=?",
        (ts, key),
    )


def notify_users(db, user_ids, task_id, kind, title, body="", stamp=None):
    ts = stamp or now()
    seen = set()
    for uid in user_ids:
        uid_int = int(uid or 0)
        if uid_int in seen:
            continue
        seen.add(uid_int)
        db.execute(
            """INSERT INTO studio_notifications(user_id, task_id, kind, title, body, created)
               VALUES (?,?,?,?,?,?)""",
            (uid_int, task_id, kind, title[:180], body[:500], ts),
        )


def cancel_pending_timers(db, task_id, rule_keys=None):
    ts = now()
    if rule_keys:
        marks = ",".join("?" for _ in rule_keys)
        db.execute(
            f"""UPDATE studio_automation_timers SET status='cancelled', updated=?
                WHERE task_id=? AND status='pending' AND rule_key IN ({marks})""",
            (ts, int(task_id), *rule_keys),
        )
    else:
        db.execute(
            "UPDATE studio_automation_timers SET status='cancelled', updated=? WHERE task_id=? AND status='pending'",
            (ts, int(task_id)),
        )


def schedule_timer(db, task_id, rule_key, delay_seconds, payload=None):
    ts = now()
    fires_at = ts + max(1, int(delay_seconds))
    cancel_pending_timers(db, task_id, [rule_key])
    db.execute(
        """INSERT INTO studio_automation_timers(task_id, rule_key, fires_at, payload_json, status, created, updated)
           VALUES (?,?,?,?,'pending',?,?)""",
        (int(task_id), rule_key, fires_at, json.dumps(payload or {}), ts, ts),
    )
    return fires_at


def transition_task_status(
    db,
    task_id,
    new_status,
    actor_user_id=None,
    actor_label="System",
    reason="",
    is_client_action=False,
    _rollup_depth=0,
):
    """Canonical task status transition with history, revision counts, locks, notifications, and parent rollup."""
    if new_status not in TASK_STATUS_MAP:
        raise ValueError(f"Unknown status: {new_status}")
    row = db.execute("SELECT * FROM studio_tasks WHERE id=?", (int(task_id),)).fetchone()
    if not row:
        raise ValueError("Task not found.")
    old_status = row["status"]
    ts = now()
    if old_status == new_status:
        return {"changed": False, "from_status": old_status, "to_status": new_status}

    rev_count = int(row["revision_count"] or 0)
    if new_status == "revisions_requested":
        rev_count += 1
    locked = 1 if new_status == "posted" else 0
    approved_at = ts if new_status == "approved" else row["approved_at"]
    approved_by = actor_label if new_status == "approved" else row["approved_by"]

    undo_expires = None
    if is_client_action and new_status == "revisions_requested":
        r_undo = get_rule(db, "client_undo_revision_window")
        if r_undo and r_undo["enabled"]:
            mins = int(r_undo["config"].get("window_minutes", 15) or 15)
            undo_expires = ts + max(1, mins) * 60
    elif is_client_action and new_status == "approved":
        r_undo = get_rule(db, "client_undo_approval_window")
        if r_undo and r_undo["enabled"]:
            mins = int(r_undo["config"].get("window_minutes", 15) or 15)
            undo_expires = ts + max(1, mins) * 60

    db.execute(
        """UPDATE studio_tasks
           SET status=?, revision_count=?, locked=?, approved_at=?, approved_by=?, updated=?
           WHERE id=?""",
        (new_status, rev_count, locked, approved_at, approved_by, ts, row["id"]),
    )
    db.execute(
        """INSERT INTO studio_status_history(task_id, from_status, to_status, actor_user_id, actor_label, reason, undo_expires_at, created)
           VALUES (?,?,?,?,?,?,?,?)""",
        (row["id"], old_status, new_status, actor_user_id, actor_label[:120], reason[:240], undo_expires, ts),
    )

    # Cancel stale review/upload timers once a status transition actually occurs.
    cancel_pending_timers(db, row["id"], ["auto_submit_after_upload", "send_back_on_new_comments", "approve_on_silence"])

    # Schedule approve_on_silence if entering awaiting_client_review and rule is enabled.
    if new_status == "awaiting_client_review":
        r_silence = get_rule(db, "approve_on_silence")
        if r_silence and r_silence["enabled"]:
            days = max(1, int(r_silence["config"].get("days", 5) or 5))
            schedule_timer(db, row["id"], "approve_on_silence", days * 86400, {"expected_status": "awaiting_client_review"})

    # Stage notifications
    if rule_enabled(db, "stage_notifications"):
        assignee_ids = [
            r["user_id"]
            for r in db.execute("SELECT user_id FROM studio_task_assignees WHERE task_id=?", (row["id"],)).fetchall()
        ]
        supervisors = [
            r["id"]
            for r in db.execute("SELECT id FROM users WHERE role IN ('admin','supervisor') AND active=1").fetchall()
        ]
        # Always include workspace owner id=0 for admin inbox visibility.
        supervisors.append(0)
        label = TASK_STATUS_MAP[new_status]["label"]
        if new_status in ("needs_review", "internal_approval"):
            notify_users(db, supervisors, row["id"], "review", f"Ready for review: {row['title']}", f"Moved to {label} by {actor_label}.", ts)
        elif new_status == "revisions_requested":
            notify_users(db, assignee_ids or supervisors, row["id"], "revisions", f"Revisions requested: {row['title']}", f"{actor_label} sent this cut back to Revisions (round {rev_count}).", ts)
        elif new_status == "approved":
            notify_users(db, set(assignee_ids + supervisors), row["id"], "approved", f"Approved: {row['title']}", f"Approved by {actor_label}.", ts)
        elif new_status == "awaiting_client_review":
            notify_users(db, supervisors, row["id"], "client_review", f"Ready for client: {row['title']}", f"Sent to {label}.", ts)

    # Built-in rule: cuts_decide_parent (variant child rolls up status to variant_parent)
    if row["parent_task_id"] and _rollup_depth < 2 and rule_enabled(db, "cuts_decide_parent"):
        _rollup_parent_from_variants(db, row["parent_task_id"], ts, _rollup_depth + 1)

    return {
        "changed": True,
        "from_status": old_status,
        "to_status": new_status,
        "revision_count": rev_count,
        "undo_expires_at": undo_expires,
    }


def _rollup_parent_from_variants(db, parent_task_id, stamp, depth):
    parent = db.execute("SELECT * FROM studio_tasks WHERE id=? AND deleted_at IS NULL", (parent_task_id,)).fetchone()
    if not parent:
        return
    children = db.execute(
        "SELECT status FROM studio_tasks WHERE parent_task_id=? AND deleted_at IS NULL",
        (parent_task_id,),
    ).fetchall()
    if not children:
        return
    statuses = [c["status"] for c in children]
    target = None
    if any(s == "revisions_requested" for s in statuses):
        target = "revisions_requested"
    elif all(s == "posted" for s in statuses):
        target = "posted"
    elif all(s in ("approved", "planned", "posted") for s in statuses):
        target = "approved"
    elif all(s in ("awaiting_client_review", "approved", "planned", "posted") for s in statuses):
        target = "awaiting_client_review"
    elif all(s in ("needs_review", "internal_approval", "awaiting_client_review", "approved") for s in statuses):
        target = "needs_review"
    if target and target != parent["status"]:
        bump_rule_run(db, "cuts_decide_parent", stamp)
        transition_task_status(
            db,
            parent_task_id,
            target,
            actor_user_id=None,
            actor_label="Automation (Cuts decide parent)",
            reason="Rolled up from child variant cuts",
            _rollup_depth=depth,
        )


def on_version_uploaded(db, task_id, version_num, actor_label="Editor"):
    """Hook fired when a new version is uploaded on a task."""
    task = db.execute("SELECT * FROM studio_tasks WHERE id=?", (int(task_id),)).fetchone()
    if not task or version_num < 2:
        return
    if task["status"] not in ("to_be_edited", "revisions_requested"):
        return
    rule = get_rule(db, "auto_submit_after_upload")
    if not rule or not rule["enabled"]:
        return
    next_status = "needs_review"
    if rule_enabled(db, "skip_supervisor_after_first_round") and (int(task["revision_count"] or 0) >= 1 or version_num >= 3):
        next_status = "awaiting_client_review"
    delay_min = max(1, int(rule["config"].get("delay_minutes", 5) or 5))
    schedule_timer(
        db,
        task_id,
        "auto_submit_after_upload",
        delay_min * 60,
        {"next_status": next_status, "expected_status": task["status"], "version_num": version_num, "actor_label": actor_label},
    )


def on_comment_created(db, task_id, visibility="internal", actor_label="Reviewer"):
    """Hook fired when a new comment is added to a task."""
    task = db.execute("SELECT * FROM studio_tasks WHERE id=?", (int(task_id),)).fetchone()
    if not task:
        return
    if task["status"] not in ("needs_review", "internal_approval", "awaiting_client_review"):
        return
    rule = get_rule(db, "send_back_on_new_comments")
    if not rule or not rule["enabled"]:
        return
    delay_min = max(1, int(rule["config"].get("delay_minutes", 10) or 10))
    schedule_timer(
        db,
        task_id,
        "send_back_on_new_comments",
        delay_min * 60,
        {"expected_status": task["status"], "visibility": visibility, "actor_label": actor_label},
    )


def on_new_supervisor_created(db, user_id):
    """Grant access to all active brands when a new supervisor joins (if enabled)."""
    if not rule_enabled(db, "new_supervisors_get_every_brand"):
        return 0
    ts = now()
    brands = db.execute("SELECT id FROM studio_brands WHERE active=1").fetchall()
    granted = 0
    for b in brands:
        cur = db.execute(
            "INSERT OR IGNORE INTO studio_brand_acl(brand_id, user_id, access_level, created) VALUES (?,?,'supervisor',?)",
            (b["id"], int(user_id), ts),
        )
        if cur.rowcount:
            granted += 1
    if granted:
        bump_rule_run(db, "new_supervisors_get_every_brand", ts)
    return granted


def process_due_timers(desk, current_time=None):
    """Execute any pending automation timers whose fires_at <= current_time."""
    ts = int(current_time if current_time is not None else now())
    with desk.db() as rdb:
        has_due = rdb.execute(
            "SELECT 1 FROM studio_automation_timers WHERE status='pending' AND fires_at<=? LIMIT 1",
            (ts,),
        ).fetchone()
    if not has_due:
        return 0
    fired = 0
    with desk.db(True) as db:
        due = db.execute(
            "SELECT * FROM studio_automation_timers WHERE status='pending' AND fires_at<=? ORDER BY fires_at ASC LIMIT 25",
            (ts,),
        ).fetchall()
        for row in due:
            rule = get_rule(db, row["rule_key"])
            if not rule or not rule["enabled"]:
                db.execute("UPDATE studio_automation_timers SET status='cancelled', updated=? WHERE id=?", (ts, row["id"]))
                continue
            task = db.execute("SELECT * FROM studio_tasks WHERE id=? AND deleted_at IS NULL", (row["task_id"],)).fetchone()
            if not task:
                db.execute("UPDATE studio_automation_timers SET status='cancelled', updated=? WHERE id=?", (ts, row["id"]))
                continue
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except Exception:
                payload = {}
            expected = payload.get("expected_status")
            if expected and task["status"] != expected:
                db.execute("UPDATE studio_automation_timers SET status='cancelled', updated=? WHERE id=?", (ts, row["id"]))
                continue
            target_status = None
            reason = ""
            if row["rule_key"] == "auto_submit_after_upload":
                target_status = payload.get("next_status") or "needs_review"
                reason = f"Auto-submitted after V{payload.get('version_num', task['active_version_num'])} upload"
            elif row["rule_key"] == "send_back_on_new_comments":
                target_status = "revisions_requested"
                reason = "Auto-moved to Revisions after new review comments"
            elif row["rule_key"] == "approve_on_silence":
                target_status = "approved"
                reason = "Auto-approved after client review silence window"
            db.execute("UPDATE studio_automation_timers SET status='fired', updated=? WHERE id=?", (ts, row["id"]))
            if target_status and target_status != task["status"]:
                bump_rule_run(db, row["rule_key"], ts)
                transition_task_status(
                    db,
                    task["id"],
                    target_status,
                    actor_user_id=None,
                    actor_label=f"Automation ({rule['name']})",
                    reason=reason,
                )
                fired += 1
    return fired

"""Canonical Studio pipeline statuses, project stages, roles, and built-in automations."""
from __future__ import annotations

TASK_STATUSES = [
    {"key": "to_be_edited", "label": "To Be Edited", "color": "#71717a", "group": "active", "locked": False},
    {"key": "needs_review", "label": "Needs Review", "color": "#3b82f6", "group": "review", "locked": False},
    {"key": "revisions_requested", "label": "Revisions Requested", "color": "#f97316", "group": "active", "locked": False},
    {"key": "internal_approval", "label": "Internal Approval", "color": "#06b6d4", "group": "review", "locked": False},
    {"key": "awaiting_client_review", "label": "Awaiting Client Review", "color": "#f59e0b", "group": "client", "locked": False},
    {"key": "approved", "label": "Approved", "color": "#22c55e", "group": "done", "locked": False},
    {"key": "planned", "label": "Planned", "color": "#a855f7", "group": "done", "locked": False},
    {"key": "posted", "label": "Posted", "color": "#ec4899", "group": "done", "locked": True},
    {"key": "archive", "label": "Archive", "color": "#64748b", "group": "archive", "locked": False},
]

TASK_STATUS_KEYS = frozenset(item["key"] for item in TASK_STATUSES)
TASK_STATUS_MAP = {item["key"]: item for item in TASK_STATUSES}

PROJECT_STAGES = [
    {"key": "pre_production", "label": "Pre-production", "color": "#3b82f6"},
    {"key": "production", "label": "Production", "color": "#a855f7"},
    {"key": "post_production", "label": "Post-production", "color": "#f59e0b"},
    {"key": "distribution", "label": "Distribution", "color": "#ec4899"},
    {"key": "delivered", "label": "Delivered", "color": "#22c55e"},
    {"key": "no_stage", "label": "No stage", "color": "#71717a"},
]

PROJECT_STAGE_KEYS = frozenset(item["key"] for item in PROJECT_STAGES)
PROJECT_HEALTH_KEYS = frozenset({"on_track", "at_risk", "behind", "none"})
PRIORITIES = ("none", "low", "medium", "high", "urgent")
PRIORITY_KEYS = frozenset(PRIORITIES)
TASK_KINDS = frozenset({"media", "document", "variant_parent", "variant"})
FILE_KINDS = frozenset({"video", "audio", "image", "document", "other"})
PLATFORMS = ("instagram", "tiktok", "youtube", "linkedin", "facebook", "x", "")

BUILTIN_AUTOMATIONS = [
    {
        "key": "send_back_on_new_comments",
        "name": "Send back on new comments",
        "description": "After the timer, Studio moves a task in review back to Revisions Requested unless someone acts first.",
        "category": "builtin",
        "enabled": 1,
        "config": {"delay_minutes": 10},
    },
    {
        "key": "auto_submit_after_upload",
        "name": "Auto-submit after an upload",
        "description": "When an editor uploads a new version (V2+) and nobody moves it within the timer, Studio sends it to the next review step.",
        "category": "builtin",
        "enabled": 1,
        "config": {"delay_minutes": 5},
    },
    {
        "key": "cuts_decide_parent",
        "name": "Cuts decide the parent",
        "description": "Variant child cuts automatically move the parent task forward when all approve, or back to Revisions when any cut needs changes.",
        "category": "builtin",
        "enabled": 1,
        "config": {},
    },
    {
        "key": "client_undo_revision_window",
        "name": "Clients can undo a revision request",
        "description": "Clients can undo a revision request within the grace window; after that only the internal team can change it.",
        "category": "builtin",
        "enabled": 1,
        "config": {"window_minutes": 15},
    },
    {
        "key": "client_undo_approval_window",
        "name": "Clients can undo an approval",
        "description": "Allow clients to undo an approval within the grace window; when off, client approvals are final.",
        "category": "builtin",
        "enabled": 0,
        "config": {"window_minutes": 15},
    },
    {
        "key": "approve_on_silence",
        "name": "Approve on silence",
        "description": "Automatically approve tasks waiting in Awaiting Client Review after N days with no response.",
        "category": "builtin",
        "enabled": 0,
        "config": {"days": 5},
    },
    {
        "key": "skip_supervisor_after_first_round",
        "name": "Skip supervisor after the first round",
        "description": "After Round 1 passes internal review, subsequent editor uploads route straight to Awaiting Client Review.",
        "category": "builtin",
        "enabled": 0,
        "config": {},
    },
    {
        "key": "count_revision_rounds",
        "name": "Count revision rounds",
        "description": "Track revision count against each task or brand limit and flag cards when included rounds are used up.",
        "category": "builtin",
        "enabled": 1,
        "config": {},
    },
    {
        "key": "stage_notifications",
        "name": "Stage & review notifications",
        "description": "Notify supervisors on Internal Approval, assigned editors on Revisions, and the team on Client Approval.",
        "category": "builtin",
        "enabled": 1,
        "config": {"bundle_upload_bursts": True},
    },
    {
        "key": "new_supervisors_get_every_brand",
        "name": "New supervisors get every brand",
        "description": "Automatically grant access to every active brand when a new supervisor joins the workspace.",
        "category": "builtin",
        "enabled": 1,
        "config": {},
    },
    {
        "key": "auto_approve_intake",
        "name": "Approve client intake requests automatically",
        "description": "Immediately create a To Be Edited task when a client submits the intake form without manual triage.",
        "category": "builtin",
        "enabled": 0,
        "config": {},
    },
]

AVATAR_PALETTE = [
    "#8b5cf6", "#3b82f6", "#06b6d4", "#10b981", "#f59e0b",
    "#ec4899", "#f97316", "#6366f1", "#14b8a6", "#e11d48",
]

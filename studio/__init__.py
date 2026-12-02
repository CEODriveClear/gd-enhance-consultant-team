"""GD Studio — Production Pipeline, Video Review & Editor/Client Portal."""
from __future__ import annotations

from studio.acl import can_access_crm, can_access_studio, can_manage_workspace, is_studio_only_role
from studio.constants import PROJECT_STAGES, TASK_STATUSES
from studio.service import StudioService

__all__ = [
    "PROJECT_STAGES",
    "StudioService",
    "TASK_STATUSES",
    "can_access_crm",
    "can_access_studio",
    "can_manage_workspace",
    "is_studio_only_role",
]

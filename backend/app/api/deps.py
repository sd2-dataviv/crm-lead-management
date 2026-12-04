"""Shared FastAPI dependencies: identity, roles and tenancy."""

from __future__ import annotations

from fastapi import Depends

from app.api.platform_auth import current_user, require_admin
from app.models.org import User

#: Kept under the v1 name so routes read the same.
get_current_user = current_user

__all__ = ["get_current_user", "require_admin", "get_org_id"]


def get_org_id(user: User = Depends(current_user)) -> int:
    """Every query in the app scopes on this — it is the tenancy boundary."""
    return user.organization_id

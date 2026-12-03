"""Shared FastAPI dependencies: identity and tenancy."""

from __future__ import annotations

from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.org import User
from app.services.identity import env_user


def get_current_user(db: Session = Depends(get_db)) -> User:
    """Every request acts as the user configured in `.env` — there is no login."""
    user = env_user(db)
    if db.new:
        db.commit()
        db.refresh(user)
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="The configured account is deactivated."
        )
    return user


def get_org_id(user: User = Depends(get_current_user)) -> int:
    """Every query in the app scopes on this — it is the tenancy boundary."""
    return user.organization_id

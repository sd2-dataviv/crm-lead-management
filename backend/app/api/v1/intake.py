"""Intake — where other systems push the buying signals they find.

This replaces ai-marketing-os's in-process "pull from inbox": that app (or a
web form, or an automation) posts its triaged items here, and the same
promotion rules decide which become leads.
"""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.schemas.lead import IntakeRequest
from app.services import identity, leads_service

router = APIRouter(prefix="/intake", tags=["intake"])


def require_intake_token(x_intake_token: str = Header("")) -> None:
    """Intake is machine-to-machine: no user, so the token is the only gate.

    Fail closed outside dev mode — an unset token must not mean "open".
    """
    expected = settings.INTAKE_TOKEN
    if not expected:
        if settings.AUTH_MODE == "dev":
            return
        raise HTTPException(status_code=401, detail="Intake is disabled: set INTAKE_TOKEN.")
    if not secrets.compare_digest(x_intake_token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Missing or wrong X-Intake-Token.")


@router.post("/leads", dependencies=[Depends(require_intake_token)])
def intake_leads(payload: IntakeRequest, db: Session = Depends(get_db)):
    """Promote inbound items with buying intent into leads. Safe to re-send.

    New leads arrive unassigned, so only admins see them until assigned.
    """
    return leads_service.intake(db, identity.organization(db).id, payload.items)

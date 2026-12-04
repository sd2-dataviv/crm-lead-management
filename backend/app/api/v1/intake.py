"""Intake — where other systems push the buying signals they find.

This replaces ai-marketing-os's in-process "pull from inbox": that app (or a
web form, or an automation) posts its triaged items here, and the same
promotion rules decide which become leads.

Each source authenticates with its own intake key (created by an admin in
Settings, sent as X-Intake-Token), so one can be rotated or revoked without
touching the others. The legacy INTAKE_TOKEN setting is still accepted.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.ai import jobs as ai_jobs
from app.core.config import settings
from app.core.ratelimit import RateLimiter
from app.db.session import get_db
from app.schemas.lead import IntakeRequest
from app.services import assignment, audit, identity, intake_keys, leads_service
from app.services.intake_keys import Caller

router = APIRouter(prefix="/intake", tags=["intake"])

#: Calls per key per minute.
calls = RateLimiter(limit=max(1, settings.INTAKE_RATE_PER_MINUTE), window_seconds=60)
#: Wrong keys across all callers per minute — slows guessing without trusting IPs.
failures = RateLimiter(limit=60, window_seconds=60)


def _too_many(retry_after: int, what: str) -> HTTPException:
    return HTTPException(status_code=429, detail=f"Too many {what}. Try again in {retry_after} s.",
                         headers={"Retry-After": str(retry_after)})


def require_intake_key(x_intake_token: str = Header(""), db: Session = Depends(get_db)) -> Caller:
    """Fail closed. A key that is sent must be valid — revoking the last key never
    reopens intake. Only in dev mode, with no key configured at all, may a call
    without a key through."""
    if not x_intake_token.strip():
        if not intake_keys.any_configured(db, identity.organization(db).id):
            if settings.AUTH_MODE == "dev":
                return Caller(label="intake (dev mode)")
            raise HTTPException(status_code=401,
                                detail="Intake is disabled: an admin must create an intake key in Settings.")
        raise HTTPException(status_code=401, detail="Missing X-Intake-Token.")
    if wait := failures.retry_after("all"):
        raise _too_many(wait, "failed intake attempts")
    caller = intake_keys.authenticate(db, x_intake_token)
    if caller is None:
        failures.hit("all")
        raise HTTPException(status_code=401, detail="Wrong, revoked or expired X-Intake-Token.")
    if wait := calls.hit(caller.limit_key):
        db.rollback()  # don't count a refused call as a use
        raise _too_many(wait, "intake calls for this key")
    return caller


@router.post("/leads")
def intake_leads(payload: IntakeRequest, caller: Caller = Depends(require_intake_key),
                 db: Session = Depends(get_db)):
    """Promote inbound items with buying intent into leads. Safe to re-send.

    New leads arrive unassigned, so only admins see them until assigned —
    unless automatic assignment is on.
    """
    org_id = identity.organization(db).id
    result = leads_service.intake(db, org_id, payload.items, actor_label=caller.label)
    lead_ids = result.pop("lead_ids")
    audit.record(db, org_id, "intake.batch", actor_label=caller.label, target_type="intake_key",
                 target_id=caller.key.id if caller.key else None,
                 summary=f"Intake: {result['created']} created, {result['merged']} merged of {len(payload.items)}",
                 detail={"items": len(payload.items), **result})
    # New leads, and leads with a new message, get an in-house score (AI-1).
    ai_jobs.auto_score(db, org_id, lead_ids, "intake")
    # Unassigned leads go to the least-loaded person, if automatic assignment is on.
    result["auto_assigned"] = assignment.auto_assign_new(db, org_id, lead_ids)["assigned"]
    return result

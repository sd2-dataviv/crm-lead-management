"""Leads from ai-marketing-os (admin only): connection status and sync."""

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.ai import jobs as ai_jobs
from app.api.deps import require_admin
from app.api.platform_auth import bearer
from app.core.config import settings
from app.db.session import get_db
from app.models.org import User
from app.services import assignment, audit, marketing_os_sync

router = APIRouter(prefix="/marketing-os", tags=["marketing-os"])


@router.get("")
def status(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Is ai-marketing-os connected, and how did the last sync go?"""
    last = marketing_os_sync.last_sync(db, admin.organization_id)
    return {
        "connected": marketing_os_sync.configured(),
        "auto_sync_minutes": settings.MARKETING_OS_SYNC_MINUTES,
        "due": marketing_os_sync.configured() and marketing_os_sync.due(db, admin.organization_id),
        "last": None if last is None else {
            "at": last.occurred_at, "by": last.actor_label, "summary": last.summary, "detail": last.detail,
        },
    }


@router.post("/sync")
def sync(
    auto: bool = False,
    authorization: str | None = Header(default=None),
    x_auth_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Bring new leads across from ai-marketing-os, as the signed-in admin.

    `auto=true` is the quiet call the app makes when an admin opens it: it
    does nothing unless a sync is due, and reports a failure instead of raising.
    """
    org_id = admin.organization_id
    if auto and not marketing_os_sync.configured():
        return {"skipped": "not_connected"}
    if auto and not marketing_os_sync.due(db, org_id):
        return {"skipped": "recent"}
    token = bearer(authorization) or (x_auth_token or "").strip()
    try:
        if settings.AUTH_MODE != "dev" and not token and not settings.MARKETING_OS_API_KEY:
            raise marketing_os_sync.SyncError("A sync runs as a signed-in person; this request carried no token.")
        result = marketing_os_sync.run(db, org_id, token or None, actor_label=admin.label)
    except marketing_os_sync.SyncError as exc:
        db.rollback()
        audit.record(db, org_id, marketing_os_sync.AUDIT_ACTION, actor=admin, target_type="lead",
                     summary="Sync from ai-marketing-os failed", detail={"error": str(exc), "auto": auto})
        if auto:
            return {"error": str(exc)}
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if result.get("skipped"):
        return result

    lead_ids, unscored = result.pop("lead_ids"), result.pop("unscored_ids")
    result["auto_assigned"] = assignment.auto_assign_new(db, org_id, lead_ids)["assigned"]
    # Leads scored in ai-marketing-os keep that score; the AI here scores the rest.
    result["ai_scoring_queued"] = ai_jobs.auto_score(db, org_id, unscored, "marketing_os")
    audit.record(db, org_id, marketing_os_sync.AUDIT_ACTION, actor=admin, target_type="lead",
                 summary=f"Synced from ai-marketing-os: {result['created']} new of {result['found']}",
                 detail={k: v for k, v in result.items() if k != "unmatched_owners"} | {"auto": auto})
    return result

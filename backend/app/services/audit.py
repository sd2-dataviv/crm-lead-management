"""The audit log: record and read security-relevant actions.

Rule: **no personal data in here.** Targets are ids; details are counts,
filters and settings. That keeps the log useful after a person is erased and
means reading it does not itself expose anyone.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core import context
from app.core.config import settings
from app.db.base import utcnow
from app.models.ops import AuditEvent
from app.models.org import User

logger = logging.getLogger("crm.audit")

_prune_lock = threading.Lock()
_last_prune = 0.0
PRUNE_EVERY_SECONDS = 24 * 3600


def record(
    db: Session,
    organization_id: int,
    action: str,
    *,
    actor: User | None = None,
    actor_label: str | None = None,
    target_type: str = "",
    target_id: int | None = None,
    summary: str = "",
    detail: dict | None = None,
    commit: bool = True,
) -> AuditEvent:
    """Add one event. Commits by default so the record survives a later failure."""
    event = AuditEvent(
        organization_id=organization_id,
        occurred_at=utcnow(),
        actor_id=actor.id if actor else None,
        actor_label=(actor_label or (actor.label if actor else "system"))[:200],
        action=action,
        target_type=target_type,
        target_id=target_id,
        summary=summary[:500],
        detail=detail or {},
        ip=context.client_ip.get()[:64],
        request_id=context.request_id.get()[:64],
    )
    db.add(event)
    logger.info("audit", extra={"fields": {"action": action, "target": f"{target_type}:{target_id}" if target_type else "",
                                           "actor": event.actor_label}})
    if commit:
        db.commit()
        # Only on the committing path: pruning commits, and a caller that
        # passed commit=False is still in the middle of its own transaction.
        maybe_prune(db)
    return event


def maybe_prune(db: Session, *, force: bool = False) -> int:
    """Delete events past AUDIT_RETENTION_DAYS, at most once a day per process."""
    global _last_prune
    now = time.monotonic()
    with _prune_lock:
        if not force and _last_prune and now - _last_prune < PRUNE_EVERY_SECONDS:
            return 0
        _last_prune = now
    cutoff = utcnow() - timedelta(days=max(1, settings.AUDIT_RETENTION_DAYS))
    removed = db.query(AuditEvent).filter(AuditEvent.occurred_at < cutoff).delete(synchronize_session=False)
    db.commit()
    if removed:
        logger.info("audit events pruned", extra={"fields": {"removed": removed, "older_than_days": settings.AUDIT_RETENTION_DAYS}})
    return removed


def search(
    db: Session,
    organization_id: int,
    *,
    action: str | None = None,
    actor_id: int | None = None,
    target_type: str | None = None,
    target_id: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
):
    query = db.query(AuditEvent).filter(AuditEvent.organization_id == organization_id)
    if action:
        # "lead" matches every lead.* action; "lead.export" matches exactly.
        query = query.filter(AuditEvent.action == action if "." in action
                             else AuditEvent.action.like(f"{action}.%"))
    if actor_id:
        query = query.filter(AuditEvent.actor_id == actor_id)
    if target_type:
        query = query.filter(AuditEvent.target_type == target_type)
    if target_id:
        query = query.filter(AuditEvent.target_id == target_id)
    if since:
        query = query.filter(AuditEvent.occurred_at >= since)
    if until:
        query = query.filter(AuditEvent.occurred_at < until)
    return query.order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc())

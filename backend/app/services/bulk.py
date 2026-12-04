"""Bulk actions on a selection of leads (admin only).

Each lead goes through the same code as a single change — so every lead's
timeline says what happened and who did it — and the whole batch is one
transaction: it all happens or none of it does.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.models.enums import REASON_REQUIRED
from app.models.lead import Lead
from app.models.org import User
from app.services import assignment, leads_service
from app.services import tasks as task_service

MAX_BULK = 1000
ACTIONS = ("assign", "auto_assign", "status", "task", "delete")


class BulkError(ValueError):
    """The request as a whole cannot be done. The message is safe to show."""


def run(db: Session, admin: User, ids: list[int], action: str, *, owner_id: int | None = None,
        status: str | None = None, reason: str = "", title: str = "", due: date | None = None) -> dict:
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise BulkError("Select at least one lead.")
    if len(ids) > MAX_BULK:
        raise BulkError(f"At most {MAX_BULK} leads at a time.")
    if action == "status":
        if not status:
            raise BulkError("status: choose a stage.")
        if status in REASON_REQUIRED and not reason.strip():
            raise BulkError(f"A reason is required to mark leads {status}.")
    if action == "task" and not title.strip():
        raise BulkError("title: say what needs doing.")
    if action == "auto_assign" and not assignment.pool(db, admin.organization_id):
        raise BulkError("Nobody is in the assignment pool yet. Choose people in Settings → Assignment.")

    leads = (db.query(Lead).filter(Lead.organization_id == admin.organization_id, Lead.id.in_(ids))
             .order_by(Lead.id).all())
    result = {"action": action, "selected": len(ids), "changed": 0, "unchanged": 0,
              "not_found": len(ids) - len(leads)}
    actor = admin.label

    if action == "assign":
        for lead in leads:
            if lead.owner_id == owner_id:
                result["unchanged"] += 1
                continue
            leads_service.update_lead(db, lead, {"owner_id": owner_id}, actor_label=actor, commit=False)
            result["changed"] += 1
    elif action == "auto_assign":
        done = assignment.assign(db, admin.organization_id, leads, actor_label=f"{actor} (automatic)")
        result["changed"] = done["assigned"]
        result["unchanged"] = len(leads) - done["assigned"]
        result["by_person"] = done["by_person"]
    elif action == "status":
        for lead in leads:
            if lead.status == status:
                result["unchanged"] += 1
                continue
            leads_service.set_status(db, lead, status, actor_label=actor, reason=reason, commit=False)
            result["changed"] += 1
    elif action == "task":
        for lead in leads:
            task_service.add(db, lead, title=title.strip(), due=due, assignee_id=lead.owner_id, actor_label=actor)
            result["changed"] += 1
    elif action == "delete":
        for lead in leads:
            db.delete(lead)
            result["changed"] += 1
    else:
        raise BulkError(f"Unknown action '{action}'.")
    return result

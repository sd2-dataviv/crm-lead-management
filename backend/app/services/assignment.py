"""Automatic assignment: unassigned new leads go to whoever has the least on.

An admin picks the people in the pool and switches it on in Settings. A lead
arriving unassigned (intake, or a CSV row with no owner) then goes to the
person in the pool with the fewest open leads; ties go to whoever was given
one longest ago, so a quiet afternoon still spreads leads round.

"Open" is new, qualified or contacted — the work someone actually has. Only
active people are considered. Admins can also distribute the backlog of open
unassigned leads, or assign a selection automatically from the Leads page.
"""

from __future__ import annotations

from datetime import datetime
from itertools import count

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.enums import OPEN_STATUSES, ActivityKind
from app.models.lead import Lead, LeadActivity
from app.models.org import Organization, User
from app.services import tasks as task_service

ACTOR = "automatic assignment"
#: The most leads one distribution touches.
MAX_BATCH = 1000


def pool(db: Session, organization_id: int) -> list[User]:
    return (db.query(User)
            .filter(User.organization_id == organization_id, User.is_active.is_(True),
                    User.takes_new_leads.is_(True))
            .order_by(User.id).all())


def open_loads(db: Session, organization_id: int) -> dict[int, int]:
    """Open leads per owner."""
    rows = (db.query(Lead.owner_id, func.count(Lead.id))
            .filter(Lead.organization_id == organization_id, Lead.owner_id.isnot(None),
                    Lead.status.in_(list(OPEN_STATUSES)))
            .group_by(Lead.owner_id))
    return {owner_id: int(count) for owner_id, count in rows}


def assign(db: Session, organization_id: int, leads: list[Lead], *, actor_label: str = ACTOR,
           people: list[User] | None = None) -> dict:
    """Give each lead to the least-loaded person in `people` (default: the
    pool). Leads that already have an owner are left alone. The caller commits.

    Returns {"assigned": n, "by_person": {name: n}}; nothing happens when the
    pool is empty.
    """
    people = pool(db, organization_id) if people is None else people
    result: dict = {"assigned": 0, "by_person": {}}
    if not people:
        return result
    loads = open_loads(db, organization_id)
    load = {p.id: loads.get(p.id, 0) for p in people}
    oldest = datetime.min
    #: Order of assignment within this batch: the clock may not tick between two.
    turn: dict[int, int] = {}
    ticks = count(1)

    def waited(p: User):
        return (1, turn[p.id], oldest) if p.id in turn else (0, 0, p.last_assigned_at or oldest)

    for lead in leads:
        if lead.owner_id is not None:
            continue
        person = min(people, key=lambda p: (load[p.id], waited(p), p.id))
        turn[person.id] = next(ticks)
        lead.owner_id = person.id
        task_service.follow_owner(db, lead, None)
        db.add(LeadActivity(
            organization_id=lead.organization_id, lead_id=lead.id, kind=ActivityKind.UPDATED,
            body=f"Assigned to {person.label} automatically ({load[person.id]} open lead"
                 f"{'' if load[person.id] == 1 else 's'} before this, the fewest).",
            actor_label=actor_label, meta={"fields": ["owner_id"], "auto": True}, occurred_at=utcnow()))
        if lead.status in OPEN_STATUSES:
            load[person.id] += 1
        person.last_assigned_at = utcnow()
        result["assigned"] += 1
        result["by_person"][person.label] = result["by_person"].get(person.label, 0) + 1
    db.flush()
    for lead in leads:
        db.expire(lead, ["owner"])
    return result


def auto_assign_new(db: Session, organization_id: int, lead_ids: list[int]) -> dict:
    """After intake or import: assign the unassigned ones, if switched on."""
    org = db.get(Organization, organization_id)
    if not lead_ids or org is None or not org.auto_assign:
        return {"assigned": 0, "by_person": {}}
    leads = (db.query(Lead)
             .filter(Lead.organization_id == organization_id, Lead.id.in_(lead_ids), Lead.owner_id.is_(None),
                     Lead.status.in_(list(OPEN_STATUSES)))
             .order_by(Lead.id).all())
    result = assign(db, organization_id, leads)
    db.commit()
    return result


def backlog(db: Session, organization_id: int) -> list[Lead]:
    """Open unassigned leads, oldest first."""
    return (db.query(Lead)
            .filter(Lead.organization_id == organization_id, Lead.owner_id.is_(None),
                    Lead.status.in_(list(OPEN_STATUSES)))
            .order_by(Lead.id).limit(MAX_BATCH).all())


def backlog_count(db: Session, organization_id: int) -> int:
    return (db.query(func.count(Lead.id))
            .filter(Lead.organization_id == organization_id, Lead.owner_id.is_(None),
                    Lead.status.in_(list(OPEN_STATUSES)))
            .scalar() or 0)

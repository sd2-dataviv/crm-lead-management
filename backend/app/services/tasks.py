"""Tasks: the to-do list on each lead.

A lead has any number of tasks; the earliest open one is mirrored on the lead
as `next_action` / `next_action_due`. That copy is what the follow-up counts,
the "due" filters, sorting by next action and CSV export read, so they keep
working unchanged. Change tasks through this module only — `sync()` keeps the
copy right.

Who may be given a task: someone who can see the lead. A user may give a task
to themselves or to the lead's owner; an admin to anyone who can see it.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.enums import OPEN_STATUSES, ActivityKind
from app.models.lead import Lead, LeadActivity, LeadTask
from app.models.org import User

DEFAULT_TITLE = "Follow up"


class TaskError(ValueError):
    """A request that cannot be done as asked. The message is safe to show."""


def _log(db: Session, lead: Lead, body: str, actor_label: str, task: LeadTask) -> None:
    db.add(LeadActivity(organization_id=lead.organization_id, lead_id=lead.id, kind=ActivityKind.TASK,
                        body=body, actor_label=actor_label, meta={"task_id": task.id}, occurred_at=utcnow()))


def _day(value: date) -> str:
    return f"{value.day} {value:%b %Y}"


def describe(task: LeadTask) -> str:
    text = task.title
    if task.due:
        text += f" (due {_day(task.due)})"
    if task.assignee_id:
        text += f", for {task.assignee_name}"
    return text


def first_open(db: Session, lead_id: int) -> LeadTask | None:
    """The task that counts as the lead's next action: soonest due, undated last."""
    return (db.query(LeadTask)
            .filter(LeadTask.lead_id == lead_id, LeadTask.done_at.is_(None))
            .order_by(LeadTask.due.is_(None), LeadTask.due, LeadTask.id)
            .first())


def sync(db: Session, lead: Lead) -> None:
    """Copy the earliest open task onto the lead."""
    db.flush()
    task = first_open(db, lead.id)
    title, due = (task.title, task.due) if task else ("", None)
    if lead.next_action != title:
        lead.next_action = title
    if lead.next_action_due != due:
        lead.next_action_due = due


def check_assignee(db: Session, lead: Lead, assignee_id: int | None, actor: User) -> None:
    if assignee_id is None:
        return
    person = db.get(User, assignee_id)
    if person is None or person.organization_id != lead.organization_id or not person.is_active:
        raise TaskError("assignee_id: no such active person.")
    if not actor.is_admin and assignee_id not in (actor.id, lead.owner_id):
        raise PermissionError("You can give a task to yourself or to the lead's owner. "
                              "A CRM admin can give it to anyone.")
    if not (person.is_admin or assignee_id in (lead.owner_id, lead.created_by_id)):
        raise TaskError(f"{person.label} can't see this lead. Assign the lead to them first.")


def default_assignee(lead: Lead, actor: User | None) -> int | None:
    """The lead's owner; failing that, the user adding it (an admin leaves it open)."""
    if lead.owner_id:
        return lead.owner_id
    return actor.id if actor is not None and not actor.is_admin else None


def add(db: Session, lead: Lead, *, title: str, due: date | None, assignee_id: int | None,
        actor_label: str) -> LeadTask:
    task = LeadTask(organization_id=lead.organization_id, lead_id=lead.id, title=(title or DEFAULT_TITLE)[:300],
                    due=due, assignee_id=assignee_id, created_by_label=actor_label[:200])
    lead.tasks.append(task)
    db.flush()
    db.refresh(task, ["assignee"])
    _log(db, lead, f"Task added: {describe(task)}.", actor_label, task)
    sync(db, lead)
    return task


_UNSET = object()


def update(db: Session, task: LeadTask, *, actor_label: str, title=_UNSET, due=_UNSET,
           assignee_id=_UNSET, done=_UNSET) -> LeadTask:
    """Change a task; the timeline records what matters (done, reopened,
    rescheduled, handed over) in one line."""
    lead = task.lead
    said: list[str] = []
    if title is not _UNSET and title and title != task.title:
        task.title = title[:300]
    if due is not _UNSET and due != task.due:
        task.due = due
        said.append(f"now due {_day(due)}" if due else "no due date now")
    if assignee_id is not _UNSET and assignee_id != task.assignee_id:
        task.assignee_id = assignee_id
        db.flush()
        db.refresh(task, ["assignee"])
        said.append(f"given to {task.assignee_name}" if assignee_id else "unassigned")
    if done is not _UNSET:
        if done and task.done_at is None:
            task.done_at, task.done_by_label = utcnow(), actor_label[:200]
            said.insert(0, "done")
        elif not done and task.done_at is not None:
            task.done_at, task.done_by_label = None, ""
            said.insert(0, "reopened")
    if said:
        _log(db, lead, f"Task {', '.join(said)}: {task.title}.", actor_label, task)
    sync(db, lead)
    return task


def remove(db: Session, task: LeadTask, *, actor_label: str) -> None:
    lead = task.lead
    _log(db, lead, f"Task removed: {task.title}.", actor_label, task)
    lead.tasks.remove(task)  # delete-orphan: removed at the next flush
    sync(db, lead)


def set_next_action(db: Session, lead: Lead, *, title: str | None, due, actor_label: str) -> None:
    """The old single-field API (`next_action`, `next_action_due` on a lead
    PATCH, CSV import, agents): edit the earliest open task, add one if there
    is none, or remove it when both are cleared. `due` may be _UNSET."""
    task = first_open(db, lead.id)
    new_title = task.title if title is None and task else (title or "")
    new_due = (task.due if task else None) if due is _UNSET else due
    if task is None:
        if new_title or new_due:
            add(db, lead, title=new_title, due=new_due, assignee_id=lead.owner_id, actor_label=actor_label)
        return
    if not new_title and not new_due:
        remove(db, task, actor_label=actor_label)
        return
    update(db, task, actor_label=actor_label, title=new_title or task.title, due=new_due)


def adopt_next_action(db: Session, lead: Lead, *, actor_label: str) -> None:
    """A lead built with next_action already set (migration from another
    system): turn it into its first task."""
    if (lead.next_action or lead.next_action_due) and first_open(db, lead.id) is None:
        add(db, lead, title=lead.next_action, due=lead.next_action_due, assignee_id=lead.owner_id,
            actor_label=actor_label)


def follow_owner(db: Session, lead: Lead, previous_owner_id: int | None) -> int:
    """A lead changed hands: its open tasks that were the previous owner's, or
    nobody's, go to the new owner. Returns how many moved."""
    moved = 0
    for task in lead.tasks:
        if task.done_at is None and task.assignee_id in (previous_owner_id, None) \
                and task.assignee_id != lead.owner_id:
            task.assignee_id = lead.owner_id
            moved += 1
    return moved


# ------------------------------------------------------------------- listing
def due_condition(due: str, today: date):
    if due == "overdue":
        return LeadTask.due < today
    if due == "today":
        return LeadTask.due == today
    if due == "week":
        return LeadTask.due <= today + timedelta(days=7)
    if due == "none":
        return LeadTask.due.is_(None)
    return None


def listing(db: Session, user: User, *, assignee: str, today: date, due: str | None = None,
            done: bool = False, limit: int = 200) -> dict:
    """Tasks across leads for the Tasks page.

    `assignee`: "me", "all", "unassigned" or a user id (the last three for
    admins). Only tasks on open leads the person can see; done tasks are the
    last 14 days'.
    """
    from app.services.leads_service import visibility

    query = (db.query(LeadTask).join(Lead, Lead.id == LeadTask.lead_id)
             .filter(LeadTask.organization_id == user.organization_id))
    if (seen := visibility(user)) is not None:
        query = query.filter(seen)
    if assignee == "me" or not user.is_admin:
        query = query.filter(LeadTask.assignee_id == user.id)
    elif assignee == "unassigned":
        query = query.filter(LeadTask.assignee_id.is_(None))
    elif assignee != "all":
        query = query.filter(LeadTask.assignee_id == int(assignee))

    if done:
        query = query.filter(LeadTask.done_at >= utcnow() - timedelta(days=14))
        items = query.order_by(LeadTask.done_at.desc()).limit(limit).all()
        return {"items": items, "counts": {}, "total": len(items)}

    query = query.filter(LeadTask.done_at.is_(None), Lead.status.in_(list(OPEN_STATUSES)))
    counts = {key: query.filter(due_condition(key, today)).count()
              for key in ("overdue", "today", "week", "none")}
    counts["all"] = query.count()
    if due and (condition := due_condition(due, today)) is not None:
        query = query.filter(condition)
    items = query.order_by(LeadTask.due.is_(None), LeadTask.due, LeadTask.id).limit(limit).all()
    return {"items": items, "counts": counts, "total": counts["all"] if not due else counts.get(due, 0)}

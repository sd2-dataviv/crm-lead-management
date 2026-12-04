"""Tasks on leads, and the Tasks page across leads."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.v1.leads import _get
from app.db.session import get_db
from app.models.lead import LeadTask
from app.models.org import User
from app.schemas.lead import LeadDetail, TaskCreate, TaskPage, TaskUpdate
from app.services import tasks as task_service
from app.services.identity import label

router = APIRouter(tags=["tasks"])


def _check(db: Session, lead, assignee_id: int | None, user: User) -> None:
    try:
        task_service.check_assignee(db, lead, assignee_id, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except task_service.TaskError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _task(db: Session, lead_id: int, task_id: int, user: User) -> LeadTask:
    lead = _get(db, lead_id, user)
    task = db.get(LeadTask, task_id)
    if task is None or task.lead_id != lead.id:
        raise HTTPException(status_code=404, detail="Task not found.")
    return task


def _saved(db: Session, lead):
    db.commit()
    db.expire(lead)
    return lead


@router.post("/leads/{lead_id}/tasks", response_model=LeadDetail, status_code=status.HTTP_201_CREATED)
def add_task(lead_id: int, payload: TaskCreate, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    """Add a task. Without `assignee_id` it goes to the lead's owner."""
    lead = _get(db, lead_id, user)
    if "assignee_id" in payload.model_fields_set:
        assignee_id = payload.assignee_id
        if assignee_id is None and not user.is_admin:
            raise HTTPException(status_code=403, detail="Only a CRM admin can leave a task with nobody.")
        _check(db, lead, assignee_id, user)
    else:
        assignee_id = task_service.default_assignee(lead, user)
    task_service.add(db, lead, title=payload.title, due=payload.due, assignee_id=assignee_id,
                     actor_label=label(user))
    return _saved(db, lead)


@router.patch("/leads/{lead_id}/tasks/{task_id}", response_model=LeadDetail)
def update_task(lead_id: int, task_id: int, payload: TaskUpdate, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    """Tick off, reopen, reschedule, rename or hand over a task."""
    task = _task(db, lead_id, task_id, user)
    changes = payload.model_dump(exclude_unset=True)
    if "assignee_id" in changes and changes["assignee_id"] != task.assignee_id:
        if changes["assignee_id"] is None and not user.is_admin:
            raise HTTPException(status_code=403, detail="Only a CRM admin can leave a task with nobody.")
        _check(db, task.lead, changes["assignee_id"], user)
    if changes.get("title") is None:
        changes.pop("title", None)
    if changes.get("done") is None:
        changes.pop("done", None)
    task_service.update(db, task, actor_label=label(user), **changes)
    return _saved(db, task.lead)


@router.delete("/leads/{lead_id}/tasks/{task_id}", response_model=LeadDetail)
def delete_task(lead_id: int, task_id: int, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    task = _task(db, lead_id, task_id, user)
    lead = task.lead
    task_service.remove(db, task, actor_label=label(user))
    return _saved(db, lead)


@router.get("/tasks", response_model=TaskPage)
def list_tasks(
    assignee: str = Query("me", pattern=r"^(me|all|unassigned|\d{1,9})$",
                          description="me, all, unassigned or a person's id (the last three for admins)"),
    due: str | None = Query(None, pattern=r"^(overdue|today|week|none)$"),
    done: bool = Query(False, description="Tasks done in the last 14 days instead of open ones."),
    today: date | None = None,
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Open tasks on open leads, soonest due first. A user sees their own."""
    return task_service.listing(db, user, assignee=assignee, due=due, done=done,
                                today=today or date.today(), limit=limit)

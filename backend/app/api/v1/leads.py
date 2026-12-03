"""Leads — capture, qualify, work the funnel."""

# No `from __future__ import annotations` here: FastAPI cannot resolve string
# annotations on a class-based dependency's __init__ (LeadFilters).
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_org_id
from app.db.session import get_db
from app.models.enums import LeadSource, LeadStatus
from app.models.lead import Lead
from app.models.org import User
from app.schemas.lead import (
    ActivityCreate,
    LeadCreate,
    LeadDetail,
    LeadOut,
    LeadPage,
    LeadUpdate,
    StatusRequest,
)
from app.services import csv_io, leads_service
from app.services.identity import label

router = APIRouter(prefix="/leads", tags=["leads"])

MAX_IMPORT_BYTES = 2 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
MAX_EXPORT_ROWS = 20_000

SORTABLE = {
    "score": Lead.score,
    "created_at": Lead.created_at,
    "name": func.lower(Lead.name),
    "value_estimate": Lead.value_estimate,
    "next_action_due": Lead.next_action_due,
}


class LeadFilters:
    """The filter set shared by the list and the export, so they always agree."""

    def __init__(
        self,
        status_filter: LeadStatus | None = Query(None, alias="status"),
        platform: str | None = Query(None, max_length=32),
        source: LeadSource | None = None,
        owner: str | None = Query(None, max_length=200),
        unassigned: bool = False,
        min_score: float | None = Query(None, ge=0, le=100),
        search: str | None = Query(None, max_length=200),
        due: Literal["overdue", "today", "week"] | None = None,
        today: date | None = Query(None, description="The caller's local date; defaults to the server's."),
        sort: Literal["score", "created_at", "name", "value_estimate", "next_action_due"] = "score",
        order: Literal["asc", "desc"] = "desc",
    ):
        self.status = status_filter
        self.platform = platform
        self.source = source
        self.owner = owner
        self.unassigned = unassigned
        self.min_score = min_score
        self.search = (search or "").strip()
        self.due = due
        self.today = today or date.today()
        self.sort = sort
        self.order = order

    def apply(self, db: Session, org_id: int):
        query = db.query(Lead).filter(Lead.organization_id == org_id)
        if self.status:
            query = query.filter(Lead.status == self.status)
        if self.platform:
            query = query.filter(Lead.platform == self.platform.lower())
        if self.source:
            query = query.filter(Lead.source == self.source)
        if self.unassigned:
            query = query.filter(Lead.owner == "")
        elif self.owner:
            query = query.filter(Lead.owner == self.owner)
        if self.min_score is not None:
            query = query.filter(Lead.score >= self.min_score)
        if self.due:
            query = query.filter(*leads_service.due_window(self.due, self.today))
        if self.search:
            # Escape LIKE wildcards so searching "50%" means the literal text.
            needle = self.search.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            term = f"%{needle}%"
            query = query.filter(
                func.lower(Lead.name).like(term, escape="\\")
                | func.lower(Lead.handle).like(term, escape="\\")
                | func.lower(Lead.email).like(term, escape="\\")
                | func.lower(Lead.company).like(term, escape="\\")
                | func.lower(Lead.phone).like(term, escape="\\")
                | func.lower(Lead.message).like(term, escape="\\")
            )
        return query

    def ordering(self):
        column = SORTABLE[self.sort]
        direction = column.asc() if self.order == "asc" else column.desc()
        # Blank values last in either direction — "soonest due" must not open
        # with every lead that has no due date. Id breaks ties so paging is stable.
        return (column.is_(None), direction, Lead.id.desc())


def _get(db: Session, lead_id: int, org_id: int) -> Lead:
    lead = db.get(Lead, lead_id)
    if lead is None or lead.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Lead not found.")
    return lead


@router.get("", response_model=LeadPage)
def list_leads(
    filters: LeadFilters = Depends(),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    org_id: int = Depends(get_org_id),
):
    query = filters.apply(db, org_id)
    total = query.count()
    items = query.order_by(*filters.ordering()).offset(offset).limit(limit).all()
    return LeadPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/summary")
def lead_summary(
    today: date | None = None, db: Session = Depends(get_db), org_id: int = Depends(get_org_id)
):
    return leads_service.summary(db, org_id, today)


@router.get("/board")
def lead_board(
    per_column: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    org_id: int = Depends(get_org_id),
):
    """Leads grouped by stage for the pipeline view."""
    columns = leads_service.board(db, org_id, per_column)
    return {
        status_key: {
            "total": column["total"],
            "value": column["value"],
            "items": [LeadOut.model_validate(lead) for lead in column["items"]],
        }
        for status_key, column in columns.items()
    }


@router.get("/export")
def export_leads(
    filters: LeadFilters = Depends(),
    db: Session = Depends(get_db),
    org_id: int = Depends(get_org_id),
):
    """The filtered list as CSV — every matching row, not just the visible page."""
    leads = filters.apply(db, org_id).order_by(*filters.ordering()).limit(MAX_EXPORT_ROWS).all()
    return Response(
        content=csv_io.export_csv(leads),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="leads-{date.today().isoformat()}.csv"'},
    )


@router.post("/import")
def import_leads(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    org_id: int = Depends(get_org_id),
    user: User = Depends(get_current_user),
):
    """Create leads from a CSV. Imported leads start as NEW: a person still qualifies them."""
    raw = file.file.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="That file is over the 2 MB import limit.")
    rows, ignored = csv_io.parse_csv(raw)
    if not rows:
        raise HTTPException(status_code=400, detail="No rows found. Is the first line a header row?")
    if len(rows) > MAX_IMPORT_ROWS:
        raise HTTPException(
            status_code=413, detail=f"That file has {len(rows)} rows; the limit is {MAX_IMPORT_ROWS}."
        )
    if not any({"name", "email", "handle"} & row.keys() for row in rows):
        raise HTTPException(
            status_code=400,
            detail="No name, email or handle column found — there is nothing to identify a lead by.",
        )
    result = leads_service.import_rows(db, org_id, rows, actor_label=label(user))
    result["ignored_columns"] = ignored
    return result


@router.post("", response_model=LeadDetail, status_code=status.HTTP_201_CREATED)
def create_lead(
    payload: LeadCreate,
    allow_duplicate: bool = False,
    db: Session = Depends(get_db),
    org_id: int = Depends(get_org_id),
    user: User = Depends(get_current_user),
):
    if not allow_duplicate:
        duplicate = leads_service.find_duplicate(
            db, org_id, email=payload.email, handle=payload.handle, platform=payload.platform
        )
        if duplicate is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": f"{duplicate.name or 'A lead'} is already in the CRM with the same "
                    f"{'email' if payload.email and duplicate.email == payload.email else 'handle'}.",
                    "duplicate_id": duplicate.id,
                },
            )
    return leads_service.create_lead(db, org_id, payload.model_dump(), actor_label=label(user))


@router.get("/{lead_id}", response_model=LeadDetail)
def get_lead(lead_id: int, db: Session = Depends(get_db), org_id: int = Depends(get_org_id)):
    return _get(db, lead_id, org_id)


@router.patch("/{lead_id}", response_model=LeadDetail)
def update_lead(
    lead_id: int,
    payload: LeadUpdate,
    db: Session = Depends(get_db),
    org_id: int = Depends(get_org_id),
    user: User = Depends(get_current_user),
):
    lead = _get(db, lead_id, org_id)
    return leads_service.update_lead(
        db, lead, payload.model_dump(exclude_unset=True), actor_label=label(user)
    )


@router.post("/{lead_id}/status", response_model=LeadDetail)
def change_status(
    lead_id: int,
    payload: StatusRequest,
    db: Session = Depends(get_db),
    org_id: int = Depends(get_org_id),
    user: User = Depends(get_current_user),
):
    """Qualify, disqualify or move a lead along. Always attributed to a person."""
    lead = _get(db, lead_id, org_id)
    try:
        return leads_service.set_status(
            db, lead, payload.status, actor_label=label(user), reason=payload.reason
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{lead_id}/activities", response_model=LeadDetail, status_code=status.HTTP_201_CREATED)
def log_activity(
    lead_id: int,
    payload: ActivityCreate,
    db: Session = Depends(get_db),
    org_id: int = Depends(get_org_id),
    user: User = Depends(get_current_user),
):
    """Add a note, call, email or meeting to the lead's timeline."""
    lead = _get(db, lead_id, org_id)
    return leads_service.add_activity(db, lead, payload.kind, payload.body, actor_label=label(user))


@router.delete("/{lead_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_lead(lead_id: int, db: Session = Depends(get_db), org_id: int = Depends(get_org_id)):
    db.delete(_get(db, lead_id, org_id))
    db.commit()

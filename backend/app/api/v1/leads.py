"""Leads — capture, qualify, work the funnel."""

# No `from __future__ import annotations` here: FastAPI cannot resolve string
# annotations on a class-based dependency's __init__ (LeadFilters).
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.ai import jobs as ai_jobs
from app.api.deps import get_current_user, require_admin
from app.db.session import get_db
from app.models.enums import OPEN_STATUSES, LeadSource, LeadStatus
from app.models.lead import Lead
from app.models.org import User
from app.schemas.lead import (
    ActivityCreate,
    BulkRequest,
    EraseRequest,
    LeadCreate,
    LeadDetail,
    LeadOut,
    LeadPage,
    LeadUpdate,
    StatusRequest,
)
from app.services import assignment, audit, bulk, csv_io, leads_service, privacy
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
        open_only: bool = Query(False, alias="open", description="Only leads still being worked."),
        platform: str | None = Query(None, max_length=32),
        source: LeadSource | None = None,
        owner_id: int | None = Query(None, ge=1),
        unassigned: bool = False,
        min_score: float | None = Query(None, ge=0, le=100),
        search: str | None = Query(None, max_length=200),
        due: Literal["overdue", "today", "week"] | None = None,
        today: date | None = Query(None, description="The caller's local date; defaults to the server's."),
        sort: Literal["score", "created_at", "name", "value_estimate", "next_action_due"] = "score",
        order: Literal["asc", "desc"] = "desc",
    ):
        self.status = status_filter
        self.open = open_only
        self.platform = platform
        self.source = source
        self.owner_id = owner_id
        self.unassigned = unassigned
        self.min_score = min_score
        self.search = (search or "").strip()
        self.due = due
        self.today = today or date.today()
        self.sort = sort
        self.order = order

    def apply(self, db: Session, org_id: int, user: User):
        query = leads_service.scoped(db.query(Lead), org_id, user)
        if self.status:
            query = query.filter(Lead.status == self.status)
        elif self.open:
            query = query.filter(Lead.status.in_(list(OPEN_STATUSES)))
        if self.platform:
            query = query.filter(Lead.platform == self.platform.lower())
        if self.source:
            query = query.filter(Lead.source == self.source)
        if self.unassigned:
            query = query.filter(Lead.owner_id.is_(None))
        elif self.owner_id:
            query = query.filter(Lead.owner_id == self.owner_id)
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

    def described(self) -> dict:
        """The filters in use, for the audit log. Search text is left out: it
        is often a person's name or email."""
        out = {k: getattr(self, k) for k in ("status", "platform", "source", "owner_id", "min_score", "due")
               if getattr(self, k) not in (None, "")}
        if self.unassigned:
            out["unassigned"] = True
        if self.open:
            out["open"] = True
        if self.search:
            out["search"] = True
        return {k: str(v) for k, v in out.items()}

    def ordering(self):
        column = SORTABLE[self.sort]
        direction = column.asc() if self.order == "asc" else column.desc()
        # Blank values last in either direction — "soonest due" must not open
        # with every lead that has no due date. Id breaks ties, in the same
        # direction, so paging is stable and a batch keeps its arrival order.
        return (column.is_(None), direction, Lead.id.asc() if self.order == "asc" else Lead.id.desc())


def _get(db: Session, lead_id: int, user: User) -> Lead:
    """The lead, or 404 — also when it exists but is not this user's to see."""
    lead = db.get(Lead, lead_id)
    if lead is None or lead.organization_id != user.organization_id or not leads_service.can_see(user, lead):
        raise HTTPException(status_code=404, detail="Lead not found.")
    return lead


def _check_owner(db: Session, owner_id: int | None, user: User) -> None:
    """An owner must be an active user in the same organisation."""
    if owner_id is None:
        return
    owner = db.get(User, owner_id)
    if owner is None or owner.organization_id != user.organization_id or not owner.is_active:
        raise HTTPException(status_code=400, detail="owner_id: no such active user.")


@router.get("", response_model=LeadPage)
def list_leads(
    filters: LeadFilters = Depends(),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = filters.apply(db, user.organization_id, user)
    total = query.count()
    items = query.order_by(*filters.ordering()).offset(offset).limit(limit).all()
    return LeadPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/summary")
def lead_summary(
    today: date | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    return leads_service.summary(db, user.organization_id, user, today)


@router.get("/board")
def lead_board(
    per_column: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Leads grouped by stage for the pipeline view."""
    columns = leads_service.board(db, user.organization_id, user, per_column)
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
    admin: User = Depends(require_admin),
):
    """Admin only. The filtered list as CSV — every matching row, not just the visible page."""
    leads = filters.apply(db, admin.organization_id, admin).order_by(*filters.ordering()).limit(MAX_EXPORT_ROWS).all()
    audit.record(db, admin.organization_id, "lead.export", actor=admin, target_type="lead",
                 summary=f"Exported {len(leads)} lead(s) as CSV",
                 detail={"rows": len(leads), "filters": filters.described()})
    return Response(
        content=csv_io.export_csv(leads),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="leads-{date.today().isoformat()}.csv"'},
    )


@router.get("/ids")
def matching_ids(
    filters: LeadFilters = Depends(),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Admin only. Ids of every lead matching the filters (up to the bulk
    limit), for "select all" on the Leads page."""
    query = filters.apply(db, admin.organization_id, admin)
    total = query.count()
    ids = [lead_id for (lead_id,) in query.with_entities(Lead.id).order_by(*filters.ordering()).limit(bulk.MAX_BULK)]
    return {"ids": ids, "total": total, "capped": total > len(ids)}


@router.post("/bulk")
def bulk_action(payload: BulkRequest, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Admin only. Assign (to a person, or automatically), move to a stage, add a
    task to, or delete a selection of leads — all or nothing."""
    if payload.action == "assign":
        _check_owner(db, payload.owner_id, admin)
    if payload.action == "delete" and not payload.confirm:
        raise HTTPException(status_code=400, detail="Deleting needs confirm: true.")
    try:
        result = bulk.run(db, admin, payload.ids, payload.action, owner_id=payload.owner_id,
                          status=payload.status, reason=payload.reason, title=payload.title, due=payload.due)
    except bulk.BulkError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    detail = {k: v for k, v in result.items() if k != "by_person"}
    if payload.action == "status":
        detail["status"] = str(payload.status)
    if payload.action == "assign":
        detail["owner_id"] = payload.owner_id
    detail["ids"] = payload.ids[:200]
    audit.record(db, admin.organization_id, f"lead.bulk_{payload.action}", actor=admin, target_type="lead",
                 summary=f"Bulk {payload.action.replace('_', ' ')}: {result['changed']} of {result['selected']} lead(s)",
                 detail=detail, commit=False)
    db.commit()
    return result


@router.post("/import")
def import_leads(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    """Admin only. Create leads from a CSV. Imported leads start as NEW: a person still qualifies them."""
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
    result = leads_service.import_rows(db, user.organization_id, rows, actor=user)
    lead_ids = result.pop("lead_ids")
    result["ignored_columns"] = ignored
    audit.record(db, user.organization_id, "lead.import", actor=user, target_type="lead",
                 summary=f"Imported {result['created']} lead(s) from a CSV of {len(rows)} row(s)",
                 detail={"rows": len(rows), "created": result["created"],
                         "skipped_duplicates": result["skipped_duplicates"], "errors": result["error_count"]})
    result["ai_scoring_queued"] = ai_jobs.auto_score(db, user.organization_id, lead_ids, "import")
    # Rows with no owner go to the least-loaded person, if automatic assignment is on.
    result["auto_assigned"] = assignment.auto_assign_new(db, user.organization_id, lead_ids)["assigned"]
    return result


@router.post("", response_model=LeadDetail, status_code=status.HTTP_201_CREATED)
def create_lead(
    payload: LeadCreate,
    allow_duplicate: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Add a lead by hand. A user's new lead is theirs; an admin may assign anyone."""
    org_id = user.organization_id
    if payload.owner_id not in (None, user.id) and not user.is_admin:
        raise HTTPException(status_code=403, detail="Only a CRM admin can assign a lead to someone else.")
    _check_owner(db, payload.owner_id, user)
    if privacy.is_suppressed(db, org_id, email=payload.email, phone=payload.phone,
                             handle=payload.handle, platform=payload.platform):
        raise HTTPException(
            status_code=422,
            detail="This person asked for their data to be erased, so they can't be added again. "
            "A CRM admin can lift the block if they have since given consent.",
        )

    if not allow_duplicate:
        duplicate = leads_service.find_duplicate(
            db, org_id, email=payload.email, handle=payload.handle, platform=payload.platform
        )
        if duplicate is not None:
            same = "email" if payload.email and duplicate.email == payload.email else "handle"
            if leads_service.can_see(user, duplicate):
                detail = {
                    "message": f"{duplicate.name or 'A lead'} is already in the CRM with the same {same}.",
                    "duplicate_id": duplicate.id,
                }
            else:
                # Say it exists, not whose it is or what it holds.
                detail = {
                    "message": f"A lead with the same {same} is already in the CRM and belongs to "
                    "someone else. Ask a CRM admin to assign it to you.",
                    "duplicate_id": None,
                }
            raise HTTPException(status_code=409, detail=detail)

    data = payload.model_dump()
    data["created_by_id"] = user.id
    if data.get("owner_id") is None and not user.is_admin:
        data["owner_id"] = user.id
    if payload.score:
        data["score_source"] = "person"  # typed in by whoever added it
    lead = leads_service.create_lead(db, org_id, data, actor_label=label(user))
    ai_jobs.auto_score(db, org_id, [lead.id], "created")
    return lead


@router.get("/{lead_id}", response_model=LeadDetail)
def get_lead(lead_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    lead = _get(db, lead_id, user)
    audit.record(db, user.organization_id, "lead.view", actor=user, target_type="lead", target_id=lead.id)
    return lead


@router.get("/{lead_id}/personal-data")
def personal_data(lead_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Admin only. Everything held about this person, as a JSON download (right of access)."""
    lead = _get(db, lead_id, admin)
    audit.record(db, admin.organization_id, "lead.personal_data_export", actor=admin,
                 target_type="lead", target_id=lead.id, summary=f"Downloaded the personal data of lead #{lead.id}")
    return JSONResponse(
        privacy.export(lead, db),
        headers={"Content-Disposition": f'attachment; filename="lead-{lead.id}-personal-data.json"'},
    )


@router.post("/{lead_id}/erase")
def erase_lead(lead_id: int, payload: EraseRequest, db: Session = Depends(get_db),
               admin: User = Depends(require_admin)):
    """Admin only. Erase a person at their request: the lead and its timeline are
    deleted, the audit log keeps that it happened and why, and (by default) they
    are blocked from being added back."""
    lead = _get(db, lead_id, admin)
    result = privacy.erase(db, lead, block=payload.block_future)
    audit.record(db, admin.organization_id, "lead.erase", actor=admin, target_type="lead", target_id=lead_id,
                 summary=f"Erased lead #{lead_id} at the person's request",
                 detail={"reason": payload.reason, "blocked": payload.block_future, **result}, commit=False)
    db.commit()
    return {"erased": True, **result}


@router.patch("/{lead_id}", response_model=LeadDetail)
def update_lead(
    lead_id: int,
    payload: LeadUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    lead = _get(db, lead_id, user)
    changes = payload.model_dump(exclude_unset=True)
    reassigned = "owner_id" in changes and changes["owner_id"] != lead.owner_id
    if reassigned:
        if not user.is_admin:
            raise HTTPException(status_code=403, detail="Only a CRM admin can assign or reassign a lead.")
        _check_owner(db, changes["owner_id"], user)
    consent = changes.pop("consent", None)
    consent_note = changes.pop("consent_note", None)
    if consent is not None or consent_note is not None:
        if privacy.set_consent(db, lead, consent or lead.consent,
                               lead.consent_note if consent_note is None else consent_note,
                               actor_label=label(user)):
            audit.record(db, user.organization_id, "lead.consent", actor=user, target_type="lead",
                         target_id=lead.id, summary=f"Consent on lead #{lead.id} set to {lead.consent}",
                         detail={"consent": lead.consent}, commit=False)
    if reassigned:
        audit.record(db, user.organization_id, "lead.assign", actor=user, target_type="lead", target_id=lead.id,
                     summary=f"Assigned lead #{lead.id}",
                     detail={"from": lead.owner_id, "to": changes["owner_id"]}, commit=False)
    return leads_service.update_lead(db, lead, changes, actor_label=label(user))


@router.post("/{lead_id}/status", response_model=LeadDetail)
def change_status(
    lead_id: int,
    payload: StatusRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Qualify, disqualify or move a lead along. Always attributed to a person."""
    lead = _get(db, lead_id, user)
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
    user: User = Depends(get_current_user),
):
    """Add a note, call, email or meeting to the lead's timeline."""
    lead = _get(db, lead_id, user)
    lead = leads_service.add_activity(db, lead, payload.kind, payload.body, actor_label=label(user))
    # New evidence: re-score in the background (AI-1).
    ai_jobs.auto_score(db, user.organization_id, [lead.id], "activity")
    return lead


@router.delete("/{lead_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_lead(lead_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Admin only. Users close a lead as lost or disqualified instead.

    For a person's request to be forgotten, use /erase: it records why and can
    block them from being added back."""
    lead = _get(db, lead_id, admin)
    db.delete(lead)
    audit.record(db, admin.organization_id, "lead.delete", actor=admin, target_type="lead", target_id=lead_id,
                 summary=f"Deleted lead #{lead_id}", detail={"status": lead.status}, commit=False)
    db.commit()

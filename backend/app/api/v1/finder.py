"""The Lead Finder: saved company searches (admins) and the prospects they find (everyone)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_admin
from app.core.config import settings
from app.db.session import get_db
from app.models.discovery import Prospect, ProspectSearch
from app.models.org import User
from app.services import audit
from app.services.finder import osm, runs, web_search

router = APIRouter(prefix="/finder", tags=["lead finder"])

ProspectStatus = Literal["new", "accepted", "dismissed", "in_crm", "blocked"]


# ------------------------------------------------------------------ schemas
class SearchIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=64)
    tags: list[str] = Field(default_factory=list, max_length=10)
    area: str = Field(min_length=2, max_length=200)
    keywords: str = Field(default="", max_length=300)
    fit_profile: str = Field(default="", max_length=2000)
    max_results: int = Field(default=100, ge=1, le=1000)

    @field_validator("name", "area", "keywords", "fit_profile", "category")
    @classmethod
    def _trim(cls, v: str) -> str:
        return v.strip()


class SearchPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    tags: list[str] | None = Field(default=None, max_length=10)
    area: str | None = Field(default=None, min_length=2, max_length=200)
    keywords: str | None = Field(default=None, max_length=300)
    fit_profile: str | None = Field(default=None, max_length=2000)
    max_results: int | None = Field(default=None, ge=1, le=1000)


class SearchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    category: str
    category_label: str = ""
    tags: list[str]
    area: str
    keywords: str
    fit_profile: str
    max_results: int
    created_by_label: str
    created_at: datetime
    run_status: str
    run_started_at: datetime | None
    run_finished_at: datetime | None
    run_by_label: str
    run_error: str
    run_counts: dict
    waiting: int = 0


class ProspectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    search_id: int | None
    source_url: str
    name: str
    category: str
    address: str
    city: str
    website: str
    email: str
    phone: str
    website_status: str
    website_source: str
    web_searched: bool
    about: str
    fit_score: float | None
    fit_reason: str
    industry: str
    status: str
    lead_id: int | None
    decided_by_label: str
    decided_at: datetime | None
    dismiss_reason: str
    created_at: datetime


class ProspectPage(BaseModel):
    items: list[ProspectOut]
    total: int
    limit: int
    offset: int
    counts: dict[str, int]
    #: Prospects still waiting for the AI's rating.
    rating_pending: int


class Ids(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


class DismissIn(Ids):
    reason: str = Field(default="", max_length=300)


# ------------------------------------------------------------------ helpers
def _label(search: ProspectSearch) -> str:
    try:
        return osm.category_tags(search.category, search.tags or [])[0]
    except ValueError:
        return search.category


def _out(db: Session, search: ProspectSearch) -> SearchOut:
    out = SearchOut.model_validate(search)
    out.category_label = _label(search)
    out.waiting = db.query(Prospect.id).filter(Prospect.search_id == search.id, Prospect.status == "new").count()
    return out


def _search(db: Session, search_id: int, user: User) -> ProspectSearch:
    search = db.get(ProspectSearch, search_id)
    if search is None or search.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="Search not found")
    return search


def _check(category: str, tags: list[str]) -> None:
    try:
        osm.category_tags(category, tags)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ------------------------------------------------------------------ routes
@router.get("/options")
def options(user: User = Depends(get_current_user)):
    """What a search can look for, and whether the finder is on."""
    return {
        "enabled": runs.enabled(),
        "fetch_websites": settings.DISCOVERY_FETCH_WEBSITES,
        "web_search": web_search.enabled(),
        "max_results": settings.DISCOVERY_MAX_RESULTS,
        "attribution": osm.ATTRIBUTION,
        "categories": [{"key": k, "label": c.label} for k, c in osm.CATEGORIES.items()]
        + [{"key": osm.CUSTOM, "label": "Custom OpenStreetMap tags"}],
    }


@router.get("/searches", response_model=list[SearchOut])
def list_searches(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (db.query(ProspectSearch).filter(ProspectSearch.organization_id == user.organization_id)
            .order_by(ProspectSearch.id.desc()).all())
    return [_out(db, s) for s in rows]


@router.post("/searches", response_model=SearchOut, status_code=status.HTTP_201_CREATED)
def create_search(body: SearchIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    _check(body.category, body.tags)
    search = ProspectSearch(organization_id=admin.organization_id, created_by_label=admin.label,
                            run_counts={}, **body.model_dump())
    db.add(search)
    db.commit()
    audit.record(db, admin.organization_id, "finder.search_created", actor=admin, target_type="prospect_search",
                 target_id=search.id, summary=f"Lead Finder search added: {search.name}",
                 detail={"category": search.category, "area": search.area})
    return _out(db, search)


@router.patch("/searches/{search_id}", response_model=SearchOut)
def update_search(search_id: int, body: SearchPatch, db: Session = Depends(get_db),
                  admin: User = Depends(require_admin)):
    search = _search(db, search_id, admin)
    changes = body.model_dump(exclude_unset=True)
    _check(changes.get("category", search.category), changes.get("tags", search.tags or []))
    for field, value in changes.items():
        if value is not None:
            setattr(search, field, value.strip() if isinstance(value, str) else value)
    db.commit()
    audit.record(db, admin.organization_id, "finder.search_updated", actor=admin, target_type="prospect_search",
                 target_id=search.id, summary=f"Lead Finder search changed: {search.name}",
                 detail={"fields": sorted(changes)})
    return _out(db, search)


@router.delete("/searches/{search_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_search(search_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Removes the search and the prospects still waiting from it. Accepted and
    dismissed ones stay, so they are never shown again."""
    search = _search(db, search_id, admin)
    if search.run_status == "running" and not runs._stale(search):
        raise HTTPException(status_code=409, detail="This search is running. Wait for it to finish.")
    removed = (db.query(Prospect).filter(Prospect.search_id == search.id, Prospect.status == "new")
               .delete(synchronize_session=False))
    name = search.name
    db.delete(search)
    db.commit()
    audit.record(db, admin.organization_id, "finder.search_deleted", actor=admin, target_type="prospect_search",
                 target_id=search_id, summary=f"Lead Finder search removed: {name}",
                 detail={"waiting_prospects_removed": removed})


@router.post("/searches/{search_id}/run", response_model=SearchOut, status_code=status.HTTP_202_ACCEPTED)
def run_search(search_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    search = _search(db, search_id, admin)
    try:
        runs.start(db, search, admin)
    except runs.FinderError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.refresh(search)
    return _out(db, search)


@router.get("/prospects", response_model=ProspectPage)
def list_prospects(
    status_: ProspectStatus = Query("new", alias="status"),
    search_id: int | None = None,
    q: str = Query("", max_length=200),
    min_fit: float | None = Query(None, ge=0, le=100),
    contact: bool = False,
    sort: Literal["fit", "name", "found"] = "fit",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    base = db.query(Prospect).filter(Prospect.organization_id == user.organization_id)
    if search_id is not None:
        base = base.filter(Prospect.search_id == search_id)
    query = base.filter(Prospect.status == status_)
    if q.strip():
        like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.filter(or_(*(col.ilike(like, escape="\\") for col in (
            Prospect.name, Prospect.city, Prospect.category, Prospect.industry, Prospect.address))))
    if min_fit is not None:
        query = query.filter(Prospect.fit_score >= min_fit)
    if contact:
        query = query.filter(or_(Prospect.email != "", Prospect.phone != ""))
    order = {
        "fit": (Prospect.fit_score.is_(None), Prospect.fit_score.desc(), Prospect.id),
        "name": (Prospect.name, Prospect.id),
        "found": (Prospect.id.desc(),),
    }[sort]
    total = query.count()
    items = query.order_by(*order).offset(offset).limit(limit).all()
    pending = base.filter(Prospect.status == "new", Prospect.fit_scored_at.is_(None)).count()
    return ProspectPage(items=items, total=total, limit=limit, offset=offset,
                        counts=runs.status_counts(db, user.organization_id, search_id), rating_pending=pending)


@router.post("/prospects/accept")
def accept(body: Ids, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    result = runs.accept(db, user, body.ids)
    return result


@router.post("/prospects/dismiss")
def dismiss(body: DismissIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return runs.dismiss(db, user, body.ids, body.reason)


@router.post("/prospects/restore")
def restore(body: Ids, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return runs.restore(db, user, body.ids)


@router.post("/prospects/rate")
def rate(body: Ids, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Ask the AI to rate these prospects (again), e.g. after changing the search's profile."""
    ids = [p.id for p in db.query(Prospect.id).filter(
        Prospect.organization_id == admin.organization_id, Prospect.id.in_(body.ids), Prospect.status == "new")]
    return {"queued": runs.queue_fit(db, admin.organization_id, ids, trigger="requested")}

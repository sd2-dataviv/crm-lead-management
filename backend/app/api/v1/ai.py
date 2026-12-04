"""The AI assistant: scoring, summaries, drafted follow-ups, plain-English
search, duplicates, calibration and win/loss themes.

Model work runs as background jobs (see app/ai/jobs.py): a POST answers at once
with a queued job, and the browser polls GET /ai/jobs/{id}. The rule holds
throughout: the AI scores and suggests; a person decides and sends.
"""

from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.ai import calibration, duplicates, llm
from app.ai import jobs as ai_jobs
from app.ai.tasks import CHANNELS, LANGUAGES, latest_activity_at
from app.api.deps import get_current_user, require_admin
from app.api.v1.leads import _get as get_visible_lead
from app.core.config import settings
from app.core.ratelimit import RateLimiter
from app.db.base import utcnow
from app.db.session import get_db
from app.models.ai import AIJob
from app.models.enums import ActivityKind
from app.models.lead import Lead
from app.models.org import Organization, User
from app.schemas.lead import LeadDetail
from app.services import audit, leads_service
from app.services.identity import label

router = APIRouter(tags=["ai"])

#: Requests a person can make per minute (drafts, summaries, questions...).
requests_per_user = RateLimiter(limit=20, window_seconds=60)


# ------------------------------------------------------------------- schemas
class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    kind: str
    status: str
    trigger: str
    lead_id: int | None
    params: dict[str, Any]
    requested_by_label: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    attempts: int
    error: str
    model: str
    prompt_version: str
    input_hash: str
    output: dict[str, Any]
    tokens_in: int
    tokens_out: int
    duration_ms: int
    review: str
    reviewed_by_label: str
    reviewed_at: datetime | None


class AskIn(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


class DraftIn(BaseModel):
    channel: Literal["email", "whatsapp"] = "email"
    goal: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""
    language: str = Field("auto", max_length=40)


class ReviewIn(BaseModel):
    action: Literal["sent", "discarded"]
    #: The text as finally sent, after the person's edits.
    subject: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    body: Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)] = ""


class MergeIn(BaseModel):
    other_id: int = Field(ge=1)


class AISettingsUpdate(BaseModel):
    enabled: bool | None = None
    auto_score: bool | None = None
    daily_limit: Annotated[int, Field(ge=0, le=100_000)] | None = None
    reset_daily_limit: bool = False


# ------------------------------------------------------------------- helpers
def _org(db: Session, user: User) -> Organization:
    return db.get(Organization, user.organization_id)


def _queue(db: Session, org: Organization, kind: str, user: User, *, lead: Lead | None = None,
           params: dict | None = None, dedupe: bool = False) -> AIJob:
    """A person's request: rate-limited, refused with a reason when AI is off or the limit is reached."""
    if wait := requests_per_user.hit(f"user:{user.id}"):
        raise HTTPException(status_code=429, detail=f"Too many AI requests. Try again in {wait} s.",
                            headers={"Retry-After": str(wait)})
    try:
        return ai_jobs.enqueue(db, org, kind, lead=lead, params=params, trigger="requested", user=user, dedupe=dedupe)
    except ai_jobs.AIUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _can_view(db: Session, user: User, job: AIJob) -> bool:
    if job.organization_id != user.organization_id:
        return False
    if user.is_admin:
        return True
    if job.lead_id is not None:
        lead = db.get(Lead, job.lead_id)
        return lead is not None and leads_service.can_see(user, lead)
    return job.requested_by_id == user.id


def _job(db: Session, job_id: int, user: User) -> AIJob:
    job = db.get(AIJob, job_id)
    if job is None or not _can_view(db, user, job):
        raise HTTPException(status_code=404, detail="AI job not found.")
    return job


def _brief(lead: Lead) -> dict:
    return {"id": lead.id, "name": lead.name, "email": lead.email, "phone": lead.phone, "company": lead.company,
            "handle": lead.handle, "platform": lead.platform, "status": lead.status, "score": lead.score,
            "owner_name": lead.owner_name, "created_at": lead.created_at}


# -------------------------------------------------------------- for everyone
@router.get("/ai/status")
def ai_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """What the assistant can do right now; the UI hides AI buttons when it is off."""
    org = _org(db, user)
    on = ai_jobs.enabled(org)
    return {
        "enabled": on,
        "auto_score": bool(on and org.ai_auto_score),
        "model": llm.client().model,
        "server": llm.cached_status() if on else None,
        "queue": ai_jobs.queue_depth(db, org.id) if on else 0,
        "used_today": ai_jobs.used_today(db, org.id),
        "daily_limit": ai_jobs.daily_limit(org),
        "languages": list(LANGUAGES),
        "channels": list(CHANNELS),
    }


@router.get("/ai/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _job(db, job_id, user)


@router.post("/ai/ask", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def ask(payload: AskIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """A question about the pipeline, answered as lead-list filters (AI-6). Poll the job."""
    return _queue(db, _org(db, user), "ask", user, params={"question": payload.question})


@router.post("/ai/jobs/{job_id}/review", response_model=JobOut)
def review_draft(job_id: int, payload: ReviewIn, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    """A person sent a draft (from their own email or WhatsApp) or threw it away.

    "sent" puts the final text on the lead's timeline; the CRM itself never
    sends anything.
    """
    job = _job(db, job_id, user)
    if job.kind != "draft" or job.status != "done":
        raise HTTPException(status_code=400, detail="Only a finished draft can be marked sent or discarded.")
    if job.review:
        raise HTTPException(status_code=409, detail=f"This draft was already marked {job.review}.")
    lead = get_visible_lead(db, job.lead_id, user)
    if payload.action == "sent":
        if lead.consent == "withdrawn":
            raise HTTPException(status_code=409, detail="This person withdrew consent to be contacted.")
        body = payload.body or job.output.get("body", "")
        if not body.strip():
            raise HTTPException(status_code=400, detail="There is no message text to record.")
        channel = job.output.get("channel", "email")
        subject = payload.subject or job.output.get("subject", "")
        text = (f"Sent by email. Subject: {subject}\n\n{body}" if channel == "email" and subject
                else f"Sent by {'WhatsApp' if channel == 'whatsapp' else 'email'}.\n\n{body}")
        edited = body.strip() != job.output.get("body", "").strip() or subject.strip() != job.output.get("subject", "").strip()
        leads_service.log(db, lead, ActivityKind.MESSAGE if channel == "whatsapp" else ActivityKind.EMAIL, text,
                          actor_label=label(user), meta={"ai_job_id": job.id, "edited": edited})
        lead.last_contacted_at = utcnow()
    job.review, job.reviewed_by_label, job.reviewed_at = payload.action, label(user), utcnow()
    db.commit()
    if payload.action == "sent":
        ai_jobs.auto_score(db, user.organization_id, [lead.id], "activity")
    return job


# ------------------------------------------------------------------ per lead
@router.get("/leads/{lead_id}/ai")
def lead_ai(lead_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """The assistant's latest work on a lead: score, summary, open drafts, jobs still running."""
    lead = get_visible_lead(db, lead_id, user)
    jobs = db.query(AIJob).filter(AIJob.lead_id == lead.id)

    def latest(kind: str) -> AIJob | None:
        return jobs.filter(AIJob.kind == kind, AIJob.status == "done").order_by(AIJob.id.desc()).first()

    summary = latest("summary")
    changed = latest_activity_at(db, lead.id)
    drafts = (jobs.filter(AIJob.kind == "draft", AIJob.status == "done", AIJob.review == "")
              .order_by(AIJob.id.desc()).limit(3).all())
    pending = jobs.filter(AIJob.status.in_(("queued", "running"))).order_by(AIJob.id).all()
    out = lambda j: JobOut.model_validate(j) if j else None  # noqa: E731
    return {
        "enabled": ai_jobs.enabled(_org(db, user)),
        "score": out(latest("score")),
        "summary": out(summary),
        "summary_stale": bool(summary and changed and changed > summary.created_at),
        "drafts": [out(d) for d in drafts],
        "pending": [out(p) for p in pending],
        "can_draft": lead.consent != "withdrawn",
    }


@router.post("/leads/{lead_id}/ai/score", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def rescore(lead_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Score (again) now. Replaces a score a person set: that is the point of asking."""
    lead = get_visible_lead(db, lead_id, user)
    return _queue(db, _org(db, user), "score", user, lead=lead, dedupe=True)


@router.post("/leads/{lead_id}/ai/summary", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def summarise(lead_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    lead = get_visible_lead(db, lead_id, user)
    return _queue(db, _org(db, user), "summary", user, lead=lead, dedupe=True)


@router.post("/leads/{lead_id}/ai/draft", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def draft(lead_id: int, payload: DraftIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Draft a follow-up for a person to review and send themselves (AI-4)."""
    lead = get_visible_lead(db, lead_id, user)
    if lead.consent == "withdrawn":
        raise HTTPException(status_code=409, detail="This person withdrew consent to be contacted: no follow-ups.")
    if payload.language not in LANGUAGES:
        raise HTTPException(status_code=400, detail="language: not one of the supported languages.")
    return _queue(db, _org(db, user), "draft", user, lead=lead, params=payload.model_dump())


@router.get("/leads/{lead_id}/duplicates")
def lead_duplicates(lead_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Leads that are probably the same person (AI-7), among those you can see."""
    lead = get_visible_lead(db, lead_id, user)
    pool = leads_service.scoped(db.query(Lead), user.organization_id, user)
    return [{"lead": _brief(c["lead"]), "confidence": c["confidence"], "reasons": c["reasons"]}
            for c in duplicates.candidates_for(db, lead, pool)]


@router.post("/leads/{lead_id}/merge", response_model=LeadDetail)
def merge(lead_id: int, payload: MergeIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Admin only. Fold another lead (a duplicate) into this one; the other is deleted."""
    keep = get_visible_lead(db, lead_id, admin)
    if payload.other_id == keep.id:
        raise HTTPException(status_code=400, detail="A lead cannot be merged with itself.")
    other = get_visible_lead(db, payload.other_id, admin)
    result = leads_service.merge_leads(db, keep, other, actor_label=label(admin))
    audit.record(db, admin.organization_id, "lead.merge", actor=admin, target_type="lead", target_id=keep.id,
                 summary=f"Merged lead #{payload.other_id} into lead #{keep.id}",
                 detail={"merged_lead_id": payload.other_id, **result}, commit=False)
    db.commit()
    ai_jobs.auto_score(db, admin.organization_id, [keep.id], "activity")
    return db.get(Lead, keep.id)


# --------------------------------------------------------------- admin only
def _settings_out(db: Session, org: Organization) -> dict:
    week = (db.query(AIJob.kind, AIJob.status, func.count(AIJob.id), func.avg(AIJob.duration_ms),
                     func.sum(AIJob.tokens_in), func.sum(AIJob.tokens_out))
            .filter(AIJob.organization_id == org.id, AIJob.created_at >= utcnow() - timedelta(days=7))
            .group_by(AIJob.kind, AIJob.status).all())
    by_kind: dict[str, dict] = {}
    for kind, state, count, avg_ms, t_in, t_out in week:
        k = by_kind.setdefault(kind, {"done": 0, "failed": 0, "skipped": 0, "queued": 0, "running": 0,
                                      "avg_ms": None, "tokens_in": 0, "tokens_out": 0})
        k[state] = int(count)
        if state == "done":
            k["avg_ms"] = round(float(avg_ms or 0))
        k["tokens_in"] += int(t_in or 0)
        k["tokens_out"] += int(t_out or 0)
    unscored = db.query(func.count(Lead.id)).filter(Lead.organization_id == org.id, Lead.score_source == "").scalar()
    return {
        "enabled": org.ai_enabled,
        "enabled_globally": settings.AI_ENABLED,
        "auto_score": org.ai_auto_score,
        "daily_limit": ai_jobs.daily_limit(org),
        "daily_limit_default": settings.AI_DAILY_JOB_LIMIT,
        "daily_limit_overridden": org.ai_daily_limit is not None,
        "used_today": ai_jobs.used_today(db, org.id),
        "queue": ai_jobs.queue_depth(db, org.id),
        "paused": ai_jobs.paused(),
        "model": llm.client().model,
        "server_url": settings.LLM_BASE_URL,
        "reasoning": settings.LLM_REASONING,
        "server": llm.cached_status() if settings.AI_ENABLED else None,
        "last_7_days": by_kind,
        "unscored_leads": int(unscored or 0),
    }


@router.get("/ai/settings")
def get_ai_settings(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    return _settings_out(db, _org(db, admin))


@router.patch("/ai/settings")
def update_ai_settings(payload: AISettingsUpdate, db: Session = Depends(get_db),
                       admin: User = Depends(require_admin)):
    org = _org(db, admin)
    changes = {}
    for field, attr in (("enabled", "ai_enabled"), ("auto_score", "ai_auto_score")):
        value = getattr(payload, field)
        if value is not None and value != getattr(org, attr):
            changes[field] = {"from": getattr(org, attr), "to": value}
            setattr(org, attr, value)
    if payload.reset_daily_limit:
        if org.ai_daily_limit is not None:
            changes["daily_limit"] = {"from": org.ai_daily_limit, "to": None}
            org.ai_daily_limit = None
    elif payload.daily_limit is not None and payload.daily_limit != org.ai_daily_limit:
        changes["daily_limit"] = {"from": org.ai_daily_limit, "to": payload.daily_limit}
        org.ai_daily_limit = payload.daily_limit
    if changes:
        audit.record(db, org.id, "ai.settings", actor=admin, target_type="settings",
                     summary="Changed AI " + ", ".join(k.replace("_", " ") for k in changes), detail=changes,
                     commit=False)
    db.commit()
    return _settings_out(db, org)


@router.post("/ai/backlog")
def score_backlog(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Queue AI scoring for every lead whose score came from a sender or an import."""
    org = _org(db, admin)
    if not ai_jobs.enabled(org):
        raise HTTPException(status_code=409, detail="The AI assistant is switched off.")
    ids = [i for (i,) in db.query(Lead.id).filter(Lead.organization_id == org.id, Lead.score_source == "")
           .order_by(Lead.id.desc())]
    queued = 0
    for lead in db.query(Lead).filter(Lead.id.in_(ids)).order_by(Lead.id.desc()) if ids else []:
        try:
            ai_jobs.enqueue(db, org, "score", lead=lead, trigger="backlog", user=admin, dedupe=True)
            queued += 1
        except ai_jobs.AIUnavailable:
            break
    audit.record(db, org.id, "ai.backlog", actor=admin, target_type="lead",
                 summary=f"Queued AI scoring for {queued} lead(s)", detail={"queued": queued, "unscored": len(ids)})
    return {"queued": queued, "unscored": len(ids), "left": len(ids) - queued}


@router.get("/ai/jobs", response_model=list[JobOut])
def list_jobs(kind: str | None = Query(None, max_length=32), job_status: str | None = Query(None, alias="status"),
              limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db),
              admin: User = Depends(require_admin)):
    """Recent AI jobs with their model, prompt version and timing (AI-11)."""
    q = db.query(AIJob).filter(AIJob.organization_id == admin.organization_id)
    if kind:
        q = q.filter(AIJob.kind == kind)
    if job_status:
        q = q.filter(AIJob.status == job_status)
    return q.order_by(AIJob.id.desc()).limit(limit).all()


@router.get("/ai/calibration")
def get_calibration(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """How well the score predicts people's decisions, and a threshold suggestion (AI-2)."""
    threshold = leads_service.promote_threshold(db, admin.organization_id)
    return calibration.report(db, admin.organization_id, threshold)


@router.post("/ai/themes", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def run_themes(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Find win/loss themes in the reasons people gave (AI-9). Poll the job."""
    return _queue(db, _org(db, admin), "themes", admin, dedupe=True)


@router.get("/ai/themes")
def latest_themes(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    q = db.query(AIJob).filter(AIJob.organization_id == admin.organization_id, AIJob.kind == "themes")
    done = q.filter(AIJob.status == "done").order_by(AIJob.id.desc()).first()
    pending = q.filter(AIJob.status.in_(("queued", "running"))).order_by(AIJob.id.desc()).first()
    return {"latest": JobOut.model_validate(done) if done else None,
            "pending": JobOut.model_validate(pending) if pending else None}


@router.get("/ai/duplicates")
def all_duplicates(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db),
                   admin: User = Depends(require_admin)):
    """Likely duplicate pairs across all leads, most confident first (AI-7)."""
    pool = db.query(Lead).filter(Lead.organization_id == admin.organization_id)
    return [{"keep": _brief(p["keep"]), "other": _brief(p["other"]), "confidence": p["confidence"],
             "reasons": p["reasons"]} for p in duplicates.all_pairs(pool, limit)]

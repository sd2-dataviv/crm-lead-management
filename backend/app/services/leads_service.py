"""
Lead capture, qualification and funnel reporting.

The one rule worth stating: **the AI scores, a human qualifies.** `score` is a
machine's read on intent and moves freely; `status` only changes when somebody
decides, and the activity trail records who. Letting a score auto-qualify would
mean the funnel silently fills with whatever a model felt optimistic about.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import utcnow
from app.models.enums import (
    CONTACT_KINDS,
    OPEN_STATUSES,
    REASON_REQUIRED,
    ActivityKind,
    LeadSource,
    LeadStatus,
)
from app.models.lead import Lead, LeadActivity
from app.schemas.lead import IntakeItem, LeadCreate

logger = logging.getLogger(__name__)

#: Columns a PATCH may set to NULL; everything else treats null as "leave alone".
NULLABLE_FIELDS = {"value_estimate", "next_action_due"}

FIELD_LABELS = {
    "next_action": "next action",
    "next_action_due": "due date",
    "value_estimate": "estimated value",
}


# ------------------------------------------------------------------ timeline
def log(
    db: Session,
    lead: Lead,
    kind: str,
    body: str,
    *,
    actor_label: str = "system",
    meta: dict | None = None,
    at: datetime | None = None,
    external_ref: str | None = None,
) -> LeadActivity:
    """Append to a lead's timeline. The lead must already have an id."""
    entry = LeadActivity(
        organization_id=lead.organization_id,
        lead_id=lead.id,
        kind=kind,
        body=body,
        actor_label=actor_label,
        meta=meta or {},
        external_ref=external_ref,
        occurred_at=at or utcnow(),
    )
    db.add(entry)
    return entry


def _saved(db: Session, lead: Lead) -> Lead:
    """Commit, then expire so the response re-reads the row and its timeline."""
    db.commit()
    db.expire(lead)
    return lead


# ---------------------------------------------------------------- duplicates
def find_duplicate(
    db: Session, organization_id: int, *, email: str = "", handle: str = "", platform: str = ""
) -> Lead | None:
    """The existing lead for this person, if we can tell it is the same one.

    Email is the strongest signal. A handle only identifies someone within a
    platform — "@sam" on Instagram and on LinkedIn are different people.
    """
    base = db.query(Lead).filter(Lead.organization_id == organization_id)
    if email:
        found = base.filter(func.lower(Lead.email) == email.lower()).order_by(Lead.id).first()
        if found:
            return found
    if handle and platform:
        return (
            base.filter(func.lower(Lead.handle) == handle.lower(), Lead.platform == platform)
            .order_by(Lead.id)
            .first()
        )
    return None


# -------------------------------------------------------------------- writes
def create_lead(
    db: Session,
    organization_id: int,
    data: dict,
    *,
    actor_label: str,
    origin: str = "Lead added by hand.",
    commit: bool = True,
) -> Lead:
    lead = Lead(organization_id=organization_id, status=LeadStatus.NEW, **data)
    db.add(lead)
    db.flush()
    log(db, lead, ActivityKind.CREATED, origin, actor_label=actor_label,
        meta={"source": lead.source})
    return _saved(db, lead) if commit else lead


def update_lead(db: Session, lead: Lead, changes: dict, *, actor_label: str) -> Lead:
    changed: list[str] = []
    for field, value in changes.items():
        if value is None and field not in NULLABLE_FIELDS:
            continue
        if getattr(lead, field) != value:
            setattr(lead, field, value)
            changed.append(field)

    if changed:
        parts = []
        if "owner" in changed:
            parts.append(f"Assigned to {lead.owner}." if lead.owner else "Unassigned.")
        rest = [FIELD_LABELS.get(f, f) for f in changed if f != "owner"]
        if rest:
            parts.append(f"Updated {', '.join(rest)}.")
        log(db, lead, ActivityKind.UPDATED, " ".join(parts), actor_label=actor_label,
            meta={"fields": changed})
    return _saved(db, lead)


def set_status(
    db: Session, lead: Lead, status: str, *, actor_label: str, reason: str = ""
) -> Lead:
    """Move a lead to another stage. Always attributed to a person."""
    if status not in set(LeadStatus):
        raise ValueError(f"'{status}' is not a lead status.")
    reason = reason.strip()
    if status in REASON_REQUIRED and not reason:
        # The reason is what makes the funnel reviewable later: "lost" on its
        # own teaches nobody anything.
        raise ValueError(f"A reason is required to mark a lead {status}.")

    previous = lead.status
    if status == previous:
        return lead

    now = utcnow()
    lead.status = status

    if status in {LeadStatus.QUALIFIED, LeadStatus.DISQUALIFIED}:
        lead.qualified_by = actor_label
        lead.qualified_at = now
    elif status == LeadStatus.NEW:
        # Sent back for review: the earlier judgement no longer stands.
        lead.qualified_by = ""
        lead.qualified_at = None
    elif not lead.qualified_by:
        # Moved straight past "qualified" — that move was itself the judgement.
        lead.qualified_by = actor_label
        lead.qualified_at = now

    lead.disqualified_reason = reason if status == LeadStatus.DISQUALIFIED else ""
    lead.lost_reason = reason if status == LeadStatus.LOST else ""
    if status == LeadStatus.CONTACTED:
        lead.last_contacted_at = now
    lead.converted_at = now if status == LeadStatus.CONVERTED else None

    body = f"Moved from {previous} to {status}."
    if reason:
        body += f" Reason: {reason}"
    log(db, lead, ActivityKind.STATUS, body, actor_label=actor_label,
        meta={"from": previous, "to": status, "reason": reason})
    return _saved(db, lead)


def add_activity(db: Session, lead: Lead, kind: str, body: str, *, actor_label: str) -> Lead:
    entry = log(db, lead, kind, body, actor_label=actor_label)
    if kind in CONTACT_KINDS:
        lead.last_contacted_at = entry.occurred_at
    return _saved(db, lead)


# -------------------------------------------------------------------- intake
def _interest_from(item: IntakeItem) -> str:
    if item.interest:
        return item.interest
    for key in ("intent", "topic", "interest", "summary"):
        value = item.analysis.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:300]
    return item.message[:300]


def intake(
    db: Session, organization_id: int, items: list[IntakeItem], *, actor_label: str = "intake"
) -> dict:
    """Turn qualifying inbound signals into leads.

    Idempotent per `external_ref`, so the sender can safely re-push everything
    it has. A second message from someone already in the funnel is attached to
    their existing lead rather than fragmenting them into two.
    """
    # A ref is "seen" whether it created a lead or was merged into one.
    seen = {
        row[0]
        for model in (Lead, LeadActivity)
        for row in db.query(model.external_ref).filter(
            model.organization_id == organization_id, model.external_ref.isnot(None)
        )
    }
    result = {"created": 0, "merged": 0, "already_imported": 0, "below_threshold": 0}

    for item in items:
        ref = item.external_ref or None
        if ref and ref in seen:
            result["already_imported"] += 1
            continue
        if item.category.lower() != "lead" and item.score < settings.PROMOTE_THRESHOLD:
            result["below_threshold"] += 1
            continue

        when = item.received_at.replace(tzinfo=None) if item.received_at else utcnow()
        duplicate = find_duplicate(
            db, organization_id, email=item.email, handle=item.handle, platform=item.platform
        )
        if duplicate is not None:
            if item.score > duplicate.score:
                duplicate.score = item.score
                duplicate.score_reason = item.score_reason or duplicate.score_reason
            # Fill blanks only — never overwrite what a person may have corrected.
            for field in ("email", "phone", "company", "location"):
                if not getattr(duplicate, field) and getattr(item, field):
                    setattr(duplicate, field, getattr(item, field))
            log(db, duplicate, ActivityKind.MERGED,
                f"New {item.kind} from the same person: {item.message[:500]}".strip(),
                actor_label=actor_label, meta={"score": item.score}, at=when, external_ref=ref)
            result["merged"] += 1
        else:
            lead = Lead(
                organization_id=organization_id,
                external_ref=ref,
                name=item.name or item.handle or item.email or "Unknown",
                handle=item.handle,
                email=item.email,
                phone=item.phone,
                company=item.company,
                location=item.location,
                platform=item.platform,
                source=LeadSource(item.kind),
                message=item.message,
                interest=_interest_from(item),
                status=LeadStatus.NEW,
                score=item.score,
                score_reason=item.score_reason,
                ai_analysis=item.analysis,
            )
            db.add(lead)
            # Flush so the next item in this batch can find this lead as its duplicate.
            db.flush()
            log(db, lead, ActivityKind.CREATED, f"Captured from {item.platform or item.kind}.",
                actor_label=actor_label, meta={"source": lead.source, "external_ref": ref}, at=when)
            result["created"] += 1
        if ref:
            seen.add(ref)

    db.commit()
    return result


# -------------------------------------------------------------------- import
def import_rows(
    db: Session, organization_id: int, rows: list[dict], *, actor_label: str
) -> dict:
    """Create leads from parsed spreadsheet rows. Bad rows are reported, not fatal."""
    created = duplicates = 0
    errors: list[dict] = []

    for number, row in enumerate(rows, start=2):  # row 1 is the header
        if not any(str(v).strip() for v in row.values()):
            continue
        data = dict(row)
        data.setdefault("source", LeadSource.IMPORT)
        if not data.get("name"):
            data["name"] = data.get("email") or data.get("handle") or ""
        try:
            payload = LeadCreate(**data)
        except ValidationError as exc:
            first = exc.errors()[0]
            field = ".".join(str(p) for p in first["loc"]) or "row"
            errors.append({"row": number, "error": f"{field}: {first['msg']}"})
            continue

        if find_duplicate(db, organization_id, email=payload.email,
                          handle=payload.handle, platform=payload.platform):
            duplicates += 1
            continue
        create_lead(db, organization_id, payload.model_dump(), actor_label=actor_label,
                    origin="Imported from a spreadsheet.", commit=False)
        created += 1

    db.commit()
    return {"created": created, "skipped_duplicates": duplicates, "errors": errors[:50],
            "error_count": len(errors)}


# ----------------------------------------------------------------- reporting
def summary(db: Session, organization_id: int, today: date | None = None) -> dict:
    """Funnel counts plus the numbers a sales lead actually asks for."""
    today = today or date.today()
    scoped = Lead.organization_id == organization_id

    def grouped(column) -> dict[str, int]:
        rows = db.query(column, func.count(Lead.id)).filter(scoped).group_by(column).all()
        return {key: int(count) for key, count in rows}

    by_status = grouped(Lead.status)
    total = sum(by_status.values())
    count = lambda status: by_status.get(status, 0)  # noqa: E731

    new, qualified, contacted = count(LeadStatus.NEW), count(LeadStatus.QUALIFIED), count(LeadStatus.CONTACTED)
    converted, disqualified, lost = count(LeadStatus.CONVERTED), count(LeadStatus.DISQUALIFIED), count(LeadStatus.LOST)

    # A lead in any stage past NEW has been reviewed; all but the disqualified
    # ones passed that review, wherever they have moved on to since.
    reviewed = total - new
    passed_review = reviewed - disqualified

    def value_of(statuses) -> float:
        amount = (
            db.query(func.coalesce(func.sum(Lead.value_estimate), 0.0))
            .filter(scoped, Lead.status.in_(list(statuses)))
            .scalar()
        )
        return round(float(amount or 0.0), 2)

    open_leads = db.query(func.count(Lead.id)).filter(scoped, Lead.status.in_(list(OPEN_STATUSES)))
    average_score = db.query(func.coalesce(func.avg(Lead.score), 0.0)).filter(scoped).scalar() or 0.0

    by_owner = grouped(Lead.owner)

    return {
        "total": total,
        "by_status": by_status,
        "by_platform": grouped(Lead.platform),
        "by_source": grouped(Lead.source),
        "by_owner": by_owner,
        "new": new,
        "qualified": qualified,
        "contacted": contacted,
        "converted": converted,
        "disqualified": disqualified,
        "lost": lost,
        # Rates are only meaningful once something has been decided; reporting
        # 0% when nothing has been reviewed reads as failure rather than "not yet".
        "qualification_rate": round(passed_review / reviewed * 100, 1) if reviewed else None,
        "conversion_rate": round(converted / passed_review * 100, 1) if passed_review else None,
        "open_pipeline_value": value_of(OPEN_STATUSES),
        "won_value": value_of([LeadStatus.CONVERTED]),
        "average_score": round(float(average_score), 1),
        "followups_overdue": int(open_leads.filter(Lead.next_action_due < today).scalar() or 0),
        "followups_today": int(open_leads.filter(Lead.next_action_due == today).scalar() or 0),
        "unassigned_open": int(open_leads.filter(Lead.owner == "").scalar() or 0),
        "today": today.isoformat(),
    }


def due_window(due: str, today: date) -> tuple:
    """SQL conditions for a follow-up filter. Closed leads never have work due."""
    conditions = [Lead.status.in_(list(OPEN_STATUSES)), Lead.next_action_due.isnot(None)]
    if due == "overdue":
        conditions.append(Lead.next_action_due < today)
    elif due == "today":
        conditions.append(Lead.next_action_due == today)
    else:  # "week": everything due up to seven days out, overdue included
        conditions.append(Lead.next_action_due <= today + timedelta(days=7))
    return tuple(conditions)


def board(db: Session, organization_id: int, per_column: int) -> dict:
    """The pipeline view: each stage's count, value and best-scoring leads."""
    scoped = Lead.organization_id == organization_id
    totals = {
        status: (int(count), float(value or 0.0))
        for status, count, value in db.query(
            Lead.status, func.count(Lead.id), func.sum(Lead.value_estimate)
        ).filter(scoped).group_by(Lead.status)
    }
    columns = {}
    for status in LeadStatus:
        count, value = totals.get(status, (0, 0.0))
        columns[status.value] = {
            "total": count,
            "value": round(value, 2),
            "items": db.query(Lead)
            .filter(scoped, Lead.status == status)
            .order_by(Lead.score.desc(), Lead.id.desc())
            .limit(per_column)
            .all(),
        }
    return columns

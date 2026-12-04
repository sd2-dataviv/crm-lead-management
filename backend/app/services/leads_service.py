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
from sqlalchemy import func, or_
from sqlalchemy.orm import Query, Session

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
from app.models.lead import Lead, LeadActivity, LeadTask
from app.models.org import Organization, User
from app.schemas.lead import IntakeItem, LeadCreate
from app.services import privacy
from app.services import tasks as task_service

logger = logging.getLogger(__name__)

#: Columns a PATCH may set to NULL; everything else treats null as "leave alone".
NULLABLE_FIELDS = {"value_estimate", "next_action_due", "owner_id"}

FIELD_LABELS = {
    "value_estimate": "estimated value",
}
#: Kept on the lead as a copy of its earliest open task; writes go to the tasks.
TASK_FIELDS = ("next_action", "next_action_due")


# ---------------------------------------------------------------- visibility
def visibility(user: User):
    """SQL condition for the leads `user` may see; None means all of them.

    An admin sees everything. A user sees what they created or own, so leads
    stay private even if the app is shared with people outside the team.
    """
    if user.is_admin:
        return None
    return or_(Lead.owner_id == user.id, Lead.created_by_id == user.id)


def scoped(query: Query, organization_id: int, user: User) -> Query:
    query = query.filter(Lead.organization_id == organization_id)
    condition = visibility(user)
    return query if condition is None else query.filter(condition)


def can_see(user: User, lead: Lead) -> bool:
    return user.is_admin or user.id in (lead.owner_id, lead.created_by_id)


def resolve_owner(db: Session, organization_id: int, text: str) -> User | None:
    """A user named by email or full name (case-insensitive), for imports.

    Email wins. A name counts only when it identifies one person — preferring
    people who have signed in through the platform — never a guess between two.
    """
    text = (text or "").strip().lower()
    if not text:
        return None
    people = db.query(User).filter(User.organization_id == organization_id, User.is_active.is_(True))
    by_email = people.filter(func.lower(User.email) == text).first()
    if by_email:
        return by_email
    named = people.filter(func.lower(User.full_name) == text).all()
    signed_in = [u for u in named if u.platform_id]
    for candidates in (signed_in, named):
        if len(candidates) == 1:
            return candidates[0]
        if candidates:
            return None
    return None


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
    data = dict(data)
    next_action, next_due = data.pop("next_action", ""), data.pop("next_action_due", None)
    lead = Lead(organization_id=organization_id, status=LeadStatus.NEW, **data)
    if lead.consent and lead.consent != "unknown":
        lead.consent_at = utcnow()
    db.add(lead)
    db.flush()
    log(db, lead, ActivityKind.CREATED, origin, actor_label=actor_label,
        meta={"source": lead.source})
    if next_action or next_due:
        # A next action given with the lead becomes its first task.
        task_service.add(db, lead, title=next_action, due=next_due, assignee_id=lead.owner_id,
                         actor_label=actor_label)
    return _saved(db, lead) if commit else lead


def update_lead(db: Session, lead: Lead, changes: dict, *, actor_label: str, commit: bool = True) -> Lead:
    changes = dict(changes)
    task_change = {f: changes.pop(f) for f in TASK_FIELDS if f in changes}
    previous_owner = lead.owner_id
    changed: list[str] = []
    for field, value in changes.items():
        if value is None and field not in NULLABLE_FIELDS:
            continue
        if getattr(lead, field) != value:
            setattr(lead, field, value)
            changed.append(field)
    if "score" in changed:
        # A person's score stands: the AI stops re-scoring this lead on its own.
        lead.score_source = "person"

    if changed:
        parts = []
        if "owner_id" in changed:
            db.flush()
            db.expire(lead, ["owner"])
            parts.append(f"Assigned to {lead.owner_name}." if lead.owner_id else "Unassigned.")
            task_service.follow_owner(db, lead, previous_owner)
        rest = [FIELD_LABELS.get(f, f) for f in changed if f != "owner_id"]
        if rest:
            parts.append(f"Updated {', '.join(rest)}.")
        log(db, lead, ActivityKind.UPDATED, " ".join(parts), actor_label=actor_label,
            meta={"fields": changed})
    if task_change:
        # The single next-action fields of v1 and the agent API: they edit the first open task.
        task_service.set_next_action(
            db, lead, title=task_change.get("next_action"),
            due=task_change["next_action_due"] if "next_action_due" in task_change else task_service._UNSET,
            actor_label=actor_label)
    return _saved(db, lead) if commit else lead


def set_status(
    db: Session, lead: Lead, status: str, *, actor_label: str, reason: str = "", commit: bool = True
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
    # The score at the moment of the decision: what calibration (AI-2) measures.
    log(db, lead, ActivityKind.STATUS, body, actor_label=actor_label,
        meta={"from": previous, "to": status, "reason": reason, "score": lead.score})
    return _saved(db, lead) if commit else lead


def add_activity(db: Session, lead: Lead, kind: str, body: str, *, actor_label: str) -> Lead:
    entry = log(db, lead, kind, body, actor_label=actor_label)
    if kind in CONTACT_KINDS:
        lead.last_contacted_at = entry.occurred_at
    return _saved(db, lead)


MERGE_FILL = ("email", "phone", "company", "location", "handle", "platform", "interest", "message",
              "value_estimate", "owner_id")


def merge_leads(db: Session, keep: Lead, other: Lead, *, actor_label: str) -> dict:
    """Fold `other` into `keep`: one person, one lead. The caller commits.

    `keep` wins wherever both have a value; blanks are filled from `other`,
    whose timeline moves across and whose notes are appended. The stricter
    consent wins. `other` is then deleted (with its AI outputs).
    """
    filled = []
    for field in MERGE_FILL:
        if getattr(keep, field) in (None, "") and getattr(other, field) not in (None, ""):
            setattr(keep, field, getattr(other, field))
            filled.append(field)
    if other.notes.strip() and other.notes.strip() not in keep.notes:
        keep.notes = (keep.notes.rstrip() + "\n\n" if keep.notes.strip() else "") + other.notes.strip()
        filled.append("notes")
    if other.score > keep.score:
        keep.score, keep.score_reason, keep.score_source = other.score, other.score_reason, other.score_source
    if other.consent == "withdrawn" or (keep.consent == "unknown" and other.consent == "granted"):
        keep.consent, keep.consent_note, keep.consent_at = other.consent, other.consent_note, other.consent_at
    if other.last_contacted_at and (not keep.last_contacted_at or other.last_contacted_at > keep.last_contacted_at):
        keep.last_contacted_at = other.last_contacted_at

    moved = (db.query(LeadActivity).filter(LeadActivity.lead_id == other.id)
             .update({LeadActivity.lead_id: keep.id}, synchronize_session=False))
    # Their tasks come across too.
    moved_tasks = (db.query(LeadTask).filter(LeadTask.lead_id == other.id)
                   .update({LeadTask.lead_id: keep.id}, synchronize_session=False))
    # Its intake reference moves to the timeline, so re-sent intake still
    # recognises the message and does not re-create the lead.
    log(db, keep, ActivityKind.MERGED,
        f"Merged with lead #{other.id} ({other.name or other.handle or other.email or 'unnamed'}): "
        f"{moved} timeline entr{'y' if moved == 1 else 'ies'} moved"
        + (f", filled {', '.join(FIELD_LABELS.get(f, f).replace('_id', '') for f in filled)}." if filled else "."),
        actor_label=actor_label, meta={"merged_lead_id": other.id, "filled": filled},
        external_ref=other.external_ref)
    db.expire(other, ["activities", "tasks"])
    db.expire(keep, ["tasks"])
    db.delete(other)
    db.flush()
    task_service.sync(db, keep)
    db.flush()
    db.expire(keep)
    return {"moved_entries": moved, "moved_tasks": moved_tasks, "filled": filled}


# -------------------------------------------------------------------- intake
def _interest_from(item: IntakeItem) -> str:
    if item.interest:
        return item.interest
    for key in ("intent", "topic", "interest", "summary"):
        value = item.analysis.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:300]
    return item.message[:300]


def promote_threshold(db: Session, organization_id: int) -> float:
    """The admin's override from Settings, else PROMOTE_THRESHOLD."""
    org = db.get(Organization, organization_id)
    if org is not None and org.promote_threshold is not None:
        return float(org.promote_threshold)
    return float(settings.PROMOTE_THRESHOLD)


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
    result = {"created": 0, "merged": 0, "already_imported": 0, "below_threshold": 0, "suppressed": 0}
    threshold = promote_threshold(db, organization_id)
    touched: list[int] = []

    for item in items:
        ref = item.external_ref or None
        if ref and ref in seen:
            result["already_imported"] += 1
            continue
        if item.category.lower() != "lead" and item.score < threshold:
            result["below_threshold"] += 1
            continue
        if privacy.is_suppressed(db, organization_id, email=item.email, phone=item.phone,
                                 handle=item.handle, platform=item.platform):
            # Erased at their request: not added back, and nothing about them kept.
            result["suppressed"] += 1
            if ref:
                seen.add(ref)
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
            touched.append(duplicate.id)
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
                consent=item.consent,
                consent_note=item.consent_note,
                consent_at=utcnow() if item.consent != "unknown" else None,
            )
            db.add(lead)
            # Flush so the next item in this batch can find this lead as its duplicate.
            db.flush()
            log(db, lead, ActivityKind.CREATED, f"Captured from {item.platform or item.kind}.",
                actor_label=actor_label, meta={"source": lead.source, "external_ref": ref}, at=when)
            result["created"] += 1
            touched.append(lead.id)
        if ref:
            seen.add(ref)

    db.commit()
    #: For the caller (AI scoring), not the response.
    result["lead_ids"] = list(dict.fromkeys(touched))
    return result


# -------------------------------------------------------------------- import
def import_rows(
    db: Session, organization_id: int, rows: list[dict], *, actor: User
) -> dict:
    """Create leads from parsed spreadsheet rows. Bad rows are reported, not fatal.

    An `owner` cell is matched to a user by email or name; an unknown name
    leaves the lead unassigned and is reported.
    """
    created = duplicates = 0
    created_ids: list[int] = []
    errors: list[dict] = []
    unknown_owners: set[str] = set()

    for number, row in enumerate(rows, start=2):  # row 1 is the header
        if not any(str(v).strip() for v in row.values()):
            continue
        data = dict(row)
        owner_text = str(data.pop("owner", "") or "").strip()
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

        if privacy.is_suppressed(db, organization_id, email=payload.email, phone=payload.phone,
                                 handle=payload.handle, platform=payload.platform):
            errors.append({"row": number, "error": "This person asked for their data to be erased; not imported."})
            continue
        if find_duplicate(db, organization_id, email=payload.email,
                          handle=payload.handle, platform=payload.platform):
            duplicates += 1
            continue
        fields = payload.model_dump()
        fields["created_by_id"] = actor.id
        if owner_text:
            owner = resolve_owner(db, organization_id, owner_text)
            if owner is None:
                unknown_owners.add(owner_text)
            fields["owner_id"] = owner.id if owner else None
        lead = create_lead(db, organization_id, fields, actor_label=actor.label,
                           origin="Imported from a spreadsheet.", commit=False)
        created += 1
        created_ids.append(lead.id)

    db.commit()
    return {"created": created, "skipped_duplicates": duplicates, "errors": errors[:50],
            "error_count": len(errors), "unknown_owners": sorted(unknown_owners)[:50],
            "lead_ids": created_ids}


# ----------------------------------------------------------------- reporting
def summary(db: Session, organization_id: int, user: User, today: date | None = None) -> dict:
    """Funnel counts plus the numbers a sales lead actually asks for.

    Computed over the leads `user` can see, so a user's dashboard is theirs.
    """
    today = today or date.today()
    conditions = [Lead.organization_id == organization_id]
    if (seen := visibility(user)) is not None:
        conditions.append(seen)
    where = conditions[0] if len(conditions) == 1 else (conditions[0] & conditions[1])

    def grouped(column) -> dict[str, int]:
        rows = db.query(column, func.count(Lead.id)).filter(where).group_by(column).all()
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
            .filter(where, Lead.status.in_(list(statuses)))
            .scalar()
        )
        return round(float(amount or 0.0), 2)

    open_leads = db.query(func.count(Lead.id)).filter(where, Lead.status.in_(list(OPEN_STATUSES)))
    average_score = db.query(func.coalesce(func.avg(Lead.score), 0.0)).filter(where).scalar() or 0.0

    by_owner = {
        (name or email or "Unassigned") if owner_id else "Unassigned": int(count)
        for owner_id, name, email, count in db.query(
            Lead.owner_id, User.full_name, User.email, func.count(Lead.id)
        )
        .outerjoin(User, User.id == Lead.owner_id)
        .filter(where)
        .group_by(Lead.owner_id, User.full_name, User.email)
    }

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
        "unassigned_open": int(open_leads.filter(Lead.owner_id.is_(None)).scalar() or 0),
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


def board(db: Session, organization_id: int, user: User, per_column: int) -> dict:
    """The pipeline view: each stage's count, value and best-scoring leads."""
    totals = {
        status: (int(count), float(value or 0.0))
        for status, count, value in scoped(
            db.query(Lead.status, func.count(Lead.id), func.sum(Lead.value_estimate)),
            organization_id, user,
        ).group_by(Lead.status)
    }
    columns = {}
    for status in LeadStatus:
        count, value = totals.get(status, (0, 0.0))
        columns[status.value] = {
            "total": count,
            "value": round(value, 2),
            "items": scoped(db.query(Lead), organization_id, user)
            .filter(Lead.status == status)
            .order_by(Lead.score.desc(), Lead.id.desc())
            .limit(per_column)
            .all(),
        }
    return columns

"""Personal-data rights (DPDP Act 2023 / GDPR): consent, access, erasure.

- **Consent** lives on the lead (unknown / granted / withdrawn) with a note on
  how it was given; every change is on the timeline.
- **Access**: an admin can download everything held about one lead as JSON.
- **Erasure**: deletes the lead and its timeline, records *that* it happened
  (with the reason, never the person) in the audit log, and by default adds
  the person's identifiers to a block list as SHA-256 digests, so intake,
  import or a colleague does not quietly add them back.
"""

from __future__ import annotations

import hashlib
import re

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.enums import ActivityKind
from app.models.lead import Lead
from app.models.ops import Suppression

CONSENT_VALUES = ("unknown", "granted", "withdrawn")
CONSENT_LABELS = {"unknown": "not recorded", "granted": "granted", "withdrawn": "withdrawn"}

#: Fields of a lead included in a personal-data export.
EXPORT_FIELDS = (
    "id", "name", "handle", "email", "phone", "company", "location", "platform", "source",
    "message", "interest", "status", "score", "score_reason", "qualified_by", "qualified_at",
    "disqualified_reason", "lost_reason", "converted_at", "owner_name", "notes", "next_action",
    "next_action_due", "last_contacted_at", "value_estimate", "consent", "consent_note",
    "consent_at", "external_ref", "created_at", "updated_at", "score_source", "ai_scored_at",
)


# ------------------------------------------------------------- identifiers
def _norm_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    # Compare on the last 10 digits so "+91 98480 12345" and "098480 12345" match.
    return digits[-10:] if len(digits) >= 10 else digits


def identifiers(*, email: str = "", phone: str = "", handle: str = "", platform: str = "") -> list[tuple[str, str]]:
    """(kind, normalised value) pairs that identify a person."""
    out = []
    if email and email.strip():
        out.append(("email", email.strip().lower()))
    if (p := _norm_phone(phone)) and len(p) >= 7:
        out.append(("phone", p))
    if handle and handle.strip() and platform and platform.strip():
        out.append(("handle", f"{platform.strip().lower()}:{handle.strip().lstrip('@').lower()}"))
    return out


def _digest(kind: str, value: str) -> str:
    return hashlib.sha256(f"crm-suppression:{kind}:{value}".encode()).hexdigest()


def is_suppressed(db: Session, organization_id: int, **ids: str) -> bool:
    pairs = identifiers(**ids)
    if not pairs:
        return False
    digests = [_digest(kind, value) for kind, value in pairs]
    return db.query(Suppression.id).filter(
        Suppression.organization_id == organization_id, Suppression.digest.in_(digests)
    ).first() is not None


def suppress(db: Session, organization_id: int, **ids: str) -> int:
    """Add identifiers to the block list. Returns how many were new."""
    added = 0
    for kind, value in identifiers(**ids):
        d = _digest(kind, value)
        exists = db.query(Suppression.id).filter(
            Suppression.organization_id == organization_id, Suppression.kind == kind, Suppression.digest == d
        ).first()
        if not exists:
            db.add(Suppression(organization_id=organization_id, kind=kind, digest=d, created_at=utcnow()))
            added += 1
    db.flush()
    return added


def lift(db: Session, organization_id: int, **ids: str) -> int:
    """Remove identifiers from the block list (the person came back and consented)."""
    pairs = identifiers(**ids)
    if not pairs:
        return 0
    removed = db.query(Suppression).filter(
        Suppression.organization_id == organization_id,
        Suppression.digest.in_([_digest(k, v) for k, v in pairs]),
    ).delete(synchronize_session=False)
    db.flush()
    return removed


def suppression_count(db: Session, organization_id: int) -> int:
    return db.query(Suppression).filter(Suppression.organization_id == organization_id).count()


# -------------------------------------------------------------------- consent
def set_consent(db: Session, lead: Lead, consent: str, note: str, *, actor_label: str) -> bool:
    """Record a consent change on the lead and its timeline. False if nothing changed."""
    from app.services.leads_service import log  # avoid an import cycle

    if consent not in CONSENT_VALUES:
        raise ValueError(f"consent must be one of {', '.join(CONSENT_VALUES)}.")
    note = (note or "").strip()[:300]
    if consent == lead.consent and note == lead.consent_note:
        return False
    lead.consent = consent
    lead.consent_note = note
    lead.consent_at = utcnow() if consent != "unknown" else None
    body = f"Consent {CONSENT_LABELS[consent]}."
    if note:
        body += f" {note}"
    log(db, lead, ActivityKind.UPDATED, body, actor_label=actor_label,
        meta={"fields": ["consent"], "consent": consent})
    return True


# --------------------------------------------------------------------- access
def _plain(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def export(lead: Lead, db: Session | None = None) -> dict:
    """Everything held about one lead, in plain JSON — including what the AI
    assistant wrote about them (scores, summaries, drafts)."""
    ai_outputs = []
    if db is not None:
        from app.models.ai import AIJob

        for job in db.query(AIJob).filter(AIJob.lead_id == lead.id, AIJob.status == "done").order_by(AIJob.id):
            ai_outputs.append({"at": _plain(job.finished_at), "kind": job.kind, "model": job.model,
                               "prompt_version": job.prompt_version, "output": job.output,
                               "review": job.review or None})
    return {
        "ai_outputs": ai_outputs,
        "exported_at": utcnow().isoformat() + "Z",
        "lead": {field: _plain(getattr(lead, field)) for field in EXPORT_FIELDS},
        "timeline": [
            {"at": _plain(a.occurred_at), "kind": a.kind, "by": a.actor_label, "text": a.body}
            for a in sorted(lead.activities, key=lambda a: (a.occurred_at, a.id))
        ],
        "ai_analysis": lead.ai_analysis or {},
        "tasks": [
            {"title": t.title, "due": _plain(t.due), "for": t.assignee_name or None,
             "done_at": _plain(t.done_at), "added_by": t.created_by_label, "added_at": _plain(t.created_at)}
            for t in lead.tasks
        ],
    }


# -------------------------------------------------------------------- erasure
def erase(db: Session, lead: Lead, *, block: bool) -> dict:
    """Delete the lead and its timeline; optionally block re-adding. Caller commits."""
    blocked = suppress(db, lead.organization_id, email=lead.email, phone=lead.phone,
                       handle=lead.handle, platform=lead.platform) if block else 0
    activities = len(lead.activities)
    db.delete(lead)
    db.flush()
    return {"timeline_entries": activities, "identifiers_blocked": blocked}

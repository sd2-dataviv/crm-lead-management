"""
Leads from ai-marketing-os: a one-off copy from its SQLite file, or a live
sync from the running app (see `marketing_os_sync`). Both go through
`import_records`.

These leads have already been reviewed there, so — unlike a spreadsheet
import — status, score and who qualified them carry over. Each is keyed on
its ai-marketing-os id (`marketing-os:lead:<id>`), so re-running is safe, and
the file and the live sync never create the same person twice.

A record is skipped when:
- it was imported before (the key is on a lead, or on a timeline entry);
- the person asked to be erased (the block list);
- the same person is already in the CRM (same email, or same handle on the
  same platform). Then the record is *linked*: the existing lead gets a
  timeline entry carrying the key, and blank contact details are filled in.
  Nothing a person set — stage, score, owner — is changed.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.enums import ActivityKind, LeadSource, LeadStatus
from app.models.lead import Lead, LeadActivity
from app.services import leads_service, privacy
from app.services import tasks as task_service

TEXT_LIMITS = {
    "name": 200, "handle": 200, "email": 320, "phone": 60, "location": 200,
    "platform": 32, "interest": 300, "qualified_by": 200, "next_action": 300,
}
#: Links the live app sends with each lead; kept on the timeline entry.
LINKS = {"profile_url": "Profile", "conversation_url": "Conversation", "comment_url": "Comment"}
REF_PREFIX = "marketing-os:lead:"


def _when(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _text(record: dict, field: str, limit: int) -> str:
    value = record.get(field)
    return ("" if value is None else str(value)).strip()[:limit]


def seen_refs(db: Session, organization_id: int) -> set[str]:
    """Every upstream key already in the CRM, on a lead or on a timeline entry."""
    return {
        row[0]
        for model in (Lead, LeadActivity)
        for row in db.query(model.external_ref).filter(
            model.organization_id == organization_id, model.external_ref.like(f"{REF_PREFIX}%"))
    }


def import_records(db: Session, organization_id: int, records: list[dict], *, actor_label: str,
                   origin: str) -> dict:
    """Bring ai-marketing-os lead records across. Commits once at the end."""
    seen = seen_refs(db, organization_id)
    result = {"found": len(records), "created": 0, "already_imported": 0, "linked": 0, "suppressed": 0,
              "skipped_invalid": 0, "unmatched_owners": []}
    unknown_owners: set[str] = set()
    created_ids: list[int] = []
    unscored_ids: list[int] = []

    for record in records:
        if record.get("id") in (None, ""):
            result["skipped_invalid"] += 1
            continue
        ref = f"{REF_PREFIX}{record['id']}"
        if ref in seen:
            result["already_imported"] += 1
            continue
        seen.add(ref)
        text = {f: _text(record, f, limit) for f, limit in TEXT_LIMITS.items()}
        text["email"] = text["email"].lower()
        text["handle"] = text["handle"].lstrip("@")
        text["platform"] = text["platform"].lower()
        if not (text["name"] or text["handle"] or text["email"]):
            result["skipped_invalid"] += 1
            continue

        if privacy.is_suppressed(db, organization_id, email=text["email"], phone=text["phone"],
                                 handle=text["handle"], platform=text["platform"]):
            # Erased at their request: not added back, and nothing about them kept.
            result["suppressed"] += 1
            continue

        links = {k: str(record[k]) for k in LINKS if record.get(k)}
        status = record.get("status") or LeadStatus.NEW
        status = status if status in set(LeadStatus) else LeadStatus.NEW
        existing = leads_service.find_duplicate(db, organization_id, email=text["email"],
                                                handle=text["handle"], platform=text["platform"])
        if existing is not None:
            for field in ("email", "phone", "location"):
                if not getattr(existing, field) and text[field]:
                    setattr(existing, field, text[field])
            leads_service.log(
                db, existing, ActivityKind.MERGED,
                f"Also in ai-marketing-os as lead #{record['id']} ({status}, score {round(float(record.get('score') or 0))})."
                + "".join(f" {LINKS[k]}: {v}" for k, v in links.items()),
                actor_label=actor_label, meta={"external_ref": ref, **links}, external_ref=ref)
            result["linked"] += 1
            continue

        analysis = record.get("ai_analysis") or {}
        if isinstance(analysis, str):
            try:
                analysis = json.loads(analysis)
            except ValueError:
                analysis = {}
        owner_text = _text(record, "owner", 200)
        owner = leads_service.resolve_owner(db, organization_id, owner_text)
        notes = _text(record, "notes", 20_000)
        if owner_text and owner is None:
            unknown_owners.add(owner_text)
            notes = (f"{notes} | " if notes else "") + f"Owner in ai-marketing-os: {owner_text}"
        source = record.get("source") or LeadSource.MANUAL
        try:
            score = max(0.0, min(100.0, float(record.get("score") or 0.0)))
        except (TypeError, ValueError):
            score = 0.0
        try:
            value = float(record["value_estimate"]) if record.get("value_estimate") not in (None, "") else None
        except (TypeError, ValueError):
            value = None

        lead = Lead(
            organization_id=organization_id,
            external_ref=ref,
            **text,
            source=source if source in set(LeadSource) else LeadSource.IMPORT,
            message=_text(record, "message", 20_000),
            status=status,
            score=score,
            score_reason=_text(record, "score_reason", 2000),
            qualified_at=_when(record.get("qualified_at")),
            disqualified_reason=_text(record, "disqualified_reason", 2000),
            notes=notes,
            owner_id=owner.id if owner else None,
            last_contacted_at=_when(record.get("last_contacted_at")),
            value_estimate=value if value is None or value >= 0 else None,
            ai_analysis=analysis if isinstance(analysis, dict) else {},
        )
        if not lead.name:
            lead.name = lead.handle or lead.email
        created_at = _when(record.get("created_at"))
        if created_at:
            lead.created_at = created_at
        db.add(lead)
        db.flush()
        leads_service.log(
            db, lead, ActivityKind.CREATED,
            origin + "".join(f" {LINKS[k]}: {v}" for k, v in links.items()),
            actor_label=actor_label, meta={"external_ref": ref, "status": lead.status, **links},
            at=created_at,
        )
        # Its next action becomes the lead's first task.
        task_service.adopt_next_action(db, lead, actor_label=actor_label)
        result["created"] += 1
        created_ids.append(lead.id)
        if not lead.score and not lead.score_reason:
            unscored_ids.append(lead.id)

    db.commit()
    result["unmatched_owners"] = sorted(unknown_owners)
    #: For the caller (assignment, AI scoring), not the response. Leads that
    #: arrive scored keep ai-marketing-os's score; only the rest are scored here.
    result["lead_ids"] = created_ids
    result["unscored_ids"] = unscored_ids
    return result


def import_database(db: Session, organization_id: int, path: str | Path) -> dict:
    """The one-off copy from an ai-marketing-os SQLite file (opened read-only)."""
    source = Path(path).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"No database file at {source}")

    connection = sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rows = [dict(row) for row in connection.execute("SELECT * FROM leads ORDER BY id").fetchall()]
    except sqlite3.OperationalError as exc:
        raise ValueError(f"{source.name} has no readable `leads` table: {exc}") from exc
    finally:
        connection.close()

    result = import_records(db, organization_id, rows, actor_label="migration",
                            origin="Migrated from ai-marketing-os.")
    result.pop("lead_ids")
    result.pop("unscored_ids")
    return result

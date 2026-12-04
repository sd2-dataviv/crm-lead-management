"""
One-off migration of leads out of an ai-marketing-os database.

Reads that app's `leads` table straight from its SQLite file (opened read-only)
and copies each row across with its funnel state intact — unlike a spreadsheet
import, these leads have already been reviewed, so status, score and who
qualified them all carry over. Re-running is safe: each row is keyed on its
original id.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.enums import ActivityKind, LeadSource, LeadStatus
from app.models.lead import Lead
from app.services import leads_service
from app.services import tasks as task_service

TEXT_LIMITS = {
    "name": 200, "handle": 200, "email": 320, "phone": 60, "location": 200,
    "platform": 32, "interest": 300, "qualified_by": 200, "next_action": 300,
}


def _when(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None)
    except ValueError:
        return None


def import_database(db: Session, organization_id: int, path: str | Path) -> dict:
    source = Path(path).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"No database file at {source}")

    connection = sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute("SELECT * FROM leads ORDER BY id").fetchall()
    except sqlite3.OperationalError as exc:
        raise ValueError(f"{source.name} has no readable `leads` table: {exc}") from exc
    finally:
        connection.close()

    existing = {
        row[0]
        for row in db.query(Lead.external_ref).filter(
            Lead.organization_id == organization_id, Lead.external_ref.isnot(None)
        )
    }
    created = skipped = 0
    unknown_owners: set[str] = set()
    for row in rows:
        record = dict(row)
        ref = f"marketing-os:lead:{record['id']}"
        if ref in existing:
            skipped += 1
            continue

        status = record.get("status") or LeadStatus.NEW
        source_kind = record.get("source") or LeadSource.MANUAL
        analysis = record.get("ai_analysis") or {}
        if isinstance(analysis, str):
            try:
                analysis = json.loads(analysis)
            except ValueError:
                analysis = {}

        text = {f: (record.get(f) or "")[:limit] for f, limit in TEXT_LIMITS.items()}
        # ai-marketing-os stored the owner as a name; match it to a CRM user.
        owner_text = (record.get("owner") or "").strip()
        owner = leads_service.resolve_owner(db, organization_id, owner_text)
        notes = record.get("notes") or ""
        if owner_text and owner is None:
            unknown_owners.add(owner_text)
            notes = (f"{notes} | " if notes else "") + f"Owner in ai-marketing-os: {owner_text}"
        lead = Lead(
            organization_id=organization_id,
            external_ref=ref,
            **text,
            source=source_kind if source_kind in set(LeadSource) else LeadSource.IMPORT,
            message=record.get("message") or "",
            status=status if status in set(LeadStatus) else LeadStatus.NEW,
            score=max(0.0, min(100.0, float(record.get("score") or 0.0))),
            score_reason=record.get("score_reason") or "",
            qualified_at=_when(record.get("qualified_at")),
            disqualified_reason=record.get("disqualified_reason") or "",
            notes=notes,
            owner_id=owner.id if owner else None,
            last_contacted_at=_when(record.get("last_contacted_at")),
            value_estimate=record.get("value_estimate"),
            ai_analysis=analysis if isinstance(analysis, dict) else {},
        )
        created_at = _when(record.get("created_at"))
        if created_at:
            lead.created_at = created_at
        db.add(lead)
        db.flush()
        leads_service.log(
            db, lead, ActivityKind.CREATED, "Migrated from ai-marketing-os.",
            actor_label="migration", meta={"external_ref": ref, "status": lead.status},
        )
        # Its next action becomes the lead's first task.
        task_service.adopt_next_action(db, lead, actor_label="migration")
        created += 1

    db.commit()
    return {"found": len(rows), "created": created, "already_imported": skipped,
            "unmatched_owners": sorted(unknown_owners)}

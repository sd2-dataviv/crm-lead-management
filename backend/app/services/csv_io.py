"""CSV in and out."""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime

from app.models.lead import Lead

EXPORT_COLUMNS = [
    "name", "email", "phone", "company", "handle", "platform", "location", "source",
    "status", "score", "interest", "owner", "next_action", "next_action_due",
    "value_estimate", "message", "notes", "qualified_by", "disqualified_reason",
    "lost_reason", "last_contacted_at", "created_at",
]

#: Header spellings people actually use, mapped to our field names.
HEADER_ALIASES = {
    "full_name": "name", "lead_name": "name", "contact": "name", "contact_name": "name",
    "email_address": "email", "e_mail": "email", "mail": "email",
    "phone_number": "phone", "mobile": "phone", "mobile_number": "phone", "telephone": "phone",
    "organisation": "company", "organization": "company", "company_name": "company",
    "username": "handle", "social_handle": "handle",
    "channel": "platform", "city": "location", "address": "location",
    "interested_in": "interest", "product": "interest",
    "comment": "message", "enquiry": "message", "inquiry": "message",
    "assigned_to": "owner", "lead_owner": "owner", "sales_rep": "owner",
    "lead_score": "score", "intent_score": "score",
    "value": "value_estimate", "deal_value": "value_estimate", "amount": "value_estimate",
    "follow_up": "next_action", "followup": "next_action",
    "due": "next_action_due", "due_date": "next_action_due", "follow_up_date": "next_action_due",
    "note": "notes", "remarks": "notes",
}

IMPORT_FIELDS = {
    "name", "email", "phone", "company", "handle", "platform", "location", "source",
    "score", "interest", "owner", "next_action", "next_action_due", "value_estimate",
    "message", "notes",
}
NUMERIC_FIELDS = {"score", "value_estimate"}

_PLAIN_NUMBER = re.compile(r"^[+-][\d\s().,-]*$")


def _safe_cell(value) -> str:
    """Neutralise spreadsheet formulas.

    A cell beginning with = + - @ is executed by Excel and Sheets, and lead
    fields are typed by strangers. Prefixing an apostrophe makes it plain text.
    Phone numbers and signed figures ("+91 98…", "-5") are left alone.
    """
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # 45000, not 45000.0
    elif isinstance(value, datetime):
        value = value.isoformat(sep=" ", timespec="seconds")
    text = str(value)
    if text and text[0] in "=+-@\t\r" and not _PLAIN_NUMBER.match(text):
        return "'" + text
    return text


def _column(lead: Lead, col: str):
    # "owner" is a user now; export (and re-import) it by name.
    return lead.owner_name if col == "owner" else getattr(lead, col)


def export_csv(leads: list[Lead]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(EXPORT_COLUMNS)
    for lead in leads:
        writer.writerow([_safe_cell(_column(lead, col)) for col in EXPORT_COLUMNS])
    # The BOM is what makes Excel read the file as UTF-8 instead of mangling
    # every non-ASCII name.
    return "﻿" + out.getvalue()


def _field_name(header: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", (header or "").strip().lower()).strip("_")
    return HEADER_ALIASES.get(key, key)


def parse_csv(raw: bytes) -> tuple[list[dict], list[str]]:
    """Rows keyed by our field names, plus the headers we did not recognise."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # Excel's default on Windows

    reader = csv.DictReader(io.StringIO(text))
    headers = reader.fieldnames or []
    mapping = {h: _field_name(h) for h in headers if h}
    ignored = [h for h, field in mapping.items() if field not in IMPORT_FIELDS]

    rows: list[dict] = []
    for record in reader:
        row: dict = {}
        for header, field in mapping.items():
            if field not in IMPORT_FIELDS:
                continue
            value = (record.get(header) or "").strip()
            # Undo the apostrophe our own export adds, so a round trip is clean.
            if value.startswith("'") and value[1:2] in ("=", "+", "-", "@"):
                value = value[1:]
            if not value:
                continue  # blank cell: fall back to the field's default
            if field in NUMERIC_FIELDS:
                value = value.replace(",", "")
            elif field == "source":
                value = value.lower().replace(" ", "_")
            row[field] = value
        rows.append(row)
    return rows, ignored

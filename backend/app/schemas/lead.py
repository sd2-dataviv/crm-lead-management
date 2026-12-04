"""Request and response shapes for leads.

String limits mirror the column widths, so an over-long value is a 422 that
names the field rather than a database error (or, on SQLite, silent acceptance).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.models.enums import LeadSource, LeadStatus

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _check_email(value: str) -> str:
    if value and not _EMAIL.match(value):
        raise ValueError("is not a valid email address")
    return value.lower()


def _text(max_length: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, max_length=max_length)]


Short = _text(200)
Line = _text(300)
Long = _text(20_000)
Phone = _text(60)
Email = Annotated[_text(320), AfterValidator(_check_email)]
Handle = Annotated[Short, AfterValidator(lambda v: v.lstrip("@"))]
Platform = Annotated[
    str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=32)
]
Score = Annotated[float, Field(ge=0, le=100)]
Money = Annotated[float, Field(ge=0, le=1e12)]
Consent = Literal["unknown", "granted", "withdrawn"]


class LeadFields(BaseModel):
    name: Short = ""
    handle: Handle = ""
    email: Email = ""
    phone: Phone = ""
    company: Short = ""
    location: Short = ""
    platform: Platform = ""
    message: Long = ""
    interest: Line = ""
    #: A user's id. Only an admin may set someone other than themselves.
    owner_id: int | None = None
    notes: Long = ""
    next_action: Line = ""
    next_action_due: date | None = None
    value_estimate: Money | None = None
    #: Consent to hold their data / contact them, and how it was given.
    consent: Consent = "unknown"
    consent_note: Line = ""


class LeadCreate(LeadFields):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    source: LeadSource = LeadSource.MANUAL
    score: Score = 0.0


class LeadUpdate(BaseModel):
    """Only the fields sent are changed."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    handle: Handle | None = None
    email: Email | None = None
    phone: Phone | None = None
    company: Short | None = None
    location: Short | None = None
    platform: Platform | None = None
    interest: Line | None = None
    #: Admin only. null unassigns.
    owner_id: int | None = None
    notes: Long | None = None
    next_action: Line | None = None
    next_action_due: date | None = None
    value_estimate: Money | None = None
    score: Score | None = None
    consent: Consent | None = None
    consent_note: Line | None = None


class StatusRequest(BaseModel):
    status: LeadStatus
    reason: _text(2000) = ""


class ActivityCreate(BaseModel):
    kind: Literal["note", "call", "email", "meeting", "message"] = "note"
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000)]


class ActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    lead_id: int
    kind: str
    body: str
    actor_label: str
    meta: dict[str, Any] = {}
    occurred_at: datetime


class LeadOut(LeadFields):
    model_config = ConfigDict(from_attributes=True)
    # Responses echo stored data as-is: rows imported from elsewhere may predate
    # today's validation, and one odd row must not turn a whole list into a 500.
    email: str = ""
    handle: str = ""
    platform: str = ""
    value_estimate: float | None = None

    id: int
    external_ref: str | None = None
    owner_name: str = ""
    created_by_id: int | None = None
    source: str
    status: str
    score: float
    score_reason: str = ""
    score_source: str = ""
    ai_scored_at: datetime | None = None
    qualified_by: str = ""
    qualified_at: datetime | None = None
    disqualified_reason: str = ""
    lost_reason: str = ""
    converted_at: datetime | None = None
    last_contacted_at: datetime | None = None
    consent: str = "unknown"
    consent_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    lead_id: int
    title: str
    due: date | None = None
    assignee_id: int | None = None
    assignee_name: str = ""
    done_at: datetime | None = None
    done_by_label: str = ""
    created_by_label: str = ""
    created_at: datetime


class TaskCreate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    due: date | None = None
    #: Left out: the lead's owner. null: nobody yet (admins).
    assignee_id: int | None = None


class TaskUpdate(BaseModel):
    """Only the fields sent are changed; `due: null` clears the date."""

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)] | None = None
    due: date | None = None
    assignee_id: int | None = None
    done: bool | None = None


class LeadDetail(LeadOut):
    activities: list[ActivityOut] = []
    tasks: list[TaskOut] = []


class LeadBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    company: str = ""
    status: str
    score: float
    owner_name: str = ""


class TaskWithLead(TaskOut):
    lead: LeadBrief


class TaskPage(BaseModel):
    items: list[TaskWithLead]
    counts: dict[str, int]
    total: int


class BulkRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    action: Literal["assign", "auto_assign", "status", "task", "delete"]
    #: assign: the new owner; null unassigns.
    owner_id: int | None = None
    #: status
    status: LeadStatus | None = None
    reason: _text(2000) = ""
    #: task
    title: Line = ""
    due: date | None = None
    #: delete: must be true.
    confirm: bool = False


class LeadPage(BaseModel):
    items: list[LeadOut]
    total: int
    limit: int
    offset: int


class IntakeItem(BaseModel):
    """One inbound signal from another system — a triaged comment, DM, form fill."""

    external_ref: _text(200) = ""
    name: Short = ""
    handle: Handle = ""
    email: Email = ""
    phone: Phone = ""
    company: Short = ""
    location: Short = ""
    platform: Platform = ""
    #: How it arrived; maps onto the lead's source.
    kind: Literal["comment", "message", "email", "web_form"] = "comment"
    message: Long = ""
    interest: Line = ""
    score: Score = 0.0
    score_reason: _text(2000) = ""
    #: Upstream triage label. "lead" promotes regardless of score.
    category: _text(32) = ""
    analysis: dict[str, Any] = {}
    received_at: datetime | None = None
    #: e.g. "granted" when the web form had a consent tick box.
    consent: Consent = "unknown"
    consent_note: Line = ""


class IntakeRequest(BaseModel):
    items: list[IntakeItem] = Field(min_length=1, max_length=500)


class EraseRequest(BaseModel):
    """Erase a lead at the person's request."""

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
    #: Keep the person's email / phone / handle (as digests) on the block list
    #: so they are not added back by intake, import or hand.
    block_future: bool = True

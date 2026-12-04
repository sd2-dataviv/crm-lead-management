from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TimestampMixin, utcnow
from app.models.enums import ActivityKind, LeadSource, LeadStatus
from app.models.org import User


class Lead(Base, IdMixin, TimestampMixin):
    """A person who showed buying intent.

    A lead is a *person* with a state that outlives any single message: they can
    comment three times, DM once, and still be one lead moving through one
    funnel. Individual touches live in `LeadActivity`.
    """

    __tablename__ = "leads"
    __table_args__ = (
        # One lead per upstream record, so intake and imports can be re-run
        # safely. NULLs are distinct, so leads without a ref are unaffected.
        Index("uq_leads_org_external_ref", "organization_id", "external_ref", unique=True),
    )

    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: Id of the record that created this lead in another system, when there
    #: was one — e.g. "marketing-os:engagement:412".
    external_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)

    name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    handle: Mapped[str] = mapped_column(String(200), default="", nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(320), default="", nullable=False, index=True)
    phone: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    company: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    location: Mapped[str] = mapped_column(String(200), default="", nullable=False)

    platform: Mapped[str] = mapped_column(String(32), default="", nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(32), default=LeadSource.MANUAL, nullable=False)
    #: What they actually said — the evidence behind the score.
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    interest: Mapped[str] = mapped_column(String(300), default="", nullable=False)

    status: Mapped[str] = mapped_column(
        String(32), default=LeadStatus.NEW, nullable=False, index=True
    )
    #: 0-100. The AI's (or the importer's) read on intent; a human can override it.
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    score_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    #: Who set the score: "ai", "person", or "" (the sender or an import).
    #: The AI never overwrites a score a person set, unless asked to re-score.
    score_source: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    ai_scored_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: Set when a person makes the qualification call, so AI and human are distinguishable.
    qualified_by: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    qualified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    disqualified_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    lost_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    converted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    #: Who works this lead. A "user" sees only leads they own or created.
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_leads_owner_id_users"),
        nullable=True, index=True,
    )
    #: Who added it by hand or import; NULL for intake and migrated leads.
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_leads_created_by_id_users"),
        nullable=True, index=True,
    )
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    #: The earliest open task (see LeadTask), kept here by services.tasks.sync()
    #: so the list, its follow-up filters, sorting and the dashboard stay simple
    #: queries. Never set directly: change the tasks.
    next_action: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    next_action_due: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    last_contacted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    value_estimate: Mapped[float | None] = mapped_column(Float, nullable=True)
    ai_analysis: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    #: Consent to be contacted / to hold their data (DPDP Act 2023, GDPR):
    #: "unknown", "granted" or "withdrawn". `consent_note` says how it was given.
    consent: Mapped[str] = mapped_column(String(16), default="unknown", nullable=False)
    consent_note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id], lazy="selectin")

    @property
    def owner_name(self) -> str:
        return self.owner.label if self.owner else ""

    activities: Mapped[list[LeadActivity]] = relationship(
        back_populates="lead",
        cascade="all, delete-orphan",
        order_by="LeadActivity.occurred_at.desc(), LeadActivity.id.desc()",
    )
    tasks: Mapped[list[LeadTask]] = relationship(
        back_populates="lead",
        cascade="all, delete-orphan",
        order_by="LeadTask.id",
    )


class LeadActivity(Base, IdMixin):
    """One entry on a lead's timeline: a logged touch or a recorded change.

    Doubles as the audit trail — every status change lands here with who did it.
    """

    __tablename__ = "lead_activities"

    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lead_id: Mapped[int] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(32), default=ActivityKind.NOTE, nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    actor_label: Mapped[str] = mapped_column(String(200), default="system", nullable=False)
    meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    #: The upstream record behind this entry, when it came from intake. Lets a
    #: message merged into an existing lead be recognised if it is sent again.
    external_ref: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )

    lead: Mapped[Lead] = relationship(back_populates="activities")


class LeadTask(Base, IdMixin, TimestampMixin):
    """One thing to do for a lead: "Send the brochure", due Friday, for Riya.

    A lead has any number. The earliest open one is mirrored on the lead as
    `next_action` / `next_action_due`, which drives the follow-up counts.
    """

    __tablename__ = "lead_tasks"

    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lead_id: Mapped[int] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE", name="fk_lead_tasks_lead_id_leads"),
        nullable=False, index=True,
    )
    title: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    due: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    #: Who should do it; must be able to see the lead. NULL: nobody yet.
    assignee_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_lead_tasks_assignee_id_users"),
        nullable=True, index=True,
    )
    done_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    done_by_label: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    created_by_label: Mapped[str] = mapped_column(String(200), default="", nullable=False)

    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id], lazy="selectin")
    lead: Mapped[Lead] = relationship(back_populates="tasks")

    @property
    def assignee_name(self) -> str:
        return self.assignee.label if self.assignee else ""

    @property
    def is_open(self) -> bool:
        return self.done_at is None

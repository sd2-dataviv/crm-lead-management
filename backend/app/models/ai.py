"""The AI assistant's work queue, which is also its record of what it produced."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, utcnow


class AIJob(Base, IdMixin):
    """One piece of AI work: queued, run once by the worker, kept as the record.

    A call to the model takes seconds (more when it is cold), so no request
    waits for one: the API queues a job and the browser polls it. Every result
    keeps the model, prompt version and a hash of the exact input (AI-11), so
    any output can be traced to what produced it.

    Jobs about a lead are deleted with the lead, so erasing a person erases
    what the AI wrote about them too.
    """

    __tablename__ = "ai_jobs"
    __table_args__ = (
        Index("ix_ai_jobs_queue", "status", "run_after"),
        Index("ix_ai_jobs_org_created", "organization_id", "created_at"),
        Index("ix_ai_jobs_lead_kind", "lead_id", "kind"),
    )

    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE", name="fk_ai_jobs_lead_id_leads"), nullable=True
    )
    #: score | summary | draft | ask | themes | prospect_fit
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    #: queued | running | done | failed | skipped
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    #: Higher runs first: someone waiting on screen beats background scoring.
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    #: Why it was queued, e.g. "created", "activity", "requested", "backlog".
    trigger: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    requested_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_ai_jobs_requested_by_id_users"), nullable=True
    )
    requested_by_label: Mapped[str] = mapped_column(String(200), default="system", nullable=False)
    #: What was asked: a draft's channel and goal, a question, ...
    params: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    run_after: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: Shown to people, so plain words, never a traceback.
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)

    # ---- the record (AI-11)
    model: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    #: SHA-256 of model + prompt + input. Equal hashes mean an identical call,
    #: so the earlier answer is reused instead of asking the model again.
    input_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    output: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # ---- human review (drafts): nothing is sent without a person
    #: "" | "sent" | "discarded"
    review: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    reviewed_by_label: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    @property
    def finished(self) -> bool:
        return self.status in ("done", "failed", "skipped")

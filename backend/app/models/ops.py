"""Operational records: the audit log, intake keys and the erasure block list."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, utcnow


class AuditEvent(Base, IdMixin):
    """Who did what to which record, for security-relevant actions.

    The lead timeline already records the *work* on a lead. This records
    access and administration: views, exports, imports, deletions, erasure,
    settings, intake keys, backups and refused attempts.

    It never holds a lead's personal data — targets are ids, details are
    counts and settings — so erasing a person leaves nothing of them here.
    """

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_org_occurred", "organization_id", "occurred_at"),)

    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_audit_events_actor_id_users"),
        nullable=True, index=True,
    )
    #: A person's name, or "intake key: <name>", or "system". Kept as text so
    #: the record survives the user row.
    actor_label: Mapped[str] = mapped_column(String(200), default="system", nullable=False)
    #: Dotted verb, e.g. "lead.export", "intake_key.revoke", "auth.forbidden".
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    summary: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    #: Best effort: behind proxies this is what the nearest one reported.
    ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class IntakeKey(Base, IdMixin):
    """A secret one source system uses to push leads (X-Intake-Token).

    Only a SHA-256 of the key is stored; the key itself is shown once, when it
    is created. Keys are 256-bit random, so an unsalted hash is not guessable.
    """

    __tablename__ = "intake_keys"

    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: The source it is for, e.g. "ai-marketing-os" or "website form".
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    #: First characters of the key, to tell keys apart in lists and logs.
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_intake_keys_created_by_id_users"),
        nullable=True,
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    use_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    #: Set when rotated: the old key keeps working until then, so the sender
    #: can switch over without dropping leads.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    def is_active(self, now: datetime | None = None) -> bool:
        now = now or utcnow()
        return self.revoked_at is None and (self.expires_at is None or self.expires_at > now)

    @property
    def state(self) -> str:
        if self.revoked_at is not None:
            return "revoked"
        if self.expires_at is not None:
            return "expiring" if self.expires_at > utcnow() else "expired"
        return "active"


class Suppression(Base, IdMixin):
    """Someone who asked to be erased and must not be added back.

    Holds only a SHA-256 of a normalised email, phone or handle, never the
    value, and is checked by intake, import and manual entry.
    """

    __tablename__ = "suppressions"
    __table_args__ = (
        Index("uq_suppressions_org_kind_digest", "organization_id", "kind", "digest", unique=True),
    )

    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    #: "email", "phone" or "handle" (handle digests include the platform).
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin
from app.models.enums import UserRole


class Organization(Base, IdMixin, TimestampMixin):
    """The tenancy boundary: every lead query filters on an organisation id."""

    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    #: Admin override of PROMOTE_THRESHOLD; NULL means "use the setting".
    promote_threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    #: The AI assistant for this organisation (AI_ENABLED must also be true).
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    #: Score new leads, and re-score on new activity, without anyone asking.
    ai_auto_score: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    #: Admin's cap on AI jobs per day; NULL means AI_DAILY_JOB_LIMIT.
    ai_daily_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Give unassigned new leads (intake, CSV) to whoever in the pool has the
    #: fewest open leads.
    auto_assign: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class User(Base, IdMixin, TimestampMixin):
    """A person who has signed in at least once.

    Created on first sign-in from the platform's answer about their token;
    `platform_id` is WorkflowHub's user id (`sub`) and is the join key. The CRM
    never stores a password.
    """

    __tablename__ = "users"

    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform_id: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True, unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    role: Mapped[str] = mapped_column(String(32), default=UserRole.USER, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: In the automatic-assignment pool (chosen by an admin).
    takes_new_leads: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    #: When automatic assignment last gave them a lead: breaks ties fairly.
    last_assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    @property
    def is_admin(self) -> bool:
        return self.role == UserRole.ADMIN

    @property
    def label(self) -> str:
        """How this person is named on timelines."""
        return self.full_name or self.email or f"User {self.id}"

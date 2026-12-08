"""The Lead Finder: saved searches for companies, and the prospects they find.

A search describes a kind of business in an area ("coaching centres in
Hyderabad") and who is a good customer. Running it asks OpenStreetMap for
matching businesses, reads each one's own website for public business
contacts, and has the AI rate the fit. What it finds waits as a *prospect*
until a person accepts it (it becomes a lead) or dismisses it.

A prospect is keyed on where it came from (`osm:node:123`), so running a
search again never shows the same business twice, dismissed ones included.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class ProspectSearch(Base, IdMixin, TimestampMixin):
    __tablename__ = "prospect_searches"

    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    #: A preset from services/osm.CATEGORIES, or "custom" with `tags`.
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    #: OpenStreetMap tags for a custom search: ["office=it", "craft=*"].
    tags: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    #: A place name OpenStreetMap can find: "Hyderabad", "Andheri, Mumbai".
    area: Mapped[str] = mapped_column(String(200), nullable=False)
    #: Optional words the business name must contain (any of them).
    keywords: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    #: What we sell and who is a good customer: the AI rates fit against it.
    fit_profile: Mapped[str] = mapped_column(Text, default="", nullable=False)
    max_results: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    created_by_label: Mapped[str] = mapped_column(String(200), default="", nullable=False)

    # ---- the last run
    #: idle | running | done | failed
    run_status: Mapped[str] = mapped_column(String(16), default="idle", nullable=False)
    run_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    run_finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    run_by_label: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    #: Shown to people: plain words.
    run_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    #: found, new, known, in_crm, blocked, websites_total, websites_done
    run_counts: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class Prospect(Base, IdMixin, TimestampMixin):
    __tablename__ = "prospects"
    __table_args__ = (
        UniqueConstraint("organization_id", "source_ref", name="uq_prospects_org_source_ref"),
        Index("ix_prospects_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    search_id: Mapped[int | None] = mapped_column(
        ForeignKey("prospect_searches.id", ondelete="SET NULL", name="fk_prospects_search_id_prospect_searches"),
        nullable=True, index=True,
    )
    #: Where it came from, e.g. "osm:node:123". Never shown twice.
    source_ref: Mapped[str] = mapped_column(String(100), nullable=False)
    #: A link a person can open to check the source.
    source_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    address: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    city: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    website: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    #: Business contacts only: role addresses (info@, sales@) and office phones.
    email: Mapped[str] = mapped_column(String(320), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(60), default="", nullable=False)

    #: "" (not yet) | ok | none (no website) | robots (it asks not to be read) | unreachable | refused
    website_status: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    website_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: What the website says about the business (title, description, text), for the AI.
    about: Mapped[str] = mapped_column(Text, default="", nullable=False)

    fit_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    fit_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    industry: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    fit_scored_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    #: new | accepted | dismissed | in_crm (already a lead) | blocked (on the block list)
    status: Mapped[str] = mapped_column(String(16), default="new", nullable=False)
    lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("leads.id", ondelete="SET NULL", name="fk_prospects_lead_id_leads"), nullable=True
    )
    decided_by_label: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    dismiss_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    #: The raw source tags we used, kept for checking where a field came from.
    source_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    @property
    def website_source(self) -> str:
        """Where the website came from: "openstreetmap", "web search", or "" (none)."""
        if not self.website:
            return ""
        return (self.source_data or {}).get("website_from") or "openstreetmap"

    @property
    def web_searched(self) -> bool:
        """A web search for its website was made (found or not)."""
        return bool((self.source_data or {}).get("web_searched"))

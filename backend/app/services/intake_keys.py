"""Per-source intake keys: create, authenticate, rotate, revoke.

A key looks like `crmik_<43 url-safe chars>` (256 random bits). Only its
SHA-256 is stored. Rotation issues a new key and lets the old one keep working
for a grace period, so the sending system can switch without losing leads.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import utcnow
from app.models.ops import IntakeKey

PREFIX = "crmik_"
#: Shown in lists: "crmik_" plus the first six random characters.
SHOWN = len(PREFIX) + 6


def digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def create(db: Session, organization_id: int, name: str, *, created_by_id: int | None) -> tuple[IntakeKey, str]:
    """A new key and its one-time plaintext."""
    raw = PREFIX + secrets.token_urlsafe(32)
    key = IntakeKey(
        organization_id=organization_id,
        name=name.strip()[:100],
        prefix=raw[:SHOWN],
        key_hash=digest(raw),
        created_by_id=created_by_id,
        created_at=utcnow(),
    )
    db.add(key)
    db.flush()
    return key, raw


def rotate(db: Session, key: IntakeKey, *, grace_hours: float, created_by_id: int | None) -> tuple[IntakeKey, str]:
    """Replace `key`. The old one stops working after `grace_hours` (0 = now)."""
    new, raw = create(db, key.organization_id, key.name, created_by_id=created_by_id)
    if grace_hours <= 0:
        key.revoked_at = utcnow()
    else:
        ends = utcnow() + timedelta(hours=grace_hours)
        key.expires_at = min(key.expires_at, ends) if key.expires_at else ends
    return new, raw


def revoke(key: IntakeKey) -> None:
    if key.revoked_at is None:
        key.revoked_at = utcnow()


@dataclass
class Caller:
    """Who is pushing leads: a stored key, or the legacy INTAKE_TOKEN setting."""

    label: str
    key: IntakeKey | None = None

    @property
    def limit_key(self) -> str:
        return f"intake:{self.key.id}" if self.key else "intake:legacy"


LEGACY_LABEL = "INTAKE_TOKEN setting"


def authenticate(db: Session, raw: str) -> Caller | None:
    """The caller for this secret, or None. Records use on success."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.startswith(PREFIX):
        key = db.query(IntakeKey).filter(IntakeKey.key_hash == digest(raw)).first()
        if key is None or not key.is_active():
            return None
        key.last_used_at = utcnow()
        key.use_count = (key.use_count or 0) + 1
        return Caller(label=f"intake key: {key.name}", key=key)
    legacy = settings.INTAKE_TOKEN
    if legacy and secrets.compare_digest(raw.encode(), legacy.encode()):
        return Caller(label=LEGACY_LABEL)
    return None


def any_configured(db: Session, organization_id: int) -> bool:
    if settings.INTAKE_TOKEN:
        return True
    now = utcnow()
    keys = db.query(IntakeKey).filter(IntakeKey.organization_id == organization_id,
                                      IntakeKey.revoked_at.is_(None)).all()
    return any(k.is_active(now) for k in keys)

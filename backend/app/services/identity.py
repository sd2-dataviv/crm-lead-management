"""
Who is acting: users, roles and the organisation.

In production every request carries a WorkflowHub identity, and the platform's
answer about it is synced into a local `User` row (created on first sight).
The role is decided on every sign-in from CRM_ADMIN_EMAILS, so removing an
email from that list takes effect at that person's next request.

In dev mode (AUTH_MODE=dev, local only) every request acts as BOOTSTRAP_EMAIL.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import utcnow
from app.models.enums import UserRole
from app.models.org import Organization, User

#: Used only in dev mode when BOOTSTRAP_EMAIL is blank.
DEFAULT_EMAIL = "owner@localhost"
#: How stale `last_seen_at` may get before a request refreshes it.
TOUCH_SECONDS = 300


def organization(db: Session) -> Organization:
    """The single organisation this deployment serves, created on first use."""
    org = db.query(Organization).order_by(Organization.id).first()
    if org is None:
        org = Organization(name=settings.ORG_NAME or "My Organisation", slug="default")
        db.add(org)
        db.flush()
    return org


def role_for(email: str | None) -> str:
    return UserRole.ADMIN if email and email.lower() in settings.admin_emails else UserRole.USER


def sync_user(db: Session, platform_id: str, email: str | None, name: str | None) -> User:
    """The local row for a platform user: found by platform id, else by email.

    Matching by email links a person to a row that existed before they first
    signed in (e.g. the v1 operator). Commits.
    """
    platform_id = str(platform_id)
    email = (email or "").strip().lower() or None
    user = db.query(User).filter(User.platform_id == platform_id).first()
    if user is None and email:
        user = db.query(User).filter(User.email == email, User.platform_id.is_(None)).first()
    if user is None:
        user = User(organization_id=organization(db).id, platform_id=platform_id)
        db.add(user)

    user.platform_id = platform_id
    if email and user.email != email:
        # Another row may hold this email (a stale record); never break uniqueness.
        clash = db.query(User).filter(User.email == email)
        if user.id:
            clash = clash.filter(User.id != user.id)
        if clash.first() is None:
            user.email = email
    if name and name.strip():
        user.full_name = name.strip()[:200]
    elif not user.full_name and email:
        user.full_name = email.split("@")[0].replace(".", " ").title()
    user.role = role_for(user.email)
    return _touch(db, user)


def _touch(db: Session, user: User) -> User:
    """Commit only when something changed, or "last seen" is stale.

    This runs on every request, so it must not write every time.
    """
    now = utcnow()
    if user.last_seen_at is None or (now - user.last_seen_at).total_seconds() > TOUCH_SECONDS:
        user.last_seen_at = now
    # `dirty` includes rows merely re-assigned the same value; is_modified does not.
    if db.new or any(db.is_modified(row) for row in db.dirty):
        db.commit()
        db.refresh(user)
    return user


def dev_user(db: Session, act_as: str | None = None) -> User:
    """Dev mode: the configured operator, created if missing. Commits.

    `act_as` (the X-Dev-User header) switches to another person by email, with
    the role CRM_ADMIN_EMAILS gives them — how browser tests and local testing
    see the app as a user. Dev mode has no sign-in at all, so this opens nothing
    that was not already open; in platform mode the header is ignored.
    """
    bootstrap = (settings.BOOTSTRAP_EMAIL or "").strip().lower() or DEFAULT_EMAIL
    email = (act_as or "").strip().lower()[:320] or bootstrap
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        name = settings.BOOTSTRAP_NAME.strip() if email == bootstrap else ""
        user = User(
            organization_id=organization(db).id,
            email=email,
            full_name=name or email.split("@")[0].replace(".", " ").replace("_", " ").title(),
        )
        db.add(user)
    user.role = settings.DEV_ROLE if email == bootstrap else role_for(email)
    return _touch(db, user)


def label(user: User) -> str:
    """How a user is named on the activity trail."""
    return user.label

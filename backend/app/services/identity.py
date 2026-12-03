"""
The single operator identity, configured in `.env`.

There is no login: the app is a single-tenant tool and every request acts as
the user named by BOOTSTRAP_EMAIL. The row is created on first use so that the
activity trail still has a real `User` to attribute actions to.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.enums import UserRole
from app.models.org import Organization, User

#: Used only when BOOTSTRAP_EMAIL is blank.
DEFAULT_EMAIL = "owner@localhost"


def _organization(db: Session) -> Organization:
    org = db.query(Organization).order_by(Organization.id).first()
    if org is None:
        org = Organization(name=settings.ORG_NAME or "My Organisation", slug="default")
        db.add(org)
        db.flush()
    return org


def env_user(db: Session) -> User:
    """The configured user, created in the first organisation if missing.

    Flushes but does not commit — the caller owns the transaction.
    """
    email = (settings.BOOTSTRAP_EMAIL or "").strip().lower()
    if email:
        user = db.query(User).filter(User.email == email).first()
    else:
        # No email configured: whoever already exists, else a placeholder owner.
        user = db.query(User).order_by(User.id).first()
        email = DEFAULT_EMAIL
    if user:
        return user

    org = _organization(db)
    user = User(
        organization_id=org.id,
        email=email,
        full_name=settings.BOOTSTRAP_NAME.strip()
        or email.split("@")[0].replace(".", " ").title(),
        role=UserRole.OWNER,
    )
    db.add(user)
    db.flush()
    return user


def label(user: User) -> str:
    """How a user is named on the activity trail."""
    return user.full_name or user.email

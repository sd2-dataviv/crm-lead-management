"""People who can own leads: everyone who has signed in at least once."""

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.db.session import get_db
from app.models.org import User

router = APIRouter(prefix="/users", tags=["users"])


class UserListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    full_name: str
    email: str | None
    role: str
    is_active: bool
    last_seen_at: datetime | None


@router.get("", response_model=list[UserListItem])
def list_users(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Admin only — for the owner picker and the owner filter."""
    return (
        db.query(User)
        .filter(User.organization_id == admin.organization_id)
        .order_by(User.is_active.desc(), User.full_name)
        .all()
    )

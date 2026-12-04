"""Reports: trends, source and platform performance, time in stage, forecast
and people. Admins see the organisation; a user sees their own leads."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.org import User
from app.services import reports

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("")
def get_report(
    days: int = Query(90, ge=7, le=730, description="How far back the trends and performance look."),
    period: Literal["week", "month"] = "week",
    today: date | None = Query(None, description="The caller's local date; defaults to the server's."),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return reports.report(db, user, days=days, period=period, today=today)

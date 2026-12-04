"""Reports: how the funnel moves over time, which sources pay, where leads
stall, what the open pipeline is likely worth, and how each person is doing.

Everything is computed from what the CRM already records: each lead's
creation, its value, and the timeline's stage changes (who moved what, when).
A person sees figures for the leads they can see. Two things use the whole
organisation's history because they are rates, not records — the win
probability per stage (forecast) and the usual time in a stage ("stuck"):
a user's own handful of closed leads would make both noise.

Leads moved in v1 or migrated from ai-marketing-os may lack their early
stage changes; they count from the first change the timeline has.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import median

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.enums import CONTACT_KINDS, OPEN_STATUSES, ActivityKind, LeadStatus
from app.models.lead import Lead, LeadActivity, LeadTask
from app.models.org import User
from app.services.leads_service import visibility

#: Below this many examples a rate or a "usual time" is not trusted.
MIN_HISTORY = 5
#: When there is too little history to say what "usual" is.
DEFAULT_STUCK_DAYS = 14
OPEN = [str(s) for s in OPEN_STATUSES]
CLOSED = [LeadStatus.CONVERTED.value, LeadStatus.LOST.value, LeadStatus.DISQUALIFIED.value]
PASSED_REVIEW = {LeadStatus.QUALIFIED.value, LeadStatus.CONTACTED.value, LeadStatus.CONVERTED.value}


def _round(value: float | None, places: int = 1) -> float | None:
    return None if value is None else round(value, places)


def _pct(part: int, whole: int) -> float | None:
    return round(part / whole * 100, 1) if whole else None


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def bucket_start(day: date, period: str) -> date:
    return day - timedelta(days=day.weekday()) if period == "week" else day.replace(day=1)


def _next_bucket(start: date, period: str) -> date:
    if period == "week":
        return start + timedelta(days=7)
    return (start.replace(day=28) + timedelta(days=4)).replace(day=1)


def _label(start: date, period: str) -> str:
    return f"{start.day} {start:%b}" if period == "week" else f"{start:%b %Y}"


class _Data:
    """Everything the reports need, loaded once."""

    def __init__(self, db: Session, user: User):
        org = user.organization_id
        self.leads = {
            row.id: row for row in db.query(
                Lead.id, Lead.name, Lead.created_at, Lead.status, Lead.source, Lead.platform,
                Lead.owner_id, Lead.value_estimate, Lead.converted_at,
            ).filter(Lead.organization_id == org)
        }
        seen = visibility(user)
        if seen is None:
            self.visible = set(self.leads)
        else:
            self.visible = {lid for (lid,) in db.query(Lead.id).filter(Lead.organization_id == org, seen)}
        self.events: dict[int, list[tuple[datetime, str, str]]] = defaultdict(list)
        for lead_id, at, meta in (db.query(LeadActivity.lead_id, LeadActivity.occurred_at, LeadActivity.meta)
                                  .filter(LeadActivity.organization_id == org,
                                          LeadActivity.kind == ActivityKind.STATUS)
                                  .order_by(LeadActivity.occurred_at, LeadActivity.id)):
            meta = meta or {}
            if meta.get("to"):
                self.events[lead_id].append((at, str(meta.get("from") or ""), str(meta["to"])))
        self.first_contact: dict[int, datetime] = dict(
            db.query(LeadActivity.lead_id, func.min(LeadActivity.occurred_at))
            .filter(LeadActivity.organization_id == org,
                    LeadActivity.kind.in_([str(k) for k in CONTACT_KINDS]))
            .group_by(LeadActivity.lead_id).all()
        )
        for lead_id, events in self.events.items():
            for at, _, to in events:
                if to == LeadStatus.CONTACTED and (lead_id not in self.first_contact
                                                   or at < self.first_contact[lead_id]):
                    self.first_contact[lead_id] = at
                    break
        self.people = {u.id: u.label for u in db.query(User).filter(User.organization_id == org)}

    def stays(self, lead_id: int) -> list[tuple[str, datetime, datetime | None]]:
        """(stage, entered, left) for each stage the lead has been in; the last is still open."""
        lead = self.leads[lead_id]
        events = self.events.get(lead_id, [])
        stage = (events[0][1] or LeadStatus.NEW.value) if events else lead.status
        entered = lead.created_at
        out = []
        for at, _, to in events:
            out.append((stage, entered, at))
            stage, entered = to, at
        out.append((stage, entered, None))
        return out


# --------------------------------------------------------------------- trends
def trends(data: _Data, since: date, today: date, period: str) -> list[dict]:
    starts = []
    cursor = bucket_start(since, period)
    while cursor <= today:
        starts.append(cursor)
        cursor = _next_bucket(cursor, period)
    rows = {s: {"start": s.isoformat(), "label": _label(s, period), "created": 0, "qualified": 0,
                "converted": 0, "lost": 0, "disqualified": 0, "won_value": 0.0} for s in starts}

    def row_for(day: date):
        return rows.get(bucket_start(day, period)) if since <= day <= today else None

    for lead_id in data.visible:
        lead = data.leads[lead_id]
        if (row := row_for(lead.created_at.date())) is not None:
            row["created"] += 1
        for at, source, to in data.events.get(lead_id, []):
            row = row_for(at.date())
            if row is None:
                continue
            if source == LeadStatus.NEW and to in PASSED_REVIEW:
                row["qualified"] += 1
            if to == LeadStatus.CONVERTED:
                row["converted"] += 1
                row["won_value"] += lead.value_estimate or 0.0
            elif to == LeadStatus.LOST:
                row["lost"] += 1
            elif to == LeadStatus.DISQUALIFIED:
                row["disqualified"] += 1
    out = []
    for start in starts:
        row = rows[start]
        row["won_value"] = round(row["won_value"], 2)
        row["win_rate"] = _pct(row["converted"], row["converted"] + row["lost"])
        out.append(row)
    return out


# -------------------------------------------------------------------- sources
def performance(data: _Data, since: date, today: date, field: str) -> list[dict]:
    """Leads created in the range, grouped by source or platform."""
    groups: dict[str, list] = defaultdict(list)
    for lead_id in data.visible:
        lead = data.leads[lead_id]
        if since <= lead.created_at.date() <= today:
            groups[getattr(lead, field) or ""].append(lead)
    out = []
    for key, leads in groups.items():
        won = [l for l in leads if l.status == LeadStatus.CONVERTED]
        won_values = [l.value_estimate for l in won if l.value_estimate]
        days = [(l.converted_at - l.created_at).total_seconds() / 86400 for l in won if l.converted_at]
        out.append({
            "key": key,
            "leads": len(leads),
            "open": sum(l.status in OPEN for l in leads),
            "converted": len(won),
            "lost": sum(l.status in (LeadStatus.LOST, LeadStatus.DISQUALIFIED) for l in leads),
            "conversion_rate": _pct(len(won), len(leads)),
            "won_value": round(sum(won_values), 2),
            "average_deal": round(sum(won_values) / len(won_values), 2) if won_values else None,
            "median_days_to_convert": _round(median(days)) if days else None,
            "open_value": round(sum(l.value_estimate or 0 for l in leads if l.status in OPEN), 2),
        })
    out.sort(key=lambda r: (-r["won_value"], -r["leads"], r["key"]))
    return out


# --------------------------------------------------------------- time in stage
def time_in_stage(data: _Data, since: date, now: datetime) -> dict:
    finished: dict[str, list[float]] = defaultdict(list)
    current: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for lead_id in data.leads:
        for stage, entered, left in data.stays(lead_id):
            if stage not in OPEN:
                continue
            if left is not None:
                if left.date() >= since:
                    finished[stage].append((left - entered).total_seconds() / 86400)
            elif lead_id in data.visible and data.leads[lead_id].status == stage:
                current[stage].append((lead_id, (now - entered).total_seconds() / 86400))

    stages, stuck = [], []
    for stage in OPEN:
        done = finished.get(stage, [])
        here = current.get(stage, [])
        enough = len(done) >= MIN_HISTORY
        threshold = max(1.0, _quantile(done, 0.75)) if enough else float(DEFAULT_STUCK_DAYS)
        over = [(lid, days) for lid, days in here if days > threshold]
        stages.append({
            "stage": stage,
            "moved_on": len(done),
            "median_days": _round(median(done)) if done else None,
            "p75_days": _round(_quantile(done, 0.75)) if done else None,
            "average_days": _round(sum(done) / len(done)) if done else None,
            "now_in_stage": len(here),
            "now_median_days": _round(median(d for _, d in here)) if here else None,
            "stuck_after_days": _round(threshold),
            "stuck_basis": "history" if enough else "default",
            "stuck": len(over),
        })
        for lid, days in over:
            lead = data.leads[lid]
            stuck.append({"id": lid, "name": lead.name, "stage": stage, "days": _round(days),
                          "usual_days": _round(threshold), "owner_name": data.people.get(lead.owner_id, "")})
    stuck.sort(key=lambda s: -(s["days"] / max(s["usual_days"], 1)))
    return {"stages": stages, "stuck_leads": stuck[:25], "stuck_total": len(stuck)}


# ------------------------------------------------------------------- forecast
def forecast(data: _Data) -> dict:
    """Open value weighted by how often leads that reached each stage went on to win."""
    reached_won: dict[str, int] = defaultdict(int)
    reached_closed: dict[str, int] = defaultdict(int)
    closed = won = 0
    for lead_id, lead in data.leads.items():
        if lead.status not in CLOSED:
            continue
        closed += 1
        won += lead.status == LeadStatus.CONVERTED
        for stage in {s for s, _, _ in data.stays(lead_id)}:
            if stage in OPEN:
                reached_closed[stage] += 1
                reached_won[stage] += lead.status == LeadStatus.CONVERTED
    overall = won / closed if closed >= MIN_HISTORY else None

    stages, open_value, weighted_total, unvalued = [], 0.0, 0.0, 0
    for stage in OPEN:
        basis = reached_closed.get(stage, 0)
        if basis >= MIN_HISTORY:
            probability, source = reached_won.get(stage, 0) / basis, "stage"
        else:
            probability, source = overall, ("overall" if overall is not None else "none")
        leads = [data.leads[i] for i in data.visible if data.leads[i].status == stage]
        value = sum(l.value_estimate or 0 for l in leads)
        without = sum(1 for l in leads if not l.value_estimate)
        weighted = value * probability if probability is not None else None
        open_value += value
        unvalued += without
        weighted_total += weighted or 0.0
        stages.append({"stage": stage, "leads": len(leads), "value": round(value, 2), "without_value": without,
                       "probability": _round(probability * 100 if probability is not None else None),
                       "probability_basis": source, "closed_examples": basis,
                       "weighted_value": round(weighted, 2) if weighted is not None else None})
    return {"stages": stages, "open_value": round(open_value, 2), "weighted_value": round(weighted_total, 2),
            "leads_without_value": unvalued, "closed_history": closed,
            "overall_win_rate": _round(overall * 100) if overall is not None else None}


# --------------------------------------------------------------------- people
def people(db: Session, data: _Data, user: User, since: date, today: date) -> list[dict]:
    rows: dict[int | None, dict] = {}

    def row(owner_id):
        if owner_id not in rows:
            rows[owner_id] = {"owner_id": owner_id,
                              "name": data.people.get(owner_id, "Unassigned") if owner_id else "Unassigned",
                              "open": 0, "new": 0, "converted": 0, "lost": 0, "won_value": 0.0,
                              "overdue_tasks": 0, "_contact_hours": [], "not_contacted": 0}
        return rows[owner_id]

    for lead_id in data.visible:
        lead = data.leads[lead_id]
        r = row(lead.owner_id)
        if lead.status in OPEN:
            r["open"] += 1
        if since <= lead.created_at.date() <= today:
            r["new"] += 1
            if lead_id in data.first_contact:
                r["_contact_hours"].append((data.first_contact[lead_id] - lead.created_at).total_seconds() / 3600)
            elif lead.status in OPEN:
                r["not_contacted"] += 1
        for at, _, to in data.events.get(lead_id, []):
            if since <= at.date() <= today:
                if to == LeadStatus.CONVERTED:
                    r["converted"] += 1
                    r["won_value"] += lead.value_estimate or 0.0
                elif to == LeadStatus.LOST:
                    r["lost"] += 1

    overdue = (db.query(LeadTask.assignee_id, func.count(LeadTask.id))
               .join(Lead, Lead.id == LeadTask.lead_id)
               .filter(LeadTask.organization_id == user.organization_id, LeadTask.done_at.is_(None),
                       LeadTask.due < today, Lead.status.in_(OPEN))
               .group_by(LeadTask.assignee_id))
    if (seen := visibility(user)) is not None:
        overdue = overdue.filter(seen)
    for assignee_id, count in overdue:
        if assignee_id in rows or user.is_admin:
            row(assignee_id)["overdue_tasks"] = int(count)

    out = []
    for r in rows.values():
        if not user.is_admin and r["owner_id"] != user.id:
            continue  # a user's report is about them; leads they created for others are counted above
        hours = r.pop("_contact_hours")
        r["won_value"] = round(r["won_value"], 2)
        r["win_rate"] = _pct(r["converted"], r["converted"] + r["lost"])
        r["median_hours_to_first_contact"] = _round(median(hours)) if hours else None
        out.append(r)
    out.sort(key=lambda r: (r["owner_id"] is None, -r["won_value"], -r["open"], r["name"]))
    return out


# --------------------------------------------------------------------- entry
def report(db: Session, user: User, *, days: int, period: str, today: date | None = None) -> dict:
    today = today or date.today()
    since = today - timedelta(days=days - 1)
    data = _Data(db, user)
    return {
        "range": {"since": since.isoformat(), "until": today.isoformat(), "days": days, "period": period},
        "scope": "organisation" if user.is_admin else "yours",
        "leads_in_scope": len(data.visible),
        "generated_at": utcnow().isoformat() + "Z",
        "trends": trends(data, since, today, period),
        "by_source": performance(data, since, today, "source"),
        "by_platform": performance(data, since, today, "platform"),
        "time_in_stage": time_in_stage(data, since, utcnow()),
        "forecast": forecast(data),
        "people": people(db, data, user, since, today),
    }

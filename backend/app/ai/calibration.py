"""Calibration (AI-2): does the score predict what people decide?

Uses the human decisions the CRM already records. A lead someone moved past
"new" was reviewed; it *passed* unless they disqualified it, and it *won* if
it converted. The score that counts is the one the lead had when the decision
was made (recorded on the stage change since v2 phase 3; older decisions fall
back to the current score).

Reports, without any model call:

- pass and win rates per score band;
- AUC: the chance a lead that passed review scored higher than one that did
  not (0.5 is a coin toss, 1.0 perfect);
- the threshold that best separates them (Youden's J), as a suggestion for the
  promotion threshold — an admin applies it, nothing changes on its own;
- the same per month, to show whether the score is getting better or worse.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.enums import ActivityKind, LeadStatus
from app.models.lead import Lead, LeadActivity

BANDS = [(0, 20), (20, 40), (40, 55), (55, 70), (70, 85), (85, 101)]
#: Decisions needed on each side before suggesting a threshold.
MIN_EACH_SIDE = 10
THRESHOLDS = range(10, 95, 5)


def _auc(passed: list[float], failed: list[float]) -> float | None:
    if not passed or not failed:
        return None
    wins = 0.0
    for p in passed:
        for f in failed:
            wins += 1.0 if p > f else 0.5 if p == f else 0.0
    return round(wins / (len(passed) * len(failed)), 3)


def decisions(db: Session, organization_id: int) -> list[dict]:
    leads = (db.query(Lead).filter(Lead.organization_id == organization_id, Lead.status != LeadStatus.NEW).all())
    if not leads:
        return []
    # The score at the first decision, from the stage change that recorded it.
    at_decision: dict[int, float] = {}
    rows = (db.query(LeadActivity.lead_id, LeadActivity.meta)
            .filter(LeadActivity.organization_id == organization_id, LeadActivity.kind == ActivityKind.STATUS)
            .order_by(LeadActivity.occurred_at, LeadActivity.id))
    for lead_id, meta in rows:
        if lead_id not in at_decision and isinstance(meta, dict) and meta.get("from") == "new" \
                and isinstance(meta.get("score"), (int, float)):
            at_decision[lead_id] = float(meta["score"])
    out = []
    for lead in leads:
        out.append({
            "lead_id": lead.id,
            "score": at_decision.get(lead.id, lead.score),
            "score_at_decision": lead.id in at_decision,
            "passed": lead.status != LeadStatus.DISQUALIFIED,
            "won": lead.status == LeadStatus.CONVERTED,
            "decided_at": lead.qualified_at or lead.updated_at,
            "ai_scored": lead.score_source == "ai",
        })
    return out


def _suggest(rows: list[dict]) -> dict | None:
    passed = [r["score"] for r in rows if r["passed"]]
    failed = [r["score"] for r in rows if not r["passed"]]
    if len(passed) < MIN_EACH_SIDE or len(failed) < MIN_EACH_SIDE:
        return None
    best = None
    for t in THRESHOLDS:
        tpr = sum(s >= t for s in passed) / len(passed)
        fpr = sum(s >= t for s in failed) / len(failed)
        j = tpr - fpr
        if best is None or j > best["j"]:
            best = {"threshold": t, "j": round(j, 3), "keeps_passed": round(tpr * 100), "lets_in_failed": round(fpr * 100)}
    return best


def report(db: Session, organization_id: int, current_threshold: float) -> dict:
    rows = decisions(db, organization_id)
    passed = [r["score"] for r in rows if r["passed"]]
    failed = [r["score"] for r in rows if not r["passed"]]

    bands = []
    for lo, hi in BANDS:
        inside = [r for r in rows if lo <= r["score"] < hi]
        bands.append({
            "band": f"{lo}–{min(hi, 100) if hi <= 100 else 100}",
            "from": lo, "to": min(hi, 100),
            "decided": len(inside),
            "pass_rate": round(sum(r["passed"] for r in inside) / len(inside) * 100) if inside else None,
            "win_rate": round(sum(r["won"] for r in inside) / len(inside) * 100) if inside else None,
        })

    agree = None
    if rows:
        agree = round(sum((r["score"] >= current_threshold) == r["passed"] for r in rows) / len(rows) * 100)

    monthly: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        when: datetime | None = r["decided_at"]
        if when:
            monthly[when.strftime("%Y-%m")].append(r)
    months = []
    for month in sorted(monthly)[-6:]:
        group = monthly[month]
        months.append({
            "month": month,
            "decided": len(group),
            "auc": _auc([r["score"] for r in group if r["passed"]], [r["score"] for r in group if not r["passed"]]),
            "pass_rate": round(sum(r["passed"] for r in group) / len(group) * 100),
        })

    suggestion = _suggest(rows)
    return {
        "decided": len(rows),
        "passed": len(passed),
        "disqualified": len(failed),
        "won": sum(r["won"] for r in rows),
        "with_score_at_decision": sum(r["score_at_decision"] for r in rows),
        "ai_scored": sum(r["ai_scored"] for r in rows),
        "auc": _auc(passed, failed),
        "current_threshold": current_threshold,
        "agreement_at_current": agree,
        "bands": bands,
        "months": months,
        "suggestion": suggestion,
        "needed_each_side": MIN_EACH_SIDE,
    }

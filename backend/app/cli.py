"""Operator commands.

    python -m app.cli migrate
    python -m app.cli import-marketing-os path/to/marketing_os.db
    python -m app.cli seed-demo
    python -m app.cli ai-eval [--only score,ask]
"""

from __future__ import annotations

import argparse
from datetime import date, timedelta

from app.db import migrate
from app.db.session import SessionLocal
from app.main import run_pending_migrations
from app.models.lead import Lead
from app.schemas.lead import IntakeItem
from app.services import leads_service, marketing_os_import
from app.services.identity import dev_user, label, organization

DEMO_SIGNALS = [
    dict(name="Priya Nair", handle="priya.designs", platform="instagram", kind="message", score=88,
         category="lead", message="Hi! What does the 12-week data science course cost, and is there an EMI option?",
         score_reason="Asks for price and payment terms — direct purchase intent.", interest="Data science course pricing"),
    dict(name="Rahul Mehta", handle="rahulmehta", platform="linkedin", kind="comment", score=74,
         category="lead", company="Finlytics", message="We're looking to upskill a team of 15 analysts. Do you run corporate batches?",
         score_reason="Team purchase, names a headcount.", interest="Corporate training for 15"),
    dict(name="Ananya Rao", handle="ananya_r", platform="instagram", kind="comment", score=62,
         message="Is the weekend batch still open for January?", score_reason="Asks about availability.",
         interest="Weekend batch availability"),
    dict(name="Karthik Iyer", email="karthik.iyer@example.com", platform="facebook", handle="karthik.iyer.52",
         kind="message", score=81, category="lead", message="Please call me about the placement programme. I can start next month.",
         score_reason="Requests a call and gives a start date.", interest="Placement programme"),
    dict(name="Sneha Kulkarni", handle="snehak", platform="facebook", kind="comment", score=57,
         message="Do you offer any scholarship for students?", score_reason="Price-sensitive enquiry.",
         interest="Scholarships"),
    dict(name="Vikram Shah", email="vikram@example.org", kind="web_form", score=70, category="lead",
         company="Shah Exports", message="Need a quote for an AI workshop for our management team.",
         score_reason="Explicit quote request.", interest="AI workshop quote"),
    dict(name="Meera Pillai", handle="meera.codes", platform="instagram", kind="comment", score=40,
         message="Loved this reel!", score_reason="Praise, no intent."),
]


def seed_demo() -> dict:
    """A small, realistic funnel to click around in. Safe to run twice."""
    db = SessionLocal()
    try:
        # Demo data is assigned to the BOOTSTRAP_EMAIL operator.
        user = dev_user(db)
        org_id, me = user.organization_id, label(user)
        items = [IntakeItem(external_ref=f"demo:{i}", **signal) for i, signal in enumerate(DEMO_SIGNALS)]
        result = leads_service.intake(db, org_id, items, actor_label="demo intake")
        result.pop("lead_ids", None)
        if not result["created"]:
            return result

        def lead(n: int) -> Lead:
            return db.query(Lead).filter(Lead.organization_id == org_id, Lead.external_ref == f"demo:{n}").one()

        today = date.today()
        leads_service.update_lead(db, lead(0), {"owner_id": user.id, "value_estimate": 45000, "next_action": "Send fee structure and EMI plan", "next_action_due": today}, actor_label=me)
        leads_service.set_status(db, lead(0), "qualified", actor_label=me)
        leads_service.update_lead(db, lead(1), {"owner_id": user.id, "value_estimate": 600000, "next_action": "Share corporate proposal", "next_action_due": today - timedelta(days=2)}, actor_label=me)
        leads_service.set_status(db, lead(1), "qualified", actor_label=me)
        leads_service.add_activity(db, lead(1), "call", "Spoke to Rahul — wants a proposal covering SQL and Power BI.", actor_label=me)
        leads_service.set_status(db, lead(1), "contacted", actor_label=me)
        leads_service.update_lead(db, lead(3), {"owner_id": user.id, "value_estimate": 80000}, actor_label=me)
        leads_service.set_status(db, lead(3), "qualified", actor_label=me)
        leads_service.set_status(db, lead(3), "contacted", actor_label=me)
        leads_service.set_status(db, lead(3), "converted", actor_label=me)
        leads_service.set_status(db, lead(4), "disqualified", actor_label=me, reason="Looking for a free seat only — outside what we offer.")
        leads_service.update_lead(db, lead(5), {"value_estimate": 150000, "next_action": "Email workshop quote", "next_action_due": today + timedelta(days=3)}, actor_label=me)
        return result
    finally:
        db.close()


def ai_eval(only: set[str] | None) -> int:
    """Print each case's result; exit status 1 if any failed."""
    from app.ai import evals

    report = evals.run(only)
    print(f"Model {report['model']} · prompts {', '.join(report['versions'].values())}")
    for r in report["results"]:
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"  {mark}  {r['kind']:<8} {r['case']:<38} {r['seconds']:>5}s  {r['problem']}")
    print(f"{report['passed']}/{report['total']} passed")
    return 0 if report["passed"] == report["total"] else 1


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="Apply pending database migrations.")
    migrate_os = commands.add_parser("import-marketing-os", help="Copy leads from an ai-marketing-os SQLite database.")
    migrate_os.add_argument("path", help="Path to marketing_os.db")
    commands.add_parser("seed-demo", help="Load a handful of example leads.")
    evals = commands.add_parser("ai-eval", help="Run the AI evaluation set against the configured model.")
    evals.add_argument("--only", default="", help="Comma-separated task kinds: score, ask, draft, summary, themes.")
    args = parser.parse_args()

    if args.command == "ai-eval":
        raise SystemExit(ai_eval({k.strip() for k in args.only.split(",") if k.strip()} or None))

    if args.command == "migrate":
        # Always migrates, under the same lock as startup — this is the
        # separate step to use when RUN_MIGRATIONS=false.
        migrate.upgrade()
        print("Database schema is up to date.")
        return
    run_pending_migrations()
    if args.command == "seed-demo":
        print(seed_demo())
        return

    db = SessionLocal()
    try:
        org = organization(db)
        db.commit()
        print(marketing_os_import.import_database(db, org.id, args.path))
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        db.close()


if __name__ == "__main__":
    main()

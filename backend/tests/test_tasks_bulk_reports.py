"""Phase 4: tasks per lead, automatic assignment, bulk actions and reports."""

import io
from datetime import date, datetime, timedelta

from app.models.lead import Lead, LeadActivity
from app.models.ops import AuditEvent
from tests.conftest import ADMIN, USER, USER2

API = "/api/v1/leads"
INTAKE = "/api/v1/intake/leads"
TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def add_task(client, lead_id, headers=None, **body):
    body.setdefault("title", "Call back")
    return client.post(f"{API}/{lead_id}/tasks", json=body, headers=headers)


def move(client, lead_id, status, reason=""):
    return client.post(f"{API}/{lead_id}/status", json={"status": status, "reason": reason})


# ---------------------------------------------------------------------- tasks
def test_the_earliest_open_task_is_the_leads_next_action(client, make):
    lead = make()
    add_task(client, lead["id"], title="Send brochure", due=day(5))
    add_task(client, lead["id"], title="No date yet")
    detail = add_task(client, lead["id"], title="Call today", due=day(0)).json()
    assert (detail["next_action"], detail["next_action_due"]) == ("Call today", day(0))

    first = next(t for t in detail["tasks"] if t["title"] == "Call today")
    detail = client.patch(f"{API}/{lead['id']}/tasks/{first['id']}", json={"done": True}).json()
    assert (detail["next_action"], detail["next_action_due"]) == ("Send brochure", day(5))
    assert detail["activities"][0]["body"] == "Task done: Call today."
    assert next(t for t in detail["tasks"] if t["id"] == first["id"])["done_by_label"] == "Test Operator"

    brochure = next(t for t in detail["tasks"] if t["title"] == "Send brochure")
    detail = client.delete(f"{API}/{lead['id']}/tasks/{brochure['id']}").json()
    # Undated tasks come last, but still count as the next action.
    assert (detail["next_action"], detail["next_action_due"]) == ("No date yet", None)
    undated = next(t for t in detail["tasks"] if t["title"] == "No date yet")
    detail = client.patch(f"{API}/{lead['id']}/tasks/{undated['id']}", json={"due": day(-1)}).json()
    assert detail["activities"][0]["body"].startswith("Task now due")
    assert client.get(f"{API}?due=overdue").json()["total"] == 1
    assert client.get(f"{API}/summary").json()["followups_overdue"] == 1

    # Reopening the done task brings it back to the front.
    detail = client.patch(f"{API}/{lead['id']}/tasks/{first['id']}", json={"done": False}).json()
    assert detail["next_action"] == "No date yet"  # overdue beats today
    assert detail["activities"][0]["body"] == "Task reopened: Call today."


def test_a_next_action_given_the_old_way_becomes_a_task(client, make):
    lead = make(next_action="Send fees", next_action_due=day(2))
    assert [(t["title"], t["due"]) for t in lead["tasks"]] == [("Send fees", day(2))]
    # PATCHing the old fields edits that task; clearing both removes it.
    out = client.patch(f"{API}/{lead['id']}", json={"next_action": "Send fees and EMI plan"}).json()
    assert [(t["title"], t["due"]) for t in out["tasks"]] == [("Send fees and EMI plan", day(2))]
    out = client.patch(f"{API}/{lead['id']}", json={"next_action": "", "next_action_due": None}).json()
    assert out["tasks"] == [] and out["next_action"] == "" and out["next_action_due"] is None

    csv = f"name,email,next_action,next_action_due\nIma,ima@example.com,Call her,{day(1)}\n"
    client.post(f"{API}/import", files={"file": ("l.csv", io.BytesIO(csv.encode()), "text/csv")})
    imported = client.get(f"{API}?search=ima").json()["items"][0]
    assert (imported["next_action"], imported["next_action_due"]) == ("Call her", day(1))
    assert len(client.get(f"{API}/{imported['id']}").json()["tasks"]) == 1


def test_who_may_be_given_a_task(client, make, user_id):
    riya, sam = user_id(USER), user_id(USER2)
    mine = make(headers=USER)  # Riya's own lead
    # Without an assignee, the owner gets it.
    assert add_task(client, mine["id"], USER).json()["tasks"][0]["assignee_id"] == riya
    # A user can't hand work to a colleague, or leave it with nobody.
    assert add_task(client, mine["id"], USER, assignee_id=sam).status_code == 403
    assert add_task(client, mine["id"], USER, assignee_id=None).status_code == 403
    # An admin can't give it to someone who can't see the lead...
    res = add_task(client, mine["id"], ADMIN, assignee_id=sam)
    assert res.status_code == 400 and "can't see this lead" in res.json()["detail"]
    # ...but can leave it open, or give it to another admin.
    admin_id = user_id(ADMIN)
    assert add_task(client, mine["id"], ADMIN, assignee_id=None).status_code == 201
    assert add_task(client, mine["id"], ADMIN, assignee_id=admin_id).status_code == 201
    # Sam can't touch tasks on a lead he can't see.
    task_id = client.get(f"{API}/{mine['id']}").json()["tasks"][0]["id"]
    assert client.patch(f"{API}/{mine['id']}/tasks/{task_id}", json={"done": True}, headers=USER2).status_code == 404
    assert add_task(client, mine["id"], USER2).status_code == 404


def test_reassigning_a_lead_hands_over_its_open_tasks(client, make, user_id):
    riya, sam = user_id(USER), user_id(USER2)
    lead = make(owner_id=riya)
    add_task(client, lead["id"], title="Open one")
    add_task(client, lead["id"], title="Nobody's", assignee_id=None)
    done = add_task(client, lead["id"], title="Done one").json()
    done_id = next(t["id"] for t in done["tasks"] if t["title"] == "Done one")
    client.patch(f"{API}/{lead['id']}/tasks/{done_id}", json={"done": True})

    tasks = {t["title"]: t for t in client.patch(f"{API}/{lead['id']}", json={"owner_id": sam}).json()["tasks"]}
    assert tasks["Open one"]["assignee_id"] == sam and tasks["Nobody's"]["assignee_id"] == sam
    assert tasks["Done one"]["assignee_id"] == riya  # history stays as it was


def test_the_tasks_page(client, make, user_id):
    riya = user_id(USER)
    a = make(name="A", owner_id=riya)
    b = make(name="B", owner_id=riya)
    c = make(name="C")
    add_task(client, a["id"], title="Overdue", due=day(-2))
    add_task(client, a["id"], title="Today", due=day(0))
    add_task(client, b["id"], title="Next week", due=day(6))
    add_task(client, b["id"], title="Someday")
    add_task(client, c["id"], title="Admin's lead", assignee_id=None)

    mine = client.get("/api/v1/tasks", headers=USER).json()
    assert [t["title"] for t in mine["items"]] == ["Overdue", "Today", "Next week", "Someday"]
    assert mine["counts"] == {"overdue": 1, "today": 1, "week": 3, "none": 1, "all": 4}
    assert mine["items"][0]["lead"]["name"] == "A"
    assert [t["title"] for t in client.get("/api/v1/tasks?due=overdue", headers=USER).json()["items"]] == ["Overdue"]
    # A user asking for everyone's still gets only their own.
    assert client.get("/api/v1/tasks?assignee=all", headers=USER).json()["counts"]["all"] == 4
    assert client.get("/api/v1/tasks?assignee=unassigned").json()["counts"]["all"] == 1
    assert client.get(f"/api/v1/tasks?assignee={riya}").json()["counts"]["all"] == 4

    # A closed lead's tasks drop off the list; done tasks have their own.
    move(client, b["id"], "lost", "Went elsewhere")
    assert client.get("/api/v1/tasks", headers=USER).json()["counts"]["all"] == 2
    task_id = client.get(f"{API}/{a['id']}").json()["tasks"][0]["id"]
    client.patch(f"{API}/{a['id']}/tasks/{task_id}", json={"done": True}, headers=USER)
    assert [t["title"] for t in client.get("/api/v1/tasks?done=true", headers=USER).json()["items"]] == ["Overdue"]


def test_merging_brings_the_tasks_across(client, make):
    keep = make(name="Asha Verma", email="asha@example.com")
    other = make(name="Asha V", phone="9848012345")
    add_task(client, other["id"], title="From the other", due=day(1))
    res = client.post(f"{API}/{keep['id']}/merge", json={"other_id": other["id"]})
    assert res.status_code == 200, res.text
    detail = client.get(f"{API}/{keep['id']}").json()
    assert [t["title"] for t in detail["tasks"]] == ["From the other"]
    assert detail["next_action"] == "From the other"


# ----------------------------------------------------------------- assignment
def test_auto_assignment_gives_new_leads_to_the_least_loaded(client, make, user_id):
    riya, sam = user_id(USER), user_id(USER2)
    make(name="Riya's", owner_id=riya)
    pool = client.patch("/api/v1/assignment", json={"pool": [riya, sam], "auto_assign": True})
    assert pool.status_code == 200 and pool.json()["auto_assign"] is True

    items = [{"external_ref": f"ig:{i}", "name": f"Person {i}", "handle": f"p{i}", "platform": "instagram",
              "score": 80, "message": "price?"} for i in range(5)]
    out = client.post(INTAKE, json={"items": items}).json()
    assert out["created"] == 5 and out["auto_assigned"] == 5
    owners = [l["owner_id"] for l in client.get(f"{API}?sort=created_at&order=asc&limit=10").json()["items"]]
    # Sam had none, so he gets the first. Then 1-1: a tie goes to whoever has
    # waited longest for a lead (Riya: never), and so on.
    assert owners[1:] == [sam, riya, sam, riya, sam]
    entry = client.get(f"{API}?search=Person 0").json()["items"][0]
    timeline = client.get(f"{API}/{entry['id']}").json()["activities"]
    assert "automatically" in timeline[0]["body"] and timeline[0]["actor_label"] == "automatic assignment"
    # A user now sees intake leads given to them.
    assert client.get(API, headers=USER2).json()["total"] == 3

    # Off: intake leads wait unassigned again.
    client.patch("/api/v1/assignment", json={"auto_assign": False})
    out = client.post(INTAKE, json={"items": [{**items[0], "external_ref": "ig:new", "handle": "new"}]}).json()
    assert out["auto_assigned"] == 0


def test_assignment_settings_and_distributing_the_backlog(client, make, user_id, db):
    riya, sam = user_id(USER), user_id(USER2)
    assert client.get("/api/v1/assignment", headers=USER).status_code == 403
    # Can't switch on with nobody to give leads to.
    assert client.patch("/api/v1/assignment", json={"auto_assign": True}).status_code == 400
    for i in range(4):
        make(name=f"Backlog {i}")
    make(name="Closed one")
    closed = client.get(f"{API}?search=Closed").json()["items"][0]
    move(client, closed["id"], "disqualified", "Spam")

    assert client.post("/api/v1/assignment/distribute").status_code == 400  # empty pool
    state = client.patch("/api/v1/assignment", json={"pool": [riya, sam]}).json()
    assert state["unassigned_open"] == 4
    assert {p["id"] for p in state["people"] if p["in_pool"]} == {riya, sam}
    out = client.post("/api/v1/assignment/distribute").json()
    assert out["assigned"] == 4 and sorted(out["by_person"].values()) == [2, 2]
    assert client.get("/api/v1/assignment").json()["unassigned_open"] == 0
    assert client.get(f"{API}/{closed['id']}").json()["owner_id"] is None  # closed leads are left alone

    actions = [a for (a,) in db.query(AuditEvent.action).order_by(AuditEvent.id.desc()).limit(3)]
    assert "lead.distribute" in actions and "settings.assignment" in actions


# ----------------------------------------------------------------------- bulk
def test_bulk_actions_are_admin_only_and_all_or_nothing(client, make, user_id, db):
    riya = user_id(USER)
    ids = [make(name=f"L{i}")["id"] for i in range(3)]
    assert client.post(f"{API}/bulk", json={"ids": ids, "action": "delete", "confirm": True},
                       headers=USER).status_code == 403
    assert client.get(f"{API}/ids", headers=USER).status_code == 403

    out = client.post(f"{API}/bulk", json={"ids": ids, "action": "assign", "owner_id": riya}).json()
    assert out["changed"] == 3
    assert client.get(API, headers=USER).json()["total"] == 3
    again = client.post(f"{API}/bulk", json={"ids": ids, "action": "assign", "owner_id": riya}).json()
    assert again["changed"] == 0 and again["unchanged"] == 3

    # A reason is needed for lost, and nothing moves without one.
    res = client.post(f"{API}/bulk", json={"ids": ids, "action": "status", "status": "lost"})
    assert res.status_code == 400
    assert {l["status"] for l in client.get(API).json()["items"]} == {"new"}
    out = client.post(f"{API}/bulk", json={"ids": ids + [999999], "action": "status", "status": "lost",
                                           "reason": "Budget cut"}).json()
    assert (out["changed"], out["not_found"]) == (3, 1)
    lead = client.get(f"{API}/{ids[0]}").json()
    assert lead["lost_reason"] == "Budget cut" and lead["activities"][0]["actor_label"] == "Test Operator"

    out = client.post(f"{API}/bulk", json={"ids": ids, "action": "task", "title": "Win-back call",
                                           "due": day(30)}).json()
    assert out["changed"] == 3
    assert client.get(f"{API}/{ids[1]}").json()["tasks"][0]["assignee_id"] == riya

    assert client.post(f"{API}/bulk", json={"ids": ids, "action": "delete"}).status_code == 400
    assert client.post(f"{API}/bulk", json={"ids": ids, "action": "delete", "confirm": True}).json()["changed"] == 3
    assert client.get(API).json()["total"] == 0
    actions = {a for (a,) in db.query(AuditEvent.action).filter(AuditEvent.action.like("lead.bulk_%"))}
    assert {"lead.bulk_assign", "lead.bulk_status", "lead.bulk_task", "lead.bulk_delete"} <= actions


def test_bulk_automatic_assignment_and_select_all(client, make, user_id):
    riya, sam = user_id(USER), user_id(USER2)
    for i in range(4):
        make(name=f"Insta {i}", platform="instagram")
    make(name="Linked", platform="linkedin")
    selected = client.get(f"{API}/ids?platform=instagram").json()
    assert selected["total"] == 4 and len(selected["ids"]) == 4 and selected["capped"] is False

    res = client.post(f"{API}/bulk", json={"ids": selected["ids"], "action": "auto_assign"})
    assert res.status_code == 400 and "pool" in res.json()["detail"]
    client.patch("/api/v1/assignment", json={"pool": [riya, sam]})
    out = client.post(f"{API}/bulk", json={"ids": selected["ids"], "action": "auto_assign"}).json()
    assert out["changed"] == 4 and sorted(out["by_person"].values()) == [2, 2]
    # Bad owner: refused before anything changes.
    res = client.post(f"{API}/bulk", json={"ids": selected["ids"], "action": "assign", "owner_id": 999999})
    assert res.status_code == 400


# -------------------------------------------------------------------- reports
def _backdate(db, lead_id: int, days_ago: float, *, status_days_ago: dict | None = None):
    """Move a lead's creation (and its stage changes) into the past."""
    lead = db.get(Lead, lead_id)
    lead.created_at = datetime.utcnow() - timedelta(days=days_ago)
    for entry in db.query(LeadActivity).filter(LeadActivity.lead_id == lead_id, LeadActivity.kind == "status"):
        to = entry.meta.get("to")
        if status_days_ago and to in status_days_ago:
            entry.occurred_at = datetime.utcnow() - timedelta(days=status_days_ago[to])
            if to == "converted":
                lead.converted_at = entry.occurred_at
    db.commit()


def test_reports_trends_sources_and_people(client, make, user_id, db):
    riya = user_id(USER)
    won = make(name="Won", source="referral", value_estimate=50000, owner_id=riya)
    lost = make(name="Lost", source="referral", owner_id=riya)
    fresh = make(name="Fresh", source="web_form", value_estimate=20000)
    move(client, won["id"], "qualified")
    move(client, won["id"], "converted")
    move(client, lost["id"], "lost", "Too expensive")
    _backdate(db, won["id"], 20, status_days_ago={"qualified": 15, "converted": 10})

    report = client.get("/api/v1/reports?days=30&period=week").json()
    assert report["scope"] == "organisation" and report["leads_in_scope"] == 3
    totals = {k: sum(row[k] for row in report["trends"]) for k in ("created", "qualified", "converted", "lost")}
    assert totals == {"created": 3, "qualified": 1, "converted": 1, "lost": 1}
    assert sum(row["won_value"] for row in report["trends"]) == 50000

    sources = {row["key"]: row for row in report["by_source"]}
    assert sources["referral"]["leads"] == 2 and sources["referral"]["converted"] == 1
    assert sources["referral"]["conversion_rate"] == 50.0 and sources["referral"]["won_value"] == 50000
    assert sources["referral"]["median_days_to_convert"] == 10.0
    assert sources["web_form"]["open_value"] == 20000

    people = {row["name"]: row for row in report["people"]}
    assert people["Riya Rep"]["converted"] == 1 and people["Riya Rep"]["win_rate"] == 50.0
    assert people["Unassigned"]["open"] == 1

    # Riya's report covers her leads only, and only her row.
    mine = client.get("/api/v1/reports?days=30", headers=USER).json()
    assert mine["scope"] == "yours" and mine["leads_in_scope"] == 2
    assert [row["name"] for row in mine["people"]] == ["Riya Rep"]
    assert fresh["id"] not in [s["id"] for s in mine["time_in_stage"]["stuck_leads"]]


def test_reports_stuck_leads_and_forecast(client, make, db):
    # History: five leads that sat in "new" for 2 days, then were decided; four won.
    for i in range(5):
        lead = make(name=f"Past {i}", value_estimate=1000)
        move(client, lead["id"], "qualified")
        move(client, lead["id"], "converted" if i < 4 else "lost", "" if i < 4 else "No budget")
        _backdate(db, lead["id"], 40, status_days_ago={"qualified": 38, "converted": 37, "lost": 37})
    waiting = make(name="Waiting", value_estimate=10000)
    _backdate(db, waiting["id"], 9)
    recent = make(name="Recent", value_estimate=5000)

    report = client.get("/api/v1/reports?days=90").json()
    new_stage = next(s for s in report["time_in_stage"]["stages"] if s["stage"] == "new")
    assert new_stage["moved_on"] == 5 and new_stage["median_days"] == 2.0
    assert new_stage["stuck_basis"] == "history" and new_stage["stuck_after_days"] == 2.0
    stuck = [s["name"] for s in report["time_in_stage"]["stuck_leads"]]
    assert stuck == ["Waiting"]  # nine days where two is usual; "Recent" is fine

    forecast = {s["stage"]: s for s in report["forecast"]["stages"]}
    assert forecast["new"]["probability"] == 80.0 and forecast["new"]["closed_examples"] == 5
    assert forecast["new"]["value"] == 15000 and forecast["new"]["weighted_value"] == 12000
    assert report["forecast"]["weighted_value"] == 12000
    assert report["forecast"]["overall_win_rate"] == 80.0
    assert recent["id"]


def test_reports_say_when_there_is_too_little_history(client, make):
    make(name="Only", value_estimate=900)
    report = client.get("/api/v1/reports").json()
    new_stage = next(s for s in report["time_in_stage"]["stages"] if s["stage"] == "new")
    assert new_stage["stuck_basis"] == "default" and new_stage["stuck_after_days"] == 14
    assert report["forecast"]["stages"][0]["probability"] is None
    assert report["forecast"]["stages"][0]["probability_basis"] == "none"
    assert report["forecast"]["weighted_value"] == 0

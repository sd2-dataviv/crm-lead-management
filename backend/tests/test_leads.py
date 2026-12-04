from datetime import date, timedelta

import pytest

from tests.conftest import USER

API = "/api/v1/leads"


def move(client, lead_id, status, reason=""):
    return client.post(f"{API}/{lead_id}/status", json={"status": status, "reason": reason})


# ------------------------------------------------------------------- create
def test_create_starts_new_and_opens_the_timeline(client, make):
    lead = make(name="  Asha Verma ", email="Asha@Example.com", handle="@asha", platform="Instagram", score=60)
    assert lead["status"] == "new"
    assert lead["name"] == "Asha Verma"
    assert lead["email"] == "asha@example.com"
    assert lead["handle"] == "asha"
    assert lead["platform"] == "instagram"
    assert lead["source"] == "manual"
    assert [a["kind"] for a in lead["activities"]] == ["created"]
    assert lead["activities"][0]["actor_label"] == "Test Operator"

    fetched = client.get(f"{API}/{lead['id']}").json()
    assert fetched["id"] == lead["id"] and len(fetched["activities"]) == 1


@pytest.mark.parametrize(
    "payload, field",
    [
        ({"name": "   "}, "name"),
        ({"name": "A", "email": "not-an-email"}, "email"),
        ({"name": "A", "score": 101}, "score"),
        ({"name": "A", "score": -1}, "score"),
        ({"name": "A", "value_estimate": -5}, "value_estimate"),
        ({"name": "A", "source": "carrier-pigeon"}, "source"),
        ({"name": "A" * 201}, "name"),
    ],
)
def test_create_rejects_bad_input_naming_the_field(client, payload, field):
    res = client.post(API, json=payload)
    assert res.status_code == 422
    assert res.json()["detail"][0]["loc"][-1] == field


def test_duplicate_is_a_409_unless_explicitly_allowed(client, make):
    first = make(name="Asha", email="asha@example.com")
    res = client.post(API, json={"name": "Asha V", "email": "ASHA@example.com"})
    assert res.status_code == 409
    assert res.json()["detail"]["duplicate_id"] == first["id"]

    assert client.post(f"{API}?allow_duplicate=true", json={"name": "Asha V", "email": "asha@example.com"}).status_code == 201


def test_same_handle_on_another_platform_is_a_different_person(client, make):
    make(name="Sam", handle="sam", platform="instagram")
    assert client.post(API, json={"name": "Sam", "handle": "sam", "platform": "linkedin"}).status_code == 201
    assert client.post(API, json={"name": "Sam", "handle": "SAM", "platform": "instagram"}).status_code == 409


# ------------------------------------------------------------------- status
def test_funnel_walk_stamps_who_and_when(client, make):
    lead = make()
    qualified = move(client, lead["id"], "qualified").json()
    assert qualified["status"] == "qualified"
    assert qualified["qualified_by"] == "Test Operator" and qualified["qualified_at"]

    contacted = move(client, lead["id"], "contacted").json()
    assert contacted["last_contacted_at"]

    converted = move(client, lead["id"], "converted").json()
    assert converted["converted_at"]
    statuses = [a["meta"]["to"] for a in converted["activities"] if a["kind"] == "status"]
    assert statuses == ["converted", "contacted", "qualified"]  # newest first


@pytest.mark.parametrize("status", ["disqualified", "lost"])
def test_closing_a_lead_needs_a_reason(client, make, status):
    lead = make()
    for blank in ("", "   "):
        res = move(client, lead["id"], status, blank)
        assert res.status_code == 400 and "reason is required" in res.json()["detail"]
    assert client.get(f"{API}/{lead['id']}").json()["status"] == "new"

    closed = move(client, lead["id"], status, "Out of budget").json()
    assert closed["status"] == status
    assert closed["disqualified_reason" if status == "disqualified" else "lost_reason"] == "Out of budget"


def test_reopening_clears_the_earlier_judgement(client, make):
    lead = make()
    move(client, lead["id"], "disqualified", "Spam")
    reopened = move(client, lead["id"], "new").json()
    assert reopened["status"] == "new"
    assert reopened["disqualified_reason"] == "" and reopened["qualified_by"] == "" and reopened["qualified_at"] is None
    # ...but the trail still shows it happened.
    assert any("Spam" in a["body"] for a in reopened["activities"])


def test_skipping_qualified_still_records_who_made_the_call(client, make):
    lead = make()
    assert move(client, lead["id"], "contacted").json()["qualified_by"] == "Test Operator"


def test_unknown_status_and_same_status(client, make):
    lead = make()
    assert move(client, lead["id"], "archived").status_code == 422
    assert move(client, lead["id"], "new").status_code == 200
    assert [a["kind"] for a in client.get(f"{API}/{lead['id']}").json()["activities"]] == ["created"]


def test_converted_at_is_cleared_if_the_deal_falls_through(client, make):
    lead = make()
    move(client, lead["id"], "converted")
    assert move(client, lead["id"], "lost", "Refund requested").json()["converted_at"] is None


# ------------------------------------------------------------------- update
def test_update_changes_only_what_was_sent_and_logs_it(client, make, user_id):
    riya = user_id(USER)
    lead = make(email="a@example.com", phone="123")
    due = (date.today() + timedelta(days=2)).isoformat()
    updated = client.patch(f"{API}/{lead['id']}", json={"owner_id": riya, "next_action_due": due}).json()
    assert updated["owner_id"] == riya and updated["owner_name"] == "Riya Rep"
    assert updated["next_action_due"] == due
    assert updated["email"] == "a@example.com" and updated["phone"] == "123"
    entries = {a["kind"]: a["body"] for a in updated["activities"]}
    assert "Assigned to Riya Rep." in entries["updated"]
    # A due date sent the old way becomes a task for the new owner.
    assert [(t["title"], t["due"], t["assignee_id"]) for t in updated["tasks"]] == [("Follow up", due, riya)]
    assert entries["task"].startswith("Task added: Follow up")


def test_update_null_clears_nullable_fields_and_is_ignored_elsewhere(client, make):
    lead = make(value_estimate=500, next_action_due=date.today().isoformat())
    updated = client.patch(
        f"{API}/{lead['id']}", json={"value_estimate": None, "next_action_due": None, "name": None, "email": None}
    ).json()
    assert updated["value_estimate"] is None and updated["next_action_due"] is None
    assert updated["name"] == "Asha Verma"


def test_noop_update_adds_nothing_to_the_timeline(client, make, user_id):
    riya = user_id(USER)
    lead = make(owner_id=riya)
    updated = client.patch(f"{API}/{lead['id']}", json={"owner_id": riya}).json()
    assert len(updated["activities"]) == 1


def test_update_validates(client, make):
    lead = make()
    assert client.patch(f"{API}/{lead['id']}", json={"email": "nope"}).status_code == 422
    assert client.patch(f"{API}/{lead['id']}", json={"name": ""}).status_code == 422
    assert client.patch(f"{API}/{lead['id']}", json={"score": 250}).status_code == 422


# --------------------------------------------------------------- activities
def test_logging_a_call_counts_as_contact_but_a_note_does_not(client, make):
    lead = make()
    noted = client.post(f"{API}/{lead['id']}/activities", json={"kind": "note", "body": "Prefers evenings"})
    assert noted.status_code == 201 and noted.json()["last_contacted_at"] is None

    called = client.post(f"{API}/{lead['id']}/activities", json={"kind": "call", "body": "Left a voicemail"}).json()
    assert called["last_contacted_at"]
    assert [a["kind"] for a in called["activities"]] == ["call", "note", "created"]


def test_activity_validation(client, make):
    lead = make()
    assert client.post(f"{API}/{lead['id']}/activities", json={"kind": "note", "body": "  "}).status_code == 422
    # System kinds cannot be forged from outside.
    assert client.post(f"{API}/{lead['id']}/activities", json={"kind": "status", "body": "x"}).status_code == 422


# --------------------------------------------------------------- not found
def test_missing_lead_is_404_everywhere(client):
    assert client.get(f"{API}/999").status_code == 404
    assert client.patch(f"{API}/999", json={"name": "x"}).status_code == 404
    assert move(client, 999, "qualified").status_code == 404
    assert client.post(f"{API}/999/activities", json={"body": "x"}).status_code == 404
    assert client.delete(f"{API}/999").status_code == 404


def test_another_organisations_lead_is_invisible(client, db):
    from app.models.lead import Lead
    from app.models.org import Organization

    other = db.query(Organization).filter(Organization.slug == "other").first()
    if other is None:
        other = Organization(name="Other Co", slug="other")
        db.add(other)
        db.flush()
    foreign = Lead(organization_id=other.id, name="Not Yours", email="secret@example.com")
    db.add(foreign)
    db.commit()

    assert client.get(f"{API}/{foreign.id}").status_code == 404
    assert client.delete(f"{API}/{foreign.id}").status_code == 404
    assert client.get(API).json()["total"] == 0
    assert client.get(f"{API}/summary").json()["total"] == 0
    assert "secret@example.com" not in client.get(f"{API}/export").text
    # Nor does it count as a duplicate of ours.
    assert client.post(API, json={"name": "Mine", "email": "secret@example.com"}).status_code == 201


def test_delete_removes_the_lead_and_its_timeline(client, make, db):
    from app.models.lead import LeadActivity

    lead = make()
    client.post(f"{API}/{lead['id']}/activities", json={"body": "note"})
    assert client.delete(f"{API}/{lead['id']}").status_code == 204
    assert client.get(f"{API}/{lead['id']}").status_code == 404
    assert db.query(LeadActivity).filter(LeadActivity.lead_id == lead["id"]).count() == 0


# --------------------------------------------------------------------- list
def test_list_filters_search_and_paging(client, make, user_id):
    riya = user_id(USER)
    make(name="Asha", platform="instagram", score=90, owner_id=riya, company="Acme")
    make(name="Bala", platform="facebook", score=40, email="bala@corp.example")
    c = make(name="Chitra", platform="instagram", score=70, message="50% discount?")
    move(client, c["id"], "qualified")

    names = lambda qs="": [l["name"] for l in client.get(f"{API}{qs}").json()["items"]]  # noqa: E731
    assert names() == ["Asha", "Chitra", "Bala"]  # best score first
    assert names("?status=qualified") == ["Chitra"]
    assert names("?platform=instagram") == ["Asha", "Chitra"]
    assert names("?min_score=70") == ["Asha", "Chitra"]
    assert names(f"?owner_id={riya}") == ["Asha"]
    assert names("?unassigned=true") == ["Chitra", "Bala"]
    assert names("?search=acme") == ["Asha"]
    assert names("?search=CORP.example") == ["Bala"]
    assert names("?sort=name&order=asc") == ["Asha", "Bala", "Chitra"]

    page = client.get(f"{API}?limit=2&offset=2").json()
    assert page["total"] == 3 and [l["name"] for l in page["items"]] == ["Bala"]


def test_search_treats_wildcards_literally(client, make):
    make(name="Asha", message="50% discount?")
    make(name="Bala", message="500 seats")
    make(name="under_score")
    names = lambda q: [l["name"] for l in client.get(API, params={"search": q}).json()["items"]]  # noqa: E731
    assert names("50%") == ["Asha"]
    assert names("r_s") == ["under_score"]
    assert names("%") == ["Asha"]


def test_list_rejects_bad_parameters(client):
    for qs in ("?limit=0", "?limit=201", "?offset=-1", "?status=nope", "?sort=password", "?min_score=101", "?due=someday"):
        assert client.get(f"{API}{qs}").status_code == 422, qs


def test_due_filters_and_blank_dates_sort_last(client, make):
    today = date(2026, 6, 15)
    iso = lambda days: (today + timedelta(days=days)).isoformat()  # noqa: E731
    make(name="Overdue", next_action_due=iso(-3))
    make(name="Today", next_action_due=iso(0))
    make(name="Soon", next_action_due=iso(5))
    make(name="Later", next_action_due=iso(30))
    make(name="NoDate")
    closed = make(name="ClosedOverdue", next_action_due=iso(-10))
    move(client, closed["id"], "lost", "Went elsewhere")

    names = lambda **p: [l["name"] for l in client.get(API, params={"today": today.isoformat(), **p}).json()["items"]]  # noqa: E731
    assert names(due="overdue") == ["Overdue"]
    assert names(due="today") == ["Today"]
    assert sorted(names(due="week")) == ["Overdue", "Soon", "Today"]

    by_due = names(sort="next_action_due", order="asc")
    assert by_due[:3] == ["ClosedOverdue", "Overdue", "Today"] and by_due[-1] == "NoDate"
    assert names(sort="next_action_due", order="desc")[-1] == "NoDate"


# ------------------------------------------------------------------ summary
def test_summary_on_an_empty_funnel_reports_not_yet_rather_than_zero(client):
    s = client.get(f"{API}/summary").json()
    assert s["total"] == 0
    assert s["qualification_rate"] is None and s["conversion_rate"] is None
    assert s["open_pipeline_value"] == 0 and s["average_score"] == 0


def test_summary_counts_rates_and_values(client, make, user_id):
    today = date(2026, 6, 15)
    riya = user_id(USER)
    make(name="New1", value_estimate=100, score=50, next_action_due="2026-06-10")
    make(name="New2", score=50, owner_id=riya, next_action_due="2026-06-15")
    q = make(name="Q", value_estimate=200, score=80)
    c = make(name="C", value_estimate=400, score=80)
    w = make(name="Won", value_estimate=1000, score=90)
    d = make(name="Dq", value_estimate=5000, score=10)
    lost = make(name="Lost", value_estimate=7000, score=60, next_action_due="2026-06-01")
    move(client, q["id"], "qualified")
    move(client, c["id"], "contacted")
    move(client, w["id"], "converted")
    move(client, d["id"], "disqualified", "Spam")
    move(client, lost["id"], "lost", "Chose a competitor")

    s = client.get(f"{API}/summary", params={"today": today.isoformat()}).json()
    assert s["total"] == 7
    assert s["by_status"] == {"new": 2, "qualified": 1, "contacted": 1, "converted": 1, "disqualified": 1, "lost": 1}
    # 5 reviewed, 4 of them passed review; 1 of those 4 converted.
    assert s["qualification_rate"] == 80.0
    assert s["conversion_rate"] == 25.0
    assert s["open_pipeline_value"] == 700.0  # new + qualified + contacted only
    assert s["won_value"] == 1000.0
    assert s["average_score"] == 60.0
    assert s["followups_overdue"] == 1 and s["followups_today"] == 1  # the lost lead's date is ignored
    assert s["unassigned_open"] == 3
    assert s["by_owner"]["Riya Rep"] == 1


def test_board_groups_by_stage_with_totals(client, make):
    for i in range(3):
        make(name=f"N{i}", score=10 * i, value_estimate=100)
    q = make(name="Q", value_estimate=50)
    move(client, q["id"], "qualified")

    board = client.get(f"{API}/board?per_column=2").json()
    assert list(board) == ["new", "qualified", "contacted", "converted", "disqualified", "lost"]
    assert board["new"]["total"] == 3 and board["new"]["value"] == 300.0
    assert [l["name"] for l in board["new"]["items"]] == ["N2", "N1"]  # capped, best first
    assert board["qualified"]["total"] == 1 and board["lost"]["items"] == []

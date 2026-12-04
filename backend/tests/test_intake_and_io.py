import sqlite3

import pytest

from app.core.config import settings

API = "/api/v1/leads"
INTAKE = "/api/v1/intake/leads"


def item(**overrides):
    base = dict(
        external_ref="mos:1", name="Priya Nair", handle="priya", platform="instagram",
        kind="message", message="How much is the course?", score=80, score_reason="Asks for price",
    )
    return {**base, **overrides}


def leads(client):
    return client.get(API).json()["items"]


# ------------------------------------------------------------------- intake
def test_intake_creates_a_new_lead_with_the_evidence(client):
    res = client.post(INTAKE, json={"items": [item(analysis={"intent": "Course pricing"})]})
    assert res.json() == {"created": 1, "merged": 0, "already_imported": 0, "below_threshold": 0, "suppressed": 0,
                          "auto_assigned": 0}

    (lead,) = leads(client)
    assert lead["status"] == "new" and lead["source"] == "message"
    assert lead["score"] == 80 and lead["score_reason"] == "Asks for price"
    assert lead["interest"] == "Course pricing"
    assert lead["qualified_by"] == ""  # the AI scored it; nobody has qualified it


def test_intake_is_idempotent(client):
    body = {"items": [item()]}
    client.post(INTAKE, json=body)
    assert client.post(INTAKE, json=body).json()["already_imported"] == 1
    assert len(leads(client)) == 1


def test_intake_threshold_and_triage_label(client):
    res = client.post(INTAKE, json={"items": [
        item(external_ref="a", handle="a", score=54.9),
        item(external_ref="b", handle="b", score=55),
        item(external_ref="c", handle="c", score=5, category="lead"),
    ]})
    assert res.json()["created"] == 2 and res.json()["below_threshold"] == 1
    assert sorted(l["handle"] for l in leads(client)) == ["b", "c"]


def test_second_message_from_the_same_person_merges_even_within_one_batch(client):
    res = client.post(INTAKE, json={"items": [
        item(external_ref="m1", score=60, score_reason="Mild interest"),
        item(external_ref="m2", score=90, score_reason="Asked to enrol", message="Sign me up", email="priya@example.com"),
        item(external_ref="m3", score=70, message="Hello again"),
    ]})
    assert res.json()["created"] == 1 and res.json()["merged"] == 2

    (lead,) = leads(client)
    assert lead["score"] == 90 and lead["score_reason"] == "Asked to enrol"  # highest wins, never lowered
    assert lead["email"] == "priya@example.com"  # blank filled in
    detail = client.get(f"{API}/{lead['id']}").json()
    assert sum(a["kind"] == "merged" for a in detail["activities"]) == 2

    # The merged refs are remembered too.
    assert client.post(INTAKE, json={"items": [item(external_ref="m2")]}).json()["already_imported"] == 1


def test_merge_does_not_reopen_or_overwrite_a_worked_lead(client):
    client.post(INTAKE, json={"items": [item(external_ref="x1")]})
    (lead,) = leads(client)
    client.patch(f"{API}/{lead['id']}", json={"email": "right@example.com"})
    client.post(f"{API}/{lead['id']}/status", json={"status": "disqualified", "reason": "Competitor"})

    client.post(INTAKE, json={"items": [item(external_ref="x2", email="other@example.com")]})
    (after,) = leads(client)
    assert after["status"] == "disqualified" and after["email"] == "right@example.com"


def test_intake_validates_the_batch(client):
    assert client.post(INTAKE, json={"items": []}).status_code == 422
    assert client.post(INTAKE, json={"items": [item(score=140)]}).status_code == 422
    assert client.post(INTAKE, json={"items": [item(kind="telepathy")]}).status_code == 422
    assert client.post(INTAKE, json={"items": [item()] * 501}).status_code == 422


def test_intake_token_is_enforced_when_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "INTAKE_TOKEN", "s3cret")
    body = {"items": [item()]}
    assert client.post(INTAKE, json=body).status_code == 401
    assert client.post(INTAKE, json=body, headers={"X-Intake-Token": "wrong"}).status_code == 401
    assert client.post(INTAKE, json=body, headers={"X-Intake-Token": "s3cret"}).status_code == 200


# ---------------------------------------------------------------------- csv
def upload(client, text, name="leads.csv"):
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    return client.post(f"{API}/import", files={"file": (name, data, "text/csv")})


def test_import_maps_common_headers_and_reports_bad_rows(client, make):
    make(name="Existing", email="dupe@example.com")
    res = upload(client, (
        "Full Name,E-mail,Mobile,Company Name,Lead Score,Deal Value,Favourite Colour\n"
        "Asha Verma,asha@example.com,+91 98765 43210,Acme,72,\"1,50,000\",blue\n"
        "Dupe Person,DUPE@example.com,,,,,\n"
        "Bad Email,nope,,,,,\n"
        "Bad Score,ok@example.com,,,900,,\n"
        ",,,,,,\n"
        ",only@example.com,,,,,\n"
    ))
    body = res.json()
    assert res.status_code == 200, res.text
    assert body["created"] == 2 and body["skipped_duplicates"] == 1 and body["error_count"] == 2
    assert [e["row"] for e in body["errors"]] == [4, 5]
    assert "email" in body["errors"][0]["error"] and "score" in body["errors"][1]["error"]
    assert body["ignored_columns"] == ["Favourite Colour"]

    by_email = {l["email"]: l for l in leads(client)}
    asha = by_email["asha@example.com"]
    assert asha["phone"] == "+91 98765 43210" and asha["company"] == "Acme"
    assert asha["score"] == 72 and asha["value_estimate"] == 150000
    assert asha["source"] == "import" and asha["status"] == "new"
    assert by_email["only@example.com"]["name"] == "only@example.com"  # falls back to something identifying


def test_import_skips_duplicates_inside_the_same_file(client):
    res = upload(client, "name,email\nA,a@example.com\nA again,a@example.com\n")
    assert res.json()["created"] == 1 and res.json()["skipped_duplicates"] == 1


def test_import_rejects_unusable_files(client):
    assert upload(client, "").status_code == 400
    assert upload(client, "name,email\n").status_code == 400
    assert upload(client, "colour,size\nblue,large\n").status_code == 400
    assert upload(client, b"name\n" + b"x" * (2 * 1024 * 1024)).status_code == 413


def test_import_reads_excel_style_encodings(client):
    assert upload(client, "﻿name,city\nZoë,Pune\n".encode("utf-8")).json()["created"] == 1
    assert upload(client, "name,city\nRenée,Goa\n".encode("cp1252")).json()["created"] == 1
    assert sorted(l["name"] for l in leads(client)) == ["Renée", "Zoë"]


def test_export_neutralises_formulas_and_round_trips(client, make):
    make(name="=HYPERLINK(\"http://evil\")", phone="+91 98765 43210", email="x@example.com",
         message="@SUM(1+1)", notes="-not a number", value_estimate=250)
    res = client.get(f"{API}/export")
    assert res.headers["content-type"].startswith("text/csv")
    assert "attachment" in res.headers["content-disposition"]
    text = res.content.decode("utf-8-sig")
    assert "\"'=HYPERLINK" in text and "'@SUM(1+1)" in text and "'-not a number" in text
    assert ",+91 98765 43210," in text  # a phone number is not a formula

    client.delete(f"{API}/{leads(client)[0]['id']}")
    assert upload(client, res.content).json()["created"] == 1
    (back,) = leads(client)
    assert back["name"] == "=HYPERLINK(\"http://evil\")" and back["phone"] == "+91 98765 43210"
    assert back["message"] == "@SUM(1+1)" and back["value_estimate"] == 250


def test_export_honours_the_list_filters(client, make):
    make(name="Keep", platform="instagram")
    make(name="Drop", platform="facebook")
    text = client.get(f"{API}/export?platform=instagram").text
    assert "Keep" in text and "Drop" not in text


# ------------------------------------------------------- marketing-os import
SOURCE_SCHEMA = """
CREATE TABLE leads (
    id INTEGER PRIMARY KEY, organization_id INTEGER, engagement_item_id INTEGER,
    name TEXT, handle TEXT, email TEXT, phone TEXT, location TEXT, platform TEXT, source TEXT,
    message TEXT, interest TEXT, status TEXT, score FLOAT, score_reason TEXT, qualified_by TEXT,
    qualified_at DATETIME, disqualified_reason TEXT, owner TEXT, notes TEXT, next_action TEXT,
    last_contacted_at DATETIME, value_estimate FLOAT, ai_analysis JSON,
    created_at DATETIME, updated_at DATETIME
)"""


@pytest.fixture
def marketing_os_db(tmp_path):
    path = tmp_path / "marketing os.db"  # a space, like the real project folder
    con = sqlite3.connect(path)
    con.execute(SOURCE_SCHEMA)
    con.executemany(
        "INSERT INTO leads (id, name, handle, platform, source, message, status, score, score_reason,"
        " qualified_by, qualified_at, disqualified_reason, owner, notes, value_estimate, ai_analysis, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            (7, "Priya", "priya", "instagram", "message", "Price?", "qualified", 82.0, "Asks price",
             "Aman", "2026-08-20 10:00:00.000000", "", "Aman", "Call Monday", 45000.0,
             '{"intent": "pricing"}', "2026-08-13 09:30:00.000000"),
            (9, "Spammer", "spam", "facebook", "comment", "Buy followers", "disqualified", 3.0, "",
             "Aman", "2026-08-21 10:00:00", "Spam", "test operator", "", None, "{}", "2026-08-14 09:30:00"),
        ],
    )
    con.commit()
    con.close()
    return path


def test_marketing_os_leads_migrate_with_their_funnel_state(client, db, marketing_os_db):
    from app.services.marketing_os_import import import_database

    me = client.get("/api/auth/me").json()
    org_id = me["organization"]["id"]
    quiet = {"linked": 0, "suppressed": 0, "skipped_invalid": 0}
    assert import_database(db, org_id, marketing_os_db) == {
        "found": 2, "created": 2, "already_imported": 0, "unmatched_owners": ["Aman"], **quiet}
    assert import_database(db, org_id, marketing_os_db) == {
        "found": 2, "created": 0, "already_imported": 2, "unmatched_owners": [], **quiet}

    by_name = {l["name"]: l for l in leads(client)}
    priya = by_name["Priya"]
    assert priya["status"] == "qualified" and priya["qualified_by"] == "Aman"
    assert priya["qualified_at"].startswith("2026-08-20T10:00")
    assert priya["created_at"].startswith("2026-08-13T09:30")
    assert priya["value_estimate"] == 45000 and priya["external_ref"] == "marketing-os:lead:7"
    assert by_name["Spammer"]["disqualified_reason"] == "Spam"
    # An owner that names a CRM user (case-insensitively) is assigned to them;
    # one that does not is kept in the notes rather than lost.
    assert by_name["Spammer"]["owner_id"] == me["user"]["id"]
    assert priya["owner_id"] is None and priya["notes"] == "Call Monday | Owner in ai-marketing-os: Aman"


def test_marketing_os_import_explains_a_wrong_file(db, tmp_path):
    from app.services.marketing_os_import import import_database

    with pytest.raises(FileNotFoundError):
        import_database(db, 1, tmp_path / "missing.db")
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    with pytest.raises(ValueError, match="no readable `leads` table"):
        import_database(db, 1, empty)


# ------------------------------------------------------------------- system
def test_health_and_identity(client):
    assert client.get("/health").json()["status"] == "ok"
    me = client.get("/api/auth/me").json()
    assert me["user"]["email"] == "admin@example.com" and me["user"]["full_name"] == "Test Operator"
    assert me["user"]["role"] == "admin" and me["organization"]["slug"] == "default"
    assert me["auth_mode"] == "platform" and me["admin_configured"] is True


def test_models_and_migrations_agree(client):
    """Fails when a model changes without a migration to match."""
    from alembic import command
    from alembic.config import Config

    from app.core.config import BACKEND_ROOT

    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic").replace("%", "%%"))
    command.check(cfg)

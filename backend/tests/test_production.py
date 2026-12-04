"""Phase 2 — production basics: intake keys and rate limits, settings, consent,
personal-data access and erasure, the audit log, observability and backups."""

import json

import httpx
import pytest

from app.api import platform_auth
from app.api.v1 import intake as intake_api
from app.core import logging_setup
from app.core.config import settings
from app.core.ratelimit import RateLimiter
from app.models.ops import AuditEvent, IntakeKey, Suppression
from app.models.org import Organization
from app.services import leads_service
from tests.conftest import ADMIN, USER

INTAKE = "/api/v1/intake/leads"


def item(**overrides):
    base = {"external_ref": "src:1", "name": "Priya Nair", "email": "priya@example.com", "platform": "instagram",
            "handle": "priya", "kind": "message", "message": "Price?", "score": 80, "category": "lead"}
    return {**base, **overrides}


@pytest.fixture
def clean(db):
    """Remove phase-2 rows between tests (leads are cleared by `client`)."""
    def _clean():
        for model in (AuditEvent, IntakeKey, Suppression):
            db.query(model).delete()
        org = db.query(Organization).first()
        if org:
            org.promote_threshold = None
        db.commit()
    _clean()
    intake_api.calls.reset()
    intake_api.failures.reset()
    platform_auth.login_failures.reset()
    platform_auth.login_failures_all.reset()
    yield
    _clean()


def events(db, action=None):
    db.expire_all()
    q = db.query(AuditEvent)
    if action:
        q = q.filter(AuditEvent.action == action)
    return q.order_by(AuditEvent.id).all()


# --------------------------------------------------------------- intake keys
def test_intake_keys_are_shown_once_and_stored_hashed(client, db, clean):
    res = client.post("/api/v1/intake-keys", json={"name": "ai-marketing-os"})
    assert res.status_code == 201
    created = res.json()
    raw = created["key"]
    assert raw.startswith("crmik_") and created["prefix"] == raw[:12] and created["state"] == "active"

    listed = client.get("/api/v1/intake-keys").json()
    assert [k["name"] for k in listed] == ["ai-marketing-os"] and "key" not in listed[0]
    stored = db.query(IntakeKey).one()
    assert raw not in (stored.key_hash, stored.prefix)

    res = client.post(INTAKE, json={"items": [item()]}, headers={"X-Intake-Token": raw})
    assert res.status_code == 200 and res.json()["created"] == 1
    db.expire_all()
    assert db.query(IntakeKey).one().use_count == 1
    batch = events(db, "intake.batch")[-1]
    assert batch.actor_label == "intake key: ai-marketing-os" and batch.target_id == created["id"]
    assert events(db, "intake_key.create")[0].actor_label == "Test Operator"


def test_revoked_and_rotated_keys(client, db, clean):
    first = client.post("/api/v1/intake-keys", json={"name": "web form"}).json()
    send = lambda key, ref: client.post(INTAKE, json={"items": [item(external_ref=ref)]},  # noqa: E731
                                        headers={"X-Intake-Token": key})

    rotated = client.post(f"/api/v1/intake-keys/{first['id']}/rotate", json={"grace_hours": 24}).json()
    assert rotated["name"] == "web form" and rotated["key"] != first["key"]
    assert send(first["key"], "a").status_code == 200  # still inside the grace period
    assert send(rotated["key"], "b").status_code == 200
    states = {k["id"]: k["state"] for k in client.get("/api/v1/intake-keys").json()}
    assert states == {first["id"]: "expiring", rotated["id"]: "active"}

    again = client.post(f"/api/v1/intake-keys/{rotated['id']}/rotate", json={"grace_hours": 0}).json()
    assert send(rotated["key"], "c").status_code == 401  # no grace: replaced at once
    assert send(again["key"], "d").status_code == 200

    client.post(f"/api/v1/intake-keys/{again['id']}/revoke")
    res = send(again["key"], "e")
    assert res.status_code == 401 and "revoked" in res.json()["detail"]
    assert {e.action for e in events(db)} >= {"intake_key.rotate", "intake_key.revoke"}


def test_intake_is_off_until_a_key_exists(client, clean, monkeypatch):
    monkeypatch.setattr(settings, "INTAKE_TOKEN", "")
    res = client.post(INTAKE, json={"items": [item()]}, headers={"X-Intake-Token": ""})
    assert res.status_code == 401 and "create an intake key" in res.json()["detail"]
    key = client.post("/api/v1/intake-keys", json={"name": "only"}).json()["key"]
    assert client.post(INTAKE, json={"items": [item()]}, headers={"X-Intake-Token": key}).status_code == 200


def test_revoking_the_last_key_never_reopens_intake_in_dev_mode(client, clean, monkeypatch):
    monkeypatch.setattr(settings, "INTAKE_TOKEN", "")
    monkeypatch.setattr(settings, "AUTH_MODE", "dev")
    no_key = {"X-Intake-Token": ""}
    assert client.post(INTAKE, json={"items": [item(external_ref="d1")]}, headers=no_key).status_code == 200
    key = client.post("/api/v1/intake-keys", json={"name": "only"}).json()
    assert client.post(INTAKE, json={"items": [item(external_ref="d2")]}, headers=no_key).status_code == 401
    client.post(f"/api/v1/intake-keys/{key['id']}/revoke")
    res = client.post(INTAKE, json={"items": [item(external_ref="d3")]}, headers={"X-Intake-Token": key["key"]})
    assert res.status_code == 401


def test_intake_calls_are_rate_limited_per_key(client, clean, monkeypatch):
    monkeypatch.setattr(intake_api, "calls", RateLimiter(limit=2, window_seconds=60))
    for n in range(2):
        assert client.post(INTAKE, json={"items": [item(external_ref=f"r{n}")]}).status_code == 200
    res = client.post(INTAKE, json={"items": [item(external_ref="r3")]})
    assert res.status_code == 429 and int(res.headers["Retry-After"]) >= 1


def test_wrong_intake_keys_are_slowed_down(client, clean, monkeypatch):
    monkeypatch.setattr(intake_api, "failures", RateLimiter(limit=3, window_seconds=60))
    for _ in range(3):
        assert client.post(INTAKE, json={"items": [item()]}, headers={"X-Intake-Token": "nope"}).status_code == 401
    # Even the right key waits once the failure budget is spent.
    res = client.post(INTAKE, json={"items": [item()]})
    assert res.status_code == 429


def test_users_cannot_manage_keys_and_the_attempt_is_recorded(client, db, clean):
    res = client.post("/api/v1/intake-keys", json={"name": "x"}, headers=USER)
    assert res.status_code == 403
    refused = events(db, "auth.forbidden")[-1]
    assert refused.actor_label == "Riya Rep" and "/api/v1/intake-keys" in refused.summary


# ------------------------------------------------------------- password login
def test_failed_password_sign_ins_are_rate_limited_per_account(client, clean, monkeypatch):
    monkeypatch.setattr(platform_auth, "login_failures", RateLimiter(limit=2, window_seconds=900))
    tries = []

    def fake_post(url, json, timeout):
        tries.append(json["email"])
        return httpx.Response(401, json={"detail": "Wrong email or password"})

    monkeypatch.setattr(platform_auth.httpx, "post", fake_post)
    body = {"email": "Victim@Example.com", "password": "guess"}
    assert [client.post("/api/auth/login", json=body).status_code for _ in range(2)] == [401, 401]
    res = client.post("/api/auth/login", json={**body, "email": "victim@example.com"})
    assert res.status_code == 429 and "Retry-After" in res.headers
    assert len(tries) == 2  # the third never reached the platform
    other = client.post("/api/auth/login", json={"email": "someone@example.com", "password": "x"})
    assert other.status_code == 401  # other accounts are unaffected


# ------------------------------------------------------------------ settings
def test_settings_change_the_promotion_threshold(client, db, clean):
    s = client.get("/api/v1/settings").json()
    assert s["promote_threshold"] == 55 and not s["promote_threshold_overridden"]
    assert s["admin_emails"] == ["admin@example.com", "boss@example.com"]

    res = client.patch("/api/v1/settings", json={"promote_threshold": 90, "organization_name": "Acme Sales"})
    assert res.status_code == 200 and res.json()["promote_threshold"] == 90
    assert client.get("/api/auth/me").json()["organization"]["name"] == "Acme Sales"

    out = client.post(INTAKE, json={"items": [item(category="", score=80)]}).json()
    assert out["below_threshold"] == 1 and out["created"] == 0

    change = events(db, "settings.update")[-1]
    assert change.detail["promote_threshold"] == {"from": None, "to": 90.0}

    reset = client.patch("/api/v1/settings", json={"reset_promote_threshold": True}).json()
    assert reset["promote_threshold"] == 55 and not reset["promote_threshold_overridden"]
    client.patch("/api/v1/settings", json={"organization_name": "My Organisation"})
    assert client.patch("/api/v1/settings", json={"promote_threshold": 1}, headers=USER).status_code == 403


# ------------------------------------------------------------------ privacy
def test_consent_is_recorded_on_the_timeline(client, make, db, clean, user_id):
    lead = make(headers=USER, name="Consent Case", consent="granted", consent_note="Web form tick box")
    assert lead["consent"] == "granted" and lead["consent_at"]

    res = client.patch(f"/api/v1/leads/{lead['id']}", json={"consent": "withdrawn",
                                                             "consent_note": "Asked us to stop calling"},
                       headers=USER)
    body = res.json()
    assert body["consent"] == "withdrawn" and body["consent_note"] == "Asked us to stop calling"
    assert body["activities"][0]["body"] == "Consent withdrawn. Asked us to stop calling"
    assert events(db, "lead.consent")[-1].detail == {"consent": "withdrawn"}

    same = client.patch(f"/api/v1/leads/{lead['id']}", json={"consent": "withdrawn"}, headers=USER).json()
    assert len(same["activities"]) == len(body["activities"])  # no change, no entry


def test_personal_data_download_is_admin_only_and_complete(client, make, db, clean):
    lead = make(name="Asha Verma", email="asha@example.com", phone="+91 98480 12345")
    client.post(f"/api/v1/leads/{lead['id']}/activities", json={"kind": "call", "body": "Spoke about fees"})

    res = client.get(f"/api/v1/leads/{lead['id']}/personal-data")
    assert res.status_code == 200
    assert f"lead-{lead['id']}-personal-data.json" in res.headers["Content-Disposition"]
    data = res.json()
    assert data["lead"]["email"] == "asha@example.com" and data["lead"]["consent"] == "unknown"
    assert [t["text"] for t in data["timeline"]] == ["Lead added by hand.", "Spoke about fees"]
    assert events(db, "lead.personal_data_export")[-1].target_id == lead["id"]

    assert client.get(f"/api/v1/leads/{lead['id']}/personal-data", headers=USER).status_code == 403


def test_erasure_deletes_records_why_and_blocks_re_adding(client, make, db, clean):
    lead = make(name="Asha Verma", email="Asha@Example.com", phone="+91 98480 12345",
                handle="asha", platform="instagram")
    res = client.post(f"/api/v1/leads/{lead['id']}/erase", json={"reason": "Asked by email on 4 Dec"})
    assert res.status_code == 200 and res.json()["identifiers_blocked"] == 3
    assert client.get(f"/api/v1/leads/{lead['id']}").status_code == 404

    erased = events(db, "lead.erase")[-1]
    assert erased.target_id == lead["id"] and erased.detail["reason"] == "Asked by email on 4 Dec"

    # Not back through intake (any identifier), by hand, or by import.
    out = client.post(INTAKE, json={"items": [item(email="", handle="", phone="098480 12345")]}).json()
    assert out == {"created": 0, "merged": 0, "already_imported": 0, "below_threshold": 0, "suppressed": 1, "auto_assigned": 0}
    res = client.post("/api/v1/leads", json={"name": "Asha again", "email": "asha@example.com"})
    assert res.status_code == 422 and "erased" in res.json()["detail"]
    csv = b"name,email\nAsha V,ASHA@example.com\nNew Person,new@example.com\n"
    imported = client.post("/api/v1/leads/import", files={"file": ("l.csv", csv, "text/csv")}).json()
    assert imported["created"] == 1 and "erased" in imported["errors"][0]["error"]

    # An admin can lift the block (e.g. they came back and consented).
    assert client.post("/api/v1/privacy/blocklist/check", json={"email": "asha@example.com"}).json() == {"blocked": True}
    assert client.post("/api/v1/privacy/blocklist/lift", json={"email": "asha@example.com"}).json() == {"removed": 1}
    assert client.post("/api/v1/leads", json={"name": "Asha", "email": "asha@example.com"}).status_code == 201


def test_erasure_without_blocking_and_user_refusal(client, make, db, clean):
    lead = make(name="Ravi", email="ravi@example.com")
    assert client.post(f"/api/v1/leads/{lead['id']}/erase", json={"reason": "Request"}, headers=USER).status_code == 403
    assert client.post(f"/api/v1/leads/{lead['id']}/erase", json={"reason": ""}).status_code == 422
    res = client.post(f"/api/v1/leads/{lead['id']}/erase", json={"reason": "Duplicate request", "block_future": False})
    assert res.json()["identifiers_blocked"] == 0
    assert client.post("/api/v1/leads", json={"name": "Ravi", "email": "ravi@example.com"}).status_code == 201


# --------------------------------------------------------------------- audit
def test_the_audit_log_records_access_without_personal_data(client, make, db, clean):
    lead = make(name="Meera Iyer", email="meera@example.com", phone="9876543210", company="Iyer Textiles")
    client.get(f"/api/v1/leads/{lead['id']}")
    client.get("/api/v1/leads/export", params={"status": "new", "search": "meera@example.com"})
    client.patch(f"/api/v1/leads/{lead['id']}", json={"owner_id": None})
    client.delete(f"/api/v1/leads/{lead['id']}")

    actions = [e.action for e in events(db)]
    assert actions == ["lead.view", "lead.export", "lead.delete"]
    export = events(db, "lead.export")[0]
    assert export.detail == {"rows": 1, "filters": {"status": "new", "search": "True"}}
    assert export.request_id and export.actor_label == "Test Operator"

    everything = json.dumps([{c.name: str(getattr(e, c.name)) for c in AuditEvent.__table__.columns}
                             for e in events(db)])
    for personal in ("Meera", "meera@example.com", "9876543210", "Iyer Textiles"):
        assert personal not in everything

    page = client.get("/api/v1/audit", params={"action": "lead"}).json()
    assert page["total"] == 3 and page["items"][0]["action"] == "lead.delete"
    assert client.get("/api/v1/audit", params={"action": "lead.view"}).json()["total"] == 1
    assert "lead.export" in client.get("/api/v1/audit/actions").json()
    assert client.get("/api/v1/audit", headers=USER).status_code == 403


def test_sign_ins_are_audited(client, db, clean):
    client.post("/api/auth/platform-session", json={"token": "user-token"})
    signed = events(db, "auth.sign_in")[-1]
    assert signed.actor_label == "Riya Rep" and signed.summary == "Signed in as user"


# ------------------------------------------------------------ observability
def test_every_response_carries_a_request_id(client):
    res = client.get("/api/auth/me")
    assert len(res.headers["X-Request-ID"]) == 16
    assert client.get("/api/auth/me", headers={"X-Request-ID": "trace-123"}).headers["X-Request-ID"] == "trace-123"
    # Anything that isn't a plain token is replaced, not echoed.
    assert client.get("/api/auth/me", headers={"X-Request-ID": "x" * 200}).headers["X-Request-ID"] != "x" * 200


def test_unexpected_errors_get_a_reference_and_show_on_the_system_page(client, clean, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("summary exploded")

    monkeypatch.setattr(leads_service, "summary", boom)
    res = client.get("/api/v1/leads/summary")
    assert res.status_code == 500
    rid = res.headers["X-Request-ID"]
    assert res.json() == {"detail": f"Something went wrong on our side. Reference: {rid}", "request_id": rid}
    assert "summary exploded" not in res.text

    system = client.get("/api/v1/system").json()
    latest = system["recent_errors"][0]
    assert latest["request_id"] == rid and latest["error"] == "RuntimeError: summary exploded"


def test_readiness_checks_the_database_and_schema(client):
    res = client.get("/health/ready")
    assert res.status_code == 200
    body = res.json()
    assert body["checks"]["database"]["ok"] and body["checks"]["schema"]["ok"]
    assert body["checks"]["schema"]["current"] == body["checks"]["schema"]["expected"]
    assert body["status"] in ("ok", "degraded")  # the auth service may be unreachable from CI
    assert client.get("/health").json()["status"] == "ok"


def test_text_log_lines_are_key_value(capsys):
    import logging

    record = logging.LogRecord("crm.http", logging.INFO, __file__, 1, "request", None, None)
    record.fields = {"method": "GET", "path": "/api/v1/leads", "note": "two words"}
    line = logging_setup.TextFormatter().format(record)
    assert line.endswith('INFO crm.http request method=GET path=/api/v1/leads note="two words"')
    assert json.loads(logging_setup.JsonFormatter().format(record))["path"] == "/api/v1/leads"


# ------------------------------------------------------------------ backups
@pytest.fixture
def backup_dir(tmp_path, monkeypatch):
    for sub in ("status", "requests", "uploads"):
        (tmp_path / sub).mkdir()
    monkeypatch.setattr(settings, "BACKUP_DIR", str(tmp_path))
    (tmp_path / "status" / "heartbeat").touch()
    (tmp_path / "crm-20261204T020000Z.dump").write_bytes(b"PGDMP fake backup")
    (tmp_path / "status" / "last-backup.json").write_text(json.dumps(
        {"ok": True, "finished_at": "2099-01-01T00:00:00Z", "file": "crm-20261204T020000Z.dump"}))
    return tmp_path


def test_backups_list_download_and_requests(client, db, clean, backup_dir):
    state = client.get("/api/v1/backups").json()
    assert state["available"] and state["service_alive"] and not state["overdue"]
    assert [f["name"] for f in state["files"]] == ["crm-20261204T020000Z.dump"]

    res = client.get("/api/v1/backups/download", params={"name": "crm-20261204T020000Z.dump"})
    assert res.status_code == 200 and res.content == b"PGDMP fake backup"
    assert events(db, "backup.download")[-1].detail["file"] == "crm-20261204T020000Z.dump"
    for bad in ("../crm.db", "status/last-backup.json", "/etc/passwd", "missing.dump"):
        assert client.get("/api/v1/backups/download", params={"name": bad}).status_code == 404

    assert client.post("/api/v1/backups/run").status_code == 202
    assert (backup_dir / "requests" / "backup-now").read_text() == "Test Operator"

    assert client.post("/api/v1/backups/restore", json={"name": "crm-20261204T020000Z.dump"}).status_code == 422
    res = client.post("/api/v1/backups/restore", json={"name": "crm-20261204T020000Z.dump", "confirm": "RESTORE"})
    assert res.status_code == 202
    assert json.loads((backup_dir / "requests" / "restore.json").read_text())["file"] == "crm-20261204T020000Z.dump"

    assert client.get("/api/v1/backups", headers=USER).status_code == 403


def test_backup_uploads_must_be_pg_dump_archives(client, clean, backup_dir):
    bad = client.post("/api/v1/backups/upload", files={"file": ("x.dump", b"not a dump", "application/octet-stream")})
    assert bad.status_code == 400 and "pg_dump" in bad.json()["detail"]
    good = client.post("/api/v1/backups/upload",
                       files={"file": ("../../evil name.dump", b"PGDMP real enough", "application/octet-stream")})
    assert good.status_code == 201
    name = good.json()["name"]
    assert name.startswith("uploads/") and name.endswith("-evil-name.dump") and ".." not in name
    assert (backup_dir / name).read_bytes() == b"PGDMP real enough"
    assert any(f["kind"] == "uploaded" for f in client.get("/api/v1/backups").json()["files"])


def test_backups_report_unavailable_outside_docker(client, clean, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "BACKUP_DIR", str(tmp_path / "missing"))
    assert client.get("/api/v1/backups").json()["available"] is False
    assert client.post("/api/v1/backups/run").status_code == 409


def test_a_finished_restore_is_recorded(client, db, clean, backup_dir):
    from app.main import Maintenance

    worker = Maintenance()
    (backup_dir / "status" / "restore-result.json").write_text(json.dumps(
        {"ok": True, "file": "crm-20261204T020000Z.dump", "message": "Restored crm-20261204T020000Z.dump."}))
    worker.tick()
    restored = events(db, "backup.restored")[-1]
    assert restored.detail == {"ok": True, "file": "crm-20261204T020000Z.dump"}
    worker.tick()
    assert len(events(db, "backup.restored")) == 1  # once per result


# ------------------------------------------------------------------ dev mode
def test_dev_mode_can_act_as_another_person(client, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_MODE", "dev")
    me = client.get("/api/auth/me", headers={"Authorization": "", "X-Dev-User": "rep@e2e.test"}).json()
    assert me["user"]["email"] == "rep@e2e.test" and me["user"]["role"] == "user"
    boss = client.get("/api/auth/me", headers={"Authorization": "", "X-Dev-User": "boss@example.com"}).json()
    assert boss["user"]["role"] == "admin"  # from CRM_ADMIN_EMAILS
    monkeypatch.setattr(settings, "AUTH_MODE", "platform")
    # In platform mode the header means nothing.
    assert client.get("/api/auth/me", headers={**ADMIN, "X-Dev-User": "rep@e2e.test"}).json()["user"]["email"] \
        == "admin@example.com"

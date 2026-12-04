"""WorkflowHub sign-in, the admin/user roles and who sees which lead."""

import io
import time

import httpx
import jwt
import pytest
from fastapi import HTTPException

from app.api import platform_auth
from app.core.config import settings
from tests.conftest import ADMIN, CALLS, INTAKE_HEADERS, REAL_FETCH, USER, USER2

API = "/api/v1/leads"
INTAKE = "/api/v1/intake/leads"


def ids(client, headers, qs=""):
    return sorted(l["id"] for l in client.get(f"{API}{qs}", headers=headers).json()["items"])


# ------------------------------------------------------------------ sign-in
def test_every_route_needs_a_platform_identity(client):
    client.headers.clear()
    assert client.get(API).status_code == 401
    assert client.get(f"{API}/summary").status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    assert client.get(API, headers={"Authorization": "Bearer forged"}).status_code == 401
    assert client.get(API, headers={"Authorization": "Basic admin-token"}).status_code == 401
    # The platform's own header works as well as a bearer token.
    assert client.get(API, headers={"X-Auth-Token": "user-token"}).status_code == 200


def test_platform_config_is_public_and_turns_the_gate_on(client):
    client.headers.clear()
    assert client.get("/api/auth/platform-config").json() == {"sso_enabled": True, "auth_mode": "platform"}


def test_platform_session_exchanges_a_verified_token(client):
    client.headers.clear()
    res = client.post("/api/auth/platform-session", json={"token": "user-token"})
    assert res.status_code == 200
    body = res.json()
    assert body["access_token"] == "user-token"
    assert body["user"]["email"] == "riya@example.com" and body["user"]["role"] == "user"
    assert client.post("/api/auth/platform-session", json={"token": "garbage"}).status_code == 401


def test_roles_come_from_crm_admin_emails_case_insensitively(client, monkeypatch):
    assert client.get("/api/auth/me", headers=ADMIN).json()["user"]["role"] == "admin"
    assert client.get("/api/auth/me", headers=USER).json()["user"]["role"] == "user"
    # Re-decided on every request: dropping an email demotes at once.
    monkeypatch.setattr(settings, "CRM_ADMIN_EMAILS", "riya@EXAMPLE.com")
    assert client.get("/api/auth/me", headers=ADMIN).json()["user"]["role"] == "user"
    assert client.get("/api/auth/me", headers=USER).json()["user"]["role"] == "admin"


def test_no_admin_configured_is_reported(client, monkeypatch):
    monkeypatch.setattr(settings, "CRM_ADMIN_EMAILS", "")
    me = client.get("/api/auth/me").json()
    assert me["admin_configured"] is False and me["user"]["role"] == "user"


def test_token_checks_are_cached_for_a_minute(client):
    for _ in range(3):
        assert client.get(API, headers=USER).status_code == 200
    assert CALLS.count("user-token") == 1


def test_a_disabled_account_is_refused(client, db):
    from app.models.org import User

    client.get("/api/auth/me", headers=USER2)
    sam = db.query(User).filter(User.email == "sam@example.com").one()
    sam.is_active = False
    db.commit()
    try:
        assert client.get(API, headers=USER2).status_code == 403
    finally:
        sam.is_active = True
        db.commit()


def test_auth_service_failures_fail_closed(monkeypatch):
    monkeypatch.setattr(settings, "WFH_AUTH_SERVICE_URL", "http://127.0.0.1:9/api")
    with pytest.raises(HTTPException) as down:
        REAL_FETCH("any-token")
    assert down.value.status_code == 503

    def answer(status, body):
        return lambda *a, **k: httpx.Response(status, json=body, request=httpx.Request("GET", "http://x"))

    monkeypatch.setattr(httpx, "get", answer(401, {"detail": "Invalid Token!"}))
    with pytest.raises(HTTPException) as rejected:
        REAL_FETCH("any-token")
    assert rejected.value.status_code == 401

    monkeypatch.setattr(httpx, "get", answer(200, {"email": "no-sub@example.com"}))
    with pytest.raises(HTTPException) as no_sub:
        REAL_FETCH("any-token")
    assert no_sub.value.status_code == 401

    monkeypatch.setattr(httpx, "get", answer(200, {"sub": "9", "email": "ok@example.com"}))
    assert REAL_FETCH("any-token")["sub"] == "9"


def test_password_login_goes_through_the_platform(client, monkeypatch):
    client.headers.clear()

    def platform_login(url, json, timeout):
        assert url.endswith("/users/login")
        ok = json == {"email": "riya@example.com", "password": "right"}
        return httpx.Response(200 if ok else 401, json={"access_token": "user-token"} if ok else
                              {"detail": "Wrong email or password"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", platform_login)
    good = client.post("/api/auth/login", json={"email": "riya@example.com", "password": "right"})
    assert good.status_code == 200 and good.json()["user"]["email"] == "riya@example.com"
    bad = client.post("/api/auth/login", json={"email": "riya@example.com", "password": "wrong"})
    assert bad.status_code == 401 and bad.json()["detail"] == "Wrong email or password"


def _forwarded(sub, email, secret="test-app-secret", **extra):
    claims = {"sub": sub, "email": email, "name": "Agent Caller", "iss": "workflowhub",
              "aud": "crm-lead-management", "exp": int(time.time()) + 60, **extra}
    return {"X-Wfh-User": jwt.encode(claims, secret, algorithm="HS256")}


def test_calls_forwarded_by_workflowhub_act_as_the_person_asking(client):
    client.headers.clear()
    me = client.get("/api/auth/me", headers=_forwarded("202", "riya@example.com")).json()
    assert me["user"]["email"] == "riya@example.com" and me["user"]["role"] == "user"
    assert client.get(API, headers=_forwarded("202", "riya@example.com", secret="wrong")).status_code == 401
    assert client.get(API, headers=_forwarded("202", "riya@example.com", aud="other-app")).status_code == 401
    assert client.get(API, headers=_forwarded("202", "riya@example.com", exp=1)).status_code == 401


def test_dev_mode_needs_no_sign_in_and_switches_the_gate_off(client, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_MODE", "dev")
    monkeypatch.setattr(settings, "BOOTSTRAP_EMAIL", "dev@localhost")
    client.headers.clear()
    me = client.get("/api/auth/me").json()
    assert me["user"]["email"] == "dev@localhost" and me["user"]["role"] == "admin"
    assert client.get("/api/auth/platform-config").json()["sso_enabled"] is False
    assert client.post("/api/auth/platform-session", json={"token": "user-token"}).status_code == 404


# --------------------------------------------------------------- visibility
def test_a_user_sees_only_leads_they_created_or_own(client, make, user_id):
    riya, sam = user_id(USER), user_id(USER2)
    mine = make(name="Riya's", headers=USER)
    assert mine["owner_id"] == riya and mine["created_by_id"] == riya  # a user's new lead is theirs
    theirs = make(name="Sam's", headers=USER2)
    admins = make(name="Admin's unassigned")

    assert ids(client, USER) == [mine["id"]]
    assert ids(client, USER2) == [theirs["id"]]
    assert ids(client, ADMIN) == sorted([mine["id"], theirs["id"], admins["id"]])

    # Someone else's lead does not exist as far as Riya can tell.
    for call in (
        lambda: client.get(f"{API}/{theirs['id']}", headers=USER),
        lambda: client.patch(f"{API}/{theirs['id']}", json={"name": "x"}, headers=USER),
        lambda: client.post(f"{API}/{theirs['id']}/status", json={"status": "qualified"}, headers=USER),
        lambda: client.post(f"{API}/{theirs['id']}/activities", json={"body": "x"}, headers=USER),
    ):
        assert call().status_code == 404

    assert client.get(f"{API}/summary", headers=USER).json()["total"] == 1
    assert client.get(f"{API}/summary", headers=ADMIN).json()["total"] == 3
    board = client.get(f"{API}/board", headers=USER).json()
    assert sum(col["total"] for col in board.values()) == 1
    assert [l["id"] for l in board["new"]["items"]] == [mine["id"]]

    # Assigning a lead to Sam makes it his to see and work.
    client.patch(f"{API}/{admins['id']}", json={"owner_id": sam})
    assert ids(client, USER2) == sorted([theirs["id"], admins["id"]])
    assert client.post(f"{API}/{admins['id']}/status", json={"status": "qualified"},
                       headers=USER2).json()["qualified_by"] == "Sam Seller"


def test_intake_leads_wait_unassigned_for_an_admin(client, user_id):
    riya = user_id(USER)
    item = {"external_ref": "t:1", "name": "Inbound", "score": 90, "kind": "message"}
    assert client.post(INTAKE, json={"items": [item]}).json()["created"] == 1
    assert ids(client, USER) == []
    (lead,) = client.get(API, headers=ADMIN).json()["items"]
    assert lead["owner_id"] is None and lead["created_by_id"] is None
    client.patch(f"{API}/{lead['id']}", json={"owner_id": riya})
    assert ids(client, USER) == [lead["id"]]


def test_a_duplicate_belonging_to_someone_else_is_not_revealed(client, make, user_id):
    user_id(USER2)
    theirs = make(name="Secret Client", email="vip@example.com", headers=USER2)
    res = client.post(API, json={"name": "Me too", "email": "vip@example.com"}, headers=USER)
    assert res.status_code == 409
    detail = res.json()["detail"]
    assert detail["duplicate_id"] is None and "Secret Client" not in detail["message"]
    # The admin is told which lead it is.
    assert client.post(API, json={"name": "x", "email": "vip@example.com"}).json()["detail"][
        "duplicate_id"] == theirs["id"]


# -------------------------------------------------------------- admin-only
def test_admin_only_actions_are_refused_to_users(client, make, user_id):
    riya, sam = user_id(USER), user_id(USER2)
    mine = make(name="Mine", headers=USER)
    csv = io.BytesIO(b"name,email\nAna,ana@example.com\n")

    assert client.delete(f"{API}/{mine['id']}", headers=USER).status_code == 403
    assert client.patch(f"{API}/{mine['id']}", json={"owner_id": sam}, headers=USER).status_code == 403
    assert client.patch(f"{API}/{mine['id']}", json={"owner_id": None}, headers=USER).status_code == 403
    assert client.post(API, json={"name": "For Sam", "owner_id": sam}, headers=USER).status_code == 403
    assert client.get(f"{API}/export", headers=USER).status_code == 403
    assert client.post(f"{API}/import", files={"file": ("l.csv", csv, "text/csv")}, headers=USER).status_code == 403
    assert client.get("/api/v1/users", headers=USER).status_code == 403

    # Setting yourself, or leaving the owner unchanged, is not "assigning".
    assert client.post(API, json={"name": "Self", "owner_id": riya}, headers=USER).status_code == 201
    assert client.patch(f"{API}/{mine['id']}", json={"owner_id": riya, "notes": "ok"}, headers=USER).status_code == 200

    # The admin can do all of it.
    assert client.patch(f"{API}/{mine['id']}", json={"owner_id": sam}).json()["owner_name"] == "Sam Seller"
    assert client.get(f"{API}/export").status_code == 200
    people = {u["email"]: u for u in client.get("/api/v1/users").json()}
    assert people["riya@example.com"]["role"] == "user" and people["admin@example.com"]["role"] == "admin"
    assert client.delete(f"{API}/{mine['id']}").status_code == 204


def test_owner_must_be_an_active_user(client, make):
    lead = make()
    assert client.patch(f"{API}/{lead['id']}", json={"owner_id": 99999}).status_code == 400
    assert client.post(API, json={"name": "x", "owner_id": 99999}).status_code == 400


def test_import_assigns_owners_by_email_or_name(client, user_id):
    riya = user_id(USER)
    csv = b"name,email,assigned_to\nA,a@example.com,riya@example.com\nB,b@example.com,riya rep\nC,c@example.com,Nobody\n"
    res = client.post(f"{API}/import", files={"file": ("l.csv", io.BytesIO(csv), "text/csv")}).json()
    assert res["created"] == 3 and res["unknown_owners"] == ["Nobody"]
    owners = {l["name"]: l["owner_id"] for l in client.get(API).json()["items"]}
    assert owners == {"A": riya, "B": riya, "C": None}


def test_intake_fails_closed_without_a_configured_token(client, monkeypatch):
    item = {"items": [{"name": "x", "score": 90}]}
    monkeypatch.setattr(settings, "INTAKE_TOKEN", "")
    assert client.post(INTAKE, json=item).status_code == 401
    monkeypatch.setattr(settings, "AUTH_MODE", "dev")
    # Dev mode with nothing configured: a call without a key gets through...
    assert client.post(INTAKE, json=item, headers={"X-Intake-Token": ""}).status_code == 200
    # ...but a key that is sent must still be a real one.
    assert client.post(INTAKE, json=item).status_code == 401

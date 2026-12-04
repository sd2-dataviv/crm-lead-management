"""Test setup.

The app is pointed at a throwaway SQLite file *before* it is imported, and the
real startup path (Alembic migrations in the lifespan hook) builds the schema —
so the suite exercises the migration, not a `create_all` shortcut.

Sign-in runs in production mode (AUTH_MODE=platform). Only the call to the
WorkflowHub auth service is replaced: `fetch_token_details` answers from the
TOKENS table below, so everything after it — caching, user sync, roles and
visibility — is the real code.
"""

import os
import tempfile
from pathlib import Path

# TEST_DATABASE_URL runs the suite against another engine (e.g. a throwaway
# Postgres database). Never point it at a database whose data you want: tests
# delete every lead.
_DB = Path(tempfile.mkdtemp(prefix="crm-tests-")) / "test.db"
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_DB.as_posix()}"
os.environ["DB_HOST"] = ""
os.environ["AUTH_MODE"] = "platform"
os.environ["CRM_ADMIN_EMAILS"] = "admin@example.com, Boss@Example.com"
os.environ["INTAKE_TOKEN"] = "test-intake-token"
os.environ["PROMOTE_THRESHOLD"] = "55"
os.environ["WFH_APP_API_SECRET"] = "test-app-secret"
os.environ["WFH_APP_API_AUDIENCE"] = "crm-lead-management"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.api import platform_auth  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.lead import Lead, LeadActivity  # noqa: E402

#: What the fake auth service says about each token.
TOKENS = {
    "admin-token": {"sub": "101", "email": "admin@example.com", "full_name": "Test Operator"},
    "user-token": {"sub": "202", "email": "riya@example.com", "full_name": "Riya Rep"},
    "user2-token": {"sub": "303", "email": "sam@example.com", "full_name": "Sam Seller"},
}
ADMIN = {"Authorization": "Bearer admin-token"}
USER = {"Authorization": "Bearer user-token"}
USER2 = {"Authorization": "Bearer user2-token"}
INTAKE_HEADERS = {"X-Intake-Token": "test-intake-token"}

#: Every token the fake auth service has been asked about, in order.
CALLS: list[str] = []
#: The real implementation, for tests of the HTTP call itself.
REAL_FETCH = platform_auth.fetch_token_details


def _fake_details(token: str) -> dict:
    CALLS.append(token)
    if token not in TOKENS:
        raise HTTPException(401, "Invalid or expired platform session")
    return dict(TOKENS[token])


@pytest.fixture(scope="session")
def _client():
    platform_auth.fetch_token_details = _fake_details
    with TestClient(app) as client:
        yield client


@pytest.fixture
def client(_client):
    """An admin's client against an empty leads table."""
    with SessionLocal() as db:
        db.query(LeadActivity).delete()
        db.query(Lead).delete()
        db.commit()
    platform_auth.clear_cache()
    CALLS.clear()
    _client.headers.clear()
    _client.headers.update({**ADMIN, **INTAKE_HEADERS})
    return _client


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def make(client):
    """Create a lead through the API (as the admin unless headers are given)."""

    def _make(headers=None, **fields):
        fields.setdefault("name", "Asha Verma")
        res = client.post("/api/v1/leads", json=fields, headers=headers)
        assert res.status_code == 201, res.text
        return res.json()

    return _make


@pytest.fixture
def user_id(client):
    """Ids of the test people, signing each in once so their rows exist."""

    def _id(headers) -> int:
        return client.get("/api/auth/me", headers=headers).json()["user"]["id"]

    return _id

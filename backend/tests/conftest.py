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
# AI jobs run when a test calls run_pending(), against FakeLLM — never the real server.
os.environ["AI_WORKER"] = "false"
os.environ["AI_ENABLED"] = "true"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.ai import jobs as ai_jobs  # noqa: E402
from app.ai import llm  # noqa: E402
from app.ai.llm import Completion  # noqa: E402
from app.api import platform_auth  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.ai import AIJob  # noqa: E402
from app.models.discovery import Prospect, ProspectSearch  # noqa: E402
from app.models.lead import Lead, LeadActivity, LeadTask  # noqa: E402
from app.models.org import Organization, User  # noqa: E402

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


class FakeLLM:
    """Stands in for the Ollama server. Answers by task (told apart by the
    schema), or with what a test queued in `replies`; records every call."""

    model = "fake-model:1b"

    def __init__(self):
        self.calls: list[dict] = []
        self.replies: list = []
        self.server = {"ok": True, "model": self.model, "loaded": True}

    def complete(self, system, user, schema, *, max_tokens=1500, temperature=0.0, context_tokens=None):
        self.calls.append({"system": system, "user": user, "schema": schema})
        reply = self.replies.pop(0) if self.replies else self.default(schema)
        if isinstance(reply, Exception):
            raise reply
        return Completion(data=reply, model=self.model, tokens_in=100, tokens_out=20, ms=5)

    @staticmethod
    def default(schema: dict) -> dict:
        props = schema["properties"]
        if "score" in props:
            return {"score": 72, "reason": "Asked for a price.", "signals": ["price"], "manipulation_attempt": False}
        if "since_last_contact" in props:
            return {"summary": "Wants pricing.", "since_last_contact": "Nothing new since the last contact.",
                    "next_step": "Send the fees."}
        if "body" in props:
            return {"language": "English", "subject": "Your question",
                    "body": "Hi {first_name}, thanks for asking. Regards, {sender_name}"}
        if "explanation" in props:
            return {"understood": True, "open_only": False, "status": "qualified", "platform": "", "source": "",
                    "owner": "", "min_score": -1, "search": "", "due": "", "sort": "score", "order": "desc",
                    "explanation": "Qualified leads."}
        if "themes" in props:
            return {"themes": [], "summary": "Nothing stands out."}
        if "fit" in props:
            return {"fit": 64, "reason": "A coaching centre that runs batches.", "industry": "Education",
                    "manipulation_attempt": False}
        raise AssertionError(f"FakeLLM: no default for {list(props)}")

    def status(self) -> dict:
        return dict(self.server)


FAKE_LLM = FakeLLM()


@pytest.fixture(scope="session")
def _client():
    platform_auth.fetch_token_details = _fake_details
    llm.use(FAKE_LLM)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def client(_client):
    """An admin's client against an empty leads table."""
    with SessionLocal() as db:
        db.query(Prospect).delete()
        db.query(ProspectSearch).delete()
        db.query(AIJob).delete()
        db.query(LeadActivity).delete()
        db.query(LeadTask).delete()
        db.query(Lead).delete()
        for org in db.query(Organization):
            org.ai_enabled, org.ai_auto_score, org.ai_daily_limit = True, True, None
            org.auto_assign = False
        for person in db.query(User):
            person.takes_new_leads, person.last_assigned_at = False, None
        db.commit()
    FAKE_LLM.calls.clear()
    FAKE_LLM.replies.clear()
    FAKE_LLM.server = {"ok": True, "model": FAKE_LLM.model, "loaded": True}
    llm.clear_status_cache()
    ai_jobs.reset_pause()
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


@pytest.fixture
def fake_llm(client):
    """The fake model server, reset for this test."""
    return FAKE_LLM

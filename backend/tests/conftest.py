"""Test setup.

The app is pointed at a throwaway SQLite file *before* it is imported, and the
real startup path (Alembic migrations in the lifespan hook) builds the schema —
so the suite exercises the migration, not a `create_all` shortcut.
"""

import os
import tempfile
from pathlib import Path

# TEST_DATABASE_URL runs the suite against another engine (e.g. a throwaway
# Postgres database). Never point it at a database whose data you want: tests
# delete every lead.
_DB = Path(tempfile.mkdtemp(prefix="crm-tests-")) / "test.db"
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_DB.as_posix()}"
os.environ["BOOTSTRAP_EMAIL"] = "tester@example.com"
os.environ["BOOTSTRAP_NAME"] = "Test Operator"
os.environ["INTAKE_TOKEN"] = ""
os.environ["PROMOTE_THRESHOLD"] = "55"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.lead import Lead, LeadActivity  # noqa: E402


@pytest.fixture(scope="session")
def _client():
    with TestClient(app) as client:
        yield client


@pytest.fixture
def client(_client):
    """A client against an empty leads table."""
    with SessionLocal() as db:
        db.query(LeadActivity).delete()
        db.query(Lead).delete()
        db.commit()
    return _client


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def make(client):
    """Create a lead through the API and return its JSON."""

    def _make(**fields):
        fields.setdefault("name", "Asha Verma")
        res = client.post("/api/v1/leads", json=fields)
        assert res.status_code == 201, res.text
        return res.json()

    return _make

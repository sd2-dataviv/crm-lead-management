"""Schema migrations applied to data written by an older version.

Alembic runs in a subprocess against its own SQLite file, because the app's
engine is bound to the test database at import time.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def alembic(db: Path, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}", "DB_HOST": ""}
    subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True,
                   capture_output=True)


def test_v1_owner_names_become_users_or_notes(tmp_path):
    db = tmp_path / "v1.db"
    alembic(db, "upgrade", "0001")
    con = sqlite3.connect(db)
    con.execute("INSERT INTO organizations (id, name, slug, created_at, updated_at) "
                "VALUES (1, 'Org', 'default', '2026-01-01', '2026-01-01')")
    con.execute("INSERT INTO users (id, organization_id, email, full_name, role, is_active, created_at, updated_at) "
                "VALUES (1, 1, 'aman@example.com', 'Aman Kumar', 'owner', 1, '2026-01-01', '2026-01-01')")
    lead = ("INSERT INTO leads (organization_id, name, handle, email, phone, company, location, platform, source, "
            "message, interest, status, score, score_reason, qualified_by, disqualified_reason, lost_reason, owner, "
            "notes, next_action, ai_analysis, created_at, updated_at) VALUES "
            "(1, ?, '', '', '', '', '', '', 'manual', '', '', 'new', 0, '', '', '', '', ?, ?, '', '{}', "
            "'2026-01-01', '2026-01-01')")
    con.executemany(lead, [
        ("By name", "aman kumar", ""),
        ("By email", "AMAN@example.com", ""),
        ("Unknown", "Priya", "Call back"),
        ("Nobody", "", ""),
    ])
    # Timeline rows hang off leads with ON DELETE CASCADE: SQLite's table
    # rebuilds must not take them with it.
    con.execute("INSERT INTO lead_activities (organization_id, lead_id, kind, body, actor_label, meta, occurred_at) "
                "SELECT 1, id, 'note', 'kept', 'Aman Kumar', '{}', '2026-01-01' FROM leads")
    con.execute("UPDATE leads SET next_action = 'Send brochure', next_action_due = '2026-02-01' WHERE name = 'By name'")
    con.execute("UPDATE leads SET next_action_due = '2026-03-01' WHERE name = 'Nobody'")
    con.commit()
    con.close()

    alembic(db, "upgrade", "head")
    con = sqlite3.connect(db)
    rows = {name: (owner_id, notes) for name, owner_id, notes in
            con.execute("SELECT name, owner_id, notes FROM leads")}
    role = con.execute("SELECT role FROM users WHERE id = 1").fetchone()[0]
    activities = con.execute("SELECT COUNT(*) FROM lead_activities").fetchone()[0]
    consent = {row[0] for row in con.execute("SELECT consent FROM leads")}
    tasks = {name: (title, due, assignee) for name, title, due, assignee in con.execute(
        "SELECT l.name, t.title, t.due, t.assignee_id FROM lead_tasks t JOIN leads l ON l.id = t.lead_id")}
    next_actions = dict(con.execute("SELECT name, next_action FROM leads WHERE name = 'Nobody'"))
    con.close()

    # 0005: each next action became the lead's first task, for its owner.
    assert tasks == {"By name": ("Send brochure", "2026-02-01", 1), "Nobody": ("Follow up", "2026-03-01", None)}
    assert next_actions == {"Nobody": "Follow up"}

    assert activities == 4, "timeline rows were lost in a table rebuild"
    assert consent == {"unknown"}  # 0003: existing leads have no recorded consent

    assert rows["By name"] == (1, "") and rows["By email"] == (1, "")
    assert rows["Unknown"] == (None, "Call back | Owner before v2: Priya")
    assert rows["Nobody"] == (None, "")
    assert role == "admin"  # v1's single operator administered everything

    # And back down again, owners restored as names.
    alembic(db, "downgrade", "0001")
    con = sqlite3.connect(db)
    owners = dict(con.execute("SELECT name, owner FROM leads"))
    activities = con.execute("SELECT COUNT(*) FROM lead_activities").fetchone()[0]
    con.close()
    assert activities == 4
    assert owners["By name"] == "Aman Kumar" and owners["Nobody"] == ""

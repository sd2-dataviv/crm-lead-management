"""Apply Alembic migrations — safely when several API processes start at once.

On Postgres, a session-level advisory lock makes concurrent starters queue:
the first migrates, the rest find nothing pending. SQLite serialises writers
itself and is only used by a single local process.
"""

from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import text

from app.db.session import IS_SQLITE, engine

logger = logging.getLogger("crm.migrate")

#: Arbitrary, fixed: identifies "CRM schema migration" among advisory locks.
LOCK_ID = 731_020_241


def _config():
    from alembic.config import Config

    backend_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic").replace("%", "%%"))
    return cfg


def upgrade() -> None:
    """Bring the schema to head. Raises on failure (callers treat that as fatal)."""
    from alembic import command

    cfg = _config()
    if IS_SQLITE:
        command.upgrade(cfg, "head")
        return
    with engine.connect() as lock_conn:
        logger.info("waiting for the migration lock")
        lock_conn.execute(text("SELECT pg_advisory_lock(:id)"), {"id": LOCK_ID})
        lock_conn.commit()  # the lock is per session; don't sit "idle in transaction"
        try:
            command.upgrade(cfg, "head")
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})
            lock_conn.commit()

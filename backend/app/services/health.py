"""Readiness checks, for /health/ready and the admin System page.

  database      can we run a query                         → failure = down
  schema        is the database at the code's migration    → failure = down
  auth_service  can we reach WorkflowHub's auth service    → failure = degraded
  backups       is the backup service alive and current    → failure = degraded
  ai            can we reach the model server (if AI is on) → failure = degraded

"down" means the app cannot serve (503); "degraded" means it serves but
something needs attention.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import httpx
from sqlalchemy import text

from app.core.config import settings
from app.db.session import engine
from app.services import backups

_auth_cache: tuple[float, dict] | None = None
_auth_lock = threading.Lock()
AUTH_CACHE_SECONDS = 30


def _database() -> dict:
    started = time.perf_counter()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"ok": True, "ms": round((time.perf_counter() - started) * 1000, 1)}
    except Exception as exc:  # noqa: BLE001 — any failure is the answer
        return {"ok": False, "error": type(exc).__name__}


def head_revision() -> str | None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    backend_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic").replace("%", "%%"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def current_revision() -> str | None:
    """The database's migration, read directly (Alembic's own reader logs on every call)."""
    with engine.connect() as conn:
        try:
            return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        except Exception:  # noqa: BLE001 — no table yet: an empty database
            return None


def _schema() -> dict:
    try:
        current, head = current_revision(), head_revision()
        return {"ok": current == head, "current": current, "expected": head}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__}


def _auth_service() -> dict:
    if settings.AUTH_MODE != "platform":
        return {"ok": True, "skipped": "dev mode"}
    global _auth_cache
    now = time.monotonic()
    with _auth_lock:
        if _auth_cache and _auth_cache[0] > now:
            return _auth_cache[1]
    started = time.perf_counter()
    try:
        # Any HTTP answer means it is reachable; no token is sent.
        httpx.get(settings.WFH_AUTH_SERVICE_URL.rstrip("/") + "/tokens/details", timeout=4)
        result = {"ok": True, "ms": round((time.perf_counter() - started) * 1000, 1)}
    except httpx.HTTPError as exc:
        result = {"ok": False, "error": type(exc).__name__}
    with _auth_lock:
        _auth_cache = (now + AUTH_CACHE_SECONDS, result)
    return result


def _backups() -> dict:
    state = backups.status()
    if not state["available"]:
        return {"ok": True, "skipped": state["reason"]}
    last = state.get("last_backup") or {}
    return {
        "ok": state["service_alive"] and not state["overdue"],
        "service_alive": state["service_alive"],
        "last_backup_at": last.get("finished_at"),
        "last_backup_ok": last.get("ok"),
        "overdue": state["overdue"],
    }


def _ai() -> dict:
    if not settings.AI_ENABLED:
        return {"ok": True, "skipped": "AI_ENABLED is false"}
    from app.ai import llm

    return llm.cached_status()


_web_search_status = {"at": 0.0, "value": None}


def _web_search() -> dict:
    """The Lead Finder's SearXNG, if configured. Never more than once a minute."""
    if not (settings.DISCOVERY_ENABLED and settings.DISCOVERY_WEB_SEARCH and settings.SEARXNG_URL.strip()):
        return {"ok": True, "skipped": "web search is off"}
    if _web_search_status["value"] is not None and time.monotonic() - _web_search_status["at"] < 60:
        return _web_search_status["value"]
    started = time.perf_counter()
    try:
        ok = httpx.get(settings.SEARXNG_URL.rstrip("/") + "/healthz", timeout=3).status_code == 200
        value = {"ok": ok, "ms": round((time.perf_counter() - started) * 1000, 1)} if ok else \
            {"ok": False, "error": "SearXNG is not healthy"}
    except httpx.HTTPError:
        value = {"ok": False, "error": "SearXNG could not be reached"}
    _web_search_status.update(at=time.monotonic(), value=value)
    return value


def readiness() -> dict:
    checks = {"database": _database()}
    checks["schema"] = _schema() if checks["database"]["ok"] else {"ok": False, "error": "database down"}
    checks["auth_service"] = _auth_service()
    checks["backups"] = _backups()
    checks["ai"] = _ai()
    checks["web_search"] = _web_search()
    if not (checks["database"]["ok"] and checks["schema"]["ok"]):
        overall = "down"
    elif not all(c["ok"] for c in checks.values()):
        overall = "degraded"
    else:
        overall = "ok"
    return {"status": overall, "version": settings.APP_VERSION, "auth_mode": settings.AUTH_MODE, "checks": checks}

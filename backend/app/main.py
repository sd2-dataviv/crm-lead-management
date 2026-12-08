"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core import context
from app.core.config import settings
from app.core.logging_setup import configure as configure_logging

configure_logging(settings.LOG_FORMAT, settings.LOG_LEVEL)

from app.ai import jobs as ai_jobs  # noqa: E402
from app.api.platform_auth import router as auth_router  # noqa: E402
from app.api.v1 import api_router  # noqa: E402
from app.db import migrate  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.services import audit, backups, health, identity  # noqa: E402
from app.services.finder import runs as finder_runs

logger = logging.getLogger("crm")
http_log = logging.getLogger("crm.http")


def run_pending_migrations() -> None:
    """Bring the schema up to date (under a lock on Postgres).

    A failure is fatal on purpose: serving against a half-migrated schema only
    moves the error to the first request. With RUN_MIGRATIONS=false the schema
    must already be current — run `python -m app.cli migrate` first.
    """
    if settings.RUN_MIGRATIONS:
        migrate.upgrade()
        logger.info("Database schema is up to date.")
        return
    current, head = health.current_revision(), health.head_revision()
    if current != head:
        raise RuntimeError(f"Database schema is at {current}, the code needs {head}. "
                           "Run `python -m app.cli migrate` (RUN_MIGRATIONS is false).")
    logger.info("Database schema is current (migrations run separately).")


# --------------------------------------------------------------- maintenance
class Maintenance(threading.Thread):
    """Background housekeeping, every few seconds:

    - after the backup service finishes a restore, re-apply migrations (the
      backup may predate the code) and record the outcome in the audit log of
      the restored database;
    - prune the audit log past its retention, once a day.
    """

    def __init__(self):
        super().__init__(name="crm-maintenance", daemon=True)
        self.stop = threading.Event()
        self.restore_seen = backups.restore_result_stamp()

    def run(self) -> None:
        # Short: a restored backup may predate the schema, and requests fail
        # until it is migrated. Pruning limits itself to once a day.
        while not self.stop.wait(10):
            try:
                self.tick()
            except Exception:  # keep the thread alive; the error is logged
                logger.exception("maintenance step failed")

    def tick(self) -> None:
        stamp = backups.restore_result_stamp()
        if stamp and stamp != self.restore_seen:
            self.restore_seen = stamp
            result = backups.status().get("last_restore") or {}
            logger.warning("restore finished", extra={"fields": {"ok": result.get("ok"), "file": result.get("file")}})
            if result.get("ok"):
                run_pending_migrations()
                from app.api import platform_auth

                platform_auth.clear_cache()  # user rows may have changed under us
            with SessionLocal() as db:
                audit.record(db, identity.organization(db).id, "backup.restored",
                             summary=str(result.get("message", ""))[:500],
                             detail={"ok": result.get("ok"), "file": result.get("file")})
        with SessionLocal() as db:
            audit.maybe_prune(db)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting %s %s", settings.APP_NAME, settings.APP_VERSION)
    run_pending_migrations()
    if settings.AUTH_MODE == "dev":
        logger.warning(
            "AUTH_MODE=dev — NO SIGN-IN. Every request acts as %s (%s). Never deploy like this.",
            settings.BOOTSTRAP_EMAIL or "owner@localhost", settings.DEV_ROLE,
        )
    else:
        logger.info("Sign-in via WorkflowHub at %s", settings.WFH_AUTH_SERVICE_URL)
        if not settings.admin_emails:
            logger.warning("CRM_ADMIN_EMAILS is empty — nobody can assign, delete, import or export.")
    logger.info("Backups: %s", "backup service attached" if backups.available() else "not available here")
    if settings.AI_ENABLED:
        logger.info("AI assistant: model %s at %s", settings.LLM_MODEL, settings.LLM_BASE_URL)
    else:
        logger.info("AI assistant: switched off (AI_ENABLED=false)")
    with SessionLocal() as db:
        if (cut := finder_runs.recover(db)):
            logger.warning("Lead Finder: %d search run(s) were cut off by the restart", cut)
    worker = Maintenance()
    worker.start()
    ai_worker = None
    if settings.AI_WORKER:
        ai_worker = ai_jobs.Worker()
        ai_worker.start()
    yield
    worker.stop.set()
    if ai_worker:
        ai_worker.shutdown()


app = FastAPI(
    title=settings.APP_NAME,
    description="Lead capture, qualification and pipeline tracking. The AI scores; a human qualifies.",
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)

_RID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
QUIET_PATHS = ("/health",)


def _client_ip(request: Request) -> str:
    """Best effort, for the audit log: the nearest proxy's view of the caller."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()[:64]
    return request.client.host if request.client else ""


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Request id, one log line per request, and a clean 500 with a reference."""
    incoming = request.headers.get("x-request-id", "")
    rid = incoming if _RID.match(incoming) else uuid.uuid4().hex[:16]
    tokens = (context.request_id.set(rid), context.client_ip.set(_client_ip(request)), context.user_id.set(None))
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        # Logged with its traceback (and kept for the System page); the caller
        # gets a reference to quote, never internals.
        logger.exception("unhandled error", extra={"fields": {"method": request.method, "path": request.url.path}})
        response = JSONResponse(
            status_code=500,
            content={"detail": f"Something went wrong on our side. Reference: {rid}", "request_id": rid},
        )
    ms = round((time.perf_counter() - started) * 1000, 1)
    response.headers["X-Request-ID"] = rid
    if not request.url.path.startswith(QUIET_PATHS) or response.status_code >= 500:
        level = logging.ERROR if response.status_code >= 500 else (
            logging.WARNING if response.status_code in (401, 403, 429) else logging.INFO)
        # Path only: query strings can hold search text (names, emails).
        http_log.log(level, "request", extra={"fields": {
            "method": request.method, "path": request.url.path, "status": response.status_code, "ms": ms}})
    for var, token in zip((context.request_id, context.client_ip, context.user_id), tokens):
        var.reset(token)
    return response


@app.get("/health", tags=["system"])
def health_live():
    """Liveness: the process answers. Cheap — used by Docker's healthcheck."""
    return {"status": "ok", "app": settings.APP_NAME, "version": settings.APP_VERSION}


@app.get("/health/ready", tags=["system"])
def health_ready():
    """Readiness: database, schema, auth service, backups. 503 when the app cannot serve."""
    report = health.readiness()
    return JSONResponse(report, status_code=503 if report["status"] == "down" else 200)


# /api/auth/* — where WorkflowHub looks for platform-config and its helper posts.
app.include_router(auth_router, prefix="/api")
app.include_router(api_router, prefix=settings.API_V1_PREFIX)

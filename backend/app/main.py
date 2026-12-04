"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.platform_auth import router as auth_router
from app.api.v1 import api_router
from app.core.config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-8s %(name)s: %(message)s")
logger = logging.getLogger("crm")


def run_pending_migrations() -> None:
    """Bring the schema up to date. Alembic no-ops when nothing is pending.

    Run at startup so a fresh checkout works with a bare `uvicorn app.main:app`
    — without it a new SQLite file has no tables. A failure is fatal on
    purpose: serving against a half-migrated schema only moves the error to
    the first request.
    """
    from alembic import command
    from alembic.config import Config

    backend_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic").replace("%", "%%"))
    command.upgrade(cfg, "head")
    logger.info("Database schema is up to date.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting %s", settings.APP_NAME)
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
    if not settings.INTAKE_TOKEN:
        logger.warning("INTAKE_TOKEN is not set — the intake endpoint accepts unauthenticated posts.")
    yield


app = FastAPI(
    title=settings.APP_NAME,
    description="Lead capture, qualification and pipeline tracking. The AI scores; a human qualifies.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["system"])
def health():
    return {"status": "ok", "app": settings.APP_NAME}


# /api/auth/* — where WorkflowHub looks for platform-config and its helper posts.
app.include_router(auth_router, prefix="/api")
app.include_router(api_router, prefix=settings.API_V1_PREFIX)

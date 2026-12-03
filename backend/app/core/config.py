"""Settings, read from the environment and an optional `.env`."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_ROOT.parent


class Settings(BaseSettings):
    # Absolute paths, so the same file is found whatever directory uvicorn,
    # alembic or pytest happens to be started from.
    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), str(BACKEND_ROOT / ".env")),
        extra="ignore",
    )

    APP_NAME: str = "CRM Lead Management"
    API_V1_PREFIX: str = "/api/v1"

    DATABASE_URL: str = ""
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    #: The single operator every request acts as. There is no login.
    BOOTSTRAP_EMAIL: str = ""
    BOOTSTRAP_NAME: str = ""
    ORG_NAME: str = "My Organisation"

    #: Shared secret for the intake endpoint. Blank disables the check.
    INTAKE_TOKEN: str = ""
    #: Intent score at or above which an intake item becomes a lead even when
    #: triage did not label it one.
    PROMOTE_THRESHOLD: float = 55.0

    @property
    def database_url(self) -> str:
        if self.DATABASE_URL.strip():
            return self.DATABASE_URL.strip()
        return f"sqlite:///{(BACKEND_ROOT / 'crm.db').as_posix()}"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


settings = Settings()

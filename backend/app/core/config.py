"""Settings, read from the environment and an optional `.env`."""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from urllib.parse import quote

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
    APP_VERSION: str = "2.0.0"
    API_V1_PREFIX: str = "/api/v1"

    DATABASE_URL: str = ""
    #: Set inside Docker (the compose `db` service). When present it wins over
    #: DATABASE_URL, which describes the database as seen from OUTSIDE Docker.
    DB_HOST: str = ""
    POSTGRES_DB: str = "crm"
    POSTGRES_USER: str = "crm"
    POSTGRES_PASSWORD: str = ""
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    #: "platform": every request must carry a WorkflowHub identity (production).
    #: "dev": no sign-in; every request acts as BOOTSTRAP_EMAIL (local only).
    AUTH_MODE: Literal["platform", "dev"] = "platform"
    #: WorkflowHub's auth service. Injected by the platform at container start;
    #: the default only matters for runs outside WorkflowHub.
    WFH_AUTH_SERVICE_URL: str = "http://192.168.0.84:5001/api"
    #: Verify the signed X-Wfh-User header on calls from other apps / AI agents.
    WFH_APP_API_SECRET: str = ""
    WFH_APP_API_AUDIENCE: str = ""
    #: Comma-separated emails of CRM admins. Everyone else is a "user".
    CRM_ADMIN_EMAILS: str = ""

    #: Leads from the ai-marketing-os app (see services/marketing_os_sync.py).
    #: On WorkflowHub, MARKETING_OS_API_URL and WFH_APP_KEY are injected because
    #: node.yaml declares `uses: marketing-os`; never set them in the upload.
    MARKETING_OS_API_URL: str = ""
    WFH_APP_KEY: str = ""
    #: Local development only: an ai-marketing-os API key (sent as X-API-Key).
    MARKETING_OS_API_KEY: str = ""
    #: Sync automatically when an admin opens the app, at most this often; 0 = only by hand.
    MARKETING_OS_SYNC_MINUTES: int = 15
    MARKETING_OS_TIMEOUT_SECONDS: float = 30

    #: Dev mode only: the operator every request acts as, and their role.
    BOOTSTRAP_EMAIL: str = ""
    BOOTSTRAP_NAME: str = ""
    DEV_ROLE: Literal["admin", "user"] = "admin"
    ORG_NAME: str = "My Organisation"

    #: Legacy single intake secret. Still accepted alongside the per-source
    #: keys admins create in Settings; blank means "keys only".
    INTAKE_TOKEN: str = ""
    #: Default intent score at or above which an intake item becomes a lead even
    #: when triage did not label it one. Admins can override it in Settings.
    PROMOTE_THRESHOLD: float = 55.0
    #: Intake calls allowed per key per minute (each call carries up to 500 items).
    INTAKE_RATE_PER_MINUTE: int = 120
    #: Failed password sign-ins allowed per email address in 15 minutes.
    LOGIN_FAILURES_PER_15_MIN: int = 10

    #: "text" (one key=value line per event — readable in WorkflowHub's Logs
    #: tab) or "json" (one JSON object per line, for a log pipeline).
    LOG_FORMAT: Literal["text", "json"] = "text"
    LOG_LEVEL: str = "INFO"
    #: Apply pending migrations at startup (under a lock). Set false to run
    #: `python -m app.cli migrate` as a separate step instead.
    RUN_MIGRATIONS: bool = True
    #: Audit events older than this are deleted (daily).
    AUDIT_RETENTION_DAYS: int = 365

    #: Shared with the `backup` service through the crm-backups volume.
    BACKUP_DIR: str = "/backups"
    BACKUP_INTERVAL_HOURS: float = 24
    BACKUP_KEEP: int = 14
    BACKUP_UPLOAD_MAX_MB: int = 200

    #: The AI assistant: a self-hosted Ollama server on the local network. No
    #: lead data goes to an outside service. AI_ENABLED=false switches every AI
    #: feature off for the whole deployment; admins can also switch it off in
    #: the app.
    AI_ENABLED: bool = True
    LLM_BASE_URL: str = "http://192.168.0.84:11434"
    LLM_MODEL: str = "gpt-oss:20b"
    #: One call, including loading the model into memory when it is cold.
    LLM_TIMEOUT_SECONDS: float = 180
    #: gpt-oss reasoning effort: low is enough for these tasks and fastest.
    LLM_REASONING: Literal["low", "medium", "high"] = "low"
    LLM_CONTEXT_TOKENS: int = 8192
    #: Default cap on AI jobs per organisation per day (admins can lower it).
    #: It bounds GPU time: an import of thousands of leads can't monopolise it.
    AI_DAILY_JOB_LIMIT: int = 1000
    #: Run the AI job worker inside the API process.
    AI_WORKER: bool = True

    # ---- Lead Finder (phase 5): companies from OpenStreetMap and their own websites.
    #: Off: the Lead Finder page says so and nothing goes out to the internet.
    DISCOVERY_ENABLED: bool = True
    NOMINATIM_URL: str = "https://nominatim.openstreetmap.org"
    #: One or more Overpass servers, comma-separated, tried in turn when one is busy.
    OVERPASS_URL: str = ("https://overpass-api.de/api/interpreter,"
                         "https://maps.mail.ru/osm/tools/overpass/api/interpreter,"
                         "https://overpass.kumi.systems/api/interpreter")
    #: OpenStreetMap's services ask every client to identify itself. Set
    #: DISCOVERY_CONTACT to an address or URL where the operator can be reached.
    DISCOVERY_USER_AGENT: str = "crm-lead-management-leadfinder/2.0"
    DISCOVERY_CONTACT: str = ""
    #: Read each company's website for business contacts and what it does.
    DISCOVERY_FETCH_WEBSITES: bool = True
    #: Seconds between requests to the same service or website.
    DISCOVERY_DELAY_SECONDS: float = 1.0
    DISCOVERY_TIMEOUT_SECONDS: float = 15
    #: The most businesses one search may bring back.
    DISCOVERY_MAX_RESULTS: int = 300
    #: Web search (self-hosted SearXNG) for companies OpenStreetMap lists without a
    #: website. Docker sets SEARXNG_URL to the stack's `searxng` service; blank = off.
    SEARXNG_URL: str = ""
    DISCOVERY_WEB_SEARCH: bool = True
    #: The most web searches one run makes (each asks real search engines).
    DISCOVERY_WEB_SEARCH_MAX: int = 60

    @property
    def discovery_user_agent(self) -> str:
        contact = self.DISCOVERY_CONTACT.strip()
        return f"{self.DISCOVERY_USER_AGENT} (+{contact})" if contact else self.DISCOVERY_USER_AGENT

    @property
    def database_url(self) -> str:
        if self.DB_HOST.strip():
            return (
                f"postgresql+psycopg://{quote(self.POSTGRES_USER, safe='')}:"
                f"{quote(self.POSTGRES_PASSWORD, safe='')}@{self.DB_HOST.strip()}:5432/"
                f"{quote(self.POSTGRES_DB, safe='')}"
            )
        if self.DATABASE_URL.strip():
            return self.DATABASE_URL.strip()
        return f"sqlite:///{(BACKEND_ROOT / 'crm.db').as_posix()}"

    @property
    def admin_emails(self) -> set[str]:
        return {e.strip().lower() for e in self.CRM_ADMIN_EMAILS.split(",") if e.strip()}

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


settings = Settings()

"""Live sync of leads from the ai-marketing-os app on WorkflowHub.

The CRM's node.yaml declares `uses: marketing-os` (endpoint `list_leads`).
WorkflowHub then starts the CRM with `MARKETING_OS_API_URL` (an internal
address) and `WFH_APP_KEY`, and the CRM calls

    GET {MARKETING_OS_API_URL}/api/v1/leads
    X-Auth-Token: <the signed-in admin's platform token>
    X-Wfh-App-Key: <WFH_APP_KEY>

so marketing-os answers with that person's leads. There is no background
timer: a call needs a signed-in person's token, so a sync runs when an admin
asks (Sync now), or when an admin opens the app and the last sync is older
than MARKETING_OS_SYNC_MINUTES.

For local development, set MARKETING_OS_API_URL to the app's public address and
MARKETING_OS_API_KEY to an API key (sent as X-API-Key).

ai-marketing-os returns at most 500 leads per call, best score first. When a
call comes back full, the sync asks again stage by stage, so nothing is cut
off unless one stage alone holds more than 500.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import utcnow
from app.models.ops import AuditEvent
from app.services import marketing_os_import

logger = logging.getLogger(__name__)

#: ai-marketing-os's own cap on one list call.
PAGE_CAP = 500
STATUSES = ("new", "qualified", "contacted", "converted", "disqualified", "lost")
AUDIT_ACTION = "marketing_os.sync"

_running = threading.Lock()


class SyncError(Exception):
    """The sync could not run. The message is safe to show."""


def configured() -> bool:
    return bool(settings.MARKETING_OS_API_URL.strip())


def _headers(token: str | None) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if settings.WFH_APP_KEY:
        headers["X-Wfh-App-Key"] = settings.WFH_APP_KEY
    if token:
        headers["X-Auth-Token"] = token
    if settings.MARKETING_OS_API_KEY:
        headers["X-API-Key"] = settings.MARKETING_OS_API_KEY
    return headers


def _get(url: str, headers: dict, params: dict) -> httpx.Response:
    """One HTTP call (tests replace this)."""
    return httpx.get(url, headers=headers, params=params, timeout=settings.MARKETING_OS_TIMEOUT_SECONDS)


def _call(token: str | None, params: dict) -> list[dict]:
    url = settings.MARKETING_OS_API_URL.rstrip("/") + "/api/v1/leads"
    try:
        res = _get(url, _headers(token), params)
    except httpx.TimeoutException as exc:
        raise SyncError("ai-marketing-os did not answer in time. Try again in a minute.") from exc
    except httpx.HTTPError as exc:
        raise SyncError("ai-marketing-os could not be reached.") from exc
    if res.status_code in (401, 403):
        raise SyncError(
            f"ai-marketing-os refused the request ({res.status_code}). Check that you can open ai-marketing-os "
            "with your WorkflowHub account, and that this app's node.yaml lists it under `uses:`.")
    if res.status_code == 404:
        raise SyncError("ai-marketing-os has no leads endpoint at that address (404).")
    if res.status_code >= 400:
        raise SyncError(f"ai-marketing-os answered with an error ({res.status_code}).")
    try:
        data = res.json()
    except ValueError as exc:
        raise SyncError("ai-marketing-os sent something that is not JSON.") from exc
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise SyncError("ai-marketing-os sent an unexpected answer (no list of leads).")
    return [item for item in items if isinstance(item, dict)]


def fetch_leads(token: str | None) -> tuple[list[dict], bool]:
    """All the caller's leads in ai-marketing-os, and whether any were cut off."""
    first = _call(token, {})
    if len(first) < PAGE_CAP:
        return first, False
    by_id: dict = {item.get("id"): item for item in first}
    capped = False
    for status in STATUSES:
        batch = _call(token, {"status": status})
        capped |= len(batch) >= PAGE_CAP
        by_id.update({item.get("id"): item for item in batch})
    return list(by_id.values()), capped


def last_sync(db: Session, organization_id: int) -> AuditEvent | None:
    return (db.query(AuditEvent)
            .filter(AuditEvent.organization_id == organization_id, AuditEvent.action == AUDIT_ACTION)
            .order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc())
            .first())


def due(db: Session, organization_id: int, now: datetime | None = None) -> bool:
    """Is an automatic sync due? Failed syncs count too, so an outage is not retried on every page load."""
    minutes = settings.MARKETING_OS_SYNC_MINUTES
    if minutes <= 0:
        return False
    last = last_sync(db, organization_id)
    return last is None or last.occurred_at <= (now or utcnow()) - timedelta(minutes=minutes)


def run(db: Session, organization_id: int, token: str | None, *, actor_label: str) -> dict:
    """Fetch and import. Raises SyncError; returns the import counts plus `capped`.

    One sync at a time per process: a second caller gets {"skipped": "running"}.
    """
    if not configured():
        raise SyncError("Not connected: MARKETING_OS_API_URL is not set. On WorkflowHub it is provided once "
                        "this app's node.yaml lists marketing-os under `uses:`.")
    if not _running.acquire(blocking=False):
        return {"skipped": "running"}
    try:
        records, capped = fetch_leads(token)
        result = marketing_os_import.import_records(
            db, organization_id, records, actor_label=actor_label,
            origin="Imported from ai-marketing-os.")
        result["capped"] = capped
        return result
    finally:
        _running.release()

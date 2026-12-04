"""Logging: one line per event on stdout, which is what WorkflowHub's Logs tab shows.

Two formats (LOG_FORMAT):
  text  2026-12-04T10:15:02Z INFO crm.http request method=GET path=/api/v1/leads status=200 ms=14 rid=… user=3
  json  {"ts": "...", "level": "INFO", "logger": "crm.http", "msg": "request", "method": "GET", ...}

Structured fields are passed as `extra={"fields": {...}}`. The request id and
user id are added to every line from the request context.

Errors (level ERROR and above) are also kept in a small in-memory ring so an
admin can see recent failures on the System page without reading logs.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import traceback
from collections import deque
from datetime import datetime, timezone

from app.core import context

#: The most recent errors, newest last.
RECENT_ERRORS: deque[dict] = deque(maxlen=50)
_errors_lock = threading.Lock()


def _fields(record: logging.LogRecord) -> dict:
    fields = dict(getattr(record, "fields", None) or {})
    rid = context.request_id.get()
    if rid and "rid" not in fields:
        fields["rid"] = rid
    uid = context.user_id.get()
    if uid is not None and "user" not in fields:
        fields["user"] = uid
    return fields


def _ts(record: logging.LogRecord) -> str:
    return datetime.fromtimestamp(record.created, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _value(v) -> str:
    text = str(v)
    return json.dumps(text) if (not text or any(c in text for c in ' "=')) else text


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = f"{_ts(record)} {record.levelname} {record.name} {record.getMessage()}"
        fields = _fields(record)
        if fields:
            line += " " + " ".join(f"{k}={_value(v)}" for k, v in fields.items())
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"ts": _ts(record), "level": record.levelname, "logger": record.name,
               "msg": record.getMessage(), **_fields(record)}
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


class RecentErrors(logging.Handler):
    """Keeps ERROR+ records for the admin System page. Never stores tracebacks'
    local variables — only the message and the exception type and text."""

    def __init__(self):
        super().__init__(level=logging.ERROR)

    def emit(self, record: logging.LogRecord) -> None:
        if record.name == "crm.http":
            return  # the request line of a 500 repeats the error logged just before it
        try:
            entry = {
                "at": _ts(record),
                "logger": record.name,
                "message": record.getMessage()[:500],
                "request_id": context.request_id.get() or (getattr(record, "fields", {}) or {}).get("rid", ""),
            }
            if record.exc_info and record.exc_info[1] is not None:
                exc = record.exc_info[1]
                entry["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
                entry["where"] = "".join(traceback.format_tb(record.exc_info[2])[-1:]).strip()[:500]
            with _errors_lock:
                RECENT_ERRORS.append(entry)
        except Exception:  # a logging handler must never raise
            pass


def recent_errors() -> list[dict]:
    with _errors_lock:
        return list(reversed(RECENT_ERRORS))


def configure(fmt: str = "text", level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if fmt == "json" else TextFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler, RecentErrors()]
    root.setLevel(level.upper())
    # Uvicorn's own access log duplicates the request line we write, without
    # the request id or user; its error log goes through our handler instead.
    logging.getLogger("uvicorn.access").disabled = True
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
    logging.getLogger("httpx").setLevel(logging.WARNING)

"""Per-request context, readable from anywhere without threading it through calls.

Set by the request middleware in `app.main` (request id, client address) and by
`current_user` (who is asking). Logs and audit events read it.
"""

from __future__ import annotations

from contextvars import ContextVar

request_id: ContextVar[str] = ContextVar("request_id", default="")
client_ip: ContextVar[str] = ContextVar("client_ip", default="")
user_id: ContextVar[int | None] = ContextVar("user_id", default=None)

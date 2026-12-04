"""A stand-in for the ai-marketing-os app, for the browser tests only.

Serves GET /api/v1/leads (the `list_leads` endpoint the CRM uses) with two
fixed leads, and refuses any call that does not carry a platform token, the
way the real app behind WorkflowHub does.

    python fake_marketing_os.py <port>
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LEADS = [
    {"id": 9001, "name": "Mira from marketing", "handle": "mira.mos", "platform": "instagram", "source": "message",
     "message": "What are the fees for the weekend batch?", "interest": "Weekend batch", "status": "qualified",
     "score": 86, "score_reason": "Asked about fees and dates.", "qualified_by": "Marketing team",
     "qualified_at": "2026-11-28T10:00:00", "next_action": "Send the fee sheet", "value_estimate": 30000,
     "created_at": "2026-11-27T09:30:00", "profile_url": "https://instagram.com/mira.mos", "email": "", "phone": ""},
    {"id": 9002, "name": "Kabir from marketing", "handle": "kabir.mos", "platform": "facebook", "source": "comment",
     "message": "Interested, please DM", "status": "new", "score": 55, "created_at": "2026-11-29T15:00:00",
     "comment_url": "https://facebook.com/post/1?comment=2", "email": "", "phone": ""},
]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            return self._send(200, {"ok": True})
        if not self.path.startswith("/api/v1/leads"):
            return self._send(404, {"detail": "Not found"})
        # In dev mode the CRM has no platform token; it still sends the app key.
        if not (self.headers.get("X-Auth-Token") or self.headers.get("X-Wfh-App-Key")):
            return self._send(401, {"detail": "Not signed in"})
        return self._send(200, LEADS)

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()

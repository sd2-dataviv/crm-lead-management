"""Stand-ins for the outside services the CRM calls, for the browser tests only.

- ai-marketing-os: GET /api/v1/leads (the `list_leads` endpoint the CRM uses)
  with two fixed leads; it refuses a call without a platform token or app key,
  the way the real app behind WorkflowHub does.
- OpenStreetMap: GET /nominatim/search (place search) and POST /overpass
  (business search), with three fixed coaching centres in Hyderabad.
- SearXNG: GET /searxng/search?format=json, which knows one of them has a
  website (behind a directory listing, as real results are).

    python fake_services.py <port>
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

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


PLACES = {"hyderabad": [{"boundingbox": ["17.2", "17.6", "78.2", "78.7"],
                         "display_name": "Hyderabad, Telangana, India"}]}
BUSINESSES = [
    {"type": "node", "id": 7001, "tags": {"name": "Nova JEE Academy", "amenity": "training",
                                          "addr:city": "Hyderabad", "phone": "+91 40 2345 6789"}},
    {"type": "node", "id": 7002, "tags": {"name": "Lotus Learning Centre", "amenity": "training",
                                          "email": "info@lotus-learning.example"}},
    {"type": "way", "id": 7003, "tags": {"name": "Sunrise Tutorials", "office": "educational_institution"}},
]


WEB_RESULTS = {
    "Sunrise Tutorials": [
        {"url": "https://www.justdial.com/Hyderabad/Sunrise-Tutorials", "title": "Sunrise Tutorials - Justdial"},
        {"url": "https://sunrisetutorials.example/courses", "title": "Courses | Sunrise Tutorials"},
    ],
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            return self._send(200, {"ok": True})
        if self.path.startswith("/nominatim/search"):
            query = parse_qs(urlsplit(self.path).query).get("q", [""])[0].lower()
            return self._send(200, PLACES.get(query, []))
        if self.path.startswith("/searxng/search"):
            query = parse_qs(urlsplit(self.path).query).get("q", [""])[0]
            name = query.split('"')[1] if query.count('"') >= 2 else query
            return self._send(200, {"query": query, "results": WEB_RESULTS.get(name, [])})
        if not self.path.startswith("/api/v1/leads"):
            return self._send(404, {"detail": "Not found"})
        # In dev mode the CRM has no platform token; it still sends the app key.
        if not (self.headers.get("X-Auth-Token") or self.headers.get("X-Wfh-App-Key")):
            return self._send(401, {"detail": "Not signed in"})
        return self._send(200, LEADS)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if self.path == "/overpass":
            return self._send(200, {"elements": BUSINESSES})
        return self._send(404, {"detail": "Not found"})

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

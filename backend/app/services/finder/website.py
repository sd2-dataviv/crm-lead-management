"""Reading a company's own website: what it does, and its business contacts.

Rules, in order of importance:

1. **Only the public internet.** The server sits on the office network, so a
   website address in OpenStreetMap could point at something internal
   ("http://192.168.0.84:11434"). Every address, and every redirect, is
   resolved first and refused unless all of its IPs are public. Only ports
   80 and 443. (A DNS answer that changes between the check and the
   connection is not covered; the timeout and size limits bound the damage.)
2. **robots.txt is honoured.** If the site asks crawlers not to read a page,
   we don't. An unreachable robots.txt (5xx, timeout) counts as "no", as
   RFC 9309 says.
3. **Little and slowly.** The home page plus at most two contact/about pages,
   a pause between them, at most 1.5 MB each, HTML only.
4. **Business contacts only.** An email address is kept when it is a role
   address (info@, sales@, contact@ ...) or named after the business
   ("abcclasses@gmail.com" for ABC Classes). Addresses that look like a
   person's are dropped: we are finding companies, not people. Phone numbers
   come only from `tel:` links the business published.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import time
import urllib.robotparser
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.config import settings

MAX_BYTES = 1_500_000
MAX_REDIRECTS = 4
MAX_EXTRA_PAGES = 2
ABOUT_LIMIT = 4000
#: The token robots.txt rules are matched against.
ROBOTS_AGENT = "crm-lead-management-leadfinder"

ROLE_LOCALS = {
    "info", "contact", "contactus", "hello", "hi", "sales", "enquiry", "enquiries", "inquiry", "inquiries",
    "office", "admin", "support", "help", "care", "customercare", "service", "services", "booking", "bookings",
    "reservations", "admissions", "admission", "marketing", "business", "biz", "team", "mail", "general",
    "accounts", "orders", "order", "partners", "partnerships", "connect", "reach", "query", "queries",
    "frontdesk", "reception", "director", "principal", "management", "corporate",
}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
LINK_HINTS = re.compile(r"contact|about|reach|enquir|get-in-touch|company|who-we-are", re.I)
IMAGE_SUFFIX = re.compile(r"\.(png|jpe?g|gif|webp|svg)$", re.I)


class Refused(Exception):
    """The address is not one we will fetch."""


class Unresolvable(Refused):
    """The name does not resolve: a dead or mistyped domain, not a forbidden one."""


@dataclass
class SiteInfo:
    #: ok | none | robots | unreachable | refused
    status: str
    url: str = ""
    about: str = ""
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    pages_read: int = 0


# ------------------------------------------------------------------ safety
def _resolve(host: str) -> list[str]:
    """IP addresses for a host name (tests replace this)."""
    return [info[4][0] for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)]


def check_url(url: str) -> str:
    """The URL, normalised, if it may be fetched. Raises Refused otherwise."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as exc:
        raise Refused("not a valid address") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Refused("only http and https addresses")
    if parts.username or parts.password:
        raise Refused("addresses with a user name are not fetched")
    if port not in (None, 80, 443):
        raise Refused("only the standard web ports")
    host = parts.hostname.rstrip(".").lower()
    try:
        literal = ipaddress.ip_address(host)
        addresses = [str(literal)]
    except ValueError:
        if host == "localhost" or host.endswith((".local", ".internal", ".lan", ".home", ".corp", ".localhost")):
            raise Refused("not a public address")
        try:
            addresses = _resolve(host)
        except (socket.gaierror, UnicodeError, OSError) as exc:
            raise Unresolvable("the name does not resolve") from exc
    if not addresses or not all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses):
        raise Refused("not a public address")
    return parts.geturl()


# ------------------------------------------------------------------ fetching
def _open(url: str) -> tuple[int, dict[str, str], bytes]:
    """One GET without following redirects (tests replace this)."""
    with httpx.Client(follow_redirects=False, timeout=settings.DISCOVERY_TIMEOUT_SECONDS,
                      headers={"User-Agent": settings.discovery_user_agent,
                               "Accept": "text/html,application/xhtml+xml;q=0.9,text/plain;q=0.5"}) as client:
        with client.stream("GET", url) as res:
            body = bytearray()
            for chunk in res.iter_bytes():
                body.extend(chunk)
                if len(body) > MAX_BYTES:
                    break
            return res.status_code, {k.lower(): v for k, v in res.headers.items()}, bytes(body[:MAX_BYTES])


def fetch(url: str) -> tuple[str, int, dict[str, str], bytes]:
    """GET with redirects, every hop checked. Returns (final url, status, headers, body)."""
    for _ in range(MAX_REDIRECTS + 1):
        url = check_url(url)
        status, headers, body = _open(url)
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            url = urljoin(url, headers["location"])
            continue
        return url, status, headers, body
    raise Refused("too many redirects")


def _text(headers: dict[str, str], body: bytes) -> str:
    match = re.search(r"charset=([\w-]+)", headers.get("content-type", ""), re.I)
    try:
        return body.decode(match.group(1) if match else "utf-8", errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


class Robots:
    """robots.txt for one site, read once."""

    def __init__(self, base: str):
        self.parser = urllib.robotparser.RobotFileParser()
        try:
            _, status, headers, body = fetch(urljoin(base, "/robots.txt"))
        except (Refused, httpx.HTTPError):
            self.parser.disallow_all = True
            return
        if status >= 500:
            self.parser.disallow_all = True
        elif status >= 400:
            self.parser.allow_all = True
        else:
            self.parser.parse(_text(headers, body).splitlines())

    def allows(self, url: str) -> bool:
        return self.parser.can_fetch(ROBOTS_AGENT, url)


# ------------------------------------------------------------------ reading
class _Page(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.description = "", ""
        self.chunks: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._skip = 0
        self._in_title = False
        self._href: str | None = None
        self._link_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "meta" and a.get("name", "").lower() in ("description", "og:description") and not self.description:
            self.description = a.get("content", "")
        elif tag == "meta" and a.get("property", "").lower() == "og:description" and not self.description:
            self.description = a.get("content", "")
        elif tag == "a" and a.get("href"):
            self._href, self._link_text = a["href"], []

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(self._link_text)))
            self._href = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
            return
        if self._href is not None:
            self._link_text.append(data.strip())
        if data.strip():
            self.chunks.append(data.strip())


def _parse(html: str) -> _Page:
    page = _Page()
    try:
        page.feed(html)
        page.close()
    except Exception:  # a broken page still gives what was read
        pass
    return page


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def business_email(address: str, business_name: str) -> bool:
    """A role address, or one named after the business; never what looks like a person's."""
    local = address.split("@")[0].lower()
    bare = re.sub(r"[^a-z]", "", local)
    if bare in ROLE_LOCALS or any(local.startswith(r + sep) for r in ROLE_LOCALS for sep in (".", "-", "_")):
        return True
    words = [w for w in re.split(r"[^a-z0-9]+", business_name.lower()) if len(w) >= 4]
    key = _name_key(business_name)
    return bool((len(key) >= 5 and key[:8] in re.sub(r"[^a-z0-9]", "", local))
                or any(w in local for w in words))


def _phone(href: str) -> str:
    number = re.sub(r"[^\d+]", "", href.split(":", 1)[1].split("?")[0])
    return number if 7 <= len(re.sub(r"\D", "", number)) <= 15 else ""


def read_site(url: str, business_name: str) -> SiteInfo:
    """What a business's own website says, within the rules above."""
    if not url:
        return SiteInfo(status="none")
    try:
        start = check_url(url if re.match(r"^https?://", url, re.I) else "https://" + url)
    except Unresolvable:
        return SiteInfo(status="unreachable", url=url)
    except Refused:
        return SiteInfo(status="refused", url=url)
    robots = Robots(start)
    if not robots.allows(start):
        return SiteInfo(status="robots", url=start)

    texts, emails, phones = [], [], []
    queue, seen, pages = [start], set(), 0
    site_host = urlsplit(start).hostname
    final_host = site_host
    while queue and pages < 1 + MAX_EXTRA_PAGES:
        page_url = queue.pop(0)
        if page_url in seen:
            continue
        seen.add(page_url)
        if pages and settings.DISCOVERY_DELAY_SECONDS:
            time.sleep(settings.DISCOVERY_DELAY_SECONDS)
        try:
            final, status, headers, body = fetch(page_url)
        except Unresolvable:
            if pages == 0:
                return SiteInfo(status="unreachable", url=start)
            continue
        except Refused:
            if pages == 0:
                return SiteInfo(status="refused", url=start)
            continue
        except httpx.HTTPError:
            if pages == 0:
                return SiteInfo(status="unreachable", url=start)
            continue
        if pages == 0:
            final_host = urlsplit(final).hostname
            if final_host != site_host and not robots.allows(final):
                return SiteInfo(status="robots", url=final)
        if status >= 400 or "html" not in headers.get("content-type", "text/html").lower():
            if pages == 0:
                return SiteInfo(status="unreachable", url=start)
            continue
        pages += 1
        page = _parse(_text(headers, body))
        head = " — ".join(p for p in (_squash(page.title), _squash(page.description)) if p)
        texts.append(_squash((head + ". " if head else "") + " ".join(page.chunks)))
        for href, label in page.links:
            low = href.lower()
            if low.startswith("mailto:"):
                emails.append(low[7:].split("?")[0].strip())
            elif low.startswith("tel:"):
                if (p := _phone(href)):
                    phones.append(p)
            elif pages == 1 and (LINK_HINTS.search(href) or LINK_HINTS.search(label)):
                target = urljoin(final, href).split("#")[0]
                if urlsplit(target).hostname == final_host and not IMAGE_SUFFIX.search(target) \
                        and robots.allows(target) and len(queue) < MAX_EXTRA_PAGES:
                    queue.append(target)
        emails.extend(EMAIL_RE.findall(" ".join(page.chunks)))

    kept = [e for e in dict.fromkeys(e.lower().strip(".") for e in emails)
            if EMAIL_RE.fullmatch(e) and not IMAGE_SUFFIX.search(e) and business_email(e, business_name)]
    about = " ".join(texts)
    return SiteInfo(status="ok", url=start, about=about[:ABOUT_LIMIT], emails=kept[:3],
                    phones=list(dict.fromkeys(phones))[:3], pages_read=pages)

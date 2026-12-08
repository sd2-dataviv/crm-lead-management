"""Finding a company's own website with web search (self-hosted SearXNG).

OpenStreetMap often lists a business without a website. For those, the Lead
Finder searches for `"<name>" <city>` on the SearXNG service that runs next to
the API (docker compose service `searxng`; SEARXNG_URL), and keeps a result
only when it is plausibly the company's own site:

- not a directory, social network, job board or company register (most results
  for an Indian company are those: Justdial, IndiaMART, LinkedIn, ZaubaCorp…);
- its **domain** is spelt from the company's own name ("trigeo.ai" for Trigeo
  Technologies, "unwiredlabs.com" for Unwired Labs), allowing generic words
  ("tech", "india", "online"), but nothing else: "lotusflowers.com" is not
  Lotus Academy's;
- or the page's title or summary carries the full name, and the domain has
  one of its distinctive words.

Only the site's home address is kept; reading it then follows the usual
website rules (robots.txt, public addresses only, business contacts only).
A website found this way is marked as such, so people know it is a guess.
"""

from __future__ import annotations

import re
import time
from urllib.parse import urlsplit

import httpx

from app.core.config import settings

#: Never a company's own site: directories, social networks, registers, job boards, maps.
NOT_A_COMPANY_SITE = (
    "linkedin.", "facebook.", "instagram.", "twitter.", "x.com", "youtube.", "wikipedia.", "wikimedia.",
    "justdial.", "indiamart.", "tradeindia.", "sulekha.", "zaubacorp.", "tofler.", "thecompanycheck.",
    "companydetails.", "falconebiz.", "instafinancials.", "economictimes.", "indiatimes.", "glassdoor.",
    "ambitionbox.", "naukri.", "indeed.", "foundit.", "shine.com", "crunchbase.", "zoominfo.", "apollo.io",
    "rocketreach.", "dnb.com", "tracxn.", "owler.", "signalhire.", "lusha.", "opencorporates.", "kompass.",
    "cybo.", "yelp.", "google.", "bing.", "yahoo.", "duckduckgo.", "quora.", "medium.", "github.", "reddit.",
    "pinterest.", "foursquare.", "tripadvisor.", "magicpin.", "yellowpages", "asklaila.", "grotal.", "wikimapia.",
    "openstreetmap.", "mapquest.", "waze.", "clutch.co", "goodfirms.", "g2.com", "capterra.", "trustpilot.",
    "mca.gov.in", "gst.", "bizdirectory", "businesslist.", "allbiz.", "hotfrog.", "brownbook.", "cylex.",
    "infobel.", "manta.", "bloomberg.", "pitchbook.", "craft.co", "f6s.", "angel.co", "wellfound.",
    "internshala.", "unstop.", "practo.", "lybrate.", "zomato.", "swiggy.", "makemytrip.", "booking.",
    "goibibo.", "agoda.", "housing.com", "99acres.", "magicbricks.", "olx.", "quikr.",
)
#: Words that say little about which company it is.
GENERIC = {
    "pvt", "private", "ltd", "limited", "llp", "inc", "co", "company", "corp", "corporation", "the", "and", "of",
    "india", "indian", "technologies", "technology", "tech", "software", "softwares", "solutions", "solution",
    "services", "service", "systems", "system", "infotech", "infosystems", "info", "labs", "lab", "consulting",
    "consultants", "consultancy", "global", "group", "enterprises", "enterprise", "international", "digital",
    "it", "school", "academy", "institute", "classes", "centre", "center", "coaching", "tutorials", "college",
    "hospital", "clinic", "hotel", "restaurant", "management", "networks", "network", "ventures", "industries",
    "traders", "trading", "agency", "associates", "studio", "studios", "media", "web", "data", "cloud", "hub",
}
#: Only lowercase letters and digits.
_ALNUM = re.compile(r"[^a-z0-9]")


class WebSearchUnavailable(Exception):
    """SearXNG could not be asked. The message is safe to show."""


def enabled() -> bool:
    return bool(settings.DISCOVERY_WEB_SEARCH and settings.SEARXNG_URL.strip())


def _get(url: str, params: dict) -> httpx.Response:
    """One HTTP call (tests replace this)."""
    return httpx.get(url, params=params, timeout=settings.DISCOVERY_TIMEOUT_SECONDS,
                     headers={"User-Agent": settings.discovery_user_agent, "Accept": "application/json"})


def search(query: str) -> list[dict]:
    """SearXNG's results for a query: [{url, title, content}]."""
    try:
        res = _get(settings.SEARXNG_URL.rstrip("/") + "/search",
                   {"q": query, "format": "json", "language": "en-IN", "safesearch": 1})
    except httpx.HTTPError as exc:
        raise WebSearchUnavailable("The web search service (SearXNG) could not be reached.") from exc
    if res.status_code == 403:
        raise WebSearchUnavailable("The web search service refused JSON answers (403): check that its "
                                   "settings list `json` under search.formats.")
    if res.status_code >= 400:
        raise WebSearchUnavailable(f"The web search service answered with an error ({res.status_code}).")
    try:
        results = res.json().get("results", [])
    except (ValueError, AttributeError) as exc:
        raise WebSearchUnavailable("The web search service sent something that is not JSON.") from exc
    return [r for r in results if isinstance(r, dict) and isinstance(r.get("url"), str)]


def distinctive_words(name: str) -> list[str]:
    words = [_ALNUM.sub("", w) for w in re.split(r"[\s&/,.()\-]+", name.lower())]
    return [w for w in words if len(w) >= 3 and w not in GENERIC]


def _domain_label(host: str) -> str:
    """'www.trigeo-tech.co.in' -> 'trigeotech'."""
    parts = host.lower().removeprefix("www.").split(".")
    if len(parts) >= 3 and parts[-2] in {"co", "com", "net", "org", "ac", "gov", "edu", "res"} and len(parts[-1]) == 2:
        parts = parts[:-2]
    elif len(parts) >= 2:
        parts = parts[:-1]
    return _ALNUM.sub("", "".join(parts))


def is_directory(host: str) -> bool:
    host = host.lower()
    return any(marker in host for marker in NOT_A_COMPANY_SITE)


#: Besides the company's own words, a domain may hold these ("trigeo-tech.co.in", "sine90.online").
DOMAIN_EXTRAS = GENERIC | {
    "in", "hyd", "hyderabad", "bangalore", "bengaluru", "chennai", "mumbai", "delhi", "pune", "online", "soft",
    "edu", "hq", "my", "get", "go", "official", "inc", "biz", "app", "apps", "ai", "io", "corp", "pvtltd",
}


def _made_of(label: str, name_words: set[str], extras: set[str]) -> int | None:
    """Can the domain label be spelt from the company's words and the extras? Returns how many letters
    came from the company's distinctive words (the evidence), or None when it cannot."""
    best: list[int | None] = [None] * (len(label) + 1)
    best[0] = 0
    for i in range(len(label)):
        if best[i] is None:
            continue
        for word in name_words | extras:
            if word and label.startswith(word, i):
                gained = best[i] + (len(word) if word in name_words else 0)
                j = i + len(word)
                if best[j] is None or gained > best[j]:
                    best[j] = gained
    return best[-1]


def matches(name: str, url: str, title: str, content: str = "") -> bool:
    """Is this result plausibly the company's own website?

    Either the domain is spelt from the company's own name (plus generic words like
    "tech", "india", "online"), with at least four letters of its distinctive words;
    or the page's title or summary carries the full company name.
    """
    host = urlsplit(url).hostname or ""
    if not host or is_directory(host):
        return False
    words = distinctive_words(name)
    label = _domain_label(host)
    if words and label:
        all_words = {_ALNUM.sub("", w) for w in re.split(r"[\s&/,.()\-]+", name.lower())} - {""}
        evidence = _made_of(label, set(words), DOMAIN_EXTRAS | all_words - set(words))
        if evidence is not None and evidence >= 4:
            return True
    full = _ALNUM.sub("", name.lower())
    text = _ALNUM.sub("", f"{title} {content}".lower())
    return bool(words) and len(full) >= 6 and full in text and any(w in label for w in words)


def find_website(name: str, city: str) -> dict | None:
    """{url, title, query} for the company's own site, or None."""
    query = f'"{name}" {city}'.strip()
    for result in search(query)[:15]:
        url = result["url"].strip()
        if not re.match(r"^https?://", url, re.I):
            continue
        if matches(name, url, str(result.get("title") or ""), str(result.get("content") or "")):
            parts = urlsplit(url)
            return {"url": f"{parts.scheme}://{parts.hostname}", "title": str(result.get("title") or "")[:200],
                    "query": query}
    return None


def pause() -> None:
    """Between lookups: SearXNG asks real search engines, which block clients that hurry."""
    if settings.DISCOVERY_DELAY_SECONDS:
        time.sleep(settings.DISCOVERY_DELAY_SECONDS * 2)

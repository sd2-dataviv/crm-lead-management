"""Businesses from OpenStreetMap.

Two public services, both run by volunteers with usage policies we follow:
an identifying User-Agent, at most one request a second, and no bulk
downloads. One search run makes one Nominatim call (to find the area) and one
Overpass call (to find the businesses in it).

- Nominatim turns "Andheri, Mumbai" into a bounding box.
- Overpass returns named businesses with the chosen tags inside that box.

OpenStreetMap data is © OpenStreetMap contributors, under the ODbL; the
Lead Finder page says so, and every prospect links back to its source.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass

import httpx

from app.core.config import settings

ATTRIBUTION = "Business data © OpenStreetMap contributors (ODbL)"


@dataclass(frozen=True)
class Category:
    label: str
    #: (key, value) pairs; value None means "any value".
    tags: tuple[tuple[str, str | None], ...]


CATEGORIES: dict[str, Category] = {
    "schools": Category("Schools & colleges", (
        ("amenity", "school"), ("amenity", "college"), ("amenity", "university"), ("amenity", "kindergarten"))),
    "training": Category("Coaching & training centres", (
        ("amenity", "training"), ("office", "educational_institution"), ("amenity", "language_school"),
        ("amenity", "music_school"), ("amenity", "driving_school"))),
    "it": Category("IT & software companies", (("office", "it"), ("office", "telecommunication"))),
    "offices": Category("Company offices (any)", (("office", "company"), ("office", "consulting"))),
    "healthcare": Category("Hospitals & clinics", (
        ("amenity", "hospital"), ("amenity", "clinic"), ("amenity", "doctors"), ("amenity", "dentist"),
        ("healthcare", None))),
    "pharmacy": Category("Pharmacies", (("amenity", "pharmacy"), ("shop", "chemist"))),
    "hotels": Category("Hotels & guest houses", (
        ("tourism", "hotel"), ("tourism", "guest_house"), ("tourism", "motel"), ("tourism", "hostel"))),
    "food": Category("Restaurants & cafés", (
        ("amenity", "restaurant"), ("amenity", "cafe"), ("amenity", "fast_food"))),
    "retail": Category("Shops & retail", (("shop", None),)),
    "fitness": Category("Gyms & fitness", (
        ("leisure", "fitness_centre"), ("leisure", "sports_centre"), ("sport", "yoga"))),
    "real_estate": Category("Real estate & builders", (("office", "estate_agent"), ("office", "construction_company"))),
    "finance": Category("Finance, insurance & accountants", (
        ("office", "financial"), ("office", "insurance"), ("office", "accountant"), ("office", "tax_advisor"),
        ("office", "financial_advisor"))),
    "legal": Category("Lawyers", (("office", "lawyer"), ("office", "notary"))),
    "industry": Category("Factories & manufacturers", (
        ("man_made", "works"), ("industrial", None), ("craft", None))),
    "travel": Category("Travel agents", (("shop", "travel_agency"), ("office", "travel_agent"))),
    "auto": Category("Car dealers & garages", (("shop", "car"), ("shop", "car_repair"), ("shop", "motorcycle"))),
    "ngo": Category("NGOs & associations", (("office", "ngo"), ("office", "association"), ("office", "charity"))),
    "coworking": Category("Coworking spaces", (("amenity", "coworking_space"), ("office", "coworking"))),
}
CUSTOM = "custom"
#: A custom tag: key=value or key=* (letters, digits, _ : -).
TAG_RE = re.compile(r"^([a-z][a-z0-9_:]{0,40})=([a-z0-9_:\-*]{1,60})$")
_WORD = re.compile(r"[^\w\s&.-]", re.UNICODE)


class OSMError(Exception):
    """The message is safe to show."""


def parse_tags(raw: list[str]) -> tuple[tuple[str, str | None], ...]:
    out = []
    for item in raw:
        m = TAG_RE.match(item.strip().lower())
        if not m:
            raise ValueError(f"'{item}' is not an OpenStreetMap tag like office=it or craft=*.")
        out.append((m.group(1), None if m.group(2) == "*" else m.group(2)))
    if not out:
        raise ValueError("Give at least one tag, like office=it.")
    return tuple(out[:10])


def category_tags(category: str, custom: list[str]) -> tuple[str, tuple[tuple[str, str | None], ...]]:
    """(label, tags) for a search."""
    if category == CUSTOM:
        tags = parse_tags(custom)
        return ", ".join(f"{k}={v or '*'}" for k, v in tags), tags
    if category not in CATEGORIES:
        raise ValueError(f"Unknown kind of business '{category}'.")
    return CATEGORIES[category].label, CATEGORIES[category].tags


# ------------------------------------------------------------------ HTTP
_lock = threading.Lock()
_last_call = {"at": 0.0}


def _polite() -> None:
    """At most one call a second to OpenStreetMap's services, from this process."""
    with _lock:
        wait = _last_call["at"] + settings.DISCOVERY_DELAY_SECONDS - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call["at"] = time.monotonic()


def _request(method: str, url: str, **kwargs) -> httpx.Response:
    """One HTTP call (tests replace this)."""
    return httpx.request(method, url, headers={"User-Agent": settings.discovery_user_agent},
                         timeout=kwargs.pop("timeout", settings.DISCOVERY_TIMEOUT_SECONDS), **kwargs)


#: The public servers are often busy (502/503/504) for a moment: wait and ask again.
BUSY = (502, 503, 504)
RETRY_WAITS = (5, 15)


def _call(method: str, url: str, what: str, **kwargs) -> httpx.Response:
    for attempt in range(len(RETRY_WAITS) + 1):
        _polite()
        last = attempt == len(RETRY_WAITS)
        try:
            res = _request(method, url, **dict(kwargs))
        except httpx.TimeoutException as exc:
            if last:
                raise OSMError(f"{what} did not answer in time. Try again later, or a smaller area.") from exc
        except httpx.HTTPError as exc:
            raise OSMError(f"{what} could not be reached. Is the internet reachable from the server?") from exc
        else:
            if res.status_code not in BUSY:
                break
            if last:
                raise OSMError(f"{what} is busy ({res.status_code}). Try again in a few minutes.")
        if settings.DISCOVERY_DELAY_SECONDS:
            time.sleep(RETRY_WAITS[attempt])
    if res.status_code == 429:
        raise OSMError(f"{what} asks us to slow down (429). Try again in a few minutes.")
    if res.status_code >= 400:
        raise OSMError(f"{what} answered with an error ({res.status_code}).")
    return res


# ------------------------------------------------------------------ search
@dataclass
class Area:
    name: str
    #: south, west, north, east
    bbox: tuple[float, float, float, float]


#: Area lookups change rarely; Nominatim asks clients to cache them.
_areas: dict[str, Area] = {}
#: Larger than this (degrees, about 110 km a side) is too much for one search.
MAX_BBOX_DEGREES = 1.0


def geocode(place: str) -> Area:
    key = " ".join(place.lower().split())
    if key in _areas:
        return _areas[key]
    res = _call("GET", settings.NOMINATIM_URL.rstrip("/") + "/search", "OpenStreetMap's place search",
                params={"q": place, "format": "jsonv2", "limit": 1})
    try:
        hits = res.json()
        hit = hits[0]
        south, north, west, east = (float(x) for x in hit["boundingbox"])
    except (ValueError, LookupError, TypeError) as exc:
        raise OSMError(f"OpenStreetMap does not know a place called '{place}'. Try a city or district name.") from exc
    if north - south > MAX_BBOX_DEGREES or east - west > MAX_BBOX_DEGREES:
        raise OSMError(f"'{place}' is too large to search at once ({hit.get('display_name', place)}). "
                       "Pick a city or a district.")
    area = Area(name=str(hit.get("display_name") or place)[:200], bbox=(south, west, north, east))
    _areas[key] = area
    return area


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def build_query(tags, bbox, keywords: str, limit: int) -> str:
    box = ",".join(f"{c:.6f}" for c in bbox)
    words = [w for w in (_WORD.sub(" ", keywords or "").split()) if len(w) >= 2][:8]
    name_filter = f'["name"~"{_escape("|".join(re.escape(w) for w in words))}",i]' if words else '["name"]'
    lines = []
    for key, value in tags:
        tag = f'["{_escape(key)}"="{_escape(value)}"]' if value else f'["{_escape(key)}"]'
        lines.append(f"  nwr{tag}{name_filter}({box});")
    timeout = int(max(25, settings.DISCOVERY_TIMEOUT_SECONDS * 4))
    return f"[out:json][timeout:{timeout}];\n(\n" + "\n".join(lines) + f"\n);\nout tags center {int(limit)};"


def _first(tags: dict, *keys: str) -> str:
    for key in keys:
        if tags.get(key):
            return str(tags[key]).split(";")[0].strip()
    return ""


def _label(tags: dict, wanted) -> str:
    for key, value in wanted:
        if key in tags and (value is None or tags[key] == value):
            text = (tags[key] if value is None else value).replace("_", " ")
            return text.upper() if len(text) <= 3 else text.capitalize()  # "it" → "IT", "ngo" → "NGO"
    return ""


def to_business(element: dict, wanted, area_name: str) -> dict | None:
    tags = element.get("tags") or {}
    name = (tags.get("name:en") or tags.get("name") or "").strip()
    if not name or element.get("type") not in ("node", "way", "relation"):
        return None
    street = " ".join(p for p in (tags.get("addr:housenumber", ""), tags.get("addr:street", "")) if p)
    parts = [tags.get("addr:housename", ""), street, tags.get("addr:suburb", ""),
             tags.get("addr:city", ""), tags.get("addr:postcode", "")]
    website = _first(tags, "website", "contact:website", "url")
    if website and not re.match(r"^https?://", website, re.I):
        website = "https://" + website.lstrip("/")
    kind, osm_id = element["type"], element.get("id")
    return {
        "source_ref": f"osm:{kind}:{osm_id}",
        "source_url": f"https://www.openstreetmap.org/{kind}/{osm_id}",
        "name": name[:200],
        "category": _label(tags, wanted)[:100],
        "address": ", ".join(p.strip() for p in parts if p and p.strip())[:300],
        "city": (tags.get("addr:city") or area_name.split(",")[0]).strip()[:200],
        "website": website[:500],
        "email": _first(tags, "email", "contact:email")[:320].lower(),
        "phone": _first(tags, "phone", "contact:phone", "contact:mobile")[:60],
        "source_data": {k: v for k, v in tags.items()
                        if k.split(":")[0] in {"name", "addr", "website", "contact", "phone", "email", "url",
                                               "amenity", "office", "shop", "tourism", "healthcare", "craft",
                                               "industrial", "leisure", "sport", "man_made", "operator",
                                               "opening_hours", "description"}},
    }


#: The Overpass server that answered last; tried first next time.
_preferred = {"url": ""}


def overpass_urls() -> list[str]:
    urls = [u.strip() for u in settings.OVERPASS_URL.split(",") if u.strip()]
    if _preferred["url"] in urls:
        urls.remove(_preferred["url"])
        urls.insert(0, _preferred["url"])
    return urls


def _overpass(query: str) -> list[dict]:
    """Ask the Overpass servers in turn. A busy, rate-limited, unreachable or
    garbled answer (public servers send an HTML error page with status 200 when
    overloaded) moves on to the next server; the whole round is tried again
    after 5 s and 15 s before giving up."""
    problems: list[str] = []
    for wait in (0, *RETRY_WAITS):
        if wait and settings.DISCOVERY_DELAY_SECONDS:
            time.sleep(wait)
        for url in overpass_urls():
            _polite()
            try:
                res = _request("POST", url, data={"data": query}, timeout=settings.DISCOVERY_TIMEOUT_SECONDS * 5)
            except httpx.TimeoutException:
                problems.append("timed out")
                continue
            except httpx.HTTPError:
                problems.append("unreachable")
                continue
            if res.status_code in (*BUSY, 429):
                problems.append(str(res.status_code))
                continue
            if res.status_code >= 400:
                raise OSMError(f"OpenStreetMap's business search refused the query ({res.status_code}).")
            try:
                data = res.json()
                elements = data["elements"]
                if not isinstance(elements, list):
                    raise TypeError
            except (ValueError, LookupError, TypeError):
                problems.append("an error page")
                continue
            if not elements and "error" in str(data.get("remark", "")).lower():
                problems.append("a server error")
                continue
            _preferred["url"] = url
            return elements
    raise OSMError("OpenStreetMap's business search servers are busy (" + ", ".join(dict.fromkeys(problems))
                   + "). Try again in a few minutes.")


def find(category_label_tags, area: Area, keywords: str, limit: int) -> list[dict]:
    """Named businesses with these tags in the area, at most `limit`."""
    _, tags = category_label_tags
    elements = _overpass(build_query(tags, area.bbox, keywords, limit))
    # One business is often mapped twice (a point and a building outline): keep
    # the entry with the most details under each name.
    by_name: dict[str, dict] = {}
    for element in elements:
        business = to_business(element, tags, area.name)
        if business is None:
            continue
        key = name_key(business["name"])
        kept = by_name.get(key)
        if kept is None or _detail(business) > _detail(kept):
            by_name[key] = business
    return list(by_name.values())[:limit]


def name_key(name: str) -> str:
    """Names compared loosely: "Trigeo Technologies" = "TRIGEO TECHNOLOGIES."."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _detail(business: dict) -> int:
    return sum(bool(business[k]) for k in ("website", "email", "phone", "address"))

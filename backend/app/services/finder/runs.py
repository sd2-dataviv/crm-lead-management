"""Running a Lead Finder search, and deciding about what it found.

A run, in the background (one at a time per process):

1. OpenStreetMap: find the area, then the named businesses of that kind in it.
2. Each business not seen before becomes a prospect. One already in the CRM
   (same email, phone or name) is marked `in_crm` and linked to its lead; one
   on the block list is marked `blocked` and its contact details dropped.
3. A prospect without a website in OpenStreetMap gets a web search (self-hosted
   SearXNG) for its own site; earlier waiting ones from the same search too,
   once. Then each website is read for what the business does and its
   business contacts, and the prospect is checked against the CRM and block
   list again.
4. The AI rates how well each one fits the search's profile (background jobs
   on the AI queue, lowest priority).

The search row carries the run's progress, so the page can show it.

A person then **accepts** a prospect (it becomes a lead, theirs) or
**dismisses** it. Nothing reaches the leads list without a person.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.ai import jobs as ai_jobs
from app.core.config import settings
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.models.discovery import Prospect, ProspectSearch
from app.models.enums import LeadSource
from app.models.lead import Lead
from app.models.org import Organization, User
from app.services import assignment, audit, leads_service, privacy
from app.services.finder import osm, web_search, website

logger = logging.getLogger("crm.finder")

_running = threading.Lock()
#: A run older than this that still says "running" was cut off (a restart).
STALE_AFTER = timedelta(hours=2)


class FinderError(Exception):
    """The message is safe to show."""


def enabled() -> bool:
    return settings.DISCOVERY_ENABLED


# ------------------------------------------------------------------ matching
class _Known:
    """What the CRM already holds, to recognise a business that is already a lead."""

    def __init__(self, db: Session, organization_id: int):
        self.by_email: dict[str, int] = {}
        self.by_phone: dict[str, int] = {}
        self.by_name: dict[str, int] = {}
        rows = db.query(Lead.id, Lead.email, Lead.phone, Lead.name, Lead.company).filter(
            Lead.organization_id == organization_id)
        for lead_id, email, phone, name, company in rows:
            if email:
                self.by_email.setdefault(email.lower(), lead_id)
            if (p := privacy._norm_phone(phone)) and len(p) >= 7:
                self.by_phone.setdefault(p, lead_id)
            for n in (company, name):
                if n and len(n.strip()) >= 3:
                    self.by_name.setdefault(" ".join(n.lower().split()), lead_id)

    def match(self, p: Prospect) -> int | None:
        phone = privacy._norm_phone(p.phone)
        return (self.by_email.get(p.email.lower()) if p.email else None) \
            or (self.by_phone.get(phone) if phone and len(phone) >= 7 else None) \
            or self.by_name.get(" ".join(p.name.lower().split()))


def _blocked(db: Session, p: Prospect) -> bool:
    return privacy.is_suppressed(db, p.organization_id, email=p.email, phone=p.phone)


def _drop_contacts(p: Prospect) -> None:
    p.email = p.phone = p.about = ""
    p.source_data = {}


def _classify(db: Session, p: Prospect, known: _Known) -> None:
    """new → blocked or in_crm when that is what it is."""
    if p.status != "new":
        return
    if _blocked(db, p):
        p.status = "blocked"
        _drop_contacts(p)
    elif (lead_id := known.match(p)) is not None:
        p.status, p.lead_id = "in_crm", lead_id


# ------------------------------------------------------------------ runs
def _spawn(search_id: int) -> None:
    """Run in the background (tests replace this to run inline)."""
    threading.Thread(target=run, args=(search_id,), name=f"crm-finder-{search_id}", daemon=True).start()


def start(db: Session, search: ProspectSearch, user: User) -> ProspectSearch:
    if not enabled():
        raise FinderError("The Lead Finder is switched off (DISCOVERY_ENABLED=false).")
    if _running.locked() or search.run_status == "running" and not _stale(search):
        raise FinderError("A search is already running. Wait for it to finish.")
    search.run_status, search.run_error, search.run_counts = "running", "", {}
    search.run_started_at, search.run_finished_at, search.run_by_label = utcnow(), None, user.label
    db.commit()
    audit.record(db, search.organization_id, "finder.run", actor=user, target_type="prospect_search",
                 target_id=search.id, summary=f"Lead Finder search run: {search.name}")
    _spawn(search.id)
    return search


def _stale(search: ProspectSearch) -> bool:
    return search.run_started_at is None or utcnow() - search.run_started_at > STALE_AFTER


def recover(db: Session) -> int:
    """At startup: a run cut off by a restart is marked as such."""
    rows = db.query(ProspectSearch).filter(ProspectSearch.run_status == "running").all()
    for search in rows:
        search.run_status, search.run_finished_at = "failed", utcnow()
        search.run_error = "The run was cut off by a restart. Run it again; what it found is kept."
    db.commit()
    return len(rows)


def run(search_id: int) -> None:
    with SessionLocal() as db:
        search = db.get(ProspectSearch, search_id)
        if search is None:
            return
        if not _running.acquire(blocking=False):
            _end(db, search, "failed", "Another search was running. Run this one again when it finishes.")
            return
        try:
            _run(db, search)
            _end(db, search, "done")
        except osm.OSMError as exc:
            db.rollback()
            _end(db, db.get(ProspectSearch, search_id), "failed", str(exc))
        except Exception:
            logger.exception("lead finder run failed", extra={"fields": {"search": search_id}})
            db.rollback()
            _end(db, db.get(ProspectSearch, search_id), "failed", "Something went wrong during the search.")
        finally:
            _running.release()


def _end(db: Session, search: ProspectSearch | None, status: str, error: str = "") -> None:
    if search is None:
        return
    search.run_status, search.run_error, search.run_finished_at = status, error[:500], utcnow()
    db.commit()


def _progress(db: Session, search: ProspectSearch, counts: dict) -> None:
    search.run_counts = dict(counts)
    db.commit()


def _run(db: Session, search: ProspectSearch) -> None:
    org_id = search.organization_id
    try:
        label_tags = osm.category_tags(search.category, search.tags or [])
    except ValueError as exc:
        raise osm.OSMError(str(exc)) from exc
    area = osm.geocode(search.area)
    limit = max(1, min(search.max_results, settings.DISCOVERY_MAX_RESULTS))
    businesses = osm.find(label_tags, area, search.keywords, limit)

    counts = {"area": area.name, "found": len(businesses), "new": 0, "known": 0, "in_crm": 0, "blocked": 0,
              "lookups_total": 0, "lookups_done": 0, "websites_found": 0,
              "websites_total": 0, "websites_done": 0, "fit_queued": 0}
    seen, names = set(), set()
    for ref, name in db.query(Prospect.source_ref, Prospect.name).filter(Prospect.organization_id == org_id):
        seen.add(ref)
        names.add(osm.name_key(name))
    known = _Known(db, org_id)
    fresh: list[Prospect] = []
    for business in businesses:
        # Seen before: the same map entry, or the same name (mapped twice, or found by another search).
        if business["source_ref"] in seen or osm.name_key(business["name"]) in names:
            counts["known"] += 1
            continue
        seen.add(business["source_ref"])
        names.add(osm.name_key(business["name"]))
        p = Prospect(organization_id=org_id, search_id=search.id, status="new", **business)
        _classify(db, p, known)
        if not p.website:
            p.website_status = "none"
        db.add(p)
        counts["new"] += 1
        if p.status in ("in_crm", "blocked"):
            counts[p.status] += 1
        fresh.append(p)
    _progress(db, search, counts)

    # Earlier finds of this search still waiting without a website get one lookup too.
    earlier = (db.query(Prospect).filter(Prospect.search_id == search.id, Prospect.status == "new",
                                         Prospect.website == "").all())
    looked_up = _look_up_websites(db, search, counts, [p for p in fresh if p.status == "new" and not p.website]
                                  + [p for p in earlier if p not in fresh])

    if settings.DISCOVERY_FETCH_WEBSITES:
        todo = [p for p in [*fresh, *looked_up] if p.website and p.status == "new" and not p.website_checked_at]
        counts["websites_total"] = len(todo)
        _progress(db, search, counts)
        for p in todo:
            info = website.read_site(p.website, p.name)
            p.website_status, p.website_checked_at = info.status, utcnow()
            if info.status == "ok":
                p.about = info.about
                p.email = p.email or (info.emails[0] if info.emails else "")
                p.phone = p.phone or (info.phones[0] if info.phones else "")
                p.source_data = {**(p.source_data or {}), "website_emails": info.emails,
                                 "website_phones": info.phones, "pages_read": info.pages_read}
            _classify(db, p, known)
            if p.status in ("in_crm", "blocked"):
                counts[p.status] += 1
            counts["websites_done"] += 1
            _progress(db, search, counts)

    # New ones, and earlier ones whose website was just found (their rating had nothing to go on).
    rate = [p.id for p in fresh if p.status == "new"] + [p.id for p in looked_up if p not in fresh and p.status == "new"]
    counts["fit_queued"] = queue_fit(db, org_id, rate)
    _progress(db, search, counts)


def _look_up_websites(db: Session, search: ProspectSearch, counts: dict, candidates: list[Prospect]) -> list[Prospect]:
    """Web search for each candidate's own website, once per prospect. Returns those that got one."""
    candidates = [p for p in candidates if not (p.source_data or {}).get("web_searched")]
    if not web_search.enabled() or not candidates:
        return []
    candidates = candidates[: settings.DISCOVERY_WEB_SEARCH_MAX]
    counts["lookups_total"] = len(candidates)
    _progress(db, search, counts)
    found: list[Prospect] = []
    for i, p in enumerate(candidates):
        if i:
            web_search.pause()
        try:
            hit = web_search.find_website(p.name, p.city or search.area.split(",")[0])
        except web_search.WebSearchUnavailable as exc:
            # The run goes on without it; the card says why.
            counts["web_search_error"] = str(exc)
            break
        data = {**(p.source_data or {}), "web_searched": True}
        if hit:
            p.website, p.website_status = hit["url"][:500], ""
            data.update(website_from="web search", web_search_title=hit["title"], web_search_query=hit["query"])
            counts["websites_found"] += 1
            found.append(p)
        p.source_data = data
        counts["lookups_done"] += 1
        _progress(db, search, counts)
    return found


def queue_fit(db: Session, organization_id: int, prospect_ids: list[int], trigger: str = "finder") -> int:
    org = db.get(Organization, organization_id)
    if not prospect_ids or not ai_jobs.enabled(org):
        return 0
    queued = 0
    for prospect_id in prospect_ids:
        # Rated before? It waits for a new rating now (the page shows "rating…" and keeps
        # checking); the old score stays on show until the new one replaces it. Saved
        # together with the job, so the worker cannot finish first.
        (db.query(Prospect).filter(Prospect.id == prospect_id, Prospect.fit_scored_at.is_not(None))
         .update({Prospect.fit_scored_at: None}, synchronize_session=False))
        try:
            ai_jobs.enqueue(db, org, "prospect_fit", params={"prospect_id": prospect_id}, trigger=trigger)
            queued += 1
        except ai_jobs.AIUnavailable as exc:
            db.rollback()
            logger.info("prospect rating stopped", extra={"fields": {"reason": str(exc)[:80]}})
            break
    return queued


# ------------------------------------------------------------------ decisions
def _owned(db: Session, organization_id: int, ids: list[int]) -> list[Prospect]:
    if not ids:
        return []
    return (db.query(Prospect).filter(Prospect.organization_id == organization_id, Prospect.id.in_(ids))
            .order_by(Prospect.id).all())


def _notes(p: Prospect, search: ProspectSearch | None) -> str:
    lines = []
    if p.website:
        lines.append(f"Website: {p.website}")
    if p.address:
        lines.append(f"Address: {p.address}")
    if p.category:
        lines.append(f"Kind of business: {p.category}")
    lines.append(f"Found by the Lead Finder{f' ({search.name})' if search else ''} on OpenStreetMap: {p.source_url}")
    return "\n".join(lines)


def accept(db: Session, user: User, ids: list[int]) -> dict:
    """Prospects become leads. The person who accepts owns them, unless an
    admin accepts while automatic assignment is on: then the pool gets them."""
    org = db.get(Organization, user.organization_id)
    known = _Known(db, user.organization_id)
    result = {"accepted": 0, "already_in_crm": 0, "blocked": 0, "skipped": 0, "lead_ids": []}
    searches: dict[int, ProspectSearch | None] = {}
    to_pool = user.is_admin and org is not None and org.auto_assign
    for p in _owned(db, user.organization_id, ids):
        if p.status not in ("new", "dismissed"):
            result["skipped"] += 1
            continue
        p.status = "new"
        _classify(db, p, known)
        if p.status != "new":
            result["already_in_crm" if p.status == "in_crm" else "blocked"] += 1
            continue
        if p.search_id not in searches:
            searches[p.search_id] = db.get(ProspectSearch, p.search_id) if p.search_id else None
        search = searches[p.search_id]
        fit = p.fit_score
        lead = leads_service.create_lead(db, user.organization_id, {
            "name": p.name, "company": p.name, "email": p.email, "phone": p.phone,
            "location": (p.city or p.address)[:200], "source": LeadSource.DISCOVERY,
            "interest": (p.industry or p.category)[:300], "notes": _notes(p, search),
            "score": float(fit) if fit is not None else 0.0,
            "score_reason": f"Company fit {round(fit)}: {p.fit_reason}" if fit is not None else "",
            "score_source": "ai" if fit is not None else "",
            "owner_id": None if to_pool else user.id, "created_by_id": user.id, "external_ref": p.source_ref,
        }, actor_label=user.label, commit=False,
            origin=f"Found by the Lead Finder{f' ({search.name})' if search else ''}; accepted by {user.label}.")
        p.status, p.lead_id, p.decided_by_label, p.decided_at = "accepted", lead.id, user.label, utcnow()
        known.by_name[" ".join(p.name.lower().split())] = lead.id
        result["accepted"] += 1
        result["lead_ids"].append(lead.id)
    db.commit()
    if to_pool and result["lead_ids"]:
        result["auto_assigned"] = assignment.auto_assign_new(db, user.organization_id, result["lead_ids"])["assigned"]
    if result["accepted"]:
        audit.record(db, user.organization_id, "finder.accept", actor=user, target_type="prospect",
                     summary=f"{result['accepted']} prospect(s) accepted as leads",
                     detail={k: v for k, v in result.items() if k != "lead_ids"})
    return result


def dismiss(db: Session, user: User, ids: list[int], reason: str = "") -> dict:
    changed = 0
    for p in _owned(db, user.organization_id, ids):
        if p.status == "new":
            p.status, p.dismiss_reason = "dismissed", reason.strip()[:300]
            p.decided_by_label, p.decided_at = user.label, utcnow()
            changed += 1
    db.commit()
    if changed:
        audit.record(db, user.organization_id, "finder.dismiss", actor=user, target_type="prospect",
                     summary=f"{changed} prospect(s) dismissed", detail={"count": changed})
    return {"dismissed": changed}


def restore(db: Session, user: User, ids: list[int]) -> dict:
    changed = 0
    for p in _owned(db, user.organization_id, ids):
        if p.status == "dismissed":
            p.status, p.dismiss_reason, p.decided_by_label, p.decided_at = "new", "", "", None
            changed += 1
    db.commit()
    return {"restored": changed}


def status_counts(db: Session, organization_id: int, search_id: int | None = None) -> dict[str, int]:
    q = db.query(Prospect.status, func.count(Prospect.id)).filter(Prospect.organization_id == organization_id)
    if search_id is not None:
        q = q.filter(Prospect.search_id == search_id)
    counts = {s: 0 for s in ("new", "accepted", "dismissed", "in_crm", "blocked")}
    counts.update({status: n for status, n in q.group_by(Prospect.status)})
    return counts

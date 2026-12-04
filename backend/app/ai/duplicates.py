"""Fuzzy duplicate detection (AI-7).

The exact checks at creation (same email; same handle on the same platform)
miss the usual variants: "+91 98480 12345" vs "098480-12345", "a.sharma@gmail"
vs "asharma+promo@gmail", "Asha Verma" vs "Verma, Asha" or "A. Verma" at the
same company. This finds those with plain string rules, not the model: it is
instant, explainable ("same phone, different format") and sends nobody's
details anywhere.

Each candidate pair gets a confidence and the reasons for it. Merging is a
separate, admin-only action; nothing is merged automatically.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher

from sqlalchemy.orm import Session

from app.models.lead import Lead

#: Below this a pair is not shown.
MIN_CONFIDENCE = 0.6
GMAIL = {"gmail.com", "googlemail.com"}
TITLES = {"mr", "mrs", "ms", "dr", "shri", "smt", "sri", "prof", "miss"}
#: Org-wide scans look at this many most recent leads.
SCAN_LIMIT = 5000


def phone_key(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 8 else ""


def email_key(email: str) -> str:
    email = (email or "").strip().lower()
    if "@" not in email:
        return ""
    local, _, domain = email.rpartition("@")
    local = local.split("+", 1)[0]
    if domain in GMAIL:
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}" if local else ""


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def name_tokens(name: str) -> list[str]:
    if "@" in (name or ""):
        return []
    tokens = re.findall(r"[a-z0-9]+|[^\W\d_]+", _fold(name))
    return [t for t in tokens if t not in TITLES]


def handle_key(handle: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _fold(handle).lstrip("@"))


def company_key(company: str) -> str:
    words = re.findall(r"[a-z0-9]+", _fold(company))
    filler = {"pvt", "private", "ltd", "limited", "llp", "inc", "co", "company", "the", "and", "india", "llc"}
    return " ".join(w for w in words if w not in filler)


def same_name(a: list[str], b: list[str]) -> bool:
    """The same words in any order ("Verma, Asha" = "Asha Verma"), at least two of them."""
    return len(a) >= 2 and sorted(a) == sorted(b)


def name_similarity(a: list[str], b: list[str]) -> float:
    """0..1, word by word. Order does not matter; an initial matches a word it
    begins ("A. Verma" ~ "Asha Verma"). Close is not the same: "Sneha" and
    "Neha" are different people, so a near match only counts with other evidence."""
    if not a or not b:
        return 0.0
    if sorted(a) == sorted(b):
        return 1.0
    # Pair up words greedily, letting an initial stand for a word it begins.
    unmatched, hits = list(b), 0.0
    for word in a:
        best, best_i = 0.0, -1
        for i, other in enumerate(unmatched):
            if len(word) == 1 or len(other) == 1:
                score = 0.9 if word[0] == other[0] else 0.0
            else:
                score = SequenceMatcher(None, word, other).ratio()
            if score > best:
                best, best_i = score, i
        if best >= 0.8:
            hits += best
            unmatched.pop(best_i)
    return round(hits / max(len(a), len(b)), 3)


def compare(a: Lead, b: Lead) -> tuple[float, list[str]]:
    """Confidence that a and b are the same person, and why."""
    reasons: list[str] = []
    confidence = 0.0
    if (pa := phone_key(a.phone)) and pa == phone_key(b.phone):
        confidence = max(confidence, 0.9)
        reasons.append("same phone number" + ("" if a.phone == b.phone else ", written differently"))
    if (ea := email_key(a.email)) and ea == email_key(b.email):
        confidence = max(confidence, 0.95)
        reasons.append("same email" + ("" if a.email.lower() == b.email.lower() else " once dots and +tags are ignored"))
    names = name_similarity(name_tokens(a.name), name_tokens(b.name))
    same_company = bool(company_key(a.company)) and company_key(a.company) == company_key(b.company)
    if (ha := handle_key(a.handle)) and ha == handle_key(b.handle):
        if a.platform != b.platform:
            confidence = max(confidence, 0.75 if names >= 0.8 else 0.6)
            reasons.append(f"same handle on {a.platform or 'one platform'} and {b.platform or 'another'}")
        else:
            confidence = max(confidence, 0.9)
            reasons.append("same handle")
    if same_name(name_tokens(a.name), name_tokens(b.name)):
        confidence = max(confidence, 0.9 if same_company else 0.65)
        reasons.append("same name" + (" at the same company" if same_company else ""))
    elif names >= 0.85:
        if same_company:
            confidence = max(confidence, 0.7)
            reasons.append(f"similar name ({round(names * 100)}%) at the same company")
        elif confidence:
            confidence = min(1.0, confidence + 0.03)
            reasons.append(f"similar name ({round(names * 100)}%)")
    return round(min(confidence, 0.99), 2), reasons


def _blocks(lead: Lead) -> list[str]:
    """Keys a likely duplicate shares, so only plausible pairs are compared."""
    keys = []
    if p := phone_key(lead.phone):
        keys.append("p:" + p)
    if e := email_key(lead.email):
        keys.append("e:" + e)
    if h := handle_key(lead.handle):
        keys.append("h:" + h)
    tokens = name_tokens(lead.name)
    if tokens:
        # The surname-ish last word, and each long word: catches reordering and initials.
        keys.extend("n:" + t for t in tokens if len(t) >= 3)
    return keys


def candidates_for(db: Session, lead: Lead, pool, limit: int = 5) -> list[dict]:
    """Likely duplicates of `lead` among `pool` (a query of leads the asker may see)."""
    found = []
    for other in pool.filter(Lead.id != lead.id).limit(SCAN_LIMIT):
        confidence, reasons = compare(lead, other)
        if confidence >= MIN_CONFIDENCE:
            found.append({"lead": other, "confidence": confidence, "reasons": reasons})
    found.sort(key=lambda c: -c["confidence"])
    return found[:limit]


def all_pairs(pool, limit: int = 100) -> list[dict]:
    """Likely duplicate pairs across `pool`, most confident first."""
    leads = pool.order_by(Lead.id.desc()).limit(SCAN_LIMIT).all()
    buckets: dict[str, list[Lead]] = defaultdict(list)
    for lead in leads:
        for key in _blocks(lead):
            buckets[key].append(lead)
    seen: set[tuple[int, int]] = set()
    pairs = []
    for group in buckets.values():
        if len(group) > 50:  # a very common first name: not a useful block
            continue
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                key = (min(a.id, b.id), max(a.id, b.id))
                if key in seen:
                    continue
                seen.add(key)
                confidence, reasons = compare(a, b)
                if confidence >= MIN_CONFIDENCE:
                    older, newer = (a, b) if a.id < b.id else (b, a)
                    pairs.append({"keep": older, "other": newer, "confidence": confidence, "reasons": reasons})
    pairs.sort(key=lambda p: (-p["confidence"], -p["other"].id))
    return pairs[:limit]

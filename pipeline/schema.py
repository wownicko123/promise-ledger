"""The record shapes the ledger stores, and the checks every record must pass before it is published.

Nothing reaches the site unless it names its source: a record with no http(s) source URL is rejected.
Ratings and statuses are mapped to one common scale by `config/labels.yml`; a label that is not in
that file is kept as written and shown as "not rated" rather than guessed at.
"""
from __future__ import annotations

import re
from functools import lru_cache

import yaml

from common import CONFIG, FIRST_YEAR, clean, http_url, iso_date, today

RATINGS = ["true", "mostly-true", "mixed", "mostly-false", "false", "unrated"]
STATUSES = ["kept", "partly-kept", "in-progress", "stalled", "broken", "not-rated"]
AI_VERDICTS = ["supported", "mixed", "contradicted", "no-evidence"]
COUNTRIES = ["US", "UK"]
LEVELS = ["national", "state", "devolved", "local"]

# Field length limits keep quotes short: the ledger points to sources, it does not copy them.
LIMITS = {"text": 400, "title": 220, "quote": 400, "speaker": 120, "summary": 600, "label": 80}


@lru_cache(maxsize=1)
def labels() -> dict:
    return yaml.safe_load((CONFIG / "labels.yml").read_text(encoding="utf-8"))


def _key(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (label or "").lower()).strip()


def norm_rating(label: str) -> str:
    """Map a fact-checker's own wording to the common scale. Unknown wording stays unrated."""
    table = labels()["ratings"]
    k = _key(label)
    for rating, words in table.items():
        if k in {_key(w) for w in words}:
            return rating
    return "unrated"


def norm_status(label: str) -> str:
    """Map a promise tracker's own wording to the common scale. Unknown wording stays not-rated."""
    table = labels()["statuses"]
    k = _key(label)
    for status, words in table.items():
        if k in {_key(w) for w in words}:
            return status
    return "not-rated"


def known_label(label: str, kind: str) -> bool:
    table = labels()["ratings" if kind == "rating" else "statuses"]
    k = _key(label)
    return any(k in {_key(w) for w in words} for words in table.values())


# ---------------------------------------------------------------- builders

def claim(*, text, speaker, rating_label, checker, url, title="", said_on="", reviewed_on="", country="",
          area="", via="", checker_site="", topics=None, context="") -> dict:
    """A statement someone made and a named fact-checker's published rating of it."""
    from common import make_id, now_iso
    url = http_url(url)
    return {
        "id": make_id("c", url, clean(text, LIMITS["text"]).lower()),
        "text": clean(text, LIMITS["text"]),
        "speaker": clean(speaker, LIMITS["speaker"]),
        "person_id": None,
        "said_on": iso_date(said_on),
        "context": clean(context, 60),
        "rating": norm_rating(rating_label),
        "rating_label": clean(rating_label, LIMITS["label"]),
        "checker": clean(checker, 60),
        "checker_site": clean(checker_site, 60),
        "url": url,
        "title": clean(title, LIMITS["title"]),
        "reviewed_on": iso_date(reviewed_on),
        "country": country,
        "area": clean(area, 60),
        "topics": [clean(t, 40) for t in (topics or []) if clean(t)][:6],
        "via": via,
        "first_seen": today(),
        "last_seen": today(),
        "retrieved": now_iso(),
    }


def promise(*, title, made_by, status_label, tracker, url, quote="", made_on="", updated_on="", country="",
            area="", party="", gov="", topic="", via="", source_made="", level="national", uid="",
            tracker_url="", said_in="") -> dict:
    """A commitment, and where one exists a named tracker's published rating of whether it was delivered.

    `url` is the record's source: the tracker's page for the promise, or for the ledger's own register
    the document the promise was made in. Several promises can come from one document, so `uid`
    (for example a short slug of the promise) is added to the id when given.
    `tracker_url` is a plain link to an independent tracker's page about the same promise.
    """
    from common import make_id, now_iso
    url = http_url(url)
    return {
        "id": make_id("p", url, uid) if uid else make_id("p", url),
        "title": clean(title, LIMITS["title"]),
        "quote": clean(quote, LIMITS["quote"]),
        "made_by": clean(made_by, LIMITS["speaker"]),
        "person_id": None,
        "party": clean(party, 40),
        "gov": clean(gov, 40),            # key into config/governments.yml, "" for trackers of other offices
        "country": country,
        "area": clean(area, 60),
        "level": level,
        "made_on": iso_date(made_on),
        "source_made": http_url(source_made),
        "said_in": clean(said_in, 160),      # the speech or document, in words
        "tracker_url": http_url(tracker_url),
        "status": norm_status(status_label),
        "status_label": clean(status_label, LIMITS["label"]),
        "tracker": clean(tracker, 80),
        "url": url,
        "updated_on": iso_date(updated_on),
        "topic": clean(topic, 60),
        "via": via,
        "first_seen": today(),
        "last_seen": today(),
        "retrieved": now_iso(),
    }


# ---------------------------------------------------------------- checks

def _date_ok(s: str, allow_empty=True) -> bool:
    if not s:
        return allow_empty
    return iso_date(s) == s and str(FIRST_YEAR - 60) <= s[:4] and s <= "2100-01-01"


def check_claim(r: dict) -> list[str]:
    e = []
    if not re.match(r"^c_[0-9a-f]{12}$", r.get("id", "")):
        e.append("bad id")
    if not r.get("text"):
        e.append("no claim text")
    if len(r.get("text", "")) > LIMITS["text"]:
        e.append("claim text too long")
    if not http_url(r.get("url")):
        e.append("no source url")
    if not r.get("checker"):
        e.append("no fact-checker named")
    if r.get("rating") not in RATINGS:
        e.append(f"rating {r.get('rating')!r} not on the scale")
    if r.get("rating") != "unrated" and not r.get("rating_label"):
        e.append("rated without the checker's own label")
    if r.get("rating") != norm_rating(r.get("rating_label", "")):
        e.append("rating does not match the checker's label")
    if r.get("country") not in COUNTRIES:
        e.append(f"country {r.get('country')!r}")
    for f in ("said_on", "reviewed_on"):
        if not _date_ok(r.get(f, "")):
            e.append(f"bad date in {f}")
    return e


def check_promise(r: dict) -> list[str]:
    e = []
    if not re.match(r"^p_[0-9a-f]{12}$", r.get("id", "")):
        e.append("bad id")
    if not r.get("title"):
        e.append("no title")
    if not http_url(r.get("url")):
        e.append("no source url")
    if not r.get("tracker"):
        e.append("no tracker named")
    if r.get("status") not in STATUSES:
        e.append(f"status {r.get('status')!r} not on the scale")
    if r.get("status") != norm_status(r.get("status_label", "")):
        e.append("status does not match the tracker's label")
    if r.get("country") not in COUNTRIES:
        e.append(f"country {r.get('country')!r}")
    for f in ("made_on", "updated_on"):
        if not _date_ok(r.get(f, "")):
            e.append(f"bad date in {f}")
    return e


def check_correction(r: dict) -> list[str]:
    """A correction printed by the House of Commons (corrections.py). Both texts and the official page are always there."""
    e = []
    if not re.match(r"^cor_[0-9a-f]{12}$", r.get("id", "")):
        e.append("bad id")
    if not http_url(r.get("url")):
        e.append("no source url")
    if not r.get("member_name"):
        e.append("no member named")
    if r.get("member_id") is not None and not (type(r["member_id"]) is int and r["member_id"] > 0):
        e.append(f"member_id {r['member_id']!r}")
    for f in ("said", "corrected"):
        if not r.get(f) or not isinstance(r[f], str):
            e.append(f"no text in {f}")
        elif len(r[f]) > LIMITS["text"]:
            e.append(f"{f} is too long")
    if r.get("said") and r.get("said") == r.get("corrected"):
        e.append("the original and the corrected words are the same")
    if not _date_ok(r.get("date", ""), allow_empty=False) or r.get("date", "") < f"{FIRST_YEAR}-01-01":
        e.append("bad date")
    if not _date_ok(r.get("said_on", "")) or r.get("said_on", "") > r.get("date", ""):
        e.append("bad date in said_on")
    return e


def check_person(r: dict) -> list[str]:
    e = []
    if not re.match(r"^(us|usst|uk):[A-Za-z0-9._-]+$", r.get("id", "")):
        e.append("bad id")
    if not r.get("name"):
        e.append("no name")
    if r.get("country") not in COUNTRIES:
        e.append(f"country {r.get('country')!r}")
    if r.get("level") not in LEVELS:
        e.append(f"level {r.get('level')!r}")
    if not r.get("body"):
        e.append("no body")
    if not r.get("roles"):
        e.append("no roles")
    for role in r.get("roles", []):
        if not _date_ok(role.get("start", "")) or not _date_ok(role.get("end", "")):
            e.append("bad role date")
            break
    return e


def check_ai_statement(s: dict) -> list[str]:
    """An AI assessment may only be published with its evidence and its label."""
    e = []
    ai = s.get("ai")
    if not ai:
        return e
    if ai.get("verdict") not in AI_VERDICTS:
        e.append(f"ai verdict {ai.get('verdict')!r}")
    if ai.get("verdict") in ("supported", "contradicted", "mixed"):
        ev = ai.get("evidence") or []
        if not ev or not all(http_url(x.get("url")) for x in ev):
            e.append("ai verdict without linked evidence")
    if not ai.get("model"):
        e.append("ai verdict without model name")
    if ai.get("reviewed") not in (True, False):
        e.append("ai verdict without reviewed flag")
    return e

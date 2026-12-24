"""The record shapes the ledger stores, and the checks every record must pass before it is published.

Nothing reaches the site unless it names its source: a record with no http(s) source URL is rejected.
Ratings and statuses are mapped to one common scale by `config/labels.yml`; a label that is not in
that file is kept as written and shown as "not rated" rather than guessed at.

Two ratings are findings but not points between true and false: `misleading` (misleading, or missing
context) and `unsupported` (no evidence, or in dispute). They are counted as findings and never as
"false" or "true". `unrated` is for a fact-check with no finding on the list at all.
"""
from __future__ import annotations

import re
from functools import lru_cache

import yaml

from common import CONFIG, FIRST_YEAR, clean, day_or_month, http_url, iso_date, today

# The order every list, stack and count uses. docs/js/common.js holds the same list for the pages (tests compare them).
RATINGS = ["true", "mostly-true", "mixed", "misleading", "unsupported", "mostly-false", "false", "unrated"]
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


@lru_cache(maxsize=2)
def _places(table: str) -> dict:
    """labels.yml turned round: each listed wording, ready to compare, and its place on the scale."""
    return {_key(word): place for place, words in labels()[table].items() for word in words}


# A label, a full stop, and then the sentence that explains it: "False. The claim that ...". An ellipsis is not a
# full stop, and a sentence that opens by taking something back ("Accurate. However, ...") leaves the label unsure.
_LABEL_FIRST = re.compile(r"^\s*([^.…]+)\.(?![.…])\s*(?!(?:but|however|although|though)\b)\S", re.I)


def _place(label: str, table: str) -> str:
    """Where labels.yml puts a source's wording, or "" when it does not say.

    The whole wording must be on the list. For fact-checks there is one other way in: FactCheckNI and the BBC
    write the label first and then explain it, so when the words before the first full stop are a listed label,
    that label counts. Followed by anything else (a comma, a dash, "but", "because") it does not.
    """
    places = _places(table)
    found = places.get(_key(label), "")
    if not found and table == "ratings":
        first = _LABEL_FIRST.match(label or "")
        found = places.get(_key(first[1]), "") if first else ""
    return found


def norm_rating(label: str) -> str:
    """Map a fact-checker's own wording to the common scale. Unknown wording stays unrated."""
    return _place(label, "ratings") or "unrated"


def norm_status(label: str) -> str:
    """Map a promise tracker's own wording to the common scale. Unknown wording stays not-rated."""
    return _place(label, "statuses") or "not-rated"


def known_label(label: str, kind: str) -> bool:
    return bool(_place(label, "ratings" if kind == "rating" else "statuses"))


# ---------------------------------------------------------------- builders

def claim(*, text, speaker, rating_label, checker, url, title="", said_on="", reviewed_on="", country="",
          area="", via="", checker_site="", topics=None, context="") -> dict:
    """A statement someone made and a named fact-checker's published rating of it."""
    from common import make_id, now_iso
    url = http_url(url)
    label = clean(rating_label, LIMITS["label"])
    return {
        "id": make_id("c", url, clean(text, LIMITS["text"]).lower()),
        "text": clean(text, LIMITS["text"]),
        "speaker": clean(speaker, LIMITS["speaker"]),
        "person_id": None,
        "said_on": iso_date(said_on),
        "context": clean(context, 60),
        "rating": norm_rating(label),        # from the wording as stored, so it can always be worked out again
        "rating_label": label,
        "checker": clean(checker, 60),
        "checker_site": clean(checker_site, 60),
        "url": url,
        "title": clean(title, LIMITS["title"]),
        "reviewed_on": day_or_month(reviewed_on),     # YYYY-MM when only the month is known (see check_claim)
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
            tracker_url="", said_in="", deadline="", deadline_note="") -> dict:
    """A commitment, and where one exists a named tracker's published rating of whether it was delivered.

    `url` is the record's source: the tracker's page for the promise, or for the ledger's own register
    the document the promise was made in. Several promises can come from one document, so `uid`
    (for example a short slug of the promise) is added to the id when given.
    `tracker_url` is a plain link to an independent tracker's page about the same promise.
    `deadline` is the day the promise itself falls due; `deadline_note` says in words what it rests on, or
    what the promise says instead of a date ("end of the term").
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
        "deadline": iso_date(deadline),
        "deadline_note": clean(deadline_note, 80),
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


def _review_date_problem(on: str, url: str) -> str:
    """What is wrong with a review date, or "". A month on its own is allowed only where the review's address gives
    that month and no day (/2021/10/title/), so an incomplete date from anywhere else is still caught."""
    if day_or_month(on) == on and len(on) == 7:
        given = re.search(rf"/{on[:4]}/{on[5:]}/(?!\d\d/)", url or "")
        return "" if given and _date_ok(f"{on}-01") else "reviewed_on is a month that the review's address does not give"
    return "" if _date_ok(on) else "bad date in reviewed_on"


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
    if not _date_ok(r.get("said_on", "")):
        e.append("bad date in said_on")
    wrong = _review_date_problem(r.get("reviewed_on") or "", r.get("url", ""))
    if wrong:
        e.append(wrong)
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
    if r.get("level", "national") not in LEVELS:
        e.append(f"level {r.get('level')!r}")
    if r.get("government") and not r.get("gov") and (r.get("level", "national") == "national" or not r.get("area")):
        e.append("made in an office that is not a national government's, yet no state, nation or level is given")
    for f in ("made_on", "updated_on", "deadline"):
        if not _date_ok(r.get(f) or ""):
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

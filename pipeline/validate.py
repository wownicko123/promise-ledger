#!/usr/bin/env python3
"""The gate that runs before anything is published.

    python pipeline/validate.py [--ledger ledger] [--data docs/data] [--strict]

It reads the ledger and the built site data and checks them against pipeline/DATA.md and the rules
in pipeline/schema.py. Every failure gets its own line saying which file and record is wrong, then a
one-screen table shows every check. The exit status is 1 if any check failed, so the workflow stops
before it commits or deploys anything.

This file keeps its own copy of what DATA.md asks for. It does not borrow the lists in build.py:
two separate readings of the contract are more likely to catch a mistake than one.

--strict is for the real site: it also fails if the data is marked as a preview, or if any text
carries a marker that tests/make_preview.py puts on invented records.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import traceback
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common  # noqa: E402
import schema  # noqa: E402
from common import day_or_month, http_url, iso_date, read_jsonl  # noqa: E402

MAX_FILE_BYTES = 20 * 1024 * 1024     # no single file the browser has to load may be bigger than this
MAX_LINES_PER_CHECK = 25              # after this many failures of one kind, the rest are only counted
STATEMENT_LIMIT = 400                 # characters of a speaker's own words that may be quoted

# What marks a record as invented. tests/make_preview.py puts one of these in every text it writes:
# the words "(test data)", a web address on invented.example, "Invented Person …", or "Invented <thing> <number>".
# A real fact-check may well contain the everyday word "invented", so that alone is not a marker.
PREVIEW_MARKERS = re.compile(r"\((?i:test data)\)|(?i:invented\.example)|\bInvented Person\b|\bInvented [A-Za-z]+ \d")

# Keys whose value is a web address wherever they appear.
URL_IN_TEXT = re.compile(r'"(url|source_url|page_url|tracker_url|source_made)"\s*:\s*"((?:[^"\\]|\\.)*)"')

EVIDENCE_KINDS = {"fact-check", "official-data", "official", "earlier-statement"}
HISTORY_KINDS = {"first-seen", "tracker-update", "change", "ai-assessment", "rating"}
RATED_BY = {"tracker", "ai", "none"}
LICENCES = {"open", "excerpts"}
WHY_WORD_LIMIT = 60                   # words an AI finding on a promise may use to explain itself (ai.yml may set max_words.why)
AI_CONFIG = common.CONFIG / "ai.yml"  # holds `banned_words`; the file may not exist yet
AI_RULES = common.CONFIG              # the folder ai_apply.Rules reads for the strict re-check of AI-written ledger files
NATIONS = ["England", "Scotland", "Wales", "Northern Ireland"]
REGISTER = "Promise ledger register"  # the ledger's own promises; every other tracker is somebody else's

# ---- the shapes DATA.md asks for (required keys only; optional ones are listed in DATA.md)
PERSON_COLS = ["id", "name", "country", "level", "body", "party", "area", "district", "current", "claims", "promises", "shard"]
NEED = {
    "meta": ["generated", "preview", "first_year", "counts", "coverage", "trackers", "checkers", "governments", "topics", "sources"],
    "meta.counts": ["promises", "claims", "people", "people_current", "interviews", "pairs"],
    "meta.coverage": ["claims_from", "claims_to", "promises_updated_to"],
    "tracker": ["name", "country", "url", "gov", "n", "updated", "statuses", "rated_by"],
    "checker": ["name", "site", "country", "n", "from", "to", "ratings"],
    "government": ["key", "country", "label", "leader", "leader_id", "party", "start", "end", "note"],
    "promise": ["id", "title", "made_by", "party", "gov", "government", "country", "area", "level", "status",
                "status_label", "tracker", "url", "updated_on", "first_seen", "rated_by", "history"],
    "promise ai": ["status", "why", "evidence", "model", "run", "reviewed"],
    "history": ["date", "status", "status_label", "title", "url", "kind"],
    "claims index": ["years", "files", "by_month", "by_checker_year", "by_topic_year", "by_area", "speakers"],
    "speaker": ["speaker", "person_id", "kind", "country", "party", "n", "ratings", "first", "last"],
    "claim": ["id", "text", "speaker", "person_id", "said_on", "context", "rating", "rating_label", "checker",
              "checker_site", "url", "title", "reviewed_on", "country", "area", "topics"],
    "person": ["id", "name", "sort", "country", "level", "body", "party", "party_name", "area", "area_name", "district",
               "current", "start", "end", "roles", "ids", "links", "claims", "promises"],
    "person record": ["id", "claims", "promises"],
    "state": ["code", "fips", "name", "people", "claims", "promises", "counties"],
    "state file": ["state", "people", "counties", "claims", "promises"],
    "nation": ["name", "people", "claims", "promises"],
    "region": ["name", "nation", "constituencies"],
    "constituency": ["gss", "name", "nation", "region", "claims"],
    "pair": ["id", "country", "gov", "government", "party", "title", "quote", "speaker", "date_made", "source_url",
             "target_value", "target_unit", "target_direction", "deadline", "baseline_date", "series", "points",
             "note", "caveats", "tracker_url"],
    "pair series": ["source", "id", "url", "units", "frequency", "name"],
    "interview row": ["id", "title", "date", "outlet", "source_url", "speakers", "statements", "checked", "verdicts",
                      "matched", "model", "generated"],
    "interview": ["id", "title", "date", "outlet", "source_url", "licence", "speakers", "summary", "model", "generated", "statements"],
    "statement": ["i", "speaker", "text", "checkworthy", "ai"],
    "match": ["claim_id", "sim", "text", "rating", "rating_label", "checker", "url", "reviewed_on"],
    "official-data comparison": ["series", "claimed", "published", "unit", "period", "tolerance", "agrees"],
    "search index": ["model", "revision", "pooling", "dim", "quant", "years"],
    "search year": ["year", "rows"],
    "summaries": ["people", "places", "governments"],
    "summary": ["text", "model", "generated", "basis"],
    "series": ["key", "country", "geography", "name", "topic", "publisher", "page_url", "units", "frequency", "caveats", "latest", "points"],
    "reaction": ["model", "updated", "min_sample", "caveat", "people", "interviews"],
    "status": ["generated", "sources"],
    "corrections": ["source", "read_from", "read_to", "n", "people", "unread", "years", "by_month", "newest"],
    "correction": ["id", "date", "said_on", "member_name", "member_id", "person_id", "office", "department", "said", "corrected",
                   "subject", "url", "marks"],
}
REQUIRED_FILES = ["meta.json", "promises.json", "claims/index.json", "people/index.json", "places/us.json",
                  "places/uk.json", "pairs.json", "interviews/index.json", "corrections.json"]
# reaction.json may hold these keys and no others: anything else could be a post or a username
REACTION_TOP = {"model", "updated", "min_sample", "caveat", "people", "interviews", "attention"}
REACTION_ENTRY = {"source", "query", "n", "from", "to", "days", "too_few"}
ATTENTION_ENTRY = {"source", "article", "days"}


class Checks:
    """Keeps count of what was checked and what failed, and prints one line per failure."""

    def __init__(self):
        self.checked: Counter = Counter()
        self.failed: Counter = Counter()
        self.order: list[tuple[str, str]] = []
        self.notes: list[str] = []

    def begin(self, group: str, name: str) -> tuple[str, str]:
        key = (group, name)
        if key not in self.order:
            self.order.append(key)
        return key

    def ok(self, key, n: int = 1) -> None:
        self.checked[key] += n

    def fail(self, key, where: str, what: str) -> None:
        self.failed[key] += 1
        if self.failed[key] <= MAX_LINES_PER_CHECK:
            print(f"FAIL [{key[1]}] {where}: {what}")
        elif self.failed[key] == MAX_LINES_PER_CHECK + 1:
            print(f"FAIL [{key[1]}] … more of the same; the table below has the full count")

    def test(self, key, good: bool, where: str, what: str) -> bool:
        self.checked[key] += 1
        if not good:
            self.fail(key, where, what)
        return bool(good)

    @property
    def failures(self) -> int:
        return sum(self.failed.values())

    def table(self) -> str:
        width = max((len(n) for _g, n in self.order), default=20)
        lines, group = [], None
        for g, n in self.order:
            if g != group:
                lines.append(f"{g}")
                group = g
            bad = self.failed[(g, n)]
            lines.append(f"  {n:<{width}}  {self.checked[(g, n)]:>8,} checked  {('ok' if not bad else f'{bad:,} FAILED'):>12}")
        return "\n".join(lines)


def need(t: Checks, key, obj, kind: str, where: str) -> bool:
    """True if `obj` is a JSON object holding every key DATA.md requires for this kind of record."""
    if not isinstance(obj, dict):
        t.fail(key, where, f"{kind} is not an object")
        t.ok(key)
        return False
    missing = [k for k in NEED[kind] if k not in obj]
    return t.test(key, not missing, where, f"{kind} is missing {', '.join(missing)}")


def latest_allowed() -> str:
    """Today plus one day: a source a few hours ahead of UTC may already carry tomorrow's date."""
    return (dt.datetime.now(dt.timezone.utc).date() + dt.timedelta(days=1)).isoformat()


def ai_rules() -> tuple[re.Pattern | None, int]:
    """From config/ai.yml: the words an AI-written text may never use, as one whole-word pattern (None if
    the file or the list is missing), and the most words an AI reason may run to."""
    if not AI_CONFIG.exists():
        return None, WHY_WORD_LIMIT
    import yaml
    config = yaml.safe_load(AI_CONFIG.read_text(encoding="utf-8")) or {}
    limit = (config.get("max_words") or {}).get("why")
    words = [str(w).strip() for w in config.get("banned_words") or [] if str(w).strip()]
    # a phrase matches whatever the spacing between its words; "lied" does not match "applied"
    choices = "|".join(r"\s+".join(re.escape(part) for part in w.split()) for w in words)
    pattern = re.compile(rf"(?<![A-Za-z0-9])(?:{choices})(?![A-Za-z0-9])", re.I) if words else None
    return pattern, limit if isinstance(limit, int) and limit > 0 else WHY_WORD_LIMIT


def opened_ok(ev: dict) -> bool:
    """`opened` is the day code opened the link, or "" when the page could not be read. Older records have no such field."""
    day = ev.get("opened", "")
    return day == "" or isinstance(day, str) and iso_date(day) == day and day <= latest_allowed()


def promise_ai_problems(ai, word_limit: int = WHY_WORD_LIMIT) -> list[str]:
    """What is wrong with the AI assessment attached to a promise (an empty list if nothing is)."""
    if not isinstance(ai, dict):
        return ["no ai block"]
    e = []
    gone = [k for k in NEED["promise ai"] if k not in ai]
    if gone:
        e.append(f"ai block is missing {', '.join(gone)}")
    if ai.get("status") not in schema.STATUSES:
        e.append(f"ai status {ai.get('status')!r} is not on the scale")
    why = ai.get("why")
    if not isinstance(why, str) or not why.strip():
        e.append("ai block gives no reason")
    elif len(why.split()) > word_limit:
        e.append(f"ai reason is {len(why.split())} words, over the limit of {word_limit}")
    if not ai.get("model"):
        e.append("ai block without model name")
    if not ai.get("run") or iso_date(ai.get("run")) != ai.get("run"):
        e.append(f"ai run date {ai.get('run')!r}")
    if ai.get("reviewed") not in (True, False):
        e.append("ai block without reviewed flag")
    evidence = ai.get("evidence") or []
    if isinstance(evidence, list) and any(isinstance(x, dict) and not opened_ok(x) for x in evidence):
        e.append("an evidence item's `opened` is not a date")
    if not isinstance(evidence, list) or not all(isinstance(x, dict) and http_url(x.get("url")) for x in evidence):
        e.append("an evidence item has no http(s) url")
    elif not evidence and ai.get("status") != "not-rated":
        e.append("ai status without a linked piece of evidence")
    return e


def check_search(t: Checks, group: str, folder: Path, claim_ids: set, label: str) -> None:
    """The matcher's index, split by year: every .bin is exactly n × dim bytes and every row is a claim we hold."""
    index_file = folder / "index.json"
    if not index_file.exists():
        return
    k = t.begin(group, "search index is whole and points at real claims")
    index = common.read_json(index_file)
    if not need(t, k, index, "search index", f"{label}/index.json"):
        return
    dim, years = index["dim"], index["years"] or []
    if not years:
        return                                    # an empty index: nothing has been embedded yet
    t.test(k, isinstance(dim, int) and dim > 0, f"{label}/index.json", f"dim is {dim!r}")
    listed = [y.get("year") for y in years if isinstance(y, dict)]
    t.test(k, len(listed) == len(years) and listed == sorted(set(listed), reverse=True), f"{label}/index.json", "years are not newest first, or one is listed twice")
    for y in years:
        if not isinstance(y, dict):
            continue
        name = f"{label}/{y.get('year')}"
        doc = common.read_json(folder / f"{y.get('year')}.json")
        if not need(t, k, doc, "search year", f"{name}.json"):
            continue
        rows = doc["rows"] or []
        t.test(k, doc["year"] == y.get("year") and len(rows) == y.get("n"), f"{name}.json", f"{len(rows)} rows, the index says {y.get('n')}")
        shaped = all(isinstance(r, list) and len(r) == 8 for r in rows)
        t.test(k, shaped, f"{name}.json", "a row does not have the eight columns")
        lost = [r[0] for r in rows if isinstance(r, list) and r and r[0] not in claim_ids]
        t.test(k, not lost, f"{name}.json", f"{len(lost)} row(s) are not claims in the ledger, e.g. {lost[:3]}")
        t.test(k, all(http_url(r[5]) and r[2] in schema.RATINGS for r in rows) if shaped else True, f"{name}.json", "a row has no http(s) url or a rating off the scale")
        blob = folder / f"{y.get('year')}.bin"
        size = blob.stat().st_size if blob.exists() else -1
        t.test(k, isinstance(dim, int) and size == len(rows) * dim, f"{name}.bin", f"is {size:,} bytes; {len(rows)} rows × {dim} should be {len(rows) * dim if isinstance(dim, int) else '?'}")
    stray = sorted(f.name for f in folder.iterdir() if re.fullmatch(r"\d{4}\.(json|bin)", f.name) and int(f.name[:4]) not in listed)
    t.test(k, not stray, label, f"files for years the index does not list: {stray}")


# ---------------------------------------------------------------- interviews (the same rules for ledger and site)

def check_interview(t: Checks, iv: dict, where: str, group: str, claim_ids: set | None = None) -> None:
    k_ai = t.begin(group, "AI verdicts carry evidence, model and reviewed flag")
    k_len = t.begin(group, f"statement text is at most {STATEMENT_LIMIT} characters")
    k_shape = t.begin(group, "interview records are well formed")
    t.test(k_shape, bool(re.fullmatch(r"iv_[A-Za-z0-9_.-]+", str(iv.get("id", "")))), where, f"bad interview id {iv.get('id')!r}")
    t.test(k_shape, bool(http_url(iv.get("source_url"))), where, "interview has no http(s) source_url")
    t.test(k_shape, iv.get("licence") in LICENCES, where, f"licence is {iv.get('licence')!r}, not open or excerpts")
    if iv.get("licence") == "excerpts":
        # only an openly licensed transcript may be shown in full; anything else carries the checked statements only
        extra = [st.get("i") for st in iv.get("statements") or [] if not st.get("checkworthy")]
        t.test(k_shape, not extra, where, f"licence is excerpts but {len(extra)} statement(s) are not checkworthy, e.g. {extra[:5]}")
    for st in iv.get("statements") or []:
        at = f"{where} statement {st.get('i', '?')}"
        text = st.get("text")
        t.test(k_len, isinstance(text, str) and 0 < len(text) <= STATEMENT_LIMIT, at,
               f"text is {len(text) if isinstance(text, str) else 'missing'} characters")
        ai = st.get("ai")
        if not st.get("checkworthy"):
            t.test(k_shape, not ai and not st.get("matches"), at, "not checkworthy, yet it has matches or an AI verdict")
        for m in st.get("matches") or []:
            t.test(k_shape, bool(http_url(m.get("url"))) and bool(m.get("claim_id")), at, "a match has no claim_id or no http(s) url")
            t.test(k_shape, m.get("rating") in schema.RATINGS, at, f"match rating {m.get('rating')!r} is not on the scale")
            if claim_ids is not None:
                t.test(k_shape, m.get("claim_id") in claim_ids, at, f"match points at {m.get('claim_id')!r}, which is not a claim in the data")
        if ai is None:
            continue
        if not isinstance(ai, dict):
            t.fail(k_ai, at, "ai is neither null nor an object")
            t.ok(k_ai)
            continue
        problems = schema.check_ai_statement(st)
        conf = ai.get("confidence")
        if conf is not None and not (isinstance(conf, (int, float)) and not isinstance(conf, bool) and 0 <= conf <= 1):
            problems.append(f"confidence {conf!r} is not between 0 and 1")
        for ev in ai.get("evidence") or []:
            if not isinstance(ev, dict) or not http_url(ev.get("url")):
                problems.append("an evidence item has no http(s) url")
                continue
            if ev.get("kind") not in EVIDENCE_KINDS:
                problems.append(f"evidence kind {ev.get('kind')!r}")
            if not ev.get("title"):
                problems.append("an evidence item has no title")
            if not opened_ok(ev):
                problems.append(f"evidence `opened` {ev.get('opened')!r} is not a date")
            if ev.get("kind") == "official-data":
                data = ev.get("data")
                gone = [k for k in NEED["official-data comparison"] if not isinstance(data, dict) or k not in data]
                if gone:
                    problems.append(f"official-data evidence without its comparison ({', '.join(gone)})")
        t.test(k_ai, not problems, at, "; ".join(dict.fromkeys(problems)))


# ---------------------------------------------------------------- the House of Commons' corrections

def check_corrections_ledger(t: Checks, root: Path) -> None:
    """ledger/corrections: every record names a member, holds both texts and links to Hansard, and is filed under its year."""
    k = t.begin("Ledger", "corrections pass the schema check")
    seen: set = set()
    for f in sorted((root / "corrections").glob("*.jsonl")):
        for n, r in enumerate(read_jsonl(f), 1):
            errs = schema.check_correction(r)
            errs += ["this id is already used"] if r.get("id") in seen else []
            errs += ["filed under the wrong year"] if str(r.get("date"))[:4] != f.stem else []
            errs += ["dated after today"] if str(r.get("date")) > latest_allowed() else []
            t.test(k, not errs, f"corrections/{f.name} line {n} ({r.get('id', '?')})", "; ".join(errs))
            seen.add(r.get("id"))


def check_corrections_data(t: Checks, data: dict, people: dict, strict: bool) -> None:
    """corrections.json and corrections/<person>.json: sound records, counts that add up, and people who exist."""
    k = t.begin("Site data", "corrections are sound and add up")
    doc = data.get("corrections.json")
    if not need(t, k, doc, "corrections", "corrections.json"):
        return
    files = {rel: d for rel, d in data.items() if rel.startswith("corrections/") and isinstance(d, dict)}
    held: dict[str, dict] = {}
    for rel, rows in [("corrections.json", doc["newest"])] + [(rel, d.get("corrections") or []) for rel, d in files.items()]:
        for r in rows:
            where = f"{rel} ({r.get('id', '?') if isinstance(r, dict) else '?'})"
            if not need(t, k, r, "correction", where):
                continue
            errs = schema.check_correction(r)
            for side in ("said", "corrected"):
                spans = (r["marks"] or {}).get(side)
                if not isinstance(spans, list) or not all(isinstance(x, list) and len(x) == 2 and 0 <= x[0] < x[1] <= len(r[side]) for x in spans):
                    errs.append(f"marks for {side} do not fit the text")
            if r["date"] > latest_allowed():
                errs.append("dated after today")
            if r["person_id"] is not None and r["person_id"] not in people:
                errs.append(f"person_id {r['person_id']!r} is not in the people files")
            if strict and not r["url"].startswith("https://hansard.parliament.uk/"):
                errs.append("the link is not to Hansard")
            if held.setdefault(r["id"], r) != r:
                errs.append("two files hold different copies of this record")
            t.test(k, not errs, where, "; ".join(errs))
        dates = [r.get("date", "") for r in rows if isinstance(r, dict)]
        t.test(k, dates == sorted(dates, reverse=True), rel, "not newest first")
    for rel, d in files.items():
        pid = d.get("id")
        t.test(k, rel == f"corrections/{str(pid).replace(':', '-')}.json" and all(r.get("person_id") == pid for r in d.get("corrections") or []), rel,
               "holds a record that is not this person's, or the id does not match the file name")
    want = {pid: p["corrections"].get("n") for pid, p in people.items() if p.get("corrections")}
    have = {d.get("id"): len(d.get("corrections") or []) for d in files.values()}
    t.test(k, want == have, "corrections/", f"the people files count {sum(v or 0 for v in want.values())} for {len(want)} people, these files hold {sum(have.values())} for {len(have)}")
    n = doc["n"]
    t.test(k, n == sum(y.get("n", 0) for y in doc["years"]) == sum(m.get("n", 0) for m in doc["by_month"]), "corrections.json", "the years or the months do not add up to n")
    t.test(k, sum(have.values()) <= n and doc["people"] == len(have) and len(doc["newest"]) == min(n, 10), "corrections.json", "people or newest does not match what the files hold")
    t.test(k, iso_date(doc["read_from"]) == doc["read_from"] and iso_date(doc["read_to"]) == doc["read_to"] and doc["read_from"] <= doc["read_to"],
           "corrections.json", "read_from and read_to are not two dates in order")


# ---------------------------------------------------------------- the ledger

def check_ledger(t: Checks, root: Path) -> None:
    G = "Ledger"
    if not root.is_dir():
        t.notes.append(f"ledger folder {root} does not exist: ledger checks had nothing to read")
        return
    latest = latest_allowed()
    k_future = t.begin(G, "no record is dated in the future")
    k_url = t.begin(G, "every record has an http(s) source URL")

    def not_future(rec: dict, fields: tuple, where: str) -> None:
        late = [f"{f}={rec[f]}" for f in fields if isinstance(rec.get(f), str) and rec[f][:10] > latest]
        t.test(k_future, not late, where, f"dated after today: {', '.join(late)}")

    # people
    k = t.begin(G, "people pass the schema check")
    k_uid = t.begin(G, "ids are unique")
    seen: set = set()
    unlinked = 0
    for f in sorted((root / "people").glob("*.jsonl")):
        for n, p in enumerate(read_jsonl(f), 1):
            where = f"people/{f.name} line {n} ({p.get('id', '?')})"
            errs = schema.check_person(p)
            t.test(k, not errs, where, "; ".join(errs))
            t.test(k_uid, p.get("id") not in seen, where, "this person id is already used")
            seen.add(p.get("id"))
            links = p.get("links") or []
            bad = [x for x in links if not isinstance(x, dict) or not http_url(x.get("url"))]
            t.test(k_url, not bad, where, "a link is not an http(s) URL")
            unlinked += 0 if links else 1
    if unlinked:
        t.notes.append(f"{unlinked:,} people have no link of their own (their source is the roster they came from)")

    # claims
    k = t.begin(G, "claims pass the schema check")
    k_dup = t.begin(G, "no claim is recorded twice (same URL and text)")
    seen, pairs = set(), set()
    old = 0
    for f in sorted((root / "claims").glob("*.jsonl")):
        for n, c in enumerate(read_jsonl(f), 1):
            where = f"claims/{f.name} line {n} ({c.get('id', '?')})"
            errs = schema.check_claim(c)
            t.test(k, not errs, where, "; ".join(errs))
            t.test(k_uid, c.get("id") not in seen, where, "this claim id is already used")
            seen.add(c.get("id"))
            same = (c.get("url"), common.clean(c.get("text")).lower())
            t.test(k_dup, same not in pairs, where, "the same URL and text are already in the ledger")
            pairs.add(same)
            t.test(k_url, bool(http_url(c.get("url"))), where, "no http(s) source URL")
            not_future(c, ("said_on", "reviewed_on", "first_seen"), where)
            when = c.get("reviewed_on") or c.get("said_on") or c.get("first_seen") or ""
            t.test(k, bool(day_or_month(when)), where, "no review date, statement date or first-seen date, so it cannot be filed")
            old += 1 if when and when[:4] < str(common.FIRST_YEAR) else 0
    if old:
        t.notes.append(f"{old:,} claims are dated before {common.FIRST_YEAR}, the year the ledger starts")
    claim_ids = seen

    # promises and their history
    k = t.begin(G, "promises pass the schema check")
    seen = set()
    for n, p in enumerate(read_jsonl(root / "promises.jsonl"), 1):
        where = f"promises.jsonl line {n} ({p.get('id', '?')})"
        errs = schema.check_promise(p)
        t.test(k, not errs, where, "; ".join(errs))
        t.test(k_uid, p.get("id") not in seen, where, "this promise id is already used")
        seen.add(p.get("id"))
        t.test(k_url, bool(http_url(p.get("url"))), where, "no http(s) source URL")
        not_future(p, ("made_on", "updated_on", "first_seen"), where)
    k = t.begin(G, "promise history is sound")
    for n, h in enumerate(read_jsonl(root / "promise_history.jsonl"), 1):
        where = f"promise_history.jsonl line {n} ({h.get('id', '?')})"
        t.test(k, h.get("id") in seen, where, "no promise has this id")
        t.test(k, h.get("status") in schema.STATUSES, where, f"status {h.get('status')!r} is not on the scale")
        t.test(k, iso_date(h.get("date")) == h.get("date") and bool(h.get("date")), where, f"bad date {h.get('date')!r}")
        t.test(k, not h.get("url") or bool(http_url(h.get("url"))), where, "url is not http(s)")
        not_future(h, ("date",), where)

    # interviews
    for f in sorted((root / "interviews").glob("*.json")):
        where = f"interviews/{f.name}"
        k = t.begin(G, "interview records are well formed")
        try:
            iv = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            t.fail(k, where, f"does not parse: {e}")
            t.ok(k)
            continue
        check_interview(t, iv, where, G, claim_ids=claim_ids)
        not_future(iv, ("date",), where)
        t.test(k_url, bool(http_url(iv.get("source_url"))), where, "no http(s) source URL")

    check_search(t, G, root / "search", claim_ids, "search")
    check_corrections_ledger(t, root)

    # pairs and series
    pairs_file = common.read_json(root / "pairs.json", {}) or {}
    for p in pairs_file.get("pairs") or []:
        where = f"pairs.json ({p.get('id', '?')})"
        t.test(k_url, bool(http_url(p.get("source_url"))), where, "no http(s) source_url")
        if not (root / "series" / f"{p.get('series_key')}.json").exists():
            t.notes.append(f"{where}: no series file for {p.get('series_key')!r}; the build leaves this pair out")
    for f in sorted((root / "series").glob("*.json")):
        s = common.read_json(f)
        t.test(k_url, isinstance(s, dict) and bool(http_url(s.get("page_url"))), f"series/{f.name}", "does not parse or has no http(s) page_url")


def check_ai_ledger(t: Checks, root: Path, config: Path | None = None) -> None:
    """--strict: every AI-written string and link in the ledger is held to the rules ai_apply.py enforces.

    Apply is the only thing meant to write ledger/interviews, ledger/ai/summaries.json and
    ledger/ai/promise_assessments.json. This repeats its checks on what is stored (allowed evidence
    sites, banned words in every model-written text, the scales, the direction rule), so a file
    edited by hand into something Apply would have refused cannot be published either. With no
    usable banned-word list the check fails: nothing AI-written is passed unscreened.
    """
    import ai_apply
    k = t.begin("Ledger", "AI-written text and links pass Apply's rules (strict)")
    try:
        rules = ai_apply.Rules(config or AI_RULES)
    except ai_apply.RulesError as e:
        t.fail(k, "pipeline/config/ai.yml", str(e))
        return
    n, found = ai_apply.audit_ledger(root, rules)
    t.ok(k, max(n, 1))
    for where, what in found:
        t.fail(k, where, what)


def check_ledger_markers(t: Checks, root: Path) -> None:
    """--strict: nothing in the real ledger may carry a marker that only invented test records have."""
    if not root.is_dir():
        return
    k = t.begin("Ledger", "no preview markers (strict)")
    for f in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix in (".json", ".jsonl", ".yml")):
        hit = PREVIEW_MARKERS.search(f.read_text(encoding="utf-8", errors="replace"))
        t.test(k, not hit, f.relative_to(root).as_posix(), f"holds invented test data: {hit[0]!r}" if hit else "")


# ---------------------------------------------------------------- the site data

def check_data(t: Checks, root: Path, strict: bool) -> None:
    G = "Site data"
    if not root.is_dir():
        k = t.begin(G, "every JSON file parses")
        t.fail(k, str(root), "the data folder does not exist")
        t.ok(k)
        return
    latest = latest_allowed()

    # ---- read every file once: parse it, weigh it, and scan its raw text
    k_parse = t.begin(G, "every JSON file parses")
    k_size = t.begin(G, "no file is over 20 MB")
    k_urls = t.begin(G, "every url is http(s)")
    k_marks = t.begin(G, "no preview markers (strict)") if strict else None
    data: dict[str, object] = {}
    total = 0
    sizes: list[tuple[int, str]] = []
    for f in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = f.relative_to(root).as_posix()
        size = f.stat().st_size
        total += size
        sizes.append((size, rel))
        t.test(k_size, size <= MAX_FILE_BYTES, rel, f"{size / 1e6:.1f} MB")
        if f.suffix != ".json":
            continue
        try:
            text = f.read_text(encoding="utf-8")
            data[rel] = json.loads(text)
            t.ok(k_parse)
        except (OSError, ValueError) as e:
            t.fail(k_parse, rel, f"does not parse: {e}")
            t.ok(k_parse)
            continue
        for m in URL_IN_TEXT.finditer(text):
            value = json.loads(f'"{m[2]}"') if "\\" in m[2] else m[2]     # undo JSON escapes only when there are any
            t.test(k_urls, not value or bool(http_url(value)), rel, f"{m[1]} is {value[:80]!r}")
        if strict:
            hit = PREVIEW_MARKERS.search(text)
            t.test(k_marks, not hit, rel, f"holds invented test data: …{text[max(0, hit.start() - 30):hit.end() + 30]}…" if hit else "")
    sizes.sort(reverse=True)
    t.notes.append(f"site data: {len(sizes):,} files, {total / 1e6:.1f} MB in all; largest: "
                   + ", ".join(f"{rel} {size / 1e6:.2f} MB" for size, rel in sizes[:3]))

    k_keys = t.begin(G, "required files and keys exist")
    for rel in REQUIRED_FILES:
        t.test(k_keys, rel in data, rel, "file is missing or does not parse")
    get = lambda rel, default: data.get(rel) if isinstance(data.get(rel), dict) else default   # noqa: E731

    k_person = t.begin(G, "every person_id resolves")
    k_claim = t.begin(G, "every claim id resolves")
    k_promise = t.begin(G, "every promise id resolves")
    k_scale = t.begin(G, "statuses, ratings and verdicts are on the scales")
    k_count = t.begin(G, "counts match what the files hold")
    k_future = t.begin(G, "no record is dated in the future")

    def rating_keys(d, where):
        bad = [x for x in (d or {}) if x not in schema.RATINGS]
        t.test(k_scale, not bad, where, f"ratings off the scale: {bad}")

    def status_keys(d, where):
        bad = [x for x in (d or {}) if x not in schema.STATUSES]
        t.test(k_scale, not bad, where, f"statuses off the scale: {bad}")

    # ---- people
    index = get("people/index.json", {})
    rows = index.get("rows") or []
    t.test(k_keys, index.get("cols") == PERSON_COLS, "people/index.json", "cols are not the twelve columns in DATA.md")
    t.test(k_keys, all(isinstance(r, list) and len(r) == len(PERSON_COLS) for r in rows), "people/index.json", "a row does not have twelve values")
    rows = [r for r in rows if isinstance(r, list) and len(r) == len(PERSON_COLS)]
    person_ids = {r[0] for r in rows}
    t.test(k_count, len(person_ids) == len(rows), "people/index.json", "the same person id is listed twice")
    index_row = {r[0]: r for r in rows}
    in_shards: dict[str, dict] = {}
    for rel in sorted(data):
        m = re.fullmatch(r"people/([^/]+)\.json", rel)
        if not m or m[1] == "index":
            continue
        shard = data[rel] if isinstance(data[rel], dict) else {}
        t.test(k_keys, shard.get("shard") == m[1], rel, "shard name does not match the file name")
        for p in shard.get("people") or []:
            where = f"{rel} ({p.get('id', '?') if isinstance(p, dict) else '?'})"
            if not need(t, k_keys, p, "person", where):
                continue
            t.test(k_keys, "aliases" not in p, where, "aliases must not be published")
            t.test(k_person, p["id"] in person_ids and index_row[p["id"]][11] == m[1], where, "not in people/index.json under this shard")
            if p.get("also"):              # links to another record of what is probably the same person
                t.test(k_person, isinstance(p["also"], list) and all(isinstance(a, dict) and a.get("id") in person_ids and a["id"] != p["id"] for a in p["also"]),
                       where, "`also` names someone who is not in people/index.json, or the person themselves")
            t.test(k_scale, p.get("country") in schema.COUNTRIES and p.get("level") in schema.LEVELS, where,
                   f"country {p.get('country')!r} / level {p.get('level')!r}")
            rating_keys((p.get("claims") or {}).get("ratings"), where)
            status_keys((p.get("promises") or {}).get("statuses"), where)
            in_shards[p["id"]] = p
    t.test(k_count, set(in_shards) == person_ids, "people/",
           f"{len(person_ids)} people in the index but {len(in_shards)} in the shard files")

    # ---- claims
    cindex = get("claims/index.json", {})
    need(t, k_keys, cindex, "claims index", "claims/index.json")
    claims: dict[str, dict] = {}
    claims_of, ratings_of = Counter(), defaultdict(Counter)
    year_files = {}
    for rel in sorted(data):
        m = re.fullmatch(r"claims/(\d{4})\.json", rel)
        if not m:
            continue
        doc = data[rel] if isinstance(data[rel], dict) else {}
        t.test(k_keys, doc.get("year") == int(m[1]), rel, "year does not match the file name")
        year_files[m[1]] = len(doc.get("claims") or [])
        for c in doc.get("claims") or []:
            where = f"{rel} ({c.get('id', '?') if isinstance(c, dict) else '?'})"
            if not need(t, k_keys, c, "claim", where):
                continue
            t.test(k_count, c["id"] not in claims, where, "this claim id appears twice")
            claims[c["id"]] = c
            t.test(k_scale, c["rating"] in schema.RATINGS, where, f"rating {c['rating']!r} is not on the scale")
            t.test(k_scale, c["country"] in schema.COUNTRIES, where, f"country {c['country']!r}")
            t.test(k_urls, bool(http_url(c["url"])), where, "claim has no http(s) url")
            t.test(k_keys, isinstance(c["topics"], list) and bool(c["topics"]), where, "claim has no topics")
            t.test(k_future, max(c["reviewed_on"] or "", c["said_on"] or "") <= latest, where, "dated after today")
            if c["person_id"] is not None:
                t.test(k_person, c["person_id"] in person_ids, where, f"person_id {c['person_id']!r} is not in the people files")
                claims_of[c["person_id"]] += 1
                ratings_of[c["person_id"]][c["rating"]] += 1
    files = cindex.get("files") or {}
    t.test(k_count, {y: (v or {}).get("n") for y, v in files.items()} == year_files, "claims/index.json",
           f"files says {files}, the year files hold {year_files}")
    t.test(k_count, [str(y) for y in cindex.get("years") or []] == sorted(year_files), "claims/index.json", "years does not list the year files")
    for part in ("by_month", "by_checker_year", "by_topic_year", "by_area"):
        rows_ = cindex.get(part) or []
        bad = sorted({str(r.get("rating")) for r in rows_ if r.get("rating") not in schema.RATINGS})
        t.test(k_scale, not bad, f"claims/index.json {part}", f"ratings off the scale: {bad}")
    t.test(k_count, sum(r.get("n", 0) for r in cindex.get("by_checker_year") or []) == len(claims), "claims/index.json",
           "by_checker_year does not add up to the number of claims")
    t.test(k_count, sum(r.get("n", 0) for r in cindex.get("by_month") or []) <= len(claims), "claims/index.json",
           "by_month adds up to more than the number of claims")
    for s in cindex.get("speakers") or []:
        where = f"claims/index.json speaker {s.get('speaker')!r}"
        if not need(t, k_keys, s, "speaker", where):
            continue
        rating_keys(s["ratings"], where)
        if s["person_id"] is not None or s["kind"] == "person":
            t.test(k_person, s["person_id"] in person_ids and s["kind"] == "person", where, f"person_id {s['person_id']!r} does not resolve")
            t.test(k_count, s["n"] == claims_of.get(s["person_id"]), where, f"n is {s['n']}, the claim files hold {claims_of.get(s['person_id'], 0)}")

    # ---- promises
    banned, why_limit = ai_rules()
    k_rated = t.begin(G, "who rated each promise is explicit and sound")
    k_owner = t.begin(G, "every register promise names its government, or its state or nation")
    k_words = t.begin(G, "AI-written text uses no banned words")
    if banned is None:
        t.notes.append(f"{AI_CONFIG.name} is absent or lists no banned_words: AI-written text was not screened for them")
    promises: dict[str, dict] = {}
    promises_of, statuses_of = Counter(), defaultdict(Counter)
    for p in get("promises.json", {}).get("promises") or []:
        where = f"promises.json ({p.get('id', '?') if isinstance(p, dict) else '?'})"
        if not need(t, k_keys, p, "promise", where):
            continue
        t.test(k_count, p["id"] not in promises, where, "this promise id appears twice")
        promises[p["id"]] = p
        t.test(k_scale, p["status"] in schema.STATUSES, where, f"status {p['status']!r} is not on the scale")
        t.test(k_scale, p["country"] in schema.COUNTRIES, where, f"country {p['country']!r}")
        t.test(k_scale, (p["level"] or "national") in schema.LEVELS, where, f"level {p['level']!r}")
        t.test(k_owner, bool(p["gov"]) or p["tracker"] != REGISTER or p["level"] in ("state", "devolved", "local") and bool(p["area"]), where,
               "a register promise with no national government must name its level and its state or nation")
        t.test(k_keys, not p.get("deadline") or iso_date(p["deadline"]) == p["deadline"], where, f"deadline {p.get('deadline')!r} is not a date")
        t.test(k_urls, bool(http_url(p["url"])), where, "promise has no http(s) url")
        t.test(k_future, max(p.get("updated_on") or "", p.get("made_on") or "") <= latest, where, "dated after today")
        for h in p["history"] or []:
            if need(t, k_keys, h, "history", where):
                t.test(k_scale, h["status"] in schema.STATUSES and h["kind"] in HISTORY_KINDS, where,
                       f"history status {h['status']!r} / kind {h['kind']!r}")
        if p.get("person_id") is not None:
            t.test(k_person, p["person_id"] in person_ids, where, f"person_id {p['person_id']!r} is not in the people files")
            promises_of[p["person_id"]] += 1
            statuses_of[p["person_id"]][p["status"]] += 1
        # who gave the rating must be explicit, and an AI rating must come with its reason and evidence
        rated, ai = p["rated_by"], p.get("ai")
        t.test(k_rated, rated in RATED_BY, where, f"rated_by is {rated!r}")
        if rated == "tracker":
            t.test(k_rated, bool(p["status_label"]) and bool(p["tracker"]), where, "rated by a tracker, yet the tracker or its own label is missing")
        elif rated == "ai":
            t.test(k_rated, isinstance(ai, dict) and ai.get("status") == p["status"], where, "rated by AI, yet there is no ai block or its status differs from the promise's")
        elif rated == "none":
            t.test(k_rated, p["status"] == "not-rated" and not p["status_label"], where, "not yet rated, yet it carries a status or a label")
        if ai is not None or rated == "ai":
            problems = promise_ai_problems(ai, why_limit)
            t.test(k_rated, not problems, where, "; ".join(problems))
            if banned and isinstance(ai, dict) and isinstance(ai.get("why"), str):
                hit = banned.search(ai["why"])
                t.test(k_words, not hit, where, f"the AI reason uses a banned word: {hit[0]!r}" if hit else "")

    # ---- people again: their counts and their record files
    for pid, row in index_row.items():
        where = f"people/index.json ({pid})"
        t.test(k_count, row[9] == claims_of.get(pid, 0) and row[10] == promises_of.get(pid, 0), where,
               f"says {row[9]} claims and {row[10]} promises; the files hold {claims_of.get(pid, 0)} and {promises_of.get(pid, 0)}")
        p = in_shards.get(pid)
        if p:
            got = ((p.get("claims") or {}).get("n"), (p.get("claims") or {}).get("ratings"),
                   (p.get("promises") or {}).get("n"), (p.get("promises") or {}).get("statuses"))
            want = (claims_of.get(pid, 0), dict(ratings_of.get(pid, {})), promises_of.get(pid, 0), dict(statuses_of.get(pid, {})))
            t.test(k_count, got == want, f"people/{row[11]}.json ({pid})", "claims or promises block does not match the records")
        has_file = f"people/records/{pid.replace(':', '-')}.json" in data
        t.test(k_count, has_file == bool(claims_of.get(pid) or promises_of.get(pid)), where,
               "has records but no records file" if not has_file else "has a records file but no linked records")
    for rel in sorted(data):
        if not rel.startswith("people/records/"):
            continue
        rec = data[rel]
        if not need(t, k_keys, rec, "person record", rel):
            continue
        t.test(k_person, rec["id"] in person_ids and rel == f"people/records/{rec['id'].replace(':', '-')}.json", rel, "id does not resolve or does not match the file name")
        ids = [c.get("id") for c in rec["claims"]]
        t.test(k_claim, all(i in claims and claims[i]["person_id"] == rec["id"] for i in ids), rel, "holds a claim that is not this person's")
        t.test(k_count, len(ids) == claims_of.get(rec["id"], 0), rel, f"{len(ids)} claims here, {claims_of.get(rec['id'], 0)} in the claim files")
        t.test(k_promise, all(i in promises and promises[i].get("person_id") == rec["id"] for i in rec["promises"]), rel, "lists a promise that is not this person's")
        t.test(k_count, len(rec["promises"]) == promises_of.get(rec["id"], 0), rel, "promise list does not match promises.json")

    check_corrections_data(t, data, in_shards, strict)

    # ---- places
    us = get("places/us.json", {})
    state_codes = set()
    for s in us.get("states") or []:
        where = f"places/us.json ({s.get('code', '?') if isinstance(s, dict) else '?'})"
        if not need(t, k_keys, s, "state", where):
            continue
        state_codes.add(s["code"])
        rating_keys((s["claims"] or {}).get("ratings"), where)
        status_keys((s["promises"] or {}).get("statuses"), where)
        if "governor" in s:
            t.test(k_person, (s["governor"] or {}).get("id") in person_ids, where, "governor id does not resolve")
        rel = f"places/us/{s['code']}.json"
        doc = data.get(rel)
        if not t.test(k_keys, isinstance(doc, dict), rel, "state file is missing") or not need(t, k_keys, doc, "state file", rel):
            continue
        t.test(k_count, doc["state"] == s, rel, "state block differs from places/us.json")
        t.test(k_count, len(doc["counties"]) == s["counties"], rel, "county count differs from places/us.json")
        t.test(k_keys, (doc["people"] or {}).get("cols") == PERSON_COLS, rel, "people cols are not the twelve columns in DATA.md")
        for r in (doc["people"] or {}).get("rows") or []:
            t.test(k_person, r[0] in person_ids and index_row[r[0]] == r, rel, f"person row {r[0]!r} differs from people/index.json")
        t.test(k_claim, all(c.get("id") in claims for c in doc["claims"]), rel, "lists a claim that is not in the claim files")
        t.test(k_count, len(doc["claims"]) <= 50, rel, "more than 50 claims")
        t.test(k_promise, all(i in promises for i in doc["promises"]), rel, "lists a promise that is not in promises.json")
        t.test(k_count, len(doc["promises"]) == (s["promises"] or {}).get("n"), rel, "promise list does not match the state's promise count")
    stray = [rel for rel in data if re.fullmatch(r"places/us/[^/]+\.json", rel) and rel[10:-5] not in state_codes]
    t.test(k_count, not stray, "places/us/", f"files for states that are not in places/us.json: {stray[:5]}")

    uk = get("places/uk.json", {})
    for n in uk.get("nations") or []:
        where = f"places/uk.json ({n.get('name', '?') if isinstance(n, dict) else '?'})"
        if need(t, k_keys, n, "nation", where):
            t.test(k_keys, n["name"] in NATIONS, where, "not one of the four nations")
            rating_keys((n["claims"] or {}).get("ratings"), where)
            status_keys((n["promises"] or {}).get("statuses"), where)
            ids = n.get("promise_ids") or []
            t.test(k_promise, all(i in promises for i in ids), where, "lists a promise that is not in promises.json")
            t.test(k_count, len(ids) == (n["promises"] or {}).get("n"), where, "promise list does not match the nation's promise count")
    for r in uk.get("regions") or []:
        need(t, k_keys, r, "region", f"places/uk.json region {r.get('name', '?') if isinstance(r, dict) else '?'}")
    mp_seen = Counter()
    for c in uk.get("constituencies") or []:
        where = f"places/uk.json ({c.get('gss', '?') if isinstance(c, dict) else '?'})"
        if need(t, k_keys, c, "constituency", where) and "mp" in c:
            mp = c["mp"] or {}
            t.test(k_person, mp.get("id") in person_ids, where, f"mp id {mp.get('id')!r} does not resolve")
            mp_seen[mp.get("id")] += 1
            t.test(k_count, c["claims"] == claims_of.get(mp.get("id"), 0), where, "claims does not match the MP's linked claims")
    t.test(k_count, all(n == 1 for n in mp_seen.values()), "places/uk.json", "one MP is given two constituencies")

    # ---- pairs and series
    pairs = get("pairs.json", {}).get("pairs") or []
    for p in pairs:
        where = f"pairs.json ({p.get('id', '?') if isinstance(p, dict) else '?'})"
        if need(t, k_keys, p, "pair", where):
            need(t, k_keys, p["series"], "pair series", where)
            t.test(k_urls, bool(http_url(p["source_url"])), where, "pair has no http(s) source_url")
            t.test(k_keys, isinstance(p["points"], list) and bool(p["points"]), where, "pair has no points")
    for s in get("series.json", {}).get("series") or []:
        where = f"series.json ({s.get('key', '?') if isinstance(s, dict) else '?'})"
        if need(t, k_keys, s, "series", where):
            t.test(k_urls, bool(http_url(s["page_url"])), where, "series has no http(s) page_url")
            pts = s["points"] or []
            t.test(k_keys, all(isinstance(x, list) and len(x) == 2 and str(x[0])[:4] >= "2015" for x in pts), where, "a point is malformed or dated before 2015")
            t.test(k_count, s["latest"] == (pts[-1] if pts else None), where, "latest is not the last point")

    # ---- interviews
    iv_rows = get("interviews/index.json", {}).get("interviews") or []
    iv_files = {rel[11:-5]: data[rel] for rel in data if re.fullmatch(r"interviews/[^/]+\.json", rel) and rel != "interviews/index.json"}
    t.test(k_count, sorted(r.get("id", "") for r in iv_rows) == sorted(iv_files), "interviews/index.json", "the index does not list exactly the interview files")
    for r in iv_rows:
        where = f"interviews/index.json ({r.get('id', '?')})"
        if not need(t, k_keys, r, "interview row", where):
            continue
        iv = iv_files.get(r["id"])
        if not isinstance(iv, dict) or not need(t, k_keys, iv, "interview", f"interviews/{r['id']}.json"):
            continue
        rel = f"interviews/{r['id']}.json"
        check_interview(t, iv, rel, G, claim_ids=set(claims))
        sts = iv["statements"] or []
        verdicts = Counter(st["ai"].get("verdict") for st in sts if isinstance(st.get("ai"), dict))
        t.test(k_scale, all(v in schema.AI_VERDICTS for v in verdicts), rel, f"AI verdicts off the scale: {sorted(map(str, verdicts))}")
        want = {"statements": len(sts), "checked": sum(verdicts.values()),
                "matched": sum(1 for st in sts if st.get("matches")),
                "verdicts": {v: verdicts.get(v, 0) for v in schema.AI_VERDICTS}}
        t.test(k_count, {k: r[k] for k in want} == want, where, f"index says { {k: r[k] for k in want} }, the file holds {want}")
        t.test(k_future, (iv.get("date") or "") <= latest, rel, "dated after today")
        for sp in list(iv["speakers"] or []) + list(r["speakers"] or []) + [st for st in sts]:
            if sp.get("person_id") is not None:
                t.test(k_person, sp["person_id"] in person_ids, rel, f"person_id {sp['person_id']!r} is not in the people files")
        for st in sts:
            need(t, k_keys, st, "statement", f"{rel} statement {st.get('i', '?')}")
            if banned and isinstance(st.get("ai"), dict) and isinstance(st["ai"].get("why"), str):
                hit = banned.search(st["ai"]["why"])
                t.test(k_words, not hit, f"{rel} statement {st.get('i', '?')}", f"the AI reason uses a banned word: {hit[0]!r}" if hit else "")

    # ---- search index, summaries, reaction
    check_search(t, G, root / "search", set(claims), "search")
    if "summaries.json" in data:
        s = data["summaries.json"]
        if need(t, k_keys, s, "summaries", "summaries.json"):
            for section in ("people", "places", "governments"):
                for key, entry in (s[section] or {}).items():
                    if need(t, k_keys, entry, "summary", f"summaries.json {section} {key}") and banned:
                        hit = banned.search(str(entry["text"]))
                        t.test(k_words, not hit, f"summaries.json {section} {key}", f"the summary uses a banned word: {hit[0]!r}" if hit else "")
            t.test(k_person, all(k in person_ids for k in s["people"] or {}), "summaries.json", "a summary is for a person who is not in the people files")
    k_react = t.begin(G, "reaction.json holds only counts")
    if "reaction.json" in data:
        r = data["reaction.json"]
        empty = isinstance(r, dict) and set(r) == {"people", "interviews"} and not r["people"] and not r["interviews"]
        if empty:
            pass                                  # nothing collected yet: the file is there so pages do not ask in vain
        elif need(t, k_keys, r, "reaction", "reaction.json"):
            t.test(k_react, set(r) <= REACTION_TOP, "reaction.json", f"unexpected keys {sorted(set(r) - REACTION_TOP)}")
            t.test(k_person, all(k in person_ids for k in r["people"] or {}), "reaction.json", "an entry is for a person who is not in the people files")
            t.test(k_count, all(k in iv_files for k in r["interviews"] or {}), "reaction.json", "an entry is for an interview that is not in the data")
            seen = r.get("attention") or {}
            t.test(k_person, isinstance(seen, dict) and all(k in person_ids for k in seen), "reaction.json", "an attention entry is for a person who is not in the people files")
            for key, e in seen.items() if isinstance(seen, dict) else []:
                where = f"reaction.json attention {key}"
                good = isinstance(e, dict) and set(e) <= ATTENTION_ENTRY
                t.test(k_react, good, where, f"unexpected keys {sorted(set(e) - ATTENTION_ENTRY) if isinstance(e, dict) else e!r}: only totals may be stored")
                if good:
                    days_ok = all(isinstance(d, list) and len(d) == 2 and iso_date(d[0]) == d[0] and isinstance(d[1], int)
                                  and not isinstance(d[1], bool) and d[1] >= 0 for d in e.get("days") or [])
                    t.test(k_react, days_ok, where, "a days row is not [date, views]")
            for section in ("people", "interviews"):
                for key, entries in (r[section] or {}).items():
                    for e in entries if isinstance(entries, list) else [entries]:
                        where = f"reaction.json {section} {key}"
                        good = isinstance(e, dict) and set(e) <= REACTION_ENTRY
                        t.test(k_react, good, where, f"unexpected keys {sorted(set(e) - REACTION_ENTRY) if isinstance(e, dict) else e!r}: only totals may be stored")
                        if not good:
                            continue
                        days_ok = all(isinstance(d, list) and len(d) == 4 and iso_date(d[0]) == d[0]
                                      and all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in d[1:]) for d in e.get("days") or [])
                        t.test(k_react, days_ok, where, "a days row is not [date, positive, neutral, negative] counts")
                        t.test(k_react, e.get("too_few") in (None, True, False) and not (e.get("too_few") and e.get("days")),
                               where, "too_few must be true or false, and an entry marked too_few carries no daily counts")
                        t.test(k_react, isinstance(e.get("n"), int) and all(not e.get(f) or iso_date(e.get(f)) == e.get(f) for f in ("from", "to")),
                               where, "n is not a count, or from/to is not a date")

    # ---- meta.json
    meta = get("meta.json", {})
    if need(t, k_keys, meta, "meta", "meta.json"):
        need(t, k_keys, meta["counts"], "meta.counts", "meta.json counts")
        need(t, k_keys, meta["coverage"], "meta.coverage", "meta.json coverage")
        have = {"promises": len(promises), "claims": len(claims), "people": len(person_ids),
                "people_current": sum(1 for r in rows if r[8]), "interviews": len(iv_files), "pairs": len(pairs)}
        for name, n in have.items():
            t.test(k_count, (meta["counts"] or {}).get(name) == n, "meta.json", f"counts.{name} is {(meta['counts'] or {}).get(name)}, the files hold {n}")
        for tr in meta["trackers"] or []:
            if need(t, k_keys, tr, "tracker", f"meta.json tracker {tr.get('name', '?') if isinstance(tr, dict) else '?'}"):
                status_keys(tr["statuses"], f"meta.json tracker {tr['name']}")
                mine = Counter(p["rated_by"] for p in promises.values() if p["tracker"] == tr["name"])
                t.test(k_count, tr["rated_by"] == {k: mine.get(k, 0) for k in ("tracker", "ai", "none")} and tr["n"] == sum(mine.values()),
                       f"meta.json tracker {tr['name']}", f"says n {tr['n']} and rated_by {tr['rated_by']}; promises.json holds {dict(mine)}")
        for ch in meta["checkers"] or []:
            if need(t, k_keys, ch, "checker", f"meta.json checker {ch.get('name', '?') if isinstance(ch, dict) else '?'}"):
                rating_keys(ch["ratings"], f"meta.json checker {ch['name']}")
        t.test(k_count, sum(x.get("n", 0) for x in meta["trackers"] or []) == len(promises), "meta.json", "trackers do not add up to the number of promises")
        t.test(k_count, sum(x.get("n", 0) for x in meta["checkers"] or []) == len(claims), "meta.json", "checkers do not add up to the number of claims")
        gov_keys = set()
        for g in meta["governments"] or []:
            where = f"meta.json government {g.get('key', '?') if isinstance(g, dict) else '?'}"
            if need(t, k_keys, g, "government", where):
                gov_keys.add(g["key"])
                if g["leader_id"] is not None:
                    t.test(k_person, g["leader_id"] in person_ids, where, f"leader_id {g['leader_id']!r} is not in the people files")
        if "summaries.json" in data and isinstance(data["summaries.json"], dict):
            lost = sorted(set(data["summaries.json"].get("governments") or {}) - gov_keys)
            t.test(k_keys, not lost, "summaries.json", f"summaries for governments that are not in meta.json: {lost[:5]}")
        if strict:
            k = t.begin(G, "not a preview (strict)")
            t.test(k, meta["preview"] is False, "meta.json", "preview is true: this is invented test data and must not be published")
        elif meta["preview"]:
            t.notes.append("meta.preview is true: this is invented test data (fine for tests, refused with --strict)")
    if "status.json" in data:
        need(t, k_keys, data["status.json"], "status", "status.json")


# ---------------------------------------------------------------- command line

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check the ledger and the built site data before publishing.")
    ap.add_argument("--ledger", default=str(common.LEDGER), help="the ledger folder (default: ledger)")
    ap.add_argument("--data", default=str(common.DOCS_DATA), help="the built site data (default: docs/data)")
    ap.add_argument("--strict", action="store_true", help="also refuse preview data and anything carrying a preview marker")
    args = ap.parse_args(argv)

    t = Checks()
    for part, run in (("Ledger", lambda: check_ledger(t, Path(args.ledger))),
                      ("Ledger", lambda: check_ledger_markers(t, Path(args.ledger)) if args.strict else None),
                      ("Ledger", lambda: check_ai_ledger(t, Path(args.ledger)) if args.strict else None),
                      ("Site data", lambda: check_data(t, Path(args.data), args.strict))):
        try:
            run()
        except Exception as e:  # noqa: BLE001 - data too malformed to finish checking is itself a failure
            k = t.begin(part, "the checks ran to the end")
            t.fail(k, part, f"stopped on malformed data: {type(e).__name__}: {e}\n{traceback.format_exc()}")

    print()
    print(t.table())
    for note in t.notes:
        print(f"note: {note}")
    if t.failures:
        print(f"\nFAILED: {t.failures:,} problem(s). Nothing should be published until these are fixed.")
        return 1
    print(f"\nPASSED: {sum(t.checked.values()):,} checks, no problems{' (strict)' if args.strict else ''}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

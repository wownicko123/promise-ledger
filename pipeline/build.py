#!/usr/bin/env python3
"""Turn the ledger into the JSON files the pages read.

    python pipeline/build.py [--ledger ledger] [--out docs/data] [--preview] [--force] [--governments FILE]

The ledger (ledger/) is the permanent record. This step reads it, ties each claim and promise to a
person where the linker is sure who is meant, counts everything up and writes the files described
in pipeline/DATA.md under docs/data/. It never fetches anything and never changes the ledger.
It does not write status.json (the fetchers' run report); it only copies that report's sources
into meta.json. --governments is for tests/make_preview.py, which must not use real leaders' names.

Three promises this step keeps:
  * Nothing is guessed. A name the linker is not sure about stays unlinked; a place that cannot be
    matched exactly stays unmatched; a label that is not in labels.yml is reported, not mapped.
  * The same ledger always gives the same files. Lists are sorted, there are no timestamps except
    meta.generated (and copies of timestamps the sources gave), and a file is only rewritten when
    its content changed. So a rebuild with no ledger change touches meta.json and nothing else.
  * A broken run cannot wipe the site. If the new build has over 10% fewer claims, promises or people than
    the build already published, it stops with status 2 and writes nothing (unless --force).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
import unicodedata
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # lets tests and other scripts import this file

import yaml  # noqa: E402

import common  # noqa: E402
import corrections  # noqa: E402
import ledger as ledger_store  # noqa: E402
import schema  # noqa: E402
from common import clean, gen_suffix, iso_date, name_key, now_iso, read_json, read_jsonl, write_json  # noqa: E402
from link import Linker  # noqa: E402

# ---------------------------------------------------------------- fixed facts

# US states, the federal district and the territories: (postal code, FIPS code, name). Used only to
# recognise an area written as a name ("Texas") or a code ("TX"), and by tests/make_preview.py as a
# stand-in when ledger/places/us_states.json is not there yet. The site's own list of states always
# comes from the ledger file.
US_STATES = [
    ("AL", "01", "Alabama"), ("AK", "02", "Alaska"), ("AZ", "04", "Arizona"), ("AR", "05", "Arkansas"),
    ("CA", "06", "California"), ("CO", "08", "Colorado"), ("CT", "09", "Connecticut"), ("DE", "10", "Delaware"),
    ("DC", "11", "District of Columbia"), ("FL", "12", "Florida"), ("GA", "13", "Georgia"), ("HI", "15", "Hawaii"),
    ("ID", "16", "Idaho"), ("IL", "17", "Illinois"), ("IN", "18", "Indiana"), ("IA", "19", "Iowa"),
    ("KS", "20", "Kansas"), ("KY", "21", "Kentucky"), ("LA", "22", "Louisiana"), ("ME", "23", "Maine"),
    ("MD", "24", "Maryland"), ("MA", "25", "Massachusetts"), ("MI", "26", "Michigan"), ("MN", "27", "Minnesota"),
    ("MS", "28", "Mississippi"), ("MO", "29", "Missouri"), ("MT", "30", "Montana"), ("NE", "31", "Nebraska"),
    ("NV", "32", "Nevada"), ("NH", "33", "New Hampshire"), ("NJ", "34", "New Jersey"), ("NM", "35", "New Mexico"),
    ("NY", "36", "New York"), ("NC", "37", "North Carolina"), ("ND", "38", "North Dakota"), ("OH", "39", "Ohio"),
    ("OK", "40", "Oklahoma"), ("OR", "41", "Oregon"), ("PA", "42", "Pennsylvania"), ("RI", "44", "Rhode Island"),
    ("SC", "45", "South Carolina"), ("SD", "46", "South Dakota"), ("TN", "47", "Tennessee"), ("TX", "48", "Texas"),
    ("UT", "49", "Utah"), ("VT", "50", "Vermont"), ("VA", "51", "Virginia"), ("WA", "53", "Washington"),
    ("WV", "54", "West Virginia"), ("WI", "55", "Wisconsin"), ("WY", "56", "Wyoming"),
    ("AS", "60", "American Samoa"), ("GU", "66", "Guam"), ("MP", "69", "Northern Mariana Islands"),
    ("PR", "72", "Puerto Rico"), ("VI", "78", "U.S. Virgin Islands"),
]
UK_NATIONS = ["England", "Scotland", "Wales", "Northern Ireland"]

# Offices that belong to the whole country. Whoever holds one is not counted in a state's delegation,
# and what they say is not filed under the state they happen to come from.
NO_SEAT_BODIES = {"President", "Vice President", "US Cabinet"}

# Column and field orders, exactly as pipeline/DATA.md gives them.
PERSON_COLS = ["id", "name", "country", "level", "body", "party", "area", "district", "current", "claims", "promises", "shard"]
PERSON_FIELDS = ["id", "name", "sort", "country", "level", "body", "party", "party_name", "area", "area_name",
                 "district", "current", "start", "end", "roles", "ids", "links"]
CLAIM_FIELDS = ["id", "text", "speaker", "person_id", "said_on", "context", "rating", "rating_label", "checker",
                "checker_site", "url", "title", "reviewed_on", "country", "area", "topics"]
PROMISE_FIELDS = ["id", "title", "quote", "made_by", "person_id", "party", "gov", "government", "country", "area",
                  "level", "made_on", "source_made", "status", "status_label", "tracker", "url", "updated_on",
                  "topic", "first_seen", "rated_by", "tracker_url", "said_in", "deadline", "deadline_note"]
HISTORY_FIELDS = ["date", "status", "status_label", "title", "url", "kind"]
PROMISE_AI_FIELDS = ["status", "why", "evidence", "model", "run", "reviewed"]   # the AI block on a promise; `digest` stays in the ledger
# Bookkeeping the ledger keeps for itself. Any other field a ledger record carries that DATA.md does
# not list yet is passed through after the listed ones, so a new field reaches the pages without a change here.
CLAIM_LEDGER_ONLY = {"via", "first_seen", "last_seen", "retrieved"}
PROMISE_LEDGER_ONLY = {"via", "last_seen", "retrieved"}
RATED_BY = ["tracker", "ai", "none"]
PAIR_FIELDS = ["id", "country", "gov", "government", "party", "title", "quote", "speaker", "date_made", "source_url",
               "target_value", "target_unit", "target_direction", "deadline", "baseline_date", "series", "points",
               "note", "caveats", "tracker_url"]
PAIR_SERIES_FIELDS = ["source", "id", "url", "units", "frequency", "name"]
SERIES_FIELDS = ["key", "country", "geography", "name", "topic", "publisher", "page_url", "units", "frequency", "caveats", "confirmed"]
GOVERNMENT_FIELDS = ["key", "country", "label", "leader", "leader_id", "party", "start", "end", "note"]
# reaction.json may only ever hold totals. These are the only keys copied through.
REACTION_TOP = ["model", "updated", "min_sample", "caveat"]
REACTION_ENTRY = ["source", "query", "n", "from", "to", "days", "too_few"]
ATTENTION_ENTRY = ["source", "article", "days"]

SPEAKER_LIMIT = 400      # claims/index.json lists this many of the most-checked claimants
STATE_CLAIM_LIMIT = 50   # places/us/<ST>.json carries this many of the newest claims
SHRINK_LIMIT = 0.10      # the safety gate: stop if claims or promises fall by more than this share
FIRST_SERIES_YEAR = 2015  # series points start in 2015 at the earliest


# ---------------------------------------------------------------- small helpers

def dumps(data) -> str:
    """The exact text common.write_json writes, so we can tell whether a file would change."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"


def place_key(name: str) -> str:
    """A comparison key for a place name: no accents, case or punctuation, and "&" read as "and"."""
    s = unicodedata.normalize("NFKD", name or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", s.replace("&", " and ").lower()))


def site_of(url: str) -> str:
    """The host of a URL without "www.", e.g. "example.org"."""
    try:
        return (urllib.parse.urlsplit(url or "").hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def site_root(url: str) -> str:
    """The home page of the site a URL is on, e.g. "https://example.org/"."""
    try:
        u = urllib.parse.urlsplit(url or "")
    except ValueError:
        return ""
    return f"{u.scheme}://{u.netloc}/" if u.scheme in ("http", "https") and u.netloc else ""


def on_scale(counts, scale: list[str]) -> dict:
    """Counts as a plain dict in the scale's own order, leaving out zeros (anything off the scale goes last)."""
    out = {k: counts[k] for k in scale if counts.get(k)}
    for k in sorted(k for k in counts if k not in scale and counts[k]):
        out[str(k)] = counts[k]
    return out


def most_common(counter: Counter) -> str:
    """The most frequent value; a tie goes to the one that sorts first, so the answer never wobbles."""
    return min(counter, key=lambda k: (-counter[k], k)) if counter else ""


def newest_first(records: list[dict], date_of) -> list[dict]:
    """Newest first; records with the same date (or none) are ordered by id so the order is stable."""
    return sorted(sorted(records, key=lambda r: r["id"]), key=date_of, reverse=True)


# ---------------------------------------------------------------- topics

_WORD = re.compile(r"[a-z0-9]+")


class Topics:
    """The topic list from config/topics.yml and the whole-word keyword matcher."""

    def __init__(self, path: Path):
        raw = (yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None) or {}
        self.names: list[str] = []
        self.phrases: dict[str, list[int]] = defaultdict(list)   # "cost of living" -> topics it points to
        self.longest = 1
        for entry in raw.get("topics") or []:
            name = clean(entry.get("name"))
            if not name or name in self.names:
                continue
            self.names.append(name)
            for kw in entry.get("keywords") or []:
                words = _WORD.findall(str(kw).lower())
                if words:
                    self.phrases[" ".join(words)].append(len(self.names) - 1)
                    self.longest = max(self.longest, len(words))
        self.fallback = "Other"

    def match(self, *texts: str, limit: int = 3) -> list[str]:
        """Topics whose keywords appear as whole words or phrases; the best `limit`, or ["Other"]."""
        found: dict[int, set] = defaultdict(set)
        for text in texts:
            words = _WORD.findall((text or "").lower())
            for size in range(1, self.longest + 1):
                for i in range(len(words) - size + 1):
                    phrase = " ".join(words[i:i + size])
                    for topic in self.phrases.get(phrase, ()):
                        found[topic].add(phrase)
        best = sorted(found, key=lambda t: (-len(found[t]), t))[:limit]
        return [self.names[t] for t in best] or [self.fallback]


# ---------------------------------------------------------------- places

class Areas:
    """Recognises a US state or UK nation however a source wrote it. Anything else is not a place we map."""

    def __init__(self, states: list[dict]):
        self.state_name: dict[str, str] = {code: name for code, _f, name in US_STATES}
        for s in states:
            if s.get("code"):
                self.state_name[s["code"]] = s.get("name", "")
        self._us = {place_key(name): code for code, name in self.state_name.items() if name}
        if "DC" in self.state_name:
            self._us.update({"washington dc": "DC", "washington d c": "DC", "d c": "DC"})
        self._uk = {place_key(n): n for n in UK_NATIONS}

    def tidy(self, country: str, area: str) -> str:
        """The state code or nation name the text means, or "" when it names neither."""
        a = (area or "").strip()
        if not a:
            return ""
        if country == "US":
            return a if a in self.state_name else self._us.get(place_key(a), "")
        if country == "UK":
            return self._uk.get(place_key(a), "")
        return ""

    def of_person(self, p: dict, on: str = "") -> str:
        """The state or nation a person sat for on a date (or in their latest seat if no role covers the date).

        Presidents, Vice Presidents and Cabinet members represent the whole country, so they give no area:
        otherwise everything a President said would be filed under one state. A role with no area of its own
        (a ministerial office, a seat in the Lords) is passed over in favour of the seat held with it.
        A date that is only a month (YYYY-MM) counts as the start of that month.
        """
        held = [r for r in p.get("roles") or [] if on and (r.get("start") or "0000") <= on <= (r.get("end") or "9999")]
        if held:
            if any(r.get("body") in NO_SEAT_BODIES for r in held):
                return ""
            seats = [r.get("area") for r in held if r.get("area")]      # roles are oldest first: the last is the latest
            return self.tidy(p.get("country", ""), seats[-1]) if seats else ""
        return "" if p.get("body") in NO_SEAT_BODIES else self.tidy(p.get("country", ""), p.get("area") or "")


def load_places(root: Path) -> tuple[list[dict], dict[str, list[dict]], list[dict]]:
    """States, counties grouped by state code, and UK constituencies, from ledger/places (any may be missing)."""
    states = read_json(root / "places" / "us_states.json", []) or []
    states = [s for s in states if re.fullmatch(r"[A-Z]{2}", str(s.get("code", "")))]   # kept in the file's own order
    code_of_fips = {str(s.get("fips", "")): s["code"] for s in states}
    counties: dict[str, list[dict]] = defaultdict(list)
    for c in read_jsonl(root / "places" / "us_counties.jsonl"):
        st = str(c.get("state") or "")
        st = code_of_fips.get(st, st) or code_of_fips.get(str(c.get("fips", ""))[:2], "")
        counties[st].append(c)
    for rows in counties.values():
        rows.sort(key=lambda c: str(c.get("fips", "")))
    seats = sorted(read_jsonl(root / "places" / "uk_constituencies.jsonl"),
                   key=lambda c: (place_key(c.get("name", "")), str(c.get("gss", ""))))
    return states, counties, seats


# ---------------------------------------------------------------- loading

def load_people(root: Path) -> tuple[list[dict], dict[str, str], list[str], list[str]]:
    """Everyone in ledger/people, the shard each is filed in, the shard names, and any id seen twice."""
    people, shard_of, shards, twice = [], {}, [], []
    for f in sorted((root / "people").glob("*.jsonl")):
        shards.append(f.stem)
        for p in read_jsonl(f):
            if p.get("id") in shard_of:
                twice.append(p["id"])            # keep the first copy; validate.py fails on this
                continue
            shard_of[p["id"]] = f.stem
            people.append(p)
    return people, shard_of, shards, twice


def load_governments(path: Path) -> list[dict]:
    """config/governments.yml as a list of plain dicts with text dates (YAML may hand back date objects)."""
    raw = (yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None) or []
    if isinstance(raw, dict):
        raw = raw.get("governments") or []
    out = []
    for g in raw:
        if not isinstance(g, dict) or not g.get("key"):
            continue
        out.append({"key": str(g["key"]), "country": str(g.get("country") or ""), "label": clean(g.get("label")),
                    "leader": clean(g.get("leader")), "party": str(g.get("party") or ""),
                    "start": iso_date(g.get("start")), "end": iso_date(g.get("end")), "note": clean(g.get("note"))})
    return out


def load_record_summaries(root: Path) -> dict[str, str]:
    """AI summaries of single promises and claims: {id: text}. A later line replaces an earlier one."""
    out = {}
    for r in read_jsonl(root / "ai" / "record_summaries.jsonl"):
        text = clean(r.get("summary"), schema.LIMITS["summary"])
        if r.get("id") and text:
            out[r["id"]] = text
    return out


# ---------------------------------------------------------------- the build

class Build:
    """One run. `prepare()` works everything out in memory; `write()` is the only part that touches disk."""

    def __init__(self, ledger: Path, out: Path, preview: bool = False, governments: Path | None = None,
                 topics: Path | None = None, aliases: dict | None = None):
        self.ledger, self.out, self.preview = Path(ledger), Path(out), preview
        self.governments_path = Path(governments) if governments else common.CONFIG / "governments.yml"
        self.topics_path = Path(topics) if topics else common.CONFIG / "topics.yml"
        self.aliases = aliases               # None means "read config/aliases.yml", as the linker does
        self.files: dict[str, object] = {}   # path under the output folder -> data to write as JSON
        self.copies: dict[str, bytes] = {}   # path under the output folder -> bytes to copy as they are
        self.notes: list[str] = []           # things the person running the build should see
        self.stale_ai: Counter = Counter()   # AI text left out because the records it was written from have changed
        self.stats: dict[str, object] = {}

    # ---- step 1: read

    def prepare(self) -> "Build":
        root = self.ledger
        self.people, self.shard_of, self.shards, twice = load_people(root)
        if twice:
            self.notes.append(f"{len(twice)} person id(s) appear in more than one line; kept the first: {', '.join(twice[:5])}")
        self.by_id = {p["id"]: p for p in self.people}
        self.linker = Linker(self.people, self.aliases)
        self.states, self.counties, self.seats = load_places(root)
        self.areas = Areas(self.states)
        self.topics = Topics(self.topics_path)
        self.governments = load_governments(self.governments_path)
        self.gov_by_key = {g["key"]: g for g in self.governments}
        self.summaries = load_record_summaries(root)

        self._claims()
        self._promises()
        self._corrections()
        self._people()
        self._places_us()
        self._places_uk()
        self._interviews()
        self._series_and_pairs()
        self._ai_and_reaction()
        self._search()
        self._meta()
        return self

    # ---- step 2: claims

    def _not_withdrawn(self, records: dict, what: str) -> dict:
        """Leave out records the owner has withdrawn (config/withdrawn.yml). The ledger never deletes, so a record
        that was wrong (a mistyped source, a promise that should not have been added) is taken off the site here."""
        if not hasattr(self, "_withdrawn"):
            self._withdrawn = common.withdrawn()
        gone = [i for i in records if i in self._withdrawn]
        if gone:
            self.notes.append(f"{len(gone)} withdrawn {what} record(s) left out: {', '.join(sorted(gone)[:10])}")
        return {i: r for i, r in records.items() if i not in self._withdrawn}

    def _claims(self) -> None:
        raw = self._not_withdrawn(ledger_store.load_claims(self.ledger), "fact-check")
        self.claims: dict[str, dict] = {}            # id -> record as published
        self.claim_date: dict[str, str] = {}         # id -> reviewed_on (a day, or YYYY-MM), else said_on (may be "")
        self.claim_place: dict[str, tuple] = {}      # id -> (country, area) where the claim is tied to a place
        self.claims_of: dict[str, list[str]] = defaultdict(list)   # person id -> claim ids
        by_year: dict[int, list[dict]] = defaultdict(list)
        month, checker_year, topic_year, by_area = Counter(), Counter(), Counter(), Counter()
        self.unlinked = Counter()
        self.unknown_ratings = Counter()
        undated = no_month = 0
        known = {}

        for cid in sorted(raw):
            src = raw[cid]
            country = src.get("country", "")
            own_area = self.areas.tidy(country, src.get("area", ""))
            said = src.get("said_on", "") or ""
            reviewed = src.get("reviewed_on", "") or ""
            pid = src.get("person_id")
            if pid not in self.by_id:      # the ledger leaves this empty; a hand-set id is kept only if it is real
                pid = self.linker.match_claim({**src, "area": own_area or src.get("area", "")})
            if pid:                        # a claim belongs to the country of the politician who made it, whoever checked it
                country = self.by_id[pid].get("country") or country
            filed = reviewed or said or src.get("first_seen", "") or ""
            if not re.match(r"^\d{4}", filed):
                undated += 1               # nothing says when: it cannot be filed under a year
                continue
            year = int(filed[:4])
            rec = {k: src.get(k, "") for k in CLAIM_FIELDS}
            rec["person_id"] = pid
            rec["country"] = country
            rec["area"] = own_area or src.get("area", "") or ""
            rec["checker_site"] = src.get("checker_site") or site_of(src.get("url", ""))
            rec["topics"] = list(src.get("topics") or []) or self.topics.match(src.get("text", ""), src.get("title", ""))
            rec.update({k: src[k] for k in sorted(src) if k not in rec and k not in CLAIM_LEDGER_ONLY})
            if cid in self.summaries:
                rec["summary"] = self.summaries[cid]
            self.claims[cid] = rec
            by_year[year].append(rec)
            date = reviewed or said
            self.claim_date[cid] = date

            # where the claim belongs on the map: its own area, else where its speaker sat at the time
            place = (country, own_area) if own_area else None
            if pid:
                self.claims_of[pid].append(cid)
                person = self.by_id[pid]
                if not place:
                    a = self.areas.of_person(person, date)
                    place = (person.get("country", ""), a) if a else None
            elif rec["speaker"]:
                self.unlinked[rec["speaker"]] += 1
            if place:
                self.claim_place[cid] = place
                by_area[(place[0], place[1], rec["rating"])] += 1

            if date:
                month[(date[:7], country, rec["rating"])] += 1
            else:
                no_month += 1
            checker_year[(rec["checker"], year, rec["rating"])] += 1
            for t in rec["topics"]:
                topic_year[(t, year, country, rec["rating"])] += 1
            label = rec["rating_label"]
            if label not in known:
                known[label] = schema.known_label(label, "rating")
            if not known[label]:
                self.unknown_ratings[label or "(no label given)"] += 1

        rank = {r: i for i, r in enumerate(schema.RATINGS)}
        years = sorted(by_year)
        index = {
            "years": years,
            "files": {str(y): {"n": len(by_year[y])} for y in years},
            "by_month": [{"m": m, "country": c, "rating": r, "n": n}
                         for (m, c, r), n in sorted(month.items(), key=lambda kv: (kv[0][0], kv[0][1], rank.get(kv[0][2], 99), kv[0][2]))],
            "by_checker_year": [{"checker": ch, "year": y, "rating": r, "n": n}
                                for (ch, y, r), n in sorted(checker_year.items(), key=lambda kv: (kv[0][0], kv[0][1], rank.get(kv[0][2], 99), kv[0][2]))],
            "by_topic_year": [{"topic": t, "year": y, "country": c, "rating": r, "n": n}
                              for (t, y, c, r), n in sorted(topic_year.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], rank.get(kv[0][3], 99), kv[0][3]))],
            "by_area": [{"country": c, "area": a, "rating": r, "n": n}
                        for (c, a, r), n in sorted(by_area.items(), key=lambda kv: (kv[0][0], kv[0][1], rank.get(kv[0][2], 99), kv[0][2]))],
            "speakers": self._speakers(),
        }
        self.files["claims/index.json"] = index
        for y in years:
            rows = newest_first(by_year[y], lambda r: self.claim_date[r["id"]])
            self.files[f"claims/{y}.json"] = {"year": y, "claims": rows}
        if undated:
            self.notes.append(f"{undated} claim(s) have no review date, statement date or first-seen date and were left out")
        if no_month:
            self.notes.append(f"{no_month} claim(s) have no review or statement date: filed by the year first seen, not in by_month")
        self.stats["claims_linked"] = sum(len(v) for v in self.claims_of.values())

    def _speakers(self) -> list[dict]:
        """The most-checked claimants. A linked person is one row; other names are grouped as printed, per country."""
        groups: dict[tuple, dict] = {}
        for cid, c in self.claims.items():
            if c["person_id"]:
                key = ("person", c["person_id"])
            elif c["speaker"]:
                key = ("other", c["country"], c["speaker"].casefold())
            else:
                continue                  # nobody named: not a claimant
            g = groups.setdefault(key, {"names": Counter(), "ratings": Counter(), "dates": []})
            g["names"][c["speaker"]] += 1
            g["ratings"][c["rating"]] += 1
            if self.claim_date[cid]:
                g["dates"].append(self.claim_date[cid])
        rows = []
        for key, g in groups.items():
            if key[0] == "person":
                p = self.by_id[key[1]]
                row = {"speaker": p.get("name", ""), "person_id": p["id"], "kind": "person",
                       "country": p.get("country", ""), "party": p.get("party", "")}
            else:
                row = {"speaker": most_common(g["names"]), "person_id": None, "kind": "other", "country": key[1], "party": ""}
            row.update({"n": sum(g["ratings"].values()), "ratings": on_scale(g["ratings"], schema.RATINGS),
                        "first": min(g["dates"], default=""), "last": max(g["dates"], default="")})
            rows.append(row)
        rows.sort(key=lambda r: (-r["n"], r["speaker"].casefold(), r["country"], r["person_id"] or ""))
        return rows[:SPEAKER_LIMIT]

    # ---- step 3: promises

    def _promises(self) -> None:
        raw = self._not_withdrawn(ledger_store.load_promises(self.ledger), "promise")
        history = ledger_store.load_promise_history(self.ledger)
        assessed = read_json(self.ledger / "ai" / "promise_assessments.json", {}) or {}
        self.promises: dict[str, dict] = {}
        self.promises_of: dict[str, list[str]] = defaultdict(list)   # person id -> promise ids
        self.promise_place: dict[str, tuple] = {}                    # id -> (country, area)
        self.unknown_statuses = Counter()
        import ai_queue
        terms = ai_queue.Terms(self.governments_path)
        order = sorted(raw.values(), key=lambda r: (r.get("country", ""), r.get("tracker", ""), r.get("title", ""), r["id"]))
        for src in order:
            pid_ = src["id"]
            country = src.get("country", "")
            own_area = self.areas.tidy(country, src.get("area", ""))
            gov = self.gov_by_key.get(src.get("gov") or "")
            person = src.get("person_id")
            if person not in self.by_id:
                # when the promise is undated, the start of its government says roughly when it was made
                when = src.get("made_on") or (gov["start"] if gov else "")
                person = self.linker.match(src.get("made_by", ""), country, own_area or src.get("area", ""), when)
            rec = {k: src.get(k, "") for k in PROMISE_FIELDS}
            rec["person_id"] = person
            rec["gov"] = src.get("gov") or ""
            # a governor's, a devolved government's or a mayor's promise names its office itself: "Governor of Texas, Greg Abbott"
            rec["government"] = gov["label"] if gov else clean(src.get("government"))
            rec["party"] = src.get("party") or (gov["party"] if gov else "")
            rec["area"] = own_area or src.get("area", "") or ""
            rec["topic"] = src.get("topic") or self.topics.match(src.get("title", ""), src.get("quote", ""), limit=1)[0]
            rec["tracker_url"] = src.get("tracker_url") or ""
            rec["deadline_note"] = src.get("deadline_note") or ""
            # No date of its own: once its term or its Parliament has ended, that day is the deadline, and the note says which.
            # A tracker's promise keeps what the tracker says about it.
            rec["deadline"] = iso_date(src.get("deadline")) or ""
            if not rec["deadline"] and src.get("tracker") == ai_queue.REGISTER:
                rec["deadline"], basis = ai_queue.due(src, terms)
                rec["deadline_note"] = basis or rec["deadline_note"]
            rec.update({k: src[k] for k in sorted(src) if k not in rec and k not in PROMISE_LEDGER_ONLY})

            # Who gave the rating is always explicit. A tracker's own label wins: an AI assessment is
            # shown beside it but never replaces it. With no tracker label, the status is the AI's if
            # there is an assessment, and "not-rated" if there is none.
            ai = assessed.get(pid_) if isinstance(assessed.get(pid_), dict) else None
            if ai and ai.get("digest") != self._promise_digests().get(pid_):
                # The promise or its figures changed after this was assessed: an out-of-date AI status is
                # not published. ai_queue.py lists the promise again.
                ai = None
                self.stale_ai["promise assessment(s)" if pid_ in self._promise_digests() else "AI assessment(s) of promises outside the ledger's own register"] += 1
            rec["status_label"] = src.get("status_label") or ""
            if rec["status_label"]:
                rec["rated_by"], rec["status"] = "tracker", src.get("status", "")
            elif ai:
                rec["rated_by"], rec["status"] = "ai", ai.get("status")
            else:
                rec["rated_by"], rec["status"] = "none", "not-rated"

            steps = sorted(history.get(pid_, []), key=lambda h: (h.get("date", ""), h.get("kind") != "first-seen", h.get("kind", ""), h.get("status_label", ""), h.get("url", "")))
            rec["history"] = [{k: h.get(k, "") for k in HISTORY_FIELDS} for h in steps]
            if ai:
                rec["ai"] = {k: ai.get(k) for k in PROMISE_AI_FIELDS}
                rec["ai"].update({k: ai[k] for k in sorted(ai) if k not in rec["ai"] and k != "digest"})
            if pid_ in self.summaries:
                rec["summary"] = self.summaries[pid_]
            self.promises[pid_] = rec

            if person:
                self.promises_of[person].append(pid_)
            # a promise belongs to a place when it names one; a state or local promise with no place
            # named belongs where the person who made it sits. A national promise belongs to no one place.
            if own_area:
                self.promise_place[pid_] = (country, own_area)
            elif person and src.get("level") in ("state", "devolved", "local"):
                a = self.areas.of_person(self.by_id[person], src.get("made_on", ""))
                if a:
                    self.promise_place[pid_] = (self.by_id[person].get("country", ""), a)
            if rec["status_label"] and not schema.known_label(rec["status_label"], "status"):
                self.unknown_statuses[rec["status_label"]] += 1
        orphans = sorted(set(history) - set(raw))
        if orphans:
            self.notes.append(f"{len(orphans)} promise id(s) in promise_history.jsonl are not in promises.jsonl: {', '.join(orphans[:5])}")
        loose = sorted(set(assessed) - set(raw))
        if loose:
            self.notes.append(f"{len(loose)} AI assessment(s) are for a promise that is not in promises.jsonl and were left out: {', '.join(loose[:5])}")
        self.files["promises.json"] = {"promises": list(self.promises.values())}
        self.stats["promises_linked"] = sum(len(v) for v in self.promises_of.values())
        self.stats["rated_by"] = Counter(p["rated_by"] for p in self.promises.values())

    # ---- the House of Commons' own record of corrections (corrections.py)

    def _corrections(self) -> None:
        """corrections.json, always there, and a file for each person who has any."""
        files, self.corrections_of = corrections.site_files(self.ledger, self.by_id, lambda r: self._not_withdrawn(r, "correction"))
        self.files.update(files)

    # ---- step 4: people

    def _counts(self, pid: str) -> tuple[dict, dict]:
        ratings = Counter(self.claims[c]["rating"] for c in self.claims_of.get(pid, ()))
        statuses = Counter(self.promises[p]["status"] for p in self.promises_of.get(pid, ()))
        return ({"n": sum(ratings.values()), "ratings": on_scale(ratings, schema.RATINGS)},
                {"n": sum(statuses.values()), "statuses": on_scale(statuses, schema.STATUSES)})

    def _row(self, p: dict) -> list:
        c, pr = self._counts(p["id"])
        return [p["id"], p.get("name", ""), p.get("country", ""), p.get("level", ""), p.get("body", ""), p.get("party", ""),
                p.get("area", ""), p.get("district", ""), 1 if p.get("current") else 0, c["n"], pr["n"], self.shard_of[p["id"]]]

    def _also_listed(self) -> dict[str, list[dict]]:
        """People the roster lists twice because they moved from one office to another (a congressman who became governor).

        The sources keep federal and state office-holders apart, so one person can have two records. They are not
        merged, because the same name, state and party can also be a father and son or two strangers. A link from one
        page to the other is given only when the terms do not overlap and one follows the other closely.
        """
        # by every form of the name the roster records: "Kristi L. Noem" is also "Kristi Noem"
        groups: dict[tuple, dict[str, dict]] = defaultdict(dict)
        for p in self.people:
            for n in [p.get("name", "")] + list(p.get("aliases") or []):
                key = name_key(n)
                if len(key.split()) >= 2 and len(key.split()[0]) > 1:        # "D. Linthicum" is both a husband and a wife
                    groups[(p.get("country"), key, gen_suffix(n))][p["id"]] = p

        def widely_known(p):
            return p.get("level") == "national" or p.get("body") == "Governor"

        def terms(p):
            return [(r.get("start") or "0000-00-00", r.get("end") or "9999-99-99") for r in p.get("roles") or []]

        def day(s):
            try:
                return dt.date.fromisoformat(s)
            except ValueError:
                return dt.date.min if s < "1900" else dt.date.max

        def follows(a, b):
            """Every pair of terms apart (62 days of overlap allowed for a handover), and the nearest two at most two years apart."""
            gaps = []
            for s1, e1 in terms(a):
                for s2, e2 in terms(b):
                    first, second = ((s1, e1), (s2, e2)) if (e1, s1) <= (e2, s2) else ((s2, e2), (s1, e1))
                    end, start = day(first[1]), day(second[0])
                    if start == dt.date.min or end == dt.date.max:
                        return False                       # one term has no known limit: cannot tell them apart
                    gaps.append((start - end).days)
            return bool(gaps) and min(gaps) >= -62 and min(gaps) <= 731

        def areas(p):
            return {r.get("area") for r in p.get("roles") or [] if r.get("area")} | ({p["area"]} if p.get("area") else set())

        out: dict[str, list[dict]] = defaultdict(list)
        seen: set[tuple] = set()
        for group in groups.values():
            if len(group) < 2:
                continue
            for a in group.values():
                for b in group.values():
                    if a["id"] == b["id"] or (a["id"], b["id"]) in seen or not (areas(a) & areas(b)):
                        continue
                    if not (widely_known(a) or widely_known(b)):              # two state seats can be a father's and then his son's
                        continue
                    seen.add((a["id"], b["id"]))
                    if a.get("party") and b.get("party") and a["party"] != b["party"]:
                        continue
                    if follows(a, b):
                        last = max(b["roles"], key=lambda r: (r.get("end") or "9999", r.get("start") or ""))
                        out[a["id"]].append({"id": b["id"], "body": b.get("body", ""), "area": b.get("area", ""), "area_name": b.get("area_name", ""),
                                             "start": min((r.get("start") or "" for r in b["roles"]), default=""), "end": last.get("end") or "",
                                             "current": bool(b.get("current"))})
        return out

    def _people(self) -> None:
        also = self._also_listed()
        blank = {"current": False, "roles": [], "links": [], "ids": {}}
        ordered = sorted(self.people, key=lambda p: (self.shard_of[p["id"]], (p.get("sort") or p.get("name") or "").casefold(), p["id"]))
        self.files["people/index.json"] = {"cols": PERSON_COLS, "rows": [self._row(p) for p in ordered]}
        by_shard: dict[str, list[dict]] = {s: [] for s in self.shards}
        for p in ordered:
            rec = {k: p.get(k, blank.get(k, "")) for k in PERSON_FIELDS}
            rec["sort"] = p.get("sort") or p.get("name", "")
            rec["current"] = bool(p.get("current"))
            rec["claims"], rec["promises"] = self._counts(p["id"])
            for k in sorted(p):                      # anything extra the roster carries, except the alias list
                if k not in rec and k != "aliases":
                    rec[k] = p[k]
            if also.get(p["id"]):
                rec["also"] = sorted(also[p["id"]], key=lambda x: (x["start"], x["id"]))
            if self.corrections_of[p["id"]]:
                rec["corrections"] = {"n": self.corrections_of[p["id"]]}
            by_shard[self.shard_of[p["id"]]].append(rec)
            if self.claims_of.get(p["id"]) or self.promises_of.get(p["id"]):
                mine = newest_first([self.claims[c] for c in self.claims_of.get(p["id"], ())], lambda r: self.claim_date[r["id"]])
                self.files[f"people/records/{p['id'].replace(':', '-')}.json"] = {
                    "id": p["id"], "claims": mine, "promises": list(self.promises_of.get(p["id"], ()))}
        for shard, rows in by_shard.items():
            self.files[f"people/{shard}.json"] = {"shard": shard, "people": rows}

    # ---- step 5: places

    @staticmethod
    def _by_party(people: list[dict]) -> dict:
        n = Counter(p.get("party") or "Oth" for p in people)
        return {k: n[k] for k in sorted(n, key=lambda k: (-n[k], k))}

    def _place_totals(self, country: str) -> tuple[dict, dict]:
        """Claims and promises tied to each area of a country: {area: Counter of ratings / statuses}."""
        ratings: dict[str, Counter] = defaultdict(Counter)
        statuses: dict[str, Counter] = defaultdict(Counter)
        for cid, (c, a) in self.claim_place.items():
            if c == country:
                ratings[a][self.claims[cid]["rating"]] += 1
        for pid, (c, a) in self.promise_place.items():
            if c == country:
                statuses[a][self.promises[pid]["status"]] += 1
        return ratings, statuses

    def _places_us(self) -> None:
        ratings, statuses = self._place_totals("US")
        here: dict[str, list[dict]] = defaultdict(list)       # state code -> people who sit for it
        for p in self.people:
            if p.get("country") == "US" and p.get("area") and p.get("body") not in NO_SEAT_BODIES:
                here[p["area"]].append(p)
        claims_in: dict[str, list[dict]] = defaultdict(list)
        for cid, (c, a) in self.claim_place.items():
            if c == "US":
                claims_in[a].append(self.claims[cid])
        promises_in: dict[str, list[str]] = defaultdict(list)
        for pid in self.promises:                              # keeps the order of promises.json
            if self.promise_place.get(pid, ("", ""))[0] == "US":
                promises_in[self.promise_place[pid][1]].append(pid)

        level_rank = {"national": 0, "state": 1, "local": 2}
        out = []
        for s in self.states:
            code = s["code"]
            sitting = [p for p in here.get(code, []) if p.get("current")]
            federal = [p for p in sitting if p.get("level") == "national"]
            state = [p for p in sitting if p.get("level") == "state"]
            governors = [p for p in state if p.get("body") == "Governor"]
            obj = {"code": code, "fips": str(s.get("fips", "")), "name": s.get("name", "")}
            if len(governors) == 1:
                g = governors[0]
                obj["governor"] = {"id": g["id"], "name": g.get("name", ""), "party": g.get("party", "")}
            elif len(governors) > 1:
                self.notes.append(f"{code}: {len(governors)} people are marked as the current Governor; none shown")
            obj["people"] = {"federal": len(federal), "state": len(state), "by_party": self._by_party(federal + state)}
            obj["claims"] = {"n": sum(ratings[code].values()), "ratings": on_scale(ratings[code], schema.RATINGS)}
            obj["promises"] = {"n": sum(statuses[code].values()), "statuses": on_scale(statuses[code], schema.STATUSES)}
            obj["counties"] = len(self.counties.get(code, []))
            out.append(obj)

            rows = sorted(here.get(code, []), key=lambda p: (0 if p.get("current") else 1, level_rank.get(p.get("level"), 3),
                                                              p.get("body", ""), (p.get("sort") or p.get("name") or "").casefold(), p["id"]))
            counties = [{k: c[k] for k in ("fips", "name", "cds", "sldu", "sldl", "pres") if k in c and c[k] is not None}
                        for c in self.counties.get(code, [])]
            newest = newest_first(claims_in.get(code, []), lambda r: self.claim_date[r["id"]])[:STATE_CLAIM_LIMIT]
            self.files[f"places/us/{code}.json"] = {
                "state": obj, "people": {"cols": PERSON_COLS, "rows": [self._row(p) for p in rows]},
                "counties": counties, "claims": newest, "promises": promises_in.get(code, [])}
        self.files["places/us.json"] = {"states": out}
        stray = sorted(set(self.counties) - {s["code"] for s in self.states})
        if stray:
            self.notes.append(f"counties filed under states that are not in us_states.json: {', '.join(repr(x) for x in stray[:8])}")

    def _places_uk(self) -> None:
        ratings, statuses = self._place_totals("UK")
        promises_in: dict[str, list[str]] = defaultdict(list)
        for pid in self.promises:                              # keeps the order of promises.json
            country, area = self.promise_place.get(pid, ("", ""))
            if country == "UK":
                promises_in[area].append(pid)
        nations = []
        for name in UK_NATIONS:
            sitting = [p for p in self.people if p.get("country") == "UK" and p.get("current") and p.get("area") == name]
            commons = [p for p in sitting if p.get("body") == "House of Commons"]
            lords = [p for p in sitting if p.get("body") == "House of Lords"]
            devolved = [p for p in sitting if p.get("level") == "devolved"]
            nations.append({
                "name": name,
                "people": {"commons": len(commons), "lords": len(lords), "devolved": len(devolved),
                           "by_party": self._by_party(commons + lords + devolved)},
                "claims": {"n": sum(ratings[name].values()), "ratings": on_scale(ratings[name], schema.RATINGS)},
                "promises": {"n": sum(statuses[name].values()), "statuses": on_scale(statuses[name], schema.STATUSES)},
                **({"promise_ids": promises_in[name]} if promises_in.get(name) else {})})

        region_n = Counter((c.get("nation", ""), c.get("region", "")) for c in self.seats if c.get("region"))
        nation_rank = {n: i for i, n in enumerate(UK_NATIONS)}
        regions = [{"name": region, "nation": nation, "constituencies": n}
                   for (nation, region), n in sorted(region_n.items(), key=lambda kv: (nation_rank.get(kv[0][0], 9), kv[0][1]))]

        # The sitting MP for a seat: the constituency name must be the same once case, accents and
        # punctuation are set aside. A near miss is not a match, and a seat two MPs claim gets neither.
        mps: dict[str, list[dict]] = defaultdict(list)
        for p in self.people:
            if p.get("country") == "UK" and p.get("current") and p.get("body") == "House of Commons" and p.get("district"):
                mps[place_key(p["district"])].append(p)
        seats, matched, used = [], 0, set()
        for c in self.seats:
            key = place_key(c.get("name", ""))
            row = {"gss": c.get("gss", ""), "name": c.get("name", ""), "nation": c.get("nation", ""), "region": c.get("region", "")}
            found = mps.get(key, [])
            n = 0
            if len(found) == 1:
                mp = found[0]
                row["mp"] = {"id": mp["id"], "name": mp.get("name", ""), "party": mp.get("party", "")}
                n = len(self.claims_of.get(mp["id"], ()))
                matched += 1
                used.add(key)
            row["claims"] = n
            seats.append(row)
        self.files["places/uk.json"] = {"nations": nations, "regions": regions, "constituencies": seats}
        unplaced = sorted(p.get("district", "") for k, v in mps.items() if k not in used for p in v)
        self.stats["seats"] = (matched, len(self.seats), sum(len(v) for v in mps.values()))
        self.stats["seats_unmatched"] = [c["name"] for c in seats if "mp" not in c][:8]
        self.stats["mps_unplaced"] = unplaced[:8]

    # ---- step 6: interviews

    def _who(self, name: str, country: str, date: str) -> str | None:
        """Link a speaker in an interview. With no country given, both are tried and must not disagree."""
        if country in schema.COUNTRIES:
            return self.linker.match(name, country, "", date)
        found = {self.linker.match(name, c, "", date) for c in schema.COUNTRIES} - {None}
        return found.pop() if len(found) == 1 else None

    def _promise_digests(self) -> dict:
        """The digest each register promise's assessment must carry to be current (from ai_queue.py, which made it)."""
        if not hasattr(self, "_digests"):
            import ai_queue
            self._digests = {it["id"]: it["digest"] for it in ai_queue.promise_items(self.ledger)}
        return self._digests

    def _interviews(self) -> None:
        """Ties each speaker to a person id, and re-reads every matched fact-check from the ledger.

        A fact-checker can change a rating after an interview was checked. Each match is shown with the
        rating the ledger holds now, and a finding that no longer agrees with what it rested on is
        published as "no-evidence" with a note, until the AI pass has looked at it again.
        """
        import ai_apply
        self.interviews: dict[str, dict] = {}
        index = []
        gone = moved = 0
        for f in sorted((self.ledger / "interviews").glob("*.json")):
            src = read_json(f)
            if not isinstance(src, dict) or not re.fullmatch(r"[A-Za-z0-9_.-]+", str(src.get("id", ""))):
                self.notes.append(f"interview file {f.name} is unreadable or has no usable id: left out")
                continue
            date, country = iso_date(src.get("date")), src.get("country", "")
            seen: dict[str, str | None] = {}

            def who(name, given, date=date, country=country, seen=seen):
                if given in self.by_id:               # already linked by the step that made the file, and real
                    return given
                if name not in seen:
                    seen[name] = self._who(name or "", country, date)
                return seen[name]

            iv = dict(src)
            iv["speakers"] = [{**s, "person_id": who(s.get("name", ""), s.get("person_id"))} for s in src.get("speakers") or []]
            statements, verdicts, checked, matched = [], Counter(), 0, 0
            for st in src.get("statements") or []:
                st = {**st, "person_id": who(st.get("speaker", ""), st.get("person_id"))}
                if st.get("matches"):
                    kept = []
                    for m in st["matches"]:
                        c = self.claims.get(m.get("claim_id")) if isinstance(m, dict) else None
                        if not c:
                            gone += 1
                            continue
                        kept.append({**m, **{k: c[k] for k in ("text", "rating", "rating_label", "checker", "url", "reviewed_on")}})
                    st["matches"] = kept
                    if isinstance(st.get("ai"), dict) and ai_apply.statement_direction(st, src.get("source_url") or ""):
                        moved += 1
                        st["ai"] = {**st["ai"], "verdict": "no-evidence", "confidence": None, "evidence": [],
                                    "why": "Evidence changed since this was assessed.", "note": "evidence changed since this was assessed"}
                matched += 1 if st.get("matches") else 0
                if isinstance(st.get("ai"), dict):
                    checked += 1
                    verdicts[st["ai"].get("verdict")] += 1
                statements.append(st)
            iv["statements"] = statements
            self.interviews[iv["id"]] = iv
            self.files[f"interviews/{iv['id']}.json"] = iv
            index.append({"id": iv["id"], "title": iv.get("title", ""), "date": iv.get("date", ""), "outlet": iv.get("outlet", ""),
                          "source_url": iv.get("source_url", ""), "speakers": iv["speakers"], "statements": len(statements),
                          "checked": checked,
                          "verdicts": {v: verdicts.get(v, 0) for v in schema.AI_VERDICTS},
                          "matched": matched, "model": iv.get("model", ""), "generated": iv.get("generated", "")})
        index = newest_first(index, lambda r: r["date"] or "")
        self.files["interviews/index.json"] = {"interviews": index}
        if gone:
            self.notes.append(f"{gone} interview match(es) point at a claim that is not in the ledger and were left out")
        if moved:
            self.notes.append(f"{moved} interview finding(s) no longer agree with a fact-check whose rating changed: shown as no-evidence until re-assessed")

    # ---- step 7: official figures and the promise-against-the-numbers pairs

    def _series_and_pairs(self) -> None:
        series: dict[str, dict] = {}
        bad_points = 0
        for f in sorted((self.ledger / "series").glob("*.json")):
            src = read_json(f)
            if not isinstance(src, dict) or not src.get("key"):
                self.notes.append(f"series file {f.name} is unreadable or has no key: left out")
                continue
            points = []
            for pt in src.get("points") or []:
                ok = (isinstance(pt, (list, tuple)) and len(pt) == 2 and isinstance(pt[0], str)
                      and isinstance(pt[1], (int, float)) and not isinstance(pt[1], bool) and pt[1] == pt[1])
                if not ok:
                    bad_points += 1
                elif pt[0][:4] >= str(FIRST_SERIES_YEAR):
                    points.append([pt[0], pt[1]])
            points.sort(key=lambda pt: pt[0])
            rec = {k: src.get(k, "") for k in SERIES_FIELDS}
            rec["latest"] = points[-1] if points else None
            rec["points"] = points
            series[rec["key"]] = rec
        self.series = series
        if bad_points:
            self.notes.append(f"{bad_points} series point(s) had no usable figure and were left out")
        # Always written, even when empty, so a page never asks for a file that is not there.
        self.files["series.json"] = {"series": [series[k] for k in sorted(series)]}

        pairs = []
        for src in (read_json(self.ledger / "pairs.json", {}) or {}).get("pairs") or []:
            s = series.get(src.get("series_key") or "")
            if not s or not s["points"]:
                self.notes.append(f"pair {src.get('id', '?')!r} left out: no series file for {src.get('series_key')!r}")
                continue
            gov = self.gov_by_key.get(src.get("gov") or "")
            rec = {k: src.get(k, "") for k in PAIR_FIELDS}
            rec["target_value"] = src.get("target_value")
            rec["government"] = src.get("government") or (gov["label"] if gov else "")
            # the pair's own description of its series wins; anything it leaves blank comes from the series file
            fill = {"source": s["publisher"], "id": s["key"], "url": s["page_url"], "units": s["units"],
                    "frequency": s["frequency"], "name": s["name"]}
            given = src.get("series") if isinstance(src.get("series"), dict) else {}
            rec["series"] = {k: given.get(k) or fill[k] for k in PAIR_SERIES_FIELDS}
            rec["points"] = s["points"]
            for k in sorted(src):
                if k not in rec and k != "series_key":
                    rec[k] = src[k]
            if src.get("target_from") == "baseline" and rec["target_value"] is None:
                # "debt will be lower": the target is the series' own figure on the baseline date, read from
                # this download because official figures are revised
                import figures
                base = figures.containing(s, src.get("baseline_date")) or figures.published_before(s, src.get("baseline_date"))
                if not base:
                    self.notes.append(f"pair {src.get('id', '?')!r} left out: the series has no figure for its baseline date {src.get('baseline_date')!r}")
                    continue
                rec["target_value"], rec["target_basis"] = base[1], [base[0], base[1]]
            pairs.append(rec)
        pairs.sort(key=lambda p: (p["country"], p["date_made"] or "", str(p["id"])))
        self.pairs = pairs
        self.files["pairs.json"] = {"pairs": pairs}

    # ---- step 8: AI summaries and public reaction (both optional, both copied with care)

    def _ai_and_reaction(self) -> None:
        # Both files are always written, empty until there is something to put in them,
        # so a page never asks for a file that is not there.
        self.files["summaries.json"] = {"people": {}, "places": {}, "governments": {}}
        self.files["reaction.json"] = {"people": {}, "interviews": {}}
        src = read_json(self.ledger / "ai" / "summaries.json")
        if isinstance(src, dict):
            place_keys = {f"US-{code}" for code in self.areas.state_name} | {f"UK-{n}" for n in UK_NATIONS}
            keep = {"people": set(self.by_id), "places": place_keys, "governments": set(self.gov_by_key)}
            out, lost = {}, 0
            # A summary is published only while the records it was written from are unchanged: its stored
            # digest must be the one ai_queue.py works out from the files being published now.
            import ai_queue
            kind_of = {"people": "person", "places": "place", "governments": "government"}
            current = {(it["kind"], it["id"]): it["digest"] for it in ai_queue.summary_items(self.files.get, minimum=False)[0]}
            for section, known in keep.items():
                given = src.get(section) or {}
                there = {k: given[k] for k in sorted(given) if k in known}
                lost += len(given) - len(there)
                out[section] = {k: v for k, v in there.items()
                                if isinstance(v, dict) and v.get("digest") and v["digest"] == current.get((kind_of[section], k))}
                self.stale_ai["AI summar(ies)"] += len(there) - len(out[section])
            if lost:
                self.notes.append(f"{lost} AI summar(ies) are for a person, place or government that is not in the data and were left out")
            self.files["summaries.json"] = out
        for what, n in sorted(self.stale_ai.items()):
            if n and "outside" in what:
                self.notes.append(f"{n} {what} were left out: the AI pass only assesses the register")
            elif n:
                self.notes.append(f"{n} {what} were written from records that have since changed: left out until re-assessed")

        src = read_json(self.ledger / "reaction.json")
        if isinstance(src, dict):
            def entries(rows):
                return [{k: e[k] for k in REACTION_ENTRY if k in e} for e in rows or [] if isinstance(e, dict)]
            out = {k: src[k] for k in REACTION_TOP if k in src}
            people, talks = src.get("people") or {}, src.get("interviews") or {}
            out["people"] = {k: entries(people[k]) for k in sorted(people) if k in self.by_id}
            out["interviews"] = {k: entries(talks[k]) for k in sorted(talks) if k in self.interviews}
            lost = len(people) - len(out["people"]) + len(talks) - len(out["interviews"])
            if isinstance(src.get("attention"), dict):            # page views per person: counts only, like the rest
                seen = src["attention"]
                out["attention"] = {k: {f: seen[k][f] for f in ATTENTION_ENTRY if f in seen[k]}
                                    for k in sorted(seen) if k in self.by_id and isinstance(seen[k], dict)}
                lost += len(seen) - len(out["attention"])
            if lost:
                self.notes.append(f"{lost} reaction entr(ies) are for a person or interview that is not in the data and were left out")
            self.files["reaction.json"] = out

    # ---- step 9: the in-browser matcher's index, made by another step and copied byte for byte, less what was withdrawn

    def _search(self) -> None:
        folder = self.ledger / "search"
        if not (folder / "index.json").exists():
            # no index yet: an empty one, so the page can say so without a failed request
            self.files["search/index.json"] = {"model": "", "revision": "", "pooling": "", "dim": 0, "quant": "int8", "years": []}
            return
        self.copies["search/index.json"] = (folder / "index.json").read_bytes()
        for f in sorted(folder.iterdir()):
            if re.fullmatch(r"\d{4}\.(json|bin)", f.name):
                self.copies[f"search/{f.name}"] = f.read_bytes()
        gone = common.withdrawn()
        index = read_json(folder / "index.json") or {}
        for entry in index.get("years") or [] if gone else []:
            name, dim = f"search/{entry['year']}", int(index.get("dim") or 0)
            if f"{name}.json" not in self.copies or f"{name}.bin" not in self.copies:
                continue
            data = json.loads(self.copies[f"{name}.json"])
            keep = [i for i, row in enumerate(data["rows"]) if row[0] not in gone]
            if len(keep) == len(data["rows"]) or len(self.copies[f"{name}.bin"]) != len(data["rows"]) * dim:
                continue                                       # nothing to take out; or damaged, which validate.py reports
            vectors = self.copies.pop(f"{name}.bin")
            del self.copies[f"{name}.json"]
            entry["n"] = len(keep)
            if keep:
                self.copies[f"{name}.bin"] = b"".join(vectors[i * dim:(i + 1) * dim] for i in keep)
                self.files[f"{name}.json"] = {**data, "rows": [data["rows"][i] for i in keep]}
            self.files["search/index.json"] = {**index, "years": [y for y in index["years"] if y["n"]]}
            self.copies.pop("search/index.json", None)

    # ---- step 10: meta.json

    def _meta(self) -> None:
        trackers: dict[str, dict] = {}
        for p in self.promises.values():
            t = trackers.setdefault(p["tracker"], {"country": Counter(), "site": Counter(), "gov": Counter(), "status": Counter(),
                                                   "rated_by": Counter(), "updated": ""})
            t["country"][p["country"]] += 1
            t["site"][site_root(p["url"])] += 1
            if p["gov"]:
                t["gov"][p["gov"]] += 1
            t["status"][p["status"]] += 1
            t["rated_by"][p["rated_by"]] += 1
            t["updated"] = max(t["updated"], p["updated_on"] or "")
        tracker_rows = []
        for name, t in trackers.items():
            tracker_rows.append({
                "name": name, "country": next(iter(t["country"])) if len(t["country"]) == 1 else "",   # "" when it covers both countries
                "url": next(iter(t["site"])) if len(t["site"]) == 1 else "",   # the tracker's site, when all its promises share one
                "gov": next(iter(t["gov"])) if len(t["gov"]) == 1 else "",      # its government, when all its promises share one
                "n": sum(t["status"].values()), "updated": t["updated"], "statuses": on_scale(t["status"], schema.STATUSES),
                "rated_by": {k: t["rated_by"].get(k, 0) for k in RATED_BY}})
        tracker_rows.sort(key=lambda r: (r["country"], r["name"]))

        checkers: dict[str, dict] = {}
        for cid, c in self.claims.items():
            k = checkers.setdefault(c["checker"], {"country": Counter(), "site": Counter(), "rating": Counter(), "dates": []})
            k["country"][c["country"]] += 1
            if c["checker_site"]:
                k["site"][c["checker_site"]] += 1
            k["rating"][c["rating"]] += 1
            if self.claim_date[cid]:
                k["dates"].append(self.claim_date[cid])
        # a fact-checker's country is its own (checkers.yml), not that of the politicians it happens to have checked most
        home = self.linker.checker_country
        checker_rows = [{"name": name, "site": most_common(k["site"]), "country": home.get(name) or most_common(k["country"]),
                         "n": sum(k["rating"].values()), "from": min(k["dates"], default=""), "to": max(k["dates"], default=""),
                         "ratings": on_scale(k["rating"], schema.RATINGS)} for name, k in checkers.items()]
        checker_rows.sort(key=lambda r: (r["country"], r["name"]))

        governments = []
        for g in self.governments:
            row = dict(g, leader_id=self.linker.match(g["leader"], g["country"], "", g["start"]) if g["leader"] else None)
            governments.append({k: row[k] for k in GOVERNMENT_FIELDS})

        # the neutral list first, in its own order, then any other topic a source supplied
        used = {t for c in self.claims.values() for t in c["topics"]} | {p["topic"] for p in self.promises.values() if p["topic"]}
        topic_list = list(self.topics.names) + sorted(used - set(self.topics.names))
        self.stats["source_topics"] = len(used - set(self.topics.names))

        dates = [d for d in self.claim_date.values() if d]
        self.meta = {
            "generated": now_iso(),
            "preview": bool(self.preview),
            "first_year": common.FIRST_YEAR,
            "counts": {"promises": len(self.promises), "claims": len(self.claims), "people": len(self.people),
                       "people_current": sum(1 for p in self.people if p.get("current")),
                       "interviews": len(self.interviews), "pairs": len(self.pairs)},
            "coverage": {"claims_from": min(dates, default=""), "claims_to": max(dates, default=""),
                         "promises_updated_to": max((p["updated_on"] or "" for p in self.promises.values()), default="")},
            "trackers": tracker_rows,
            "checkers": checker_rows,
            "governments": governments,
            "topics": topic_list,
            # what each source did on its last run, copied from the run report beside the data
            "sources": common.Report(self.out / "status.json").sources,
        }
        self.files["meta.json"] = self.meta

    # ---- the safety gate

    def gate(self) -> str:
        """Why this build must not replace what is published, or "" if it may."""
        old = read_json(self.out / "meta.json")
        if not isinstance(old, dict):
            return ""                                    # first run: nothing to protect
        counts = old.get("counts") or {}
        if self.preview and not old.get("preview") and (counts.get("claims") or counts.get("promises") or counts.get("people")):
            return f"{self.out} holds real data and this is a preview build of invented records"
        if self.preview or old.get("preview"):
            return ""
        for what in ("claims", "promises", "people"):     # a lost roster would unlink every record, so it is guarded too
            before, now = int(counts.get(what) or 0), int(self.meta["counts"].get(what) or 0)
            if now < before * (1 - SHRINK_LIMIT):
                return (f"{what} fell from {before:,} to {now:,}, more than {SHRINK_LIMIT:.0%} fewer than the published build. "
                        f"A source has probably failed, so the published files were left alone")
        return ""

    # ---- writing

    # Folders this step owns outright: any file in them that this run did not produce is out of date.
    OWNED = ["claims", "people", "people/records", "places", "places/us", "interviews", "search", "corrections"]
    OPTIONAL = ["summaries.json", "series.json", "reaction.json"]

    def write(self) -> dict:
        """Write what changed, remove what is out of date, and say how many of each."""
        done = {"written": 0, "same": 0, "removed": 0}
        for rel in sorted(self.files):
            path = self.out / rel
            text = dumps(self.files[rel])
            if path.exists() and path.read_bytes() == text.encode("utf-8"):
                done["same"] += 1
                continue
            write_json(path, self.files[rel])
            done["written"] += 1
        for rel, blob in sorted(self.copies.items()):
            path = self.out / rel
            if path.exists() and path.read_bytes() == blob:
                done["same"] += 1
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(blob)
            tmp.replace(path)
            done["written"] += 1
        expected = set(self.files) | set(self.copies)
        for folder in self.OWNED:
            d = self.out / folder
            for f in sorted(d.iterdir()) if d.is_dir() else []:
                if f.is_file() and f"{folder}/{f.name}" not in expected:
                    f.unlink()
                    done["removed"] += 1
        for rel in self.OPTIONAL:
            if rel not in expected and (self.out / rel).exists():
                (self.out / rel).unlink()
                done["removed"] += 1
        return done

    # ---- the summary printed at the end

    def summary(self) -> str:
        c = self.meta["counts"]
        n_claims, n_promises = c["claims"], c["promises"]
        share = lambda a, b: f"{a:,} of {b:,} ({a / b:.0%})" if b else "0 of 0"   # noqa: E731
        lines = [
            f"people      {c['people']:,} ({c['people_current']:,} in office now) in {len(self.shards)} shard(s)",
            f"claims      {n_claims:,} in {len(self.files['claims/index.json']['years'])} year file(s); linked to a person: {share(self.stats['claims_linked'], n_claims)}",
            f"promises    {n_promises:,} from {len(self.meta['trackers'])} tracker(s); linked to a person: {share(self.stats['promises_linked'], n_promises)}",
            f"            rated by a tracker: {self.stats['rated_by']['tracker']:,}, by the AI pass: {self.stats['rated_by']['ai']:,}, not yet rated: {self.stats['rated_by']['none']:,}",
            f"interviews  {c['interviews']:,}   pairs {c['pairs']:,}   series {len(self.series):,}   governments {len(self.governments):,}",
            f"corrections {self.files['corrections.json']['n']:,} printed by the House of Commons; linked to a person: {share(sum(self.corrections_of.values()), self.files['corrections.json']['n'])}",
            f"places      {len(self.states)} US state(s), {sum(len(v) for v in self.counties.values()):,} counties, {len(self.seats)} UK constituencies",
        ]
        matched, seats, mps = self.stats["seats"]
        lines.append(f"            constituencies matched to their sitting MP by exact name: {matched} of {seats} ({mps} sitting MP(s) in the roster)")
        if self.stats["seats_unmatched"] and mps:
            lines.append(f"            seats with no exact match, e.g.: {'; '.join(self.stats['seats_unmatched'])}")
        if self.stats["mps_unplaced"]:
            lines.append(f"            MPs whose seat is not in the list, e.g.: {'; '.join(self.stats['mps_unplaced'])}")
        if self.stats["source_topics"]:
            lines.append(f"topics      {self.stats['source_topics']} topic name(s) came from sources and are not in topics.yml")

        def top(title, counter, limit):
            if not counter:
                lines.append(f"{title}: none")
                return
            lines.append(f"{title}:")
            for name, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]:
                lines.append(f"    {n:>6,}  {name}")
            if len(counter) > limit:
                lines.append(f"            … and {len(counter) - limit:,} more")

        top("Most frequent speaker names not linked to a person", self.unlinked, 15)
        top("Names the linker found ambiguous (left unlinked)", dict(self.linker.ambiguous), 15)
        top("Rating labels not in labels.yml (shown as unrated)", self.unknown_ratings, 30)
        top("Status labels not in labels.yml (shown as not rated)", self.unknown_statuses, 30)
        for note in self.notes:
            lines.append(f"note: {note}")
        return "\n".join(lines)


# ---------------------------------------------------------------- command line

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build docs/data from the ledger.")
    ap.add_argument("--ledger", default=str(common.LEDGER), help="the ledger folder (default: ledger)")
    ap.add_argument("--out", default=str(common.DOCS_DATA), help="where the site's data files go (default: docs/data)")
    ap.add_argument("--preview", action="store_true", help="mark the output as invented test data")
    ap.add_argument("--force", action="store_true", help="write even if claims or promises fell by more than 10%%")
    ap.add_argument("--governments", default=None, help="another governments.yml (used by tests/make_preview.py)")
    args = ap.parse_args(argv)

    started = time.time()
    build = Build(Path(args.ledger), Path(args.out), preview=args.preview, governments=args.governments).prepare()
    why = build.gate()
    if why and not args.force:
        print(build.summary())
        print(f"\nSTOPPED, nothing written: {why}.\nRun again with --force if this is really what the ledger should hold.")
        return 2
    if why:
        print(f"--force given, carrying on although: {why}")
    done = build.write()
    print(build.summary())
    size = sum(f.stat().st_size for f in Path(args.out).rglob("*") if f.is_file())
    print(f"\nWrote {done['written']} file(s), left {done['same']} unchanged, removed {done['removed']} out-of-date file(s) "
          f"in {args.out} ({size / 1e6:.1f} MB in all{', PREVIEW DATA' if args.preview else ''}) in {time.time() - started:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

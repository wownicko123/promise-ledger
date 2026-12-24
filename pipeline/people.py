#!/usr/bin/env python3
"""The roster: everyone who held office in the US or the UK on or after 1 January 2016.

    python pipeline/people.py --sources <dir> [--out ledger/people] [--today YYYY-MM-DD]

Reads three rosters that were cloned from GitHub into <dir>

    congress-legislators/   members of Congress, presidents and vice presidents
    openstates-people/      state legislators, governors and other statewide officers, big-city mayors
    parlparse/members/      MPs, peers, MSPs, Senedd members, MLAs and government ministers

and two lists kept by hand in this repository, for offices no downloaded roster has

    pipeline/config/cabinet.yml     the US Cabinet since 2016 (its members need not have sat in Congress)
    pipeline/config/governors.yml   governors the sources lack, until the sources catch up

and writes one file per shard to ledger/people/, one person per line:

    us-federal.jsonl   us-state-<ST>.jsonl   us-cabinet.jsonl   uk-commons.jsonl   uk-lords.jsonl   uk-devolved.jsonl

Each line is the person record described in pipeline/DATA.md (without the claim and promise
counts, which build.py adds) plus `aliases`: the other names the sources record for that person,
which link.py uses to recognise a name a fact-checker printed.

Rules this file keeps:
  * Nothing is guessed. A field the source does not give stays empty. A date that is only a year
    or a month is not written as a day.
  * A role that ended before 1 January 2016 is dropped. A role whose end date is still to come is
    current and its end is written as "". A role whose end date has passed has ended, whichever
    folder the source keeps the file in: nobody is assumed to have been re-elected.
  * Back-to-back terms in the same seat for the same party are shown as one role.
  * Nobody is listed twice for having been in the Cabinet. Someone the sources already have gets the
    Cabinet role added to that record; only the others get a record of their own (us:cab-<name>).
  * One source failing does not stop the others, and a source that suddenly returns far fewer
    people than last time does not overwrite what is already there.
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import html
import json
import re
import sys
import unicodedata
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # lets tests and other scripts import this file

import yaml  # noqa: E402

import schema  # noqa: E402
from common import (CONFIG, FIRST_YEAR, LEDGER, clean, gen_suffix, http_url, iso_date, name_key, read_jsonl,  # noqa: E402
                    today as today_utc, write_jsonl)
from places import NATION_OF_GSS_LETTER, STATE_NAME, find_file, uk_constituencies  # noqa: E402

YamlLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)   # the C loader is many times faster

SINCE = f"{FIRST_YEAR}-01-01"
GOVERNMENT = "UK Government"                                  # the body used for ministerial offices
ROLE_FIELDS = ("body", "party", "area", "district", "start", "end", "title")
MIN_KEEP_SHARE = 0.5                                          # same guard as ledger.py


# ================================================================ dates and roles

_PART_DATE = re.compile(r"^(\d{4})(?:-(\d{2}))?$")


def date_span(value) -> tuple[str, str]:
    """The earliest and latest day a date from a source can mean.

    A full date gives the same day twice. "2027-11" gives the first and last of that month and
    "1997" the first and last of that year. Nothing readable gives ("", "").
    """
    full = iso_date(value)
    if full:
        return full, full
    m = _PART_DATE.match(str(value or "").strip())
    if not m:
        return "", ""
    year, month = int(m[1]), int(m[2]) if m[2] else None
    if month is None:
        return f"{year:04d}-01-01", f"{year:04d}-12-31"
    if not 1 <= month <= 12:
        return "", ""
    return f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"


def days_apart(earlier: str, later: str) -> int | None:
    """Days from one full date to another, or None if either is not a full date."""
    a, b = iso_date(earlier), iso_date(later)
    if not a or not b:
        return None
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def follows_on(prev: dict, nxt: dict, max_gap: int) -> bool:
    """True if the next term starts no more than `max_gap` days after the previous one ended."""
    gap = days_apart(prev["end"], nxt["start"])
    return gap is not None and gap <= max_gap


def raw_role(body: str, level: str, start, end, *, party: str = "", party_name: str = "", area: str = "",
             district: str = "", title: str = "", start_reason: str = "", end_reason: str = "") -> dict:
    """One term exactly as a source lists it. Dates are kept as given until settle_roles() reads them."""
    return {"body": body, "level": level, "party": party, "party_name": party_name, "area": area, "district": district,
            "title": title, "start": _date_text(start), "end": _date_text(end),
            "start_reason": start_reason or "", "end_reason": end_reason or ""}


def _date_text(value) -> str:
    return iso_date(value) or clean(value)


def _same_seat(r: dict) -> tuple:
    """Terms are joined only within the same body, place, office and party. Small parties and
    independents all share the group "Oth", so for them the party's own name must match too."""
    return (r["body"], r["party"] if r["party"] != "Oth" else r["party_name"], r["area"], r["district"], r["title"])


def settle_roles(raw: list[dict], today: str, joins, notes: list[str], who: str = "") -> list[dict]:
    """Turn the terms a source lists into the roles the ledger keeps, oldest first.

    1. Terms in the same seat for the same party that follow straight on from each other
       (`joins(previous, next)` decides) become one role.
    2. A role that ended before 1 January 2016, or has not started yet, is dropped.
    3. An end date still to come means the person is in office: the end is written as "".
    4. A start that is only a year or a month is written as "". An end like that cannot be
       written as a day and cannot be left empty (empty means "in office"), so the role is
       dropped and a note says so.
    """
    def first_day(r):
        return date_span(r["start"])[0] or date_span(r["end"])[0] or "9999-12-31"

    seats: dict[tuple, list[dict]] = defaultdict(list)
    for r in sorted(raw, key=lambda r: (first_day(r), date_span(r["end"])[1] or "9999-12-31")):
        run = seats[_same_seat(r)]
        if run and joins(run[-1], r):
            prev = run[-1]
            if not r["end"] or date_span(r["end"])[1] >= prev["end"]:       # the later term decides how it ended
                prev.update(end=r["end"], end_reason=r["end_reason"], party_name=r["party_name"])
        else:
            run.append(dict(r))

    kept = []
    for r in (r for run in seats.values() for r in run):
        start_first, start_last = date_span(r["start"])
        end_first, end_last = date_span(r["end"])
        if r["end"] and not end_last:
            notes.append(f"{who}: {r['body']} role dropped, its end date {r['end']!r} cannot be read")
            continue
        if end_last and end_last < SINCE:
            continue                                   # over before the ledger begins
        if start_first and start_first > today:
            continue                                   # elected or appointed, but not in office yet
        if not r["end"] or end_first > today:
            end = ""
        elif end_first == end_last:
            end = end_first
        else:
            notes.append(f"{who}: {r['body']} role dropped, its end date {r['end']!r} has no day")
            continue
        start = start_first if start_first and start_first == start_last else ""
        kept.append({**r, "start": start, "end": end})
    kept.sort(key=lambda r: (r["start"] or r["end"] or "9999-12-31", r["end"] or "9999-12-31", r["body"], r["title"]))
    return kept


def latest_seat(roles: list[dict]) -> dict | None:
    """The seat a person holds now or held last. UK ministerial offices do not count: a minister
    also sits in Parliament, and the record's body, party and place always come from that seat.
    A US Cabinet office does count: nobody may hold one and sit in Congress at the same time."""
    seats = [r for r in roles if r["body"] != GOVERNMENT]
    if not seats:
        return None
    return max(seats, key=lambda r: (r["end"] == "", r["end"], r["start"]))


# ================================================================ names

_DOTTED_INITIALS = re.compile(r"\b(?:[A-Za-z]\.){2,}")


def spellings(name: str) -> list[str]:
    """A name, and the same name with dotted initials closed up ("J.D. Vance" is also "JD Vance")."""
    name = clean(html.unescape(name or ""))
    closed = _DOTTED_INITIALS.sub(lambda m: m.group(0).replace(".", ""), name)
    return [name] if closed == name else [name, closed]


def tidy_aliases(name: str, candidates: list[str]) -> list[str]:
    """The alternative names worth keeping: each must differ from the main name and from the ones
    before it once case, accents, titles and punctuation are set aside, and must be at least two
    words (the linker never matches a single word)."""
    seen = {name_key(name)}
    out = []
    for cand in [name] + list(candidates):               # the name itself may have a second spelling
        for alias in spellings(cand):
            key = name_key(alias)
            if len(key.split()) >= 2 and key not in seen:
                seen.add(key)
                out.append(alias)
    return out


def person_record(*, pid: str, name: str, sort: str, country: str, roles: list[dict], aliases: list[str],
                  ids: dict, links: list[dict], area_names: dict[str, str] | None = None) -> dict | None:
    """Assemble the record. Returns None for someone with no seat on or after 1 January 2016."""
    seat = latest_seat(roles)
    if seat is None:
        return None
    name = clean(name)
    return {
        "id": pid, "name": name, "sort": clean(sort) or name, "country": country, "level": seat["level"],
        "body": seat["body"], "party": seat["party"], "party_name": seat["party_name"],
        "area": seat["area"], "area_name": (area_names or {}).get(seat["area"], seat["area"]),
        "district": seat["district"],
        "current": any(r["end"] == "" for r in roles if r["body"] != GOVERNMENT),
        "start": seat["start"], "end": seat["end"],
        "roles": [{k: r[k] for k in ROLE_FIELDS} for r in roles],
        "ids": {k: str(v) for k, v in ids.items() if v not in (None, "")},
        "links": [l for l in links if l.get("url")],
        "aliases": tidy_aliases(name, aliases),
    }


# ================================================================ US federal (congress-legislators)

FEDERAL_BODY = {"sen": "US Senate", "rep": "US House", "prez": "President", "viceprez": "Vice President"}
US_PARTY = {"democrat": "D", "democratic": "D", "republican": "R", "independent": "I"}


def us_party(text: str) -> tuple[str, str]:
    """(group key, the source's own wording). Anything but the two big parties and independents is "Oth"."""
    text = clean(text)
    return (US_PARTY.get(text.lower(), "Oth") if text else "", text)


def federal_district(term: dict) -> str:
    """'TX-21'; 'AK-AL' for a state's single seat and for the non-voting delegates; '' for senators."""
    if term.get("type") != "rep":
        return ""
    state, number = clean(term.get("state")), term.get("district")
    try:
        number = int(number)
    except (TypeError, ValueError):
        return ""
    if number == 0:
        return f"{state}-AL"
    return f"{state}-{number}" if number > 0 else ""      # -1 in the source means "not known"


def federal_roles(terms: list[dict]) -> list[dict]:
    """Every term as a raw role. A term in which the member changed party is split at the change."""
    out = []
    for term in terms:
        body = FEDERAL_BODY.get(term.get("type"))
        if not body:
            continue
        changes = term.get("party_affiliations") or []
        if changes and all(c.get("start") and c.get("end") and c.get("party") for c in changes):
            pieces = [(c["start"], c["end"], c["party"]) for c in changes]
        else:
            pieces = [(term.get("start"), term.get("end"), term.get("party") or "")]
        for start, end, party_text in pieces:
            party, party_name = us_party(party_text)
            out.append(raw_role(body, "national", start, end, party=party, party_name=party_name,
                                area=clean(term.get("state")), district=federal_district(term)))
    return out


def federal_name_forms(block: dict) -> list[str]:
    """The ways one name entry can be written: official, first-last, nickname-last, first-middle-last."""
    first, middle, last = clean(block.get("first")), clean(block.get("middle")), clean(block.get("last"))
    nick = clean(block.get("nickname"))
    forms = [clean(block.get("official_full"))]
    if first and last:
        forms.append(f"{first} {last}")
        if nick:
            forms.append(f"{nick} {last}")
        if middle:
            forms.append(f"{first} {middle} {last}")
    return [f for f in forms if f]


def federal_person(pid: str, entries: list[dict], today: str, notes: list[str]) -> dict | None:
    """One person from all the entries that share their id (a legislator who became president has two)."""
    terms = [t for e in entries for t in e.get("terms") or []]
    if not any(date_span(t.get("end"))[1] >= SINCE for t in terms):
        return None
    blocks = [e.get("name") or {} for e in entries]
    first, last = clean(blocks[0].get("first")), clean(blocks[0].get("last"))
    official = next((clean(b["official_full"]) for b in blocks if b.get("official_full")), "")
    nick = next((clean(b["nickname"]) for b in blocks if b.get("nickname")), "")
    name = official or clean(f"{nick or first} {last}")
    roles = settle_roles(federal_roles(terms), today, lambda a, b: follows_on(a, b, 7), notes, pid)

    aliases = []
    for e in entries:
        block = e.get("name") or {}
        aliases += federal_name_forms(block)
        for other in e.get("other_names") or []:      # an earlier surname, for example
            aliases += federal_name_forms({**block, "official_full": "", **{k: v for k, v in other.items() if k in ("first", "middle", "last")}})
    ids = {}
    for e in entries:
        for k in ("bioguide", "govtrack", "wikidata", "wikipedia", "ballotpedia"):
            if (e.get("id") or {}).get(k) and k not in ids:
                ids[k] = e["id"][k]
    # Wikipedia and Ballotpedia file a person under the name most people use ("Bernie Sanders").
    aliases += [re.sub(r"\s*\([^)]*\)\s*$", "", str(ids[k])) for k in ("wikipedia", "ballotpedia") if k in ids]

    latest_term = max(terms, key=lambda t: date_span(t.get("start"))[0])
    url = http_url(latest_term.get("url"))
    return person_record(pid=pid, name=name, sort=f"{last}, {first}", country="US", roles=roles, aliases=aliases,
                         ids=ids, links=[{"label": "Official site", "url": url}] if url else [], area_names=STATE_NAME)


def federal_id(ids: dict) -> str:
    """us:<bioguide>, or us:wd<wikidata> for the rare person with no bioguide id (a president who never sat in Congress)."""
    if ids.get("bioguide"):
        return f"us:{ids['bioguide']}"
    if ids.get("wikidata"):
        return f"us:wd{ids['wikidata']}"
    return ""


def build_us_federal(sources: Path, today: str, notes: list[str]) -> dict[str, list[dict]]:
    repo = sources / "congress-legislators"
    by_id: dict[str, list[dict]] = defaultdict(list)
    for file_name in ("legislators-current.yaml", "legislators-historical.yaml", "executive.yaml"):
        with (repo / file_name).open(encoding="utf-8") as f:
            for entry in yaml.load(f, Loader=YamlLoader) or []:
                pid = federal_id(entry.get("id") or {})
                if pid:
                    by_id[pid].append(entry)
                elif any(date_span(t.get("end"))[1] >= SINCE for t in entry.get("terms") or []):
                    notes.append(f"{file_name}: {entry.get('name')} has neither a bioguide nor a wikidata id and was left out")
    people = [p for p in (federal_person(pid, entries, today, notes) for pid, entries in by_id.items()) if p]
    return {"us-federal": people}


# ================================================================ US states (openstates/people)

JURISDICTION = re.compile(r"^ocd-jurisdiction/country:us/(?:state|district|territory):([a-z]{2})(?:/(?:place|county):([^/]+))?/government$")
# The source says only "upper" or "lower". Most states call those the Senate and the House of
# Representatives; these are the ones whose lower chamber has another name.
LOWER_CHAMBER = {"CA": "Assembly", "NV": "Assembly", "NY": "Assembly", "WI": "Assembly", "NJ": "General Assembly",
                 "MD": "House of Delegates", "VA": "House of Delegates", "WV": "House of Delegates"}
SINGLE_CHAMBER = {"NE": "Legislature", "DC": "Council"}
OFFICE = {"governor": "Governor", "lt_governor": "Lieutenant Governor", "mayor": "Mayor"}
_SMALL_WORDS = {"of", "and", "the", "for"}


def title_case(text: str) -> str:
    words = clean(str(text).replace("_", " ")).split()
    return " ".join(w if (i and w in _SMALL_WORDS) else w[:1].upper() + w[1:] for i, w in enumerate(words))


def state_party(text: str) -> tuple[str, str]:
    """(group key, the source's own wording) for a state politician.

    Minnesota's Democratic-Farmer-Labor Party is the state's Democratic Party. A label such as
    "Democratic/Working Families" names the lines a candidate ran on, the first being their own
    party; it is grouped with that party unless the label also names the other big party.
    """
    text = clean(text)
    if not text:
        return "", ""
    low = text.lower()
    if low == "democratic-farmer-labor":
        return "D", text
    parts = [p.strip() for p in low.split("/")]
    lead = US_PARTY.get(parts[0], "Oth")
    if lead in ("D", "R") and not any(US_PARTY.get(p) in ("D", "R") and US_PARTY.get(p) != lead for p in parts[1:]):
        return lead, text
    return (US_PARTY.get(low, "Oth"), text)


def party_on(parties: list[dict], day: str) -> str:
    """The party a person belonged to on a day.

    The source lists a person's parties; an earlier one carries the date it ended ("Democratic
    until 2013-01-02") and the present one carries no end date. So the party on a given day is the
    earlier party that had not yet ended, if there is one, and otherwise the present party.
    If the entries do not settle it, the answer is "" rather than a guess.
    """
    live = [p for p in parties if isinstance(p, dict) and p.get("name")]
    fits = [p for p in live
            if (not p.get("start_date") or date_span(p["start_date"])[0] <= day)
            and (not p.get("end_date") or date_span(p["end_date"])[1] >= day)]
    ended_later = sorted((p for p in fits if p.get("end_date")), key=lambda p: date_span(p["end_date"])[1])
    if ended_later:
        return clean(ended_later[0]["name"])
    present = [p for p in fits if not p.get("end_date")] or [p for p in live if not p.get("end_date")]
    return clean(present[0]["name"]) if len(present) == 1 else ""


def state_role(role: dict, parties: list[dict], place_names: dict[str, str], today: str) -> dict | None:
    """One openstates role as a raw role, or None if its jurisdiction is not one we know."""
    jurisdiction = clean(role.get("jurisdiction"))
    m = JURISDICTION.match(jurisdiction)
    if not m or m.group(1).upper() not in STATE_NAME:
        return None
    state, place = m.group(1).upper(), m.group(2)
    kind = clean(role.get("type")).lower()
    district = clean(role.get("district"))
    level = "state"
    if place:                                             # a city or county government
        level, body = "local", OFFICE.get(kind) or title_case(kind)
        district = place_names.get(jurisdiction) or title_case(place)
    elif kind == "upper":
        body = f"{STATE_NAME[state]} Senate"
    elif kind == "lower":
        body = f"{STATE_NAME[state]} {LOWER_CHAMBER.get(state, 'House')}"
    elif kind == "legislature":
        body = f"{STATE_NAME[state]} {SINGLE_CHAMBER.get(state, 'Legislature')}"
    elif kind == "governor" and state == "DC":            # the source files the Mayor of DC as a governor
        level, body, district = "local", "Mayor", STATE_NAME[state]
    else:
        body, district = OFFICE.get(kind) or title_case(kind), ""
    if not body:
        return None
    # the party on the day the role ended, or today's for a role still held
    end_last = date_span(role.get("end_date"))[1]
    party, party_name = state_party(party_on(parties, min(end_last, today) if end_last else today))
    return raw_role(body, level, role.get("start_date"), role.get("end_date"), party=party, party_name=party_name,
                    area=state, district=district)


def link_label(note) -> str:
    """The source's own note about a link ("webform"), capitalised; "Website" if it gives none."""
    note = clean(note)
    return note[:1].upper() + note[1:] if note else "Website"


def state_person(doc: dict, place_names: dict[str, str], today: str, notes: list[str]) -> dict | None:
    m = re.fullmatch(r"ocd-person/([0-9a-f-]{36})", clean(doc.get("id")))
    if not m or not clean(doc.get("name")):
        return None
    pid = f"usst:{m.group(1)}"
    parties = doc.get("party") or []
    raw = []
    for role in doc.get("roles") or []:
        r = state_role(role, parties, place_names, today)
        if r is None:
            notes.append(f"{pid}: role {role.get('type')!r} in {role.get('jurisdiction')!r} not understood, left out")
        else:
            raw.append(r)
    roles = settle_roles(raw, today, lambda a, b: follows_on(a, b, 7), notes, pid)
    given, family = clean(doc.get("given_name")), clean(doc.get("family_name"))
    aliases = [clean(o.get("name")) for o in doc.get("other_names") or [] if isinstance(o, dict)]
    if given and family:
        aliases.append(f"{given} {family}")
    ids = {"openstates": doc["id"]}
    for other in doc.get("other_identifiers") or []:
        if other.get("scheme") in ("bioguide", "wikidata") and other.get("identifier"):
            ids.setdefault(other["scheme"], other["identifier"])
    links = [{"label": link_label(l.get("note")), "url": http_url(l.get("url"))}
             for l in (doc.get("links") or [])[:3] if isinstance(l, dict)]
    return person_record(pid=pid, name=doc["name"], sort=f"{family}, {given}" if given and family else doc["name"],
                         country="US", roles=roles, aliases=aliases, ids=ids, links=links, area_names=STATE_NAME)


def build_us_states(sources: Path, today: str, notes: list[str]) -> dict[str, list[dict]]:
    data = sources / "openstates-people" / "data"
    if not data.is_dir():
        raise FileNotFoundError(f"{data} not found")
    shards: dict[str, list[dict]] = {}
    seen: set[str] = set()
    for state_dir in sorted(p for p in data.iterdir() if p.is_dir()):
        code = state_dir.name.upper()
        if code not in STATE_NAME:                        # "us" is a copy of congress-legislators
            continue
        place_names = {}
        if (state_dir / "municipalities.yml").is_file():
            for row in yaml.load((state_dir / "municipalities.yml").read_text(encoding="utf-8"), Loader=YamlLoader) or []:
                if row.get("id") and row.get("name"):
                    place_names[clean(row["id"])] = clean(row["name"])
        people = []
        for folder in ("legislature", "executive", "municipalities", "retired"):
            for path in sorted((state_dir / folder).glob("*.yml")):
                doc = yaml.load(path.read_text(encoding="utf-8"), Loader=YamlLoader)
                person = state_person(doc, place_names, today, notes) if isinstance(doc, dict) else None
                if person is None:
                    continue
                if person["id"] in seen:
                    notes.append(f"{person['id']} appears in more than one file; the first was kept")
                    continue
                seen.add(person["id"])
                people.append(person)
        shards[f"us-state-{code}"] = people
    return shards


# ================================================================ UK (mySociety parlparse)

UK_BODY = {  # organisation id -> (body, level, nation of the legislature)
    "house-of-commons": ("House of Commons", "national", ""),
    "house-of-lords": ("House of Lords", "national", ""),
    "scottish-parliament": ("Scottish Parliament", "devolved", "Scotland"),
    "welsh-parliament": ("Senedd", "devolved", "Wales"),
    "northern-ireland-assembly": ("Northern Ireland Assembly", "devolved", "Northern Ireland"),
}   # the London Assembly and the Crown are in the source too; neither is a parliament, both are skipped
UK_SHARD = {"House of Commons": "uk-commons", "House of Lords": "uk-lords"}
UK_PARTY = {"conservative": "Con", "labour": "Lab", "labourco-operative": "Lab", "liberal-democrat": "LD",
            "scottish-national-party": "SNP", "green": "Grn", "reform": "Ref", "plaid-cymru": "PC", "dup": "DUP",
            "sinn-fein": "SF", "social-democratic-and-labour-party": "SDLP", "alliance": "APNI", "uup": "UUP",
            "crossbench": "XB"}   # the Speaker, independents, bishops and small parties are "Oth"
# A seat held up to a dissolution and won back at the election that followed is one unbroken role.
ENDED_FOR_ELECTION = {"dissolution", "general_election", "general_election_standing", "regional_election"}
BEGAN_AT_ELECTION = {"general_election", "general_election_probably", "regional_election", "election"}
GOVERNMENT_POSTS = "datadotparl/governmentpost"


def place_key(name: str) -> str:
    """Compare constituency names without accents, case or punctuation ("&" is "and")."""
    s = unicodedata.normalize("NFKD", html.unescape(name or "").replace("&", " and "))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z]+", " ", s).strip()


def name_words(text: str) -> set[str]:
    """The words in a name, lower case and without accents. Words of one or two letters are ignored."""
    return {w for w in place_key(text).split() if len(w) > 2}


class SeatNations:
    """Which nation a Commons constituency is in.

    Seats used since 2024: mySociety's 2025 constituencies table (by GSS code, else by name).
    Seats used from 2010 to 2024 whose name is no longer in use: the 2010 hex layout in the
    hexmaps repository, whose keys are GSS codes; the first letter of a GSS code is the nation.
    A seat in neither has no nation recorded: the field is left empty.
    """

    def __init__(self, sources: Path, notes: list[str]):
        self.by_gss: dict[str, str] = {}
        self.by_name: dict[str, str] = {}
        self.old_by_name: dict[str, str] = {}
        table = find_file(sources, "2025-constituencies/parl_constituencies_2025_nogeom.csv",
                          pattern="2025-constituencies/**/parl_constituencies_2025*.csv")
        if table:
            for seat in uk_constituencies(table):
                self.by_gss[seat["gss"]] = seat["nation"]
                self.by_name[place_key(seat["name"])] = seat["nation"]
        else:
            notes.append("2025 constituencies table not found: no MP has a nation")
        old = find_file(sources, "hexmaps/maps/constituencies.hexjson")
        if old:
            for gss, cell in json.loads(old.read_text(encoding="utf-8")).get("hexes", {}).items():
                nation = NATION_OF_GSS_LETTER.get(gss[:1])
                if nation and cell.get("n"):
                    self.old_by_name[place_key(cell["n"])] = nation
        else:
            notes.append("hexmaps/maps/constituencies.hexjson (2010 to 2024 seats) not found: "
                         "MPs for seats whose names were dropped in 2024 have no nation")

    def nation(self, post: dict) -> str:
        for ident in post.get("identifiers") or []:
            if ident.get("scheme") == "gss" and ident.get("identifier") in self.by_gss:
                return self.by_gss[ident["identifier"]]
        names = [post.get("area", {}).get("name", "")] + list(post.get("area", {}).get("other_names") or [])
        for table in (self.by_name, self.old_by_name):
            for n in names:
                if place_key(n) in table:
                    return table[place_key(n)]
        return ""


def uk_name(entry: dict) -> str:
    """A name entry written out. Peers are known by their title: "Baroness Adams of Craigielea",
    or "Bishop of Coventry" for a title with no name of its own."""
    g = lambda k: clean(html.unescape(str(entry.get(k) or "")))  # noqa: E731
    if "lordname" in entry or "lordofname" in entry:
        if g("lordname"):
            return clean(f"{g('honorific_prefix')} {g('lordname')}" + (f" of {g('lordofname')}" if g("lordofname") else ""))
        return clean(f"{g('honorific_prefix')} of {g('lordofname')}") if g("lordofname") else ""
    return g("name") or clean(f"{g('given_name')} {g('family_name')}")


def uk_names(person: dict, memberships: list[dict]) -> tuple[str, str, list[str]]:
    """(name, sort key, other recorded names) for a parlparse person.

    The name is the "Main" entry with no end date. The others are earlier main names, the
    alternates the source lists, and for peers the everyday form ("Ian Botham" for Lord Botham).
    The source also files office titles as alternates ("The Prime Minister", "Speaker"); an
    alternate is kept only if it shares a word with one of the person's own names.
    """
    entries = [e for e in person.get("other_names") or [] if isinstance(e, dict)]
    mains = [e for e in entries if e.get("note") == "Main"]
    current = next((e for e in mains if not e.get("end_date")), mains[-1] if mains else {})
    g = lambda e, k: clean(html.unescape(str(e.get(k) or "")))  # noqa: E731
    name = uk_name(current)
    given = g(current, "given_name")
    if "lordname" in current or "lordofname" in current:
        sort = f"{g(current, 'lordname') or g(current, 'lordofname')}, {given}" if given else name
    else:
        sort = f"{g(current, 'family_name')}, {given}" if given and g(current, "family_name") else name

    own_words = set()                                   # the words that make up this person's real names
    for e in mains:
        for k in ("given_name", "family_name", "lordname", "lordofname", "surname"):
            own_words |= name_words(g(e, k))

    others = []
    for e in mains:
        others.append(uk_name(e))
        e_given = g(e, "given_name")
        if "lordname" in e or "lordofname" in e:
            if not g(e, "lordname") and g(e, "lordofname"):
                others.append(f"The {uk_name(e)}")
            for family in (g(e, "lordname"), g(e, "surname")):
                if e_given and family:
                    others.append(f"{e_given} {family}")
    for e in entries:
        if e.get("note") != "Alternate":
            continue
        if e.get("name"):                               # free text: a name, or an office title
            if own_words & name_words(g(e, "name")):
                others.append(g(e, "name"))
        elif "lordname" in e or "lordofname" in e:
            others.append(uk_name(e))
        elif g(e, "family_name"):                       # another spelling of the surname or the forename
            others.append(clean(f"{g(e, 'given_name') or given} {g(e, 'family_name')}"))
    for m in memberships:                               # a membership can carry the name used at the time
        if isinstance(m.get("name"), dict):
            others.append(uk_name(m["name"]))
    return name, sort, [o for o in others if o]


def uk_seat_joins(prev: dict, nxt: dict) -> bool:
    if follows_on(prev, nxt, 3):
        return True
    return (follows_on(prev, nxt, 60) and prev["end_reason"] in ENDED_FOR_ELECTION
            and nxt["start_reason"] in BEGAN_AT_ELECTION)


def uk_office_title(text: str) -> str:
    """'The Prime Minister' -> 'Prime Minister'. link.py looks for exactly that title."""
    return re.sub(r"^The\s+", "", clean(text))


def uk_person(person: dict, memberships: list[dict], offices: list[dict], posts: dict[str, dict],
              parties: dict[str, str], nations: SeatNations, today: str, notes: list[str]) -> tuple[str, dict] | None:
    """(shard, record) for one parlparse person, or None if they held no seat on or after 1 January 2016."""
    m = re.fullmatch(r"uk\.org\.publicwhip/person/(\d+)", clean(person.get("id")))
    if not m:
        return None
    number = m.group(1)
    pid = f"uk:{number}"

    seats = []
    for mem in memberships:
        post = posts.get(mem.get("post_id") or "", {})
        org = mem.get("organization_id") or post.get("organization_id")
        if org not in UK_BODY:
            continue
        body, level, nation = UK_BODY[org]
        slug = mem.get("on_behalf_of_id") or ""
        party_name = clean(parties.get(slug, "")) if slug else ""
        if slug and not party_name:
            notes.append(f"{pid}: party {slug!r} is not in the source's list of parties")
        seats.append(raw_role(
            body, level, mem.get("start_date"), mem.get("end_date"),
            party=UK_PARTY.get(slug, "Oth") if slug else "", party_name=party_name,
            area=nation or (nations.nation(post) if org == "house-of-commons" else ""),
            district=clean(html.unescape(post.get("area", {}).get("name", ""))),
            start_reason=mem.get("start_reason"), end_reason=mem.get("end_reason")))
    roles = settle_roles(seats, today, uk_seat_joins, notes, pid)
    if not roles:
        return None

    held = [raw_role(GOVERNMENT, "national", o.get("start_date"), o.get("end_date"), title=uk_office_title(o.get("role")))
            for o in offices if clean(o.get("role"))]
    for office in settle_roles(held, today, lambda a, b: follows_on(a, b, 1), notes, pid):
        # the party is the one of the seat held on the day the office began, if there was one
        at_start = [r for r in roles if office["start"] and (r["start"] or "0000") <= office["start"]
                    and (r["end"] == "" or r["end"] >= office["start"])]
        if at_start:
            seat = max(at_start, key=lambda r: (r["level"] == "national", r["start"]))
            office.update(party=seat["party"], party_name=seat["party_name"])
        roles.append(office)
    roles.sort(key=lambda r: (r["start"] or r["end"] or "9999-12-31", r["end"] or "9999-12-31", r["body"], r["title"]))

    name, sort, others = uk_names(person, memberships)
    if not name:
        notes.append(f"{pid}: no usable name, left out")
        return None
    found = {i.get("scheme"): i.get("identifier") for i in person.get("identifiers") or [] if isinstance(i, dict)}
    ids = {"twfy": number, "parliament": found.get("datadotparl_id"), "wikidata": found.get("wikidata"),
           "scotparl": found.get("scotparl_id"), "senedd": found.get("senedd"),
           "niassembly": found.get("data.niassembly.gov.uk")}
    links = [{"label": "TheyWorkForYou", "url": f"https://www.theyworkforyou.com/mp/{number}"}]
    if re.fullmatch(r"\d+", str(found.get("datadotparl_id") or "")):
        links.append({"label": "UK Parliament", "url": f"https://members.parliament.uk/member/{found['datadotparl_id']}"})
    record = person_record(pid=pid, name=name, sort=sort, country="UK", roles=roles, aliases=others, ids=ids, links=links)
    return UK_SHARD.get(record["body"], "uk-devolved"), record


def build_uk(sources: Path, today: str, notes: list[str]) -> dict[str, list[dict]]:
    members = sources / "parlparse" / "members"
    data = json.loads((members / "people.json").read_text(encoding="utf-8"))
    posts = {p["id"]: p for p in data.get("posts", [])}
    parties = {o["id"]: o.get("name", "") for o in data.get("organizations", [])}
    by_person: dict[str, list[dict]] = defaultdict(list)
    for mem in data.get("memberships", []):
        if "redirect" not in mem and mem.get("person_id"):
            by_person[mem["person_id"]].append(mem)

    offices: dict[str, list[dict]] = defaultdict(list)
    ministers = members / "ministers-2010.json"           # government posts from May 2010 to now
    if ministers.is_file():
        for row in json.loads(ministers.read_text(encoding="utf-8")).get("memberships", []):
            if row.get("source") == GOVERNMENT_POSTS and row.get("person_id"):
                offices[row["person_id"]].append(row)
    else:
        notes.append("ministers-2010.json not found: no ministerial offices, and no Prime Minister is marked")

    nations = SeatNations(sources, notes)
    shards: dict[str, list[dict]] = {"uk-commons": [], "uk-lords": [], "uk-devolved": []}
    for person in data.get("persons", []):
        if "redirect" in person or person.get("id") not in by_person:
            continue
        built = uk_person(person, by_person[person["id"]], offices.get(person["id"], []), posts, parties, nations, today, notes)
        if built:
            shards[built[0]].append(built[1])
    return shards


# ================================================================ lists kept by hand (config/cabinet.yml and config/governors.yml)

CABINET, CABINET_SHARD = "US Cabinet", "us-cabinet"
CABINET_FILE, GOVERNORS_FILE = CONFIG / "cabinet.yml", CONFIG / "governors.yml"
PERSON_KEYS = {"name", "aliases", "party", "is", "not", "official", "source", "roles"}
ROLE_KEYS = {CABINET: {"title", "department", "start", "end", "president", "source"}, "Governor": {"state", "start", "end", "source"}}
PARTY_WORD = {"D": "Democratic", "R": "Republican", "I": "Independent"}


def read_list(path: Path) -> list[dict]:
    rows = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=YamlLoader) or []
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"{Path(path).name} should be a list with one entry for each person")
    return rows


def listed_roles(row: dict, body: str) -> tuple[list[dict], list[str]]:
    """(the roles on one row as raw roles, everything that is wrong with the row).

    These files are typed by hand, so the check is strict: a row with anything wrong is not used, and the run fails and says why.
    """
    wrong = [f"unknown entry {k!r}" for k in sorted(set(map(str, row)) - PERSON_KEYS)]
    aliases, names_not = row.get("aliases") or [], row.get("not") or []
    if not clean(row.get("name")):
        wrong.append("no name")
    if not isinstance(aliases, list) or not isinstance(names_not, list):
        wrong.append("`aliases` and `not` must be lists")
        aliases = []
    wrong += [f"the alias {a!r} is one word, which is never matched" for a in aliases if len(name_key(str(a)).split()) < 2 and not gen_suffix(str(a))]
    if row.get("official") and not http_url(row["official"]):
        wrong.append("`official` is not a web address")
    party, party_name = us_party(row.get("party"))
    out = []
    for role in row["roles"] if isinstance(row.get("roles"), list) else []:
        if not isinstance(role, dict):
            wrong.append(f"{role!r} is not a role")
            continue
        wrong += [f"unknown entry {k!r} in a role" for k in sorted(set(map(str, role)) - ROLE_KEYS[body])]
        start, end = iso_date(role.get("start")), iso_date(role.get("end"))
        if not start or (role.get("end") and not end) or (end and end < start):
            wrong.append(f"{role.get('start')!r} to {role.get('end')!r} is not a start and an end written as full dates")
        if role.get("end") is None:
            wrong.append('no `end`: write `end: ""` for someone in office now')
        if not http_url(role.get("source") or row.get("source")):
            wrong.append("a role with no source address")
        if body == CABINET:
            title = clean(role.get("title"))
            if not title or not clean(role.get("department")) or not clean(role.get("president")):
                wrong.append("a Cabinet role needs a title, a department and a president")
            out.append(raw_role(body, "national", start, end, party=party, party_name=party_name, title=title))
        else:
            state = clean(role.get("state"))
            if state not in STATE_NAME:
                wrong.append(f"{state!r} is not a state's two-letter code")
            out.append(raw_role(body, "state", start, end, party=party, party_name=party_name, area=state))
    if not out:
        wrong.append("no roles")
    return out, wrong


def listed_links(row: dict) -> list[dict]:
    """The row's official page, then every address its dates were read on, so the profile page shows where they come from."""
    links = [{"label": urllib.parse.urlsplit(row["official"]).hostname.removeprefix("www."), "url": row["official"]}] if row.get("official") else []
    for role in row["roles"]:
        url = role.get("source") or row["source"]
        if url not in [l["url"] for l in links]:
            links.append({"label": f"Dates in office ({source_name(url)})", "url": url})
    return links


def source_name(url: str) -> str:
    """'Wikipedia: Cabinet of Joe Biden', 'GitHub: fivethirtyeight/data', or the site's own name."""
    u = urllib.parse.urlsplit(url)
    host, parts = (u.hostname or "").removeprefix("www."), [urllib.parse.unquote(x) for x in u.path.split("/") if x]
    if host.endswith("wikipedia.org") and parts:
        return "Wikipedia: " + parts[-1].replace("_", " ")
    if host in ("github.com", "raw.githubusercontent.com") and len(parts) > 1:
        return "GitHub: " + "/".join(parts[:2])
    return host


def listed_aliases(name: str, had: list[str], given: list[str]) -> list[str]:
    """tidy_aliases(), and any one-word form with a generational suffix ("RFK Jr."): someone typed that one by hand, and link.py matches it only with the suffix."""
    return tidy_aliases(name, had + given) + [a for a in map(clean, given) if len(name_key(a).split()) == 1 and gen_suffix(a) and a not in had]


def name_slug(name: str) -> str:
    """'Robert F. Kennedy Jr.' -> 'robert-f-kennedy-jr'."""
    s = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def sort_name(name: str) -> str:
    """'Robert F. Kennedy Jr.' -> 'Kennedy, Robert F.'"""
    words = re.sub(r",?\s+(?:jr|sr|ii|iii|iv)\.?$", "", name, flags=re.I).split()
    return f"{words[-1]}, {' '.join(words[:-1])}" if len(words) > 1 else name


def overlap_days(a: dict, b: dict) -> int:
    """How many days two roles have in common. An empty start or end counts as open."""
    start = max(a["start"] or "0001-01-01", b["start"] or "0001-01-01")
    end = min(a["end"] or "9999-12-31", b["end"] or "9999-12-31")
    return max(0, days_apart(start, end) or 0)


def full_names(names: list[str]) -> set[tuple[str, str]]:
    """Each full name as (comparison key, "jr", "iii" ... or "")."""
    return {(name_key(n), gen_suffix(n)) for n in names if len(name_key(n).split()) >= 2}


def share_a_name(a: set[tuple[str, str]], b: set[tuple[str, str]]) -> bool:
    """True if two people have a full name in common and no "Jr." or the like tells them apart."""
    gens_a, gens_b = {g for _, g in a if g}, {g for _, g in b if g}
    return bool({k for k, _ in a} & {k for k, _ in b}) and (not gens_a or not gens_b or bool(gens_a & gens_b))


def not_them(row: dict, person: dict) -> str:
    """What to say when a row's `is:` names someone with a different surname (a mistyped id would put one person's office on another's page), else ""."""
    surnames = [{name_key(n).split()[-1] for n in names if name_key(n)} for names in ([row["name"]] + (row.get("aliases") or []), [person["name"]] + person["aliases"])]
    return "" if surnames[0] & surnames[1] else f"{person['id']} is {person['name']} in the roster"


def add_roles(person: dict, more: list[dict], aliases: list[str], links: list[dict]) -> None:
    """Put more roles on someone's record, and read its body, party, place and dates again from the seat that is now the latest.

    A role that carries straight on from one already there (same office and party, a week apart at most) extends it.
    A role whose party the list does not state takes the party of the seat the person last held before it.
    """
    roles = [dict(r) for r in person["roles"]]
    latest_seat(roles).update(level=person["level"], party_name=person["party_name"])
    for new in (dict(r) for r in more):
        before = [r for r in roles if r["body"] != GOVERNMENT and r["party"] and (r["start"] or "0000") <= new["start"]]
        if not new["party"] and before:
            new["party"] = max(before, key=lambda r: (r["start"], r["end"] or "9999"))["party"]
            new["party_name"] = person["party_name"] if new["party"] == person["party"] else PARTY_WORD.get(new["party"], "Other")
        same = next((r for r in roles if all(r[k] == new[k] for k in ("body", "party", "area", "district", "title"))
                     and (r["start"] or "0000") <= new["start"] and (r["end"] == "" or follows_on(r, new, 7))), None)
        if same is None:
            roles.append(new)
        elif same["end"] and (new["end"] == "" or new["end"] > same["end"]):
            same.update(end=new["end"], level=new["level"], party_name=new["party_name"])
    roles.sort(key=lambda r: (r["start"] or r["end"] or "9999-12-31", r["end"] or "9999-12-31", r["body"], r["title"]))
    seat = latest_seat(roles)
    person.update({k: seat[k] for k in ("level", "body", "party", "party_name", "area", "district", "start", "end")})
    person.update(area_name=STATE_NAME.get(seat["area"], seat["area"]), current=any(r["end"] == "" for r in roles if r["body"] != GOVERNMENT),
                  roles=[{k: r[k] for k in ROLE_FIELDS} for r in roles], aliases=listed_aliases(person["name"], person["aliases"], aliases),
                  links=person["links"] + [l for l in links if l["url"] not in {x["url"] for x in person["links"]}])


def add_cabinet(rows: list[dict], shards: dict[str, list[dict]], kept: dict[str, list[dict]], today: str, notes: list[str], errors: list[str]) -> dict:
    """The US Cabinet: a role on the record of everyone the sources have, and the shard us-cabinet for the rest.

    `is:` on a row says who someone is. Without it, a person in national office with the same full name is taken to be the same
    person (that is how someone who enters Congress after the Cabinet keeps one record), unless the two were in office at
    the same time, which the Constitution rules out, or the row's `not:` says otherwise. Every such match is printed as a note.
    `kept` holds the people of a source that failed this time: their file is left as it was, with the roles it was given last time.
    """
    done = {"people": 0, "roles": 0, "added_to_a_record": 0}
    people = {p["id"]: p for group in (kept, shards) for name, rows_ in group.items() if name.startswith("us-") for p in rows_}
    unchanged = {p["id"] for rows_ in kept.values() for p in rows_}
    national = {p["id"] for p in people.values() if p["level"] == "national"}
    namesakes: dict[str, list[dict]] = defaultdict(list)
    for p in people.values():
        for key in {k for k, _ in full_names([p["name"]] + p["aliases"])}:
            namesakes[key].append(p)
    own: list[dict] = []
    listed: set[str] = set()
    for row in rows:
        name = clean(row.get("name"))
        raw, wrong = listed_roles(row, CABINET)
        if wrong:
            errors.append(f"cabinet.yml: {name or row}: {'; '.join(wrong)}")
            continue
        roles = settle_roles(raw, today, lambda a, b: follows_on(a, b, 1), notes, name)
        if not roles:
            continue                                       # not in office yet, or only before the ledger begins
        aliases = [clean(a) for a in row.get("aliases") or []]
        pid = clean(row.get("is"))
        if pid in people and not_them(row, people[pid]):
            errors.append(f"cabinet.yml: {name}: {not_them(row, people[pid])}")
            continue
        if pid and pid not in people:
            notes.append(f"cabinet.yml: {name}: {pid} is not in the roster, so {name} gets a separate record")
            pid = ""
        elif not pid:
            mine = full_names([name] + aliases)
            alike = [p for p in {p["id"]: p for k, _ in sorted(mine) for p in namesakes[k]}.values()
                     if share_a_name(mine, full_names([p["name"]] + p["aliases"])) and p["id"] not in (row.get("not") or [])]
            same = [p for p in alike if p["id"] in national
                    and not any(overlap_days(r, c) > 31 for r in p["roles"] if r["body"] != CABINET for c in roles)]
            if len(same) == 1:
                pid = same[0]["id"]
                notes.append(f"cabinet.yml: {name} is taken to be {pid}, who has the same name; write `is: {pid}`, or `not: [{pid}]` if that is somebody else")
            elif alike:
                notes.append(f"cabinet.yml: {name} has the same name as {', '.join(p['id'] for p in alike)}; write `is:` or `not:` once you know")
        if (pid or name_slug(name)) in listed:
            errors.append(f"cabinet.yml: {name} is on the list twice: put every role on one row")
            continue
        listed.add(pid or name_slug(name))
        done["people"] += 1
        done["roles"] += len(roles)
        if pid:
            done["added_to_a_record"] += 1
            if pid not in unchanged:
                add_roles(people[pid], roles, [name] + aliases, listed_links(row))
        else:
            person = person_record(pid=f"us:cab-{name_slug(name)}", name=name, sort=sort_name(name), country="US", roles=roles,
                                   aliases=[], ids={}, links=listed_links(row))
            own.append({**person, "aliases": listed_aliases(name, [], aliases)})
    shards[CABINET_SHARD] = own
    return done


def add_governors(rows: list[dict], shards: dict[str, list[dict]], kept: dict[str, list[dict]], today: str, notes: list[str], errors: list[str]) -> dict:
    """Governors the sources lack. A row stands down as soon as the source lists a governor of that state for the same time.
    A state in `kept` is left alone: its source failed this time, and last time's file already has these roles."""
    done = {"people": 0, "not_needed": 0}
    people = {p["id"]: p for name, rows_ in shards.items() if name.startswith("us-state-") for p in rows_}
    held = [(p["name"], dict(r)) for p in people.values() for r in p["roles"] if r["body"] == "Governor"]
    for row in rows:
        name = clean(row.get("name"))
        raw, wrong = listed_roles(row, "Governor")
        if wrong:
            errors.append(f"governors.yml: {name or row}: {'; '.join(wrong)}")
            continue
        wanted = []
        for role in raw:
            there = next((who for who, r in held if r["area"] == role["area"] and overlap_days(r, role) > 7), "")
            if there:
                done["not_needed"] += 1
                notes.append(f"governors.yml: {name}, {role['area']} from {role['start']}: the source now lists {there} for that time, so the row is not used and can go")
            elif f"us-state-{role['area']}" not in kept:
                wanted.append(role)
        roles = settle_roles(wanted, today, lambda a, b: follows_on(a, b, 7), notes, name)
        if not roles:
            continue
        aliases, pid = [clean(a) for a in row.get("aliases") or []], clean(row.get("is"))
        if pid in people and not_them(row, people[pid]):
            errors.append(f"governors.yml: {name}: {not_them(row, people[pid])}")
            continue
        done["people"] += 1
        if pid in people:
            add_roles(people[pid], roles, [name] + aliases, listed_links(row))
            continue
        if pid:
            notes.append(f"governors.yml: {name}: {pid} is not in the roster, so {name} gets a separate record")
        shards.setdefault(f"us-state-{latest_seat(roles)['area']}", []).append(person_record(
            pid=f"usst:gov-{name_slug(name)}", name=name, sort=sort_name(name), country="US", roles=roles, aliases=aliases, ids={},
            links=listed_links(row), area_names=STATE_NAME))
    return done


# ================================================================ run

SOURCES = (("US federal", build_us_federal), ("US states", build_us_states), ("UK", build_uk))


def build(sources: Path, out: Path = LEDGER / "people", today: str = "", cabinet: Path | None = CABINET_FILE,
          governors: Path | None = GOVERNORS_FILE) -> dict:
    """Build every shard and write it. Returns a summary.

    `errors` lists what makes the run fail: a source that could not be read, a mistake in one of the lists kept by hand,
    or a shard that shrank so much the old file was kept. `rejected` lists single records left out because they failed
    the schema check; they are reported, and only fail the run when there are many (see main).
    `cabinet` and `governors` are the two lists kept by hand; None leaves one out (for tests).
    """
    today = today or today_utc()
    summary: dict = {"today": today, "shards": {}, "listed": {}, "current_by_body": {}, "errors": [], "rejected": [], "notes": []}
    notes: list[str] = []
    shards: dict[str, list[dict]] = {}
    for label, builder in SOURCES:
        try:
            shards.update(builder(sources, today, notes))
        except Exception as e:  # noqa: BLE001 - one roster failing must not lose the others
            summary["errors"].append(f"{label}: {type(e).__name__}: {e}")
    kept = {f.stem: read_jsonl(f) for f in sorted(Path(out).glob("us-*.jsonl")) if f.stem not in shards and f.stem != CABINET_SHARD}
    for path, add in ((governors, add_governors), (cabinet, add_cabinet)):      # governors first: one may be on the Cabinet list too
        try:
            if path:
                summary["listed"][Path(path).stem] = add(read_list(path), shards, kept, today, notes, summary["errors"])
        except Exception as e:  # noqa: BLE001 - as above
            summary["errors"].append(f"{Path(path).name}: {type(e).__name__}: {e}")

    seen: dict[str, str] = {}
    current: Counter = Counter()
    for shard in sorted(shards):
        good = []
        for p in shards[shard]:
            problems = schema.check_person(p) + (["id already used in " + seen[p["id"]]] if p["id"] in seen else [])
            if problems:
                # one bad record upstream is left out and reported; it does not stop the roster (a failed source or a shrunken shard does)
                summary["rejected"].append(f"{shard}: {p.get('id')} {p.get('name')!r} rejected: {'; '.join(problems)}")
                continue
            seen[p["id"]] = shard
            good.append(p)
        good.sort(key=lambda p: (p["sort"], p["id"]))
        path = out / f"{shard}.jsonl"
        before = len(read_jsonl(path))
        if before >= 20 and len(good) < before * MIN_KEEP_SHARE:
            summary["errors"].append(f"{shard}: {len(good)} people now, {before} before: kept the old file")
            continue
        write_jsonl(path, good)
        summary["shards"][shard] = len(good)
        current.update(p["body"] for p in good if p["current"])
    summary["people"] = sum(summary["shards"].values())
    summary["current"] = sum(current.values())
    summary["current_by_body"] = dict(sorted(current.items()))
    summary["notes"] = notes
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Write the roster shards to ledger/people.")
    ap.add_argument("--sources", required=True, help="folder holding the cloned source repositories")
    ap.add_argument("--out", default=str(LEDGER / "people"), help="where to write the shards (default: ledger/people)")
    ap.add_argument("--today", default="", help="treat this date (YYYY-MM-DD) as today; for tests")
    args = ap.parse_args(argv)
    if args.today and iso_date(args.today) != args.today:
        ap.error("--today must be a date like 2026-12-24")
    summary = build(Path(args.sources), Path(args.out), args.today)
    notes = summary.pop("notes")
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    for line in notes[:60]:
        print("note:", line)
    if len(notes) > 60:
        print(f"note: … and {len(notes) - 60} more")
    rejected = summary.get("rejected") or []
    for line in rejected[:40]:
        print("rejected:", line)
    if len(rejected) > max(25, summary.get("people", 0) // 200):          # more than a handful: something upstream has changed shape
        print(f"error: {len(rejected)} records were rejected, too many to be the odd bad record")
        return 1
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())

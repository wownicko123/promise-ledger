#!/usr/bin/env python3
"""Look for new sessions to check, so that the interviews page stays fresh without anyone editing a list.

    python pipeline/discover.py [--ledger ledger] [--queue pipeline/config/interviews.yml]

Run daily, before interviews.py. For each country it looks for one kind of session, newest first:

  UK  Prime Minister's Questions: the Commons debate called "Engagements" on a Wednesday, found with
      the search of Parliament's Hansard data service;
  US  the President's news conferences and exchanges with reporters, found in govinfo's feed of new
      items in the Compilation of Presidential Documents (https://www.govinfo.gov/feeds).

What it finds goes into ledger/ai/sessions.json as an entry of the same shape as those in
config/interviews.yml; interviews.py reads that hand-kept list first, then this one. The rules are
the same for both countries:

  * at most one new session in seven days for each, and none older than 60 days;
  * never one that is on the hand-kept list, was found before, or has been prepared or checked;
  * the speaker is whoever the roster gives the office on that day. If it gives nobody, or two
    people, nothing is added;
  * the session must pass the gate in interviews.py, which looks at it once more when it is prepared.
    One that does not pass is noted under `passed_over` with the reason, and the next newest is tried.

Nothing is guessed. A source that cannot be reached, or answers in a shape this was not written for,
changes nothing and is named in the run report. To keep a session off the site, take it out of
`sessions` and put its address under `passed_over`: {"https://…": {"on": "2026-12-24", "why": "…"}}.
The next run of interviews.py then removes what it had prepared, unless it has been published already.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

import common  # noqa: E402
import interviews  # noqa: E402
from common import clean, iso_date, read_json, write_json  # noqa: E402

EVERY_DAYS = 7               # at most one new session per country in this many days
OLDEST_DAYS = 60             # and none that took place longer ago than this
TRIES = 4                    # how many sessions of a country are looked at in one run
FORGET_DAYS = 180            # a session passed over is remembered this long: well after it is too old to be added

SPOKEN = "https://hansard-api.parliament.uk/search/contributions/Spoken.json"
TAKE, MAX_PAGES = 100, 14    # results asked for at a time, and how many such pages of one day are read at most
FEED = "https://www.govinfo.gov/rss/dcpd.xml"
DOCUMENT = "https://www.govinfo.gov/content/pkg/{0}/html/{0}.htm"
# Only what is a news conference or an exchange with reporters from its first word: at a ceremony or a
# round table that ends with one, private people speak as well.
_WITH_REPORTERS = re.compile(r"(?:the president['’]s )?(?:joint )?news conference\b|(?:remarks (?:in|and) )?(?:an )?exchange with reporters\b", re.I)


class Unexpected(Exception):
    """A source answered, but not in the shape this was written for."""


def shift(day: str, days: int) -> str:
    return (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()


class Remembering:
    """The polite client, which fetches nothing twice in one run: a session is looked at first and put through the gate after."""

    def __init__(self, http):
        self.http, self.pages = http, {}

    def allowed(self, url: str) -> bool:
        return self.http.allowed(url)

    def get(self, url: str, **kw):
        if kw.get("params"):
            return self.http.get(url, **kw)
        if url not in self.pages:
            self.pages[url] = self.http.get(url, **kw)
        return self.pages[url]


# ---------------------------------------------------------------- what is known already

def key(address: str) -> str:
    """What identifies a session whatever its address looks like: the debate's or the document's own id."""
    m = re.search(r"DCPD-\d{9}|/debates/([0-9A-Za-z-]{8,40})(?=/|$)", address, re.I)
    return (m[1] or m[0]).lower() if m else address


def load(ledger: Path) -> dict:
    path = Path(ledger) / "ai" / "sessions.json"
    data = read_json(path)
    if data is None and path.exists():
        raise ValueError(f"{path.name} cannot be read as JSON: nothing is changed until it is put right")
    data = data if isinstance(data, dict) else {}
    return {"sessions": [e for e in data.get("sessions") or [] if isinstance(e, dict)], "passed_over": dict(data.get("passed_over") or {})}


def known(ledger: Path, queue: Path, state: dict) -> tuple[set[str], set[str]]:
    """(the sessions on either list, passed over, prepared or checked; the days of those from Hansard)"""
    by_hand = (yaml.safe_load(Path(queue).read_text(encoding="utf-8")) if Path(queue).exists() else None) or []
    addresses = [str(e.get(k) or "") for e in [*by_hand, *state["sessions"]] if isinstance(e, dict) for k in ("url", "transcript")] + list(state["passed_over"])
    for folder in ("ai/work/interviews", "interviews"):
        addresses += [str((read_json(f) or {}).get("source_url") or "") for f in sorted((Path(ledger) / folder).glob("*.json"))]
    days = {m[1] for a in addresses if (m := re.match(r"https://hansard\.parliament\.uk/commons/(\d{4}-\d\d-\d\d)/", a, re.I))}
    return {key(a) for a in addresses if a}, days


def holder(people: interviews.People, office: str, country: str, day: str) -> tuple[str, str] | None:
    """(id, name) of the one person the roster gives this office on this day, or None."""
    held = [p for pid, p in people.by_id.items() if p.get("country") == country and people.held(pid, office, day)]
    if len(held) != 1 or people.find(held[0]["name"], country, day) != held[0]["id"]:
        return None
    return held[0]["id"], held[0]["name"]


def entry(title: str, day: str, outlet: str, url: str, name: str, country: str, labels: list[str]) -> dict:
    return {"title": clean(f"{title}, {interviews.in_words(day)}", 200), "date": day, "outlet": outlet, "url": url, "speakers": [name], "licence": "open",
            "transcript": url, "format": "html", "country": country, "labels": {label: name for label in labels}}


# ---------------------------------------------------------------- UK: Prime Minister's Questions

def spoken(http, day: str, skip: int) -> tuple[list[dict], int]:
    """(one page of what was said in the Commons on a day, how many results there are in all)"""
    # a documented public API of Parliament, not a web page: robots.txt does not apply (the rule in common.Http.get)
    data = http.get(SPOKEN, params={"queryParameters.house": "Commons", "queryParameters.startDate": day, "queryParameters.endDate": day,
                                    "queryParameters.skip": skip, "queryParameters.take": TAKE}, headers={"Accept": "application/json"}, robots=False).json()
    if not isinstance(data, dict) or not isinstance(data.get("Results"), list):
        raise Unexpected("the search of Hansard gave no list of results")
    total = next((data[k] for k in ("SpokenResultCount", "TotalResultCount") if isinstance(data.get(k), int) and data[k] > 0), 0)
    return [r for r in data["Results"] if isinstance(r, dict)], total


def engagements(http, day: str, member: str) -> tuple[str, str]:
    """(the id of the debate in which this member answered Prime Minister's Questions on a day, "") or ("", why there is none).

    A sitting has a thousand contributions and more, and Prime Minister's Questions come near its
    beginning. Which end of the list that is does not matter: it is read from both ends inwards.
    """
    rows, total = spoken(http, day, 0)
    if not rows:
        return "", "the House did not sit"
    step = len(rows)                                   # a service that gives fewer at a time than it was asked for is taken at its pace
    ends = [n * step for n in range((total + step - 1) // step or 1)]
    order = [skip for pair in zip(ends, reversed(ends)) for skip in pair]
    seen_section = False
    for skip in list(dict.fromkeys(order))[:MAX_PAGES]:
        rows = rows if skip == 0 else spoken(http, day, skip)[0]
        for r in rows:
            if clean(r.get("DebateSection")).casefold() != "engagements" or iso_date(r.get("SittingDate")) != day or r.get("House") not in (None, "", "Commons"):
                continue
            seen_section = True
            if str(r.get("MemberId") or "") == member and re.fullmatch(r"[0-9A-Za-z-]{8,40}", str(r.get("DebateSectionExtId") or "")):
                return str(r["DebateSectionExtId"]), ""
    return "", "somebody else answered for the Prime Minister" if seen_section else "no Prime Minister's Questions were found"


def uk(http, people, today: str, seen: set[str], days: set[str], notes: list[str]):
    """Prime Minister's Questions we do not have, newest first, as (entry, the Prime Minister's id in the roster)."""
    day = shift(today, -((dt.date.fromisoformat(today).weekday() - 2) % 7))                    # the latest Wednesday, today included
    while day >= shift(today, -OLDEST_DAYS):
        who = holder(people, "prime minister", "UK", day)
        if day in days:
            pass
        elif not who or not people.member(who[0]):
            notes.append(f"{day}: the roster does not say for certain who was Prime Minister, or gives no member number")
        else:
            ident, why = engagements(http, day, people.member(who[0]))
            if ident and key(f"/debates/{ident}") not in seen:
                yield entry("Prime Minister's Questions", day, "Hansard, House of Commons", f"https://hansard.parliament.uk/Commons/{day}/debates/{ident}/Engagements",
                            who[1], "UK", ["The Prime Minister"]), who[0]
            elif why:
                notes.append(f"{day}: {why}")
        day = shift(day, -7)


# ---------------------------------------------------------------- US: news conferences and exchanges with reporters

def feed_items(raw: str) -> list[tuple[str, str]]:
    """[(document id, title)] of govinfo's feed, the latest document first. Ids are numbered through the year as things happen."""
    try:
        items = list(ET.fromstring(raw.lstrip("\ufeff \r\n")).iter("item"))
    except ET.ParseError as e:
        raise Unexpected("govinfo's feed is not XML") from e
    out = {}
    for item in items:
        texts = {child.tag: clean(child.text) for child in item}
        m = re.search(r"DCPD-(\d{4})(\d{5})\b", " ".join(texts.get(k, "") for k in ("guid", "link", "title")))
        title = re.sub(r"^DCPD[- ]?\d{9}\W*", "", texts.get("title", ""))
        if m and title:
            out[m[0]] = title
    if not out:
        raise Unexpected("govinfo's feed lists no presidential documents")
    return sorted(out.items(), reverse=True)


def day_on(raw: str) -> str:
    """The day a document of the Compilation gives above its first words, or "" when that is not one plain date."""
    reading = interviews.read_transcript(raw, "html", lambda label: "yes" if re.match(r"(?:the )?president\b", label, re.I) else "", "compilation")
    found = interviews.page_dates(reading)
    return found[0] if len(found) == 1 else ""


def us(http, people, today: str, seen: set[str], days: set[str], notes: list[str]):
    """News conferences and exchanges with reporters we do not have, newest first, as (entry, None), or (address, why not) for one that cannot be used."""
    raw = interviews.fetch_https(FEED, http)
    failed = 0
    for ident, title in feed_items(raw):
        if key(ident) in seen or not _WITH_REPORTERS.match(title):
            continue
        address = DOCUMENT.format(ident)
        try:
            day = day_on(interviews.fetch_https(address, http))
        except interviews.NeedsTranscript as e:        # one page may be missing; when a second one fails too, the site is at fault
            failed += 1
            if failed > 1:
                raise
            notes.append(f"{ident}: {e}")
            continue
        who = holder(people, "president", "US", day) if day else None
        if not day or not shift(today, -OLDEST_DAYS) <= day <= today:
            yield address, f"it took place on {day}" if day else "its page does not give one date"
        elif not who:
            yield address, f"the roster does not say for certain who was President on {day}"
        else:
            # at a joint news conference he is "President Example", beside the other leader
            yield entry(title, day, "Compilation of Presidential Documents", address, who[1], "US",
                        ["The President", f"President {who[1].split()[-1]}"]), None


# ---------------------------------------------------------------- one run

COUNTRIES = {"UK": uk, "US": us}


def look(country: str, http, people, state: dict, seen: set[str], days: set[str], today: str, info: dict) -> None:
    """Add the newest session of one country that passes the gate, if one is due."""
    last = max((iso_date(e.get("added")) for e in state["sessions"] if e.get("country") == country), default="")
    if last and shift(last, EVERY_DAYS) > today:
        info["notes"].append(f"{country}: one was added on {last}; the next is due on {shift(last, EVERY_DAYS)}")
        return
    notes: list[str] = []
    tried = 0
    for found, extra in COUNTRIES[country](http, people, today, seen, days, notes):
        tried += 1
        if isinstance(found, str):                     # an address that cannot be used, and why
            address, why = found, extra
        else:
            address, name = found["url"], found["speakers"][0]
            why = interviews.check_entry(found)
            if not why:
                members = {people.member(extra): name} if extra else {}
                try:
                    _, _, checked = interviews.read_session(found, [name], found["labels"], members, http)
                except interviews.NeedsTranscript as e:            # a source that is down today: the session is looked at again tomorrow
                    info["problems"].append(f"{country}: {found['title']} could not be read: {e}")
                    return
                why = checked.refused
            if not why:
                state["sessions"].append({**found, "added": today})
                info["added"].append(found["title"])
                return
        state["passed_over"][address] = {"on": today, "why": clean(why, 300)}
        info["passed_over"].append(f"{address}: {clean(why, 300)}")
        if tried >= TRIES:
            break
    info["notes"].append(f"{country}: nothing new was found" + (f" ({'; '.join(notes[:9])})" if notes else ""))


def run(ledger: Path = common.LEDGER, queue: Path | None = None, http=None) -> dict:
    ledger = Path(ledger)
    queue = Path(queue) if queue else common.CONFIG / "interviews.yml"
    today = common.today()
    state = load(ledger)
    before = json.dumps(state, sort_keys=True)
    state["passed_over"] = {a: v for a, v in state["passed_over"].items() if not isinstance(v, dict) or shift(iso_date(v.get("on")) or today, FORGET_DAYS) > today}
    info: dict = {"added": [], "passed_over": [], "notes": [], "problems": []}
    seen, days = known(ledger, queue, state)
    people = interviews.People(ledger)
    http = Remembering(http or common.Http(budget=120))
    for country in COUNTRIES:
        try:
            look(country, http, people, state, seen, days, today, info)
        except Exception as e:  # noqa: BLE001 - one source must not stop the other, and nothing half-found is kept
            why = str(e) if isinstance(e, (Unexpected, interviews.NeedsTranscript)) else common.redact(f"{type(e).__name__}: {e}")[:200]
            info["problems"].append(f"{country}: not looked for: {why}")
    if json.dumps(state, sort_keys=True) != before:
        write_json(ledger / "ai" / "sessions.json", state, pretty=True)
    return info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ledger", default=str(common.LEDGER))
    ap.add_argument("--queue", default=str(common.CONFIG / "interviews.yml"))
    ap.add_argument("--status", default="", help="run report to write to (default docs/data/status.json)")
    args = ap.parse_args(argv)
    done = common.Report(Path(args.status) if args.status else None).run("New sessions to check", run, Path(args.ledger), Path(args.queue))
    return 0 if done.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

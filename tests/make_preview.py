#!/usr/bin/env python3
"""Make an obviously invented data set, so the pages can be built and looked at before real data exists.

    python tests/make_preview.py

It writes an invented ledger under tests/preview/ledger/, runs the real build on it with --preview,
and makes tests/preview/site/ a browsable copy of docs/ (every entry of docs/ is linked, except
data/, which holds the invented build). Open tests/preview/site/index.html through a local server.

THE RULE THIS FILE MUST NEVER BREAK
    No invented claim, promise, rating or AI verdict is ever attached to a real person's name.
    Every person here is "Invented Person <made-up word>", every government is "Invented government",
    every tracker, fact-checker, outlet and web address is invented, and every invented text carries
    the word "invented" or "(test data)". Only the geography is real (states, counties, UK seats),
    because the maps need real shapes. The script checks all of this before it writes anything, and
    refuses to run if an invented name or id matches anyone in the real roster.

The random generator is seeded and no clock is read, so two runs give the same ledger.
"""
from __future__ import annotations

import math
import os
import random
import shutil
import subprocess
import sys
import time
from array import array
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

import yaml  # noqa: E402

import build as build_step  # noqa: E402
import common  # noqa: E402
import ledger as ledger_store  # noqa: E402
import schema  # noqa: E402
from common import name_key, read_json, read_jsonl, write_json, write_jsonl  # noqa: E402

SEED = 20261224
PREVIEW = ROOT / "tests" / "preview"
LEDGER = PREVIEW / "ledger"
SITE = PREVIEW / "site"
HOST = "invented.example"                 # .example can never be a real site
DAY = "2026-12-20"                        # the invented "today": nothing here depends on the clock
STAMP = "2026-12-20T06:00:00Z"
MODEL = "invented-model-1 (test data)"
REGISTER = "Promise ledger register"      # the site's own name for its register: a fixed label, like a party or a chamber

PARTY_NAMES = {
    "D": "Democratic", "R": "Republican", "I": "Independent", "Con": "Conservative", "Lab": "Labour",
    "LD": "Liberal Democrat", "SNP": "Scottish National Party", "Grn": "Green", "Ref": "Reform UK", "PC": "Plaid Cymru",
    "DUP": "Democratic Unionist Party", "SF": "Sinn Féin", "SDLP": "Social Democratic and Labour Party",
    "APNI": "Alliance", "UUP": "Ulster Unionist Party", "XB": "Crossbench", "Oth": "Other",
}
# Seats in the US House by state (the apportionment in force since 2023), so each state gets a delegation of a real size.
HOUSE_SEATS = {
    "AL": 7, "AK": 1, "AZ": 9, "AR": 4, "CA": 52, "CO": 8, "CT": 5, "DE": 1, "FL": 28, "GA": 14, "HI": 2, "ID": 2, "IL": 17,
    "IN": 9, "IA": 4, "KS": 4, "KY": 6, "LA": 6, "ME": 2, "MD": 8, "MA": 9, "MI": 13, "MN": 8, "MS": 4, "MO": 8, "MT": 2,
    "NE": 3, "NV": 4, "NH": 2, "NJ": 12, "NM": 3, "NY": 26, "NC": 14, "ND": 1, "OH": 15, "OK": 5, "OR": 6, "PA": 17, "RI": 2,
    "SC": 7, "SD": 1, "TN": 9, "TX": 38, "UT": 4, "VT": 1, "VA": 11, "WA": 10, "WV": 2, "WI": 8, "WY": 1,
}
UK_PARTY_MIX = {
    "England": {"Lab": 62, "Con": 20, "LD": 12, "Ref": 2, "Grn": 2, "Oth": 2},
    "Scotland": {"Lab": 55, "SNP": 25, "LD": 10, "Con": 10},
    "Wales": {"Lab": 70, "PC": 14, "Con": 11, "LD": 5},
    "Northern Ireland": {"SF": 35, "DUP": 30, "APNI": 10, "SDLP": 10, "UUP": 10, "Oth": 5},
}
# Words for the invented texts. Each phrase holds a keyword from config/topics.yml, so the build's
# topic matcher has something to find; "Other" phrases hold none on purpose.
TOPIC_PHRASES = {
    "Economy": ["inflation figures", "economic growth", "tariffs", "the cost of living"],
    "Jobs and pay": ["unemployment figures", "wages", "new jobs", "the minimum wage"],
    "Tax and spending": ["income tax", "the budget", "the deficit", "public spending"],
    "Health": ["hospital waiting lists", "health insurance", "vaccines", "nurses"],
    "Immigration and borders": ["net migration", "border crossings", "asylum claims", "visas"],
    "Crime and justice": ["violent crime", "police numbers", "prisons", "sentencing"],
    "Education": ["school funding", "tuition fees", "teachers", "student loans"],
    "Housing": ["housing figures", "house prices", "rents", "homelessness"],
    "Energy and environment": ["energy bills", "emissions", "wind farms", "gas prices"],
    "Foreign affairs and defence": ["defence spending", "sanctions", "foreign aid", "troops"],
    "Elections and democracy": ["voter turnout", "postal votes", "the referendum", "ballots"],
    "Welfare and pensions": ["the state pension", "benefits", "child poverty", "food banks"],
    "Other": ["a football result", "a local landmark", "a television programme"],
}
TOPIC_WEIGHTS = {"Economy": 14, "Jobs and pay": 9, "Tax and spending": 10, "Health": 12, "Immigration and borders": 11,
                 "Crime and justice": 8, "Education": 5, "Housing": 6, "Energy and environment": 7,
                 "Foreign affairs and defence": 8, "Elections and democracy": 6, "Welfare and pensions": 5, "Other": 3}


def a_topic(rng: random.Random, topics: list[str]) -> tuple[str, str]:
    """A topic from config/topics.yml and a few words about it (the topic's own name if this script has no phrase for it)."""
    topic = rng.choices(topics, weights=[TOPIC_WEIGHTS.get(t, 5) for t in topics])[0]
    return topic, rng.choice(TOPIC_PHRASES.get(topic) or [topic.lower()])

# Six invented fact-checkers, each with its own wording (nearly all of it wording that labels.yml knows, with every
# place on the scale in use, plus a little that it does not, so the "label not in labels.yml" report has something to
# show). `monthly` marks one whose checks can often be dated only to the month, as FactCheck.org's can.
CHECKERS = [
    {"name": "Invented checker A (test data)", "slug": "checker-a", "countries": ["US"], "share": 30,
     "labels": {"True": 10, "Mostly True": 14, "Half True": 16, "Misleading": 14, "Not the Whole Story": 6, "No Evidence": 9, "Mostly False": 16, "False": 22, "Pants on Fire": 8}},
    {"name": "Invented checker B (test data)", "slug": "checker-b", "countries": ["US"], "share": 18,
     "labels": {"Correct": 14, "Mostly Correct": 14, "Mixture": 24, "Mostly Incorrect": 20, "Incorrect": 28}},
    {"name": "Invented checker C (test data)", "slug": "checker-c", "countries": ["US"], "share": 10,
     "labels": {"Accurate": 20, "Mostly Accurate": 16, "Mixed": 18, "Needs context": 12, "Unsubstantiated": 8, "Mostly Inaccurate": 13, "Inaccurate": 16,
                "We Explain the Figures (test data)": 4}},
    {"name": "Invented checker D (test data)", "slug": "checker-d", "countries": ["UK"], "share": 22,
     "labels": {"True": 15, "Mostly True": 15, "Mixed": 20, "Exaggerated": 9, "Disputed": 6, "Mostly False": 16, "False": 20, "": 4}},
    {"name": "Invented checker E (test data)", "slug": "checker-e", "countries": ["UK"], "share": 12,
     "labels": {"Correct": 20, "Half Right": 26, "This is misleading. The invented total leaves out a year.": 8, "Unproven": 12, "Incorrect": 34, "Too soon to tell (test data)": 5}},
    {"name": "Invented checker F (test data)", "slug": "checker-f", "countries": ["US", "UK"], "share": 8, "monthly": True,
     "labels": {"True": 6, "Distorts the Facts": 16, "Spins the Facts": 10, "Cherry Picks": 6, "Unsupported": 14, "Experts Disagree": 5, "Mostly False": 10, "False": 33}},
]
# How busy each year was (election years are busier), and which months were election months.
YEAR_WEIGHT = {2016: 8, 2017: 7, 2018: 8.5, 2019: 9, 2020: 13, 2021: 9, 2022: 10, 2023: 9, 2024: 14, 2025: 10, 2026: 10}
UK_ELECTION_MONTHS = {"2016-06", "2017-05", "2017-06", "2019-11", "2019-12", "2024-06", "2024-07"}

STATUS_LABELS = {"kept": ["Promise Kept", "Kept"], "partly-kept": ["Compromise"], "in-progress": ["In the Works"],
                 "stalled": ["Stalled"], "broken": ["Promise Broken", "Broken"], "not-rated": ["Not Yet Rated"]}
MIX_FINISHED = {"kept": 40, "partly-kept": 15, "broken": 33, "stalled": 6, "not-rated": 6}
MIX_CURRENT = {"in-progress": 40, "not-rated": 20, "kept": 15, "stalled": 10, "broken": 10, "partly-kept": 5}

SERIES = [  # key, country, geography, what it measures, topic, units, frequency, start value, step, floor
    ("invented-uk-prices", "UK", "United Kingdom", "consumer prices, annual rate", "Prices", "%", "monthly", 0.4, 0.28, -0.5),
    ("invented-uk-unemployment", "UK", "United Kingdom", "unemployment rate", "Jobs", "%", "monthly", 5.2, 0.08, 3.4),
    ("invented-uk-waiting-list", "UK", "England", "hospital waiting list", "Health", "million", "monthly", 3.3, 0.06, 3.0),
    ("invented-uk-net-migration", "UK", "United Kingdom", "net migration", "Immigration", "thousand", "quarterly", 280, 28, 120),
    ("invented-uk-homes", "UK", "England", "new homes completed", "Housing", "thousand", "quarterly", 38, 2.2, 25),
    ("invented-uk-debt", "UK", "United Kingdom", "public sector net debt", "Public finances", "% of GDP", "monthly", 80, 0.45, 70),
    ("invented-us-prices", "US", "United States", "consumer prices, annual rate", "Prices", "%", "monthly", 0.9, 0.3, -0.3),
    ("invented-us-unemployment", "US", "United States", "unemployment rate", "Jobs", "%", "monthly", 5.6, 0.12, 3.3),
    ("invented-us-jobs", "US", "United States", "people in work", "Jobs", "million", "monthly", 141, 0.25, 130),
    ("invented-us-border", "US", "United States", "border encounters", "Immigration", "thousand", "monthly", 45, 9, 12),
    ("invented-us-deficit", "US", "United States", "federal deficit", "Public finances", "$ billion", "annual", 480, 160, 300),
    ("invented-us-fuel", "US", "United States", "price of fuel", "Energy", "$ per gallon", "monthly", 2.2, 0.11, 1.7),
]


def pick(rng: random.Random, weights: dict):
    """One key of a {choice: weight} table."""
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def day_between(rng: random.Random, start: str, end: str) -> str:
    """A date from start to end inclusive (both YYYY-MM-DD)."""
    import datetime as dt
    a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    return (a + dt.timedelta(days=rng.randint(0, max(0, (b - a).days)))).isoformat()


def shift(day: str, days: int) -> str:
    import datetime as dt
    return (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()


# ---------------------------------------------------------------- invented names

class Names:
    """Made-up words for surnames. name_key() ignores digits, so "Invented Person 001" and
    "Invented Person 002" would look like one name to the linker; a made-up word keeps each one distinct."""
    CONSONANTS, VOWELS = "bdlmnrstvz", "aeiou"
    AVOID = ("nazi", "tit", "sod", "anus", "nude", "semen", "turd", "labia", "dodo", "moron", "sadis", "satan", "rasis", "nobod")

    def __init__(self, rng: random.Random):
        self.rng, self.used = rng, set()

    def new(self) -> str:
        while True:
            w = "".join(self.rng.choice(self.CONSONANTS) + self.rng.choice(self.VOWELS) for _ in range(3))
            if w not in self.used and not any(a in w for a in self.AVOID):
                self.used.add(w)
                return w.capitalize()


# ---------------------------------------------------------------- the invented roster

class Roster:
    def __init__(self, rng: random.Random, states: list[dict], seats: list[dict]):
        self.rng, self.names = rng, Names(rng)
        self.states, self.seats = states, seats
        self.state_name = {s["code"]: s["name"] for s in states}
        self.shards: dict[str, list[dict]] = defaultdict(list)
        self.n = 0

    def add(self, shard: str, country: str, level: str, body: str, party: str, area: str = "", district: str = "",
            start: str = "2019-01-03", end: str = "", earlier: list[dict] | None = None, title: str = "",
            name: str | None = None, alias: bool = False) -> dict:
        self.n += 1
        word = self.names.new()
        pid = {"us-federal": f"us:INV{self.n:05d}", "uk": f"uk:inv{self.n:05d}"}.get(
            "uk" if country == "UK" else shard, f"usst:inv-{self.n:05d}")
        roles = list(earlier or []) + [{"body": body, "party": party, "area": area, "district": district,
                                        "start": start, "end": end, "title": title}]
        p = {
            "id": pid, "name": name or f"Invented Person {word}", "sort": f"{word}, Invented Person" if not name else name,
            "country": country, "level": level, "body": body, "party": party, "party_name": PARTY_NAMES[party],
            "area": area, "area_name": self.state_name.get(area, area), "district": district, "current": end == "",
            "start": start, "end": end, "roles": roles,              # as in the real roster: the latest role's dates
            "ids": {"invented": pid.split(":")[1]},
            "links": [{"label": "Invented profile (test data)", "url": f"https://{HOST}/people/{pid.replace(':', '-')}"}],
            "aliases": [f"Invented P. {word}"] if alias and not name else [],
        }
        self.shards[shard].append(p)
        return p

    def role(self, body, party, area="", district="", start="", end="", title="") -> dict:
        return {"body": body, "party": party, "area": area, "district": district, "start": start, "end": end, "title": title}

    def build(self, governments: list[dict]) -> None:
        rng = self.rng
        fifty = [s["code"] for s in self.states if s["code"] in HOUSE_SEATS]
        terms = ["2013-01-03", "2015-01-06", "2017-01-03", "2019-01-03", "2021-01-03", "2023-01-03", "2025-01-03"]

        # ---- United States, federal
        self.leaders: dict[str, dict] = {}                      # government key -> its invented leader
        for g in [g for g in governments if g["country"] == "US"]:
            self.leaders[g["key"]] = self.add("us-federal", "US", "national", "President", g["party"], start=g["start"], end=g["end"])
            self.add("us-federal", "US", "national", "Vice President", g["party"], start=g["start"], end=g["end"])
        for st in fifty:
            for _ in range(2):
                party = pick(rng, {"D": 47, "R": 51, "I": 2})
                earlier = [self.role("US House", party, st, f"{st}-1", "2011-01-05", "2019-01-03")] if rng.random() < 0.12 else None
                self.add("us-federal", "US", "national", "US Senate", party, st, start="2019-01-03" if earlier else rng.choice(terms),
                         earlier=earlier, alias=rng.random() < 0.15)
            lean = rng.uniform(0.2, 0.8)
            for d in range(1, HOUSE_SEATS[st] + 1):
                party = "D" if rng.random() < lean else "R"
                self.add("us-federal", "US", "national", "US House", party, st, f"{st}-{d}" if HOUSE_SEATS[st] > 1 else f"{st}-AL",
                         start=rng.choice(terms), alias=rng.random() < 0.05)
        for s in self.states:
            if s["code"] not in HOUSE_SEATS:                     # the federal district and the territories send a delegate
                self.add("us-federal", "US", "national", "US House", pick(rng, {"D": 60, "R": 40}), s["code"], f"{s['code']}-AL", start=rng.choice(terms))
        for _ in range(80):                                      # people who have left
            st = rng.choice(fifty)
            body = rng.choice(["US House", "US House", "US House", "US Senate"])
            start = rng.choice(terms[:4])
            self.add("us-federal", "US", "national", body, pick(rng, {"D": 50, "R": 50}), st,
                     f"{st}-{rng.randint(1, HOUSE_SEATS[st])}" if body == "US House" else "", start=start,
                     end=rng.choice(["2021-01-03", "2023-01-03", "2025-01-03"]))

        # ---- United States, states and cities
        self.governors: dict[str, dict] = {}
        for st in fifty:
            name = self.state_name[st]
            shard = f"us-state-{st}"
            lean = rng.uniform(0.25, 0.75)
            side = lambda: "D" if rng.random() < lean else "R"   # noqa: E731
            self.governors[st] = self.add(shard, "US", "state", "Governor", side(), st, start=rng.choice(["2019-01-08", "2021-01-12", "2023-01-10"]))
            for i in range(4):
                self.add(shard, "US", "state", f"{name} Senate", side(), st, str(rng.randint(1, 40)), start=rng.choice(terms[2:]))
            for i in range(6):
                self.add(shard, "US", "state", f"{name} House", side(), st, str(rng.randint(1, 120)), start=rng.choice(terms[2:]))
            self.add(shard, "US", "state", f"{name} House", side(), st, str(rng.randint(1, 120)), start="2017-01-03", end="2023-01-03")
        self.mayors = []
        for i, st in enumerate(["NY", "CA", "IL", "TX", "PA", "AZ", "FL", "OH"], 1):
            self.mayors.append(self.add(f"us-state-{st}", "US", "local", "Mayor", pick(rng, {"D": 70, "R": 25, "I": 5}), st,
                                        f"Invented city {i:02d} (test data)", start=rng.choice(["2018-01-01", "2022-01-01"])))

        # ---- United Kingdom, Parliament
        uk_govs = [g for g in governments if g["country"] == "UK"]
        self.mps = []
        for c in self.seats:
            nation = c["nation"]
            party = pick(rng, UK_PARTY_MIX.get(nation, UK_PARTY_MIX["England"]))
            start = rng.choices(["2024-07-04", "2019-12-12", "2017-06-08", "2015-05-07", "2010-05-06"], weights=[50, 18, 10, 12, 10])[0]
            self.mps.append(self.add("uk-commons", "UK", "national", "House of Commons", party, nation, c["name"], start=start,
                                     alias=rng.random() < 0.05))
        seat_names = [c["name"] for c in self.seats] or ["Invented seat 001 (test data)"]
        for g in uk_govs:
            # each invented government is led by an invented Prime Minister
            if g["end"] == "" and self.mps:
                pm = next((m for m in self.mps if m["party"] == g["party"]), self.mps[0])
                pm["roles"][0]["start"] = pm["start"] = min(pm["start"], "2015-05-07", g["start"])   # an MP before taking office
                pm["roles"].append(self.role("UK Government", pm["party"], start=g["start"], title="Prime Minister"))
            else:
                seat = rng.choice(self.seats) if self.seats else {"nation": "England", "name": seat_names[0]}
                end = g["end"] or ""
                pm = self.add("uk-commons", "UK", "national", "House of Commons", g["party"] or "Oth", seat["nation"], seat["name"],
                              start="2010-05-06", end=max(end, "2024-05-30"))
                pm["roles"].append(self.role("UK Government", pm["party"], start=g["start"], end=end, title="Prime Minister"))
            self.leaders[g["key"]] = pm
        for _ in range(60):
            seat = rng.choice(self.seats) if self.seats else {"nation": "England", "name": seat_names[0]}
            self.add("uk-commons", "UK", "national", "House of Commons", pick(rng, {"Con": 60, "Lab": 20, "SNP": 12, "LD": 4, "Oth": 4}),
                     seat["nation"], seat["name"], start=rng.choice(["2010-05-06", "2015-05-07", "2017-06-08", "2019-12-12"]), end="2024-05-30")
        self.lords = [self.add("uk-lords", "UK", "national", "House of Lords", pick(rng, {"Con": 30, "Lab": 28, "XB": 25, "LD": 10, "Oth": 7}),
                               start=day_between(rng, "1999-01-01", "2025-06-30")) for _ in range(200)]
        for _ in range(10):
            self.add("uk-lords", "UK", "national", "House of Lords", pick(rng, {"Con": 40, "Lab": 30, "XB": 30}), start="2001-06-01",
                     end=day_between(rng, "2017-01-01", "2026-06-30"))

        # ---- United Kingdom, the devolved parliaments
        self.devolved = []
        for body, nation, n, mix in [
            ("Scottish Parliament", "Scotland", 129, {"SNP": 48, "Con": 22, "Lab": 18, "Grn": 6, "LD": 6}),
            ("Senedd", "Wales", 60, {"Lab": 50, "Con": 25, "PC": 20, "LD": 2, "Ref": 3}),
            ("Northern Ireland Assembly", "Northern Ireland", 90, {"SF": 30, "DUP": 28, "APNI": 19, "UUP": 10, "SDLP": 9, "Oth": 4}),
        ]:
            for i in range(1, n + 1):
                self.devolved.append(self.add("uk-devolved", "UK", "devolved", body, pick(rng, mix), nation,
                                              f"Invented seat {i:03d} (test data)", start=rng.choice(["2016-05-05", "2021-05-06", "2022-05-05"])))

        # ---- three name clashes, so the linker's caution shows up in the preview
        us_house = [p for p in self.shards["us-federal"] if p["body"] == "US House" and p["current"]]
        backbench = [m for m in self.mps if not any(r["title"] for r in m["roles"])]
        self.twin_abroad = (us_house[3], backbench[5] if len(backbench) > 5 else None)   # same name, one in each country
        if self.twin_abroad[1]:
            for p in self.twin_abroad:
                p["name"], p["sort"], p["aliases"] = "Invented Person Samename", "Samename, Invented Person", []
        self.twins_home = (us_house[10], us_house[20])                                   # same name, same country: never linked
        for p in self.twins_home:
            p["name"], p["sort"], p["aliases"] = "Invented Person Doublename", "Doublename, Invented Person", []

    def everyone(self) -> list[dict]:
        return [p for rows in self.shards.values() for p in rows]


# ---------------------------------------------------------------- places and governments

def copy_places() -> tuple[list[dict], list[dict], list[str]]:
    """Use the real geography if it has been fetched; otherwise make a small stand-in and say so."""
    said = []
    real = common.LEDGER / "places"
    (LEDGER / "places").mkdir(parents=True, exist_ok=True)
    for name in ("us_states.json", "us_counties.jsonl", "uk_constituencies.jsonl"):
        if (real / name).exists():
            shutil.copyfile(real / name, LEDGER / "places" / name)
        else:
            said.append(name)
    if "us_states.json" in said:
        write_json(LEDGER / "places" / "us_states.json", [{"code": c, "fips": f, "name": n} for c, f, n in build_step.US_STATES])
    states = read_json(LEDGER / "places" / "us_states.json")
    if "us_counties.jsonl" in said:
        rows = []
        for s in states:
            for i in range(1, 6):
                rows.append({"fips": f"{s['fips']}9{i:02d}", "name": f"Invented County {i:02d} (test data)", "state": s["code"],
                             "pres": {y: {"D": 4000 + 300 * i, "R": 5000 - 200 * i, "total": 9400 + 100 * i} for y in ("2016", "2020", "2024")}})
        write_jsonl(LEDGER / "places" / "us_counties.jsonl", rows)
    if "uk_constituencies.jsonl" in said:
        rows, n = [], 0
        for nation, prefix, count, regions in [("England", "E14", 543, ["North East", "North West", "Yorkshire and the Humber", "East Midlands",
                                                                         "West Midlands", "Eastern", "London", "South East", "South West"]),
                                               ("Scotland", "S14", 57, ["Scotland"]), ("Wales", "W07", 32, ["Wales"]),
                                               ("Northern Ireland", "N05", 18, ["Northern Ireland"])]:
            for i in range(count):
                n += 1
                rows.append({"gss": f"{prefix}99{n:04d}", "name": f"Invented seat {n:03d} (test data)", "nation": nation, "region": regions[i % len(regions)]})
        write_jsonl(LEDGER / "places" / "uk_constituencies.jsonl", rows)
    return states, read_jsonl(LEDGER / "places" / "uk_constituencies.jsonl"), said


def invented_governments() -> tuple[list[dict], bool]:
    """Governments for the preview: real dates and parties if config/governments.yml has any, but never
    a real leader, label or key, because invented promises are about to be filed under them."""
    real = build_step.load_governments(common.CONFIG / "governments.yml")
    if not real:
        real = [{"country": "US", "party": "R", "start": "2017-01-20", "end": "2021-01-20"},
                {"country": "US", "party": "D", "start": "2021-01-20", "end": ""},
                {"country": "UK", "party": "Con", "start": "2016-07-13", "end": "2024-07-05"},
                {"country": "UK", "party": "Lab", "start": "2024-07-05", "end": ""}]
        from_config = False
    else:
        from_config = True
    out, count = [], Counter()
    for g in real:
        if g.get("country") not in ("US", "UK"):
            continue
        count[g["country"]] += 1
        i = count[g["country"]]
        out.append({"key": f"{g['country'].lower()}-invented-{i}", "country": g["country"],
                    "label": f"Invented government {g['country']} {i} (test data)", "leader": "",
                    "party": g.get("party") if g.get("party") in PARTY_NAMES else "Oth",
                    "start": g.get("start") or "2016-01-01", "end": g.get("end") or "", "note": ""})
    ended = [g for g in out if g["country"] == "UK" and g["end"]] or out
    ended[-1]["note"] = "Invented note (test data): pledges made under this government carry over to the next one."
    return out, from_config


# ---------------------------------------------------------------- promises

def make_promises(rng: random.Random, roster: Roster, governments: list[dict], topics: list[str]) -> list[dict]:
    """About 600 invented promises: a quarter rated by invented trackers, half from the site's own
    register with an invented AI assessment, and a quarter in the register still waiting for one."""
    govs = {c: [g for g in governments if g["country"] == c] for c in ("US", "UK")}
    msp = next(p for p in roster.devolved if p["body"] == "Scottish Parliament")
    tx = roster.governors.get("TX") or next(iter(roster.governors.values()))
    # the three latest governments of each country that the config knows (fewer if it lists fewer)
    back = lambda country, k: govs[country][max(0, len(govs[country]) - k)]   # noqa: E731
    n = 0

    # ---- 1. promises rated by seven invented trackers
    plan = [  # tracker, country, government, who made the promises, party, level, area, how many
        ("A", "US", back("US", 3), None, None, "national", "", 30),
        ("B", "US", back("US", 2), None, None, "national", "", 25),
        ("C", "US", back("US", 1), None, None, "national", "", 25),
        ("D", "US", None, tx, tx["party"], "state", tx["area"], 15),
        ("E", "UK", back("UK", 2), None, None, "national", "", 20),
        ("F", "UK", back("UK", 1), None, None, "national", "", 20),
        ("G", "UK", None, msp, msp["party"], "devolved", "Scotland", 15),
    ]
    tracked, updates = [], {}
    for letter, country, gov, who, party, level, area, count in plan:
        tracker = f"Invented tracker {letter} (test data)"
        site = f"https://tracker-{letter.lower()}.{HOST}"
        finished = bool(gov and gov["end"])
        start = gov["start"] if gov else "2019-01-10"
        last = gov["end"] if finished else DAY
        maker = (who or roster.leaders[gov["key"]])["name"]
        for _ in range(count):
            n += 1
            topic, phrase = a_topic(rng, topics)
            status = pick(rng, MIX_FINISHED if finished else MIX_CURRENT)
            label = rng.choice(STATUS_LABELS[status]) if rng.random() > 0.04 else "On hold (test data)"
            made = min(day_between(rng, shift(start, -200), shift(start, 30)), DAY)
            updated = min(day_between(rng, shift(start, 120), last), DAY)
            p = schema.promise(
                title=f"Invented promise {n:04d} about {phrase} (test data)",
                made_by=maker, status_label=label, tracker=tracker, url=f"{site}/promise/{n:04d}",
                quote=f"Invented quote {n:04d}: we will act on {phrase} within the first two years (test data)" if rng.random() < 0.6 else "",
                made_on=made if rng.random() < 0.7 else "", updated_on=updated, country=country, area=area,
                party=party or gov["party"], gov=gov["key"] if gov else "", topic=topic if rng.random() < 0.7 else "",
                via=f"invented-tracker-{letter.lower()}", source_made=f"{site}/source/{n:04d}" if rng.random() < 0.4 else "", level=level)
            p["first_seen"], p["last_seen"], p["retrieved"] = "2026-12-01", "2026-12-01", "2026-12-01T06:00:00Z"
            tracked.append(p)
            steps, when = [], made
            for k in range(rng.choice([0, 0, 1, 1, 2, 3])):      # the tracker's own dated updates, oldest first
                when = day_between(rng, when, updated)
                step_label = "Not Yet Rated" if k == 0 else "In the Works"
                steps.append({"date": when, "status_label": step_label, "status": schema.norm_status(step_label),
                              "title": f"Invented update {n:04d}-{k + 1} (test data)", "url": f"{site}/promise/{n:04d}/update-{k + 1}"})
            updates[p["id"]] = steps
        ledger_store.upsert_promises([p for p in tracked if p["tracker"] == tracker], f"invented-tracker-{letter.lower()}",
                                     {p["id"]: updates[p["id"]] for p in tracked if p["tracker"] == tracker}, root=LEDGER)
    # A later run finds that some ratings have moved, which is what writes "change" lines to the history.
    for letter in "ABCDEFG":
        mine = [dict(p) for p in tracked if p["tracker"] == f"Invented tracker {letter} (test data)"]
        for p in mine:
            if p["status"] in ("in-progress", "not-rated", "stalled") and rng.random() < 0.3 and p["updated_on"] < DAY:
                label = rng.choice(["Promise Kept", "Promise Broken", "Compromise", "Stalled"])
                if label != p["status_label"]:
                    p["status_label"], p["status"] = label, schema.norm_status(label)
                    p["updated_on"] = day_between(rng, p["updated_on"], DAY)
        ledger_store.upsert_promises(mine, f"invented-tracker-{letter.lower()}", root=LEDGER)

    # ---- 2. the register: promises taken from six invented documents, with no tracker's rating
    register, awaiting = [], set()
    for country in ("US", "UK"):
        for k in (3, 2, 1):
            gov = back(country, k)
            leader = roster.leaders[gov["key"]]["name"]
            document = f"https://documents.{HOST}/programme-{gov['key']}-{k}"
            made = min(shift(gov["start"], -30), DAY)
            for _ in range(75):
                n += 1
                topic, phrase = a_topic(rng, topics)
                p = schema.promise(
                    title=f"Invented promise {n:04d} about {phrase} (test data)",
                    made_by=leader if rng.random() < 0.8 else "Invented governing party (test data)", status_label="",
                    tracker=REGISTER, url=document, uid=f"invented-{n:04d}", source_made=document,
                    quote=f"Invented quote {n:04d}: we will act on {phrase} within the first two years (test data)",
                    made_on=made, country=country, party=gov["party"], gov=gov["key"], topic=topic, via="promise-ledger-register",
                    tracker_url=f"https://tracker-a.{HOST}/promise/{n:04d}" if rng.random() < 0.25 else "",
                    said_in=f"Invented programme for government, page {rng.randint(2, 90)} (test data)",
                    deadline=shift(gov["start"], 365 * (2 + n % 3)) if n % 3 == 0 else "", deadline_note="end of the term" if n % 3 == 1 else "")
                p["first_seen"], p["last_seen"], p["retrieved"] = "2026-10-01", "2026-10-01", "2026-10-01T06:00:00Z"
                register.append(p)
                if rng.random() < 1 / 3:
                    awaiting.add(p["id"])                         # in the register, not yet assessed
    ledger_store.upsert_promises(register, "promise-ledger-register", root=LEDGER)

    # ---- 3. the AI pass's assessments, and the history lines it leaves behind
    gov_by_key = {g["key"]: g for g in governments}
    assessments, lines = {}, []
    both = rng.sample(tracked, 12)                               # a tracker AND an assessment: the tracker's rating must win
    for k, p in enumerate([r for r in register if r["id"] not in awaiting] + both, 1):
        finished = bool(gov_by_key.get(p["gov"], {}).get("end"))
        status = pick(rng, MIX_FINISHED if finished else MIX_CURRENT)
        run = day_between(rng, "2026-10-20", DAY)
        evidence = [] if status == "not-rated" and rng.random() < 0.5 else [
            {"title": f"Invented evidence {k:04d}-{j} (test data)", "url": f"https://example.org/invented/evidence/{k:04d}-{j}",
             "kind": rng.choice(["official", "official", "fact-check"]), "opened": run if (k + j) % 4 else ""} for j in range(1, rng.randint(1, 3) + 1)]
        assessments[p["id"]] = {
            "status": status,
            "why": f"Invented assessment {k:04d} (test data): the documents listed below were compared with the wording of the promise.",
            "evidence": evidence, "model": MODEL, "run": run, "reviewed": rng.random() < 0.1, "digest": f"invented-digest-{k:04d}"}
        if rng.random() < 0.2:                                   # an earlier assessment that has since moved
            lines.append({"id": p["id"], "date": day_between(rng, "2026-10-02", "2026-10-19"), "status": "in-progress", "status_label": "",
                          "title": "Invented earlier AI assessment (test data)", "url": "", "kind": "ai-assessment"})
        lines.append({"id": p["id"], "date": run, "status": status, "status_label": "",
                      "title": "Invented AI assessment (test data)", "url": "", "kind": "ai-assessment"})
    write_json(LEDGER / "ai" / "promise_assessments.json", dict(sorted(assessments.items())))
    history = read_jsonl(LEDGER / "promise_history.jsonl") + lines
    history.sort(key=lambda h: (h["id"], h.get("date", ""), h.get("kind", "")))
    write_jsonl(LEDGER / "promise_history.jsonl", history)

    rows = read_jsonl(LEDGER / "promises.jsonl")
    for r in rows:
        r["last_seen"] = DAY                                     # upsert stamps the real date; pin it so runs match
    write_jsonl(LEDGER / "promises.jsonl", rows)
    return rows


# ---------------------------------------------------------------- claims

def claim_days(rng: random.Random, country: str, n: int) -> list[str]:
    """n review dates from 2016 to the invented today: busier in election years and election months."""
    months, weights = [], []
    for year, w in YEAR_WEIGHT.items():
        for month in range(1, 13):
            m = f"{year}-{month:02d}"
            k = w * (0.7 if month == 8 else 0.8 if month == 12 else 1.0)
            if country == "US" and year % 2 == 0 and month in (9, 10, 11):
                k *= 2.2 if year % 4 == 0 else 1.6
            if country == "UK" and m in UK_ELECTION_MONTHS:
                k *= 2.5
            months.append(m)
            weights.append(k)
    out = []
    for m in rng.choices(months, weights=weights, k=n):
        out.append(f"{m}-{rng.randint(1, 20 if m == DAY[:7] else 28):02d}")
    return out


def make_claims(rng: random.Random, roster: Roster, governments: list[dict], topics: list[str], total: int = 9000) -> tuple[list[dict], dict]:
    fed = roster.shards["us-federal"]
    # Who gets checked: a few people very often, most people rarely (as fact-checkers really do).
    pool = {"US": [], "UK": []}                 # (weight, speaker name, area to print or "", person or None)

    def often(country, people, top):
        for rank, p in enumerate(people, 1):
            pool[country].append((top / rank ** 0.8, p, ""))

    us_leaders = [roster.leaders[g["key"]] for g in governments if g["country"] == "US"]
    uk_leaders = [roster.leaders[g["key"]] for g in governments if g["country"] == "UK"]
    for p in us_leaders:
        pool["US"].append((900, p, ""))
    for p in uk_leaders:
        pool["UK"].append((500, p, ""))
    often("US", rng.sample([p for p in fed if p["body"] in ("US Senate", "US House")], 170), 120)
    often("UK", rng.sample(roster.mps, min(130, len(roster.mps))) + rng.sample(roster.lords, 10), 110)
    for p in rng.sample(list(roster.governors.values()), 40) + roster.mayors:
        pool["US"].append((14, p, p["area"]))                      # state and city people are linked only with their state named
    for p in rng.sample([x for x in roster.everyone() if x["level"] == "state" and x["body"] != "Governor"], 30):
        pool["US"].append((4, p, p["area"] if rng.random() < 0.7 else ""))
    for p in rng.sample(roster.devolved, 24):
        pool["UK"].append((10, p, p["area"]))
    for p in roster.twins_home:
        pool["US"].append((12, p, ""))                             # two people, one name: stays unlinked
    if roster.twin_abroad[1]:
        pool["US"].append((12, roster.twin_abroad[0], ""))
        pool["UK"].append((12, roster.twin_abroad[1], ""))
    others = {"US": [("Invented social media posts (test data)", 900), ("Invented viral image (test data)", 380),
                     ("Invented campaign group 01 (test data)", 160), ("Invented party press office A (test data)", 140),
                     ("Invented candidate 01 (test data)", 90), ("Invented chain email (test data)", 60), ("", 25)],
              "UK": [("Invented social media posts (test data)", 420), ("Invented party press office B (test data)", 260),
                     ("Invented campaign group 02 (test data)", 150), ("Invented newspaper column (test data)", 110),
                     ("Invented candidate 02 (test data)", 60), ("", 15)]}
    for country, rows in others.items():
        for name, w in rows:
            pool[country].append((w, name, ""))

    claims, said_by, n = [], Counter(), 0
    share = sum(c["share"] for c in CHECKERS)
    for ch in CHECKERS:
        count = round(total * ch["share"] / share)
        per_country = {c: count // len(ch["countries"]) for c in ch["countries"]}
        batch = []
        for country, k in per_country.items():
            speakers = pool[country]
            weights = [w for w, _s, _a in speakers]
            abroad = pool["UK" if country == "US" else "US"]
            for reviewed in claim_days(rng, country, k):
                n += 1
                # now and then a checker looks at someone from the other country
                _w, who, area = rng.choices(abroad, weights=[w for w, _s, _a in abroad])[0] if rng.random() < 0.03 else rng.choices(speakers, weights=weights)[0]
                person = who if isinstance(who, dict) else None
                speaker = person["name"] if person else who
                if person and person["aliases"] and rng.random() < 0.3:
                    speaker = person["aliases"][0]
                if not area and rng.random() < 0.06:
                    area = rng.choice(list(HOUSE_SEATS)) if country == "US" else rng.choice(build_step.UK_NATIONS)
                if area and country == "US" and rng.random() < 0.25:
                    area = roster.state_name.get(area, area)          # sometimes spelled out: "Texas" for "TX"
                topic, phrase = a_topic(rng, topics)
                given = [] if rng.random() < 0.55 else [topic] + ([rng.choice(topics)] if rng.random() < 0.15 else [])
                if given and rng.random() < 0.04:
                    given.append("Invented source tag (test data)")
                c = schema.claim(
                    text=f"Invented claim {n:04d} about {phrase} (test data)", speaker=speaker,
                    rating_label=pick(rng, ch["labels"]), checker=ch["name"],
                    url=f"https://{ch['slug']}.{HOST}/{reviewed[:4]}/{reviewed[5:7]}/claim-{n:04d}",
                    title=f"Invented fact-check {n:04d}: what the published figures show on {phrase} (test data)",
                    said_on=shift(reviewed, -rng.randint(1, 21)) if rng.random() < 0.88 else "",
                    reviewed_on=(reviewed[:7] if ch.get("monthly") and n % 2 else reviewed) if rng.random() < 0.985 else "", country=country, area=area,
                    via=f"invented-{ch['slug']}", checker_site=f"{ch['slug']}.{HOST}" if rng.random() < 0.9 else "",
                    topics=list(dict.fromkeys(given)),
                    context=rng.choice(["Invented speech (test data)", "Invented interview (test data)", "Invented post (test data)", ""]))
                c["first_seen"], c["last_seen"], c["retrieved"] = reviewed, DAY, STAMP
                batch.append(c)
                if person:
                    said_by[person["id"]] += 1
        ledger_store.upsert_claims(batch, f"invented-{ch['slug']}", root=LEDGER)
        claims.extend(batch)
    return claims, said_by


# ---------------------------------------------------------------- official figures and pairs

def make_series(rng: random.Random) -> dict[str, dict]:
    out = {}
    for i, (key, country, geography, what, topic, units, frequency, value, step, floor) in enumerate(SERIES, 1):
        periods = []
        for year in range(2014, 2027):                           # starts before 2015 on purpose: the build must trim it
            if frequency == "monthly":
                periods += [f"{year}-{m:02d}" for m in range(1, 13) if (year, m) <= (2026, 11)]
            elif frequency == "quarterly":
                periods += [f"{year}-Q{q}" for q in range(1, 5) if (year, q) <= (2026, 3)]
            else:
                periods += [str(year)] if year <= 2025 else []
        points = []
        for period in periods:
            value = max(floor, value + rng.gauss(0, step))
            points.append([period, round(value, 1 if abs(value) < 1000 else 0)])
        out[key] = {"key": key, "country": country, "geography": geography,
                    "name": f"Invented series {i:02d}: {what} (test data)", "topic": topic,
                    "publisher": f"Invented statistics office {country} (test data)",
                    "page_url": f"https://statistics.{HOST}/{key}", "units": units, "frequency": frequency,
                    "caveats": "Invented caveat (test data): figures are revised a month after they first appear.",
                    "points": points}
        write_json(LEDGER / "series" / f"{key}.json", out[key])
    return out


def make_pairs(rng: random.Random, roster: Roster, governments: list[dict], series: dict[str, dict]) -> list[dict]:
    pairs = []
    plan = [("invented-uk-prices", "at_or_below"), ("invented-uk-waiting-list", "at_or_below"), ("invented-uk-homes", "at_or_above"),
            ("invented-uk-net-migration", "at_or_below"), ("invented-us-prices", "at_or_below"), ("invented-us-jobs", "at_or_above"),
            ("invented-us-border", "at_or_below"), ("invented-us-deficit", "at_or_below")]
    for i, (key, direction) in enumerate(plan, 1):
        s = series[key]
        recent = [g for g in governments if g["country"] == s["country"]][-3:]      # pledges from the last few governments
        gov = rng.choice(recent)
        made = min(shift(gov["start"], rng.randint(20, 400)), DAY)
        base = next((v for p, v in s["points"] if p[:4] >= made[:4]), s["points"][-1][1])
        target = round(base * (0.8 if direction == "at_or_below" else 1.15), 1)
        pairs.append({
            "id": f"pair_invented_{i:02d}", "country": s["country"], "gov": gov["key"], "government": gov["label"], "party": gov["party"],
            "title": f"Invented pledge {i:02d}: {s['name'].split(': ')[1].replace(' (test data)', '')} {direction.replace('_', ' ')} {target} {s['units']} (test data)",
            "quote": f"Invented quote {i:02d}: we will get this to {target} {s['units']} (test data)",
            "speaker": roster.leaders[gov["key"]]["name"], "date_made": made, "source_url": f"https://speeches.{HOST}/pledge-{i:02d}",
            "target_value": target, "target_unit": s["units"], "target_direction": direction,
            "deadline": shift(made, 365 * rng.choice([1, 2, 4])), "baseline_date": made[:8] + "01",
            "series": {"source": s["publisher"], "id": key, "url": s["page_url"], "units": s["units"], "frequency": s["frequency"], "name": s["name"]},
            "series_key": key,
            "note": "Invented note (test data): the pledge named this measure and this date.",
            "caveats": "Invented caveat (test data): the published series was rebased during this period.",
            "tracker_url": f"https://tracker-a.{HOST}/pledge-{i:02d}" if i % 2 else ""})
    write_json(LEDGER / "pairs.json", {"pairs": pairs})
    return pairs


# ---------------------------------------------------------------- interviews

def make_interviews(rng: random.Random, roster: Roster, governments: list[dict], claims: list[dict], series: dict[str, dict]) -> list[dict]:
    by_speaker = defaultdict(list)
    for c in claims:
        by_speaker[c["speaker"]].append(c)
    us = [roster.leaders[g["key"]] for g in governments if g["country"] == "US"]
    uk = [roster.leaders[g["key"]] for g in governments if g["country"] == "UK"]
    senators = [p for p in roster.shards["us-federal"] if p["body"] == "US Senate"]
    senator = next((p for p in senators if by_speaker.get(p["name"])), senators[0])
    guests = [[us[-1]], [uk[-1]], [senator], [uk[0], roster.mps[40 % len(roster.mps)]], [roster.governors.get("CA") or us[0]], [us[0]]]
    sizes = [150, 120, 60, 96, 75, 132]
    out = []
    for i, (who, size) in enumerate(zip(guests, sizes), 1):
        iv_id = f"iv_invented{i:02d}"
        host = f"Invented presenter {i:02d} (test data)"
        date = day_between(rng, "2026-09-01", "2026-12-15")
        statements, t = [], 0.0
        verdict_n = 0
        for j in range(size):
            guest = who[(j // 2) % len(who)]
            asking = j % 2 == 0
            topic = rng.choice(list(TOPIC_PHRASES))
            phrase = rng.choice(TOPIC_PHRASES[topic])
            st = {"i": j}
            if i != 5:                                            # one interview has no timings: `t` is optional
                st["t"] = round(t, 1)
            t += rng.uniform(4, 28)
            st["speaker"] = host if asking else guest["name"]
            st["person_id"] = None
            if asking:
                st.update({"text": f"Invented question {j:03d}: what do you say to people worried about {phrase}? (test data)",
                           "checkworthy": False, "ai": None})
                statements.append(st)
                continue
            text = f"Invented statement {j:03d} about {phrase} (test data)"
            if j == 7:                                            # one as long as a statement may be, to test the layout
                text = (text + " " + "and the invented figures went up and then down again " * 8)[:399].rstrip() + "."
            st["text"] = text
            st["checkworthy"] = rng.random() < 0.5
            if not st["checkworthy"]:
                st["ai"] = None
                statements.append(st)
                continue
            mine = by_speaker.get(guest["name"]) or claims
            matches = []
            if rng.random() < 0.55:
                for c in rng.sample(mine, min(len(mine), rng.randint(1, 3))):
                    matches.append({"claim_id": c["id"], "sim": round(rng.uniform(0.62, 0.95), 2), "text": c["text"], "rating": c["rating"],
                                    "rating_label": c["rating_label"], "checker": c["checker"], "url": c["url"], "reviewed_on": c["reviewed_on"]})
                matches.sort(key=lambda m: -m["sim"])
            st["matches"] = matches
            if rng.random() < 0.1:
                st["ai"] = None                                   # picked out as checkable but not assessed yet
                statements.append(st)
                continue
            verdict_n += 1
            verdict = pick(rng, {"supported": 35, "mixed": 20, "contradicted": 25, "no-evidence": 20})
            evidence = []
            if verdict != "no-evidence":
                if matches:
                    c = matches[0]
                    evidence.append({"title": f"Invented fact-check cited as evidence {verdict_n:03d} (test data)", "url": c["url"], "kind": "fact-check"})
                if rng.random() < 0.55 or not evidence:
                    s = series[rng.choice(list(series))]
                    period, published = rng.choice(s["points"][-18:])
                    tolerance = round(max(0.1, abs(published) * 0.02), 1)
                    agrees = verdict == "supported" or (verdict == "mixed" and rng.random() < 0.5)
                    claimed = round(published + (rng.uniform(-1, 1) * tolerance if agrees else rng.choice([-1, 1]) * tolerance * rng.uniform(2, 6)), 1)
                    evidence.append({"kind": "official-data", "title": s["name"], "url": s["page_url"],
                                     "data": {"series": s["key"], "claimed": claimed, "published": published, "unit": s["units"],
                                              "period": period, "tolerance": tolerance, "agrees": abs(claimed - published) <= tolerance + 1e-9}})
                if rng.random() < 0.25:
                    evidence.append({"title": f"Invented vote record {verdict_n:03d} (test data)", "url": f"https://records.{HOST}/vote-{i}-{verdict_n:03d}", "kind": "official"})
                if rng.random() < 0.15:
                    evidence.append({"title": f"Invented earlier statement {verdict_n:03d} (test data)", "url": f"https://records.{HOST}/said-{i}-{verdict_n:03d}", "kind": "earlier-statement"})
            st["ai"] = {"verdict": verdict, "confidence": round(rng.uniform(0.5, 0.95), 2),
                        "why": f"Invented reasoning {verdict_n:03d} (test data): the statement was compared with the sources listed below.",
                        "evidence": evidence, "model": MODEL, "run": DAY, "reviewed": rng.random() < 0.1}
            statements.append(st)
        licence = "excerpts" if i in (4, 5) else "open"
        if licence == "excerpts":                                # not openly licensed: only the checked statements are kept
            statements = [st for st in statements if st.get("ai")]
        iv = {"id": iv_id, "title": f"Invented interview {i:02d} with {' and '.join(p['name'] for p in who)} (test data)", "date": date,
              "outlet": f"Invented outlet {'ABC'[i % 3]} (test data)", "source_url": f"https://video.{HOST}/interview-{i:02d}",
              "licence": licence,
              "speakers": [{"name": host, "person_id": None}] + [{"name": p["name"], "person_id": None} for p in who],
              "summary": f"Invented summary {i:02d} (test data): {verdict_n} of the statements were assessed against the sources found.",
              "model": MODEL, "generated": STAMP, "statements": statements}
        write_json(LEDGER / "interviews" / f"{iv_id}.json", iv)
        out.append(iv)
    return out


# ---------------------------------------------------------------- reaction, summaries, search index, run report

def make_reaction(rng: random.Random, most_checked: list[dict], interviews: list[dict]) -> None:
    def source(letter: str, query: str, scale: int, end: str = DAY) -> dict:
        days = []
        for k in range(23):
            day = shift(end, k - 22)
            total = max(0, int(rng.gauss(scale, scale * 0.35)))
            pos = int(total * rng.uniform(0.15, 0.4))
            neg = int(total * rng.uniform(0.2, 0.5))
            days.append([day, pos, total - pos - neg, neg])
        return {"source": f"Invented network {letter} (test data)", "query": query, "n": sum(d[1] + d[2] + d[3] for d in days),
                "from": days[0][0], "to": days[-1][0], "days": days}

    people = {}
    for k, p in enumerate(most_checked[:40]):
        people[p["id"]] = [source("A", f'"{p["name"]}"', rng.choice([60, 25, 12, 6]))]
        if k % 3 == 0:
            people[p["id"]].append(source("B", f'"{p["name"]}"', 1))             # far too few posts to chart
    talks = {iv["id"]: [source("C", iv["source_url"], rng.choice([20, 8, 1]), shift(iv["date"], 5))] for iv in interviews}
    attention = {p["id"]: {"source": "Invented encyclopedia page views (test data)", "article": p["name"],
                           "days": [[shift(DAY, k - 22), max(0, int(rng.gauss(900, 400)))] for k in range(23)]} for p in most_checked[:25]}
    write_json(LEDGER / "reaction.json", {
        "model": "invented-tone-model (test data)", "updated": STAMP, "min_sample": 50,
        "caveat": "Invented caveat (test data): the tone of public posts is not a measure of who is right.",
        "people": people, "interviews": talks, "attention": attention})


def make_summaries(rng: random.Random, most_checked: list[dict], said_by: Counter, promises: list[dict], roster: Roster,
                   governments: list[dict], states: list[dict]) -> None:
    made_by = Counter(p["made_by"] for p in promises)
    entry = lambda about, claims, promises_: {  # noqa: E731
        "text": f"Invented summary (test data): {about} has {claims} fact-checked claims and {promises_} tracked promises in this invented record.",
        "model": MODEL, "generated": STAMP, "basis": {"claims": claims, "promises": promises_}}
    people = {p["id"]: entry(p["name"], said_by[p["id"]], made_by[p["name"]]) for p in most_checked[:80]}
    places = {f"US-{s['code']}": entry(s["name"], rng.randint(0, 60), rng.randint(0, 8)) for s in states}
    places.update({f"UK-{n}": entry(n, rng.randint(20, 400), rng.randint(0, 50)) for n in build_step.UK_NATIONS})
    govs = {g["key"]: entry(g["label"], said_by[roster.leaders[g["key"]]["id"]], made_by[roster.leaders[g["key"]]["name"]]) for g in governments}
    write_json(LEDGER / "ai" / "summaries.json", {"people": people, "places": places, "governments": govs})
    rows = [{"id": p["id"], "summary": "Invented record summary (test data): " + (f"the tracker rates this “{p['status_label']}”." if p["status_label"]
                                                                                  else "this promise is in the register.")} for p in promises[::3]]
    write_jsonl(LEDGER / "ai" / "record_summaries.jsonl", rows)


def make_corrections(roster: Roster) -> list[dict]:
    """A few invented corrections to the record by invented MPs, in the shape pipeline/corrections.py stores.

    Its own random numbers, so that adding it left every other invented record as it was.
    """
    rng = random.Random(SEED + 1)
    changes = [("fell by 0.6%", "fell by 0.4%"), ("in 2019", "in 2020"), ("£45 million", "£54 million"), ("every invented region", "every invented region but one"),
               ("12 new sites", "two new sites"), ("has been signed", "is due to be signed")]
    speakers, rows = rng.sample(roster.mps, 24), []
    for n in range(1, 97):
        who, day, (was, now) = speakers[int(24 * rng.random() ** 2)], day_between(rng, "2016-01-05", shift(DAY, -3)), rng.choice(changes)
        lead = f"Invented statement {n:03d} (test data) to an invented House. " + "It repeats an invented point so that the text runs on for a while. " * rng.choice([0, 1, 3])
        tail = " An invented sentence follows." if n % 3 else ""
        cid = common.make_id("cor", "invented", str(n))
        rows.append({"id": cid, "date": day, "said_on": shift(day, -rng.randint(1, 20)) if n % 9 else "", "member_name": who["name"], "member_id": None,
                     "person_id": who["id"] if n % 8 else None, "office": "Invented Minister (test data)" if n % 2 else "",
                     "department": "Invented department (test data)" if n % 5 else "", "said": f"{lead}The invented figure {was} this year.{tail}",
                     "corrected": f"{lead}The invented figure {now} this year.{tail}", "subject": f"Invented subject {n:03d} (test data)" if n % 7 else "",
                     "url": f"https://hansard.{HOST}/corrections/{cid}", "retrieved": DAY})
    for year in sorted({r["date"][:4] for r in rows}):
        write_jsonl(LEDGER / "corrections" / f"{year}.jsonl", sorted((r for r in rows if r["date"][:4] == year), key=lambda r: (r["date"], r["id"])))
    write_json(LEDGER / "corrections" / "state.json", {"about": "Invented (test data).", "done": [["2016-06-01", shift(DAY, -21)]],
                                                       "latest": [shift(DAY, -20), DAY], "unread": {"2021-03-02": 2}}, pretty=True)
    return rows


def make_search(rng: random.Random, claims: list[dict], n: int = 500, dim: int = 384) -> None:
    """A small matcher index, split by year as the real one is. The model named is the one the page loads,
    but these vectors are random directions: enough to exercise the page, meaningless as a search."""
    by_year: dict[int, list[dict]] = defaultdict(list)
    for c in sorted(rng.sample(claims, min(n, len(claims))), key=lambda c: c["id"]):
        by_year[int((c["reviewed_on"] or c["said_on"] or c["first_seen"])[:4])].append(c)
    (LEDGER / "search").mkdir(parents=True, exist_ok=True)
    for year, rows in by_year.items():
        blob = array("b")
        for _ in rows:
            v = [rng.gauss(0, 1) for _ in range(dim)]
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            blob.extend(max(-127, min(127, round(127 * x / norm))) for x in v)
        (LEDGER / "search" / f"{year}.bin").write_bytes(blob.tobytes())
        write_json(LEDGER / "search" / f"{year}.json", {"year": year, "rows": [
            [c["id"], c["text"], c["rating"], c["rating_label"], c["checker"], c["url"], c["speaker"], c["reviewed_on"]] for c in rows]})
    write_json(LEDGER / "search" / "index.json", {
        "model": "Xenova/bge-small-en-v1.5", "revision": "main", "pooling": "cls", "dim": dim, "quant": "int8",
        "years": [{"year": y, "n": len(by_year[y])} for y in sorted(by_year, reverse=True)]})


def make_status() -> None:
    """An invented run report beside the invented data, so the page that lists the sources has something to show."""
    sources = {f"Invented source {x} (test data)": {"ok": True, "ran": STAMP, "last_success": STAMP, "error": "", "records": 1200 + 37 * i}
               for i, x in enumerate("ABCDE")}
    sources["Invented source F (test data)"] = {"ok": False, "ran": STAMP, "last_success": "2026-12-13T06:00:00Z",
                                                "error": "Invented failure (test data): the site did not answer in time"}
    write_json(SITE / "data" / "status.json", {"generated": STAMP, "sources": dict(sorted(sources.items()))}, pretty=True)


# ---------------------------------------------------------------- the safety checks

def refuse_if_anything_looks_real(roster: Roster, governments: list[dict], promises: list[dict], claims: list[dict], interviews: list[dict],
                                  corrections: list[dict] = ()) -> None:
    """Stop before the build if any invented record could be read as being about a real person."""
    marked = lambda s: "invented" in s.lower() or "(test data)" in s.lower()   # noqa: E731
    problems = []
    for p in roster.everyone():
        if not p["name"].startswith("Invented Person ") or not p["id"].split(":")[1].lower().startswith("inv"):
            problems.append(f"roster entry is not marked as invented: {p['id']} {p['name']!r}")
    for g in governments:
        if not marked(g["label"]) or "invented" not in g["key"] or not g["leader"].startswith("Invented Person "):
            problems.append(f"government is not marked as invented: {g}")
    texts = [(f"claim {c['id']}", c[k]) for c in claims for k in ("text", "speaker", "title", "checker", "context") if c[k]]
    texts += [(f"promise {p['id']}", p[k]) for p in promises for k in ("title", "made_by", "tracker", "quote") if p[k] and p[k] != REGISTER]
    texts += [(f"correction {r['id']}", r[k]) for r in corrections for k in ("member_name", "said", "corrected", "subject", "office", "department", "url") if r[k]]
    for a in (read_json(LEDGER / "ai" / "promise_assessments.json") or {}).values():
        texts += [("promise assessment", a["why"]), ("promise assessment", a["model"])] + [("promise assessment", e["title"]) for e in a["evidence"]]
    for iv in interviews:
        texts += [(iv["id"], iv[k]) for k in ("title", "outlet", "summary")]
        texts += [(iv["id"], s["name"]) for s in iv["speakers"]]
        for st in iv["statements"]:
            texts += [(iv["id"], st["text"]), (iv["id"], st["speaker"])]
            if st.get("ai"):
                texts += [(iv["id"], st["ai"]["why"]), (iv["id"], st["ai"]["model"])] + [(iv["id"], e["title"]) for e in st["ai"]["evidence"]]
    problems += [f"{where}: text is not marked as invented: {text!r}" for where, text in texts if not marked(text)]
    # and nobody in the invented roster may share a name or an id with anyone in the real one
    real_names, real_ids = set(), set()
    for f in sorted((common.LEDGER / "people").glob("*.jsonl")):
        for p in read_jsonl(f):
            real_ids.add(p.get("id"))
            real_names.update(name_key(x) for x in [p.get("name", "")] + list(p.get("aliases") or []))
    for p in roster.everyone():
        if p["id"] in real_ids or name_key(p["name"]) in real_names:
            problems.append(f"invented roster entry clashes with the real roster: {p['id']} {p['name']!r}")
    if problems:
        print("\n".join(problems[:20]))
        raise SystemExit(f"make_preview stopped: {len(problems)} invented record(s) could be mistaken for real ones. Nothing was built.")


def link_site() -> list[str]:
    """Make tests/preview/site a copy of docs/ by linking every entry except data/, so page edits show at once."""
    SITE.mkdir(parents=True, exist_ok=True)
    docs = ROOT / "docs"
    for old in SITE.iterdir():
        if old.is_symlink() and not (docs / old.name).exists():
            old.unlink()                                          # a page that has since been removed from docs/
    made = []
    for entry in sorted(docs.iterdir()):
        if entry.name == "data":
            continue
        link = SITE / entry.name
        target = os.path.relpath(entry, SITE)
        if link.is_symlink():
            if os.readlink(link) == target:
                continue
            link.unlink()
        elif link.exists():
            print(f"left alone: {link} exists and is not a link")
            continue
        link.symlink_to(target, target_is_directory=entry.is_dir())
        made.append(entry.name)
    return made


# ---------------------------------------------------------------- run

def shown(path: Path) -> str:
    """A path as the person running this would type it."""
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def write_ledger() -> dict:
    """Write the whole invented ledger under tests/preview/ledger and say what went into it."""
    rng = random.Random(SEED)
    if LEDGER.exists():
        shutil.rmtree(LEDGER)                                     # only ever the invented ledger; the site folder stays in place
    LEDGER.mkdir(parents=True)

    states, seats, missing = copy_places()
    if missing:
        print(f"NOTE: ledger/places has no {', '.join(missing)} yet, so a small invented stand-in was made. "
              f"Run this again once the real geography is there.")
    else:
        print("Geography: copied the real states, counties and constituencies from ledger/places (the people and records are invented).")
    governments, from_config = invented_governments()
    print(f"Governments: {len(governments)} invented, " + ("with the dates and parties of config/governments.yml but invented names and leaders."
                                                           if from_config else "two per country (config/governments.yml is empty)."))
    topics = build_step.Topics(common.CONFIG / "topics.yml").names or list(TOPIC_PHRASES)

    roster = Roster(rng, states, seats)
    roster.build(governments)
    for g in governments:
        g["leader"] = roster.leaders[g["key"]]["name"]
    for shard, rows in sorted(roster.shards.items()):
        write_jsonl(LEDGER / "people" / f"{shard}.jsonl", rows)
    (LEDGER / "governments.yml").write_text("# Invented governments for the preview (test data). Written by tests/make_preview.py.\n"
                                            + yaml.safe_dump(governments, sort_keys=False, allow_unicode=True), encoding="utf-8")

    promises = make_promises(rng, roster, governments, topics)
    claims, said_by = make_claims(rng, roster, governments, topics)
    series = make_series(rng)
    make_pairs(rng, roster, governments, series)
    interviews = make_interviews(rng, roster, governments, claims, series)
    by_id = {p["id"]: p for p in roster.everyone()}
    most_checked = [by_id[pid] for pid, _n in sorted(said_by.items(), key=lambda kv: (-kv[1], kv[0]))]
    make_reaction(rng, most_checked, interviews)
    make_summaries(rng, most_checked, said_by, promises, roster, governments, states)
    make_search(rng, claims)
    refuse_if_anything_looks_real(roster, governments, promises, claims, interviews, make_corrections(roster))
    return {"people": len(roster.everyone()), "promises": len(promises), "claims": len(claims), "interviews": len(interviews), "series": len(series)}


def stamp_ai_digests() -> None:
    """Give the invented AI summaries and promise assessments the digests of the invented records they are about.

    build.py publishes AI-written text only while its stored digest is the one pipeline/ai_queue.py works
    out from today's records, so anything written from records that have since changed drops out. Without
    this step the whole invented set would count as out of date and the preview would show none of it.
    """
    import ai_queue
    current = {it["id"]: it["digest"] for it in ai_queue.promise_items(LEDGER)}
    path = LEDGER / "ai" / "promise_assessments.json"
    write_json(path, {k: {**v, "digest": current.get(k, v.get("digest"))} for k, v in (read_json(path) or {}).items()})
    built = build_step.Build(LEDGER, SITE / "data", preview=True, governments=LEDGER / "governments.yml").prepare()
    digests = {(it["kind"], it["id"]): it["digest"] for it in ai_queue.summary_items(built.files.get, minimum=False)[0]}
    kind = {"people": "person", "places": "place", "governments": "government"}
    path = LEDGER / "ai" / "summaries.json"
    write_json(path, {sec: {k: {**v, "digest": digests.get((kind[sec], k), "invented-digest-none")} for k, v in entries.items()}
                      for sec, entries in (read_json(path) or {}).items()})


def main() -> int:
    started = time.time()
    made = write_ledger()
    stamp_ai_digests()
    make_status()
    print(f"Invented ledger written to {shown(LEDGER)} in {time.time() - started:.1f}s: {made['people']:,} people, "
          f"{made['promises']:,} promises, {made['claims']:,} claims, {made['interviews']} interviews, {made['series']} series.\n")

    build_started = time.time()
    done = subprocess.run([sys.executable, str(ROOT / "pipeline" / "build.py"), "--ledger", str(LEDGER), "--out", str(SITE / "data"),
                           "--preview", "--governments", str(LEDGER / "governments.yml")])
    if done.returncode:
        print(f"build.py stopped with status {done.returncode}")
        return done.returncode
    print(f"\nBuild of the preview took {time.time() - build_started:.1f}s.")
    linked = link_site()
    files = sorted(((f.stat().st_size, f.relative_to(SITE).as_posix()) for f in (SITE / "data").rglob("*") if f.is_file()), reverse=True)
    print("Largest data files: " + ", ".join(f"{name} {size / 1e6:.2f} MB" for size, name in files[:5]))
    print(f"Site: {shown(SITE)} links to {len([e for e in (ROOT / 'docs').iterdir() if e.name != 'data'])} entries of docs/"
          + (f" ({len(linked)} new)" if linked else "") + f". Serve it with:  python -m http.server -d {shown(SITE)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

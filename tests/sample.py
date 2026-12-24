"""A tiny hand-made ledger for the tests. Every name in it is made up.

    ledger = sample.tiny_ledger(tmp_path)          # writes tmp_path/ledger and returns its path
    build = sample.run_build(ledger, tmp_path / "out")

The records are small enough to check by eye, and between them they exercise each rule of the build:
a senator linked by name and title, a state legislator who is linked only when the state is named,
a President whose words are not filed under any state, an MP matched to a seat by its exact name,
a promise rated by a tracker, one rated by the AI pass, one waiting, and one with both.
"""
from __future__ import annotations

from pathlib import Path

import build as build_step
import ledger as ledger_store
import schema
from common import write_json, write_jsonl

STAMP = {"first_seen": "2024-07-01", "last_seen": "2024-07-01", "retrieved": "2024-07-01T06:00:00Z"}
REGISTER = "Promise ledger register"

TOPICS_YML = """
topics:
  - name: Jobs and pay
    keywords: [unemployment, jobs, wages]
  - name: Tax and spending
    keywords: [tax, taxes, budget]
  - name: Health
    keywords: [hospital, hospitals, "waiting lists", nhs]
  - name: Education
    keywords: [school, schools]
  - name: Economy
    keywords: [inflation, "cost of living"]
  - name: Other
    keywords: []
"""

GOVERNMENTS_YML = """
- key: us-test-1
  country: US
  label: Leaderman 2021 to now
  leader: Pat Leaderman
  party: D
  start: 2021-01-20
  end: ""
  note: A note about this government.
- {key: uk-test-1, country: UK, label: Nobody 2020 to 2022, leader: Nobody Inparticular, party: Con, start: "2020-01-01", end: "2022-01-01"}
"""


def person(pid: str, name: str, body: str, *, level: str = "national", country: str = "US", party: str = "R",
           area: str = "", district: str = "", start: str = "2019-01-03", end: str = "", aliases=(), roles=None,
           title: str = "") -> dict:
    """A roster line in the shape ledger/people holds (DATA.md's person record plus `aliases`)."""
    given, _, family = name.rpartition(" ")
    party_name = {"R": "Republican", "D": "Democratic", "Lab": "Labour", "Con": "Conservative"}.get(party, "Other")
    return {"id": pid, "name": name, "sort": f"{family}, {given}", "country": country, "level": level, "body": body,
            "party": party, "party_name": party_name, "area": area,
            "area_name": {"TX": "Texas", "CA": "California"}.get(area, area), "district": district, "current": end == "",
            "start": start, "end": end,
            "roles": roles or [{"body": body, "party": party, "area": area, "district": district, "start": start, "end": end, "title": title}],
            "ids": {"test": pid.split(":")[1]}, "links": [{"label": "Official site", "url": f"https://example.org/{pid.split(':')[1]}"}],
            "aliases": list(aliases)}


def claim(**kw) -> dict:
    """schema.claim() with fixed dates, so a test can state the exact record it expects."""
    return {**schema.claim(**kw), **STAMP}


def promise(**kw) -> dict:
    return {**schema.promise(**kw), **STAMP}


SENATOR = person("us:T000001", "Ana Testwell", "US Senate", area="TX", aliases=["Ana M. Testwell"])
PRESIDENT = person("us:P000001", "Pat Leaderman", "President", party="D", start="2021-01-20")
GOVERNOR = person("usst:gov-tx", "Gil Governo", "Governor", level="state", party="D", area="TX", start="2023-01-17")
LEGISLATOR = person("usst:leg-tx", "Sam Statehouse", "Texas House", level="state", area="TX", district="12", start="2021-01-12")
FORMER = person("usst:old-tx", "Olga Formerly", "Texas Senate", level="state", area="TX", district="3", start="2017-01-10", end="2021-01-12")
MP = person("uk:101", "Mona Member", "House of Commons", country="UK", party="Lab", area="Wales", district="Ynys Mon", start="2024-07-04")
NEAR_MISS = person("uk:102", "Alan Nearmiss", "House of Commons", country="UK", party="Con", area="England", district="Aldershot North", start="2024-07-04")


def write_roster(ledger: Path, shards: dict[str, list[dict]]) -> None:
    for shard, rows in shards.items():
        write_jsonl(ledger / "people" / f"{shard}.jsonl", rows)


def tiny_claims() -> list[dict]:
    one = "Checker One"
    return [
        claim(text="Unemployment fell to a record low last year.", speaker="Sen. Ana Testwell", rating_label="Mostly True", checker=one,
              url="https://checker.example.org/a1", title="Did unemployment fall?", said_on="2024-03-01", reviewed_on="2024-03-05",
              country="US", via="one", context="a speech"),
        claim(text="The state built 500 new schools.", speaker="Sam Statehouse", rating_label="False", checker=one,
              url="https://checker.example.org/a2", reviewed_on="2024-04-10", country="US", area="Texas", topics=["Education"], via="one"),
        claim(text="Rainfall was unusual this spring.", speaker="Sam Statehouse", rating_label="Pants on Fire!", checker=one,
              url="https://checker.example.org/a3", reviewed_on="2023-11-02", country="US", via="one"),
        claim(text="We cut every tax, balanced the budget, beat inflation and opened a hospital with new jobs.", speaker="Pat Leaderman",
              rating_label="Half True", checker=one, url="https://checker.example.org/a4", reviewed_on="2024-05-01", country="US", via="one"),
        claim(text="Wages have doubled in my constituency.", speaker="Mona Member", rating_label="Nonsense", checker="Checker Two",
              url="https://www.checker-two.example.org/b1", reviewed_on="2024-06-01", country="UK", via="two"),
        claim(text="A photo shows a flooded stadium.", speaker="Viral posts", rating_label="False", checker=one,
              url="https://checker.example.org/a6", country="US", via="one"),
    ]


def tiny_promises() -> tuple[list[dict], dict]:
    """Four promises, and the tracker's dated updates for the first."""
    doc = "https://documents.example.org/programme"
    first = promise(title="Cut hospital waiting lists", made_by="Pat Leaderman", status_label="In the Works", tracker="Tracker One",
                    url="https://tracker.example.org/p/1", gov="us-test-1", country="US", made_on="2021-02-01", updated_on="2024-02-01",
                    quote="We will cut waiting lists.", via="tracker-one")
    rows = [
        first,
        promise(title="Open ten new schools", made_by="Gil Governo", status_label="", tracker=REGISTER, url=doc, uid="schools",
                source_made=doc, country="US", area="TX", level="state", topic="Education", via="register",
                tracker_url="https://tracker.example.org/p/9"),
        promise(title="Publish the accounts every year", made_by="Gil Governo", status_label="", tracker=REGISTER, url=doc, uid="accounts",
                source_made=doc, country="US", area="TX", level="state", topic="Tax and spending", via="register"),
        promise(title="Freeze rail fares", made_by="The governing party", status_label="Stalled", tracker="Tracker One",
                url="https://tracker.example.org/p/2", gov="uk-test-1", country="UK", updated_on="2021-06-01", topic="Transport", via="tracker-one"),
    ]
    updates = {first["id"]: [{"date": "2021-06-01", "status_label": "Not Yet Rated", "status": "not-rated",
                              "title": "Work has not started", "url": "https://tracker.example.org/p/1/u1"}]}
    return rows, updates


def assessment(status: str = "broken", **kw) -> dict:
    return {"status": status, "why": "The published accounts show the schools were not built.",
            "evidence": [{"title": "State accounts", "url": "https://example.org/accounts", "kind": "official"}],
            "model": "test-model", "run": "2024-06-20", "reviewed": False, "digest": "abc123", **kw}


def tiny_ledger(tmp: Path) -> Path:
    """Write the whole tiny ledger under tmp/ledger and return that folder."""
    ledger = tmp / "ledger"
    write_roster(ledger, {"us-federal": [SENATOR, PRESIDENT], "us-state-TX": [GOVERNOR, LEGISLATOR, FORMER], "uk-commons": [MP, NEAR_MISS]})
    write_json(ledger / "places" / "us_states.json", [{"code": "TX", "fips": "48", "name": "Texas"}, {"code": "CA", "fips": "06", "name": "California"}])
    write_jsonl(ledger / "places" / "us_counties.jsonl", [
        {"fips": "48003", "name": "Andrews County", "state": "TX"},
        {"fips": "48001", "name": "Anderson County", "state": "TX", "cds": ["TX-6"], "pres": {"2024": {"D": 1, "R": 2, "total": 3}}}])
    write_jsonl(ledger / "places" / "uk_constituencies.jsonl", [
        {"gss": "W07000112", "name": "Ynys Môn", "nation": "Wales", "region": "Wales"},
        {"gss": "E14001063", "name": "Aldershot", "nation": "England", "region": "South East"}])
    ledger_store.upsert_claims(tiny_claims(), "one", root=ledger)
    rows, updates = tiny_promises()
    ledger_store.upsert_promises(rows, "tracker-one", updates, root=ledger)
    moved = dict(rows[0], status_label="Promise Kept", status="kept", updated_on="2024-05-01")
    ledger_store.upsert_promises([moved, rows[3]], "tracker-one", root=ledger, complete=False)
    pinned = [dict(r, last_seen=STAMP["last_seen"]) for r in ledger_store.load_promises(ledger).values()]
    write_jsonl(ledger / "promises.jsonl", pinned)                      # upsert stamps today's date; pin it
    # An assessment is published only while its digest is the one ai_queue.py works out for the promise today.
    # rows[1] is in the ledger's own register and gets its real digest. rows[3] is a tracker's promise: the AI
    # pass never assesses those, so a hand-made assessment of one has no current digest and build.py leaves it out.
    import ai_queue
    current = {it["id"]: it["digest"] for it in ai_queue.promise_items(ledger)}
    write_json(ledger / "ai" / "promise_assessments.json", {rows[1]["id"]: assessment("broken", digest=current[rows[1]["id"]]),
                                                             rows[3]["id"]: assessment("kept")})
    (tmp / "topics.yml").write_text(TOPICS_YML, encoding="utf-8")
    (tmp / "governments.yml").write_text(GOVERNMENTS_YML, encoding="utf-8")
    return ledger


def stamp_summaries(ledger: Path, summaries: dict) -> dict:
    """The same summaries, each carrying the digest of the records it is about as they stand now.

    build.py publishes a stored summary only while that digest is current; one about something with
    no records at all gets the digest "none" and is left out.
    """
    import tempfile

    import ai_queue
    with tempfile.TemporaryDirectory() as scratch:
        run_build(ledger, Path(scratch) / "out")
        current = {(it["kind"], it["id"]): it["digest"] for it in ai_queue.summary_items(Path(scratch) / "out", minimum=False)[0]}
    kind = {"people": "person", "places": "place", "governments": "government"}
    return {sec: {k: {**v, "digest": current.get((kind[sec], k), "none")} for k, v in entries.items()} for sec, entries in summaries.items()}


def run_build(ledger: Path, out: Path, *, preview: bool = False, write: bool = True) -> build_step.Build:
    """Build with the test's own topic list and governments, and no alias file."""
    tmp = ledger.parent
    b = build_step.Build(ledger, out, preview=preview, governments=tmp / "governments.yml", topics=tmp / "topics.yml", aliases={}).prepare()
    if write:
        b.write()
    return b

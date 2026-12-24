"""The build (pipeline/build.py) on a tiny hand-made ledger: exact records, the aggregates, and the safety gate."""
import json
import os

import pytest
import yaml

import build as build_step
import common
import ledger as ledger_store
import sample
import validate
from common import read_json, read_jsonl, write_json, write_jsonl

CLAIM_KEYS = ["id", "text", "speaker", "person_id", "said_on", "context", "rating", "rating_label", "checker", "checker_site",
              "url", "title", "reviewed_on", "country", "area", "topics"]


@pytest.fixture
def built(tmp_path):
    """The tiny ledger, built once: (ledger folder, output folder, the Build object)."""
    ledger = sample.tiny_ledger(tmp_path)
    out = tmp_path / "out"
    return ledger, out, sample.run_build(ledger, out)


def load(out, rel):
    return json.loads((out / rel).read_text(encoding="utf-8"))


def snapshot(out):
    return {f.relative_to(out).as_posix(): f.read_bytes() for f in out.rglob("*") if f.is_file()}


def claim_by_url(out, url):
    for f in sorted((out / "claims").glob("2*.json")):
        for c in load(out, f"claims/{f.name}")["claims"]:
            if c["url"] == url:
                return c
    raise AssertionError(f"no claim with url {url}")


# ---------------------------------------------------------------- exact records

def test_exact_output_for_one_claim(built):
    _ledger, out, _b = built
    doc = load(out, "claims/2024.json")
    assert doc["year"] == 2024
    senator_claim = next(c for c in doc["claims"] if c["url"] == "https://checker.example.org/a1")
    assert senator_claim == {
        "id": "c_21a1f093e57e", "text": "Unemployment fell to a record low last year.", "speaker": "Sen. Ana Testwell",
        "person_id": "us:T000001", "said_on": "2024-03-01", "context": "a speech", "rating": "mostly-true",
        "rating_label": "Mostly True", "checker": "Checker One", "checker_site": "checker.example.org",
        "url": "https://checker.example.org/a1", "title": "Did unemployment fall?", "reviewed_on": "2024-03-05",
        "country": "US", "area": "", "topics": ["Jobs and pay"]}
    assert list(senator_claim) == CLAIM_KEYS                       # the order DATA.md gives, and no ledger-only fields
    # newest first; the claim with no date at all is filed by the year it was first seen and comes last
    assert [c["reviewed_on"] for c in doc["claims"]] == ["2024-06-01", "2024-05-01", "2024-04-10", "2024-03-05", ""]


def test_exact_output_for_one_promise(built):
    _ledger, out, _b = built
    promises = load(out, "promises.json")["promises"]
    first = next(p for p in promises if p["url"] == "https://tracker.example.org/p/1")
    assert first == {
        "id": "p_7e0c441ac11c", "title": "Cut hospital waiting lists", "quote": "We will cut waiting lists.",
        "made_by": "Pat Leaderman", "person_id": "us:P000001", "party": "D", "gov": "us-test-1",
        "government": "Leaderman 2021 to now", "country": "US", "area": "", "level": "national", "made_on": "2021-02-01",
        "source_made": "", "status": "kept", "status_label": "Promise Kept", "tracker": "Tracker One",
        "url": "https://tracker.example.org/p/1", "updated_on": "2024-05-01", "topic": "Health", "first_seen": "2024-07-01",
        "rated_by": "tracker", "tracker_url": "", "said_in": "", "deadline": "", "deadline_note": "",
        "history": [
            {"date": "2021-06-01", "status": "not-rated", "status_label": "Not Yet Rated", "title": "Work has not started",
             "url": "https://tracker.example.org/p/1/u1", "kind": "tracker-update"},
            {"date": "2024-02-01", "status": "in-progress", "status_label": "In the Works", "title": "First recorded here",
             "url": "https://tracker.example.org/p/1", "kind": "first-seen"},
            {"date": "2024-05-01", "status": "kept", "status_label": "Promise Kept", "title": "Rating changed from “In the Works”",
             "url": "https://tracker.example.org/p/1", "kind": "change"}]}
    assert [h["date"] for h in first["history"]] == sorted(h["date"] for h in first["history"])     # newest last
    assert [p["title"] for p in promises] == ["Freeze rail fares", "Open ten new schools", "Publish the accounts every year",
                                              "Cut hospital waiting lists"]                        # country, tracker, title


def test_exact_output_for_one_person(built):
    _ledger, out, _b = built
    shard = load(out, "people/us-federal.json")
    assert shard["shard"] == "us-federal"
    senator = next(p for p in shard["people"] if p["id"] == "us:T000001")
    assert senator == {
        "id": "us:T000001", "name": "Ana Testwell", "sort": "Testwell, Ana", "country": "US", "level": "national",
        "body": "US Senate", "party": "R", "party_name": "Republican", "area": "TX", "area_name": "Texas", "district": "",
        "current": True, "start": "2019-01-03", "end": "",
        "roles": [{"body": "US Senate", "party": "R", "area": "TX", "district": "", "start": "2019-01-03", "end": "", "title": ""}],
        "ids": {"test": "T000001"}, "links": [{"label": "Official site", "url": "https://example.org/T000001"}],
        "claims": {"n": 1, "ratings": {"mostly-true": 1}}, "promises": {"n": 0, "statuses": {}}}
    assert "aliases" not in senator
    index = load(out, "people/index.json")
    assert index["cols"] == ["id", "name", "country", "level", "body", "party", "area", "district", "current", "claims", "promises", "shard"]
    assert ["us:T000001", "Ana Testwell", "US", "national", "US Senate", "R", "TX", "", 1, 1, 0, "us-federal"] in index["rows"]
    assert ["usst:old-tx", "Olga Formerly", "US", "state", "Texas Senate", "R", "TX", "3", 0, 0, 0, "us-state-TX"] in index["rows"]
    assert len(index["rows"]) == 7
    record = load(out, "people/records/us-T000001.json")
    assert record == {"id": "us:T000001", "claims": [claim_by_url(out, "https://checker.example.org/a1")], "promises": []}


# ---------------------------------------------------------------- linking and counting

def test_records_are_linked_only_where_the_linker_is_sure(built):
    _ledger, out, b = built
    assert claim_by_url(out, "https://checker.example.org/a2")["person_id"] == "usst:leg-tx"      # the state is named
    assert claim_by_url(out, "https://checker.example.org/a3")["person_id"] is None               # same name, no state
    assert claim_by_url(out, "https://checker.example.org/a6")["person_id"] is None               # "Viral posts"
    assert claim_by_url(out, "https://www.checker-two.example.org/b1")["person_id"] == "uk:101"
    linked = {p["title"]: p["person_id"] for p in load(out, "promises.json")["promises"]}
    assert linked == {"Freeze rail fares": None, "Open ten new schools": "usst:gov-tx",
                      "Publish the accounts every year": "usst:gov-tx", "Cut hospital waiting lists": "us:P000001"}
    assert b.stats["claims_linked"] == 4 and b.stats["promises_linked"] == 3
    assert b.unlinked == {"Sam Statehouse": 1, "Viral posts": 1}
    assert b.unknown_ratings == {"Nonsense": 1} and not b.unknown_statuses
    text = b.summary()
    assert "linked to a person: 4 of 6" in text and "Nonsense" in text and "Viral posts" in text


def test_a_record_file_exists_only_for_someone_with_linked_records(built):
    _ledger, out, _b = built
    assert sorted(f.name for f in (out / "people" / "records").iterdir()) == [
        "uk-101.json", "us-P000001.json", "us-T000001.json", "usst-gov-tx.json", "usst-leg-tx.json"]
    governor = load(out, "people/records/usst-gov-tx.json")
    assert governor["claims"] == [] and len(governor["promises"]) == 2
    counts = {p["id"]: (p["claims"], p["promises"]) for p in load(out, "people/us-state-TX.json")["people"]}
    assert counts["usst:gov-tx"] == ({"n": 0, "ratings": {}}, {"n": 2, "statuses": {"broken": 1, "not-rated": 1}})
    assert counts["usst:leg-tx"] == ({"n": 1, "ratings": {"false": 1}}, {"n": 0, "statuses": {}})


def test_a_check_dated_to_the_month_and_the_two_findings_off_the_scale_are_filed_and_counted(tmp_path):
    ledger = sample.tiny_ledger(tmp_path)
    ledger_store.upsert_claims([
        sample.claim(text="Rents have fallen everywhere.", speaker="Ana Testwell", rating_label="Needs context", checker="Checker One",
                     url="https://checker.example.org/2024/04/rents/", said_on="2024-03-30", reviewed_on="2024-04", country="US", via="one"),
        sample.claim(text="The bridge will pay for itself.", speaker="Ana Testwell", rating_label="No evidence", checker="Checker One",
                     url="https://checker.example.org/2023/12/bridge/", said_on="2024-01-02", reviewed_on="2023-12", country="US", via="one"),
    ], "one", root=ledger)
    out = tmp_path / "out"
    b = sample.run_build(ledger, out)
    # a month alone comes after the days of that month when the newest are first, and before the month that came earlier
    assert [c["reviewed_on"] for c in load(out, "claims/2024.json")["claims"]] == ["2024-06-01", "2024-05-01", "2024-04-10", "2024-04", "2024-03-05", ""]
    assert [c["reviewed_on"] for c in load(out, "claims/2023.json")["claims"]] == ["2023-12", "2023-11-02"]      # filed by the review, not by what was said in 2024
    index = load(out, "claims/index.json")
    assert {"m": "2024-04", "country": "US", "rating": "misleading", "n": 1} in index["by_month"]
    assert {"m": "2023-12", "country": "US", "rating": "unsupported", "n": 1} in index["by_month"]
    assert [r["rating"] for r in index["by_checker_year"] if (r["checker"], r["year"]) == ("Checker One", 2024)] == ["mostly-true", "mixed", "misleading", "false"]
    senator = next(s for s in index["speakers"] if s["person_id"] == "us:T000001")
    assert (senator["first"], senator["last"], senator["n"]) == ("2023-12", "2024-04", 3)
    assert list(senator["ratings"].items()) == [("mostly-true", 1), ("misleading", 1), ("unsupported", 1)]       # in the order of the scale
    texas = next(s for s in load(out, "places/us.json")["states"] if s["code"] == "TX")
    assert texas["claims"] == {"n": 4, "ratings": {"mostly-true": 1, "misleading": 1, "unsupported": 1, "false": 1}}
    assert not b.unknown_ratings.keys() & {"Needs context", "No evidence"}


def test_claims_index_adds_up_exactly(built):
    _ledger, out, _b = built
    index = load(out, "claims/index.json")
    assert index["years"] == [2023, 2024] and index["files"] == {"2023": {"n": 1}, "2024": {"n": 5}}
    assert index["by_month"] == [
        {"m": "2023-11", "country": "US", "rating": "false", "n": 1}, {"m": "2024-03", "country": "US", "rating": "mostly-true", "n": 1},
        {"m": "2024-04", "country": "US", "rating": "false", "n": 1}, {"m": "2024-05", "country": "US", "rating": "mixed", "n": 1},
        {"m": "2024-06", "country": "UK", "rating": "unrated", "n": 1}]                       # the undated claim is in no month
    assert index["by_checker_year"] == [
        {"checker": "Checker One", "year": 2023, "rating": "false", "n": 1}, {"checker": "Checker One", "year": 2024, "rating": "mostly-true", "n": 1},
        {"checker": "Checker One", "year": 2024, "rating": "mixed", "n": 1}, {"checker": "Checker One", "year": 2024, "rating": "false", "n": 2},
        {"checker": "Checker Two", "year": 2024, "rating": "unrated", "n": 1}]
    assert {"topic": "Tax and spending", "year": 2024, "country": "US", "rating": "mixed", "n": 1} in index["by_topic_year"]
    assert sum(r["n"] for r in index["by_topic_year"]) == 8                                # one claim has three topics
    # the senator's claim counts for Texas (her seat), the legislator's names Texas, the MP's counts for Wales;
    # the President's claim belongs to no state
    assert index["by_area"] == [{"country": "UK", "area": "Wales", "rating": "unrated", "n": 1},
                                {"country": "US", "area": "TX", "rating": "mostly-true", "n": 1},
                                {"country": "US", "area": "TX", "rating": "false", "n": 1}]
    speakers = {(s["speaker"], s["kind"]): s for s in index["speakers"]}
    assert speakers[("Ana Testwell", "person")] == {"speaker": "Ana Testwell", "person_id": "us:T000001", "kind": "person", "country": "US",
                                                     "party": "R", "n": 1, "ratings": {"mostly-true": 1}, "first": "2024-03-05", "last": "2024-03-05"}
    assert speakers[("Viral posts", "other")] == {"speaker": "Viral posts", "person_id": None, "kind": "other", "country": "US", "party": "",
                                                  "n": 1, "ratings": {"false": 1}, "first": "", "last": ""}
    assert ("Sam Statehouse", "person") in speakers and ("Sam Statehouse", "other") in speakers


def test_speakers_list_stops_at_400_and_groups_spellings(tmp_path):
    ledger = tmp_path / "ledger"
    rows = [sample.claim(text=f"Statement {i}.", speaker=f"Group {i:03d}", rating_label="False", checker="Checker One",
                         url=f"https://checker.example.org/s{i}", reviewed_on="2024-01-05", country="US") for i in range(450)]
    rows += [sample.claim(text=f"Post {i}.", speaker=name, rating_label="True", checker="Checker One", url=f"https://checker.example.org/v{i}",
                          reviewed_on="2024-02-01", country="US") for i, name in enumerate(["Viral Posts", "viral posts", "Viral posts"])]
    ledger_store.upsert_claims(rows, "one", root=ledger)
    b = build_step.Build(ledger, tmp_path / "out", aliases={}).prepare()
    speakers = b.files["claims/index.json"]["speakers"]
    assert len(speakers) == 400
    assert speakers[0]["n"] == 3 and speakers[0]["speaker"] in ("Viral Posts", "Viral posts", "viral posts") and speakers[0]["kind"] == "other"


# ---------------------------------------------------------------- who rated a promise

def test_who_rated_each_promise_is_explicit(built):
    _ledger, out, _b = built
    by_title = {p["title"]: p for p in load(out, "promises.json")["promises"]}
    tracker = by_title["Cut hospital waiting lists"]
    assert tracker["rated_by"] == "tracker" and "ai" not in tracker
    ai = by_title["Open ten new schools"]
    assert (ai["rated_by"], ai["status"], ai["status_label"]) == ("ai", "broken", "")
    assert ai["ai"] == {"status": "broken", "why": "The published accounts show the schools were not built.",
                        "evidence": [{"title": "State accounts", "url": "https://example.org/accounts", "kind": "official"}],
                        "model": "test-model", "run": "2024-06-20", "reviewed": False}          # no `digest`
    assert ai["tracker_url"] == "https://tracker.example.org/p/9"
    waiting = by_title["Publish the accounts every year"]
    assert (waiting["rated_by"], waiting["status"], waiting["status_label"]) == ("none", "not-rated", "") and "ai" not in waiting
    both = by_title["Freeze rail fares"]                           # a tracker says Stalled; a hand-made AI "kept" is not published beside it
    assert (both["rated_by"], both["status"], both["status_label"]) == ("tracker", "stalled", "Stalled")
    assert "ai" not in both                                        # the AI pass only assesses the ledger's own register


def test_an_assessment_for_an_unknown_promise_is_left_out_and_reported(built):
    ledger, out, _b = built
    path = ledger / "ai" / "promise_assessments.json"
    write_json(path, {**read_json(path), "p_000000000000": sample.assessment("kept")})
    b = sample.run_build(ledger, out)
    assert any("AI assessment" in n and "p_000000000000" in n for n in b.notes)
    assert "p_000000000000" not in json.dumps(load(out, "promises.json"))


# ---------------------------------------------------------------- meta.json

def test_meta_counts_coverage_trackers_checkers_governments(built):
    _ledger, out, _b = built
    meta = load(out, "meta.json")
    assert meta["preview"] is False and meta["first_year"] == 2016
    assert meta["counts"] == {"promises": 4, "claims": 6, "people": 7, "people_current": 6, "interviews": 0, "pairs": 0}
    assert meta["coverage"] == {"claims_from": "2023-11-02", "claims_to": "2024-06-01", "promises_updated_to": "2024-05-01"}
    trackers = {t["name"]: t for t in meta["trackers"]}
    assert trackers["Tracker One"] == {"name": "Tracker One", "country": "", "url": "https://tracker.example.org/", "gov": "", "n": 2,
                                       "updated": "2024-05-01", "statuses": {"kept": 1, "stalled": 1},
                                       "rated_by": {"tracker": 2, "ai": 0, "none": 0}}      # it covers two countries and two governments
    assert trackers["Promise ledger register"]["rated_by"] == {"tracker": 0, "ai": 1, "none": 1}
    assert trackers["Promise ledger register"]["statuses"] == {"broken": 1, "not-rated": 1}
    assert trackers["Promise ledger register"]["country"] == "US"
    checkers = {c["name"]: c for c in meta["checkers"]}
    assert checkers["Checker One"] == {"name": "Checker One", "site": "checker.example.org", "country": "US", "n": 5,
                                       "from": "2023-11-02", "to": "2024-05-01", "ratings": {"mostly-true": 1, "mixed": 1, "false": 3}}
    assert checkers["Checker Two"]["site"] == "checker-two.example.org"                     # worked out from the URL, without "www."
    assert meta["governments"] == [
        {"key": "us-test-1", "country": "US", "label": "Leaderman 2021 to now", "leader": "Pat Leaderman", "leader_id": "us:P000001",
         "party": "D", "start": "2021-01-20", "end": "", "note": "A note about this government."},
        {"key": "uk-test-1", "country": "UK", "label": "Nobody 2020 to 2022", "leader": "Nobody Inparticular", "leader_id": None,
         "party": "Con", "start": "2020-01-01", "end": "2022-01-01", "note": ""}]
    assert meta["topics"] == ["Jobs and pay", "Tax and spending", "Health", "Education", "Economy", "Other", "Transport"]
    assert meta["sources"] == {}


def test_meta_copies_the_run_report_and_leaves_it_alone(built):
    ledger, out, _b = built
    report = {"generated": "2024-07-01T06:00:00Z", "sources": {"Checker One": {"ok": True, "ran": "2024-07-01T06:00:00Z",
                                                                               "last_success": "2024-07-01T06:00:00Z", "error": ""}}}
    write_json(out / "status.json", report, pretty=True)
    before = (out / "status.json").read_bytes()
    sample.run_build(ledger, out)
    assert load(out, "meta.json")["sources"] == report["sources"]
    assert (out / "status.json").read_bytes() == before


# ---------------------------------------------------------------- topics and areas

def test_topics_follow_the_keyword_rule(built, tmp_path):
    _ledger, out, _b = built
    assert claim_by_url(out, "https://checker.example.org/a2")["topics"] == ["Education"]          # the source's own topic is kept
    assert claim_by_url(out, "https://checker.example.org/a3")["topics"] == ["Other"]              # no keyword found
    # four topics match; three are kept: two keywords for tax and budget, then the order of the list
    assert claim_by_url(out, "https://checker.example.org/a4")["topics"] == ["Tax and spending", "Jobs and pay", "Health"]
    topics = build_step.Topics(tmp_path / "topics.yml")
    assert topics.match("The taxi firm paid no taxation.") == ["Other"]                            # whole words only
    assert topics.match("Our SCHOOLS, our hospitals!") == ["Health", "Education"]
    assert topics.match("The cost-of-living crisis") == ["Economy"]                                # a phrase, whatever the punctuation
    assert topics.match("Nothing relevant", "but the title mentions wages") == ["Jobs and pay"]    # the title counts too
    assert topics.match("tax, wages and schools", limit=1) == ["Jobs and pay"]
    by_title = {p["title"]: p["topic"] for p in load(out, "promises.json")["promises"]}
    assert by_title["Cut hospital waiting lists"] == "Health"                                      # none given: worked out
    assert by_title["Freeze rail fares"] == "Transport"                                            # given by the tracker: kept


def test_the_real_topic_list_is_neutral_and_well_formed():
    raw = yaml.safe_load((common.CONFIG / "topics.yml").read_text(encoding="utf-8"))["topics"]
    names = [t["name"] for t in raw]
    assert len(names) == len(set(names)) >= 12 and names[-1] == "Other" and raw[-1]["keywords"] == []
    words = [k for t in raw for k in t["keywords"]]
    assert all(k == k.lower() and k.strip() == k for k in words)
    parties = {"labour", "conservative", "conservatives", "tory", "tories", "democrat", "democrats", "republican", "republicans",
               "snp", "reform", "liberal", "plaid"}
    assert not parties & {w for k in words for w in k.split()}                                     # no party names as keywords


def test_area_names_are_recognised_not_guessed():
    areas = build_step.Areas([{"code": "TX", "fips": "48", "name": "Texas"}])
    assert areas.tidy("US", "TX") == "TX" and areas.tidy("US", "Texas") == "TX" and areas.tidy("US", " texas ") == "TX"
    assert areas.tidy("US", "Washington, D.C.") == "DC" and areas.tidy("US", "New  York") == "NY"
    assert areas.tidy("UK", "northern ireland") == "Northern Ireland" and areas.tidy("UK", "Wales") == "Wales"
    assert areas.tidy("US", "Travis County") == "" and areas.tidy("UK", "TX") == "" and areas.tidy("US", "Wales") == ""
    assert areas.tidy("US", "") == "" and areas.tidy("", "Texas") == ""


def test_a_person_s_area_is_the_seat_held_at_the_time():
    areas = build_step.Areas([])
    moved = sample.person("us:M1", "Mo Mover", "Vice President", party="D", roles=[
        {"body": "US House", "party": "D", "area": "OH", "district": "OH-1", "start": "2013-01-03", "end": "2019-01-03", "title": ""},
        {"body": "US Senate", "party": "D", "area": "CA", "district": "", "start": "2019-01-03", "end": "2025-01-20", "title": ""},
        {"body": "Vice President", "party": "D", "area": "", "district": "", "start": "2025-01-20", "end": "", "title": ""}])
    assert areas.of_person(moved, "2016-05-01") == "OH" and areas.of_person(moved, "2020-05-01") == "CA"
    assert areas.of_person(moved, "2026-05-01") == "" and areas.of_person(moved) == ""             # a Vice President sits for no state
    minister = sample.person("uk:9", "Priya Minister", "House of Commons", country="UK", party="Con", area="England", roles=[
        {"body": "House of Commons", "party": "Con", "area": "England", "district": "Casterbridge", "start": "2015-05-08", "end": "", "title": ""},
        {"body": "UK Government", "party": "Con", "area": "", "district": "", "start": "2022-10-25", "end": "2024-07-05", "title": "Prime Minister"}])
    assert areas.of_person(minister, "2023-06-01") == "England"                                    # the office has no area; the seat has
    assert areas.of_person(sample.PRESIDENT, "2022-01-01") == "" and areas.of_person(sample.SENATOR, "2010-01-01") == "TX"
    secretary = sample.person("us:C1", "Cass Cabinet", "US Cabinet", roles=[
        {"body": "US Senate", "party": "R", "area": "TX", "district": "", "start": "2011-01-05", "end": "2025-01-20", "title": ""},
        {"body": "US Cabinet", "party": "R", "area": "", "district": "", "start": "2025-01-21", "end": "", "title": "Secretary of State"}])
    assert areas.of_person(secretary, "2020-05-01") == "TX"                                        # said as a senator for Texas
    assert areas.of_person(secretary, "2026-05-01") == "" and areas.of_person(secretary) == ""     # a Cabinet member speaks for no state
    mayor = sample.person("usst:m1", "Kit Mayor", "US Cabinet", roles=[                              # a source that dates the end of his time as mayor too late
        {"body": "US Cabinet", "party": "D", "area": "", "district": "", "start": "2021-03-23", "end": "2023-03-11", "title": "Secretary of Labor"},
        {"body": "Mayor", "party": "", "area": "TX", "district": "Exampleton", "start": "", "end": "2022-12-31", "title": ""}])
    assert areas.of_person(mayor, "2018-05-01") == "TX" and areas.of_person(mayor, "2022-05-01") == ""


def test_a_cabinet_member_is_published_with_no_seat_and_no_place(tmp_path):
    ledger = sample.tiny_ledger(tmp_path)
    source = [{"label": "Dates in office (example.org)", "url": "https://example.org/former-secretaries"}]
    secretary = {**sample.person("us:cab-robin-examples-jr", "Robin Examples Jr.", "US Cabinet", party="", start="2021-02-13", title="Secretary of Examples"), "party_name": "", "links": source}
    write_jsonl(ledger / "people" / "us-cabinet.jsonl", [secretary])
    ledger_store.upsert_claims([sample.claim(text="Nobody has ever counted this.", speaker="Robin Examples, Jr.", rating_label="False", checker="Checker One",
                                             url="https://checker.example.org/cab1", reviewed_on="2024-05-02", country="US", via="one")], "one", root=ledger)
    out = tmp_path / "out"
    sample.run_build(ledger, out)
    assert claim_by_url(out, "https://checker.example.org/cab1")["person_id"] == "us:cab-robin-examples-jr"
    assert ["us:cab-robin-examples-jr", "Robin Examples Jr.", "US", "national", "US Cabinet", "", "", "", 1, 1, 0, "us-cabinet"] in load(out, "people/index.json")["rows"]
    person, = load(out, "people/us-cabinet.json")["people"]
    assert (person["area_name"], person["roles"][0]["title"], person["links"]) == ("", "Secretary of Examples", source)
    assert load(out, "people/records/us-cab-robin-examples-jr.json")["claims"][0]["speaker"] == "Robin Examples, Jr."
    assert not any(row["area"] == "" for row in load(out, "claims/index.json")["by_area"])          # the claim is filed under no state
    assert not any("us:cab-robin-examples-jr" == r[0] for st in ("TX", "CA") for r in load(out, f"places/us/{st}.json")["people"]["rows"])
    assert validate.main(["--ledger", str(ledger), "--data", str(out)]) == 0                       # and the publishing gate has no quarrel with it


# ---------------------------------------------------------------- the map files

def test_us_state_files(built):
    _ledger, out, _b = built
    states = load(out, "places/us.json")["states"]
    texas = states[0]
    assert texas == {"code": "TX", "fips": "48", "name": "Texas", "governor": {"id": "usst:gov-tx", "name": "Gil Governo", "party": "D"},
                     "people": {"federal": 1, "state": 2, "by_party": {"R": 2, "D": 1}},
                     "claims": {"n": 2, "ratings": {"mostly-true": 1, "false": 1}},
                     "promises": {"n": 2, "statuses": {"broken": 1, "not-rated": 1}}, "counties": 2}
    assert states[1] == {"code": "CA", "fips": "06", "name": "California", "people": {"federal": 0, "state": 0, "by_party": {}},
                         "claims": {"n": 0, "ratings": {}}, "promises": {"n": 0, "statuses": {}}, "counties": 0}   # no governor key
    page = load(out, "places/us/TX.json")
    assert page["state"] == texas
    assert [r[0] for r in page["people"]["rows"]] == ["us:T000001", "usst:gov-tx", "usst:leg-tx", "usst:old-tx"]   # in office first; no President
    assert page["counties"] == [{"fips": "48001", "name": "Anderson County", "cds": ["TX-6"], "pres": {"2024": {"D": 1, "R": 2, "total": 3}}},
                                {"fips": "48003", "name": "Andrews County"}]
    assert [c["url"] for c in page["claims"]] == ["https://checker.example.org/a2", "https://checker.example.org/a1"]   # newest first
    assert len(page["promises"]) == 2
    assert load(out, "places/us/CA.json")["people"]["rows"] == []


def test_promises_of_states_and_nations_belong_to_their_place_and_person(tmp_path):
    ledger = sample.tiny_ledger(tmp_path)
    doc = "https://documents.example.org/state-of-the-state"
    rows = [{**sample.promise(title="Build a hundred bridges", made_by="Gil Governo", status_label="", tracker=sample.REGISTER, url=doc, uid="bridges", source_made=doc, country="US",
                              area="TX", level="state", party="D", made_on="2024-02-01", via="ai-pass", deadline="2026-12-31"),
             "government": "Governor of Texas, Gil Governo", "date_note": "only the month is known, February 2024: its first day stands for it"},
            {**sample.promise(title="Plant a forest", made_by="Welsh Government", status_label="", tracker=sample.REGISTER, url=doc, uid="forest", source_made=doc, country="UK",
                              area="Wales", level="devolved", made_on="2024-02-01", via="ai-pass"), "government": "Welsh Government"}]
    ledger_store.upsert_promises(rows, "ai-pass", root=ledger, complete=False)
    out = tmp_path / "out"
    sample.run_build(ledger, out)
    bridges, forest = (next(p for p in load(out, "promises.json")["promises"] if p["title"] == t) for t in ("Build a hundred bridges", "Plant a forest"))
    assert (bridges["gov"], bridges["government"], bridges["level"], bridges["area"], bridges["party"]) == ("", "Governor of Texas, Gil Governo", "state", "TX", "D")
    assert bridges["person_id"] == "usst:gov-tx" and bridges["deadline"] == "2026-12-31" and bridges["date_note"].startswith("only the month is known")
    assert (forest["gov"], forest["government"], forest["area"], forest["person_id"]) == ("", "Welsh Government", "Wales", None)
    # each is on its place's own list, and on no other
    assert bridges["id"] in load(out, "places/us/TX.json")["promises"] and forest["id"] not in load(out, "places/us/TX.json")["promises"]
    nations = {n["name"]: n for n in load(out, "places/uk.json")["nations"]}
    assert nations["Wales"]["promise_ids"] == [forest["id"]] and nations["Wales"]["promises"]["n"] == 1 and "promise_ids" not in nations["Scotland"]
    assert load(out, "people/records/usst-gov-tx.json")["promises"].count(bridges["id"]) == 1


def test_a_promise_with_no_date_shows_the_end_of_its_term_once_that_has_come(tmp_path):
    ledger = sample.tiny_ledger(tmp_path)
    doc = "https://documents.example.org/manifesto"
    ledger_store.upsert_promises([sample.promise(title=t, made_by="The governing party", status_label="", tracker=sample.REGISTER, url=doc, uid=t, source_made=doc, country=c, gov=g,
                                                 via="register", deadline_note=n) for t, c, g, n in
                                  (("Ended", "UK", "uk-test-1", "end of the term"), ("Running", "US", "us-test-1", "end of the term"), ("Unsaid", "UK", "uk-test-1", ""))],
                                 "register", root=ledger, complete=False)
    b = sample.run_build(ledger, tmp_path / "out", write=False)
    got = {p["title"]: (p["deadline"], p["deadline_note"]) for p in b.files["promises.json"]["promises"]}
    assert got["Ended"] == ("2022-01-01", "end of the term") and got["Running"] == ("", "end of the term") and got["Unsaid"] == ("2022-01-01", "end of the term")


def test_a_state_file_carries_at_most_fifty_claims(tmp_path):
    ledger = sample.tiny_ledger(tmp_path)
    rows = [sample.claim(text=f"Statement {i}.", speaker="Ana Testwell", rating_label="False", checker="Checker One",
                         url=f"https://checker.example.org/n{i}", reviewed_on=f"2022-01-{1 + i % 28:02d}", country="US") for i in range(60)]
    ledger_store.upsert_claims(rows, "one", root=ledger)
    b = sample.run_build(ledger, tmp_path / "out", write=False)
    page = b.files["places/us/TX.json"]
    assert len(page["claims"]) == 50 and page["state"]["claims"]["n"] == 62
    # the two from 2024, then the 48 newest of the sixty: days 28 down to 5 of January 2022 have two claims each
    assert page["claims"][0]["reviewed_on"] == "2024-04-10" and page["claims"][-1]["reviewed_on"] == "2022-01-05"
    assert [c["reviewed_on"] for c in page["claims"]] == sorted((c["reviewed_on"] for c in page["claims"]), reverse=True)


def test_uk_seats_match_their_mp_on_the_exact_name_only(built):
    _ledger, out, b = built
    uk = load(out, "places/uk.json")
    seats = {c["name"]: c for c in uk["constituencies"]}
    assert seats["Ynys Môn"] == {"gss": "W07000112", "name": "Ynys Môn", "nation": "Wales", "region": "Wales",
                                 "mp": {"id": "uk:101", "name": "Mona Member", "party": "Lab"}, "claims": 1}   # accents set aside
    assert seats["Aldershot"] == {"gss": "E14001063", "name": "Aldershot", "nation": "England", "region": "South East", "claims": 0}
    assert b.stats["seats"] == (1, 2, 2) and "matched to their sitting MP by exact name: 1 of 2" in b.summary()
    assert uk["regions"] == [{"name": "South East", "nation": "England", "constituencies": 1}, {"name": "Wales", "nation": "Wales", "constituencies": 1}]
    wales = next(n for n in uk["nations"] if n["name"] == "Wales")
    assert wales == {"name": "Wales", "people": {"commons": 1, "lords": 0, "devolved": 0, "by_party": {"Lab": 1}},
                     "claims": {"n": 1, "ratings": {"unrated": 1}}, "promises": {"n": 0, "statuses": {}}}
    assert [n["name"] for n in uk["nations"]] == ["England", "Scotland", "Wales", "Northern Ireland"]


def test_a_seat_two_sitting_mps_claim_gets_neither(tmp_path):
    ledger = sample.tiny_ledger(tmp_path)
    rival = sample.person("uk:103", "Rhys Rival", "House of Commons", country="UK", party="Con", area="Wales", district="Ynys Môn")
    sample.write_roster(ledger, {"uk-commons": [sample.MP, sample.NEAR_MISS, rival]})
    b = sample.run_build(ledger, tmp_path / "out", write=False)
    assert all("mp" not in c for c in b.files["places/uk.json"]["constituencies"])


# ---------------------------------------------------------------- the optional files

def add_series_and_pairs(ledger):
    write_json(ledger / "series" / "uk-rate.json", {
        "key": "uk-rate", "country": "UK", "geography": "United Kingdom", "name": "A rate", "topic": "Prices", "publisher": "Stats Office",
        "page_url": "https://stats.example.org/rate", "units": "%", "frequency": "monthly", "caveats": "Revised monthly.",
        "points": [["2015-01", 0.3], ["2014-12", 0.5], ["2015-03", None], ["2015-02", 0.4]]})
    pair = {"id": "pair-1", "country": "UK", "gov": "uk-test-1", "party": "Con", "title": "Halve the rate", "quote": "We will halve it.",
            "speaker": "Nobody Inparticular", "date_made": "2020-02-01", "source_url": "https://speeches.example.org/1",
            "target_value": 0.2, "target_unit": "%", "target_direction": "at_or_below", "deadline": "2021-12-31",
            "baseline_date": "2020-01-01", "series": {"source": "Stats Office", "id": "RATE", "url": "https://stats.example.org/rate"},
            "series_key": "uk-rate", "note": "", "caveats": "", "tracker_url": ""}
    write_json(ledger / "pairs.json", {"pairs": [pair, {**pair, "id": "pair-2", "series_key": "never-downloaded"}]})


def test_pairs_carry_their_series_and_a_pair_without_one_is_left_out(built):
    ledger, out, _b = built
    add_series_and_pairs(ledger)
    b = sample.run_build(ledger, out)
    (series,) = load(out, "series.json")["series"]
    assert series["points"] == [["2015-01", 0.3], ["2015-02", 0.4]]                # in order, nothing before 2015, no empty figure
    assert series["latest"] == ["2015-02", 0.4] and "points" in series and series["page_url"] == "https://stats.example.org/rate"
    (pair,) = load(out, "pairs.json")["pairs"]
    assert pair["id"] == "pair-1" and pair["points"] == series["points"] and "series_key" not in pair
    assert pair["government"] == "Nobody 2020 to 2022"
    assert pair["series"] == {"source": "Stats Office", "id": "RATE", "url": "https://stats.example.org/rate", "units": "%",
                              "frequency": "monthly", "name": "A rate"}            # blanks filled from the series file
    assert load(out, "meta.json")["counts"]["pairs"] == 1
    assert any("pair-2" in n and "never-downloaded" in n for n in b.notes) and "pair-2" in b.summary()


def interview():
    ai = {"verdict": "supported", "confidence": 0.8, "why": "The published figure is the same.",
          "evidence": [{"title": "Stats Office", "url": "https://stats.example.org/rate", "kind": "official"}],
          "model": "test-model", "run": "2024-06-20", "reviewed": False}
    return {"id": "iv_one", "title": "An interview", "date": "2024-06-15", "outlet": "A broadcaster", "source_url": "https://video.example.org/1",
            "licence": "open", "speakers": [{"name": "A Presenter", "person_id": None}, {"name": "Ana Testwell", "person_id": None},
                                            {"name": "Sam Statehouse", "person_id": "usst:leg-tx"}, {"name": "Mona Member", "person_id": "uk:GONE"}],
            "summary": "Three statements.", "model": "test-model", "generated": "2024-06-20T06:00:00Z",
            "statements": [
                {"i": 0, "t": 0.0, "speaker": "A Presenter", "person_id": None, "text": "Welcome.", "checkworthy": False, "ai": None},
                {"i": 1, "t": 4.5, "speaker": "Ana Testwell", "person_id": None, "text": "Unemployment is at a record low.", "checkworthy": True,
                 "matches": [{"claim_id": "c_21a1f093e57e", "sim": 0.91, "text": "Unemployment fell to a record low last year.", "rating": "mostly-true",
                              "rating_label": "Mostly True", "checker": "Checker One", "url": "https://checker.example.org/a1", "reviewed_on": "2024-03-05"}],
                 "ai": ai},
                {"i": 2, "speaker": "Mona Member", "person_id": None, "text": "Wages doubled.", "checkworthy": True, "matches": [],
                 "ai": {**ai, "verdict": "no-evidence", "evidence": []}}]}


def test_interviews_are_copied_with_speakers_linked(built):
    ledger, out, _b = built
    source = interview()
    write_json(ledger / "interviews" / "iv_one.json", source)
    sample.run_build(ledger, out)
    iv = load(out, "interviews/iv_one.json")
    assert iv["speakers"] == [{"name": "A Presenter", "person_id": None}, {"name": "Ana Testwell", "person_id": "us:T000001"},
                              {"name": "Sam Statehouse", "person_id": "usst:leg-tx"},       # already linked by the step that made the file
                              {"name": "Mona Member", "person_id": "uk:101"}]               # an id that is not in the roster is replaced
    assert [st["person_id"] for st in iv["statements"]] == [None, "us:T000001", "uk:101"]
    unlinked = json.loads(json.dumps(iv))
    for part in unlinked["speakers"] + unlinked["statements"]:
        part["person_id"] = None
    for part in source["speakers"]:
        part["person_id"] = None
    assert unlinked == source                                                             # nothing else was touched
    assert load(out, "interviews/index.json")["interviews"] == [
        {"id": "iv_one", "title": "An interview", "date": "2024-06-15", "outlet": "A broadcaster", "source_url": "https://video.example.org/1",
         "speakers": iv["speakers"], "statements": 3, "checked": 2,
         "verdicts": {"supported": 1, "mixed": 0, "contradicted": 0, "no-evidence": 1}, "matched": 1,
         "model": "test-model", "generated": "2024-06-20T06:00:00Z"}]
    assert load(out, "meta.json")["counts"]["interviews"] == 1


def test_reaction_keeps_only_counts_for_known_records(built):
    ledger, out, _b = built
    write_json(ledger / "interviews" / "iv_one.json", interview())
    day = [["2024-06-01", 4, 3, 2]]
    write_json(ledger / "reaction.json", {
        "model": "tone-model", "updated": "2024-06-20T06:00:00Z", "min_sample": 50, "caveat": "Tone is not accuracy.", "posts": ["a post"],
        "people": {"us:T000001": [{"source": "A network", "query": "Ana Testwell", "n": 9, "from": "2024-06-01", "to": "2024-06-01",
                                   "days": day, "sample_text": "someone's post", "author": "@someone"}],
                   "us:GONE": [{"source": "A network", "n": 1, "days": day}]},
        "interviews": {"iv_one": [{"source": "Comments", "n": 9, "from": "2024-06-01", "to": "2024-06-01", "days": day}],
                       "iv_gone": [{"source": "Comments", "n": 9, "days": day}]},
        "attention": {"us:T000001": {"source": "Page views", "article": "Ana Testwell", "days": [["2024-06-01", 120]], "editor": "@someone"},
                      "us:GONE": {"source": "Page views", "article": "Gone", "days": []}}})
    b = sample.run_build(ledger, out)
    assert load(out, "reaction.json") == {
        "model": "tone-model", "updated": "2024-06-20T06:00:00Z", "min_sample": 50, "caveat": "Tone is not accuracy.",
        "people": {"us:T000001": [{"source": "A network", "query": "Ana Testwell", "n": 9, "from": "2024-06-01", "to": "2024-06-01", "days": day}]},
        "interviews": {"iv_one": [{"source": "Comments", "n": 9, "from": "2024-06-01", "to": "2024-06-01", "days": day}]},
        "attention": {"us:T000001": {"source": "Page views", "article": "Ana Testwell", "days": [["2024-06-01", 120]]}}}
    assert any("3 reaction" in n for n in b.notes)


def test_summaries_are_kept_only_for_what_is_in_the_data(built):
    ledger, out, _b = built
    entry = {"text": "A summary.", "model": "test-model", "generated": "2024-06-20T06:00:00Z", "basis": {"claims": 1, "promises": 0}}
    stored = sample.stamp_summaries(ledger, {"people": {"us:T000001": entry, "us:GONE": entry},
                                             "places": {"US-TX": entry, "UK-Wales": entry, "US-ZZ": entry},
                                             "governments": {"us-test-1": entry, "fr-test": entry}})
    write_json(ledger / "ai" / "summaries.json", stored)
    write_jsonl(ledger / "ai" / "record_summaries.jsonl", [{"id": "c_21a1f093e57e", "summary": "An earlier summary."},
                                                           {"id": "c_21a1f093e57e", "summary": "  A claim   summary. "},
                                                           {"id": "p_7e0c441ac11c", "summary": "A promise summary."}])
    sample.run_build(ledger, out)
    current = lambda section, keys: {k: stored[section][k] for k in keys if stored[section][k]["digest"] != "none"}  # noqa: E731
    assert load(out, "summaries.json") == {"people": current("people", ["us:T000001"]), "places": current("places", ["UK-Wales", "US-TX"]),
                                           "governments": current("governments", ["us-test-1"])}
    assert load(out, "summaries.json")["people"] and load(out, "summaries.json")["governments"]
    assert claim_by_url(out, "https://checker.example.org/a1")["summary"] == "A claim summary."     # the later line wins
    assert "summary" not in claim_by_url(out, "https://checker.example.org/a2")
    promises = {p["id"]: p for p in load(out, "promises.json")["promises"]}
    assert promises["p_7e0c441ac11c"]["summary"] == "A promise summary."


def test_the_search_index_is_copied_byte_for_byte(built):
    ledger, out, _b = built
    folder = ledger / "search"
    folder.mkdir()
    (folder / "index.json").write_text('{"model": "m", "revision": "r", "pooling": "cls", "dim": 2, "quant": "int8", "years": [{"year": 2024, "n": 1}]}')
    (folder / "2024.json").write_text('{"year": 2024,   "rows": [["c_21a1f093e57e", "t", "mostly-true", "Mostly True", "Checker One", "https://checker.example.org/a1", "s", "2024-03-05"]]}')
    (folder / "2024.bin").write_bytes(bytes([127, 0]))
    (folder / "notes.txt").write_text("not part of the index")
    (out / "search").mkdir(exist_ok=True)
    (out / "search" / "claims.bin").write_bytes(b"left over from the old single-file index")
    b = sample.run_build(ledger, out, write=False)
    done = b.write()
    assert sorted(f.name for f in (out / "search").iterdir()) == ["2024.bin", "2024.json", "index.json"]
    for name in ("index.json", "2024.json", "2024.bin"):
        assert (out / "search" / name).read_bytes() == (folder / name).read_bytes()
    assert done["removed"] == 1
    assert sample.run_build(ledger, out, write=False).write()["written"] <= 1               # unchanged files are skipped


# ---------------------------------------------------------------- writing: stable, tidy, and guarded

def test_a_rebuild_with_no_change_rewrites_nothing_but_meta(built):
    ledger, out, _b = built
    add_series_and_pairs(ledger)
    write_json(ledger / "interviews" / "iv_one.json", interview())
    sample.run_build(ledger, out)
    before = snapshot(out)
    for f in out.rglob("*.json"):
        os.utime(f, (1_000_000_000, 1_000_000_000))                 # so that any rewrite would show
    done = sample.run_build(ledger, out, write=False).write()
    after = snapshot(out)
    assert done["removed"] == 0 and done["written"] <= 1
    assert {k: v for k, v in after.items() if k != "meta.json"} == {k: v for k, v in before.items() if k != "meta.json"}
    touched = [f.relative_to(out).as_posix() for f in out.rglob("*.json") if f.stat().st_mtime != 1_000_000_000]
    assert touched in ([], ["meta.json"])
    old, new = json.loads(before["meta.json"]), json.loads(after["meta.json"])
    assert {k: v for k, v in old.items() if k != "generated"} == {k: v for k, v in new.items() if k != "generated"}


def test_out_of_date_files_are_removed_and_others_left_alone(built):
    ledger, out, _b = built
    stale = ["people/records/us-GONE.json", "claims/1999.json", "places/us/ZZ.json", "interviews/iv_old.json", "people/us-state-ZZ.json",
             "search/2020.bin"]
    kept = ["status.json", "notes.txt", "extra/keep.json"]
    for rel in stale + kept:
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text("{}")
    done = sample.run_build(ledger, out, write=False).write()
    assert done["removed"] == len(stale)
    assert not any((out / rel).exists() for rel in stale) and all((out / rel).exists() for rel in kept)


def test_the_optional_files_are_always_there_even_when_empty(built):
    """A page never asks for a file that is not there: with nothing collected these hold empty shapes."""
    _ledger, out, _b = built
    assert load(out, "summaries.json") == {"people": {}, "places": {}, "governments": {}}
    assert load(out, "reaction.json") == {"people": {}, "interviews": {}}
    assert load(out, "series.json") == {"series": []}
    assert load(out, "search/index.json")["years"] == []


def test_an_empty_ledger_on_the_first_run_is_fine(tmp_path, capsys):
    out = tmp_path / "out"
    assert build_step.main(["--ledger", str(tmp_path / "nothing-here"), "--out", str(out)]) == 0
    meta = load(out, "meta.json")
    assert meta["counts"] == {"promises": 0, "claims": 0, "people": 0, "people_current": 0, "interviews": 0, "pairs": 0}
    assert meta["preview"] is False
    assert load(out, "promises.json") == {"promises": []} and load(out, "people/index.json")["rows"] == []
    assert load(out, "claims/index.json")["years"] == [] and load(out, "places/us.json") == {"states": []}
    assert "claims      0" in capsys.readouterr().out


def big_ledger(tmp_path, claims=20, promises=10):
    ledger = tmp_path / "ledger"
    ledger_store.upsert_claims([sample.claim(text=f"Statement {i}.", speaker="Viral posts", rating_label="False", checker="Checker One",
                                             url=f"https://checker.example.org/g{i}", reviewed_on="2024-01-05", country="US")
                                for i in range(claims)], "one", root=ledger)
    ledger_store.upsert_promises([sample.promise(title=f"Promise {i}", made_by="A party", status_label="Stalled", tracker="Tracker One",
                                                 url=f"https://tracker.example.org/g{i}", country="US", updated_on="2024-01-05")
                                  for i in range(promises)], "tracker-one", root=ledger)
    return ledger


def drop_claims(ledger, keep):
    rows = read_jsonl(ledger / "claims" / "2024.jsonl")
    write_jsonl(ledger / "claims" / "2024.jsonl", rows[:keep])


def test_the_gate_stops_a_build_that_lost_over_a_tenth_of_its_claims(tmp_path, capsys):
    ledger, out = big_ledger(tmp_path), tmp_path / "out"
    args = ["--ledger", str(ledger), "--out", str(out)]
    assert build_step.main(args) == 0
    before = snapshot(out)
    drop_claims(ledger, 17)                                        # 20 -> 17 is 15% fewer
    capsys.readouterr()
    assert build_step.main(args) == 2
    said = capsys.readouterr().out
    assert "claims fell from 20 to 17" in said and "nothing written" in said
    assert snapshot(out) == before                                 # not one byte changed, meta.json included
    assert build_step.main(args + ["--force"]) == 0
    assert load(out, "meta.json")["counts"]["claims"] == 17 and load(out, "claims/index.json")["files"] == {"2024": {"n": 17}}


def test_the_gate_allows_a_fall_of_exactly_a_tenth(tmp_path):
    ledger, out = big_ledger(tmp_path), tmp_path / "out"
    args = ["--ledger", str(ledger), "--out", str(out)]
    assert build_step.main(args) == 0
    drop_claims(ledger, 18)                                        # 20 -> 18 is 10%: not "more than 10%"
    assert build_step.main(args) == 0
    assert load(out, "meta.json")["counts"]["claims"] == 18


def test_the_gate_watches_promises_too(tmp_path, capsys):
    ledger, out = big_ledger(tmp_path), tmp_path / "out"
    args = ["--ledger", str(ledger), "--out", str(out)]
    assert build_step.main(args) == 0
    write_jsonl(ledger / "promises.jsonl", read_jsonl(ledger / "promises.jsonl")[:8])      # 10 -> 8
    assert build_step.main(args) == 2
    assert "promises fell from 10 to 8" in capsys.readouterr().out
    assert load(out, "meta.json")["counts"]["promises"] == 10


def test_preview_is_marked_and_never_overwrites_real_data(tmp_path, capsys):
    ledger, out = big_ledger(tmp_path), tmp_path / "out"
    args = ["--ledger", str(ledger), "--out", str(out)]
    assert build_step.main(args + ["--preview"]) == 0
    assert load(out, "meta.json")["preview"] is True
    drop_claims(ledger, 5)
    assert build_step.main(args) == 0                              # a real build may replace a preview, whatever the counts
    assert load(out, "meta.json")["preview"] is False and load(out, "meta.json")["counts"]["claims"] == 5
    before = snapshot(out)
    assert build_step.main(args + ["--preview"]) == 2              # but invented data may not overwrite real data
    assert "preview build" in capsys.readouterr().out and snapshot(out) == before
    assert build_step.main(args + ["--preview", "--force"]) == 0


def test_a_person_listed_twice_is_kept_once_and_reported(tmp_path):
    ledger = sample.tiny_ledger(tmp_path)
    sample.write_roster(ledger, {"us-state-CA": [sample.SENATOR]})
    b = sample.run_build(ledger, tmp_path / "out", write=False)
    assert len(b.files["people/index.json"]["rows"]) == 7 and any("more than one line" in n for n in b.notes)


def test_new_ledger_fields_pass_through_but_bookkeeping_does_not(tmp_path):
    ledger = sample.tiny_ledger(tmp_path)
    rows = read_jsonl(ledger / "promises.jsonl")
    for r in rows:
        if r["title"] == "Open ten new schools":
            r.update(said_in="Programme for government, page 4", key="schools", something_new={"a": 1})
    write_jsonl(ledger / "promises.jsonl", rows)
    rows = read_jsonl(ledger / "claims" / "2024.jsonl")
    rows[0]["something_new"] = "kept"
    write_jsonl(ledger / "claims" / "2024.jsonl", rows)
    b = sample.run_build(ledger, tmp_path / "out", write=False)
    promise = next(p for p in b.files["promises.json"]["promises"] if p["title"] == "Open ten new schools")
    assert promise["said_in"] == "Programme for government, page 4" and promise["key"] == "schools" and promise["something_new"] == {"a": 1}
    claims = b.files["claims/2024.json"]["claims"]
    assert sum(1 for c in claims if c.get("something_new") == "kept") == 1
    for record in claims + b.files["promises.json"]["promises"]:
        assert not {"via", "last_seen", "retrieved"} & set(record)
    assert all("first_seen" not in c for c in claims) and all("first_seen" in p for p in b.files["promises.json"]["promises"])


# ---------------------------------------------------------------- two records of one career point to each other

def also_of(tmp_path, *people):
    b = build_step.Build.__new__(build_step.Build)
    b.people = list(people)
    return {k: [x["id"] for x in v] for k, v in b._also_listed().items()}


def test_two_offices_held_one_after_the_other_point_to_each_other(tmp_path):
    house = sample.person("us:H1", "Robin L. Invented", "US House", area="TX", start="2013-01-03", end="2018-09-10", aliases=["Robin Invented"])
    governor = sample.person("usst:g1", "Robin Invented", "Governor", level="state", area="TX", start="2019-01-08")
    assert also_of(tmp_path, house, governor) == {"us:H1": ["usst:g1"], "usst:g1": ["us:H1"]}


def test_people_who_only_share_a_name_are_not_joined(tmp_path):
    p = sample.person
    father = p("us:S1", "Bo Invented", "US Senate", area="TX", start="2006-01-18", end="2024-08-20")
    son = p("us:H2", "Bo Invented", "US House", area="TX", start="2023-01-03")
    assert also_of(tmp_path, father, son) == {}                                                          # terms overlap
    speaker = p("us:H3", "Mel Invented", "US House", area="CA", start="2017-01-03")
    namesake = p("usst:c3", "Mel Invented", "California Assembly", level="state", area="CA", start="2019-01-14")
    assert also_of(tmp_path, speaker, namesake) == {}
    much_later = p("usst:c4", "Mel Invented", "California Assembly", level="state", area="CA", start="2009-01-14", end="2012-01-01")
    assert also_of(tmp_path, speaker, much_later) == {}                                                  # five years between them
    other_party = p("usst:c5", "Mel Invented", "California Assembly", level="state", area="CA", party="D", start="2012-01-14", end="2016-12-01")
    assert also_of(tmp_path, speaker, other_party) == {}
    elsewhere = p("usst:t5", "Mel Invented", "Texas House", level="state", area="TX", start="2012-01-14", end="2016-12-01")
    assert also_of(tmp_path, speaker, elsewhere) == {}
    father_seat = p("usst:i1", "Earl Invented", "California Assembly", level="state", area="CA", start="2011-01-01", end="2016-01-01")
    son_seat = p("usst:i2", "Earl Invented", "California Assembly", level="state", area="CA", start="2016-02-01")
    assert also_of(tmp_path, father_seat, son_seat) == {}                                                # two state seats: could be father and son
    d1 = p("us:H8", "Dana Invented", "US House", area="TX", start="2013-01-03", end="2017-01-03", aliases=["D. Invented"])
    d2 = p("usst:t8", "Dennis Invented", "Texas House", level="state", area="TX", start="2017-02-01", aliases=["D. Invented"])
    assert also_of(tmp_path, d1, d2) == {}                                                               # an initial is not a name

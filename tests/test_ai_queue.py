"""The queue for the AI pass: what is listed, in what order, and that unchanged records cost nothing.
Every name and figure here is invented."""
import shutil
from pathlib import Path

import pytest
import yaml

import ai_apply
import ai_queue
import common
import ledger as ledger_store
import schema

REAL_CONFIG = Path(__file__).resolve().parent.parent / "pipeline" / "config"
COLS = ["id", "name", "country", "level", "body", "party", "area", "district", "current", "claims", "promises", "shard"]


def claim(n, rating="false", label="False", country="UK", area="", person=None, date=None, checker="Invented Checker"):
    return {"id": f"c_{n:012x}", "text": f"Invented claim {n} about 40,000 invented nurses", "speaker": "Invented Person", "person_id": person,
            "said_on": "", "rating": rating, "rating_label": label, "checker": checker, "url": f"https://checker.invented.example/{n}",
            "reviewed_on": date or f"2026-01-{(n % 28) + 1:02d}", "country": country, "area": area, "topics": []}


def promise(n, gov="uk-invented", status="kept", label="Kept", tracker="Invented Tracker", **extra):
    return {"id": f"p_{n:012x}", "title": f"Invented promise {n}", "quote": "", "made_by": "Invented Party", "person_id": None, "gov": gov,
            "government": "Invented government", "country": "UK", "area": "", "level": "national", "made_on": f"2024-06-{(n % 28) + 1:02d}",
            "status": status, "status_label": label, "tracker": tracker, "url": f"https://tracker.invented.example/{n}", "updated_on": "",
            "rated_by": "tracker", **extra}


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "today", lambda: "2026-12-24")
    data, ledger, config = tmp_path / "data", tmp_path / "ledger", tmp_path / "config"
    config.mkdir()
    for name in ("ai.yml", "evidence_domains.yml"):
        shutil.copy(REAL_CONFIG / name, config / name)
    w = common.write_json
    w(data / "people" / "index.json", {"cols": COLS, "rows": [
        ["uk:1", "Invented Person One", "UK", "national", "House of Commons", "Lab", "Scotland", "Invented North", 1, 44, 1, "uk-commons"],
        ["uk:2", "Invented Person Two", "UK", "national", "House of Commons", "Con", "England", "Invented South", 1, 4, 0, "uk-commons"]]})
    w(data / "people" / "uk-commons.json", {"shard": "uk-commons", "people": [
        {"id": "uk:1", "country": "UK", "area": "England",            # sits for an English seat now, a Scottish one when the claims were made
         "roles": [{"body": "House of Commons", "area": "Scotland", "start": "2019-12-12", "end": "2026-06-30"},
                   {"body": "House of Commons", "area": "England", "start": "2026-07-01", "end": ""}]},
        {"id": "uk:2", "country": "UK", "area": "England", "roles": [{"body": "House of Commons", "area": "England", "start": "2019-12-12", "end": ""}]}]})
    promises = [promise(n) for n in range(1, 6)] + [promise(9, gov="uk-small")]
    w(data / "promises.json", {"promises": promises})
    one = [claim(n, person="uk:1", rating="true" if n % 4 == 0 else "false", label="True" if n % 4 == 0 else "False") for n in range(1, 45)]
    w(data / "people" / "records" / "uk-1.json", {"id": "uk:1", "claims": one, "promises": ["p_000000000001"]})
    w(data / "people" / "records" / "uk-2.json", {"id": "uk:2", "claims": [claim(n, person="uk:2") for n in range(100, 104)], "promises": []})
    tx = [claim(n, country="US", area="TX") for n in range(200, 212)]
    ca = [claim(n, country="US", area="CA") for n in range(300, 350)]
    w(data / "places" / "us.json", {"states": [
        {"code": "TX", "name": "Texas", "claims": {"n": 12, "ratings": {"false": 12}}, "promises": {"n": 0, "statuses": {}}},
        {"code": "CA", "name": "California", "claims": {"n": 60, "ratings": {"false": 55, "true": 5}}, "promises": {"n": 0, "statuses": {}}},
        {"code": "NY", "name": "New York", "claims": {"n": 9, "ratings": {"false": 9}}, "promises": {"n": 0, "statuses": {}}}]})
    w(data / "places" / "us" / "TX.json", {"state": {}, "claims": tx, "promises": []})
    w(data / "places" / "us" / "CA.json", {"state": {}, "claims": ca, "promises": []})
    w(data / "places" / "uk.json", {"nations": [
        {"name": "Scotland", "claims": {"n": 44, "ratings": {}}, "promises": {"n": 0, "statuses": {}}},
        {"name": "Wales", "claims": {"n": 11, "ratings": {}}, "promises": {"n": 0, "statuses": {}}}]})
    w(data / "claims" / "index.json", {"years": [2026]})
    w(data / "claims" / "2026.json", {"year": 2026, "claims": one + [claim(n, area="Wales") for n in range(400, 403)]})
    w(data / "meta.json", {"governments": [{"key": "uk-invented", "label": "Invented 2024 to now"}]})

    class Site:
        pass
    s = Site()
    s.data, s.ledger, s.config = data, ledger, config
    return s


def run(site):
    return ai_queue.run(site.ledger, site.data, site.config)


def items(site):
    return {(i["kind"], i["id"]): i for i in common.read_json(site.ledger / "ai" / "work" / "summaries.json")["items"]}


def test_who_gets_a_summary_and_what_the_item_holds(site):
    info = run(site)
    got = items(site)
    # person with 45 records, two states with 10 or more claims, Scotland, the government with 5 promises.
    # Left out: the person with 4 records, New York (9 claims), the government with 1 promise, and Wales (see below).
    assert set(got) == {("person", "uk:1"), ("place", "US-TX"), ("place", "US-CA"), ("place", "UK-Scotland"), ("government", "uk-invented")}
    p = got[("person", "uk:1")]
    assert p["name"] == "Invented Person One" and p["basis"] == {"claims": 44, "promises": 1}
    assert len(p["claims"]) == 40 and len(p["promises"]) == 1                      # the 40 newest in full; the counts cover all 44
    assert p["claims"][0]["date"] >= p["claims"][-1]["date"]
    assert set(p["claims"][0]) == {"date", "text", "rating", "rating_label", "checker", "speaker", "url"}
    assert p["counts"]["claims"]["by_rating"] == {"true": 11, "false": 33} and p["counts"]["claims"]["by_checker"] == {"Invented Checker": 44}
    assert {k: v for k, v in p["counts"]["promises"].items() if k != "by_year"} == {"by_status": {"kept": 1}, "by_label": {"Kept": 1}, "by_tracker": {"Invented Tracker": 1}}
    assert sum(p["counts"]["promises"]["by_year"].values()) == 1
    assert len(p["digest"]) == 40
    g = got[("government", "uk-invented")]
    assert g["name"] == "Invented 2024 to now" and g["basis"] == {"claims": 0, "promises": 5} and g["claims"] == []
    # a state with more claims than its file lists: the basis is the full count and only the split by rating is given
    ca = got[("place", "US-CA")]
    assert ca["basis"]["claims"] == 60 and ca["counts"]["claims"] == {"by_rating": {"true": 5, "false": 55}} and len(ca["claims"]) == 40
    assert got[("place", "US-TX")]["counts"]["claims"]["by_year"] == {"2026": 12}
    # Wales: its page counts 11 claims but only 3 can be found, so it is not summarised from a part
    assert any(n.startswith("UK-Wales") for n in info["notes"])
    index = common.read_json(site.ledger / "ai" / "work" / "index.json")
    assert index["summaries"] == 5 and index["limits"] == yaml.safe_load((site.config / "ai.yml").read_text())["limits"]
    assert index["interviews"] == [] and index["promises"] == 0 and index["waiting"]["summaries"] == 5


def test_nothing_changes_on_disk_when_nothing_changed(site):
    run(site)
    work = site.ledger / "ai" / "work"
    before = {f.name: f.read_bytes() for f in work.iterdir() if f.is_file()}
    run(site)
    assert {f.name: f.read_bytes() for f in work.iterdir() if f.is_file()} == before


def test_digest_follows_ids_ratings_and_statuses(site):
    run(site)
    before = items(site)
    rec = common.read_json(site.data / "people" / "records" / "uk-1.json")
    rec["claims"][3]["rating"], rec["claims"][3]["rating_label"] = "mixed", "Half True"
    common.write_json(site.data / "people" / "records" / "uk-1.json", rec)
    proms = common.read_json(site.data / "promises.json")
    proms["promises"][1]["status"] = "broken"
    common.write_json(site.data / "promises.json", proms)
    run(site)
    after = items(site)
    assert after[("person", "uk:1")]["digest"] != before[("person", "uk:1")]["digest"]
    assert after[("government", "uk-invented")]["digest"] != before[("government", "uk-invented")]["digest"]
    assert after[("place", "US-TX")]["digest"] == before[("place", "US-TX")]["digest"]


def test_item_is_listed_only_until_its_summary_is_accepted(site):
    run(site)
    tx = items(site)[("place", "US-TX")]
    common.write_json(site.ledger / "ai" / "inbox" / "summaries.json", {"model": "invented-model", "items": [
        {"kind": "place", "id": "US-TX", "digest": tx["digest"],
         "text": "Invented Checker has rated 12 statements tied to Texas, all in 2026, and all 12 were rated False."}]})
    code, line = ai_apply.apply(site.ledger, site.config)
    assert code == 0 and line["summaries"] == {"accepted": 1, "rejected": 0}
    run(site)
    assert ("place", "US-TX") not in items(site) and len(items(site)) == 4
    # its records change: it is due again
    page = common.read_json(site.data / "places" / "us" / "TX.json")
    page["claims"][0]["rating"] = "true"
    common.write_json(site.data / "places" / "us" / "TX.json", page)
    run(site)
    assert ("place", "US-TX") in items(site)


def set_limits(site, **limits):
    ai = yaml.safe_load((site.config / "ai.yml").read_text())
    ai["limits"].update(limits)
    (site.config / "ai.yml").write_text(yaml.safe_dump(ai))


def test_limit_is_kept_and_the_longest_waiting_goes_first(site, monkeypatch):
    set_limits(site, summaries=2)
    info = run(site)
    first = list(items(site))
    assert info["summaries_queued"] == 2 and info["summaries_waiting"] == 5
    assert first == [("place", "US-CA"), ("person", "uk:1")]                         # same day: the most records first
    # next day a new, bigger item appears; the ones already waiting are still ahead of it
    monkeypatch.setattr(common, "today", lambda: "2026-12-25")
    states = common.read_json(site.data / "places" / "us.json")
    states["states"].append({"code": "FL", "name": "Florida", "claims": {"n": 500, "ratings": {"false": 500}}, "promises": {"n": 0, "statuses": {}}})
    common.write_json(site.data / "places" / "us.json", states)
    common.write_json(site.data / "places" / "us" / "FL.json", {"state": {}, "claims": [claim(n, country="US", area="FL") for n in range(600, 650)], "promises": []})
    run(site)
    assert list(items(site)) == first
    waiting = common.read_json(site.ledger / "ai" / "work" / "waiting.json")["summaries"]
    assert waiting["place|US-FL"] == "2026-12-25" and waiting["person|uk:1"] == "2026-12-24"


# ---------------------------------------------------------------- promises

def register(site, uid, made_on, tracker=ai_queue.REGISTER, **extra):
    rec = schema.promise(title=f"Invented promise {uid}", made_by="Invented Party", status_label="", tracker=tracker,
                         url="https://documents.invented.example/programme", quote=f"Invented quote {uid}: we will act.", made_on=made_on,
                         country="UK", gov="uk-invented", via="register", source_made="https://documents.invented.example/programme",
                         uid=uid, **extra)
    ledger_store.upsert_promises([rec], via="register", root=site.ledger, complete=False)
    return rec


def work_promises(site):
    return common.read_json(site.ledger / "ai" / "work" / "promises.json")["items"]


def test_register_promises_are_queued_with_the_figures_code_looked_up(site):
    old = register(site, "old", "2023-01-04", tracker_url="https://tracker.invented.example/old")
    new = register(site, "new", "2024-06-13")
    register(site, "tracked", "2025-01-01", tracker="Invented Tracker")              # a tracker's promise is never assessed by the AI
    common.write_json(site.ledger / "series" / "invented-uk-prices.json", {
        "key": "invented-uk-prices", "country": "UK", "name": "Invented prices, annual rate", "units": "%", "frequency": "monthly",
        "page_url": "https://statistics.invented.example/prices", "points": [["2022-12", 10.5], ["2023-01", 10.1], ["2023-12", 4.0], ["2026-11", 2.6]]})
    common.write_json(site.ledger / "pairs.json", {"pairs": [
        {"id": old["id"], "target_value": 5.4, "target_unit": "%", "target_direction": "at_or_below", "deadline": "2023-12-31",
         "baseline_date": "2023-01-01", "series_key": "invented-uk-prices"},
        {"id": new["id"], "target_value": 1.0, "target_unit": "%", "target_direction": "at_or_below", "deadline": "2029-01-01",
         "baseline_date": "", "series_key": "no-such-series"}]})
    info = run(site)
    got = work_promises(site)
    assert [w["id"] for w in got] == [new["id"], old["id"]] and info["promises_queued"] == 2      # most recently made first
    w = got[1]
    assert w["pair"] == {"target_value": 5.4, "target_unit": "%", "target_direction": "at_or_below", "deadline": "2023-12-31",
                         "series": {"key": "invented-uk-prices", "name": "Invented prices, annual rate", "units": "%",
                                    "page_url": "https://statistics.invented.example/prices",
                                    "at_made": ["2023-01", 10.1], "at_deadline": ["2023-12", 4.0], "latest": ["2026-11", 2.6]},
                         "outcome": {"deadline_passed": True, "figure": ["2023-12", 4.0], "met": True}}
    assert w["tracker_url"] == "https://tracker.invented.example/old" and w["source_made"] == "https://documents.invented.example/programme"
    assert "pair" not in got[0]                                                       # its series is not stored
    # an accepted assessment takes it off the list until its facts move
    common.write_json(site.ledger / "ai" / "inbox" / "promises.json", {"model": "invented-model", "items": [
        {"id": old["id"], "digest": w["digest"], "status": "kept", "why": "The invented rate was 4.0% at the deadline, below the 5.4% target."}]})
    assert ai_apply.apply(site.ledger, site.config)[1]["promises"] == {"accepted": 1, "rejected": 0}
    run(site)
    assert [x["id"] for x in work_promises(site)] == [new["id"]]
    s = common.read_json(site.ledger / "series" / "invented-uk-prices.json")
    s["points"].append(["2026-12", 2.9])            # a newer figure does not reopen a promise whose deadline has passed...
    common.write_json(site.ledger / "series" / "invented-uk-prices.json", s)
    run(site)
    assert [x["id"] for x in work_promises(site)] == [new["id"]]
    s["points"][2] = ["2023-12", 4.1]               # ...but a revised figure for the deadline itself does
    common.write_json(site.ledger / "series" / "invented-uk-prices.json", s)
    run(site)
    assert {x["id"] for x in work_promises(site)} == {new["id"], old["id"]}


def test_deadline_figure_is_only_given_once_the_deadline_has_passed(site):
    p = register(site, "future", "2026-01-01")
    common.write_json(site.ledger / "series" / "s.json", {"key": "s", "country": "UK", "name": "Invented", "units": "%", "page_url": "https://statistics.invented.example/s",
                                                             "points": [["2026-01", 3.0], ["2026-11", 2.0]]})
    common.write_json(site.ledger / "pairs.json", {"pairs": [{"id": p["id"], "target_value": 1, "target_direction": "at_or_below",
                                                              "deadline": "2027-06-30", "series_key": "s"}]})
    run(site)
    pair = work_promises(site)[0]["pair"]
    series = pair["series"]
    assert series["at_made"] == ["2026-01", 3.0] and series["at_deadline"] is None and series["latest"] == ["2026-11", 2.0]
    assert pair["outcome"] == {"deadline_passed": False, "figure": None, "met": None}


def test_a_new_figure_before_the_deadline_leaves_the_assessment_published_and_asks_again_later(site, monkeypatch):
    p = register(site, "future", "2026-01-01")
    series = {"key": "s", "country": "UK", "name": "Invented", "units": "%", "page_url": "https://statistics.invented.example/s", "frequency": "weekly",
              "points": [["2025-12-25", 3.0], ["2026-12-17", 2.0]]}
    common.write_json(site.ledger / "series" / "s.json", series)
    common.write_json(site.ledger / "pairs.json", {"pairs": [{"id": p["id"], "target_value": 1, "target_direction": "at_or_below", "deadline": "2027-06-30", "series_key": "s"}]})
    assess(site, p, "in-progress", "2026-12-24")
    digest = ai_queue.promise_items(site.ledger, site.config)[0]["digest"]

    def on(day):
        monkeypatch.setattr(common, "today", lambda: day)
        run(site)
        assert ai_queue.promise_items(site.ledger, site.config)[0]["digest"] == digest      # the same digest: the build goes on publishing the assessment
        return [w["id"] for w in work_promises(site)]
    assert on("2027-01-31") == []                                                           # a month on, and no newer figure
    series["points"].append(["2027-01-21", 1.5])
    common.write_json(site.ledger / "series" / "s.json", series)
    assert on("2027-01-22") == [] and on("2027-01-24") == [p["id"]]                         # a newer figure, and more than thirty days
    assess(site, p, "kept", "2026-12-24")
    assert on("2027-01-24") == []                                                           # settled already
    s = {**series, "points": [["2025-12-25", 3.3], *series["points"][1:]]}                  # the figure it started from was revised: that does change the facts
    common.write_json(site.ledger / "series" / "s.json", s)
    monkeypatch.setattr(common, "today", lambda: "2027-01-24")
    assert ai_queue.promise_items(site.ledger, site.config)[0]["digest"] != digest


def test_promise_limit_and_no_starving(site, monkeypatch):
    set_limits(site, promises=1)
    a = register(site, "a", "2020-01-01")
    run(site)
    assert [w["id"] for w in work_promises(site)] == [a["id"]]
    monkeypatch.setattr(common, "today", lambda: "2026-12-25")
    register(site, "b", "2026-01-01")                                                # made later, but a has waited longer
    run(site)
    assert [w["id"] for w in work_promises(site)] == [a["id"]]
    assert common.read_json(site.ledger / "ai" / "work" / "index.json")["waiting"]["promises"] == 2


# ---------------------------------------------------------------- interviews in the index

def test_index_lists_prepared_interviews_until_their_check_is_published(site):
    for n, date in ((1, "2026-11-01"), (2, "2026-11-02"), (3, "2026-11-03"), (4, "2026-11-04")):
        common.write_json(site.ledger / "ai" / "work" / "interviews" / f"iv_{n:012x}.json",
                          {"id": f"iv_{n:012x}", "date": date, "digest": f"{n}" * 40, "statements": []})
    common.write_json(site.ledger / "interviews" / f"iv_{2:012x}.json", {"id": f"iv_{2:012x}", "digest": "2" * 40})    # already checked
    common.write_jsonl(site.ledger / "ai" / "rejected.jsonl", [{"kind": "interview", "id": f"iv_{1:012x}"}] * 2)       # failed twice: goes last
    run(site)
    index = common.read_json(site.ledger / "ai" / "work" / "index.json")
    assert index["interviews"] == [f"iv_{3:012x}", f"iv_{4:012x}", f"iv_{1:012x}"] and index["waiting"]["interviews"] == 3
    set_limits(site, interviews=1)
    assert ai_queue.refresh_index(site.ledger, site.config)["interviews"] == [f"iv_{3:012x}"]


def test_pair_outcome_is_worked_out_in_code():
    series = {"key": "s", "points": [["2025-10", 4.6], ["2026-10", 4.2], ["2026-11", 4.4]]}
    pair = {"target_value": 4.0, "target_direction": "at_or_below", "deadline": "2026-10-31", "baseline_date": "2025-10-01"}
    assert ai_queue.pair_outcome(pair, series, "2026-12-24") == {"target": 4.0, "deadline_passed": True, "figure": ["2026-10", 4.2], "met": False}
    assert ai_queue.pair_outcome({**pair, "target_direction": "at_or_above"}, series, "2026-12-24")["met"] is True
    assert ai_queue.pair_outcome(pair, series, "2026-10-30")["met"] is None                                  # not yet due
    # the deadline's own period is not published: the latest figure stands in
    assert ai_queue.pair_outcome({**pair, "deadline": "2026-12-15"}, series, "2026-12-24")["figure"] == ["2026-11", 4.4]
    # "lower than when we came in": the target is the baseline's own figure
    assert ai_queue.pair_outcome({**pair, "target_value": None, "target_from": "baseline"}, series, "2026-12-24") == {
        "target": 4.6, "deadline_passed": True, "figure": ["2026-10", 4.2], "met": True}
    for cannot in ({"target_direction": "roughly"}, {"target_value": None}, {"deadline": "end of term"}, {"transform": "change since baseline"}):
        assert ai_queue.pair_outcome({**pair, **cannot}, series, "2026-12-24")["met"] is None


# ---------------------------------------------------------------- deadlines, and time alone

def governments(site, **over):
    """An invented government that left on 5 July 2024; `over` changes it."""
    (site.config / "governments.yml").write_text(yaml.safe_dump([
        {"key": "uk-invented", "country": "UK", "label": "Invented 2022 to 2024", "leader": "Invented Leader", "party": "Con", "start": "2022-10-25", "end": "2024-07-05", **over},
        {"key": "uk-next", "country": "UK", "label": "Invented 2024 to now", "leader": "Another Leader", "party": "Con", "start": "2024-07-05", "end": ""}]))


def test_a_daily_figure_missing_on_the_day_is_the_last_one_within_ten_days_before():
    series = {"key": "s", "frequency": "daily", "points": [["2025-01-16", 36.1], ["2025-01-17", 36.2], ["2025-01-21", 36.3], ["2026-12-22", 38.9]]}
    pair = {"target_value": 20, "target_direction": "at_or_below", "deadline": "2025-01-20"}                 # a public holiday
    assert ai_queue.pair_outcome(pair, series, "2026-12-24") == {
        "target": 20, "deadline_passed": True, "figure": ["2025-01-17", 36.2], "met": False,
        "figure_note": "no figure for 2025-01-20: the last one before it, for 2025-01-17, is used"}
    assert "figure_note" not in ai_queue.pair_outcome({**pair, "deadline": "2025-01-17"}, series, "2026-12-24")
    late = ai_queue.pair_outcome({**pair, "deadline": "2025-02-20"}, series, "2026-12-24")                   # the nearest is thirty days older
    assert (late["figure"], late["met"]) == (None, None) and "or the 10 days before it" in late["figure_note"]
    weekly = {"key": "w", "frequency": "weekly", "points": [["2025-01-13", 3.1], ["2026-12-21", 2.9]]}
    assert ai_queue.pair_outcome(pair, weekly, "2026-12-24")["figure"] == ["2025-01-13", 3.1]
    # monthly, quarterly and yearly series keep their rule: the latest figure while the deadline's own is not out
    monthly = {"key": "m", "frequency": "monthly", "points": [["2024-10", 4.6], ["2024-11", 4.4]]}
    assert ai_queue.pair_outcome(pair, monthly, "2026-12-24")["figure"] == ["2024-11", 4.4]


def test_a_promise_with_no_date_falls_due_when_its_government_leaves(site):
    governments(site)
    p = register(site, "term", "2023-01-04", deadline_note="end of the term")
    dated = register(site, "dated", "2023-01-04", deadline="2023-12-31")
    vague = register(site, "vague", "2023-01-04", deadline_note="once the law is passed")                    # its own words say when
    common.write_json(site.ledger / "series" / "gdp.json", {"key": "gdp", "country": "UK", "name": "Invented growth", "units": "%", "frequency": "quarterly",
                                                             "page_url": "https://statistics.invented.example/gdp", "points": [["2022-Q4", 0.1], ["2024-Q1", 0.7], ["2024-Q2", 0.5], ["2024-Q3", 0.0]]})
    common.write_json(site.ledger / "pairs.json", {"pairs": [{"id": p["id"], "target_value": 0.1, "target_direction": "at_or_above", "deadline": "", "deadline_note": "end of the term",
                                                              "baseline_date": "2022-12-31", "series_key": "gdp"}]})
    got = {w["id"]: w for w in ai_queue.promise_items(site.ledger, site.config)}
    w = got[p["id"]]
    # judged on the last whole quarter inside the term, not on the quarter in which another government took over
    assert w["pair"]["outcome"] == {"deadline_passed": True, "figure": ["2024-Q2", 0.5], "met": True, "deadline_basis": "end of the term",
                                    "figure_note": "the last whole period before 2024-07-05 is 2024-Q2"}
    assert (w["pair"]["deadline"], w["deadline"], w["deadline_note"], w["deadline_passed"]) == ("2024-07-05", "2024-07-05", "end of the term", True)
    assert (got[dated["id"]]["deadline"], got[dated["id"]]["deadline_passed"]) == ("2023-12-31", True)
    assert (got[vague["id"]]["deadline"], got[vague["id"]]["deadline_note"], got[vague["id"]]["deadline_passed"]) == ("", "once the law is passed", False)
    governments(site, end="")                                                                               # still in office: no end yet
    w = next(w for w in ai_queue.promise_items(site.ledger, site.config) if w["id"] == p["id"])
    assert (w["deadline"], w["deadline_passed"]) == ("", False) and w["pair"]["outcome"]["met"] is None


def test_a_period_that_had_all_but_ended_with_the_term_is_the_one_it_is_judged_on():
    monthly = {"key": "m", "frequency": "monthly", "points": [["2024-04", 92.9], ["2024-05", 94.0], ["2024-06", 95.0]]}
    quarterly = {"key": "q", "frequency": "quarterly", "points": [["2024-Q1", 0.7], ["2024-Q2", 0.6]]}
    assert ai_queue.figure_at(monthly, "2024-05-30", ai_queue.PARLIAMENT) == (["2024-05", 94.0], "2024-05 had all but ended on 2024-05-30")
    assert ai_queue.figure_at(monthly, "2024-05-20", ai_queue.TERM)[0] == ["2024-04", 92.9]                  # a third of May came after
    assert ai_queue.figure_at(quarterly, "2024-05-30", ai_queue.PARLIAMENT)[0] == ["2024-Q1", 0.7]
    assert ai_queue.figure_at(monthly, "2024-05-20")[0] == ["2024-05", 94.0]                                 # a promise's own date: the period it falls in


def test_a_uk_promise_runs_to_the_end_of_its_parliament_whoever_leads_the_party(site):
    (site.config / "governments.yml").write_text(yaml.safe_dump([
        {"key": "uk-0", "country": "UK", "start": "2010-05-11", "end": "2016-07-13"}, {"key": "uk-z", "country": "UK", "start": "2022-10-25", "end": "2024-07-05"},
        {"key": "uk-a", "country": "UK", "start": "2016-07-13", "end": "2019-07-24"}, {"key": "uk-b", "country": "UK", "start": "2024-07-05", "end": "2026-07-20"},
        {"key": "us-c", "country": "US", "start": "2017-01-20", "end": "2021-01-20"}, {"key": "us-d", "country": "US", "start": "2025-01-20", "end": ""}]))
    (site.config / "parliaments.yml").write_text(yaml.safe_dump([
        {"elected": "2024-07-04", "dissolved": ""}, {"elected": "2015-05-07", "dissolved": "2017-05-03"}, {"elected": "2017-06-08", "dissolved": "2019-11-06"},
        {"elected": "2019-12-12", "dissolved": "2024-05-30"}]))
    terms = ai_queue.Terms(site.config)

    def due(gov, made, **kw):
        return ai_queue.due({"gov": gov, "made_on": made, **kw}, terms)
    assert due("uk-a", "2016-10-05") == ("2019-11-06", "end of the Parliament")                              # a snap election the same Prime Minister won: it runs on
    assert due("uk-0", "2016-03-16") == ("2017-05-03", "end of the Parliament")                              # left before that election: the Parliament it was made for
    assert due("uk-z", "2023-01-04") == ("2024-05-30", "end of the Parliament")                              # left the day after losing it: the same
    assert due("uk-a", "2017-05-18") == ("2019-11-06", "end of the Parliament")                              # the manifesto of the campaign: the next Parliament
    assert due("uk-a", "2018-02-01") == ("2019-11-06", "end of the Parliament")                              # not the day the Prime Minister left
    assert due("uk-b", "2024-06-13") == ("", "") == due("uk-b", "2024-06-13", deadline_note="end of the Parliament")      # still sitting, though the leader changed
    assert due("us-c", "2016-10-22") == ("2021-01-20", "end of the term") and due("us-d", "2025-03-04") == ("", "")
    assert due("uk-a", "2017-05-18", deadline="2022-03-31") == ("2022-03-31", "") and due("uk-a", "2017-05-18", deadline_note="once the law is passed") == ("", "")
    assert due("", "2017-05-18") == ("", "") == due("nobody", "2017-05-18")                                  # a state's or a nation's: no term is known
    (site.config / "governments.yml").write_text("not: [valid")
    assert ai_queue.due({"gov": "uk-a", "made_on": "2016-10-05"}, ai_queue.Terms(site.config)) == ("", "")


def assess(site, rec, status, run_on):
    item = next(w for w in ai_queue.promise_items(site.ledger, site.config) if w["id"] == rec["id"])
    stored = common.read_json(site.ledger / "ai" / "promise_assessments.json") or {}
    stored[rec["id"]] = {"status": status, "why": "Invented.", "evidence": [], "model": "invented-model", "run": run_on, "reviewed": False, "digest": item["digest"]}
    common.write_json(site.ledger / "ai" / "promise_assessments.json", stored)


def test_a_promise_is_asked_for_again_when_its_deadline_passes(site, monkeypatch):
    governments(site, end="")
    p = register(site, "due", "2025-01-01", deadline="2026-12-31")                                           # no figures at all
    assess(site, p, "kept", "2026-12-24")
    run(site)
    assert work_promises(site) == []
    monkeypatch.setattr(common, "today", lambda: "2026-12-31")
    run(site)
    (w,) = work_promises(site)
    assert w["deadline_passed"] is True and w["last_assessed"] == {"status": "kept", "run": "2026-12-24"}
    assess(site, p, "kept", "2026-12-31")
    monkeypatch.setattr(common, "today", lambda: "2027-12-31")                                               # settled: age alone does not reopen it
    run(site)
    assert work_promises(site) == []


def test_an_open_assessment_is_asked_for_again_after_sixty_days_but_stays_good(site, monkeypatch):
    governments(site, end="")
    recs = {status: register(site, status, "2025-01-01") for status in ("in-progress", "stalled", "not-rated", "kept", "partly-kept", "broken")}
    for status, rec in recs.items():
        assess(site, rec, status, "2026-10-25")                                                 # sixty days before 24 December
    run(site)
    assert work_promises(site) == []
    monkeypatch.setattr(common, "today", lambda: "2026-12-25")
    run(site)
    assert {w["id"] for w in work_promises(site)} == {recs[k]["id"] for k in ("in-progress", "stalled", "not-rated")}
    stored = common.read_json(site.ledger / "ai" / "promise_assessments.json")
    assert all(w["digest"] == stored[w["id"]]["digest"] for w in work_promises(site))                         # not stale: the build goes on publishing it
    ai = yaml.safe_load((site.config / "ai.yml").read_text())
    (site.config / "ai.yml").write_text(yaml.safe_dump({**ai, "reassess_after_days": 90}))
    run(site)
    assert work_promises(site) == []


def test_limits_come_from_the_file_and_can_be_raised_for_one_run(site, monkeypatch, capsys):
    ai = yaml.safe_load((site.config / "ai.yml").read_text())
    (site.config / "ai.yml").write_text(yaml.safe_dump({**ai, "limits": {"interviews": 3, "summaries": 60, "promises": 15, "new_promises": 60, "candidates": 600}}))
    assert ai_queue.limits(site.config) == {"interviews": 3, "summaries": 60, "promises": 15, "new_promises": 60, "candidates": 600}
    monkeypatch.setenv("PL_AI_LIMITS", "promises=400, new_promises=500; summaries=5 bogus candidates=lots")
    assert ai_queue.limits(site.config) == {"interviews": 3, "summaries": 60, "promises": 400, "new_promises": 500, "candidates": 600}     # never lowered
    notes = run(site)["notes"]
    assert sum("was not understood and changes nothing" in n for n in notes) == 2
    assert common.read_json(site.ledger / "ai" / "work" / "index.json")["limits"]["promises"] == 400


def test_the_index_counts_the_candidates_documents_py_wrote(site):
    common.write_json(site.ledger / "ai" / "work" / "documents.json", {"documents": [{"url": "https://a.invented.example/", "candidates": [{"id": "d_1"}, {"id": "d_2"}]},
                                                                                       {"url": "https://b.invented.example/", "candidates": [{"id": "d_3"}]}]})
    run(site)
    assert common.read_json(site.ledger / "ai" / "work" / "index.json")["candidates"] == 3


def test_interview_is_queued_again_when_a_matched_fact_check_changes_its_rating(site):
    import ledger as ledger_store
    claim_rec = schema.claim(text="Invented claim about invented jobs", speaker="Invented Speaker", rating_label="True", checker="Invented Checker",
                             url="https://checker.invented.example/jobs", reviewed_on="2026-10-01", country="UK")
    ledger_store.upsert_claims([claim_rec], via="test", root=site.ledger)
    cand = {"claim_id": claim_rec["id"], "sim": 0.9, "text": claim_rec["text"], "rating": "true", "rating_label": "True",
            "checker": "Invented Checker", "url": claim_rec["url"], "reviewed_on": "2026-10-01"}
    iid = f"iv_{7:012x}"
    common.write_json(site.ledger / "ai" / "work" / "interviews" / f"{iid}.json",
                      {"id": iid, "date": "2026-11-01", "digest": "7" * 40, "statements": [{"i": 0, "text": "Invented.", "candidates": [cand]}]})
    common.write_json(site.ledger / "interviews" / f"{iid}.json", {
        "id": iid, "digest": "7" * 40, "source_url": "https://invented.example/iv", "statements": [{
            "i": 0, "text": "Invented.", "checkworthy": True, "matches": [cand],
            "ai": {"verdict": "supported", "why": "Invented.", "evidence": [{"kind": "fact-check", "title": "Invented Checker: True", "url": claim_rec["url"]}]}}]})
    assert ai_queue.refresh_index(site.ledger, site.config)["interviews"] == []              # checked, and still sound
    claims = ledger_store.load_claims(site.ledger)
    claims[claim_rec["id"]].update(rating="false", rating_label="False")                     # the fact-checker changes its mind
    ledger_store.save_claims(claims, site.ledger)
    assert ai_queue.refresh_index(site.ledger, site.config)["interviews"] == [iid]
    work = common.read_json(site.ledger / "ai" / "work" / "interviews" / f"{iid}.json")
    assert work["statements"][0]["candidates"][0]["rating_label"] == "False"                 # and the reader is shown today's rating


# ---------------------------------------------------------------- build.py leaves out AI text whose records have changed

def test_build_publishes_ai_text_only_while_its_records_are_unchanged(tmp_path):
    import json

    import sample
    ledger = sample.tiny_ledger(tmp_path)
    out = tmp_path / "out"
    entry = {"text": "An invented summary.", "model": "invented-model", "generated": "2024-06-20T06:00:00Z", "basis": {"claims": 1, "promises": 0}}
    stored = sample.stamp_summaries(ledger, {"people": {"us:T000001": entry}, "places": {}, "governments": {"us-test-1": entry}})
    common.write_json(ledger / "ai" / "summaries.json", stored)
    b = sample.run_build(ledger, out)
    data = lambda rel: json.loads((out / rel).read_text())  # noqa: E731
    assert set(data("summaries.json")["people"]) == {"us:T000001"} and set(data("summaries.json")["governments"]) == {"us-test-1"}
    ai_rated = [p for p in data("promises.json")["promises"] if p["rated_by"] == "ai"]
    assert len(ai_rated) == 1 and not any("have since changed" in n for n in b.notes)

    # a fact-checker changes one of this person's ratings: the summary no longer describes the records
    claims = ledger_store_claims(ledger)
    cid = next(c["id"] for c in data("people/records/us-T000001.json")["claims"])
    claims[cid].update(rating="false", rating_label="False")
    save_claims(claims, ledger)
    # and the register promise's wording is corrected: its assessment was of the old wording
    rows = common.read_jsonl(ledger / "promises.jsonl")
    for r in rows:
        if r["id"] == ai_rated[0]["id"]:
            r["quote"] = "An invented corrected quote."
    common.write_jsonl(ledger / "promises.jsonl", rows)
    b = sample.run_build(ledger, out)
    assert data("summaries.json")["people"] == {} and set(data("summaries.json")["governments"]) == {"us-test-1"}
    waiting = next(p for p in data("promises.json")["promises"] if p["id"] == ai_rated[0]["id"])
    assert (waiting["rated_by"], waiting["status"]) == ("none", "not-rated") and "ai" not in waiting
    assert any("1 AI summar(ies) were written from records that have since changed" in n for n in b.notes)
    assert any("promise assessment(s) were written from records that have since changed" in n for n in b.notes)
    # a summary with no digest at all is never published
    common.write_json(ledger / "ai" / "summaries.json", {"people": {}, "places": {}, "governments": {"us-test-1": entry}})
    sample.run_build(ledger, out)
    assert data("summaries.json")["governments"] == {}


def ledger_store_claims(ledger):
    import ledger as ledger_store
    return ledger_store.load_claims(ledger)


def save_claims(claims, ledger):
    import ledger as ledger_store
    ledger_store.save_claims(claims, ledger)


def test_build_shows_todays_rating_and_withdraws_a_finding_that_no_longer_holds(tmp_path):
    import json

    import sample
    from test_build import interview
    ledger = sample.tiny_ledger(tmp_path)
    out = tmp_path / "out"
    common.write_json(ledger / "interviews" / "iv_one.json", interview())        # "supported", resting on a fact-check rated Mostly True
    sample.run_build(ledger, out)
    st = json.loads((out / "interviews" / "iv_one.json").read_text())["statements"][1]
    assert st["ai"]["verdict"] == "supported" and st["matches"][0]["rating"] == "mostly-true"

    claims = ledger_store_claims(ledger)
    claims["c_21a1f093e57e"].update(rating="false", rating_label="False")          # the fact-checker changes its rating
    save_claims(claims, ledger)
    b = sample.run_build(ledger, out)
    st = json.loads((out / "interviews" / "iv_one.json").read_text())["statements"][1]
    assert (st["matches"][0]["rating"], st["matches"][0]["rating_label"]) == ("false", "False")
    assert st["ai"]["verdict"] == "no-evidence" and st["ai"]["note"] == "evidence changed since this was assessed" and st["ai"]["evidence"] == []
    index = json.loads((out / "interviews" / "index.json").read_text())["interviews"][0]
    assert index["verdicts"] == {"supported": 0, "mixed": 0, "contradicted": 0, "no-evidence": 2}
    assert any("no longer agree with a fact-check whose rating changed" in n for n in b.notes)
    assert json.loads((ledger / "interviews" / "iv_one.json").read_text())["statements"][1]["ai"]["verdict"] == "supported"   # the ledger is not rewritten

"""The append-only ledger (pipeline/ledger.py): new records, rating changes, the shrink guard, nothing deleted."""
import pytest

import ledger as ledger_store
from common import read_json, read_jsonl, today
from sample import claim, promise


def some_claims(n, label="False", start=0):
    return [claim(text=f"Statement number {i}.", speaker="Ana Testwell", rating_label=label, checker="Checker One",
                  url=f"https://checker.example.org/{i}", reviewed_on=f"20{16 + i % 3}-05-0{1 + i % 9}", country="US", via="one")
            for i in range(start, start + n)]


def some_promises(n, label="In the Works"):
    return [promise(title=f"Promise number {i}", made_by="Pat Leaderman", status_label=label, tracker="Tracker One",
                    url=f"https://tracker.example.org/p/{i}", country="US", updated_on="2024-01-10", via="tracker-one") for i in range(n)]


# ---- claims

def test_new_claims_are_filed_by_year_of_review(tmp_path):
    out = ledger_store.upsert_claims(some_claims(6), "one", root=tmp_path)
    assert out == {"fetched": 6, "new": 6, "rating_changes": 0, "held": 6}
    assert sorted(f.name for f in (tmp_path / "claims").glob("*.jsonl")) == ["2016.jsonl", "2017.jsonl", "2018.jsonl"]
    assert all(r["reviewed_on"].startswith("2017") for r in read_jsonl(tmp_path / "claims" / "2017.jsonl"))
    assert len(ledger_store.load_claims(tmp_path)) == 6


def test_fetching_the_same_claims_again_adds_nothing(tmp_path):
    ledger_store.upsert_claims(some_claims(5), "one", root=tmp_path)
    out = ledger_store.upsert_claims(some_claims(5), "one", root=tmp_path)
    assert out["new"] == 0 and out["rating_changes"] == 0 and out["held"] == 5
    assert not (tmp_path / "claim_history.jsonl").exists()
    assert all(r["last_seen"] == today() for r in ledger_store.load_claims(tmp_path).values())


def test_a_changed_claim_rating_is_written_to_history_first(tmp_path):
    ledger_store.upsert_claims(some_claims(3), "one", root=tmp_path)
    again = some_claims(3)
    again[1] = {**again[1], "rating_label": "Half True", "rating": "mixed"}
    out = ledger_store.upsert_claims(again, "one", root=tmp_path)
    assert out["rating_changes"] == 1
    (line,) = read_jsonl(tmp_path / "claim_history.jsonl")
    assert line == {"id": again[1]["id"], "date": today(), "from": "false", "from_label": "False", "to": "mixed",
                    "to_label": "Half True", "url": again[1]["url"]}
    assert ledger_store.load_claims(tmp_path)[again[1]["id"]]["rating"] == "mixed"


def test_a_source_that_shrinks_is_ignored_for_claims(tmp_path):
    ledger_store.upsert_claims(some_claims(30), "one", root=tmp_path)
    before = {f.name: f.read_bytes() for f in (tmp_path / "claims").glob("*.jsonl")}
    with pytest.raises(ledger_store.SourceShrank):
        ledger_store.upsert_claims(some_claims(10), "one", root=tmp_path, complete=True)
    assert {f.name: f.read_bytes() for f in (tmp_path / "claims").glob("*.jsonl")} == before     # nothing was changed
    assert ledger_store.upsert_claims(some_claims(15), "one", root=tmp_path, complete=True)["held"] == 30   # exactly half is accepted


def test_claims_a_source_stops_listing_are_kept(tmp_path):
    ledger_store.upsert_claims(some_claims(30), "one", root=tmp_path)
    out = ledger_store.upsert_claims(some_claims(2, start=40), "one", root=tmp_path)             # an incremental fetch of two new ones
    assert out == {"fetched": 2, "new": 2, "rating_changes": 0, "held": 32}
    ledger_store.upsert_claims(some_claims(1), "another-source", root=tmp_path, complete=True)   # the guard counts per source
    assert len(ledger_store.load_claims(tmp_path)) == 32


# ---- dates read from the review's address, and Spanish copies

FC, WAPO = "https://www.factcheck.org", "https://www.washingtonpost.com/politics"


def dated(url, text="An invented statement.", reviewed="", said="2021-10-02", label="False"):
    return claim(text=text, speaker="Ana Testwell", rating_label=label, checker="Checker One", url=url, reviewed_on=reviewed, said_on=said, country="US", via="one")


def test_stored_checks_with_no_review_date_take_the_one_in_their_address(tmp_path):
    rows = [dated(f"{FC}/2021/10/one/"), dated(f"{WAPO}/2022/01/03/two/", said="2021-12-31"), dated(f"{WAPO}/fact-checker/"),
            dated(f"{FC}/2021/10/four/", reviewed="2021-10-20"), dated(f"{FC}/2021/10/five/", reviewed="2021-11-02")]
    ledger_store.save_claims({r["id"]: r for r in rows}, tmp_path)
    assert not (tmp_path / "claims" / "2022.jsonl").exists()
    assert ledger_store.redate(tmp_path) == {"dated_to_the_day": 1, "dated_to_the_month": 1, "moved_to_another_year": 1, "still_undated": 1}
    held = ledger_store.load_claims(tmp_path)
    assert [held[r["id"]]["reviewed_on"] for r in rows] == ["2021-10", "2022-01-03", "", "2021-10-20", "2021-11-02"]      # a date on record stays
    assert [r["id"] for r in read_jsonl(tmp_path / "claims" / "2022.jsonl")] == [rows[1]["id"]]                           # filed by the year of the review
    # a month alone sorts before every day of that month, and after the month before
    assert [r["reviewed_on"] for r in read_jsonl(tmp_path / "claims" / "2021.jsonl")] == ["", "2021-10", "2021-10-20", "2021-11-02"]
    before = {f.name: f.read_bytes() for f in (tmp_path / "claims").glob("*.jsonl")}
    assert ledger_store.redate(tmp_path)["still_undated"] == 1                                                            # run again: nothing to do
    assert {f.name: f.read_bytes() for f in (tmp_path / "claims").glob("*.jsonl")} == before


def test_a_date_from_the_address_never_replaces_the_one_on_record(tmp_path):
    month, day = f"{FC}/2021/10/one/", f"{WAPO}/2021/10/04/two/"
    get = lambda: {r["url"]: r["reviewed_on"] for r in ledger_store.load_claims(tmp_path).values()}   # noqa: E731
    ledger_store.upsert_claims([dated(month, reviewed="2021-10"), dated(day, reviewed="2021-10-04")], "one", root=tmp_path)
    ledger_store.upsert_claims([dated(month, reviewed="2021-10-07"), dated(day, reviewed="2021-10-05")], "one", root=tmp_path)
    assert get() == {month: "2021-10-07", day: "2021-10-05"}                       # the fact-checker's own metadata is better than its address
    ledger_store.upsert_claims([dated(month, reviewed="2021-10"), dated(day, reviewed="2021-10-04")], "one", root=tmp_path)
    assert get() == {month: "2021-10-07", day: "2021-10-05"}                       # a later fetch that lost the date does not undo it
    ledger_store.upsert_claims([dated(month, reviewed="2021-10-08"), dated(day, reviewed="2021-10-06")], "one", root=tmp_path)
    assert get() == {month: "2021-10-08", day: "2021-10-06"}                       # a corrected date is taken as before


def test_spanish_copies_of_english_checks_are_taken_out_with_their_search_rows(tmp_path, monkeypatch):
    import embed
    import validate
    monkeypatch.setenv("PL_FAKE_EMBED", "1")
    english, spanish = dated(f"{FC}/2021/10/one/", reviewed="2021-10"), dated(f"{FC}/es/2021/10/uno/", text="Una frase inventada.", label="Falso")
    other, alone = dated(f"{WAPO}/2021/10/04/two/", reviewed="2021-10-04"), dated(f"{FC}/es/2019/05/dos/", text="Otra frase inventada.", said="2019-05-01", label="Falso")
    ledger_store.upsert_claims([english, spanish, other, alone], "one", root=tmp_path)
    embed.build_index(tmp_path)
    vector_of = lambda cid: next((blob[n * 384:(n + 1) * 384] for y in (2019, 2021) if (tmp_path / "search" / f"{y}.json").exists()   # noqa: E731
                                  for blob in [(tmp_path / "search" / f"{y}.bin").read_bytes()]
                                  for n, row in enumerate(read_json(tmp_path / "search" / f"{y}.json")["rows"]) if row[0] == cid), None)
    kept = {c["id"]: vector_of(c["id"]) for c in (english, other)}

    assert ledger_store.drop_translations(tmp_path) == {"translations_removed": 2, "ids": sorted([spanish["id"], alone["id"]]), "search_rows_removed": 2}
    assert set(ledger_store.load_claims(tmp_path)) == set(kept) and not (tmp_path / "claims" / "2019.jsonl").exists()
    index = read_json(tmp_path / "search" / "index.json")
    assert index["years"] == [{"year": 2021, "n": 2}] and sorted(f.name for f in (tmp_path / "search").iterdir()) == ["2021.bin", "2021.json", "index.json"]
    assert {c: vector_of(c) for c in kept} == kept                                 # every row that stays keeps its own vector
    checks = validate.Checks()
    validate.check_search(checks, "Ledger", tmp_path / "search", set(kept), "search")
    assert checks.failures == 0
    assert embed.build_index(tmp_path)["new"] == 0 and "rebuilt" not in embed.build_index(tmp_path)
    assert ledger_store.drop_translations(tmp_path) == {"translations_removed": 0, "ids": [], "search_rows_removed": 0}


# ---- promises

def test_new_promises_start_their_history(tmp_path):
    rows = some_promises(3)
    out = ledger_store.upsert_promises(rows, "tracker-one", root=tmp_path)
    assert out == {"fetched": 3, "new": 3, "rating_changes": 0, "held": 3}
    history = ledger_store.load_promise_history(tmp_path)
    assert set(history) == {r["id"] for r in rows}
    assert history[rows[0]["id"]] == [{"id": rows[0]["id"], "date": "2024-01-10", "status": "in-progress", "status_label": "In the Works",
                                       "title": "First recorded here", "url": rows[0]["url"], "kind": "first-seen"}]


def test_a_changed_promise_rating_writes_history(tmp_path):
    rows = some_promises(3)
    ledger_store.upsert_promises(rows, "tracker-one", root=tmp_path)
    moved = [dict(rows[0], status_label="Promise Broken", status="broken", updated_on="2024-03-01")] + rows[1:]
    out = ledger_store.upsert_promises(moved, "tracker-one", root=tmp_path)
    assert out["rating_changes"] == 1 and out["new"] == 0
    steps = ledger_store.load_promise_history(tmp_path)[rows[0]["id"]]
    assert [(s["kind"], s["date"], s["status"]) for s in steps] == [("first-seen", "2024-01-10", "in-progress"), ("change", "2024-03-01", "broken")]
    assert "In the Works" in steps[1]["title"]                                                  # the old wording is kept on the record
    assert ledger_store.load_promises(tmp_path)[rows[0]["id"]]["status"] == "broken"
    assert len(ledger_store.load_promise_history(tmp_path)[rows[1]["id"]]) == 1                   # an unchanged promise gains nothing


def test_a_deadline_and_its_note_move_together(tmp_path):
    (row,) = some_promises(1)
    ledger_store.upsert_promises([dict(row, deadline="", deadline_note="end of the term")], "tracker-one", root=tmp_path)
    held = lambda: [ledger_store.load_promises(tmp_path)[row["id"]][k] for k in ("deadline", "deadline_note")]      # noqa: E731
    assert held() == ["", "end of the term"]
    ledger_store.upsert_promises([dict(row, deadline="2028-12-31", deadline_note="")], "tracker-one", root=tmp_path)
    assert held() == ["2028-12-31", ""]                                                          # the old note does not outlive the date that replaced it
    ledger_store.upsert_promises([row], "tracker-one", root=tmp_path)
    assert held() == ["2028-12-31", ""]                                                          # a fetch that says nothing about it changes nothing


def test_tracker_updates_are_stored_once(tmp_path):
    rows = some_promises(1)
    updates = {rows[0]["id"]: [{"date": "2023-05-01", "status_label": "Not Yet Rated", "status": "not-rated", "title": "Announced", "url": "https://tracker.example.org/u/1"},
                               {"date": "", "status_label": "Stalled", "status": "stalled", "title": "Undated: ignored", "url": ""}]}
    ledger_store.upsert_promises(rows, "tracker-one", updates, root=tmp_path)
    ledger_store.upsert_promises(rows, "tracker-one", updates, root=tmp_path)
    steps = ledger_store.load_promise_history(tmp_path)[rows[0]["id"]]
    assert [(s["kind"], s["date"]) for s in steps] == [("tracker-update", "2023-05-01"), ("first-seen", "2024-01-10")]


def test_a_source_that_shrinks_is_ignored_for_promises(tmp_path):
    ledger_store.upsert_promises(some_promises(12), "tracker-one", root=tmp_path)
    before = (tmp_path / "promises.jsonl").read_bytes(), (tmp_path / "promise_history.jsonl").read_bytes()
    with pytest.raises(ledger_store.SourceShrank):
        ledger_store.upsert_promises(some_promises(5), "tracker-one", root=tmp_path)
    assert ((tmp_path / "promises.jsonl").read_bytes(), (tmp_path / "promise_history.jsonl").read_bytes()) == before


def test_promises_a_tracker_stops_listing_are_kept(tmp_path):
    ledger_store.upsert_promises(some_promises(12), "tracker-one", root=tmp_path)
    out = ledger_store.upsert_promises(some_promises(7), "tracker-one", root=tmp_path)           # more than half: accepted
    assert out["held"] == 12 and len(ledger_store.load_promises(tmp_path)) == 12
    out = ledger_store.upsert_promises(some_promises(2), "tracker-one", root=tmp_path, complete=False)
    assert out["held"] == 12

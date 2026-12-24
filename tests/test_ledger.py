"""The append-only ledger (pipeline/ledger.py): new records, rating changes, the shrink guard, nothing deleted."""
import pytest

import ledger as ledger_store
from common import read_jsonl, today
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

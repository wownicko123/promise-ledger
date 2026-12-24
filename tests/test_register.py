"""The hand-kept register (pipeline/register.py): what one entry becomes, and what stops the run.
Every name, figure and quotation here is invented, except in the last test, which reads the real list."""
import yaml

import common
import register
import schema

DOC = "https://documents.invented.example/programme"
ENTRY = {"key": "invented-one", "country": "UK", "gov": "uk-invented", "made_by": "Invented Party", "party": "Lab", "title": "Recruit invented teachers",
         "quote": "We will recruit 500 invented teachers.", "source_url": DOC, "made_on": "2024-06-13", "topic": "Education"}
PAIR = {"target_value": 500, "target_direction": "at_or_above", "deadline": "2028-12-31", "deadline_note": "", "series_key": "invented-teachers"}


def test_a_promise_carries_the_deadline_of_its_pair_or_its_own():
    deadline = lambda e: [register.to_record(e)[k] for k in ("deadline", "deadline_note")]      # noqa: E731
    assert deadline(ENTRY) == ["", ""]
    assert deadline({**ENTRY, "pair": PAIR}) == ["2028-12-31", ""]                              # with or without a series to draw
    assert deadline({**ENTRY, "pair": {**PAIR, "deadline": "", "deadline_note": "end of the term"}}) == ["", "end of the term"]
    assert deadline({**ENTRY, "deadline": "2027-06-30", "deadline_note": "within three years", "pair": PAIR}) == ["2027-06-30", "within three years"]


def test_a_states_entry_names_its_office():
    e = {**{k: v for k, v in ENTRY.items() if k != "gov"}, "country": "US", "level": "state", "area": "TX", "office": "Governor of Texas", "made_by": "Pat Example", "party": "R"}
    r = register.to_record(e)
    assert (r["gov"], r["level"], r["area"], r["government"]) == ("", "state", "TX", "Governor of Texas, Pat Example") and schema.check_promise(r) == []
    assert register.to_record({**e, "made_by": "Governor of Texas"})["government"] == "Governor of Texas"
    assert "government" not in register.to_record(ENTRY)                                       # a national one is named from governments.yml


def test_a_deadline_that_is_not_a_date_stops_the_register():
    assert register.check_config([ENTRY, {**ENTRY, "key": "two", "pair": PAIR}], {"uk-invented"}) == []
    for wrong in ({"deadline": "2028"}, {"pair": {**PAIR, "deadline": "end of 2028"}}):
        (fault,) = register.check_config([{**ENTRY, **wrong}], {"uk-invented"})
        assert "is not a date in the form YYYY-MM-DD" in fault


def test_the_real_register_passes_and_every_pair_gives_its_promise_a_deadline(tmp_path):
    entries = register.load_config()
    keys = {g["key"] for g in yaml.safe_load((common.CONFIG / "governments.yml").read_text(encoding="utf-8"))}
    assert register.check_config(entries, keys) == []
    for e in entries:
        r = register.to_record(e)
        assert schema.check_promise(r) == [], e["key"]
        if e.get("pair"):
            assert r["deadline"] or r["deadline_note"], e["key"]

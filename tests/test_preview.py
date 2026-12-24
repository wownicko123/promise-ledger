"""tests/make_preview.py: the invented data set is reproducible, passes the gate, and is never about a real person."""
import hashlib
import json
import re

import pytest
import yaml

import common
import make_preview
import schema
import validate
from common import name_key, read_jsonl


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    """Point the generator at a scratch folder, so a test never rewrites the preview the pages are using."""
    monkeypatch.setattr(make_preview, "PREVIEW", tmp_path)
    monkeypatch.setattr(make_preview, "LEDGER", tmp_path / "ledger")
    monkeypatch.setattr(make_preview, "SITE", tmp_path / "site")
    monkeypatch.setattr(validate, "AI_CONFIG", tmp_path / "no-ai.yml")
    return tmp_path


def digest(folder):
    return {f.relative_to(folder).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(folder.rglob("*")) if f.is_file()}


def test_invented_names_stay_distinct_for_the_linker():
    import random
    names = make_preview.Names(random.Random(1))
    words = [names.new() for _ in range(3000)]
    keys = {name_key(f"Invented Person {w}") for w in words}
    assert len(keys) == 3000                                       # name_key drops digits, so numbers alone would all collide
    assert name_key("Invented Person 001") == name_key("Invented Person 002")
    assert all(re.fullmatch(r"[A-Z][a-z]{5}", w) for w in words)


def test_the_generator_refuses_a_roster_entry_that_is_not_marked_as_invented(scratch):
    class Roster:
        def everyone(self):
            return [{"id": "us:INV00001", "name": "Invented Person Bakemo", "aliases": []},
                    {"id": "us:B000444", "name": "A Real Sounding Name", "aliases": []}]
    with pytest.raises(SystemExit, match="could be mistaken for real"):
        make_preview.refuse_if_anything_looks_real(Roster(), [], [], [], [])


def test_the_generator_refuses_unmarked_text(scratch):
    class Roster:
        def everyone(self):
            return [{"id": "us:INV00001", "name": "Invented Person Bakemo", "aliases": []}]
    claim = {"id": "c_1", "text": "The senator voted against the bill.", "speaker": "Invented Person Bakemo", "title": "", "checker": "", "context": ""}
    with pytest.raises(SystemExit):
        make_preview.refuse_if_anything_looks_real(Roster(), [], [], [claim], [])
    claim["text"] = "Invented claim 0001 about a vote (test data)"
    make_preview.refuse_if_anything_looks_real(Roster(), [], [], [claim], [])            # marked: accepted


def test_invented_governments_never_carry_a_real_leader_label_or_key():
    real = yaml.safe_load((common.CONFIG / "governments.yml").read_text(encoding="utf-8")) or []
    invented, _from_config = make_preview.invented_governments()
    assert len(invented) >= 4 and {g["country"] for g in invented} == {"US", "UK"}
    text = json.dumps(invented)
    for g in real:
        assert g["key"] not in text and g["leader"] not in text and g["label"] not in text
    assert all("invented" in g["key"] and "(test data)" in g["label"] for g in invented)
    assert sum(1 for g in invented if g["note"]) == 1


def test_the_same_seed_writes_the_same_ledger(scratch):
    first = make_preview.write_ledger()
    one = digest(scratch / "ledger")
    second = make_preview.write_ledger()
    assert first == second and digest(scratch / "ledger") == one and len(one) > 80


def test_the_whole_preview_builds_passes_the_gate_and_is_refused_as_real(scratch, capsys):
    assert make_preview.main() == 0
    ledger, data = scratch / "ledger", scratch / "site" / "data"
    meta = json.loads((data / "meta.json").read_text())
    assert meta["preview"] is True
    assert meta["counts"]["claims"] == 9000 and meta["counts"]["promises"] == 600 and meta["counts"]["interviews"] == 6 and meta["counts"]["pairs"] == 8
    assert 2000 < meta["counts"]["people"] < 3000 and len(meta["trackers"]) == 8 and len(meta["checkers"]) == 6

    # the gate passes it as test data, and refuses it outright as real data
    capsys.readouterr()
    assert validate.main(["--ledger", str(ledger), "--data", str(data)]) == 0
    assert validate.main(["--ledger", str(ledger), "--data", str(data), "--strict"]) == 1
    said = capsys.readouterr().out
    assert "preview is true" in said and "holds invented test data" in said

    # every person is invented; nobody shares a name or an id with the real roster, and no real leader is named anywhere
    roster = [p for f in sorted((ledger / "people").glob("*.jsonl")) for p in read_jsonl(f)]
    assert all(p["name"].startswith("Invented Person ") and p["id"].split(":")[1].lower().startswith("inv") for p in roster)
    real_ids, real_names = set(), set()
    for f in sorted((common.LEDGER / "people").glob("*.jsonl")):
        for p in read_jsonl(f):
            real_ids.add(p["id"])
            real_names.add(name_key(p["name"]))
    assert not real_ids & {p["id"] for p in roster} and not real_names & {name_key(p["name"]) for p in roster}
    leaders = [g["leader"] for g in yaml.safe_load((common.CONFIG / "governments.yml").read_text(encoding="utf-8")) or []]
    for f in sorted(data.rglob("*.json")):
        text = f.read_text(encoding="utf-8")
        assert not [name for name in leaders if name in text], f.name

    # every promise, claim and interview statement is marked as invented
    promises = json.loads((data / "promises.json").read_text())["promises"]
    assert all("(test data)" in p["title"] for p in promises)
    rated = {k: sum(1 for p in promises if p["rated_by"] == k) for k in ("tracker", "ai", "none")}
    assert rated["tracker"] == 150 and rated["ai"] + rated["none"] == 450 and 250 < rated["ai"] < 350
    monthly = 0
    for year in json.loads((data / "claims" / "index.json").read_text())["years"]:
        claims = json.loads((data / "claims" / f"{year}.json").read_text())["claims"]
        monthly += sum(1 for c in claims if len(c["reviewed_on"]) == 7)
        assert all("(test data)" in c["text"] for c in claims)
        assert all(c["person_id"] is None or c["person_id"].split(":")[1].lower().startswith("inv") for c in claims)

    # every place on the scale of ratings is in use, and some checks are dated only to the month
    seen = {r for ch in meta["checkers"] for r in ch["ratings"]}
    assert seen == set(schema.RATINGS) and 200 < monthly < 500

    # the site folder is docs/ by links, with the invented data in place of data/
    site = scratch / "site"
    linked = sorted(p.name for p in site.iterdir() if p.is_symlink())
    assert linked == sorted(p.name for p in (make_preview.ROOT / "docs").iterdir() if p.name != "data")
    assert (site / "data").is_dir() and not (site / "data").is_symlink()

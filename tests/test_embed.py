"""The search index: rows are only ever added, in a fixed order, and untouched years stay byte for byte the same.
Run with the hashed-word stand-in (PL_FAKE_EMBED=1): the real model cannot be downloaded in tests. Every claim is invented."""
import numpy as np
import pytest

import common
import embed
import ledger as ledger_store
import schema


def claim(n, year=2026, rating="False", speaker="Invented Speaker", text=None):
    return schema.claim(text=text or f"Invented claim number {n} about invented things", speaker=speaker, rating_label=rating,
                        checker="Invented Checker", url=f"https://checker.invented.example/{n}", reviewed_on=f"{year}-03-{(n % 27) + 1:02d}", country="UK")


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("PL_FAKE_EMBED", "1")
    root = tmp_path / "ledger"
    ledger_store.upsert_claims([claim(1, 2024), claim(2, 2024), claim(3, 2025), claim(4, 2026)], via="test", root=root)
    return root


def files(root):
    return {f.name: f.read_bytes() for f in sorted((root / "search").iterdir())}


def test_fake_embedder_gives_unit_vectors_that_repeat_and_reflect_shared_words():
    e = embed.FakeEmbedder()
    v = e.embed(["Invented unemployment is 4.2 per cent", "Invented unemployment is 4.2 per cent", "invented unemployment is 4.6 per cent", "Something else entirely here"])
    assert v.shape == (4, 384) and v.dtype == np.float32
    assert np.allclose(np.linalg.norm(v, axis=1), 1.0, atol=1e-6)
    assert np.array_equal(v[0], v[1]) and float(v[0] @ v[2]) > 0.7 > float(v[0] @ v[3])
    assert embed.FakeEmbedder().embed([]).shape == (0, 384)
    q = embed.quantise(v)
    assert q.dtype == np.int8 and q.min() >= -127 and q.max() <= 127


def test_index_shape_matches_the_data_contract(ledger):
    info = embed.build_index(ledger)
    assert info["records"] == 4 and info["new"] == 4 and "rebuilt" not in info
    index = common.read_json(ledger / "search" / "index.json")
    assert index == {"model": embed.FAKE_MODEL, "revision": "1", "pooling": "cls", "dim": 384, "quant": "int8",
                     "years": [{"year": 2026, "n": 1}, {"year": 2025, "n": 1}, {"year": 2024, "n": 2}]}      # newest first
    y = common.read_json(ledger / "search" / "2024.json")
    assert y["year"] == 2024 and [len(r) for r in y["rows"]] == [8, 8]
    row = y["rows"][0]
    c = ledger_store.load_claims(ledger)[row[0]]
    assert row == [c["id"], c["text"], "false", "False", "Invented Checker", c["url"], "Invented Speaker", c["reviewed_on"]]
    assert (ledger / "search" / "2024.bin").stat().st_size == 2 * 384
    stored = np.frombuffer((ledger / "search" / "2024.bin").read_bytes(), dtype=np.int8).reshape(2, 384)
    assert np.array_equal(stored[0], embed.quantise(embed.FakeEmbedder().embed([row[1]]))[0])


def test_rows_are_appended_and_untouched_years_are_byte_identical(ledger):
    embed.build_index(ledger)
    before = files(ledger)
    assert embed.build_index(ledger)["new"] == 0 and files(ledger) == before                 # nothing new: nothing changes at all
    # an earlier-dated claim arrives later: it goes at the END of its year, not into date order
    early = claim(9, 2024)
    early["reviewed_on"] = "2024-01-01"
    ledger_store.upsert_claims([early, claim(5, 2026)], via="test", root=ledger)
    info = embed.build_index(ledger)
    after = files(ledger)
    assert info["new"] == 2 and after["2025.json"] == before["2025.json"] and after["2025.bin"] == before["2025.bin"]
    assert after["2024.bin"][:len(before["2024.bin"])] == before["2024.bin"] and len(after["2024.bin"]) == 3 * 384
    old_rows, new_rows = common.read_json(ledger / "search" / "2024.json")["rows"], None
    assert [r[0] for r in old_rows][:2] == [r[0] for r in __import__("json").loads(before["2024.json"])["rows"]]
    assert old_rows[2][0] == early["id"]


def test_only_new_rows_are_embedded(ledger):
    class Counting(embed.FakeEmbedder):
        seen: list = []

        def embed(self, texts):
            Counting.seen.append(list(texts))
            return super().embed(texts)
    embed.build_index(ledger, Counting())
    Counting.seen.clear()
    embed.build_index(ledger, Counting())
    assert Counting.seen == []                                                               # the model is not even called
    ledger_store.upsert_claims([claim(7, 2025)], via="test", root=ledger)
    embed.build_index(ledger, Counting())
    assert Counting.seen == [["Invented claim number 7 about invented things"]]


def test_which_claims_are_indexed(tmp_path, monkeypatch):
    monkeypatch.setenv("PL_FAKE_EMBED", "1")
    root = tmp_path / "ledger"
    unrated_named = claim(1, rating="Unmapped wording")                                     # unrated but someone said it: indexed
    unrated_anon = claim(2, rating="Unmapped wording", speaker="")                          # unrated and nobody named: not indexed
    rated_anon = claim(3, speaker="")                                                        # rated: indexed
    undated = claim(4)
    undated["reviewed_on"] = ""
    said = claim(5)
    said["reviewed_on"], said["said_on"] = "", "2019-05-05"                                  # filed by the year it was said
    ledger_store.upsert_claims([unrated_named, unrated_anon, rated_anon, undated, said], via="test", root=root)
    info = embed.build_index(root)
    ids = {r[0] for y in (2019, 2026) for r in common.read_json(root / "search" / f"{y}.json")["rows"]}
    assert ids == {unrated_named["id"], rated_anon["id"], said["id"]} and info["undated_skipped"] == 1
    assert common.read_json(root / "search" / "2019.json")["rows"][0][0] == said["id"]


def test_a_claim_dated_to_the_month_is_indexed_under_its_year_and_keeps_the_month(ledger):
    embed.build_index(ledger)
    monthly = schema.claim(text="Invented claim dated to the month", speaker="Invented Speaker", rating_label="Needs context", checker="Invented Checker",
                           url="https://checker.invented.example/2025/10/a-check/", reviewed_on="2025-10", said_on="2024-12-30", country="UK")
    ledger_store.upsert_claims([monthly], via="test", root=ledger)
    info = embed.build_index(ledger)
    assert info["new"] == 1 and info["undated_skipped"] == 0
    row = common.read_json(ledger / "search" / "2025.json")["rows"][-1]
    assert row[0] == monthly["id"] and row[2:4] == ["misleading", "Needs context"] and row[7] == "2025-10"


def test_changed_text_keeps_its_old_row_but_a_changed_rating_is_brought_up_to_date(ledger):
    embed.build_index(ledger)
    before = files(ledger)
    claims = ledger_store.load_claims(ledger)
    cid = common.read_json(ledger / "search" / "2025.json")["rows"][0][0]
    claims[cid]["text"] = "Invented claim reworded by the invented checker"
    claims[cid]["rating"], claims[cid]["rating_label"] = "mixed", "Half True"
    ledger_store.save_claims(claims, ledger)
    info = embed.build_index(ledger)
    row = common.read_json(ledger / "search" / "2025.json")["rows"][0]
    assert info["text_changed_upstream"] == 1 and info["new"] == 0
    assert row[1] == "Invented claim number 3 about invented things" and row[2:4] == ["mixed", "Half True"]
    after = files(ledger)
    assert after["2025.bin"] == before["2025.bin"] and after["2024.json"] == before["2024.json"]


def test_a_different_model_or_revision_rebuilds_everything_and_says_so(ledger, monkeypatch):
    embed.build_index(ledger)

    class Other(embed.FakeEmbedder):
        revision = "2"
    info = embed.build_index(ledger, Other())
    assert "revision" in info["rebuilt"] and info["new"] == 4
    assert common.read_json(ledger / "search" / "index.json")["revision"] == "2"
    # a file cut short by a failed run is noticed and repaired the same way
    (ledger / "search" / "2024.bin").write_bytes(b"\x00" * 100)
    assert "do not agree" in embed.build_index(ledger, Other())["rebuilt"]
    assert (ledger / "search" / "2024.bin").stat().st_size == 2 * 384


def test_real_embedder_is_chosen_without_the_flag_and_loads_nothing_until_used(monkeypatch):
    monkeypatch.delenv("PL_FAKE_EMBED", raising=False)
    e = embed.get_embedder()
    assert isinstance(e, embed.Embedder) and e.model == "Xenova/bge-small-en-v1.5" and e._session is None
    assert e.embed([]).shape == (0, 384)                                                     # no download for nothing
    assert (embed.MODEL_FILE, embed.POOLING, embed.DIM) == ("onnx/model_quantized.onnx", "cls", 384)


def test_a_time_allowance_leaves_the_rest_for_the_next_run_and_never_leaves_a_broken_index(ledger, monkeypatch):
    monkeypatch.setattr(embed, "CHUNK", 1)
    clock = iter(range(0, 100000, 100))                    # every look at the clock is 100 seconds later
    monkeypatch.setattr(embed.time, "monotonic", lambda: next(clock))
    first = embed.build_index(ledger, minutes=1)           # one minute: room for the first chunk only
    assert first["new"] == 1 and first["left_for_next_run"] == 3
    index = common.read_json(ledger / "search" / "index.json")
    assert [y["year"] for y in index["years"]] == [2026] and index["years"][0]["n"] == 1      # newest year first, unfinished years not listed
    assert sorted(f.name for f in (ledger / "search").iterdir()) == ["2026.bin", "2026.json", "index.json"]
    second = embed.build_index(ledger)                     # no allowance: the rest is done, and nothing is rebuilt
    assert second["new"] == 3 and "left_for_next_run" not in second and "rebuilt" not in second
    whole = files(ledger)
    monkeypatch.undo()
    monkeypatch.setenv("PL_FAKE_EMBED", "1")
    assert embed.build_index(ledger)["new"] == 0 and files(ledger) == whole
    assert sum(len(common.read_json(ledger / "search" / f"{y}.json")["rows"]) for y in (2024, 2025, 2026)) == 4

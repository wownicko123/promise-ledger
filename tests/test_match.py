"""Candidate fact-checks for a statement: ranking, the floor, the cap, and speed at 50,000 vectors.
Run with the hashed-word stand-in, so "close" here means "shares words", not "means the same". Every claim is invented."""
import time

import numpy as np
import pytest

import common
import embed
import ledger as ledger_store
import match
import schema

TEXTS = ["Invented unemployment is 4.2 per cent",
         "Invented unemployment is 4.2 per cent in Scotland",
         "Invented unemployment fell to 4.2 per cent last year under this invented government",
         "Invented schools got 500 invented teachers",
         "Invented hospital waiting lists fell",
         "Invented crime rose by a tenth"]


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("PL_FAKE_EMBED", "1")
    root = tmp_path / "ledger"
    claims = [schema.claim(text=t, speaker="Invented Speaker", rating_label="False" if n % 2 else "True", checker="Invented Checker",
                           url=f"https://checker.invented.example/{n}", reviewed_on=f"202{4 + n % 3}-02-0{n + 1}", country="UK")
              for n, t in enumerate(TEXTS)]
    ledger_store.upsert_claims(claims, via="test", root=root)
    embed.build_index(root)
    return root


def test_best_first_with_every_field_the_work_file_needs(ledger):
    (found,) = match.candidates(["Invented unemployment is 4.2 per cent"], k=5, floor=0.5, ledger=ledger)
    assert [c["text"] for c in found][:2] == TEXTS[:2]
    assert found[0]["sim"] == 1.0 and found[0]["sim"] > found[1]["sim"] >= found[-1]["sim"] >= 0.5
    assert set(found[0]) == {"claim_id", "sim", "text", "speaker", "rating", "rating_label", "checker", "url", "reviewed_on"}
    claim = ledger_store.load_claims(ledger)[found[0]["claim_id"]]
    assert (found[0]["rating"], found[0]["rating_label"], found[0]["url"], found[0]["reviewed_on"]) == \
           (claim["rating"], claim["rating_label"], claim["url"], claim["reviewed_on"])
    assert all(TEXTS[3] != c["text"] for c in found)                                        # unrelated claims stay out


def test_floor_and_cap(ledger):
    q = ["Invented unemployment is 4.2 per cent", "Nothing in common with any stored words whatsoever", ""]
    loose, none, empty = match.candidates(q, k=2, floor=0.3, ledger=ledger)
    assert len(loose) == 2 and none == [] and empty == []
    strict = match.candidates(q[:1], k=5, floor=0.999, ledger=ledger)[0]
    assert [c["text"] for c in strict] == TEXTS[:1]
    assert match.candidates([], ledger=ledger) == []
    assert match.candidates(q[:1], ledger=ledger)[0][0]["sim"] >= 0.72                       # the default floor


def test_no_index_means_no_candidates_and_a_model_mismatch_is_refused(tmp_path, ledger):
    assert match.candidates(["Invented"], ledger=tmp_path / "empty") == [[]]

    class Other(embed.FakeEmbedder):
        model = "another/model"
    with pytest.raises(ValueError, match="made with"):
        match.candidates(["Invented"], ledger=ledger, embedder=Other())


def test_index_is_read_once_and_a_damaged_file_is_reported(ledger):
    a, b = match.load(ledger), match.load(ledger)
    assert a is b and len(a) == len(TEXTS) and a.vectors.dtype == np.float32
    assert np.allclose(np.linalg.norm(a.vectors, axis=1), 1.0, atol=1e-5)
    (ledger / "search" / "2024.bin").write_bytes(b"\x01" * 10)
    with pytest.raises(ValueError, match="damaged"):
        match.load(ledger, fresh=True)


def test_ties_are_broken_the_same_way_every_time(tmp_path, monkeypatch):
    monkeypatch.setenv("PL_FAKE_EMBED", "1")
    root = tmp_path / "ledger"
    same = [schema.claim(text="Invented identical wording", speaker="Invented Speaker", rating_label="False", checker=f"Invented Checker {n}",
                         url=f"https://checker.invented.example/same-{n}", reviewed_on="2026-01-01", country="UK") for n in range(8)]
    ledger_store.upsert_claims(same, via="test", root=root)
    embed.build_index(root)
    first = [c["claim_id"] for c in match.candidates(["Invented identical wording"], k=3, ledger=root)[0]]
    assert first == sorted(c["id"] for c in same)[:3]
    assert first == [c["claim_id"] for c in match.candidates(["Invented identical wording"], k=3, ledger=root, index=match.load(root, fresh=True))[0]]


def test_three_hundred_statements_against_fifty_thousand_vectors_is_quick(tmp_path, monkeypatch):
    monkeypatch.setenv("PL_FAKE_EMBED", "1")
    rng = np.random.default_rng(7)
    n, folder = 50_000, tmp_path / "ledger" / "search"
    folder.mkdir(parents=True)
    vectors = rng.standard_normal((n, 384)).astype(np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    planted = embed.FakeEmbedder().embed(["Invented planted claim about invented unemployment"])[0]
    vectors[31_337] = planted
    (folder / "2026.bin").write_bytes(embed.quantise(vectors).tobytes())
    common.write_json(folder / "2026.json", {"year": 2026, "rows": [[f"c_{i:012x}", f"Invented row {i}", "false", "False", "Invented Checker",
                                                                     f"https://checker.invented.example/{i}", "", "2026-01-01"] for i in range(n)]})
    common.write_json(folder / "index.json", {"model": embed.FAKE_MODEL, "revision": "1", "pooling": "cls", "dim": 384, "quant": "int8",
                                              "years": [{"year": 2026, "n": n}]})
    index = match.load(tmp_path / "ledger")
    queries = ["Invented planted claim about invented unemployment"] + [f"Invented statement {i} about nothing stored" for i in range(299)]
    start = time.perf_counter()
    found = match.candidates(queries, index=index)
    took = time.perf_counter() - start
    assert found[0][0]["claim_id"] == f"c_{31_337:012x}" and found[0][0]["sim"] >= 0.99
    assert sum(len(f) for f in found[1:]) == 0 and took < 5.0, took

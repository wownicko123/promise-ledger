#!/usr/bin/env python3
"""Sentence embeddings, and the search index of fact-checked claims built from them.

    python pipeline/embed.py [--ledger ledger] [--rebuild] [--print-revision]

Two jobs:

1. `get_embedder().embed(texts)` turns sentences into 384-number unit vectors with
   Xenova/bge-small-en-v1.5, the same model file the browser loads, so a sentence embedded here
   and the same sentence pasted into the page land in the same place.

2. Run as a script, it keeps ledger/search/ up to date (the shape is in pipeline/DATA.md):

       index.json     which model made the vectors, and how many rows each year has
       <year>.json    one row per claim: id, text, rating, rating_label, checker, url, speaker, reviewed_on
       <year>.bin     one 384-byte vector per row, in the same order

   Rules it keeps:
     * Rows are only ever added at the end, and new rows go in a fixed order (date, then id), so a
       year that gains no claims is byte-for-byte the same after every run and git stores it once.
     * Only new rows are embedded. A run with nothing new does not load the model at all.
     * A claim is indexed only if it has a rating other than "unrated" or names a speaker:
       an unrated claim by nobody in particular is no use as a match.
     * A row's text never changes once written, because its vector was made from that text. If the
       fact-checker later rewords the claim, the old row stays and the run report counts it. The
       rating, label, checker, link, speaker and date columns ARE brought up to date, so the
       matcher never shows a rating the fact-checker has since changed.
     * If the model or revision in index.json is not the one named below, every vector is stale:
       the whole index is rebuilt and the run says so.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402

import common  # noqa: E402
import ledger as ledger_store  # noqa: E402

# ---------------------------------------------------------------- the model

MODEL_REPO = "Xenova/bge-small-en-v1.5"
MODEL_FILE = "onnx/model_quantized.onnx"      # the 34 MB "q8" file transformers.js loads with dtype: 'q8'
TOKENIZER_FILE = "tokenizer.json"
POOLING = "cls"                               # bge models put the sentence in the first ([CLS]) token
DIM = 384
QUANT = "int8"                                # stored as round(value x 127) in one signed byte

# The exact version of the model files, as a Hugging Face commit hash.
#
# Pinned to the commit Hugging Face listed for the model on 1 October 2026 (the files had not changed since
# July 2025). To move to a newer version, run
#     python pipeline/embed.py --print-revision
# on a machine that can reach huggingface.co and paste the hash it prints here. The page reads the revision
# from the search index, so the browser always loads the same files. Changing this value makes the next run
# rebuild the whole index, which is what you want: vectors from two versions must never be mixed.
MODEL_REVISION = "ea104dacec62c0de699686887e3f920caeb4f3e3"   # Xenova/bge-small-en-v1.5 as last changed on 22 July 2025

MAX_TOKENS = 256      # a claim is at most 400 characters, about 100 tokens; longer input is cut here
CHUNK = 1024          # claims embedded between two looks at the clock (see `minutes` in build_index)
BATCH = 32            # sentences per model call: small enough for a 4-CPU runner's memory, big enough to be quick

FAKE_MODEL = "fake/hashed-words-384"          # recorded in index.json so fake vectors can never pass for real ones


class Embedder:
    """The real model, run on the CPU through onnxruntime. Loaded the first time it is used."""

    model = MODEL_REPO
    revision = MODEL_REVISION

    def __init__(self):
        self._session = None
        self._tokenizer = None
        self._inputs: set[str] = set()

    def _load(self) -> None:
        if self._session is not None:
            return
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer
        if not re.fullmatch(r"[0-9a-f]{40}", MODEL_REVISION):
            print(f"[warn] embed: model revision is {MODEL_REVISION!r}, not a pinned commit hash (see the note in embed.py)", flush=True)
        tok = Tokenizer.from_file(hf_hub_download(MODEL_REPO, TOKENIZER_FILE, revision=MODEL_REVISION))
        tok.enable_truncation(max_length=MAX_TOKENS)
        tok.enable_padding(pad_id=0, pad_token="[PAD]")
        self._tokenizer = tok
        self._session = ort.InferenceSession(hf_hub_download(MODEL_REPO, MODEL_FILE, revision=MODEL_REVISION),
                                             providers=["CPUExecutionProvider"])
        self._inputs = {i.name for i in self._session.get_inputs()}

    def embed(self, texts: list[str]) -> np.ndarray:
        """Unit vectors, one row per text, float32, shape [len(texts), 384]."""
        if not texts:
            return np.zeros((0, DIM), dtype=np.float32)
        self._load()
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        # Longest first, so each batch is padded to a similar length and little work is wasted on padding.
        order = sorted(range(len(texts)), key=lambda i: -len(texts[i]))
        for at in range(0, len(order), BATCH):
            idx = order[at:at + BATCH]
            enc = self._tokenizer.encode_batch([texts[i] for i in idx])
            feeds = {"input_ids": [e.ids for e in enc],
                     "attention_mask": [e.attention_mask for e in enc],
                     "token_type_ids": [e.type_ids for e in enc]}
            feeds = {k: np.asarray(v, dtype=np.int64) for k, v in feeds.items() if k in self._inputs}
            hidden = self._session.run(None, feeds)[0]          # [batch, tokens, 384]
            cls = hidden[:, 0].astype(np.float32)               # CLS pooling
            out[idx] = cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-12)
        return out


class FakeEmbedder:
    """A stand-in for tests and for places with no route to the model. NOT a language model.

    Each word is hashed to a fixed direction and a sentence is the sum of its words, scaled to
    length one. So the same sentence always gives the same vector, and sentences sharing most of
    their words come out close together, which is enough to test the plumbing: ordering, floors,
    files. It knows nothing about meaning ("rose" and "increased" are unrelated to it).
    """

    model = FAKE_MODEL
    revision = "1"

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for row, text in enumerate(texts):
            words = re.findall(r"[a-z0-9]+", (text or "").lower()) or [""]
            for w in words:
                h = hashlib.sha256(w.encode("utf-8")).digest()
                for k in range(0, 16, 4):                       # four directions per word, each +1 or -1
                    out[row, int.from_bytes(h[k:k + 2], "big") % DIM] += 1.0 if h[k + 2] & 1 else -1.0
            n = float(np.linalg.norm(out[row]))
            if n == 0.0:
                out[row, 0], n = 1.0, 1.0
            out[row] /= n
        return out


def fake_wanted() -> bool:
    return os.environ.get("PL_FAKE_EMBED", "").strip() == "1"


def get_embedder():
    """The real model, unless PL_FAKE_EMBED=1 asks for the stand-in."""
    if fake_wanted():
        print("[warn] embed: PL_FAKE_EMBED=1, using the hashed-word stand-in, not the language model", file=sys.stderr, flush=True)
        return FakeEmbedder()
    return Embedder()


def quantise(vectors: np.ndarray) -> np.ndarray:
    """Unit vectors to signed bytes: each value times 127, rounded. This is what the .bin files hold."""
    return np.clip(np.rint(vectors * 127.0), -127, 127).astype(np.int8)


# ---------------------------------------------------------------- the index

ROW_COLS = ["id", "text", "rating", "rating_label", "checker", "url", "speaker", "reviewed_on"]


def _row(c: dict) -> list:
    return [c["id"], c.get("text", ""), c.get("rating", "unrated"), c.get("rating_label", ""), c.get("checker", ""),
            c.get("url", ""), c.get("speaker", ""), c.get("reviewed_on", "")]


def _year_of(c: dict) -> int | None:
    """The year a claim is filed under: the review date's, else the date it was said. None if neither is known."""
    d = common.day_or_month(c.get("reviewed_on")) or common.day_or_month(c.get("said_on"))      # a review may be dated to the month
    return int(d[:4]) if d else None


def _indexable(c: dict) -> bool:
    return bool(c.get("id") and c.get("text") and (c.get("rating", "unrated") != "unrated" or c.get("speaker")))


def _order(c: dict) -> tuple:
    return (c.get("reviewed_on") or c.get("said_on") or "", c["id"])


def _read_existing(folder: Path, embedder) -> tuple[dict[int, list[list]], str]:
    """Rows already stored, by year, and "" if they can be kept or the reason they cannot."""
    index = common.read_json(folder / "index.json")
    if not isinstance(index, dict):
        return {}, "" if not any(folder.glob("*.bin")) else "index.json is missing or unreadable"
    for key, want in (("model", embedder.model), ("revision", embedder.revision), ("pooling", POOLING),
                      ("dim", DIM), ("quant", QUANT)):
        if index.get(key) != want:
            return {}, f"index was made with {key} {index.get(key)!r}, the code now uses {want!r}"
    rows: dict[int, list[list]] = {}
    for entry in index.get("years") or []:
        year = entry.get("year")
        data = common.read_json(folder / f"{year}.json")
        got = data.get("rows") if isinstance(data, dict) else None
        binfile = folder / f"{year}.bin"
        if not isinstance(got, list) or len(got) != entry.get("n") or not binfile.exists() \
                or binfile.stat().st_size != len(got) * DIM or any(not isinstance(r, list) or len(r) != len(ROW_COLS) for r in got):
            return {}, f"the files for {year} do not agree with index.json (a run was probably cut short)"
        rows[int(year)] = got
    return rows, ""


def _write_bytes(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def build_index(ledger: Path = common.LEDGER, embedder=None, rebuild: bool = False, minutes: float = 0) -> dict:
    """Bring ledger/search up to date with ledger/claims. Returns what was done, for the run report.

    `minutes` is a time allowance (0 for none). The newest years are done first, and when the time is
    used up the rest is left for the next run: what is on disk is always complete for the claims it
    lists, so a long first fill is spread over several days instead of sinking the whole refresh.
    """
    ledger = Path(ledger)
    folder = ledger / "search"
    embedder = embedder or get_embedder()
    claims = ledger_store.load_claims(ledger)
    existing, why = _read_existing(folder, embedder)
    if rebuild and not why:
        why = "--rebuild was asked for"
    rebuilt = bool(why)
    if rebuilt:
        existing = {}

    where = {row[0]: (year, i) for year, rows in existing.items() for i, row in enumerate(rows)}
    refreshed: set[int] = set()
    text_changed = undated = 0
    fresh: dict[int, list[dict]] = {}
    for cid in sorted(claims):
        c = claims[cid]
        if cid in where:
            year, i = where[cid]
            old, new = existing[year][i], _row(c)
            if new[1] != old[1]:
                text_changed += 1             # the stored text is what the stored vector means: keep both
            new[1] = old[1]
            if new != old:
                existing[year][i] = new
                refreshed.add(year)
            continue
        if not _indexable(c):
            continue
        year = _year_of(c)
        if year is None:
            undated += 1
            continue
        fresh.setdefault(year, []).append(c)

    folder.mkdir(parents=True, exist_ok=True)
    added = left = 0
    started = time.monotonic()
    for year in sorted(set(existing) | set(fresh), reverse=True):      # newest first
        waiting = sorted(fresh.get(year, []), key=_order)
        new_claims, parts = [], []
        for at in range(0, len(waiting), CHUNK):
            if minutes and (added or new_claims) and time.monotonic() - started > minutes * 60:
                break                                                   # out of time: the rest waits for the next run
            part = waiting[at:at + CHUNK]
            parts.append(quantise(embedder.embed([c.get("text", "") for c in part])).tobytes())
            new_claims += part
        left += len(waiting) - len(new_claims)
        rows = existing.get(year, []) + [_row(c) for c in new_claims]
        if new_claims:
            old_bytes = (folder / f"{year}.bin").read_bytes() if year in existing else b""
            _write_bytes(folder / f"{year}.bin", old_bytes + b"".join(parts))       # vectors first: a cut-short run is then caught
            added += len(new_claims)
        if new_claims or year in refreshed:
            common.write_json(folder / f"{year}.json", {"year": year, "rows": rows})
        if rows or year in existing:                                    # a year with nothing embedded yet is not listed
            existing[year] = rows
    if rebuilt:
        for f in folder.iterdir():            # years that no longer have any indexable claim (only after a rebuild)
            m = re.fullmatch(r"(\d{4})\.(json|bin)", f.name)
            if m and int(m[1]) not in existing:
                f.unlink()

    index = {"model": embedder.model, "revision": embedder.revision, "pooling": POOLING, "dim": DIM, "quant": QUANT,
             "years": [{"year": y, "n": len(existing[y])} for y in sorted(existing, reverse=True)]}
    if common.read_json(folder / "index.json") != index:
        common.write_json(folder / "index.json", index)

    info = {"records": sum(len(r) for r in existing.values()), "new": added, "years": len(existing),
            "text_changed_upstream": text_changed, "undated_skipped": undated, "model": embedder.model,
            "revision": embedder.revision}
    if rebuilt and why:
        info["rebuilt"] = why
    if left:
        info["left_for_next_run"] = left
    return info


def print_revision() -> int:
    """Ask Hugging Face for the current commit hash of the model, to paste into MODEL_REVISION."""
    from huggingface_hub import HfApi
    sha = HfApi().model_info(MODEL_REPO, revision="main").sha
    print(sha)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ledger", default=str(common.LEDGER))
    ap.add_argument("--status", default="", help="run report to write to (default docs/data/status.json)")
    ap.add_argument("--rebuild", action="store_true", help="throw the stored vectors away and embed every claim again")
    ap.add_argument("--print-revision", action="store_true", help="print the model's current commit hash and stop")
    ap.add_argument("--minutes", type=float, default=0, help="stop embedding new claims after this many minutes and leave the rest for the next run (default: no limit)")
    args = ap.parse_args(argv)
    if args.print_revision:
        return print_revision()
    report = common.Report(Path(args.status) if args.status else None)
    entry = report.run("Search index (claim matcher)", build_index, Path(args.ledger), None, args.rebuild, args.minutes)
    if entry.get("left_for_next_run"):
        print(f"[note] out of time: {entry['left_for_next_run']} claim(s) left for the next run", flush=True)
    if entry.get("rebuilt"):
        print(f"[note] the whole search index was rebuilt: {entry['rebuilt']}", flush=True)
    return 0 if entry.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

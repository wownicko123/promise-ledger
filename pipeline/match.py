"""Find stored fact-checks whose wording is close to a statement.

    import match
    found = match.candidates(["Unemployment is at a fifty-year low."], k=5, floor=0.72)
    # found[0] -> [{"claim_id", "sim", "text", "speaker", "rating", "rating_label", "checker", "url", "reviewed_on"}, ...]

The index (ledger/search, made by embed.py) is read once and kept in memory: about 20 MB as stored
bytes for 50,000 claims, 77 MB once turned into numbers. Scoring a few hundred statements against
it is one matrix product and takes well under a second.

Close wording is not the same claim. "Crime rose 10%" and "crime did not rise 10%" sit side by
side here, as do the same words about a different year. That is why these are only *candidates*:
the reader (the AI pass, following AGENT.md) decides which are really the same claim, and
ai_apply.py then checks the verdict against each chosen fact-check's rating.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402

import common  # noqa: E402
import embed  # noqa: E402

FIELDS = ["claim_id", "text", "rating", "rating_label", "checker", "url", "speaker", "reviewed_on"]   # embed.ROW_COLS, renamed


class Index:
    """Every stored row and its vector, newest year first."""

    def __init__(self, ledger: Path = common.LEDGER):
        folder = Path(ledger) / "search"
        meta = common.read_json(folder / "index.json") or {}
        self.model, self.revision = meta.get("model", ""), meta.get("revision", "")
        self.dim = int(meta.get("dim") or embed.DIM)
        rows: list[list] = []
        blocks = []
        for entry in meta.get("years") or []:
            year = entry.get("year")
            data = common.read_json(folder / f"{year}.json") or {}
            got = data.get("rows") or []
            binfile = folder / f"{year}.bin"
            if not got or not binfile.exists():
                continue
            raw = np.frombuffer(binfile.read_bytes(), dtype=np.int8)
            if raw.size != len(got) * self.dim:
                raise ValueError(f"search index for {year} is damaged: {raw.size} bytes for {len(got)} rows. "
                                 f"Run python pipeline/embed.py to repair it.")
            rows.extend(got)
            blocks.append(raw.reshape(len(got), self.dim))
        gone = common.withdrawn()
        keep = [i for i, row in enumerate(rows) if row[0] not in gone]        # a fact-check taken off the site is never offered as evidence
        self.rows = [rows[i] for i in keep]
        if blocks:
            v = np.concatenate(blocks)[keep].astype(np.float32) / 127.0
            # rounding to bytes leaves each vector a hair off length one; put that right so the
            # score is a true cosine and a sentence scores exactly 1 against itself
            v /= np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12)
            self.vectors = v
        else:
            self.vectors = np.zeros((0, self.dim), dtype=np.float32)

    def __len__(self) -> int:
        return len(self.rows)


_cache: dict[str, Index] = {}


def load(ledger: Path = common.LEDGER, fresh: bool = False) -> Index:
    """The index for a ledger folder, read from disk the first time only."""
    key = str(Path(ledger).resolve())
    if fresh or key not in _cache:
        _cache[key] = Index(Path(ledger))
    return _cache[key]


def candidates(texts: list[str], k: int = 5, floor: float = 0.72, ledger: Path = common.LEDGER,
               index: Index | None = None, embedder=None) -> list[list[dict]]:
    """For each text, the stored claims most like it: at most `k`, best first, none below `floor`.

    Ties are broken by claim id, so the same input always gives the same list.
    """
    index = index or load(ledger)
    if not texts:
        return []
    if not len(index):
        return [[] for _ in texts]
    embedder = embedder or embed.get_embedder()
    if getattr(embedder, "model", index.model) != index.model or getattr(embedder, "revision", index.revision) != index.revision:
        # Vectors from two models cannot be compared: the scores would be noise that looks like data.
        raise ValueError(f"the search index was made with {index.model}@{index.revision} but statements would be embedded with "
                         f"{embedder.model}@{embedder.revision}. Run python pipeline/embed.py first.")
    queries = np.asarray(embedder.embed(list(texts)), dtype=np.float32)
    out: list[list[dict]] = []
    for at in range(0, len(queries), 256):                      # 256 statements x 50,000 claims is about 50 MB of scores
        scores = queries[at:at + 256] @ index.vectors.T
        for row in scores:
            keep = min(k * 4, row.size)                         # a few spare, so ties at the cut are ordered properly
            top = np.argpartition(-row, keep - 1)[:keep] if keep < row.size else np.arange(row.size)
            ranked = sorted(((round(float(row[i]), 3), index.rows[i][0], int(i)) for i in top), key=lambda t: (-t[0], t[1]))
            found = []
            for sim, _cid, i in ranked:
                if sim < floor or len(found) == k:
                    break
                r = index.rows[i]
                found.append({"claim_id": r[0], "sim": min(sim, 1.0), "text": r[1], "speaker": r[6], "rating": r[2],
                              "rating_label": r[3], "checker": r[4], "url": r[5], "reviewed_on": r[7]})
            out.append(found)
    return out

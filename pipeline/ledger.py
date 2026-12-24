"""The ledger: the permanent, append-only record kept in the repository.

    ledger/claims/<year>.jsonl        fact-checked claims, filed by the year of the review
    ledger/promises.jsonl             promises and their current rating
    ledger/promise_history.jsonl      one line each time a promise's rating changed
    ledger/claim_history.jsonl        one line each time a fact-check's rating changed
    ledger/interviews/<id>.json       checked interviews

Rules:
  * A record is never deleted. If a source stops listing it, it stays, with the date it was last seen.
    (`last_seen` is refreshed when a record changes and otherwise about once a month, so that a day on
    which nothing changed does not rewrite every line of the ledger.)
  * When a rating changes, the old one is written to the history file first.
  * A fetch that returns far fewer records than last time is treated as a broken source and ignored.
Git keeps every earlier state of these files, so the history of the record is itself on the record.
"""
from __future__ import annotations

import datetime as dt
import zlib
from collections import defaultdict
from pathlib import Path

from common import LEDGER, read_jsonl, today, write_jsonl

# A source must return at least this share of what it returned before, or the run keeps the old data.
MIN_KEEP_SHARE = 0.5
# Fields a later fetch may update. Everything else is fixed when the record is first written.
CLAIM_MUTABLE = ("rating", "rating_label", "title", "reviewed_on", "said_on", "speaker", "topics", "area", "context", "text")
PROMISE_MUTABLE = ("status", "status_label", "title", "quote", "updated_on", "made_on", "topic", "gov",
                   "party", "made_by", "source_made", "area", "level", "government", "tracker_url", "said_in", "deadline", "deadline_note")


# An unchanged record is re-stamped as "still listed" only this often, spread over a fortnight by its id.
STAMP_DAYS = 24


def _stamp(old: dict, new: dict, changed: bool) -> None:
    """Record that the source still lists this record: at once if anything changed, otherwise every 24 to 37 days."""
    try:
        age = (dt.date.fromisoformat(today()) - dt.date.fromisoformat(str(old.get("last_seen") or "")[:10])).days
    except ValueError:
        age = STAMP_DAYS * 100
    if changed or age >= STAMP_DAYS + zlib.crc32(str(old.get("id", "")).encode("utf-8")) % 14:
        old["last_seen"] = today()
        old["retrieved"] = new.get("retrieved", old.get("retrieved"))


class SourceShrank(Exception):
    """The source returned far fewer records than before. Nothing was changed."""


def _year(rec: dict) -> str:
    d = rec.get("reviewed_on") or rec.get("said_on") or rec.get("first_seen") or today()
    return d[:4]


# ---------------------------------------------------------------- claims

def load_claims(root: Path = LEDGER) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in sorted((root / "claims").glob("*.jsonl")):
        for r in read_jsonl(f):
            out[r["id"]] = r
    return out


def save_claims(claims: dict[str, dict], root: Path = LEDGER) -> None:
    by_year: dict[str, list[dict]] = defaultdict(list)
    for r in claims.values():
        by_year[_year(r)].append(r)
    (root / "claims").mkdir(parents=True, exist_ok=True)
    for f in (root / "claims").glob("*.jsonl"):
        if f.stem not in by_year:
            f.unlink()          # only happens when every record of that year was re-dated, never a deletion
    for year, rows in by_year.items():
        rows.sort(key=lambda r: (r.get("reviewed_on") or "", r["id"]))
        write_jsonl(root / "claims" / f"{year}.jsonl", rows)


def upsert_claims(new: list[dict], via: str, root: Path = LEDGER, complete: bool = False) -> dict:
    """Merge freshly fetched fact-checks into the ledger.

    `complete=True` says the fetch was meant to return everything this source has, which switches
    on the shrink guard. Incremental fetches (latest pages only) pass False.
    """
    claims = load_claims(root)
    before = sum(1 for r in claims.values() if r.get("via") == via)
    if complete and before >= 20 and len(new) < before * MIN_KEEP_SHARE:
        raise SourceShrank(f"{via} returned {len(new)} records, had {before}: keeping what we had")
    added = changed = 0
    history = []
    for r in new:
        old = claims.get(r["id"])
        if old is None:
            claims[r["id"]] = r
            added += 1
            continue
        if old.get("rating_label") != r.get("rating_label") and r.get("rating_label"):
            history.append({"id": r["id"], "date": today(), "from": old.get("rating"), "from_label": old.get("rating_label"),
                            "to": r.get("rating"), "to_label": r.get("rating_label"), "url": r.get("url")})
            changed += 1
        was = dict(old)
        for k in CLAIM_MUTABLE:
            if k in ("rating", "rating_label"):
                continue                      # the pair moves together, below
            if r.get(k) not in (None, "", []):
                old[k] = r[k]
        if r.get("rating_label"):             # a fetch that brought no label never wipes the one on record
            old["rating_label"], old["rating"] = r["rating_label"], r["rating"]
        _stamp(old, r, old != was)
    if history:
        write_jsonl(root / "claim_history.jsonl", read_jsonl(root / "claim_history.jsonl") + history)
    save_claims(claims, root)
    return {"fetched": len(new), "new": added, "rating_changes": changed, "held": len(claims)}


# ---------------------------------------------------------------- promises

def load_promises(root: Path = LEDGER) -> dict[str, dict]:
    return {r["id"]: r for r in read_jsonl(root / "promises.jsonl")}


def load_promise_history(root: Path = LEDGER) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for h in read_jsonl(root / "promise_history.jsonl"):
        out[h["id"]].append(h)
    return out


def upsert_promises(new: list[dict], via: str, updates: dict[str, list[dict]] | None = None,
                    root: Path = LEDGER, complete: bool = True) -> dict:
    """Merge freshly fetched promises into the ledger and record every change of rating.

    `updates` maps a promise id to the tracker's own dated updates
    ({date, status_label, status, title, url}); they are stored once each as history.
    """
    promises = load_promises(root)
    before = sum(1 for r in promises.values() if r.get("via") == via)
    if complete and before >= 10 and len(new) < before * MIN_KEEP_SHARE:
        raise SourceShrank(f"{via} returned {len(new)} promises, had {before}: keeping what we had")
    hist = read_jsonl(root / "promise_history.jsonl")
    seen = {(h["id"], h.get("date", ""), h.get("status_label", ""), h.get("url", "")) for h in hist}
    added = changed = 0

    def log(pid, date, status, label, title="", url="", kind="rating"):
        key = (pid, date, label, url)
        if key in seen:
            return False
        seen.add(key)
        hist.append({"id": pid, "date": date, "status": status, "status_label": label, "title": title, "url": url, "kind": kind})
        return True

    for r in new:
        old = promises.get(r["id"])
        if old is None:
            promises[r["id"]] = r
            added += 1
            log(r["id"], r.get("updated_on") or r["first_seen"], r["status"], r["status_label"], "First recorded here", r["url"], "first-seen")
        else:
            if old.get("status_label") != r.get("status_label") and r.get("status_label"):
                log(r["id"], r.get("updated_on") or today(), r["status"], r["status_label"],
                    f"Rating changed from “{old.get('status_label', '')}”", r["url"], "change")
                changed += 1
            was = dict(old)
            for k in PROMISE_MUTABLE:
                if k in ("status", "status_label", "deadline", "deadline_note"):
                    continue                  # each pair moves together, below
                if r.get(k) not in (None, "", []):
                    old[k] = r[k]
            if r.get("status_label"):
                old["status_label"], old["status"] = r["status_label"], r["status"]
            if r.get("deadline") or r.get("deadline_note"):     # "end of the term" must not outlive the date that replaces it
                old["deadline"], old["deadline_note"] = r.get("deadline") or "", r.get("deadline_note") or ""
            _stamp(old, r, old != was)
        for u in (updates or {}).get(r["id"], []):
            if u.get("date"):
                log(r["id"], u["date"], u.get("status", "not-rated"), u.get("status_label", ""), u.get("title", ""), u.get("url", ""), "tracker-update")
    rows = sorted(promises.values(), key=lambda r: (r.get("country", ""), r.get("tracker", ""), r.get("title", ""), r["id"]))
    write_jsonl(root / "promises.jsonl", rows)
    hist.sort(key=lambda h: (h["id"], h.get("date", ""), h.get("kind", "")))
    write_jsonl(root / "promise_history.jsonl", hist)
    return {"fetched": len(new), "new": added, "rating_changes": changed, "held": len(promises)}


# ---------------------------------------------------------------- keeping the common scale in step with labels.yml

def remap_labels(root: Path = LEDGER) -> dict:
    """Work out every record's place on the common scale again from the source's own wording.

    `config/labels.yml` decides how a fact-checker's or tracker's label maps to the common scale. When that
    file is edited, records already in the ledger must follow, or they would carry a rating their own label
    no longer supports. The source's wording is never touched: only the derived `rating` and `status`.
    """
    from schema import norm_rating, norm_status

    claims = load_claims(root)
    moved_claims = 0
    for r in claims.values():
        want = norm_rating(r.get("rating_label", ""))
        if r.get("rating") != want:
            r["rating"] = want
            moved_claims += 1
    if moved_claims:
        save_claims(claims, root)

    promises = load_promises(root)
    moved_promises = 0
    for r in promises.values():
        want = norm_status(r.get("status_label", ""))
        if r.get("status") != want:
            r["status"] = want
            moved_promises += 1
    if moved_promises:
        rows = sorted(promises.values(), key=lambda r: (r.get("country", ""), r.get("tracker", ""), r.get("title", ""), r["id"]))
        write_jsonl(root / "promises.jsonl", rows)
    return {"claims_remapped": moved_claims, "promises_remapped": moved_promises}


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Ledger housekeeping.")
    ap.add_argument("command", choices=["remap"], help="remap: re-derive ratings and statuses from labels.yml")
    ap.add_argument("--ledger", default=str(LEDGER))
    a = ap.parse_args()
    print(remap_labels(Path(a.ledger)))

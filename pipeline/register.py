"""The ledger's own promise register.

Reads `config/promises.yml` (commitments taken from the documents they were made in, each with the exact
words and a link) and writes them to the ledger as promises with no tracker rating. Their status is
"not yet assessed" until the AI pass assesses them against evidence (see AI.md); that assessment is kept
beside the promise and labelled as AI's.

Also writes `ledger/pairs.json`: the promises that named a measurable target, each tied to the official
series that measures it, for the "promise against the numbers" charts. A pair is written only when its
series has actually been downloaded, so the page never shows a chart with nothing behind it.

    python pipeline/register.py [--ledger ledger]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

import ledger as L
import schema
from common import CONFIG, LEDGER, Report, read_json, write_json

TRACKER = "Promise ledger register"


def load_config() -> list[dict]:
    return yaml.safe_load((CONFIG / "promises.yml").read_text(encoding="utf-8")) or []


def to_record(e: dict) -> dict:
    """One config entry as a ledger promise. The id comes from the source link and the entry's key.

    Its deadline is the entry's own `deadline` and `deadline_note`, or those of its `pair`: a promise falls due
    whether or not there is a series to measure it.
    """
    own = e if e.get("deadline") or e.get("deadline_note") else e.get("pair") or {}
    r = schema.promise(
        title=e["title"], made_by=e["made_by"], status_label="", tracker=TRACKER, url=e["source_url"],
        quote=e.get("quote", ""), made_on=e.get("made_on", ""), country=e["country"], party=e.get("party", ""),
        gov=e.get("gov", ""), topic=e.get("topic", ""), via="register", source_made=e["source_url"],
        level=e.get("level", "national"), area=e.get("area", ""), uid=e["key"],
        tracker_url=e.get("tracker_url", ""), said_in=e.get("said_in", ""),
        deadline=own.get("deadline") or "", deadline_note=own.get("deadline_note") or "",
    )
    r["key"] = e["key"]
    if e.get("office") and not e.get("gov"):          # "Governor of Texas, Greg Abbott", as ai_apply.py writes it for documents.yml
        r["government"] = e["office"] if e["office"] == e["made_by"] else f"{e['office']}, {e['made_by']}"
    return r


def check_config(entries: list[dict], governments: set[str]) -> list[str]:
    """Problems that would put a wrong or unsourced promise on the site. Any of these stops the register."""
    errs, seen = [], set()
    for i, e in enumerate(entries):
        name = e.get("key") or f"entry {i + 1}"
        for f in ("key", "country", "made_by", "title", "quote", "source_url", "made_on"):
            if not e.get(f):
                errs.append(f"{name}: no {f}")
        if e.get("key") in seen:
            errs.append(f"{name}: key used twice")
        seen.add(e.get("key"))
        if e.get("gov") and e["gov"] not in governments:
            errs.append(f"{name}: gov {e['gov']!r} is not in governments.yml")
        if e.get("country") not in schema.COUNTRIES:
            errs.append(f"{name}: country {e.get('country')!r}")
        if not schema.http_url(e.get("source_url")):
            errs.append(f"{name}: source_url is not an http(s) link")
        for part in (e, e.get("pair") or {}):
            if part.get("deadline") and not schema.iso_date(part["deadline"]):
                errs.append(f"{name}: deadline {part['deadline']!r} is not a date in the form YYYY-MM-DD")
        pair = e.get("pair")
        if pair:
            if pair.get("target_direction") not in ("at_or_below", "at_or_above", "equals"):
                errs.append(f"{name}: pair target_direction {pair.get('target_direction')!r}")
            if not isinstance(pair.get("target_value"), (int, float)) and pair.get("target_from") != "baseline":
                errs.append(f"{name}: pair needs a numeric target_value, or target_from: baseline")
    return errs


def build_pairs(entries: list[dict], ids: dict[str, str], root: Path) -> tuple[list[dict], list[str]]:
    """Pairs whose series is on disk. Returns the pairs and the keys left out, with why."""
    pairs, skipped = [], []
    for e in entries:
        pair = e.get("pair")
        if not pair:
            continue
        key = pair.get("series_key")
        if not key:
            skipped.append(f"{e['key']}: no series chosen yet")
            continue
        series = read_json(root / "series" / f"{key}.json")
        if not series or not series.get("points"):
            skipped.append(f"{e['key']}: series {key} has not been downloaded")
            continue
        pairs.append({
            "id": ids[e["key"]], "key": e["key"], "country": e["country"], "gov": e.get("gov", ""), "party": e.get("party", ""),
            "title": e["title"], "quote": e.get("quote", ""), "speaker": e["made_by"], "said_in": e.get("said_in", ""),
            "date_made": e.get("made_on", ""), "source_url": e["source_url"],
            "target_value": pair.get("target_value"), "target_from": pair.get("target_from", ""),
            "target_unit": pair.get("target_unit", ""), "target_label": pair.get("target_label", ""),
            "target_direction": pair["target_direction"], "transform": pair.get("transform", ""),
            "baseline_date": pair.get("baseline_date", ""), "deadline": pair.get("deadline", ""),
            "deadline_note": pair.get("deadline_note", ""), "series_key": key,
            "note": pair.get("note", ""), "caveats": pair.get("caveats", ""), "tracker_url": e.get("tracker_url", ""),
        })
    return pairs, skipped


def run(root: Path = LEDGER) -> dict:
    entries = load_config()
    governments = {g["key"] for g in yaml.safe_load((CONFIG / "governments.yml").read_text(encoding="utf-8")) or []}
    errs = check_config(entries, governments)
    if errs:
        raise ValueError("promises.yml has problems: " + "; ".join(errs[:8]))
    records = [to_record(e) for e in entries]
    bad = [f"{r['key']}: {', '.join(schema.check_promise(r))}" for r in records if schema.check_promise(r)]
    if bad:
        raise ValueError("register records failed their checks: " + "; ".join(bad[:8]))
    info = L.upsert_promises(records, via="register", root=root, complete=True)
    pairs, skipped = build_pairs(entries, {r["key"]: r["id"] for r in records}, root)
    write_json(root / "pairs.json", {"pairs": pairs}, pretty=True)
    return {**info, "pairs": len(pairs), "pairs_waiting": skipped[:30]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", default=str(LEDGER))
    a = ap.parse_args()
    Report().run("promise register", run, Path(a.ledger))

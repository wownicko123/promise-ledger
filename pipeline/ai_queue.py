#!/usr/bin/env python3
"""Queue work for the AI pass: gather the records each summary and assessment must be written from.

    python pipeline/ai_queue.py [--ledger ledger] [--data docs/data]

Run after build.py. Writes the work files described in pipeline/AI.md:

    ledger/ai/work/summaries.json   people, places and governments whose records changed
    ledger/ai/work/promises.json    register promises to assess
    ledger/ai/work/index.json       what is queued this run, and the limits
    ledger/ai/work/waiting.json     (bookkeeping) the day each queued item first started waiting

What goes in:
  * a person with at least 5 linked records, a US state or UK nation with at least 10 linked
    claims, a government with at least 5 promises: enough to say something, not so few that a
    summary would only restate one record;
  * a promise in the ledger's own register that has no assessment, whose facts moved, or whose deadline has
    passed since; and one found in progress, stalled or not ratable more than `reassess_after_days` ago
    (`reassess_figures_after_days` if an official series measures it and has a newer figure).
Each item carries a `digest` of the records it was built from. It is queued only when that differs
from the digest stored with the last accepted summary or assessment, so unchanged records cost nothing,
and ai_apply.py drops any answer whose digest is no longer current.

All counting is done here (`basis`, `counts`), so the model never counts anything itself:
ai_apply.py only lets a summary use numbers that this file put in front of it.

No more than the limits in config/ai.yml are handed over per run. Whatever has waited longest
goes first, so a busy week cannot starve an item for ever.

Needs only requirements.txt (no numpy).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

import common  # noqa: E402
import figures  # noqa: E402
import schema  # noqa: E402
from common import clean, iso_date, read_json, read_jsonl, write_json  # noqa: E402

REGISTER = "Promise ledger register"     # the same name as register.TRACKER
MIN_PERSON, MIN_PLACE, MIN_GOVERNMENT = 5, 10, 5
MAX_CLAIMS, MAX_PROMISES = 40, 80        # the newest records passed in full; the counts cover all of them
DEFAULT_LIMITS = {"interviews": 3, "summaries": 60, "promises": 20, "new_promises": 15, "candidates": 300}
UK_NATIONS = ["England", "Scotland", "Wales", "Northern Ireland"]
SECTION = {"person": "people", "place": "places", "government": "governments"}
REASSESS_DAYS = 60                       # config/ai.yml: reassess_after_days
REASSESS_FIGURES = 30                    # config/ai.yml: reassess_figures_after_days
UNSETTLED = ("in-progress", "stalled", "not-rated")     # statuses that time alone can change
TERM = "end of the term"                 # what the register writes when a promise gives no date of its own
PARLIAMENT = "end of the Parliament"     # the same for a UK promise
NEAR_DAYS = 10                           # a daily or weekly series: how long before a deadline its last figure may be


def _settings(config: Path) -> dict:
    try:
        data = yaml.safe_load((Path(config) / "ai.yml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        data = None
    return data if isinstance(data, dict) else {}


def raised_limits() -> tuple[dict, list[str]]:
    """The environment variable PL_AI_LIMITS, for one run: "new_promises=500,promises=400" -> ({...}, what was not understood)."""
    out, odd = {}, []
    for part in re.split(r"[,;\s]+", os.environ.get("PL_AI_LIMITS", "").strip()):
        m = re.fullmatch(r"(\w+)=(\d{1,6})", part)
        if m and m[1] in DEFAULT_LIMITS:
            out[m[1]] = int(m[2])
        elif part:
            odd.append(part)
    return out, odd


def limits(config: Path = common.CONFIG) -> dict:
    """How much one run may be handed: config/ai.yml, or PL_AI_LIMITS where that is higher. It can only raise a limit."""
    given, raised = _settings(config).get("limits") or {}, raised_limits()[0]
    return {k: max(int(given.get(k, v)), raised.get(k, 0)) for k, v in DEFAULT_LIMITS.items()}


def sha(obj) -> str:
    return hashlib.sha1(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _ordered(counter: Counter, scale: list[str] | None = None) -> dict:
    """Counts as a plain dict in a fixed order, so the work file is the same from run to run."""
    keys = [k for k in (scale or []) if counter.get(k)] + sorted(k for k in counter if k not in (scale or []) and counter[k])
    return {str(k): counter[k] for k in keys}


# ---------------------------------------------------------------- summaries

def claim_date(c: dict) -> str:
    return c.get("reviewed_on") or c.get("said_on") or ""


def make_item(kind: str, ident: str, name: str, claims: list[dict], promises: list[dict], totals: dict | None = None) -> dict:
    """One summary's worth of work. `totals` is given when a place has more claims than the files list in full."""
    newest = sorted(sorted(claims, key=lambda c: c.get("id", "")), key=claim_date, reverse=True)
    recent = sorted(sorted(promises, key=lambda p: p.get("id", "")),
                    key=lambda p: p.get("updated_on") or p.get("made_on") or "", reverse=True)
    n_claims = totals["n"] if totals else len(claims)
    if totals:
        # only the split by rating is known for all of them; the other splits would be of a part and are left out
        claim_counts = {"by_rating": _ordered(Counter(totals.get("ratings") or {}), schema.RATINGS)}
    else:
        claim_counts = {
            "by_rating": _ordered(Counter(c.get("rating") for c in claims if c.get("rating")), schema.RATINGS),
            "by_label": _ordered(Counter(c.get("rating_label") for c in claims if c.get("rating_label"))),
            "by_checker": _ordered(Counter(c.get("checker") for c in claims if c.get("checker"))),
            "by_year": _ordered(Counter(claim_date(c)[:4] for c in claims if claim_date(c)))}
    promise_counts = {
        "by_status": _ordered(Counter(p.get("status") for p in promises if p.get("status")), schema.STATUSES),
        "by_label": _ordered(Counter(p.get("status_label") for p in promises if p.get("status_label"))),
        "by_tracker": _ordered(Counter(p.get("tracker") for p in promises if p.get("tracker"))),
        "by_year": _ordered(Counter(p["made_on"][:4] for p in promises if p.get("made_on")))}
    digest = sha({"claims": sorted([c.get("id", ""), c.get("rating", "")] for c in claims),
                  "promises": sorted([p.get("id", ""), p.get("status", "")] for p in promises),
                  "totals": totals or None})
    return {
        "kind": kind, "id": ident, "name": name, "digest": digest,
        "basis": {"claims": n_claims, "promises": len(promises)},
        "counts": {"claims": claim_counts, "promises": promise_counts},
        "claims": [{"date": claim_date(c), "text": c.get("text", ""), "rating": c.get("rating", ""), "rating_label": c.get("rating_label", ""),
                    "checker": c.get("checker", ""), "speaker": c.get("speaker", ""), "url": c.get("url", "")} for c in newest[:MAX_CLAIMS]],
        "promises": [{"title": p.get("title", ""), "status": p.get("status", ""), "status_label": p.get("status_label", ""),
                      "rated_by": p.get("rated_by", ""), "tracker": p.get("tracker", ""), "url": p.get("url", ""),
                      "made_on": p.get("made_on", "")} for p in recent[:MAX_PROMISES]],
    }


def summary_items(data, minimum: bool = True) -> tuple[list[dict], list[str]]:
    """Every person, place and government with enough records to summarise, and notes on any left out.

    `data` is the built site data: the docs/data folder, or (for build.py, which checks stored
    summaries against the records it is about to publish) a function from a file's path under
    that folder to its content. `minimum=False` drops the "enough records" thresholds, to get the
    current digest of anything a stored summary might be about.
    """
    min_person, min_place, min_gov = (MIN_PERSON, MIN_PLACE, MIN_GOVERNMENT) if minimum else (1, 1, 1)
    if callable(data):
        get, records = (lambda rel: data(rel) or {}), None
    else:
        data = Path(data)
        get = lambda rel: read_json(data / rel) or {}  # noqa: E731
        records = sorted(f"people/records/{f.name}" for f in (data / "people" / "records").glob("*.json")) if (data / "people" / "records").is_dir() else []
    notes: list[str] = []
    promises = {p["id"]: p for p in get("promises.json").get("promises") or [] if isinstance(p, dict) and p.get("id")}
    index = get("people/index.json")
    cols = {c: i for i, c in enumerate(index.get("cols") or [])}
    people = {r[cols["id"]]: r for r in index.get("rows") or []} if "id" in cols else {}
    items: list[dict] = []

    # ---- people
    if records is None:                                # no folder to list: ask for each person's file by name
        records = [f"people/records/{pid.replace(':', '-')}.json" for pid in sorted(people)]
    for rel in records:
        rec = get(rel)
        pid = rec.get("id")
        claims = [c for c in rec.get("claims") or [] if isinstance(c, dict)]
        mine = [promises[p] for p in rec.get("promises") or [] if p in promises]
        if pid not in people or len(claims) + len(mine) < min_person:
            continue
        items.append(make_item("person", pid, people[pid][cols["name"]], claims, mine))

    # ---- US states
    for s in get("places/us.json").get("states") or []:
        code, n = s.get("code"), (s.get("claims") or {}).get("n") or 0
        if not code or n < min_place:
            continue
        page = get(f"places/us/{code}.json")
        claims = [c for c in page.get("claims") or [] if isinstance(c, dict)]
        mine = [promises[p] for p in page.get("promises") or [] if p in promises]
        totals = None if len(claims) == n else {"n": n, "ratings": (s.get("claims") or {}).get("ratings") or {}}
        items.append(make_item("place", f"US-{code}", s.get("name") or code, claims, mine, totals))

    # ---- UK nations. places/uk.json holds only counts, so the records are gathered from the claim
    # files by the same rule the build uses (the claim's own nation, else the seat of whoever said
    # it). If that does not reproduce the published count exactly, the nation is left out this run
    # rather than summarised from records that do not match the number shown on its page.
    nations = [n for n in get("places/uk.json").get("nations") or []
               if ((n.get("claims") or {}).get("n") or 0) >= min_place]
    if nations:
        area_of = {pid: r[cols["area"]] for pid, r in people.items()} if "area" in cols else {}
        level_of = {pid: r[cols["level"]] for pid, r in people.items()} if "level" in cols else {}
        roster = {}
        for shard in sorted({r[cols["shard"]] for r in people.values() if r[cols["country"]] == "UK"}) if "shard" in cols else []:
            for person in get(f"people/{shard}.json").get("people") or []:
                roster[person.get("id")] = person

        def seat(pid: str, on: str) -> str:
            """The nation someone sat for on a date: the seat held then, else their latest (the build's own rule)."""
            person = roster.get(pid)
            if not person or person.get("country") != "UK":
                return ""
            held = [r for r in person.get("roles") or [] if on and (r.get("start") or "0000") <= on <= (r.get("end") or "9999")]
            if held:
                seats = [r.get("area") for r in held if r.get("area")]
                return seats[-1] if seats and seats[-1] in UK_NATIONS else ""
            return person.get("area") if person.get("area") in UK_NATIONS else ""

        uk_claims: dict[str, list[dict]] = {}
        for year in get("claims/index.json").get("years") or []:
            for c in get(f"claims/{year}.json").get("claims") or []:
                if c.get("area") in UK_NATIONS and c.get("country") == "UK":
                    area = c["area"]
                elif not c.get("area") or c.get("country") != "UK":
                    area = seat(c.get("person_id"), claim_date(c)) if c.get("person_id") else ""
                else:
                    area = ""
                if area:
                    uk_claims.setdefault(area, []).append(c)
        for n in nations:
            name = n.get("name")
            claims = uk_claims.get(name, [])
            mine = [p for p in promises.values() if p.get("country") == "UK" and (
                p.get("area") == name or (not p.get("area") and p.get("level") in ("state", "devolved", "local")
                                          and area_of.get(p.get("person_id")) == name and level_of.get(p.get("person_id")) != "national"))]
            if len(claims) != n["claims"]["n"] or len(mine) != ((n.get("promises") or {}).get("n") or 0):
                notes.append(f"UK-{name}: found {len(claims)} claims and {len(mine)} promises in the published files, but its page "
                             f"counts {n['claims']['n']} and {(n.get('promises') or {}).get('n') or 0}: not summarised this run")
                continue
            items.append(make_item("place", f"UK-{name}", name, claims, mine))

    # ---- governments
    labels = {g.get("key"): g.get("label") for g in get("meta.json").get("governments") or [] if isinstance(g, dict)}
    by_gov: dict[str, list[dict]] = {}
    for p in promises.values():
        if p.get("gov"):
            by_gov.setdefault(p["gov"], []).append(p)
    for key in sorted(by_gov):
        if len(by_gov[key]) >= min_gov:
            items.append(make_item("government", key, labels.get(key) or by_gov[key][0].get("government") or key, [], by_gov[key]))
    return items, notes


# ---------------------------------------------------------------- promises

class Terms:
    """When a promise with no date of its own falls due. The same rule for every party and both countries:

    a US promise at the end of the presidential term (governments.yml); a UK promise at the end of the Parliament
    it was made for (parliaments.yml), whoever led that party's government by then. If the Prime Minister who made it won
    the next election and stayed, it runs on to the end of that Parliament: a snap election a few months later is no
    test of a promise that had years to run. While that day has not come, nothing is due.
    """

    def __init__(self, config: Path = common.CONFIG):
        folder = Path(config)
        path = folder / "governments.yml" if folder.is_dir() else folder
        self.governments = {str(g["key"]): g for g in _listed(path, "governments") if g.get("key")}
        self.parliaments = sorted((iso_date(p.get("elected")), iso_date(p.get("dissolved")))
                                  for p in _listed(path.parent / "parliaments.yml", "parliaments") if iso_date(p.get("elected")))

    def end(self, rec: dict) -> tuple[str, str]:
        """(the day, what it rests on) for a promise of a national government; ("", "") while its term is still running or unknown."""
        gov = self.governments.get(str(rec.get("gov") or ""))
        if not gov:
            return "", ""
        if gov.get("country") == "UK" and self.parliaments:
            made, left = iso_date(rec.get("made_on")) or iso_date(gov.get("start")), iso_date(gov.get("end"))
            for i, (_elected, dissolved) in enumerate(self.parliaments):
                if dissolved and made >= dissolved:        # made during a campaign: the Parliament that election chose
                    continue
                after = self.parliaments[i + 1][0] if i + 1 < len(self.parliaments) else ""
                if dissolved and after and (not left or left > _days_after(after, 7)):
                    continue                               # the same Prime Minister went on into the next Parliament
                return (dissolved, PARLIAMENT) if dissolved else ("", "")
            return "", ""
        return (iso_date(gov.get("end")), TERM) if iso_date(gov.get("end")) else ("", "")


def _days_after(day: str, n: int) -> str:
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


def _listed(path: Path, name: str) -> list[dict]:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    except (OSError, yaml.YAMLError):
        return []
    raw = raw.get(name) if isinstance(raw, dict) else raw
    return [r for r in raw or [] if isinstance(r, dict)]


def due(rec: dict, terms: Terms | None) -> tuple[str, str]:
    """When a promise (or a pair) falls due: (date, what that rests on).

    Its own deadline, with nothing more to say. With none, and nothing else said than "end of the term" or
    "end of the Parliament", the day that term ended, once it has: (that day, TERM or PARLIAMENT). ("", "") when neither is known.
    """
    day = iso_date(rec.get("deadline"))
    if day:
        return day, ""
    if terms and clean(rec.get("deadline_note")).casefold() in ("", TERM, PARLIAMENT.casefold()):
        return terms.end(rec)
    return "", ""


def figure_at(series: dict, day: str, basis: str = "") -> tuple[list | None, str]:
    """The stored figure a deadline is judged on, and a note when it is not that day's own.

    Monthly, quarterly and yearly series: the period the deadline falls in, or the latest one while that is not
    published. At the end of a term, the last period inside it: a Parliament dissolved on 30 May is judged on May,
    which had all but ended, and not on April to June, a third of which came after it. Daily and weekly series often have no figure for the very day (20 January 2025
    was a public holiday): the last one before it stands in if it is at most ten days older.
    """
    if figures._frequency(series) in ("daily", "weekly"):
        found = figures.containing(series, day) or figures.published_before(series, day)
        bounds = figures.period_bounds(found[0]) if found else None
        if not bounds or (dt.date.fromisoformat(day) - bounds[1]).days > NEAR_DAYS:
            return None, f"no figure for {day} or the {NEAR_DAYS} days before it"
        return found, "" if bounds[0] <= dt.date.fromisoformat(day) <= bounds[1] else f"no figure for {day}: the last one before it, for {found[0]}, is used"
    if basis in (TERM, PARLIAMENT):
        found = figures.containing(series, day)
        bounds = figures.period_bounds(found[0]) if found else None
        if bounds and (dt.date.fromisoformat(day) - bounds[0]).days >= 0.9 * ((bounds[1] - bounds[0]).days + 1):
            return found, f"{found[0]} had all but ended on {day}"
        found = figures.published_before(series, day)
        return found, f"the last whole period before {day} is {found[0]}" if found else f"no figure before {day}"
    return figures.containing(series, day) or figures.latest(series), ""


def pair_outcome(pair: dict, series: dict, today: str, terms: Terms | None = None) -> dict:
    """What the stored figures say about a promise that named a number. All of it is arithmetic done here.

    target       the number promised. "Lower than when we came in" (target_from: baseline) is the
                 series' own figure for the baseline date, as build.py reads it.
    figure       once the deadline has passed: the figure it is judged on (figure_at). None before the deadline.
    met          True or False once there is a figure and a target to hold it against, else None.
    figure_note  only when the figure is not the deadline's own: which day or period it is for.
    deadline,    only when the promise gave no date and its term has ended: that day,
    deadline_basis  and "end of the term" or "end of the Parliament".
    """
    start = iso_date(pair.get("baseline_date"))
    target = pair.get("target_value")
    if pair.get("target_from") == "baseline" and target is None and start:
        base = figures.containing(series, start) or figures.published_before(series, start)
        target = base[1] if base else None
    deadline, basis = due(pair, terms)
    passed = bool(deadline) and deadline <= today
    figure, note = figure_at(series, deadline, basis) if passed else (None, "")
    met = None
    usable = isinstance(target, (int, float)) and not isinstance(target, bool) and not pair.get("transform")
    if figure and usable and pair.get("target_direction") in ("at_or_below", "at_or_above"):
        met = figure[1] <= target if pair["target_direction"] == "at_or_below" else figure[1] >= target
    out = {"target": target, "deadline_passed": passed, "figure": figure, "met": met}
    if note:
        out["figure_note"] = note
    if basis:
        out.update({"deadline": deadline, "deadline_basis": basis})
    return out


def promise_items(ledger: Path, config: Path = common.CONFIG) -> list[dict]:
    """Every promise in the ledger's own register, shaped as AI.md's work item, with its digest.

    ai_apply.py calls this too, so an assessment is checked against the promise and the figures
    as they are on the day it is applied, not as they were when the work file was written.
    """
    ledger = Path(ledger)
    series = figures.load_series(ledger)
    pairs = {p.get("id"): p for p in (read_json(ledger / "pairs.json") or {}).get("pairs") or [] if isinstance(p, dict)}
    today, terms, gone = common.today(), Terms(config), common.withdrawn(config)
    items = []
    for p in read_jsonl(ledger / "promises.jsonl"):
        if p.get("tracker") != REGISTER or p["id"] in gone:
            continue                                   # a tracker's promise keeps the tracker's rating; the AI never assesses it
        item = {"id": p["id"], "title": p.get("title", ""), "quote": p.get("quote", ""), "made_by": p.get("made_by", ""),
                "made_on": p.get("made_on", ""), "said_in": p.get("said_in", ""), "gov": p.get("gov", ""),
                "source_made": p.get("source_made") or p.get("url", "")}
        if p.get("level") not in (None, "", "national"):       # a governor's, a devolved government's or a mayor's
            item.update({"level": p["level"], "area": p.get("area", ""), "government": p.get("government", "")})
        facts = None
        pair = pairs.get(p["id"])
        s = series.get(pair.get("series_key")) if pair else None
        if pair and s and figures.latest(s):
            # "at made": the figure for the period the promise (or its stated baseline) falls in, else the last before it.
            start = iso_date(pair.get("baseline_date")) or iso_date(p.get("made_on"))
            at_made = (figures.containing(s, start) or figures.published_before(s, start)) if start else None
            pair = {"gov": p.get("gov", ""), "made_on": p.get("made_on", ""), **pair}
            outcome = pair_outcome(pair, s, today, terms)
            item["pair"] = {"target_value": outcome["target"], "target_unit": pair.get("target_unit", ""),
                            "target_direction": pair.get("target_direction", ""), "deadline": outcome.get("deadline") or pair.get("deadline", ""),
                            "series": {"key": s["key"], "name": s.get("name", ""), "units": s.get("units", ""), "page_url": s.get("page_url", ""),
                                       "at_made": at_made, "at_deadline": outcome["figure"], "latest": figures.latest(s)},
                            "outcome": {k: outcome[k] for k in ("deadline_passed", "figure", "met", "figure_note", "deadline_basis") if k in outcome}}
            # Once the deadline has passed its figure settles the matter: later figures do not reopen the assessment. Before it a new
            # figure does not either, for a finding that gives its figure and its date is still true: it is only looked at again (due_again).
            facts = [at_made, outcome["figure"], None, outcome["target"], pair.get("target_direction", ""), pair.get("deadline", "")]
        day, basis = due(p, terms) if not iso_date((pair or {}).get("deadline")) else (iso_date(pair["deadline"]), "")
        passed = bool(day) and day <= today
        item.update({"deadline": day, "deadline_note": basis or p.get("deadline_note") or "", "deadline_passed": passed})
        item["tracker_url"] = p.get("tracker_url", "")
        # The passing of a deadline changes the question ("is it on course?" becomes "did it happen?"), so it changes the digest.
        item["digest"] = sha([item["quote"], facts, item["tracker_url"], *(["deadline passed", day] if passed else [])])
        items.append(item)
    return items


def is_old(assessment: dict, today: str, days: int) -> bool:
    """An assessment that time alone may have overtaken: still open, and made more than `days` days ago. It stays published meanwhile."""
    run = iso_date(assessment.get("run"))
    return bool(run) and assessment.get("status") in UNSETTLED and (dt.date.fromisoformat(today) - dt.date.fromisoformat(run)).days > days


def due_again(item: dict, assessment: dict, today: str, days: int, figure_days: int) -> bool:
    """Time for a second look: after `days`, or after `figure_days` for a promise measured by an official series that has a newer figure since."""
    if is_old(assessment, today, days):
        return True
    latest = ((item.get("pair") or {}).get("series") or {}).get("latest")
    bounds = figures.period_bounds(latest[0]) if latest and not item.get("deadline_passed") else None
    return bool(bounds) and bounds[1].isoformat() > iso_date(assessment.get("run")) and is_old(assessment, today, figure_days)


# ---------------------------------------------------------------- interviews

def pending_interviews(ledger: Path) -> list[dict]:
    """Prepared interviews that need checking: [{id, date, failed, order}].

    One with no published check of the same transcript, or one whose published finding no longer
    agrees with a matched fact-check because the fact-checker changed its rating since. For the
    second kind the work file's candidates are brought up to date first, so the reader sees today's rating.
    """
    import ai_apply                                    # here, not at the top: ai_apply imports this module
    import ledger as ledger_store

    ledger = Path(ledger)
    failed = Counter(r.get("id") for r in read_jsonl(ledger / "ai" / "rejected.jsonl") if r.get("kind") == "interview")
    out, claims = [], None
    folder = ledger / "ai" / "work" / "interviews"
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        work = read_json(f) or {}
        done = read_json(ledger / "interviews" / f"{f.stem}.json") or {}
        if work.get("id") != f.stem or not work.get("digest"):
            continue
        due = done.get("digest") != work["digest"]
        if not due and any(st.get("matches") for st in done.get("statements") or [] if isinstance(st, dict)):
            claims = ledger_store.load_claims(ledger) if claims is None else claims
            for st in done.get("statements") or []:
                now = {**st, "matches": [{**m, "rating": (claims.get(m.get("claim_id")) or m).get("rating")} for m in st.get("matches") or []]}
                if ai_apply.statement_direction(now, done.get("source_url") or ""):
                    due = True
            if due:
                fresh = False
                for st in work.get("statements") or []:
                    for c in st.get("candidates") or []:
                        cur = claims.get(c.get("claim_id")) or {}
                        new = {k: cur[k] for k in ("rating", "rating_label", "url", "text") if k in cur and cur[k] != c.get(k)}
                        if new:
                            c.update(new)
                            fresh = True
                if fresh:
                    write_json(f, work)
        if due:
            out.append({"id": f.stem, "date": work.get("date", ""), "failed": failed.get(f.stem, 0), "order": work.get("order") or 0})
    return out


# ---------------------------------------------------------------- the queue

def _waiting(old: dict, keys: list[str], today: str) -> dict:
    """The day each item started waiting: kept from earlier runs, set to today for newcomers, dropped once served."""
    return {k: old.get(k, today) for k in sorted(keys)}


def refresh_index(ledger: Path, config: Path = common.CONFIG, counts: dict | None = None) -> dict:
    """Write ledger/ai/work/index.json from what is on disk. interviews.py calls this after preparing a transcript."""
    ledger = Path(ledger)
    work = ledger / "ai" / "work"
    lim = limits(config)
    today = common.today()
    state = read_json(work / "waiting.json") or {}
    pending = pending_interviews(ledger)
    since = _waiting(state.get("interviews") or {}, [p["id"] for p in pending], today)
    # an interview whose every finding was rejected twice goes to the back, so it cannot hold the three places for ever
    # those that started waiting on the same day go in the order of config/interviews.yml, which alternates countries and parties
    pending.sort(key=lambda p: (p["failed"] >= 2, since[p["id"]], p["order"], p["id"]))
    state["interviews"] = since
    if counts is None:
        old = read_json(work / "index.json") or {}
        counts = {"summaries": len((read_json(work / "summaries.json") or {}).get("items") or []),
                  "promises": len((read_json(work / "promises.json") or {}).get("items") or []),
                  "waiting": {k: v for k, v in (old.get("waiting") or {}).items() if k != "interviews"}}
    listed = (read_json(work / "documents.json") or {}).get("documents") or []       # documents.py wrote these: what `new` may choose from
    index = {"generated": common.now_iso(), "limits": lim, "interviews": [p["id"] for p in pending[:lim["interviews"]]],
             "summaries": counts["summaries"], "promises": counts["promises"],
             "candidates": sum(len(d.get("candidates") or []) for d in listed if isinstance(d, dict)),
             "waiting": {"interviews": len(pending), **{k: counts["waiting"].get(k, 0) for k in ("summaries", "promises")}}}
    old = read_json(work / "index.json") or {}
    if {**old, "generated": ""} != {**index, "generated": ""}:      # a run that changes nothing leaves the file alone
        write_json(work / "index.json", index, pretty=True)
    if (read_json(work / "waiting.json") or {}) != state:
        write_json(work / "waiting.json", state, pretty=True)
    return index


def run(ledger: Path = common.LEDGER, data: Path = common.DOCS_DATA, config: Path = common.CONFIG) -> dict:
    ledger, data = Path(ledger), Path(data)
    work = ledger / "ai" / "work"
    lim = limits(config)
    today = common.today()
    state = read_json(work / "waiting.json") or {}

    # ---- summaries: only those whose records differ from the stored summary's
    stored = read_json(ledger / "ai" / "summaries.json") or {}
    every, notes = summary_items(data)
    due = [it for it in every if ((stored.get(SECTION[it["kind"]]) or {}).get(it["id"]) or {}).get("digest") != it["digest"]]
    since = _waiting(state.get("summaries") or {}, [f"{it['kind']}|{it['id']}" for it in due], today)
    due.sort(key=lambda it: (since[f"{it['kind']}|{it['id']}"],
                             it["id"] in (stored.get(SECTION[it["kind"]]) or {}),          # never summarised before one that is only out of date
                             -(it["basis"]["claims"] + it["basis"]["promises"]), it["kind"], it["id"]))
    state["summaries"] = since
    listed = due[:lim["summaries"]]
    _write_if_changed(work / "summaries.json", {"items": listed})

    # ---- promises: register promises with no assessment of their current facts, and open ones assessed long ago
    assessed = read_json(ledger / "ai" / "promise_assessments.json") or {}
    days, figure_days = int(_settings(config).get("reassess_after_days", REASSESS_DAYS)), int(_settings(config).get("reassess_figures_after_days", REASSESS_FIGURES))
    waiting = []
    for it in promise_items(ledger, config):
        old = assessed.get(it["id"]) or {}
        if old.get("digest") != it["digest"] or due_again(it, old, today, days, figure_days):
            if old:
                it["last_assessed"] = {"status": old.get("status", ""), "run": old.get("run", "")}
            waiting.append(it)
    psince = _waiting(state.get("promises") or {}, [it["id"] for it in waiting], today)
    waiting.sort(key=lambda it: it["id"])
    waiting.sort(key=lambda it: it["made_on"] or "", reverse=True)                        # most recently made first...
    waiting.sort(key=lambda it: psince[it["id"]])                                         # ...among those that have waited equally long
    state["promises"] = psince
    plisted = waiting[:lim["promises"]]
    _write_if_changed(work / "promises.json", {"items": plisted})

    work.mkdir(parents=True, exist_ok=True)
    kept = read_json(work / "waiting.json") or {}
    kept.update({"summaries": since, "promises": psince})
    if (read_json(work / "waiting.json") or {}) != kept:
        write_json(work / "waiting.json", kept, pretty=True)
    index = refresh_index(ledger, config, {"summaries": len(listed), "promises": len(plisted),
                                           "waiting": {"summaries": len(due), "promises": len(waiting)}})
    notes += [f"PL_AI_LIMITS: {part!r} was not understood and changes nothing" for part in raised_limits()[1]]
    for n in notes:
        print(f"[note] {n}", flush=True)
    return {"summaries_queued": len(listed), "summaries_waiting": len(due), "promises_queued": len(plisted),
            "promises_waiting": len(waiting), "interviews_queued": len(index["interviews"]),
            "interviews_waiting": index["waiting"]["interviews"], "notes": notes}


def _write_if_changed(path: Path, data: dict) -> None:
    if read_json(path) != data:
        write_json(path, data)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ledger", default=str(common.LEDGER))
    ap.add_argument("--data", default=str(common.DOCS_DATA))
    ap.add_argument("--config", default=str(common.CONFIG))
    args = ap.parse_args(argv)
    # Printed, not written to status.json: this runs after build.py, which has already copied the run report.
    info = run(Path(args.ledger), Path(args.data), Path(args.config))
    print(f"[ok]   AI pass queue: {json.dumps({k: v for k, v in info.items() if k != 'notes'})}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

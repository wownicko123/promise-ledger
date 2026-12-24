#!/usr/bin/env python3
"""Bring published fact-checks into the ledger.

    python pipeline/factchecks.py [--feed-url URL] [--feed-file PATH] [--no-feed] [--google] [--backfill]
                                  [--max-age-days N] [--limit N] [--ledger DIR] [--report FILE]
                                  [--checkers FILE] [--max-pages N] [--request-budget N]

Fact-checkers' websites are never scraped. Fact-check metadata is taken only from the two channels
through which fact-checkers themselves publish it for reuse, both built on the schema.org
ClaimReview standard:

  1. The Data Commons "Fact Check Markup Tool" feed: one JSON file of about 210 MB, no key needed.
     It is downloaded to a temporary file and read as a stream, one entry at a time, so memory use
     stays small however large the file grows. This run is treated as complete: if it returns far
     fewer records than the ledger already holds from the feed, nothing is changed (ledger.py).
  2. The Google Fact Check Tools API (claims:search), only with --google and only when the
     environment variable GOOGLE_FACTCHECK_KEY is set. Asked once per site in config/checkers.yml.
     A daily run asks for the last --max-age-days days; --backfill pages through everything.

A record is kept only if its review is on a site listed in config/checkers.yml, is in English, has
claim text, and the review or the claim is dated 1 January 2016 or later. What is stored: the claim
as stated, who said it, when, the rating in the fact-checker's own words, the review's headline,
address and date, and the fact-checker. Never article text. See claimreview.py.

FactCheck.org's Spanish translations of its own checks (factcheck.org/es/...) are not stored. The run
report counts them under "translations_left_out".

The same fact-check can arrive by both channels. It is recognised by its address and claim text and
stored once, under one id; the feed's copy is preferred.

Each channel runs on its own through common.Report, so one failing does not stop the other, and
what each saw is written to docs/data/status.json: the shapes found in the feed, how many records
were left out and why, how many were kept per fact-checker, and the rating labels labels.yml does
not list yet. Shortened copies of up to twenty records that could not be read go to
ledger/debug/claimreview_unparsed.json for a person to look at.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ijson  # noqa: E402
import requests  # noqa: E402

import claimreview  # noqa: E402
import common  # noqa: E402
import ledger as ledger_store  # noqa: E402
import scope as scope_rules  # noqa: E402
from claimreview import API_VIA, FEED_VIA, Tally  # noqa: E402

FEED_URL = "https://storage.googleapis.com/datacommons-feeds/factcheck/latest/data.json"
API_URL = "https://factchecktools.googleapis.com/v1alpha1/claims:search"
FEED_NAME = "fact-checks: Data Commons feed"
API_NAME = "fact-checks: Google API"

PROGRESS_EVERY = 20 * 1024 * 1024       # say how far the download has got every 20 MB
PAGE_SIZE = 100                         # claims per API request
DAILY_PAGES, DAILY_BUDGET = 20, 400     # per-site page cap and total requests for an ordinary run
BACKFILL_PAGES, BACKFILL_BUDGET = 400, 3000   # the same for --backfill
INFO_LIMIT = 6000                       # bytes of tallies one channel may put in the run report
DEBUG_LIMIT = 30000                     # bytes the debug file may reach in all
DEBUG_SHARE = {FEED_VIA: (16, 21000), API_VIA: (4, 8000)}   # samples and bytes each channel may use


class FeedUnreadable(Exception):
    """The feed file is not complete, valid JSON. Nothing from it is merged."""


# ---------------------------------------------------------------- the feed: download

def _download_once(http, url: str, dest: Path, every: int) -> dict:
    session = http.s
    before = session.stream
    session.stream = True               # the body then arrives in pieces instead of being held in memory
    try:
        # storage.googleapis.com is a documented public data endpoint, not a website: robots.txt does not apply
        r = http.get(url, robots=False)
    finally:
        session.stream = before
    try:
        length = str(r.headers.get("Content-Length") or "")
        expected = int(length) if length.isdigit() else 0
        packed = (r.headers.get("Content-Encoding") or "identity").lower() != "identity"
        got, mark = 0, every
        with open(dest, "wb") as f:
            for block in r.iter_content(chunk_size=1024 * 1024):
                f.write(block)
                got += len(block)
                if got >= mark:
                    of = f" of {expected / 1e6:.0f} MB" if expected and not packed else ""
                    print(f"[feed] downloaded {got / 1e6:.0f} MB{of}", flush=True)
                    while mark <= got:
                        mark += every
        modified = r.headers.get("Last-Modified", "")
    finally:
        r.close()
    if expected and not packed and got != expected:
        raise OSError(f"download stopped early: {got} of {expected} bytes")
    if not got:
        raise OSError("the feed came back empty")
    return {"url": url, "bytes": got, "last_modified": modified}


def download(http, url: str, dest: Path, every: int = 0, tries: int = 3) -> dict:
    """Fetch the feed to a file, in pieces. A broken transfer is started again from the beginning."""
    for attempt in range(1, tries + 1):
        try:
            return _download_once(http, url, dest, every or PROGRESS_EVERY)
        except (requests.RequestException, OSError) as e:
            status = _http_status(e)
            if attempt == tries or (status and 400 <= status < 500 and status != 429):
                raise                                      # "not found" and the like will not get better
            print(f"[feed] download attempt {attempt} failed ({common.redact(str(e))[:160]}); trying again", flush=True)
            time.sleep(5 * attempt)
    raise RuntimeError("unreachable")


def _http_status(e: Exception) -> int:
    """The HTTP status behind an error, or 0. common.Http raises some errors with only the number in the text."""
    code = getattr(getattr(e, "response", None), "status_code", None)
    if isinstance(code, int):
        return code
    hit = re.match(r"\s*(\d{3})\b", str(e))
    return int(hit[1]) if hit and isinstance(e, requests.HTTPError) else 0


# ---------------------------------------------------------------- the feed: reading it as a stream

def open_feed(path: Path):
    """Open the feed file for reading bytes. Copes with a gzip file and with a byte-order mark."""
    f = open(path, "rb")
    head = f.read(3)
    if head[:2] == b"\x1f\x8b":
        f.close()
        return gzip.open(path, "rb")
    f.seek(3 if head == b"\xef\xbb\xbf" else 0)
    return f


def describe(value) -> str:
    """A few words saying what a top-level value of the feed was."""
    if isinstance(value, str):
        return f"text {common.clean(value, 60)!r}"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return f"true/false ({value})"
    if isinstance(value, (int, float)):
        return f"number {value}"
    if isinstance(value, dict):
        keys = [str(k)[:30] for k in list(value)[:6]]
        return f"object with {len(value)} keys: {', '.join(keys)}" + (" …" if len(value) > 6 else "")
    return type(value).__name__


def iter_feed(stream, top: dict):
    """Read a JSON document of any size and hand back the entries of its top-level lists one at a time.

    The feed is expected to be one object {"@type": "DataFeed", …, "dataFeedElement": [ … ]}.
    Nothing here depends on that key's name: every list found at the top level is walked, and the
    document may also be a bare list. Only one entry is in memory at a time. `top` is filled with
    every top-level key and what it held, so the run report shows the real shape of the file.
    Yields (name of the list, entry).
    """
    depth = 0             # how many objects and lists we are inside
    root = ""             # "object" or "list": what the document itself is
    key = ""              # the top-level key being read
    container = ""        # the list whose entries are being handed back
    count = 0             # entries seen in that list
    builder = None        # collects one entry (or one small top-level object) from the events
    base = 0              # the depth at which that value started
    whole = False         # True when the builder holds a top-level object, not a list entry

    for event, value in ijson.basic_parse(stream, use_float=True):
        opens = event in ("start_map", "start_array")
        closes = event in ("end_map", "end_array")
        if builder is not None:
            builder.event(event, value)
            depth += opens - closes
            if depth == base:
                done, builder = builder.value, None
                if whole:
                    yield from _top_object(key, done, top)
                else:
                    count += 1
                    yield container, done
            continue

        if depth == 0:                                   # the document itself starts
            if event == "start_map":
                root, depth = "object", 1
            elif event == "start_array":
                root, depth, container, count = "list", 1, "(the document is a list)", 0
            else:
                top["(the document)"] = describe(value)
            continue

        if root == "object" and depth == 1:              # between the top-level keys
            if event == "map_key":
                key = str(value)
            elif event == "end_map":
                depth = 0
            elif event == "start_array":
                depth, container, count = 2, key, 0
            elif event == "start_map":
                builder, base, whole, depth = ijson.ObjectBuilder(), 1, True, 2
                builder.event(event, value)
            else:
                top[key] = describe(value)
            continue

        # inside a list whose entries are handed back one by one
        if event == "end_array":
            top[container] = f"list of {count}"
            depth -= 1
        elif opens:
            builder, base, whole = ijson.ObjectBuilder(), depth, False
            builder.event(event, value)
            depth += 1
        else:
            count += 1
            yield container, value


def _top_object(key: str, obj: dict, top: dict):
    """A top-level value that is an object. Usually small (@context); sometimes it holds the records."""
    top[key] = describe(obj)
    if claimreview.looks_like_review(obj) or claimreview.field(obj, "item") is not None:
        top[key] += " (read as one record)"
        yield key, obj
    elif len(obj) >= 20 and all(isinstance(v, dict) for v in obj.values()):
        top[key] += " (read as records keyed by name)"
        for v in obj.values():
            yield key, v


def collect_feed(path: Path, checkers, tally: Tally, limit: int = 0) -> list:
    """Read the whole feed file and give back the claim records to keep, each fact-check once.

    When the feed holds the same review of the same claim more than once, the copy from the entry
    with the later dateCreated is kept (the later one in the file when that does not decide it).
    """
    best: dict = {}                    # de-duplication key -> (dateCreated, position, record)
    with open_feed(path) as f:
        for position, (_, element) in enumerate(iter_feed(f, tally.top_keys)):
            try:
                records = claimreview.from_feed_element(element, checkers, tally)
            except Exception as e:  # noqa: BLE001 - one odd record must never stop the run
                tally.skip(f"could not be read ({type(e).__name__})", element)
                continue
            if not records:
                continue
            stamp = claimreview.read_date(claimreview.field(element, "dateCreated"))[0]
            for r in records:
                k = claimreview.dedupe_key(r)
                held = best.get(k)
                if held is not None:
                    tally.skip("same review and claim seen again in the feed")
                    if held[2]["rating_label"] != r["rating_label"]:
                        tally.note("repeated in the feed with a different rating: later copy kept")
                    if (stamp, position) < held[:2]:
                        continue
                best[k] = (stamp, position, r)
            if limit and len(best) >= limit:
                tally.note(f"stopped early at --limit {limit}")
                break
    return [r for _, _, r in best.values()]


# ---------------------------------------------------------------- the Google API

def fetch_google(http, key: str, checkers, tally: Tally, *, backfill: bool = False, max_age_days: int = 21,
                 max_pages: int = DAILY_PAGES, budget: int = DAILY_BUDGET, limit: int = 0) -> tuple:
    """Ask claims:search for each listed site. Gives back (records, facts about the run).

    The key travels in the X-Goog-Api-Key header and never in the address, so it cannot reach a
    log. HTTP 429 (too many requests) ends the run cleanly: what was fetched so far is kept.
    """
    headers = {"X-Goog-Api-Key": key, "Accept": "application/json"}
    best: dict = {}
    by_site: dict = {}
    errors: dict = {}
    capped: list = []
    stopped = ""
    calls = answered = 0
    for site in checkers.sites():
        token, seen_tokens, page = "", set(), 0
        while not stopped:
            if calls >= budget:
                stopped = f"request budget of {budget} used up at {site}"
                break
            if page >= max_pages:
                capped.append(site)
                break
            params = {"reviewPublisherSiteFilter": site, "languageCode": "en", "pageSize": PAGE_SIZE}
            if not backfill:
                params["maxAgeDays"] = max_age_days
            if token:
                params["pageToken"] = token
            calls += 1
            try:
                # a documented public API, not a web page: robots.txt does not apply
                data = http.get(API_URL, params=params, headers=headers, robots=False, tries=2).json()
            except requests.HTTPError as e:
                status = _http_status(e)
                if status == 429:
                    stopped = f"HTTP 429 (too many requests) at {site} after {calls} requests"
                elif status in (401, 403) and not answered:
                    raise RuntimeError(f"the Google API refused the request (HTTP {status}): check the key "
                                       "and that the Fact Check Tools API is switched on for it") from None
                elif status in (401, 403):
                    stopped = f"HTTP {status} (quota or permission) at {site} after {calls} requests"
                else:
                    errors[site] = f"HTTP {status or '?'}"
                break
            except (requests.RequestException, ValueError) as e:
                errors[site] = type(e).__name__
                break
            answered += 1
            page += 1
            if not isinstance(data, dict):
                tally.note("an API answer was not an object")
                break
            claims = claimreview.field(data, "claims")
            if claims is None:
                break                                   # nothing (more) for this site
            if not isinstance(claims, list):
                tally.note("claims in an API answer was not a list")
                break
            for c in claims:
                try:
                    records = claimreview.from_api_claim(c, checkers, tally)
                except Exception as e:  # noqa: BLE001 - one odd record must never stop the run
                    tally.skip(f"could not be read ({type(e).__name__})", c)
                    continue
                for r in records:
                    k = claimreview.dedupe_key(r)
                    if k in best:
                        tally.skip("same review and claim seen again in this run")
                        continue
                    best[k] = r
                    by_site[r["checker_site"]] = by_site.get(r["checker_site"], 0) + 1
            if limit and len(best) >= limit:
                stopped = f"--limit {limit} reached"
                break
            token = data.get("nextPageToken") or ""
            if not isinstance(token, str) or not token or not claims:
                break
            if token in seen_tokens:
                tally.note("the API repeated a page token")
                break
            seen_tokens.add(token)
        if stopped:
            break
    if errors and not answered:
        raise RuntimeError(f"the Google API answered none of the requests: {errors}")
    facts = {"requests": calls, "stopped": stopped, "by_site": by_site, "site_errors": errors,
             "page_cap_reached": capped}
    return list(best.values()), facts


# ---------------------------------------------------------------- into the ledger

def merge(records: list, via: str, root: Path, complete: bool, feed_keys=frozenset(), scope=None) -> dict:
    """Put one channel's records into the ledger, each fact-check once.

    With a `scope` (see scope.py), a record whose claimant is neither an office-holder in the roster nor on
    the list of parties, governments and listed public figures is left out first: it is never stored.

    Before ledger.upsert_claims sees them, every record is compared with what the ledger holds:
      * A record from the API that the feed also supplied (in this run, or in the ledger already)
        is left out: the feed's copy is preferred.
      * A record that is the same review of the same claim as one already held, but whose address
        or wording differs slightly (http/https, www, a last slash, quote marks, capitals), takes
        the id already in the ledger, so it updates that record instead of adding a second one.
      * A rating label that differs from the held one only in capitals or punctuation is not a
        change of rating: the held wording stays, so no false entry lands in the rating history.
      * A record that arrives with no rating label never removes the label already held.
    """
    outside = 0
    if scope is not None:
        kept = [r for r in records if scope.keep(r)]
        outside, records = len(records) - len(kept), kept
    existing = ledger_store.load_claims(root)
    by_key: dict = {}
    for old in existing.values():
        by_key.setdefault(claimreview.dedupe_key(old), old)
    out: dict = {}
    from_feed = relinked = 0
    for r in records:
        k = claimreview.dedupe_key(r)
        if via == API_VIA and k in feed_keys:
            from_feed += 1
            continue
        old = existing.get(r["id"]) or by_key.get(k)
        if old is not None:
            if via == API_VIA and old.get("via") == FEED_VIA:
                from_feed += 1
                continue
            r = dict(r)
            if old["id"] != r["id"]:
                r["id"] = old["id"]
                relinked += 1
            held = old.get("rating_label", "")
            if held and (not r["rating_label"] or claimreview.label_key(r["rating_label"]) == claimreview.label_key(held)):
                r["rating_label"], r["rating"] = held, old.get("rating", r["rating"])
        out[r["id"]] = r
    stats = ledger_store.upsert_claims(list(out.values()), via=via, root=root, complete=complete)
    return {**stats, "already_from_feed": from_feed, "matched_to_held_record": relinked,
            **({"claimant_outside_scope": outside} if scope is not None else {})}


# ---------------------------------------------------------------- the run report and the debug file

def top(counter, n: int) -> dict:
    """The n commonest entries of a tally, commonest first."""
    return dict(sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:n])


_TRIM_FIRST = ("unlisted_sites", "oddities", "element_keys", "by_site", "item_shapes", "review_types",
               "skipped", "key_paths", "unmapped_labels")


def _size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8"))


def fit(info: dict, limit: int = INFO_LIMIT) -> dict:
    """Keep one channel's entry in the run report under the limit by shortening its longest lists.

    The lists that matter most (key paths, unmapped labels) are shortened last. If anything was
    shortened, "trimmed" says so.
    """
    info["trimmed"] = False
    for _ in range(200):
        if _size(info) <= limit:
            break
        for name in _TRIM_FIRST:
            part = info.get(name)
            if isinstance(part, dict) and len(part) > 5:
                info[name] = dict(list(part.items())[: max(5, len(part) * 3 // 4)])
                info["trimmed"] = True
                break
        else:
            break
    return info


def seen_info(tally: Tally, via: str) -> dict:
    """The tallies of one channel, in the form they take in the run report."""
    info = {
        "entries": tally.elements,
        "reviews": tally.reviews,
        "skipped": top(tally.skipped, 30),
        "translations_left_out": tally.skipped[claimreview.TRANSLATION],     # on its own line, because "skipped" may be shortened
        "by_checker": top(tally.by_checker, 30),
        "ratings": {k: tally.ratings[k] for k in sorted(tally.ratings)},
        "unmapped_labels": {common.clean(k, 48): v for k, v in top(tally.unmapped, 40).items()},
        "unlisted_sites": top(tally.unlisted_sites, 12),
        "oddities": top(tally.oddities, 12),
        "unparsed_samples": len(tally.samples),
    }
    if via == FEED_VIA:
        info.update({
            "top_keys": dict(list(tally.top_keys.items())[:12]),
            "element_keys": top(tally.element_keys, 10),
            "item_shapes": top(tally.item_shapes, 10),
            "review_types": top(tally.review_types, 6),
            "key_paths": top(tally.key_paths, 40),
        })
    return info


def write_debug(root: Path, via: str, tally: Tally, seen: dict) -> int:
    """Save shortened copies of records that could not be read, for a person to look at.

    One file, ledger/debug/claimreview_unparsed.json, with a part for each channel; a run replaces
    only its own part. At most twenty samples and 30 KB in all. Returns how many samples were saved.
    """
    path = Path(root) / "debug" / "claimreview_unparsed.json"
    doc = common.read_json(path, {})
    doc = doc if isinstance(doc, dict) else {}
    doc["about"] = ("Records the fact-check pipeline could not read, shortened, with what each channel saw. "
                    "Written by pipeline/factchecks.py for debugging. Nothing on the site reads this file.")
    most, share = DEBUG_SHARE[via]
    samples = list(tally.samples[:most])
    part = {"ran": common.now_iso(), "seen": seen, "samples": samples}

    def nested(p) -> int:                       # bytes this part takes inside the file as written
        return len(json.dumps({via: p}, ensure_ascii=False, indent=1, default=str).encode("utf-8"))

    for max_text in (100, 60, 30):              # first cut the strings shorter, then drop samples
        if nested(part) <= share:
            break
        part["samples"] = [{"why": s["why"], "record": claimreview.shorten(s["record"], max_text, 5, 4)} for s in samples]
    while nested(part) > share and part["samples"]:
        part["samples"].pop()
    if nested(part) > share:
        part["seen"] = {"note": "left out: too large"}
    doc[via] = part
    for other in [k for k in doc if k not in ("about", FEED_VIA, API_VIA)]:
        del doc[other]                          # nothing else belongs in this file
    while len(json.dumps(doc, ensure_ascii=False, indent=1, default=str).encode("utf-8")) + 1 > DEBUG_LIMIT and part["samples"]:
        part["samples"].pop()
    common.write_json(path, doc, pretty=True)
    return len(part["samples"])


# ---------------------------------------------------------------- the two channels

def run_feed(args, checkers, root: Path, feed_keys: set, http=None) -> dict:
    """Download (or open) the feed, read it, merge it. Gives back what the run report should say."""
    tally = Tally()
    tmp = None
    try:
        if args.feed_file:
            path = Path(args.feed_file)
            source = {"file": path.name, "bytes": path.stat().st_size}
        else:
            fd, name = tempfile.mkstemp(prefix="promise-ledger-feed-", suffix=".json")
            os.close(fd)
            tmp = path = Path(name)
            source = download(http or common.Http(min_delay=1.0, timeout=60), args.feed_url, path)
        started = time.time()
        try:
            records = collect_feed(path, checkers, tally, args.limit)
        except (ijson.JSONError, UnicodeError) as e:
            claimreview.summarise([], tally)
            write_debug(root, FEED_VIA, tally, fit(seen_info(tally, FEED_VIA)))
            why = common.clean(e.args[0].decode("utf-8", "replace") if e.args and isinstance(e.args[0], bytes) else str(e), 120)
            raise FeedUnreadable(f"the feed is not complete, valid JSON ({why}); "
                                 f"{tally.elements} entries were read before the fault and nothing was merged") from None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)

    claimreview.summarise(records, tally)
    seen = seen_info(tally, FEED_VIA)
    warning = ""
    if not tally.reviews:
        warning = "no ClaimReview object was found: the feed's shape is not the documented one (see top_keys and item_shapes)"
    elif not records:
        warning = "no record was kept (see skipped and unlisted_sites)"
    info = {"records": len(records), "warning": warning, "source": source,
            "read_seconds": round(time.time() - started, 1), **seen}
    saved = write_debug(root, FEED_VIA, tally, fit(dict(info)))
    info["unparsed_samples"] = saved
    # A run cut short by --limit is not the whole feed, so it must not trip the "source shrank" guard.
    stats = merge(records, FEED_VIA, root, complete=not args.limit, scope=getattr(args, "scope", None))
    feed_keys.update(claimreview.dedupe_key(r) for r in records)
    return fit({**stats, **info})


def run_google(args, checkers, root: Path, key: str, feed_keys: set, http=None) -> dict:
    """Ask the API, merge what it gave. Gives back what the run report should say."""
    tally = Tally()
    max_pages = args.max_pages or (BACKFILL_PAGES if args.backfill else DAILY_PAGES)
    budget = args.request_budget or (BACKFILL_BUDGET if args.backfill else DAILY_BUDGET)
    http = http or common.Http(min_delay=1.0, timeout=40, budget=budget * 2 + 10)
    records, facts = fetch_google(http, key, checkers, tally, backfill=args.backfill, max_age_days=args.max_age_days,
                                  max_pages=max_pages, budget=budget, limit=args.limit)
    claimreview.summarise(records, tally)
    info = {"records": len(records), "mode": "everything (backfill)" if args.backfill else f"last {args.max_age_days} days",
            **facts, **seen_info(tally, API_VIA)}
    info["unparsed_samples"] = write_debug(root, API_VIA, tally, fit(dict(info)))
    stats = merge(records, API_VIA, root, complete=False, feed_keys=feed_keys, scope=getattr(args, "scope", None))
    return fit({**stats, **info})


# ---------------------------------------------------------------- command line

def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Bring published fact-checks into the ledger.")
    ap.add_argument("--feed-url", default=FEED_URL, help="where the Data Commons feed is (default: the published address)")
    ap.add_argument("--feed-file", default="", help="read this local copy of the feed instead of downloading it")
    ap.add_argument("--no-feed", action="store_true", help="skip the Data Commons feed")
    ap.add_argument("--all-claimants", action="store_true", help="keep every claimant, not only office-holders, parties and governments (for testing; never used by the scheduled run)")
    ap.add_argument("--google", action="store_true", help="also ask the Google Fact Check Tools API (needs GOOGLE_FACTCHECK_KEY)")
    ap.add_argument("--backfill", action="store_true", help="with --google: page through everything, not just recent days")
    ap.add_argument("--max-age-days", type=int, default=21, help="with --google: how many days back an ordinary run asks for (default 21)")
    ap.add_argument("--limit", type=int, default=0, help="stop each channel after this many records (for testing)")
    ap.add_argument("--ledger", default=str(common.LEDGER), help="the ledger folder (default: ledger)")
    ap.add_argument("--report", default="", help="the run report file (default: docs/data/status.json)")
    ap.add_argument("--checkers", default="", help="another checkers.yml (used by tests)")
    ap.add_argument("--max-pages", type=int, default=0, help=f"with --google: pages per site (default {DAILY_PAGES}, or {BACKFILL_PAGES} with --backfill)")
    ap.add_argument("--request-budget", type=int, default=0, help=f"with --google: requests in all (default {DAILY_BUDGET}, or {BACKFILL_BUDGET} with --backfill)")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    root = Path(args.ledger)
    checkers = claimreview.load_checkers(args.checkers or None)     # a mistake in the list stops the run here
    report = common.Report(args.report or None)
    # Only claimants the site is about are kept: office-holders in the roster, parties, governments (scope.py).
    args.scope = None if args.all_claimants else scope_rules.Scope.load(root)
    feed_keys: set = set()          # what the feed supplied in this run, so the API leaves those records alone
    if not args.no_feed:
        report.run(FEED_NAME, run_feed, args, checkers, root, feed_keys)
    if args.google:
        key = os.environ.get("GOOGLE_FACTCHECK_KEY", "").strip()
        if not key:
            report.skip(API_NAME, "skipped: no key")
        else:
            report.run(API_NAME, run_google, args, checkers, root, key, feed_keys)
    return 0


if __name__ == "__main__":
    sys.exit(main())

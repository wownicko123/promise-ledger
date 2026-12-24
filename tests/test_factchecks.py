"""Tests for pipeline/factchecks.py: reading the feed as a stream, asking the API, and merging into a ledger.

Nothing here touches the network or the real ledger. A stand-in for common.Http serves the fixture
files, and every run writes to a temporary ledger folder and a temporary run report.
"""
from __future__ import annotations

import gzip
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

import claimreview as cr  # noqa: E402
import common  # noqa: E402
import factchecks as fc  # noqa: E402
import ledger as ledger_store  # noqa: E402
import schema  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "claimreview"
FEED = FIX / "feed.json"
KEY = "TEST-KEY-not-a-real-one-0123456789"


@pytest.fixture(scope="module")
def checkers():
    return cr.load_checkers(FIX / "checkers.yml")


def run(tmp_path, *extra, feed=FEED) -> dict:
    """Run the command line against a temporary ledger. Gives back the run report's sources."""
    # --all-claimants: these tests are about fetching and merging, with invented claimants; the scope rule has its own tests (test_scope.py)
    args = ["--ledger", str(tmp_path / "ledger"), "--report", str(tmp_path / "status.json"), "--checkers", str(FIX / "checkers.yml"), "--all-claimants"]
    if feed is not None and "--no-feed" not in extra:
        args += ["--feed-file", str(feed)]
    assert fc.main(args + list(extra)) == 0
    return json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))["sources"]


def held(tmp_path) -> dict:
    """The claims in the temporary ledger, by the last part of their address."""
    return {r["url"].split("/checks/")[-1].split("/reviews/")[-1] + ("#" + r["text"][:12] if "two-claims" in r["url"] else ""): r
            for r in ledger_store.load_claims(tmp_path / "ledger").values()}


# ---------------------------------------------------------------- a stand-in for common.Http

class FakeResponse:
    def __init__(self, data=None, blocks=None, headers=None):
        self._data, self._blocks, self.headers, self.closed = data, blocks or [], headers or {}, False

    def json(self):
        if isinstance(self._data, Exception):
            raise self._data
        return self._data

    def iter_content(self, chunk_size=1):
        yield from self._blocks

    def close(self):
        self.closed = True


def api_pages(url, params):
    """The fixture API: two pages for example.org, one for factcheck.example, nothing for wire.example."""
    site, token = params.get("reviewPublisherSiteFilter"), params.get("pageToken")
    name = {("example.org", None): "api_example_org_page1.json", ("example.org", "PAGE2"): "api_example_org_page2.json",
            ("factcheck.example", None): "api_factcheck_example.json"}.get((site, token))
    return FakeResponse(json.loads((FIX / name).read_text(encoding="utf-8")) if name else {})


@pytest.fixture
def fake_http(monkeypatch):
    """Replace common.Http. `fake_http.calls` lists every request; set `fake_http.answer` to change the replies."""
    box = types.SimpleNamespace(calls=[], answer=api_pages, made=[])

    class FakeHttp:
        def __init__(self, **kw):
            self.s = types.SimpleNamespace(stream=False)
            box.made.append(self)

        def get(self, url, *, params=None, headers=None, robots=True, tries=3):
            box.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {}),
                              "robots": robots, "stream": self.s.stream})
            reply = box.answer(url, dict(params or {}))
            if isinstance(reply, Exception):
                raise reply
            return reply

    monkeypatch.setattr(common, "Http", FakeHttp)
    monkeypatch.setattr(fc.time, "sleep", lambda s: None)
    monkeypatch.setenv("GOOGLE_FACTCHECK_KEY", KEY)
    return box


# ---------------------------------------------------------------- reading the fixture feed

def test_fixture_feed_tallies_are_exact(checkers):
    tally = cr.Tally()
    records = fc.collect_feed(FEED, checkers, tally)
    cr.summarise(records, tally)
    assert len(records) == 25 and all(schema.check_claim(r) == [] for r in records)
    assert tally.top_keys == {"@context": "text 'http://schema.org'", "@type": "text 'DataFeed'",
                              "dateModified": "text '2026-12-20T01:00:00+00:00'", "dataFeedElement": "list of 39"}
    assert (tally.elements, tally.reviews) == (39, 39)
    assert dict(tally.item_shapes) == {"list of 1": 27, "list of 2": 3, "list of 3": 2, "one object": 1, "null": 1, "missing": 1,
                                       "list of 0": 1, "entry is text": 1, "entry is a number": 1, "entry is itself a ClaimReview": 1}
    assert dict(tally.skipped) == {
        "site is not in checkers.yml": 3, "no claim text": 2, "review's web address is not http(s)": 2,
        "no usable date (neither the review nor the claim has one)": 2, "same review and claim seen again in the feed": 2,
        "dated before 2016": 1, "not in English": 1, "review has no web address": 1,
        "entry in item is null": 1, "entry in item is text, not an object": 1,
        "feed entry has no item (empty list)": 1, "feed entry has no item (missing)": 1, "feed entry has no item (null)": 1,
        "feed entry is a number, not an object": 1, "feed entry is text, not an object": 1,
        "not a ClaimReview (other @type, no claimReviewed)": 1}
    assert dict(tally.by_checker) == {"Example Fact Check": 22, "Example Wire": 2, "Example Verify UK": 1}
    assert dict(tally.ratings) == {"false": 7, "misleading": 1, "mixed": 4, "mostly-false": 3, "mostly-true": 2, "true": 5,
                                   "unrated": 2, "unsupported": 1}
    assert dict(tally.unmapped) == {"Too early to say": 1}                  # the other unrated one gave only a number: no label to list
    assert dict(tally.unlisted_sites) == {"verificado.example": 2, "example.net": 1}
    assert dict(tally.review_types) == {"ClaimReview": 37, "MediaReview": 1, "Review": 1, "(no @type)": 1}
    assert tally.key_paths["claimReviewed:text"] == 33 and tally.key_paths["reviewRating.alternateName:text"] == 32
    assert tally.key_paths["itemReviewed.author.name:text"] == 3 and tally.key_paths["itemReviewed:null"] == 1
    assert len(tally.samples) == 12 and "site is not in checkers.yml" not in {s["why"] for s in tally.samples}


def test_fixture_feed_records_are_what_the_fixture_intends(checkers):
    got = {r["url"].split("/checks/")[-1].split("/reviews/")[-1]: r for r in fc.collect_feed(FEED, checkers, cr.Tally())
           if "two-claims" not in r["url"]}
    assert got["after-null"]["text"] == "Crime & disorder fell by 10% every year since 2019."
    assert (got["after-null"]["speaker"], got["after-null"]["title"]) == ("Jo Placeholder", 'Did crime "fall every year"?')
    assert (got["numbers-only"]["rating"], got["numbers-only"]["rating_label"]) == ("unrated", "")
    assert got["claim-as-list"]["speaker"] == "Sam Example, Pat Example" and got["claim-as-list"]["said_on"] == "2021-04-30"
    assert got["tracked?id=7"]["url"] == "https://www.example.org/checks/tracked?id=7"
    assert (got["date-claim-only"]["said_on"], got["date-claim-only"]["reviewed_on"]) == ("2019-04-04", "")
    assert (got["date-future"]["said_on"], got["date-future"]["reviewed_on"]) == ("2020-02-02", "")
    assert (got["date-with-time"]["said_on"], got["date-with-time"]["reviewed_on"]) == ("2020-10-07", "2020-10-07")
    assert got["hospital-waits"]["country"] == "UK" and got["hospital-waits"]["rating"] == "mostly-true"
    assert got["https://www.wire.example/world/uk/fact-check-ferry"]["country"] == "UK"          # /world/uk/ is a UK section
    assert got["https://www.wire.example/article/uk-factcheck-senate-vote"]["country"] == "US"   # a prefix is not
    # three copies of one review: the one from the entry with the latest dateCreated is kept, wherever it sits in the file
    assert (got["repeated"]["rating_label"], got["repeated"]["reviewed_on"]) == ("True", "2023-05-01")
    assert len(got["long-claim"]["text"]) <= 400
    assert got["long-claim"]["rating"] == "false" and got["long-claim"]["rating_label"].startswith("Wrong. The budget papers")   # the label comes first
    assert len(got["long-claim"]["rating_label"]) <= 80
    assert not any("ARTICLE TEXT" in json.dumps(r) for r in got.values())


@pytest.mark.parametrize("shape", ["bare list", "gzip", "byte-order mark", "extra lists", "one object", "keyed by name"])
def test_the_reader_does_not_depend_on_the_documented_layout(tmp_path, checkers, shape):
    doc = json.loads(FEED.read_text(encoding="utf-8"))
    entries = doc["dataFeedElement"]
    path, want, top = tmp_path / "feed.json", 25, None
    if shape == "bare list":
        path.write_text(json.dumps(entries), encoding="utf-8")
        top = {"(the document is a list)": "list of 39"}
    elif shape == "gzip":
        path.write_bytes(gzip.compress(FEED.read_bytes()))
    elif shape == "byte-order mark":
        path.write_bytes(b"\xef\xbb\xbf" + FEED.read_bytes())
    elif shape == "extra lists":
        path.write_text(json.dumps({"numbers": [1, 2], "nested": {"a": 1}, "elements": entries, "flag": True, "n": None}), encoding="utf-8")
        top = {"numbers": "list of 2", "nested": "object with 1 keys: a", "elements": "list of 39", "flag": "true/false (True)", "n": "null"}
    elif shape == "one object":
        path.write_text(json.dumps({"@type": "DataFeed", "dataFeedElement": entries[0]}), encoding="utf-8")
        want = 1
    else:
        usable = [e for e in entries if isinstance(e, dict)]
        path.write_text(json.dumps({"records": {f"r{i}": e for i, e in enumerate(usable)}}), encoding="utf-8")
    tally = cr.Tally()
    assert len(fc.collect_feed(path, checkers, tally)) == want
    if top:
        assert tally.top_keys == top


def test_a_feed_with_no_claimreview_in_it_reports_its_shape_instead_of_failing(tmp_path):
    odd = tmp_path / "odd.json"
    odd.write_text(json.dumps({"kind": "something else", "rows": [{"a": 1}, {"b": [2]}], "total": 2}), encoding="utf-8")
    entry = run(tmp_path, feed=odd)[fc.FEED_NAME]
    assert entry["ok"] is True and entry["records"] == 0 and entry["warning"].startswith("no ClaimReview object was found")
    assert entry["top_keys"] == {"kind": "text 'something else'", "rows": "list of 2", "total": "number 2"}
    assert entry["skipped"] == {"feed entry has no item (missing)": 2} and entry["element_keys"] == {"a": 1, "b": 1}


# ---------------------------------------------------------------- the command line, feed only

def test_dry_run_writes_ledger_report_and_debug_file(tmp_path):
    entry = run(tmp_path)[fc.FEED_NAME]
    assert entry["ok"] is True and entry["error"] == "" and entry["warning"] == ""
    assert (entry["records"], entry["fetched"], entry["new"], entry["held"], entry["rating_changes"]) == (25, 25, 25, 25, 0)
    for part in ("top_keys", "element_keys", "item_shapes", "key_paths", "skipped", "by_checker", "unmapped_labels", "unlisted_sites"):
        assert entry[part], part
    assert entry["source"] == {"file": "feed.json", "bytes": FEED.stat().st_size}
    assert fc._size(entry) <= fc.INFO_LIMIT + 300                    # the tallies plus the report's own few fields

    claims = ledger_store.load_claims(tmp_path / "ledger")
    assert len(claims) == 25
    assert all(schema.check_claim(r) == [] and r["via"] == "datacommons-feed" for r in claims.values())
    assert sorted(p.name for p in (tmp_path / "ledger" / "claims").glob("*.jsonl")) == [
        "2015.jsonl", "2017.jsonl", "2019.jsonl", "2020.jsonl", "2021.jsonl", "2022.jsonl", "2023.jsonl"]
    assert "ARTICLE TEXT" not in "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "ledger" / "claims").glob("*.jsonl"))

    debug = tmp_path / "ledger" / "debug" / "claimreview_unparsed.json"
    doc = json.loads(debug.read_text(encoding="utf-8"))
    assert debug.stat().st_size <= 30000 and set(doc) == {"about", "datacommons-feed"}
    assert len(doc["datacommons-feed"]["samples"]) == entry["unparsed_samples"] == 12
    assert doc["datacommons-feed"]["seen"]["item_shapes"] == entry["item_shapes"]


def test_a_second_run_changes_nothing(tmp_path):
    run(tmp_path)
    before = {r["id"]: {k: v for k, v in r.items() if k not in ("last_seen", "retrieved")} for r in ledger_store.load_claims(tmp_path / "ledger").values()}
    entry = run(tmp_path)[fc.FEED_NAME]
    after = {r["id"]: {k: v for k, v in r.items() if k not in ("last_seen", "retrieved")} for r in ledger_store.load_claims(tmp_path / "ledger").values()}
    assert (entry["new"], entry["rating_changes"], entry["held"]) == (0, 0, 25) and after == before
    assert not (tmp_path / "ledger" / "claim_history.jsonl").exists()


def test_validate_passes_the_ledger_this_writes(tmp_path):
    if not (ROOT / "pipeline" / "validate.py").exists():
        pytest.skip("validate.py is not written yet")
    run(tmp_path)
    out = subprocess.run([sys.executable, str(ROOT / "pipeline" / "validate.py"), "--ledger", str(tmp_path / "ledger"),
                          "--data", str(tmp_path / "no-site-data")], capture_output=True, text=True).stdout
    ledger_part = out.split("\nLedger\n", 1)[1].split("\nSite data\n", 1)[0]
    assert "FAILED" not in ledger_part and "25 checked" in ledger_part, out


def test_translations_are_counted_in_the_report_and_dates_come_from_the_address(tmp_path):
    """With the real list of fact-checkers: one invented check, its Spanish translation, and neither has a date of publication."""
    def entry(url, text, label):
        return {"@type": "DataFeedItem", "url": url, "item": [{"@type": "ClaimReview", "url": url, "claimReviewed": text,
                "itemReviewed": {"author": {"name": "Alex Sample"}, "datePublished": "2021-10-02"}, "reviewRating": {"alternateName": label}}]}
    feed = tmp_path / "feed.json"
    feed.write_text(json.dumps({"dataFeedElement": [
        entry("https://www.factcheck.org/2021/10/an-invented-check/", "The town built 300 homes last year.", "No Evidence"),
        entry("https://www.factcheck.org/es/2021/10/una-verificacion-inventada/", "El pueblo construyó 300 casas el año pasado.", "No hay pruebas"),
        entry("https://www.washingtonpost.com/politics/2021/10/04/an-invented-check/", "The town built 300 homes last year.", "Needs context"),
    ]}), encoding="utf-8")
    assert fc.main(["--feed-file", str(feed), "--ledger", str(tmp_path / "ledger"), "--report", str(tmp_path / "status.json"), "--all-claimants"]) == 0
    seen = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))["sources"][fc.FEED_NAME]
    assert (seen["records"], seen["held"], seen["translations_left_out"]) == (2, 2, 1)
    assert seen["ratings"] == {"misleading": 1, "unsupported": 1} and seen["unmapped_labels"] == {}
    assert seen["oddities"] == {"review date missing: day taken from the address": 1, "review date missing: month taken from the address": 1}
    got = {r["checker"]: (r["reviewed_on"], r["rating"]) for r in ledger_store.load_claims(tmp_path / "ledger").values()}
    assert got == {"FactCheck.org": ("2021-10", "unsupported"), "The Washington Post Fact Checker": ("2021-10-04", "misleading")}


# ---------------------------------------------------------------- the two channels together

def test_both_channels_in_one_run_store_each_fact_check_once(tmp_path, fake_http):
    sources = run(tmp_path, "--google")
    feed, api = sources[fc.FEED_NAME], sources[fc.API_NAME]
    assert feed["ok"] and api["ok"]
    assert (api["records"], api["already_from_feed"], api["new"], api["held"]) == (8, 2, 6, 31)
    assert (api["requests"], api["stopped"], api["site_errors"], api["mode"]) == (4, "", {}, "last 21 days")
    assert api["by_site"] == {"example.org": 7, "factcheck.example": 1}
    assert api["skipped"] == {"site is not in checkers.yml": 1, "not in English": 1, "claim has no review": 1,
                              "dated before 2016": 1, "claim is text, not an object": 1}

    got = held(tmp_path)
    assert len(got) == 31 and len({cr.dedupe_key(r) for r in got.values()}) == 31
    # the two fact-checks that came by both channels are the feed's copies
    assert got["bridge-cost"]["via"] == "datacommons-feed" and got["bridge-cost"]["licence"]
    assert got["single-object"]["via"] == "datacommons-feed" and got["single-object"]["rating_label"] == "Mostly True"
    assert got["single-object"]["speaker"] == ""                             # the API's "A Minister" did not overwrite the feed
    assert "single-object/" not in got
    assert {k for k, r in got.items() if r["via"] == "google-factcheck-api"} == {
        "api-only-homes", "api-two-reviews", "api-review-not-a-list", "api-free-text-verdict", "api-number-rating", "rail-fares"}
    assert all(schema.check_claim(r) == [] for r in got.values())
    assert not (tmp_path / "ledger" / "claim_history.jsonl").exists()
    doc = json.loads((tmp_path / "ledger" / "debug" / "claimreview_unparsed.json").read_text(encoding="utf-8"))
    assert set(doc) == {"about", "datacommons-feed", "google-factcheck-api"}
    assert len(doc["datacommons-feed"]["samples"]) + len(doc["google-factcheck-api"]["samples"]) <= 20


def test_api_alone_after_the_feed_leaves_the_feeds_records_alone(tmp_path, fake_http):
    run(tmp_path)
    before = held(tmp_path)
    api = run(tmp_path, "--no-feed", "--google")[fc.API_NAME]
    got = held(tmp_path)
    assert (api["already_from_feed"], api["new"], api["held"]) == (2, 6, 31)
    assert got["bridge-cost"] == before["bridge-cost"] and got["single-object"] == before["single-object"]


def test_feed_after_the_api_updates_the_held_record_instead_of_adding_a_second(tmp_path, fake_http):
    api = run(tmp_path, "--no-feed", "--google")[fc.API_NAME]
    assert (api["new"], api["held"], api["already_from_feed"]) == (8, 8, 0)
    first = held(tmp_path)
    feed = run(tmp_path)[fc.FEED_NAME]
    got = held(tmp_path)
    # 25 from the feed, of which two were already held from the API: one under the very same id,
    # one under a slightly different address and wording (http, www, a last slash, curly quotes)
    assert (feed["new"], feed["held"], feed["matched_to_held_record"], feed["rating_changes"]) == (23, 31, 1, 0)
    assert got["bridge-cost"]["id"] == first["bridge-cost"]["id"]
    same = got["single-object/"]
    assert same["id"] == first["single-object/"]["id"] and "single-object" not in got
    assert same["text"] == 'Unemployment is at its lowest for "fifty years".'       # the feed's wording is preferred
    assert same["rating_label"] == "MOSTLY TRUE" and same["rating"] == "mostly-true"   # capitals are not a change of rating
    assert not (tmp_path / "ledger" / "claim_history.jsonl").exists()
    assert len({cr.dedupe_key(r) for r in got.values()}) == 31 and all(schema.check_claim(r) == [] for r in got.values())


def test_a_real_change_of_rating_is_recorded_and_a_missing_label_never_erases_one(tmp_path, checkers):
    root = tmp_path / "ledger"

    def rec(label, url="https://example.org/checks/homes"):
        (r,) = cr.from_api_claim({"text": "The town built 300 homes last year.",
                                  "claimReview": [{"url": url, "reviewDate": "2022-03-02", "textualRating": label}]}, checkers)
        return r

    fc.merge([rec("Mostly False")], cr.API_VIA, root, complete=False)
    assert fc.merge([rec("")], cr.API_VIA, root, complete=False)["rating_changes"] == 0
    (kept,) = ledger_store.load_claims(root).values()
    assert (kept["rating"], kept["rating_label"]) == ("mostly-false", "Mostly False") and schema.check_claim(kept) == []
    assert fc.merge([rec("mostly false.", "http://www.example.org/checks/homes/")], cr.API_VIA, root, complete=False)["rating_changes"] == 0
    assert fc.merge([rec("False")], cr.API_VIA, root, complete=False)["rating_changes"] == 1
    (kept,) = ledger_store.load_claims(root).values()
    assert (kept["rating"], kept["rating_label"]) == ("false", "False")
    (change,) = common.read_jsonl(root / "claim_history.jsonl")
    assert (change["from_label"], change["to_label"]) == ("Mostly False", "False")


# ---------------------------------------------------------------- the Google API channel

def test_the_key_travels_in_a_header_and_never_in_an_address_or_the_report(tmp_path, fake_http, capsys):
    run(tmp_path, "--no-feed", "--google")
    assert len(fake_http.calls) == 4
    for call in fake_http.calls:
        assert call["url"] == "https://factchecktools.googleapis.com/v1alpha1/claims:search"
        assert call["headers"]["X-Goog-Api-Key"] == KEY and call["robots"] is False
        assert KEY not in call["url"] and KEY not in json.dumps(call["params"]) and "key" not in {k.lower() for k in call["params"]}
        assert call["params"]["languageCode"] == "en" and call["params"]["pageSize"] == 100 and call["params"]["maxAgeDays"] == 21
    assert [c["params"]["reviewPublisherSiteFilter"] for c in fake_http.calls] == ["example.org", "example.org", "factcheck.example", "wire.example"]
    assert [c["params"].get("pageToken") for c in fake_http.calls] == [None, "PAGE2", None, None]
    written = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file())
    assert KEY not in written and KEY not in capsys.readouterr().out


def test_backfill_asks_for_everything_and_max_age_days_is_passed_on(tmp_path, fake_http):
    api = run(tmp_path, "--no-feed", "--google", "--backfill")[fc.API_NAME]
    assert api["mode"] == "everything (backfill)" and all("maxAgeDays" not in c["params"] for c in fake_http.calls)
    fake_http.calls.clear()
    run(tmp_path, "--no-feed", "--google", "--max-age-days", "5")
    assert all(c["params"]["maxAgeDays"] == 5 for c in fake_http.calls)


def test_no_key_is_reported_as_skipped_not_as_an_error(tmp_path, fake_http, monkeypatch):
    monkeypatch.delenv("GOOGLE_FACTCHECK_KEY")
    api = run(tmp_path, "--no-feed", "--google")[fc.API_NAME]
    assert api["skipped"] is True and api["error"] == "skipped: no key" and fake_http.calls == []
    assert fc.main(["--no-feed", "--report", str(tmp_path / "other.json")]) == 0
    assert not (tmp_path / "other.json").exists()                           # without --google the API is not mentioned at all


def test_http_429_stops_cleanly_and_keeps_what_was_fetched(tmp_path, fake_http):
    def answer(url, params):
        if params.get("pageToken") == "PAGE2":
            return requests.HTTPError("429 for factchecktools.googleapis.com/v1alpha1/claims:search")   # as common.Http raises it
        return api_pages(url, params)

    fake_http.answer = answer
    api = run(tmp_path, "--no-feed", "--google")[fc.API_NAME]
    assert api["ok"] is True and api["stopped"] == "HTTP 429 (too many requests) at example.org after 2 requests"
    assert (api["requests"], api["records"], api["new"]) == (2, 5, 5) and len(held(tmp_path)) == 5


def test_a_refused_key_is_a_recorded_failure_that_does_not_show_the_key(tmp_path, fake_http):
    refused = requests.Response()
    refused.status_code = 403
    fake_http.answer = lambda url, params: requests.HTTPError(f"403 Client Error: Forbidden for url: {url}", response=refused)
    api = run(tmp_path, "--no-feed", "--google")[fc.API_NAME]
    assert api["ok"] is False and "refused the request (HTTP 403)" in api["error"] and KEY not in json.dumps(api)
    assert len(fake_http.calls) == 1 and not (tmp_path / "ledger" / "claims").exists()


def test_one_site_failing_does_not_stop_the_others(tmp_path, fake_http):
    fake_http.answer = lambda url, params: (requests.HTTPError("503 for host/path") if params["reviewPublisherSiteFilter"] == "example.org"
                                            else api_pages(url, params))
    api = run(tmp_path, "--no-feed", "--google")[fc.API_NAME]
    assert api["ok"] is True and api["site_errors"] == {"example.org": "HTTP 503"} and api["records"] == 1


def test_page_cap_and_request_budget_are_kept(tmp_path, fake_http):
    fake_http.answer = lambda url, params: FakeResponse({
        "claims": [{"text": f"Claim {len(fake_http.calls)}", "claimReview": [{"url": f"https://example.org/checks/n{len(fake_http.calls)}",
                                                                            "reviewDate": "2024-01-01", "textualRating": "False"}]}],
        "nextPageToken": f"T{len(fake_http.calls)}"})
    api = run(tmp_path, "--no-feed", "--google", "--max-pages", "3", "--request-budget", "100")[fc.API_NAME]
    assert api["requests"] == 9 and api["page_cap_reached"] == ["example.org", "factcheck.example", "wire.example"] and api["stopped"] == ""
    fake_http.calls.clear()
    api = run(tmp_path / "b", "--no-feed", "--google", "--max-pages", "50", "--request-budget", "7")[fc.API_NAME]
    assert api["requests"] == 7 and api["stopped"] == "request budget of 7 used up at example.org" and api["records"] == 7


# ---------------------------------------------------------------- the shrink guard and broken feeds

def small_feed(tmp_path, n: int) -> Path:
    doc = json.loads(FEED.read_text(encoding="utf-8"))
    doc["dataFeedElement"] = doc["dataFeedElement"][:n]
    path = tmp_path / f"feed-first-{n}.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_a_feed_that_shrank_is_refused_and_the_ledger_is_left_as_it_was(tmp_path):
    first = run(tmp_path)[fc.FEED_NAME]
    files = {p.name: p.read_bytes() for p in (tmp_path / "ledger" / "claims").glob("*.jsonl")}
    entry = run(tmp_path, feed=small_feed(tmp_path, 8))[fc.FEED_NAME]       # 5 usable records where 25 were held
    assert entry["ok"] is False and "SourceShrank" in entry["error"] and "keeping what we had" in entry["error"]
    assert entry["last_success"] == first["last_success"] and entry["records"] == 25      # the report still shows the last good run
    assert {p.name: p.read_bytes() for p in (tmp_path / "ledger" / "claims").glob("*.jsonl")} == files
    seen = json.loads((tmp_path / "ledger" / "debug" / "claimreview_unparsed.json").read_text(encoding="utf-8"))["datacommons-feed"]["seen"]
    assert seen["records"] == 5 and seen["entries"] == 8                    # what the refused run saw is still on record


def test_limit_is_not_treated_as_the_feed_shrinking(tmp_path):
    run(tmp_path)
    entry = run(tmp_path, "--limit", "3")[fc.FEED_NAME]
    assert entry["ok"] is True and (entry["records"], entry["new"], entry["held"]) == (3, 0, 25)


def test_a_feed_that_grew_or_shrank_a_little_is_accepted(tmp_path):
    run(tmp_path, feed=small_feed(tmp_path, 34))
    n = len(held(tmp_path))
    assert n >= 20
    assert run(tmp_path)[fc.FEED_NAME]["ok"] is True and len(held(tmp_path)) == 25
    entry = run(tmp_path, feed=small_feed(tmp_path, 34))[fc.FEED_NAME]
    assert entry["ok"] is True and entry["held"] == 25                      # nothing is ever removed from the ledger


@pytest.mark.parametrize("damage", ["cut short", "not json", "empty"])
def test_a_broken_feed_file_is_a_recorded_failure_and_nothing_is_merged(tmp_path, damage):
    bad = tmp_path / "bad.json"
    bad.write_bytes({"cut short": FEED.read_bytes()[:9000], "not json": b"<html>Service unavailable</html>", "empty": b""}[damage])
    entry = run(tmp_path, feed=bad)[fc.FEED_NAME]
    assert entry["ok"] is False and entry["error"].startswith("FeedUnreadable: the feed is not complete, valid JSON")
    assert "nothing was merged" in entry["error"] and not (tmp_path / "ledger" / "claims").exists()
    assert (tmp_path / "ledger" / "debug" / "claimreview_unparsed.json").exists()


# ---------------------------------------------------------------- downloading

def feed_reply(blocks, **headers):
    return FakeResponse(blocks=blocks, headers=headers)


def test_the_feed_is_downloaded_in_pieces_to_a_temporary_file_and_removed(tmp_path, fake_http, monkeypatch, capsys):
    monkeypatch.setattr(fc.tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(fc, "PROGRESS_EVERY", 4000)
    data = FEED.read_bytes()
    blocks = [data[i:i + 1500] for i in range(0, len(data), 1500)]
    fake_http.answer = lambda url, params: feed_reply(blocks, **{"Content-Length": str(len(data)), "Last-Modified": "Thu, 24 Dec 2026 01:25:34 GMT"})
    entry = run(tmp_path, feed=None)[fc.FEED_NAME]
    assert entry["ok"] is True and entry["records"] == 25
    assert entry["source"] == {"url": fc.FEED_URL, "bytes": len(data), "last_modified": "Thu, 24 Dec 2026 01:25:34 GMT"}
    (call,) = fake_http.calls
    assert call["url"] == fc.FEED_URL and call["robots"] is False and call["stream"] is True
    assert fake_http.made[0].s.stream is False                              # the session is put back as it was
    assert list((tmp_path / "tmp").iterdir()) == []                         # the temporary copy is gone
    progress = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[feed] downloaded")]
    assert len(progress) == len(data) // 4000


def test_a_download_that_stops_early_is_tried_again_then_reported(tmp_path, fake_http):
    data = FEED.read_bytes()
    replies = [feed_reply([data[:5000]], **{"Content-Length": str(len(data))}), requests.ConnectionError("reset"),
               feed_reply([data], **{"Content-Length": str(len(data))})]
    fake_http.answer = lambda url, params: replies.pop(0)
    assert run(tmp_path, feed=None)[fc.FEED_NAME]["records"] == 25 and len(fake_http.calls) == 3

    fake_http.calls.clear()
    fake_http.answer = lambda url, params: feed_reply([data[:5000]], **{"Content-Length": str(len(data))})
    entry = run(tmp_path / "b", feed=None)[fc.FEED_NAME]
    assert entry["ok"] is False and "download stopped early: 5000 of" in entry["error"] and len(fake_http.calls) == 3


def test_a_missing_feed_is_not_asked_for_again_and_again(tmp_path, fake_http):
    gone = requests.Response()
    gone.status_code = 404
    fake_http.answer = lambda url, params: requests.HTTPError("404 Client Error: Not Found", response=gone)
    entry = run(tmp_path, "--feed-url", "https://storage.googleapis.com/datacommons-feeds/moved.json", feed=None)[fc.FEED_NAME]
    assert entry["ok"] is False and "404" in entry["error"] and len(fake_http.calls) == 1
    assert fake_http.calls[0]["url"].endswith("/moved.json")


# ---------------------------------------------------------------- size limits of what is written

def test_the_report_entry_is_trimmed_to_about_six_kilobytes():
    info = {"records": 1, "key_paths": {f"some.long.key.path.number.{i}:text": i for i in range(40)},
            "unmapped_labels": {f"A label that is not on the scale, number {i}": i for i in range(40)},
            "unlisted_sites": {f"site-number-{i}.example": i for i in range(300)},
            "oddities": {f"an oddity with a long description, number {i}": i for i in range(300)}}
    out = fc.fit(info)
    assert fc._size(out) <= fc.INFO_LIMIT and out["trimmed"] is True
    assert len(out["key_paths"]) == 40 and len(out["unmapped_labels"]) == 40     # the lists that matter most go last
    assert fc.fit({"records": 2, "skipped": {"a": 1}})["trimmed"] is False


def test_the_debug_file_never_passes_thirty_kilobytes_or_twenty_samples(tmp_path, fake_http):
    huge = "x" * 3000
    entries = [{"@type": "DataFeedItem", "item": [{"@type": "ClaimReview", "claimReviewed": huge, "note": huge, f"reason{i % 9}": [huge] * 30,
                                                   "datePublished": ["bad"] * (i % 3), "url": [None, f"ftp://example.org/{i}", ""][i % 3],
                                                   **{f"k{j}": {"deep": {"deeper": {"deepest": [huge, huge]}}} for j in range(40)}}]}
               for i in range(60)] + [f"stray {i} {huge}" for i in range(20)] + list(range(20)) + [{"no": "item", "pad": huge}] * 20
    flood = tmp_path / "flood.json"
    flood.write_text(json.dumps({"dataFeedElement": entries}), encoding="utf-8")
    fake_http.answer = lambda url, params: FakeResponse({"claims": [huge, 5, None, {"text": huge}, {"text": huge, "claimReview": [7, huge]}] * 20})
    sources = run(tmp_path, "--google", feed=flood)
    path = tmp_path / "ledger" / "debug" / "claimreview_unparsed.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    n_feed, n_api = len(doc["datacommons-feed"]["samples"]), len(doc["google-factcheck-api"]["samples"])
    assert path.stat().st_size <= 30000 and 1 <= n_feed <= 16 and 1 <= n_api <= 4
    assert max(len(s) for s in json.dumps(doc).split('"') if s) <= 200       # every string was cut short
    assert sources[fc.FEED_NAME]["unparsed_samples"] == n_feed and sources[fc.API_NAME]["unparsed_samples"] == n_api
    assert all(fc._size(e) <= fc.INFO_LIMIT + 300 for e in sources.values())


# ---------------------------------------------------------------- a large feed is read as a stream

def write_big_feed(path: Path, n: int) -> dict:
    """A generated feed of n entries, about 1,200 bytes each, with a known mix. Gives back the tallies it must produce."""
    filler = "Background wording that only pads the record out so the file is large. " * 6
    with open(path, "w", encoding="utf-8") as out:
        out.write('{"@context": "http://schema.org", "@type": "DataFeed", "dateModified": "2026-12-20T00:00:00Z", "dataFeedElement": [\n')
        for i in range(n):
            kind = i % 100          # 0: kept; 1: item is null; 2: listed site, in French; 3: listed site, dated 2014; else unlisted
            site = "example.org" if kind in (0, 2, 3) else f"publisher{i % 150}.example"
            review = {"@context": "http://schema.org", "@type": "ClaimReview",
                      "author": {"@type": "Organization", "name": f"Publisher {i % 150}", "url": f"https://{site}/"},
                      "claimReviewed": f"Generated claim number {i} about a budget figure.",
                      "datePublished": "2014-05-05" if kind == 3 else f"20{16 + i % 10}-0{1 + i % 9}-1{i % 10}",
                      "itemReviewed": {"@type": "Claim", "author": {"@type": "Person", "name": f"Speaker {i % 500}"},
                                       "datePublished": "2014-05-01" if kind == 3 else "2016-02-02",
                                       "appearance": [{"@type": "CreativeWork", "url": f"https://{site}/a/{i}"}]},
                      "reviewRating": {"@type": "Rating", "alternateName": ["False", "True", "Unclear", "Half True"][(i // 100) % 4],
                                       "ratingValue": 1 + i % 5, "bestRating": 5, "worstRating": 1},
                      "description": filler, "url": f"https://{site}/checks/{i}"}
            if kind == 2:
                review["inLanguage"] = "fr"
            entry = {"@type": "DataFeedItem", "dateCreated": "2020-01-01T00:00:00+00:00", "url": f"https://{site}/checks/{i}",
                     "item": None if kind == 1 else [review]}
            out.write(("" if i == 0 else ",\n") + json.dumps(entry))
        out.write("\n]}\n")
    hundredth = n // 100
    return {"entries": n, "reviews": n - hundredth, "records": hundredth,
            "skipped": {"site is not in checkers.yml": n - 4 * hundredth, "feed entry has no item (null)": hundredth,
                        "not in English": hundredth, "dated before 2016": hundredth},
            "item_shapes": {"list of 1": n - hundredth, "null": hundredth},
            "by_checker": {"Example Fact Check": hundredth}}


# Run the command line in a process of its own and report the most memory that process ever held
# (VmHWM: the kernel's high-water mark for this process, counted from when it started).
MEASURE = """
import json, re, sys
sys.path.insert(0, sys.argv[1])
import factchecks
def high_water_kb():
    return int(re.search(r"VmHWM:\\s+(\\d+) kB", open("/proc/self/status").read())[1])
base = high_water_kb()
code = factchecks.main(sys.argv[2:])
print("MEASURED " + json.dumps({"code": code, "base_kb": base, "peak_kb": high_water_kb()}))
"""


def test_a_thirty_megabyte_feed_is_read_as_a_stream_with_exact_tallies(tmp_path):
    if not Path("/proc/self/status").exists():
        pytest.skip("needs Linux's /proc to measure memory")
    big = tmp_path / "big.json"
    want = write_big_feed(big, 26000)
    size = big.stat().st_size
    assert size > 30 * 1000 * 1000
    done = subprocess.run([sys.executable, "-c", MEASURE, str(ROOT / "pipeline"), "--feed-file", str(big), "--ledger", str(tmp_path / "ledger"),
                           "--report", str(tmp_path / "status.json"), "--checkers", str(FIX / "checkers.yml"), "--all-claimants"],
                          capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    measured = json.loads(done.stdout.rsplit("MEASURED ", 1)[1])
    grew_mb = (measured["peak_kb"] - measured["base_kb"]) / 1024
    # Reading the file whole would need its 31 MB at the very least, and several times that once parsed.
    assert measured["code"] == 0 and grew_mb < 15, f"memory grew by {grew_mb:.1f} MB while reading a {size / 1e6:.0f} MB feed"
    assert measured["peak_kb"] / 1024 < 120, "the whole process, Python and libraries included, stays far below 1 GB"

    entry = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))["sources"][fc.FEED_NAME]
    assert entry["ok"] is True and entry["trimmed"] is False
    for part, value in want.items():
        assert entry[part] == value, part
    assert entry["top_keys"]["dataFeedElement"] == "list of 26000" and entry["source"]["bytes"] == size
    assert entry["ratings"] == {"false": 65, "mixed": 65, "true": 65, "unrated": 65}
    assert entry["unmapped_labels"] == {"Unclear": 65} and len(entry["key_paths"]) <= 40
    assert entry["key_paths"]["claimReviewed:text"] == 25740 and entry["key_paths"]["inLanguage:text"] == 260
    assert len(entry["unlisted_sites"]) == 12 and fc._size(entry) <= fc.INFO_LIMIT + 300
    assert len(ledger_store.load_claims(tmp_path / "ledger")) == 260

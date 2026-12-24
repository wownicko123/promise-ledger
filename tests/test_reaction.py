"""Tests for pipeline/reaction.py, with no network.

    PL_FAKE_SENTIMENT=1 python -m pytest tests/test_reaction.py -q
    python tests/test_reaction.py --dry-run [folder]     # one whole run against the fixtures, into a temporary ledger

Every answer a source could give is served by `Net` below, in the shapes the services document (see the
research note A5). All of the content is invented: every post, comment, handle, token and key contains the
word "invented", and no person here exists. That one word is also how the tests prove that nothing a source
sent can reach the ledger, the run report or the log: the word must not appear in any of them.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import sys
import urllib.parse
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))

import common  # noqa: E402
import reaction as R  # noqa: E402

TODAY = dt.date(2026, 12, 24)
DAY = "2026-12-23"                       # the whole UTC day a default run reads
PDS = "invented.us-east.host.bsky.network"
TOKEN = "invented-access-token"
YT_KEY = "invented-youtube-key"

POS = "Invented post {i}: I think the plan is good and I love the idea"
NEU = "Invented post {i}: the minister spoke about the plan in the house today"
NEG = "Invented post {i}: I think the plan is bad and I hate the idea"


# ---------------------------------------------------------------- fixture answers, in the documented shapes

def post(i, text, when, langs=("en",), labels=(), author=None):
    """One post view as app.bsky.feed.searchPosts returns it."""
    a = i if author is None else author
    record = {"$type": "app.bsky.feed.post", "text": text, "createdAt": when}
    if langs is not None:
        record["langs"] = list(langs)
    return {"uri": f"at://did:plc:invented{a}/app.bsky.feed.post/3kinvented{i}", "cid": f"bafyinvented{i}",
            "author": {"did": f"did:plc:invented{a}", "handle": f"invented-handle-{a}.example", "displayName": f"Invented Person {a}",
                       "labels": [{"src": "did:plc:inventedlabeller", "val": v} for v in labels]},
            "record": record, "replyCount": 0, "repostCount": 0, "likeCount": 1, "quoteCount": 0, "bookmarkCount": 0,
            "indexedAt": when, "labels": []}


def mix(day, hour, pos, neu, neg, start=0):
    """`pos` positive, `neu` neutral and `neg` negative invented posts inside one six-hour window."""
    when = f"{day}T{hour:02d}:30:00.000Z"
    texts = [POS] * pos + [NEU] * neu + [NEG] * neg
    return [post(start + k, t.format(i=start + k), when) for k, t in enumerate(texts)]


def comment(i, text, when, video="AAAAAAAAAAA", author=None):
    """One comment thread as commentThreads.list returns it."""
    a = i if author is None else author
    return {"kind": "youtube#commentThread", "id": f"inventedthread{i}",
            "snippet": {"videoId": video, "canReply": True, "totalReplyCount": 0, "isPublic": True,
                        "topLevelComment": {"kind": "youtube#comment", "id": f"inventedcomment{i}", "snippet": {
                            "videoId": video, "textDisplay": text, "textOriginal": text, "authorDisplayName": f"Invented Viewer {a}",
                            "authorChannelId": {"value": f"UCinvented{a}"}, "likeCount": 0, "publishedAt": when, "updatedAt": when}}}}


def remarks(day, n, tone="good", start=0, hour=10):
    return [comment(start + k, f"This invented comment {start + k} says the answer was {tone} and I think it was clear",
                    f"{day}T{hour:02d}:00:{k % 60:02d}Z") for k in range(n)]


class Call:
    def __init__(self, method, url, headers, body):
        u = urllib.parse.urlsplit(url)
        self.method, self.url, self.host, self.path = method, url, u.netloc, u.path
        self.query = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        self.headers, self.body = dict(headers or {}), body


class Net:
    """Stands in for the internet. Any request to a host it does not know fails the test."""

    def __init__(self):
        self.calls: list[Call] = []
        self.posts: dict = {}        # (query, since) -> list of pages, each a list of posts
        self.comments: dict = {}     # video id -> list of pages, each a list of comment threads
        self.views: dict = {}        # article title -> [(timestamp, views)]
        self.titles: dict = {}       # Wikidata id -> English article title
        self.always_cursor = True    # the real search hands back a cursor even to callers who may not use it
        self.script: dict = {}       # host -> function(call) giving (status, body) or None to carry on as normal

    def set_posts(self, name, day, by_hour: dict):
        for hour, posts in by_hour.items():
            pages = posts if posts and isinstance(posts[0], list) else [posts]
            self.posts[(f'"{name}"', f"{day}T{hour:02d}:00:00Z")] = pages

    def hits(self, host, path_part=""):
        return [c for c in self.calls if c.host == host and path_part in c.path]

    def handle(self, method, url, headers=None, body=None):
        call = Call(method, url, headers, body)
        self.calls.append(call)
        status, data = None, None
        if call.host in self.script:
            answer = self.script[call.host](call)
            if answer is not None:
                status, data = answer
        if status is None:
            if call.host == "bsky.social" and call.path.endswith("createSession"):
                status, data = 200, {"accessJwt": TOKEN, "refreshJwt": "invented-refresh-token", "handle": "owner.invented.example",
                                     "did": "did:plc:inventedowner", "didDoc": {"service": [
                                         {"id": "#atproto_pds", "type": "AtprotoPersonalDataServer", "serviceEndpoint": f"https://{PDS}"}]}}
            elif call.host in ("api.bsky.app", PDS):
                status, data = self._bluesky(call)
            elif call.host == "youtube.googleapis.com":
                status, data = self._youtube(call)
            elif call.host == "wikimedia.org":
                status, data = self._wikimedia(call)
            elif call.host == "www.wikidata.org":
                status, data = 200, {"entities": {q: {"type": "item", "id": q, "sitelinks": {"enwiki": {"site": "enwiki", "title": self.titles[q], "badges": []}} if q in self.titles else {}}
                                                  for q in call.query["ids"].split("|")}, "success": 1}
            else:
                raise AssertionError(f"a test made a request to a host that is not a fixture: {call.host}{call.path}")
        r = requests.Response()
        r.status_code, r.url, r.encoding = status, url, "utf-8"
        r._content = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
        r.headers["Content-Type"] = "application/json"
        return r

    def _bluesky(self, call):
        q, signed = call.query, call.headers.get("Authorization") == f"Bearer {TOKEN}"
        if call.host == PDS and not signed:
            return 401, {"error": "AuthMissing", "message": "invented refusal"}
        if "cursor" in q and not signed:                          # as A5 saw: paging without a login is refused
            return 400, {"error": "InvalidRequest", "message": "invented refusal"}
        pages = self.posts.get((q["q"], q["since"]), [[]])
        i = int(q.get("cursor", 0))
        out = {"posts": pages[i] if i < len(pages) else [], "hitsTotal": sum(len(p) for p in pages)}
        if self.always_cursor or i + 1 < len(pages):
            out["cursor"] = str(i + 1)
        return 200, out

    def _youtube(self, call):
        if call.query.get("key") != YT_KEY:
            return 400, {"error": {"code": 400, "message": "invented message", "errors": [{"reason": "badRequest", "message": "invented"}]}}
        pages = self.comments.get(call.query["videoId"], [[]])
        i = int(call.query.get("pageToken", 0))
        out = {"kind": "youtube#commentThreadListResponse", "pageInfo": {"totalResults": len(pages[i]), "resultsPerPage": 100}, "items": pages[i]}
        if i + 1 < len(pages):
            out["nextPageToken"] = str(i + 1)
        return 200, out

    def _wikimedia(self, call):
        parts = call.path.split("/")
        title = urllib.parse.unquote(parts[9]).replace("_", " ")
        if title not in self.views:
            return 404, {"type": "https://mediawiki.org/wiki/HyperSwitch/errors/not_found", "title": "Not found.", "detail": "invented detail"}
        return 200, {"items": [{"project": "en.wikipedia", "article": parts[9], "granularity": "daily", "timestamp": stamp,
                                "access": "all-access", "agent": "user", "views": v} for stamp, v in self.views[title]]}


class FakeSession:
    def __init__(self, net, headers):
        self.net, self.headers = net, dict(headers)

    def get(self, url, headers=None, timeout=None):
        return self.net.handle("GET", url, headers)

    def post(self, url, json=None, headers=None, timeout=None):
        return self.net.handle("POST", url, headers, json)


# ---------------------------------------------------------------- an invented roster, config and ledger

def person(pid, name, country, body, current=True, wikipedia="", roles=None):
    return {"id": pid, "name": name, "sort": name, "country": country, "level": "national", "body": body, "current": current,
            "roles": roles or [], "ids": {"wikipedia": wikipedia} if wikipedia else {}, "links": [], "aliases": []}


PEOPLE = [
    person("us:T000001", "Testa Alderwick", "US", "President", wikipedia="Testa Alderwick"),
    person("us:T000002", "Testo Bramhall", "US", "Vice President", wikipedia="Testo Bramhall (politician)"),
    person("us:T000003", "Testo Dunmore", "US", "US Senate", wikipedia="Testo Dunmore"),
    person("us:T000004", "Mark Green", "US", "US House"),
    person("us:T000005", "Cher", "US", "US House"),
    person("uk:90001", "Testa Corriedale", "UK", "House of Commons",
           roles=[{"body": "UK Government", "title": "Prime Minister", "start": "2026-07-20", "end": ""}]),
    person("uk:90002", "Testa Elmstead", "UK", "House of Commons"),
    person("uk:90003", "Testa Corriedale", "UK", "House of Lords"),          # the same name as the Prime Minister
]
GOVERNMENTS = [
    {"key": "us-old", "country": "US", "leader": "Testo Dunmore", "start": "2021-01-20", "end": "2025-01-20"},
    {"key": "us-now", "country": "US", "leader": "Testa Alderwick", "start": "2025-01-20", "end": ""},
    {"key": "uk-now", "country": "UK", "leader": "Testa Corriedale", "start": "2026-07-20", "end": ""},
]
INDEX = {"cols": ["name", "id", "promises", "claims", "current"],            # deliberately not in the usual order
         "rows": [["Testo Dunmore", "us:T000003", 1, 5, 1], ["Mark Green", "us:T000004", 0, 9, 1],
                  ["Testa Elmstead", "uk:90002", 0, 0, 1], ["Cher", "us:T000005", 0, 3, 1]]}
BASE_CONFIG = {"tracked": {"common_words": ["mark", "green"]}, "sources": {}}


class World:
    def __init__(self, tmp: Path, monkeypatch=None):
        self.tmp, self.net = Path(tmp), Net()
        self.ledger, self.cfg_dir, self.data = self.tmp / "ledger", self.tmp / "config", self.tmp / "data"
        self.report_path = self.data / "status.json"
        common.write_jsonl(self.ledger / "people" / "us-federal.jsonl", [p for p in PEOPLE if p["country"] == "US"])
        common.write_jsonl(self.ledger / "people" / "uk-commons.jsonl", [p for p in PEOPLE if p["country"] == "UK"])
        common.write_json(self.data / "people" / "index.json", INDEX)
        self.cfg_dir.mkdir(parents=True)
        (self.cfg_dir / "governments.yml").write_text(json.dumps(GOVERNMENTS), encoding="utf-8")   # JSON is YAML
        self.config(copy.deepcopy(BASE_CONFIG))
        self.asked: list[tuple] = []                              # (delay, budget) each source asked its client for

        def fake_http(delay, budget):
            self.asked.append((delay, budget))
            http = common.Http(min_delay=0, timeout=5, budget=budget)
            http.s = FakeSession(self.net, http.s.headers)
            return http
        if monkeypatch is None:
            R.make_http, common.time.sleep, R.starting_at = fake_http, (lambda s: None), (lambda day, names: 0)
        else:
            monkeypatch.setattr(R, "make_http", fake_http)
            monkeypatch.setattr(R, "starting_at", lambda day, names: 0)       # a fixed order, so the tests can say who comes first
            monkeypatch.setattr(common.time, "sleep", lambda s: None)

    def config(self, cfg: dict):
        self.cfg = cfg
        (self.cfg_dir / "reaction.yml").write_text(json.dumps(cfg), encoding="utf-8")

    def set(self, path: str, value):
        node = self.cfg
        *parents, last = path.split(".")
        for k in parents:
            node = node.setdefault(k, {})
        node[last] = value
        self.config(self.cfg)

    def interview(self, iv_id, date, url, speakers=()):
        common.write_json(self.ledger / "interviews" / f"{iv_id}.json", {
            "id": iv_id, "title": "A test interview", "date": date, "outlet": "Test outlet", "source_url": url,
            "speakers": [{"name": "x", "person_id": s} for s in speakers], "statements": []})

    def run(self, today=TODAY, days=1, max_names=None, env=None):
        env = {"PL_FAKE_SENTIMENT": "1", **(env or {})}
        return R.run(self.ledger, days=days, max_names=max_names, today=today, config=self.cfg_dir / "reaction.yml",
                     data_dir=self.data, report_path=self.report_path, env=env)

    @property
    def out(self) -> dict:
        return json.loads((self.ledger / "reaction.json").read_text(encoding="utf-8"))

    @property
    def status(self) -> dict:
        return json.loads(self.report_path.read_text(encoding="utf-8"))["sources"]

    def entry(self, key, source=R.BLUESKY, section="people"):
        return next(e for e in self.out[section][key] if e["source"] == source)


@pytest.fixture(autouse=True)
def _fake_model(monkeypatch):
    monkeypatch.setenv("PL_FAKE_SENTIMENT", "1")
    monkeypatch.delenv("PL_CONTACT", raising=False)


@pytest.fixture
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


A, B, C, D = "us:T000001", "us:T000002", "uk:90001", "us:T000003"
YT_ENV = {"YOUTUBE_API_KEY": YT_KEY, "YOUTUBE_DERIVED_METRICS_ACCEPTED": "yes"}


def nothing_invented(w, capsys):
    """No post, comment, handle, token or key from a fixture is in the ledger, the run report or the log."""
    printed = capsys.readouterr()
    for name, text in (("reaction.json", (w.ledger / "reaction.json").read_text(encoding="utf-8")),
                       ("status.json", w.report_path.read_text(encoding="utf-8")), ("the log", printed.out + printed.err)):
        low = text.lower()
        for word in ("invented", "did:plc", "at://", "bafy", "bearer"):
            assert word not in low, f"{word!r} from a fixture reached {name}"
    assert sorted(p.name for p in w.ledger.iterdir()) == ["people", "reaction.json"] or (w.ledger / "interviews").exists()


# ================================================================ who is tracked

def test_tracked_office_holders_then_most_linked(w):
    cfg = R.load_config(w.cfg_dir / "reaction.yml")
    people = R.load_people(w.ledger)
    tracked, note = R.choose_tracked(cfg, people, [], w.cfg_dir, w.data, TODAY)
    # President and Prime Minister from governments.yml (the PM, not the peer of the same name), the Vice President,
    # then the most-linked person. "Mark Green" is two common words and "Cher" is one word: both are left out.
    assert [(t.id, t.why) for t in tracked] == [(A, "office"), (C, "office"), (B, "office"), (D, "most-linked")]
    assert tracked[0].phrase == "Testa Alderwick" and tracked[1].article == "" and tracked[2].article == "Testo Bramhall (politician)"
    assert note["left_out"] == {"name made of common words": 1, "one-word name": 1}
    assert R.choose_tracked(cfg, people, [], w.cfg_dir, w.data, TODAY, max_names=2)[0][-1].id == C


def test_tracked_extra_deny_allow_phrase_and_interview_speakers(w):
    w.set("tracked.extra", ["uk:90002", "Mark Green", "Nobody Atall", "Testa Corriedale"])
    w.set("tracked.deny", [D, "Testo Bramhall"])
    w.set("tracked.allow", ["us:T000004"])
    w.set("tracked.phrases", {A: 'T. "Alderwick" @x'})
    cfg = R.load_config(w.cfg_dir / "reaction.yml")
    ivs = [{"id": "iv_a", "date": "2026-12-01", "video": "", "speakers": ["us:T000005", D]},
           {"id": "iv_b", "date": "2026-10-01", "video": "", "speakers": ["uk:90003"]}]              # too long ago
    tracked, note = R.choose_tracked(cfg, R.load_people(w.ledger), ivs, w.cfg_dir, w.data, TODAY)
    assert [t.id for t in tracked] == [A, C, "uk:90002", "us:T000004"]
    assert tracked[0].phrase == "T. Alderwick x"                  # quotes and @ can never reach a query
    assert note["not_matched"] == ["Nobody Atall", "Testa Corriedale"]      # a name two people share is not guessed
    assert note["left_out"] == {"denied in config": 2, "one-word name": 1}


def test_the_search_phrase_is_the_name_people_write(w):
    cfg = R.load_config(w.cfg_dir / "reaction.yml")
    cfg["tracked"]["phrases"] = {"us:P1": "Test Phrase"}

    def phrase(name, title="", aliases=(), pid="us:X1"):
        return R.phrase_for({"id": pid, "name": name, "ids": {"wikipedia": title} if title else {}, "aliases": list(aliases)}, cfg)
    assert phrase("Charles E. Testwick", "Chuck Testwick") == "Chuck Testwick"
    assert phrase("Mark E. Testwick", "Mark Testwick (Ohio politician)") == "Mark Testwick"
    assert phrase("Robert P. Testwick, Jr.", "Bob Testwick Jr.") == "Bob Testwick"
    assert phrase("Robert F. Testwick Jr.", "Robert F. Testwick Jr.") == "Robert F. Testwick Jr."      # the initial tells him from his father
    assert phrase("Kamala D. Testwick") == "Kamala Testwick" and phrase("J. Testo Bramwell") == "J. Testo Bramwell" and phrase("Joe Testwick, III") == "Joe Testwick"
    assert phrase("Testa Alderwick", "List of senators from Ohio") == "Testa Alderwick"                 # a title that is not the person's name
    assert phrase("Lord Testwick of Foy", aliases=["Lord Testwick of Foy and Hartle", "Peter Testwick"]) == "Peter Testwick"
    assert phrase("Baroness Testwick") == "Baroness Testwick"                                           # no plain name on the record
    assert phrase("José Testó", "José Testó") == "José Testó" and phrase("Beto O’Testo", "Beto O'Testo") == "Beto O'Testo"
    assert phrase("Charles E. Testwick", "Chuck Testwick", pid="us:P1") == "Test Phrase"


def test_a_changed_phrase_starts_the_series_again(w):
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 12, 14, 16)})
    w.run(max_names=1)
    assert w.entry(A)["n"] == 42
    w.set("tracked.phrases", {A: "President Alderwick"})
    d2 = "2026-12-24"
    w.net.set_posts("President Alderwick", d2, {0: mix(d2, 0, 11, 11, 11)})
    w.run(max_names=1, today=dt.date(2026, 12, 25))
    e = w.entry(A)
    assert (e["query"], e["n"], e["from"]) == ('"President Alderwick"', 33, d2)
    assert w.status["reaction: totals file"]["notes"] == ["1 series started again because the search phrase changed"]


def test_config_cannot_lift_a_limit(w):
    w.config({"keep_days": 99999, "min_sample": 1, "min_day": 1, "max_classified_per_run": 10 ** 9, "tracked": {"max_names": 5000},
              "sources": {"bluesky": {"max_requests": 10 ** 6, "sample_per_name_day": 9999, "limit": 500, "delay_seconds": 0, "windows_per_day": 5,
                                      "signed_in_pages": 99},
                          "youtube": {"max_requests": 10 ** 6, "pages_per_video": 50, "max_videos": 999, "retention_months": 120, "enabled": "yes"},
                          "wikipedia": {"max_requests": 10 ** 6}}})
    c = R.load_config(w.cfg_dir / "reaction.yml")
    b, y = c["sources"]["bluesky"], c["sources"]["youtube"]
    assert (c["keep_days"], c["min_sample"], c["min_day"], c["max_classified_per_run"], c["tracked"]["max_names"]) == (400, 30, 10, 65000, 200)
    assert (b["max_requests"], b["sample_per_name_day"], b["limit"], b["delay_seconds"], b["windows_per_day"], b["signed_in_pages"]) == (800, 200, 100, 1.0, 4, 5)
    assert (y["max_requests"], y["pages_per_video"], y["max_videos"], y["retention_months"], y["enabled"]) == (250, 5, 50, 36, False)
    assert c["sources"]["wikipedia"]["max_requests"] == 200
    real = R.load_config(R.CONFIG / "reaction.yml")              # the shipped file carries A5's numbers
    assert (real["min_sample"], real["min_day"], real["keep_days"]) == (30, 10, 400)
    b = real["sources"]["bluesky"]                               # every tracked name and twenty interview days fit in one run's requests
    assert b["max_requests"] == 800 >= (real["tracked"]["max_names"] + 20) * b["windows_per_day"] and real["sources"]["youtube"]["max_requests"] == 250


# ================================================================ Bluesky: windows, paging, count and discard

def test_bluesky_windows_and_no_paging_without_a_login(w, capsys):
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 5, 4, 3), 6: mix(DAY, 6, 3, 4, 5, 100), 12: mix(DAY, 12, 2, 3, 4, 200), 18: mix(DAY, 18, 2, 3, 4, 300)})
    w.run(max_names=1)
    calls = w.net.hits("api.bsky.app")
    assert len(calls) == 4 and all(c.path == "/xrpc/app.bsky.feed.searchPosts" for c in calls)
    assert [(c.query["since"], c.query["until"]) for c in calls] == [
        ("2026-12-23T00:00:00Z", "2026-12-23T06:00:00Z"), ("2026-12-23T06:00:00Z", "2026-12-23T12:00:00Z"),
        ("2026-12-23T12:00:00Z", "2026-12-23T18:00:00Z"), ("2026-12-23T18:00:00Z", "2026-12-24T00:00:00Z")]
    for c in calls:
        assert {k: v for k, v in c.query.items() if k not in ("since", "until")} == {"q": '"Testa Alderwick"', "lang": "en", "sort": "latest", "limit": "100"}
        assert "Authorization" not in c.headers and "cursor" not in c.query      # a cursor came back each time and was not used
    assert not w.net.hits("bsky.social") and w.asked[0] == (1.0, 800)            # one request a second, 800 a run
    e = w.entry(A)
    assert e == {"source": "Bluesky", "query": '"Testa Alderwick"', "n": 42, "from": DAY, "to": DAY, "days": [[DAY, 12, 14, 16]]}
    assert w.out["volume"][A] == {"Bluesky": [[DAY, 42, 42]]}
    s = w.status["reaction: Bluesky"]
    assert s["ok"] and s["signed_in"] == "no" and s["requests"] == 4 and s["http"] == {"200": 4} and s["classified"] == 42 and s["gaps"] == 0
    nothing_invented(w, capsys)


def test_bluesky_signed_in_pages_through_the_account_host(w, capsys):
    w.net.always_cursor = False
    w.net.set_posts("Testa Alderwick", DAY, {0: [mix(DAY, 0, 10, 0, 0), mix(DAY, 1, 0, 10, 0, 50), mix(DAY, 2, 0, 0, 10, 100), mix(DAY, 3, 9, 0, 0, 150)],
                                             6: mix(DAY, 6, 0, 5, 0, 200)})
    w.run(max_names=1, env={"BLUESKY_HANDLE": "owner.invented.example", "BLUESKY_APP_PASSWORD": "invented-app-password"})
    login = w.net.hits("bsky.social")
    assert len(login) == 1 and login[0].method == "POST" and login[0].path == "/xrpc/com.atproto.server.createSession"
    assert login[0].body == {"identifier": "owner.invented.example", "password": "invented-app-password"}
    assert not w.net.hits("api.bsky.app")                         # the public host does not take credentials
    calls = w.net.hits(PDS)
    assert all(c.headers.get("Authorization") == f"Bearer {TOKEN}" for c in calls)
    assert [c.query.get("cursor") for c in calls] == [None, "1", "2", None, None, None]      # three pages at most per window
    assert w.entry(A)["days"] == [[DAY, 10, 15, 10]] and w.out["volume"][A]["Bluesky"] == [[DAY, 35, 44]]
    assert w.status["reaction: Bluesky"]["signed_in"] == "yes"
    nothing_invented(w, capsys)


def test_bluesky_signed_in_falls_back_when_login_or_token_is_refused(w):
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 12, 12, 12)})
    w.net.script["bsky.social"] = lambda call: (401, {"error": "AuthenticationRequired", "message": "invented"})
    w.run(max_names=1, env={"BLUESKY_HANDLE": "owner.invented.example", "BLUESKY_APP_PASSWORD": "invented-app-password"})
    assert len(w.net.hits("api.bsky.app")) == 4 and w.status["reaction: Bluesky"]["signed_in"].startswith("no: sign-in failed (HTTP 401)")
    del w.net.script["bsky.social"]
    w.net.script[PDS] = lambda call: (401, {"error": "ExpiredToken", "message": "invented"})
    w.run(max_names=1, env={"BLUESKY_HANDLE": "owner.invented.example", "BLUESKY_APP_PASSWORD": "invented-app-password"})
    s = w.status["reaction: Bluesky"]
    assert s["ok"] and "searched without a login" in s["signed_in"] and w.entry(A)["n"] == 36
    assert s["counts"]["error_code_ExpiredToken"] == 1 and s["http"]["401"] == 1      # the service's error code is kept, its message is not
    # A sign-in answer naming a host that is not Bluesky's never gets the token.
    api = R.Api(R.make_http(0, 5))
    w.net.script["bsky.social"] = lambda call: (200, {"accessJwt": TOKEN, "didDoc": {"service": [{"id": "#atproto_pds", "serviceEndpoint": "https://evil.example"}]}})
    assert R.bluesky_sign_in(api, "h", "p")[0] == "https://bsky.social"


def test_bluesky_reads_only_what_it_should(w, capsys):
    t = f"{DAY}T01:00:00Z"
    keep = mix(DAY, 0, 40, 0, 0)
    odd = [
        post(900, "Billet inventé (invented) en français sur le plan", t, langs=("fr",)),
        post(901, POS.format(i=901), t, labels=(R.BSKY_OPT_OUT,)),                 # the account asked not to be shown logged-out
        post(902, POS.format(i=902), "2026-12-20T01:00:00Z"),                      # dated outside the day asked for
        post(903, POS.format(i=0) + " https://invented.example/x", t),             # a copy of post 0 with a link added
        post(904, NEG.format(i=904), t, author=1),                                 # a second post by the author of post 1
        post(905, "", t), post(906, NEG.format(i=906), "not a time"), {"uri": "at://invented", "author": {}},
        post(907, "This invented post has no language tag but it is plainly bad and I hate it", t, langs=None),
        post(908, "Dit invented bericht is niet in het Engels en heeft geen taal", t, langs=None),
    ]
    w.net.set_posts("Testa Alderwick", DAY, {0: keep + odd})
    w.run(max_names=1)
    assert w.entry(A)["days"] == [[DAY, 40, 0, 1]]              # the 40 plain posts, and the one with no language tag that reads as English
    n = w.status["reaction: Bluesky"]["counts"]
    assert n == {"missing_created": 1, "missing_langs": 2, "missing_record": 1, "missing_text": 1, "posts_received": 50, "skipped_duplicate_text": 1,
                 "skipped_not_english": 2, "skipped_opted_out": 1, "skipped_outside_day": 1, "skipped_same_author": 1}
    nothing_invented(w, capsys)


def test_bluesky_samples_at_most_200_posts_per_name_per_day(w):
    w.net.set_posts("Testa Alderwick", DAY, {h: mix(DAY, h, 40, 30, 30, h * 100) for h in (0, 6, 12, 18)})
    w.run(max_names=1)
    e = w.entry(A)
    assert e["n"] == 200 and sum(e["days"][0][1:]) == 200 and w.out["volume"][A]["Bluesky"] == [[DAY, 200, 400]]
    first = e["days"]
    w.run(max_names=1)
    assert w.entry(A)["days"] == first                            # the same sample when the day is fetched again


# ================================================================ merging, minimum samples, retention

def test_a_day_fetched_again_is_replaced_never_added(w):
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 12, 14, 16)})
    w.run(max_names=1)
    w.run(max_names=1)
    assert w.entry(A)["n"] == 42 and w.entry(A)["days"] == [[DAY, 12, 14, 16]]
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 20, 10, 5)})           # the source now gives a different answer
    w.run(max_names=1)
    assert w.entry(A)["n"] == 35 and w.entry(A)["days"] == [[DAY, 20, 10, 5]]
    w.net.set_posts("Testa Alderwick", "2026-12-24", {6: mix("2026-12-24", 6, 1, 30, 1)})
    w.run(max_names=1, today=dt.date(2026, 12, 25))
    e = w.entry(A)
    assert (e["n"], e["from"], e["to"]) == (67, DAY, "2026-12-24") and e["days"] == [[DAY, 20, 10, 5], ["2026-12-24", 1, 30, 1]]
    assert w.out["volume"][A]["Bluesky"] == [[DAY, 35, 35], ["2026-12-24", 32, 32]]
    w.run(max_names=1, today=dt.date(2026, 12, 25), days=2)                        # both days again in one run
    assert w.entry(A) == e


def test_minimum_sample_rules(w):
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 4, 4, 4)})             # 12 posts: too few for a figure
    w.net.set_posts("Testa Corriedale", DAY, {0: mix(DAY, 0, 3, 3, 3)})            # 9 posts: too few even to keep the day by tone
    w.run(max_names=2)
    assert w.entry(A) == {"source": "Bluesky", "query": '"Testa Alderwick"', "n": 12, "from": DAY, "to": DAY, "days": [], "too_few": True}
    assert w.entry(C)["too_few"] is True and w.entry(C)["n"] == 9
    assert w.out["min_sample"] == 30 and w.out["volume"][A]["Bluesky"] == [[DAY, 12, 12]]
    d2, d3 = "2026-12-24", "2026-12-25"
    w.net.set_posts("Testa Alderwick", d2, {0: mix(d2, 0, 10, 5, 5)})              # 12 + 20 chartable posts: over the line
    w.net.set_posts("Testa Corriedale", d2, {0: mix(d2, 0, 9, 0, 0)})
    w.run(max_names=2, today=dt.date(2026, 12, 25))
    e = w.entry(A)
    assert "too_few" not in e and e["n"] == 32 and e["days"] == [[d2, 10, 5, 5]]   # the emptied day stays emptied; the total is kept
    w.net.set_posts("Testa Alderwick", d3, {0: mix(d3, 0, 2, 2, 1)})               # a thin day for someone who is charted
    for d in (d3, "2026-12-26"):
        w.net.set_posts("Testa Corriedale", d, {0: mix(d, 0, 9, 0, 0)})
        w.run(max_names=2, today=dt.date.fromisoformat(d) + dt.timedelta(days=1))
    e = w.entry(A)
    assert e["n"] == 37 and e["days"] == [[d2, 10, 5, 5]] and [d3, 5, 5] in w.out["volume"][A]["Bluesky"]
    c = w.entry(C)                                                                 # 36 posts in all, never 10 on one day
    assert c["n"] == 36 and c["days"] == [] and c["too_few"] is True
    assert w.status["reaction: totals file"]["rules_applied"]["too_few"] == 1


def test_retention_400_days_and_the_youtube_cap(w, monkeypatch):
    def old(days_ago):
        return (TODAY - dt.timedelta(days=days_ago)).isoformat()
    doc = {"model": "m", "updated": "2026-12-01T00:00:00Z", "min_sample": 30, "caveat": R.CAVEAT,
           "people": {A: [{"source": "Bluesky", "query": '"Testa Alderwick"', "n": 120, "from": old(1200), "to": old(399),
                           "days": [[old(1200), 40, 0, 0], [old(401), 40, 0, 0], [old(399), 40, 0, 0]]}]},
           "interviews": {"iv_aaaaaaaaaaaa": [{"source": "YouTube comments", "n": 120, "from": old(1200), "to": old(399),
                                              "days": [[old(1200), 0, 40, 0], [old(1000), 0, 40, 0], [old(399), 0, 40, 0]]}]},
           "attention": {A: {"source": "Wikipedia pageviews", "article": "Testa Alderwick", "days": [[old(500), 7], [old(10), 9]]}}}
    common.write_json(w.ledger / "reaction.json", doc)             # an older file with no volume block is still understood
    w.set("sources.bluesky.enabled", False)
    w.set("sources.wikipedia.enabled", False)
    w.run()
    assert w.entry(A)["days"] == [[old(399), 40, 0, 0]] and w.entry(A)["n"] == 40
    assert w.entry("iv_aaaaaaaaaaaa", R.YOUTUBE, "interviews")["days"] == [[old(399), 0, 40, 0]]
    assert w.out["attention"][A]["days"] == [[old(10), 9]]
    # YouTube's own cap of 36 months still holds if the general limit is ever made longer.
    common.write_json(w.ledger / "reaction.json", doc)
    monkeypatch.setitem(R.CEILING, "keep_days", 5000)
    w.set("keep_days", 5000)
    w.run()
    assert [d[0] for d in w.entry(A)["days"]] == [old(1200), old(401), old(399)]
    assert [d[0] for d in w.entry("iv_aaaaaaaaaaaa", R.YOUTUBE, "interviews")["days"]] == [old(1000), old(399)]
    assert R.months_back(TODAY, 36) == dt.date(2023, 12, 24) and R.months_back(dt.date(2028, 2, 29), 36) == dt.date(2025, 2, 28)


# ================================================================ Bluesky: the two days of an interview

IV = "iv_aaaaaaaaaaaa"


def asked_for(w, name):
    """The windows asked for about one name, as (day, hour) in the order they were asked."""
    return [(c.query["since"][:10], int(c.query["since"][11:13])) for c in w.net.hits("api.bsky.app") if c.query["q"] == f'"{name}"']


def test_the_two_days_of_an_interview_are_read_once_and_kept(w, capsys):
    w.interview(IV, "2026-11-10", "https://hansard.example/x", speakers=["uk:90002"])
    w.net.set_posts("Testa Elmstead", "2026-11-10", {12: mix("2026-11-10", 12, 5, 10, 15)})
    w.net.set_posts("Testa Elmstead", "2026-11-11", {6: mix("2026-11-11", 6, 2, 8, 10, start=100)})
    w.run()
    e = w.entry(IV, section="interviews")
    assert e == {"source": "Bluesky", "query": '"Testa Elmstead"', "n": 50, "from": "2026-11-10", "to": "2026-11-11",
                 "days": [["2026-11-10", 5, 10, 15], ["2026-11-11", 2, 8, 10]]}
    assert asked_for(w, "Testa Elmstead") == [(d, h) for d in ("2026-11-10", "2026-11-11") for h in (0, 6, 12, 18)]
    assert w.net.hits("api.bsky.app")[0].query["q"] == '"Testa Elmstead"'          # interviews come first: they are read only once
    s = w.status["reaction: Bluesky"]
    assert (s["interview_days_due"], s["interview_days_stored"], s["gaps"]) == (2, 2, 0)
    assert "uk:90002" not in w.out["people"]                       # an interview of six weeks ago does not make its speaker a tracked name
    nothing_invented(w, capsys)
    before = len(w.net.calls)
    w.run(today=dt.date(2026, 12, 25))
    assert not [c for c in w.net.calls[before:] if c.host == "api.bsky.app" and c.query["q"] == '"Testa Elmstead"']
    assert w.entry(IV, section="interviews") == e and w.status["reaction: Bluesky"]["interview_days_due"] == 0
    w.run(today=dt.date(2029, 1, 1))                               # older than the limit on daily totals: an interview's days stay
    assert w.entry(IV, section="interviews") == e


def test_an_interview_of_yesterday_gets_its_second_day_tomorrow_and_no_day_is_asked_for_twice(w):
    w.interview(IV, DAY, "https://hansard.example/x", speakers=[C])                # the Prime Minister, who is tracked anyway
    w.net.set_posts("Testa Corriedale", DAY, {0: mix(DAY, 0, 10, 10, 11)})
    w.run()
    assert asked_for(w, "Testa Corriedale") == [(DAY, h) for h in (0, 6, 12, 18)]                       # once for both uses
    assert w.entry(IV, section="interviews")["days"] == w.entry(C)["days"] == [[DAY, 10, 10, 11]]
    w.net.set_posts("Testa Corriedale", "2026-12-24", {0: mix("2026-12-24", 0, 0, 0, 12)})
    w.run(today=dt.date(2026, 12, 25))
    assert w.entry(IV, section="interviews")["days"] == [[DAY, 10, 10, 11], ["2026-12-24", 0, 0, 12]]
    assert len(asked_for(w, "Testa Corriedale")) == 8
    # An interview added later, on days the person's own totals already hold: they are copied, and nothing is asked for.
    w.interview("iv_bbbbbbbbbbbb", DAY, "https://hansard.example/y", speakers=[C])
    w.run(today=dt.date(2026, 12, 25))
    assert w.entry("iv_bbbbbbbbbbbb", section="interviews") == w.entry(IV, section="interviews")
    assert len(asked_for(w, "Testa Corriedale")) == 8


def test_interviews_that_cannot_be_searched_for_are_left_alone(w):
    w.interview("iv_cccccccccccc", "2024-02-05", "https://hansard.example/a", speakers=["uk:90002"])   # before the network opened to everyone
    w.interview("iv_dddddddddddd", "2026-12-01", "https://hansard.example/b", speakers=["us:T000005"])   # a one-word name
    w.interview("iv_eeeeeeeeeeee", "2026-12-01", "https://hansard.example/c", speakers=[])               # nobody on the roster
    w.interview("iv_ffffffffffff", "2026-12-24", "https://hansard.example/d", speakers=["uk:90002"])     # today: the day is not over
    w.run()
    assert w.out["interviews"] == {} and w.status["reaction: Bluesky"]["interview_days_due"] == 0
    for k in range(5):
        w.interview(f"iv_{k:012d}", f"2026-10-0{k + 1}", "https://hansard.example/e", speakers=["uk:90002"])
    w.set("sources.bluesky.interviews_per_run", 2)
    w.run()
    assert sorted(w.out["interviews"]) == ["iv_000000000003", "iv_000000000004"]    # the newest two; the others on later runs
    w.run()
    assert sorted(w.out["interviews"]) == [f"iv_{k:012d}" for k in (1, 2, 3, 4)]
    w.config({"sources": {"bluesky": {"interviews_per_run": 9999, "interview_days_after": 99, "interviews_from": "soon"}}})
    b = R.load_config(w.cfg_dir / "reaction.yml")["sources"]["bluesky"]
    assert (b["interviews_per_run"], b["interview_days_after"], b["interviews_from"]) == (40, 3, "2024-02-06")


# ================================================================ YouTube: the double gate, quota, per-video counts

def test_youtube_double_gate(w):
    cfg = R.load_config(w.cfg_dir / "reaction.yml")
    assert "no YOUTUBE_API_KEY" in R.youtube_gate(cfg, {})
    assert "no YOUTUBE_API_KEY" in R.youtube_gate(cfg, {"YOUTUBE_DERIVED_METRICS_ACCEPTED": "yes"})
    for value in ("", "no", "1", "maybe"):
        assert "YOUTUBE_DERIVED_METRICS_ACCEPTED" in R.youtube_gate(cfg, {"YOUTUBE_API_KEY": YT_KEY, "YOUTUBE_DERIVED_METRICS_ACCEPTED": value})
    for value in ("yes", "YES", " yes ", "true"):
        assert R.youtube_gate(cfg, {"YOUTUBE_API_KEY": YT_KEY, "YOUTUBE_DERIVED_METRICS_ACCEPTED": value}) == ""
    w.interview("iv_aaaaaaaaaaaa", "2026-12-20", "https://www.youtube.com/watch?v=AAAAAAAAAAA")
    w.net.comments["AAAAAAAAAAA"] = [remarks(DAY, 40)]
    for env in ({}, {"YOUTUBE_API_KEY": YT_KEY}, {"YOUTUBE_DERIVED_METRICS_ACCEPTED": "yes"}):
        w.run(max_names=1, env=env)
        s = w.status["reaction: YouTube comments"]
        assert s["skipped"] is True and s["ok"] is False and not w.net.hits("youtube.googleapis.com") and w.out["interviews"] == {}
    assert "YOUTUBE_API_KEY" in w.status["reaction: YouTube comments"]["error"]    # a missing key is "skipped", with the reason
    w.run(max_names=1, env=YT_ENV)
    assert w.status["reaction: YouTube comments"]["ok"] is True and w.status["reaction: YouTube comments"]["skipped"] is False
    assert w.entry("iv_aaaaaaaaaaaa", R.YOUTUBE, "interviews")["n"] == 40


def test_youtube_request_shape_schedule_and_counts(w, capsys):
    w.interview("iv_aaaaaaaaaaaa", "2026-12-20", "https://www.youtube.com/watch?v=AAAAAAAAAAA", speakers=["uk:90002"])
    w.interview("iv_bbbbbbbbbbbb", "2026-10-01", "https://youtu.be/BBBBBBBBBBB")          # 84 days old: no longer read
    w.interview("iv_cccccccccccc", "2026-12-03", "https://www.youtube.com/live/CCCCCCCCCCC")   # 21 days: its weekly day
    w.interview("iv_dddddddddddd", "2026-12-04", "https://www.youtube.com/watch?v=DDDDDDDDDDD")   # 20 days: not today
    w.interview("iv_eeeeeeeeeeee", "2026-12-22", "https://example.org/interview")          # not a YouTube video
    d1, d2 = "2026-12-21", "2026-12-22"
    extra = [comment(700, "Ce commentaire invented est en français et il est très bon", f"{d2}T09:00:00Z"),
             comment(701, "ok invented", f"{d2}T09:00:01Z"),                               # too short to tell the language
             comment(702, "This invented comment says the answer was bad and I think it was poor", f"{d2}T09:00:02Z", author=0),   # same author, same day
             comment(703, "This invented comment was posted today so it is good to leave it", "2026-12-24T01:00:00Z")]
    w.net.comments["AAAAAAAAAAA"] = [remarks(d2, 20, "good") + extra, remarks(d1, 15, "bad", 100) + remarks(d1, 5, "fine", 200)]
    w.net.comments["CCCCCCCCCCC"] = [remarks(DAY, 3, "good", 300)]
    w.run(env=YT_ENV)
    calls = w.net.hits("youtube.googleapis.com")
    assert [(c.query["videoId"], c.query.get("pageToken")) for c in calls] == [("AAAAAAAAAAA", None), ("AAAAAAAAAAA", "1"), ("CCCCCCCCCCC", None)]
    assert all(c.path == "/youtube/v3/commentThreads" and {k: c.query[k] for k in ("part", "maxResults", "order", "textFormat", "key")}
               == {"part": "snippet", "maxResults": "100", "order": "time", "textFormat": "plainText", "key": YT_KEY} for c in calls)
    e = w.entry("iv_aaaaaaaaaaaa", R.YOUTUBE, "interviews")
    assert e == {"source": "YouTube comments", "n": 40, "from": d1, "to": d2, "days": [[d1, 0, 5, 15], [d2, 20, 0, 0]]}     # per video, no query
    assert w.entry("iv_cccccccccccc", R.YOUTUBE, "interviews") == {"source": "YouTube comments", "n": 3, "from": DAY, "to": DAY, "days": [], "too_few": True}
    assert w.out["volume"]["iv_aaaaaaaaaaaa"] == {"Bluesky": [["2026-12-20", 0, 0], ["2026-12-21", 0, 0]],
                                                  "YouTube comments": [[d1, 20, None], [d2, 20, None]]}
    s = w.status["reaction: YouTube comments"]
    assert (s["due_today"], s["videos_stored"], s["requests"], s["classified"]) == (2, 2, 3, 43)
    assert s["counts"]["skipped_not_english_or_too_short_to_tell"] == 2 and s["counts"]["skipped_duplicate_or_same_author"] == 1
    assert "uk:90002" in w.out["people"] or "uk:90002" in w.out["volume"]          # a recent interview's speaker is tracked on Bluesky
    nothing_invented(w, capsys)


def test_youtube_page_limit_cut_day_and_removed_comments(w):
    w.interview("iv_aaaaaaaaaaaa", "2026-12-20", "https://www.youtube.com/watch?v=AAAAAAAAAAA")
    d1, d2 = "2026-12-21", "2026-12-22"
    w.set("sources.youtube.pages_per_video", 2)
    w.net.comments["AAAAAAAAAAA"] = [remarks(d2, 30), remarks(d1, 12, "bad", 100), remarks("2026-12-20", 40, "bad", 200)]
    w.run(env=YT_ENV)
    assert len(w.net.hits("youtube.googleapis.com")) == 2          # the third page was never asked for
    assert w.out["volume"]["iv_aaaaaaaaaaaa"]["YouTube comments"] == [[d1, 12, None], [d2, 30, None]]
    # Next day the page limit cuts the older day short (3 of its comments): the larger sample already stored is kept.
    w.net.comments["AAAAAAAAAAA"] = [remarks(DAY, 25, "fine", 300), remarks(d2, 30) + remarks(d1, 3, "bad", 100), remarks(d1, 9, "bad", 103)]
    w.run(env=YT_ENV, today=dt.date(2026, 12, 25))
    assert w.out["volume"]["iv_aaaaaaaaaaaa"]["YouTube comments"] == [[d1, 12, None], [d2, 30, None], [DAY, 25, None]]
    # The whole list is read and one day's comments have gone: that day stops being counted.
    w.set("sources.youtube.pages_per_video", 5)
    w.net.comments["AAAAAAAAAAA"] = [remarks(DAY, 25, "fine", 300), remarks(d1, 12, "bad", 100)]
    w.run(env=YT_ENV, today=dt.date(2026, 12, 25))
    assert w.out["volume"]["iv_aaaaaaaaaaaa"]["YouTube comments"] == [[d1, 12, None], [DAY, 25, None]]
    assert w.entry("iv_aaaaaaaaaaaa", R.YOUTUBE, "interviews")["n"] == 37


def test_youtube_errors_one_video_does_not_stop_the_next_but_a_quota_error_stops_the_source(w, capsys):
    w.interview("iv_aaaaaaaaaaaa", "2026-12-22", "https://www.youtube.com/watch?v=AAAAAAAAAAA")
    w.interview("iv_cccccccccccc", "2026-12-20", "https://www.youtube.com/watch?v=CCCCCCCCCCC")
    w.net.comments["CCCCCCCCCCC"] = [remarks(DAY, 31)]
    disabled = {"error": {"code": 403, "message": "invented message", "errors": [{"reason": "commentsDisabled", "message": "invented"}]}}
    w.net.script["youtube.googleapis.com"] = lambda c: (403, disabled) if c.query["videoId"] == "AAAAAAAAAAA" else None
    w.run(env=YT_ENV, max_names=1)
    s = w.status["reaction: YouTube comments"]
    assert s["ok"] and s["videos_stored"] == 1 and s["videos_skipped"] == 1 and s["counts"]["http_403_commentsDisabled"] == 1
    assert w.entry("iv_cccccccccccc", R.YOUTUBE, "interviews")["n"] == 31
    quota = {"error": {"code": 403, "message": "invented message", "errors": [{"reason": "quotaExceeded"}]}}
    w.net.script["youtube.googleapis.com"] = lambda c: (403, quota)
    before = len(w.net.hits("youtube.googleapis.com"))
    w.run(env=YT_ENV, max_names=1)
    s = w.status["reaction: YouTube comments"]
    assert s["ok"] is False and "HTTP 403 quotaExceeded" in s["error"] and len(w.net.hits("youtube.googleapis.com")) == before + 1
    assert w.entry("iv_cccccccccccc", R.YOUTUBE, "interviews")["n"] == 31          # what was stored stays
    nothing_invented(w, capsys)


# ================================================================ Wikipedia pageviews

def test_wikipedia_pageviews(w, capsys):
    w.set("sources.bluesky.enabled", False)
    w.net.views["Testa Alderwick"] = [("2026122200", 500), ("2026122300", 650), ("2026122400", 5), ("bad", 1)]
    w.net.views["Testo Bramhall (politician)"] = [("20261223", 70)]
    w.run(max_names=3)
    calls = w.net.hits("wikimedia.org")
    assert [c.path for c in calls] == [
        "/api/rest_v1/metrics/pageviews/per-article/en.wikipedia.org/all-access/user/Testa_Alderwick/daily/20261124/20261223",
        "/api/rest_v1/metrics/pageviews/per-article/en.wikipedia.org/all-access/user/Testo_Bramhall_%28politician%29/daily/20261124/20261223"]
    assert w.out["attention"] == {A: {"source": "Wikipedia pageviews", "article": "Testa Alderwick", "days": [["2026-12-22", 500], ["2026-12-23", 650]]},
                                  B: {"source": "Wikipedia pageviews", "article": "Testo Bramhall (politician)", "days": [[DAY, 70]]}}
    s = w.status["reaction: Wikipedia pageviews"]
    assert s["ok"] and s["no_article_title_on_record"] == 1 and s["asked"] == 2 and s["counts"] == {"rows_not_understood": 2}   # the PM has no title: never guessed
    assert "could not confirm" in s["note"] and s["contact_in_user_agent"] is False
    assert w.status["reaction: Bluesky"]["skipped"] is True and w.status["reaction: tone model"]["skipped"] is True
    w.net.views["Testa Alderwick"] = [("2026122300", 700), ("2026122400", 800)]
    w.run(max_names=1, today=dt.date(2026, 12, 25))
    assert w.out["attention"][A]["days"] == [["2026-12-22", 500], ["2026-12-23", 700], ["2026-12-24", 800]]
    nothing_invented(w, capsys)


def test_a_missing_article_title_is_looked_up_by_wikidata_id(w, capsys):
    w.set("sources.bluesky.enabled", False)
    rows = [{**p, "ids": {"wikidata": "Q77"}} if p["id"] == C else p for p in PEOPLE if p["country"] == "UK"]
    common.write_jsonl(w.ledger / "people" / "uk-commons.jsonl", rows)
    w.net.titles["Q77"] = "Testa Corriedale (British politician)"
    w.net.views.update({"Testa Alderwick": [("2026122300", 650)], "Testa Corriedale (British politician)": [("2026122300", 90)]})
    w.run(max_names=2)
    assert [(c.host, c.query.get("ids")) for c in w.net.calls][0] == ("www.wikidata.org", "Q77")
    assert w.out["attention"][C] == {"source": "Wikipedia pageviews", "article": "Testa Corriedale (British politician)", "days": [[DAY, 90]]}
    s = w.status["reaction: Wikipedia pageviews"]
    assert (s["titles_from_wikidata"], s["no_article_title_on_record"], s["requests"]) == (1, 0, 3)
    # Wikidata not answering: the title used last time still holds. No English article: no series, and nothing is guessed.
    w.net.script["www.wikidata.org"] = lambda call: (503, {"error": "invented"})
    w.net.views["Testa Corriedale (British politician)"] = [("2026122400", 95)]
    w.run(max_names=2, today=dt.date(2026, 12, 25))
    assert w.out["attention"][C]["days"] == [[DAY, 90], ["2026-12-24", 95]] and w.status["reaction: Wikipedia pageviews"]["counts"] == {"wikidata_calls_failed": 1}
    w.net.script.clear()
    w.net.titles.clear()
    (w.ledger / "reaction.json").unlink()
    w.run(max_names=2)
    assert C not in w.out["attention"] and w.status["reaction: Wikipedia pageviews"]["no_article_title_on_record"] == 1
    nothing_invented(w, capsys)


def test_wikipedia_every_call_not_found_is_reported(w):
    w.set("sources.bluesky.enabled", False)
    w.run(max_names=3)
    s = w.status["reaction: Wikipedia pageviews"]
    assert s["ok"] is False and "answered 404" in s["error"] and s["http"] == {"404": 2} and w.out["attention"] == {}


# ================================================================ failures are recorded and stop nothing else

def test_bluesky_429_stops_the_source_leaves_a_gap_and_the_rest_carries_on(w, capsys):
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 12, 14, 16)})
    w.net.views["Testa Alderwick"] = [("2026122300", 650)]
    w.net.script["api.bsky.app"] = lambda c: (429, {"error": "RateLimitExceeded", "message": "invented"}) if "Corriedale" in c.query["q"] else None
    w.run()
    s = w.status["reaction: Bluesky"]
    assert s["ok"] is False and "HTTP 429" in s["error"] and s["stopped"].startswith("HTTP 429")
    assert (s["name_days_stored"], s["gaps"], s["http"]) == (1, 3, {"200": 4, "429": 1})      # one call met the 429; nothing was asked after it
    assert w.entry(A)["n"] == 42 and C not in w.out["people"] and C not in w.out["volume"]    # a gap, not a zero
    assert w.status["reaction: Wikipedia pageviews"]["ok"] is True and w.out["attention"][A]["days"] == [[DAY, 650]]
    assert w.status["reaction: totals file"]["ok"] is True
    nothing_invented(w, capsys)


def test_unexpected_shapes_and_server_errors_are_recorded(w, capsys):
    w.net.set_posts("Testo Bramhall", DAY, {0: mix(DAY, 0, 10, 10, 10)})
    answers = {"Alderwick": (200, {"posts": "invented nonsense"}), "Corriedale": (200, b"<html>invented page</html>"), "Dunmore": (500, {"error": "Invented"})}
    w.net.script["api.bsky.app"] = lambda c: next((v for k, v in answers.items() if k in c.query["q"]), None)
    w.net.script["wikimedia.org"] = lambda c: (200, {"items": "invented"}) if "Alderwick" in c.path else (500, {})
    w.run()
    s = w.status["reaction: Bluesky"]
    assert s["ok"] is True and s["gaps"] == 3 and s["name_days_stored"] == 1 and s["counts"]["unexpected_shape"] == 1
    assert s["http"] == {"200": 6, "500": 1} and w.entry(B)["n"] == 30 and set(w.out["people"]) == {B}
    k = w.status["reaction: Wikipedia pageviews"]
    assert k["ok"] is False and k["counts"] == {"failed": 2, "unexpected_shape": 1} and "three calls in a row failed" in k["error"]
    nothing_invented(w, capsys)


def test_three_failures_in_a_row_stop_bluesky(w):
    w.net.script["api.bsky.app"] = lambda c: (503, {})
    w.run()
    s = w.status["reaction: Bluesky"]
    assert s["ok"] is False and "three name-days in a row failed" in s["error"] and s["requests"] == 3 and s["gaps"] == 4
    assert w.out["people"] == {} and w.status["reaction: totals file"]["ok"] is True


def test_a_source_that_blows_up_is_recorded_and_the_others_still_run(w, monkeypatch):
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 12, 14, 16)})

    def boom(*args, **kw):
        raise RuntimeError("an unexpected error")
    monkeypatch.setattr(R, "fetch_wikipedia", boom)
    w.run(max_names=1)
    assert w.status["reaction: Wikipedia pageviews"]["ok"] is False and "RuntimeError" in w.status["reaction: Wikipedia pageviews"]["error"]
    assert w.status["reaction: Bluesky"]["ok"] is True and w.entry(A)["n"] == 42


def test_no_model_means_no_posts_are_read(w, monkeypatch):
    def broken(env=None):
        raise RuntimeError("model download failed")
    monkeypatch.setattr(R, "load_classifier", broken)
    w.net.views["Testa Alderwick"] = [("2026122300", 650)]
    w.run(max_names=1, env=YT_ENV)
    assert w.status["reaction: tone model"]["ok"] is False
    assert w.status["reaction: Bluesky"]["skipped"] and w.status["reaction: YouTube comments"]["skipped"]
    assert not w.net.hits("api.bsky.app") and not w.net.hits("youtube.googleapis.com") and w.out["attention"][A]


def test_an_unreadable_totals_file_is_left_alone_and_nothing_is_fetched(w):
    (w.ledger / "reaction.json").write_text("{not json", encoding="utf-8")
    w.run()
    assert (w.ledger / "reaction.json").read_text(encoding="utf-8") == "{not json" and w.net.calls == []
    assert w.status["reaction: totals file"]["ok"] is False and w.status["reaction: Bluesky"]["skipped"] is True


# ================================================================ the hard rules

def good_doc(w):
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 12, 14, 16)})
    w.net.views["Testa Alderwick"] = [("2026122300", 650)]
    w.run(max_names=1)
    cfg = R.load_config(w.cfg_dir / "reaction.yml")
    people = R.load_people(w.ledger)
    R.assert_totals_only(w.out, people, cfg)
    return w.out, people, cfg


def test_only_documented_totals_can_be_written(w):
    doc, people, cfg = good_doc(w)
    assert set(doc) == {"model", "updated", "min_sample", "caveat", "people", "interviews", "attention", "volume"}

    def bad(change):
        d = copy.deepcopy(doc)
        change(d)
        with pytest.raises(AssertionError):
            R.assert_totals_only(d, people, cfg)
    e = lambda d: d["people"][A][0]  # noqa: E731
    bad(lambda d: d.update(posts=[]))
    bad(lambda d: e(d).update(text="an invented post"))
    bad(lambda d: e(d).update(query='"@invented-handle-1.example"'))
    bad(lambda d: e(d).update(query='"Somebody Else"'))                            # not the roster's phrase for this person
    bad(lambda d: e(d).update(source="Invented network"))
    bad(lambda d: e(d)["days"][0].append("an invented post"))
    bad(lambda d: e(d)["days"].append([DAY, 1, 1, 1]))
    bad(lambda d: e(d).update(days=[[DAY, 3, 3, 3]]))                              # a day too small to keep by tone
    bad(lambda d: e(d).update(n=41.5))
    bad(lambda d: e(d).update(too_few=True))                                       # too_few with days still there
    bad(lambda d: d["people"].update({"did:plc:invented1": d["people"][A]}))
    bad(lambda d: d["volume"][A]["Bluesky"][0].append("x"))
    bad(lambda d: d["attention"][A].update(article="Some Other Article"))
    bad(lambda d: d["attention"][A].update(views_by=["invented"]))
    talk = {"source": "Bluesky", "query": '"Testa Elmstead"', "n": 42, "from": DAY, "to": DAY, "days": [[DAY, 12, 14, 16]]}

    def with_talk(d, **change):
        d["interviews"][IV] = [{**talk, **change}]
        d["volume"][IV] = {d["interviews"][IV][0]["source"]: [[DAY, 42, 42]]}
    ok = copy.deepcopy(doc)
    with_talk(ok)
    R.assert_totals_only(ok, people, cfg)
    bad(lambda d: with_talk(d, query="Testa Elmstead"))                            # not a quoted name
    bad(lambda d: with_talk(d, query='"@invented-handle-1.example"'))
    bad(lambda d: with_talk(d, source="YouTube comments"))                         # comments carry no search phrase
    bad(lambda d: with_talk(d, title="invented"))
    bad(lambda d: d.update(caveat="a different caveat"))
    bad(lambda d: d.update(model="https://invented.example/model"))


def test_nothing_is_written_if_the_file_would_hold_anything_else(w, monkeypatch):
    good_doc(w)
    before = (w.ledger / "reaction.json").read_text(encoding="utf-8")
    real = R.Store.document

    def leaky(self, *args, **kw):
        doc, note = real(self, *args, **kw)
        doc["people"][A][0]["sample"] = "an invented post"
        return doc, note
    monkeypatch.setattr(R.Store, "document", leaky)
    w.run(max_names=1)
    assert (w.ledger / "reaction.json").read_text(encoding="utf-8") == before
    s = w.status["reaction: totals file"]
    assert s["ok"] is False and "AssertionError" in s["error"] and "unexpected keys ['sample']" in s["error"]


def test_request_budget_per_source(w):
    for name in ("Testa Alderwick", "Testa Corriedale", "Testo Bramhall"):
        w.net.set_posts(name, DAY, {0: mix(DAY, 0, 12, 12, 12)})
    w.net.views.update({"Testa Alderwick": [("2026122300", 1)], "Testo Bramhall (politician)": [("2026122300", 2)]})
    w.interview("iv_aaaaaaaaaaaa", "2026-12-22", "https://www.youtube.com/watch?v=AAAAAAAAAAA")
    w.interview("iv_cccccccccccc", "2026-12-21", "https://www.youtube.com/watch?v=CCCCCCCCCCC")
    w.net.comments["AAAAAAAAAAA"] = [remarks("2026-12-22", 10, start=k * 10, hour=k) for k in range(5)]
    w.net.comments["CCCCCCCCCCC"] = [remarks("2026-12-22", 10, start=500)]
    w.set("sources.bluesky.max_requests", 6)
    w.set("sources.youtube.max_requests", 3)
    w.set("sources.wikipedia.max_requests", 1)
    w.run(max_names=3, env=YT_ENV)
    assert sorted(b for _, b in w.asked) == [1, 3, 6]             # each source got its own client and its own budget
    assert len(w.net.hits("api.bsky.app")) == 4 and len(w.net.hits("youtube.googleapis.com")) == 3 and len(w.net.hits("wikimedia.org")) == 1
    s = w.status["reaction: Bluesky"]
    assert s["ok"] is False and "request budget of 6 used up" in s["error"] and s["name_days_stored"] == 1 and s["gaps"] == 2
    assert "request budget of 3 used up" in w.status["reaction: YouTube comments"]["error"] and w.out["interviews"] == {}
    assert "request budget of 1 used up" in w.status["reaction: Wikipedia pageviews"]["error"] and set(w.out["attention"]) == {A}


def test_signed_in_paging_never_eats_the_requests_other_names_need(w):
    w.net.always_cursor = False
    for name in ("Testa Alderwick", "Testa Corriedale"):
        w.net.set_posts(name, DAY, {0: [mix(DAY, 0, 12, 12, 12), mix(DAY, 1, 9, 9, 9, 100)]})
    w.set("sources.bluesky.max_requests", 9)                      # one sign-in and four windows for each of two names
    w.run(max_names=2, env={"BLUESKY_HANDLE": "owner.invented.example", "BLUESKY_APP_PASSWORD": "invented-app-password"})
    s = w.status["reaction: Bluesky"]
    assert s["ok"] and s["requests"] == 9 and s["name_days_stored"] == 2 and all("cursor" not in c.query for c in w.net.hits(PDS))


def test_per_run_cap_on_labelled_posts(w, monkeypatch):
    seen = []

    class Counting(R.FakeSentiment):
        def classify(self, texts):
            seen.append(len(texts))
            return super().classify(texts)
    monkeypatch.setattr(R, "load_classifier", lambda env=None: (Counting(), {"fake": True}))
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 12, 14, 16)})          # 42 posts
    w.net.set_posts("Testa Corriedale", DAY, {0: mix(DAY, 0, 4, 3, 3)})            # 10 more would pass a cap of 45
    w.set("max_classified_per_run", 45)
    w.run(max_names=2)
    s = w.status["reaction: Bluesky"]
    assert seen == [42] and s["ok"] is False and "cap of 45 labelled posts" in s["error"]
    assert w.entry(A)["n"] == 42 and C not in w.out["people"] and w.status["reaction: totals file"]["labelled_this_run"] == 42
    t = R.Tally(R.FakeSentiment(), 3)
    assert t.count(["good", "bad", "plain"]) == (1, 1, 1) and t.count(["good"]) is None and t.left == 0 and t.count([]) == (0, 0, 0)


# ================================================================ the classifier and its text handling

def test_fake_classifier_and_model_card_preprocessing():
    f = R.FakeSentiment()
    assert f.classify(["I love it, great", "awful and bad", "the house sat today", "good but terrible"]) == ["pos", "neg", "neu", "neu"]
    assert R.model_text("@someone look\n@other https://invented.example/x and http://y.z ok @") == "@user look @user http and http ok @"
    model, info = R.load_classifier({"PL_FAKE_SENTIMENT": "1"})
    assert isinstance(model, R.FakeSentiment) and info["fake"] is True and info["self_test"] == ["pos", "neg"]
    assert "test only" in model.name and R.LABELS == ("neg", "neu", "pos")
    assert R.MODEL_REPO == "Xenova/twitter-roberta-base-sentiment-latest" and R.MODEL_FILE == "onnx/model_quantized.onnx" and R.MODEL_REVISION


def test_a_model_whose_labels_come_back_reversed_is_refused(monkeypatch):
    class Reversed(R.FakeSentiment):
        def classify(self, texts):
            return [{"pos": "neg", "neg": "pos"}.get(x, x) for x in super().classify(texts)]
    monkeypatch.setattr(R, "FakeSentiment", Reversed)
    with pytest.raises(RuntimeError, match="failed its own check"):
        R.load_classifier({"PL_FAKE_SENTIMENT": "1"})


def test_a_classifier_error_cannot_carry_the_text_into_the_report():
    class Broken:
        def classify(self, texts):
            raise ValueError(f"could not read: {texts[0]}")
    with pytest.raises(R.Quiet) as e:
        R.Tally(Broken(), 10).count(["an invented post"])
    assert "invented" not in str(e.value) and "ValueError" in str(e.value) and e.value.__cause__ is None


def test_english_check_and_dates():
    assert R.looks_english("This invented comment says the answer was good and clear") is True
    assert R.looks_english("Ce commentaire invented est en français et il est très bon") is False
    assert R.looks_english("Тест на русском языке для проверки") is False and R.looks_english("lol ok") is None
    assert R.utc_day("2026-12-23T23:30:00.123456789-05:00") == "2026-12-24" and R.utc_day("2026-12-23T10:00:00Z") == DAY
    assert R.utc_day("yesterday") == "" and R.utc_day(None) == ""
    assert R.youtube_id("https://m.youtube.com/watch?v=abcdefghijk&t=3") == "abcdefghijk" and R.youtube_id("https://example.org/watch?v=abcdefghijk") == ""


def test_the_real_model_wrapper_on_a_tiny_local_model(tmp_path):
    """The onnxruntime and tokenizers calls, on a three-word model built here (the real weights cannot be downloaded offline)."""
    onnx = pytest.importorskip("onnx")
    pytest.importorskip("onnxruntime")
    tokenizers = pytest.importorskip("tokenizers")
    import numpy as np
    from onnx import TensorProto, helper, numpy_helper

    vocab = {"<s>": 0, "<pad>": 1, "</s>": 2, "<unk>": 3, "good": 4, "bad": 5, "@user": 6, "http": 7}
    tok = tokenizers.Tokenizer(tokenizers.models.WordLevel(vocab, unk_token="<unk>"))
    tok.normalizer = tokenizers.normalizers.Lowercase()
    tok.pre_tokenizer = tokenizers.pre_tokenizers.WhitespaceSplit()
    tok.save(str(tmp_path / "tokenizer.json"))
    table = np.zeros((len(vocab), 3), dtype=np.float32)          # columns: negative, neutral, positive
    table[3], table[4], table[5], table[6], table[7] = (0, .1, 0), (0, 0, 5), (5, 0, 0), (0, 9, 0), (0, 9, 0)
    nodes = [helper.make_node("Gather", ["table", "input_ids"], ["emb"]),
             helper.make_node("Unsqueeze", ["attention_mask", "axis2"], ["mask3"]),
             helper.make_node("Cast", ["mask3"], ["maskf"], to=TensorProto.FLOAT),
             helper.make_node("Mul", ["emb", "maskf"], ["kept"]),
             helper.make_node("ReduceSum", ["kept", "axis1"], ["logits"], keepdims=0)]
    graph = helper.make_graph(nodes, "tiny", [helper.make_tensor_value_info("input_ids", TensorProto.INT64, ["n", "l"]),
                                             helper.make_tensor_value_info("attention_mask", TensorProto.INT64, ["n", "l"])],
                              [helper.make_tensor_value_info("logits", TensorProto.FLOAT, ["n", 3])],
                              [numpy_helper.from_array(table, "table"), numpy_helper.from_array(np.array([2], dtype=np.int64), "axis2"),
                               numpy_helper.from_array(np.array([1], dtype=np.int64), "axis1")])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.save(model, str(tmp_path / "model.onnx"))

    m = R.OnnxSentiment(str(tmp_path / "model.onnx"), str(tmp_path / "tokenizer.json"), batch=4)
    texts = ["good"] * 3 + ["bad bad thing"] + ["nothing here at all really"] + ["Good one", "so BAD"] * 3 + ["good @invented https://invented.example"]
    want = ["pos"] * 3 + ["neg", "neu"] + ["pos", "neg"] * 3 + ["neu"]            # the mention and the link were masked before the model saw them
    assert m.classify(texts) == want                              # order kept across batches of mixed length
    assert m.classify(["word " * 200 + "bad"]) == ["neu"]         # cut at 128 tokens: the last word is never seen
    assert m.inputs == ["input_ids", "attention_mask"] and m.describe()["pinned"] is False and "not pinned" in m.name


# ================================================================ the command line

def test_main_exits_zero_and_writes_the_documented_file(w, capsys):
    w.net.set_posts("Testa Alderwick", DAY, {0: mix(DAY, 0, 12, 14, 16)})
    code = R.main(["--ledger", str(w.ledger), "--config", str(w.cfg_dir / "reaction.yml"), "--data", str(w.data), "--report", str(w.report_path),
                   "--today", "2026-12-24", "--days", "1", "--max-names", "1"])
    assert code == 0 and w.entry(A)["n"] == 42 and w.out["caveat"] == R.CAVEAT and w.out["model"].startswith("fake keyword model")
    assert set(w.status) == {"reaction: tone model", "reaction: Bluesky", "reaction: YouTube comments", "reaction: Wikipedia pageviews", "reaction: totals file"}
    nothing_invented(w, capsys)


# ================================================================ a whole run against the fixtures, by hand

def dry_run(folder: Path) -> None:
    w = World(folder)
    import os
    os.environ["PL_FAKE_SENTIMENT"] = "1"
    w.interview("iv_aaaaaaaaaaaa", "2026-12-20", "https://www.youtube.com/watch?v=AAAAAAAAAAA", speakers=["uk:90002"])
    for k, (name, sizes) in enumerate({"Testa Alderwick": (30, 25, 40), "Testa Corriedale": (6, 9, 8), "Testo Bramhall": (2, 1, 3),
                                       "Testo Dunmore": (0, 0, 0), "Testa Elmstead": (5, 20, 6)}.items()):
        for d in ("2026-12-22", DAY):
            w.net.set_posts(name, d, {h: mix(d, h, *sizes, start=k * 1000 + h * 10) for h in (0, 6, 12, 18)})
    w.net.comments["AAAAAAAAAAA"] = [remarks(DAY, 60, "good") + remarks("2026-12-22", 45, "bad", 100), remarks("2026-12-21", 8, "fine", 200)]
    w.net.views.update({"Testa Alderwick": [(f"202612{d:02d}00", 4000 + 37 * d) for d in range(1, 24)], "Testo Dunmore": [("2026122300", 310)]})
    env = {**YT_ENV, "PL_FAKE_SENTIMENT": "1", "BLUESKY_HANDLE": "", "BLUESKY_APP_PASSWORD": ""}
    R.run(w.ledger, days=2, today=TODAY, config=w.cfg_dir / "reaction.yml", data_dir=w.data, report_path=w.report_path, env=env)
    out = w.out
    R.assert_totals_only(out, R.load_people(w.ledger), R.load_config(w.cfg_dir / "reaction.yml"))
    text = (w.ledger / "reaction.json").read_text(encoding="utf-8") + w.report_path.read_text(encoding="utf-8")
    assert "invented" not in text.lower(), "fixture content reached the ledger or the report"
    print("\n--- ledger/reaction.json (attention days shortened) ---")
    for a in out["attention"].values():
        a["days"] = a["days"][-2:]
    print(json.dumps(out, indent=1, ensure_ascii=False))
    print("\n--- run report ---")
    for name, s in w.status.items():
        print(name, "|", "ok" if s["ok"] else "skipped" if s.get("skipped") else "FAILED", "|", s.get("error") or "",
              {k: s[k] for k in ("requests", "classified", "gaps", "http", "signed_in", "videos_stored", "asked", "with_data") if k in s})
    print(f"\nrequests made: {len(w.net.calls)}; files in the ledger: {sorted(p.name for p in w.ledger.iterdir())}")


if __name__ == "__main__":
    if "--dry-run" in sys.argv:
        import tempfile
        rest = [a for a in sys.argv[1:] if a != "--dry-run"]
        dry_run(Path(rest[0]) if rest else Path(tempfile.mkdtemp(prefix="reaction-dry-run-")))
    else:
        sys.exit(pytest.main([__file__, "-q"]))


def test_when_the_time_runs_out_what_was_read_is_kept_and_the_rest_is_a_gap(w, monkeypatch):
    for name in ("Testa Alderwick", "Testa Corriedale", "Testo Bramhall"):
        w.net.set_posts(name, DAY, {0: mix(DAY, 0, 12, 12, 12)})
    w.set("sources.bluesky.max_minutes", 1)
    looks = iter([0, 0, 61] + [200] * 50)                         # the start, the look before the first name, the look before the second
    real = common.time.monotonic
    monkeypatch.setattr(R, "time", type("Clock", (), {"monotonic": staticmethod(lambda: next(looks)), "sleep": staticmethod(lambda s: None)}))
    w.run(max_names=3)
    s = w.status["reaction: Bluesky"]
    assert s["ok"] is False and "time allowance of 1 minutes used up" in s["error"] and s["name_days_stored"] == 1 and s["gaps"] == 2
    assert w.status["reaction: totals file"]["ok"] and len(w.out["people"]) == 1       # the file is still written, with the one that was read
    assert common.time.monotonic is real


def test_each_day_starts_at_a_different_name(w, monkeypatch):
    monkeypatch.undo()                                            # the shared set-up pins the order; this test is about the order
    days = [f"2026-12-{d:02d}" for d in range(1, 15)]
    assert len({R.starting_at(d, 145) for d in days}) == 14 and all(0 <= R.starting_at(d, 145) < 145 for d in days)
    assert R.starting_at("2026-12-01", 0) == 0


def test_the_first_name_of_the_day_is_the_one_read_first(w, monkeypatch):
    monkeypatch.setattr(R, "starting_at", lambda day, names: 1)
    w.run(max_names=3)
    asked = [c.query["q"] for c in w.net.hits("api.bsky.app")]
    assert "Corriedale" in asked[0] and "Bramhall" in asked[4] and "Alderwick" in asked[8]

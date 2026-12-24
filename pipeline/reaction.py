#!/usr/bin/env python3
"""Public reaction: the tone of public posts that mention a person, kept as daily totals only.

    python pipeline/reaction.py [--ledger ledger] [--days 1] [--max-names N]

What it does, once a day:

    Bluesky             posts that mention a tracked person by full name (public search, no key needed), and for each
                        interview on the site the posts that mention its speaker on that day and the day after
    YouTube comments    comments on interviews whose source is a YouTube video (off unless the owner has both
                        set YOUTUBE_API_KEY and confirmed YouTube's derived-metrics amendment)
    Wikipedia pageviews how often the person's English Wikipedia article was read: attention, not tone

and writes ledger/reaction.json. The design, limits and wording follow the research note A5.

Rules this file keeps:
  * Totals only. A post or comment is read, labelled positive, neutral or negative on this machine, added
    to that day's count and thrown away. No text, username, handle, account id or post id is written to the
    ledger, the run report, the log or a cache. The file is checked against a fixed list of fields before
    it is written; if anything else is in it, nothing is written.
  * Reaction is shown on its own. Nothing here reads or changes a rating or an AI finding.
  * Small numbers are not stored by tone: a day with fewer than `min_day` posts has no tone row, and a
    person with fewer than `min_sample` chartable posts has no tone rows at all, only the total.
  * A day that is fetched again replaces what was stored for that day, so nothing is counted twice.
  * A source that fails leaves a gap, never a zero, and never stops the other sources. A missing key is
    reported as "skipped", not as a failure.
  * Every source has its own request budget, and one run labels at most a fixed number of posts.

Only github.com was reachable where this was written, so no source here has been called for real. Each one
therefore reports exactly what it received (HTTP status codes, counts, fields that were missing) to the run
report, and nothing it does not understand is stored. This step always exits 0: reaction is optional and
must not hold up the rest of the daily refresh.
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import hashlib
import os
import random
import re
import secrets
import sys
import time
import unicodedata
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))  # lets tests and other scripts import this file

import requests  # noqa: E402
import yaml  # noqa: E402

from common import CONFIG, DOCS_DATA, LEDGER, Http, Report, iso_date, now_iso, read_json, read_jsonl, write_json  # noqa: E402

UTC = dt.timezone.utc

# ---------------------------------------------------------------- names that appear in the data

BLUESKY = "Bluesky"
YOUTUBE = "YouTube comments"
WIKIPEDIA = "Wikipedia pageviews"
TONE_SOURCES = (BLUESKY, YOUTUBE)         # the order entries are written in

# The three-sentence caveat from A5, word for word. It is published with the totals and shown beside every chart.
CAVEAT = (
    "This shows the tone of public posts that mention this person, sorted by an automated model that often misreads "
    "sarcasm and cannot tell an attack on a politician from an attack on their critics. People who post about politics "
    "are a small and unrepresentative group, and posts can be coordinated or automated, so this is not a measure of "
    "public opinion. It is shown as reaction only and plays no part in any fact-check rating on this site."
)

# ---------------------------------------------------------------- endpoints (fixed here, never read from config)

# Bluesky post search. A5 found this host answering without a login; public.api.bsky.app did not.
BSKY_SEARCH_HOST = "https://api.bsky.app"
BSKY_SEARCH_PATH = "/xrpc/app.bsky.feed.searchPosts"
BSKY_LOGIN_URL = "https://bsky.social/xrpc/com.atproto.server.createSession"
BSKY_OPT_OUT = "!no-unauthenticated"      # the label on accounts that hide their posts from logged-out readers
YT_URL = "https://youtube.googleapis.com/youtube/v3/commentThreads"
WIKI_URL = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia.org/all-access/user/"
            "{article}/daily/{start}/{end}")
WIKIDATA_URL = "https://www.wikidata.org/w/api.php"        # the English article's title for a person whose record has a Wikidata id and no title

# ---------------------------------------------------------------- the tone model

MODEL_ID = "cardiffnlp/twitter-roberta-base-sentiment-latest"   # CC BY 4.0, credit Cardiff NLP
MODEL_REPO = "Xenova/twitter-roberta-base-sentiment-latest"     # the same model as ONNX files
MODEL_FILE = "onnx/model_quantized.onnx"                        # the int8 file, about 120 MiB
TOKENIZER_FILE = "tokenizer.json"
# The commit of MODEL_REPO to download, pinned so the weights can never change unseen. The run report shows
# the commit in use under "reaction: tone model".
MODEL_REVISION = "f3ec4d0925f90c3ca7ee7814f52d6ee7cf180445"   # the commit the first live run downloaded (24 December 2026)
MAX_TOKENS = 128
LABELS = ("neg", "neu", "pos")            # the model's output order: 0 negative, 1 neutral, 2 positive

# ---------------------------------------------------------------- limits the config cannot lift (A5, "Sampling limits")

CEILING = {
    "max_names": 200,                     # tracked people
    "classified": 65000,                  # labelled in one run: 200 names x 200 posts, plus 50 videos x 500 comments
    "bluesky_requests": 800,              # 200 names x 4 windows
    "bluesky_sample": 200,                # posts labelled per name per day
    "bluesky_pages": 5,                   # pages per window when signed in
    "bluesky_interviews": 40,             # interviews whose days are read in one run
    "bluesky_days_after": 3,              # days after an interview that are read with it
    "youtube_requests": 250,              # 50 videos x 5 pages
    "youtube_pages": 5,
    "youtube_videos": 50,
    "youtube_retention_months": 36,       # YouTube's cap on keeping derived figures
    "wikipedia_requests": 200,            # one call per tracked person
    "keep_days": 400,
}
FLOOR = {"min_sample": 30, "min_day": 10}  # the config can raise these, never lower them

DEFAULTS = {
    "keep_days": 400, "min_sample": 30, "min_day": 10, "max_classified_per_run": 40000,
    "tracked": {"max_names": 200, "interview_days": 30, "extra": [], "phrases": {}, "deny": [], "common_words": [],
                "allow": [], "articles": {}},
    "sources": {
        "bluesky": {"enabled": True, "windows_per_day": 4, "limit": 100, "delay_seconds": 0.4, "max_requests": 800,
                    "max_minutes": 14, "sample_per_name_day": 200, "signed_in_pages": 3,
                    "interviews_per_run": 20, "interview_days_after": 1, "interviews_from": "2024-02-06"},
        "youtube": {"enabled": True, "pages_per_video": 5, "max_videos": 50, "daily_for_days": 14, "weekly_until_days": 56,
                    "max_requests": 250, "delay_seconds": 0.2, "retention_months": 36},
        "wikipedia": {"enabled": True, "window_days": 30, "max_requests": 200, "delay_seconds": 0.5},
    },
}

PERSON_ID = re.compile(r"^(us|usst|uk):[A-Za-z0-9-]{1,64}$")
INTERVIEW_ID = re.compile(r"^iv_[A-Za-z0-9_-]{1,64}$")
QUERY = re.compile(r'"[^"\n\r@:/]{1,80}"')    # a search phrase as stored: a quoted name, nothing that could be a handle or a link


# ================================================================ config

def _num(value, default, low, high):
    """A whole number from the config, kept between `low` and `high`. Anything unreadable becomes the default."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(low, min(high, n))


def load_config(path: Path) -> dict:
    """Read reaction.yml over the defaults, then apply the ceilings so a slip in the file cannot lift a limit."""
    given = {}
    if Path(path).exists():
        given = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(given, dict):
        given = {}

    def section(default: dict, part) -> dict:
        part = part if isinstance(part, dict) else {}
        return {k: (section(v, part.get(k)) if isinstance(v, dict) and k not in ("phrases", "articles") else part.get(k, v))
                for k, v in default.items()}

    c = section(DEFAULTS, given)
    c["keep_days"] = _num(c["keep_days"], 400, 1, CEILING["keep_days"])
    c["min_sample"] = _num(c["min_sample"], 30, FLOOR["min_sample"], 100000)
    c["min_day"] = _num(c["min_day"], 10, FLOOR["min_day"], 100000)
    c["max_classified_per_run"] = _num(c["max_classified_per_run"], 40000, 0, CEILING["classified"])

    t = c["tracked"]
    t["max_names"] = _num(t["max_names"], 200, 0, CEILING["max_names"])
    t["interview_days"] = _num(t["interview_days"], 30, 0, 365)
    for key in ("extra", "deny", "allow", "common_words"):
        t[key] = [str(x).strip() for x in (t[key] if isinstance(t[key], list) else []) if str(x).strip()]
    t["common_words"] = {w.lower() for w in t["common_words"]}
    for key in ("phrases", "articles"):
        t[key] = {str(k).strip(): str(v).strip() for k, v in (t[key] if isinstance(t[key], dict) else {}).items() if str(v).strip()}

    b = c["sources"]["bluesky"]
    b["windows_per_day"] = _num(b["windows_per_day"], 4, 1, 24)
    if 24 % b["windows_per_day"]:
        b["windows_per_day"] = 4                                   # windows must cut the day evenly
    b["limit"] = _num(b["limit"], 100, 1, 100)
    b["max_requests"] = _num(b["max_requests"], 800, 0, CEILING["bluesky_requests"])
    b["sample_per_name_day"] = _num(b["sample_per_name_day"], 200, 1, CEILING["bluesky_sample"])
    b["signed_in_pages"] = _num(b["signed_in_pages"], 3, 1, CEILING["bluesky_pages"])
    b["max_minutes"] = _num(b["max_minutes"], 14, 1, 30)
    b["interviews_per_run"] = _num(b["interviews_per_run"], 20, 0, CEILING["bluesky_interviews"])
    b["interview_days_after"] = _num(b["interview_days_after"], 1, 0, CEILING["bluesky_days_after"])
    b["interviews_from"] = iso_date(b["interviews_from"]) or "2024-02-06"

    y = c["sources"]["youtube"]
    y["pages_per_video"] = _num(y["pages_per_video"], 5, 1, CEILING["youtube_pages"])
    y["max_videos"] = _num(y["max_videos"], 50, 0, CEILING["youtube_videos"])
    y["daily_for_days"] = _num(y["daily_for_days"], 14, 0, 365)
    y["weekly_until_days"] = _num(y["weekly_until_days"], 56, 0, 365)
    y["max_requests"] = _num(y["max_requests"], 250, 0, CEILING["youtube_requests"])
    y["retention_months"] = _num(y["retention_months"], 36, 1, CEILING["youtube_retention_months"])

    w = c["sources"]["wikipedia"]
    w["window_days"] = _num(w["window_days"], 30, 1, 60)
    w["max_requests"] = _num(w["max_requests"], 200, 0, CEILING["wikipedia_requests"])

    for s in c["sources"].values():
        s["enabled"] = s.get("enabled") is True
        try:
            s["delay_seconds"] = max(0.0, min(30.0, float(s.get("delay_seconds", 1.0))))
        except (TypeError, ValueError):
            s["delay_seconds"] = 1.0
    b["delay_seconds"] = max(1.0, b["delay_seconds"])               # A5: no more than one Bluesky request a second
    return c


# ================================================================ people, interviews and who is tracked

class Tracked(NamedTuple):
    id: str
    name: str
    phrase: str        # what is searched for, without the quotes
    why: str           # office, extra, interview or most-linked
    article: str       # English Wikipedia article title, or "" when none is recorded
    own: str           # the person's own Bluesky handle or account id if the record gives one, else ""
    wikidata: str = ""  # Wikidata id from the record, used only to look up a missing article title


def load_people(ledger: Path) -> dict[str, dict]:
    """Every person record by id. Only the fields this file needs are kept."""
    people: dict[str, dict] = {}
    for f in sorted((Path(ledger) / "people").glob("*.jsonl")):
        try:
            rows = read_jsonl(f)
        except ValueError:
            continue                                              # a broken shard is the roster step's to report
        for r in rows:
            if isinstance(r, dict) and isinstance(r.get("id"), str) and PERSON_ID.match(r["id"]) and isinstance(r.get("name"), str) and r["name"].strip():
                people[r["id"]] = {"id": r["id"], "name": r["name"].strip(), "country": r.get("country", ""), "body": r.get("body", ""),
                                   "current": r.get("current") is True, "ids": r.get("ids") if isinstance(r.get("ids"), dict) else {},
                                   "roles": r.get("roles") if isinstance(r.get("roles"), list) else [],
                                   "aliases": [a for a in r.get("aliases") or [] if isinstance(a, str) and a.strip()]}
    return people


_YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def youtube_id(url) -> str:
    """The video id if the URL is a YouTube video, else ''."""
    try:
        u = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return ""
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    vid = ""
    if u.scheme in ("http", "https") and host == "youtu.be":
        vid = u.path.strip("/").split("/")[0]
    elif u.scheme in ("http", "https") and host in ("youtube.com", "youtube-nocookie.com", "music.youtube.com"):
        parts = u.path.strip("/").split("/")
        if parts[0] == "watch":
            vid = (urllib.parse.parse_qs(u.query).get("v") or [""])[0]
        elif parts[0] in ("live", "embed", "shorts", "v") and len(parts) > 1:
            vid = parts[1]
    return vid if _YT_ID.match(vid) else ""


def load_interviews(ledger: Path) -> list[dict]:
    """Each checked interview: its id, date, YouTube video id (or '') and the people who spoke."""
    out = []
    for f in sorted((Path(ledger) / "interviews").glob("*.json")):
        d = read_json(f)
        if not (isinstance(d, dict) and isinstance(d.get("id"), str) and INTERVIEW_ID.match(d["id"])):
            continue
        speakers = [s.get("person_id") for s in d.get("speakers") or [] if isinstance(s, dict) and isinstance(s.get("person_id"), str)]
        out.append({"id": d["id"], "date": iso_date(d.get("date")), "video": youtube_id(d.get("source_url")), "speakers": speakers})
    return out


def _title(value) -> str:
    """An article title as recorded, or '' if it does not look like one. Titles are never made up or repaired."""
    s = str(value or "").strip()
    return s if s and len(s) <= 200 and not re.search(r"[\n\r@]|://", s) else ""


_INITIAL = re.compile(r"^[A-Z]\.$")
_SUFFIX = re.compile(r",?\s+(?:Jr|Sr|II|III|IV)\.?$")
_PEER = {"Lord", "Lady", "Baroness", "Baron", "Viscount", "Viscountess", "Earl", "Countess"}


def _folded(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if c.isalpha())


def common_name(person: dict, cfg: dict) -> str:
    """The name people write. A roster gives "Charles E. Schumer"; posts say "Chuck Schumer", and so does the title of the
    person's Wikipedia article, which by that site's own rule is the name most used. The title is taken only if its last word is in the
    roster's name; a title that keeps an initial ("Robert F. Kennedy Jr.") is left whole. Without one, middle initials and "Jr." go."""
    name = " ".join(person["name"].split())
    title = " ".join(re.sub(r"\s*\([^)]*\)", "", article_for(person, cfg)).split())
    if title and " " in title and _folded(_SUFFIX.sub("", title).split()[-1]) in _folded(name):
        return title if any(_INITIAL.match(w) for w in title.split()[1:]) else _SUFFIX.sub("", title)
    if name.split()[0] in _PEER:                                  # "Lord Mandelson": posts say "Peter Mandelson", which the record lists as an alias
        plain = next((a for a in person.get("aliases") or [] if len(a.split()) > 1 and a.split()[0] not in _PEER), "")
        name = " ".join(plain.split()) or name
    first, *rest = _SUFFIX.sub("", name).split()
    kept = [w for w in rest if not _INITIAL.match(w)]
    return " ".join([first, *kept]) if kept else name


def phrase_for(person: dict, cfg: dict) -> str:
    """The search phrase for a person: the phrase the config gives for their id, or else the name people write."""
    s = cfg["tracked"]["phrases"].get(person["id"]) or common_name(person, cfg)
    return re.sub(r'["@:/\\\s]+', " ", s).strip()[:80].strip()      # no quotes, and nothing that could turn it into a handle or a link


def article_for(person: dict, cfg: dict) -> str:
    return _title(cfg["tracked"]["articles"].get(person["id"])) or _title(person["ids"].get("wikipedia"))


def unsuitable(person: dict, phrase: str, cfg: dict) -> str:
    """Why this name is not searched for ('' if it may be): the owner said no, or the phrase would collect posts about other things."""
    t = cfg["tracked"]
    words = re.findall(r"[a-z']+", phrase.lower())
    allowed = person["id"] in t["allow"] or person["name"] in t["allow"]
    if person["id"] in t["deny"] or person["name"] in t["deny"]:
        return "denied in config"
    if len(words) < 2 and not allowed:
        return "one-word name"
    if all(w in t["common_words"] for w in words) and not allowed:
        return "name made of common words"
    return ""


def as_tracked(person: dict, why: str, cfg: dict) -> Tracked:
    own = str(person["ids"].get("bluesky") or "").strip().lower().lstrip("@")
    item = str(person["ids"].get("wikidata") or "").strip()
    return Tracked(person["id"], person["name"], phrase_for(person, cfg), why, article_for(person, cfg), own, item if re.fullmatch(r"Q[1-9]\d{0,11}", item) else "")


def choose_tracked(cfg: dict, people: dict[str, dict], interviews: list[dict], config_dir: Path, data_dir: Path,
                   today: dt.date, max_names: int | None = None) -> tuple[list[Tracked], dict]:
    """Who is searched for this run, most important first, and a note of who was left out and why."""
    t = cfg["tracked"]
    by_name: dict[str, list[str]] = defaultdict(list)
    for p in people.values():
        by_name[p["name"]].append(p["id"])
    picked: dict[str, str] = {}
    unmatched: list[str] = []

    def add(pid, why: str) -> None:
        if pid in people and pid not in picked:
            picked[pid] = why

    # 1. Whoever leads each government now, and the Vice President.
    governments = []
    gov_file = Path(config_dir) / "governments.yml"
    if gov_file.exists():
        governments = yaml.safe_load(gov_file.read_text(encoding="utf-8")) or []
    for g in governments if isinstance(governments, list) else []:
        if not isinstance(g, dict) or g.get("end") or not g.get("leader"):
            continue
        same = [pid for pid in by_name.get(str(g["leader"]).strip(), []) if people[pid]["country"] == g.get("country")]
        if len(same) > 1:                                         # two people with that exact name: keep the one in the top job
            same = [pid for pid in same if (people[pid]["current"] and people[pid]["body"] == "President")
                    or any(isinstance(r, dict) and r.get("title") == "Prime Minister" and not r.get("end") for r in people[pid]["roles"])]
        if len(same) == 1:
            add(same[0], "office")
        else:
            unmatched.append(f"leader {g['leader']}")
    for p in people.values():
        if p["current"] and p["body"] == "Vice President":
            add(p["id"], "office")

    # 2. Names the owner listed.
    for item in t["extra"]:
        if item in people:
            add(item, "extra")
        elif len(by_name.get(item, [])) == 1:
            add(by_name[item][0], "extra")
        else:
            unmatched.append(item)

    # 3. Anyone who spoke in an interview on the site in the last few weeks.
    for iv in interviews:
        if iv["date"] and 0 <= (today - dt.date.fromisoformat(iv["date"])).days <= t["interview_days"]:
            for pid in iv["speakers"]:
                add(pid, "interview")

    # 4. The people with the most linked fact-checks and promises.
    idx = read_json(Path(data_dir) / "people" / "index.json")
    if isinstance(idx, dict) and isinstance(idx.get("cols"), list) and isinstance(idx.get("rows"), list):
        col = {name: i for i, name in enumerate(idx["cols"])}
        if "id" in col:
            def linked(row) -> int:
                total = 0
                for name in ("claims", "promises"):
                    v = row[col[name]] if name in col and col[name] < len(row) else 0
                    total += v if isinstance(v, int) and not isinstance(v, bool) else 0
                return total
            rows = [(linked(r), r[col["id"]]) for r in idx["rows"] if isinstance(r, list) and col["id"] < len(r) and isinstance(r[col["id"]], str)]
            for score, pid in sorted(rows, key=lambda x: (-x[0], x[1])):
                if score <= 0:
                    break
                add(pid, "most-linked")

    cap = t["max_names"] if max_names is None else max(0, min(t["max_names"], max_names))
    chosen: list[Tracked] = []
    left_out: Counter = Counter()
    for pid, why in picked.items():
        no = unsuitable(people[pid], phrase_for(people[pid], cfg), cfg)
        if no:
            left_out[no] += 1
        elif len(chosen) >= cap:
            left_out["over the limit on names"] += 1
        else:
            chosen.append(as_tracked(people[pid], why, cfg))
    note = {"tracked": len(chosen), "by_reason": dict(Counter(x.why for x in chosen)), "left_out": dict(left_out),
            "not_matched": unmatched[:20]}
    return chosen, note


# ================================================================ text handling (in memory only)

def model_text(text: str) -> str:
    """The pre-processing on the model card: user mentions become '@user' and links become 'http'.

    Line breaks are turned into spaces first, so a mention at the start of a line is masked too.
    """
    out = []
    for t in re.sub(r"\s+", " ", text).strip().split(" "):
        t = "@user" if t.startswith("@") and len(t) > 1 else t
        t = "http" if t.startswith("http") else t
        out.append(t)
    return " ".join(out)


def _same_text_key(text: str) -> bytes:
    """A fingerprint that is equal for copies of a post that differ only in links, mentions, case or punctuation."""
    s = re.sub(r"https?://\S+|www\.\S+|(?<!\w)@[\w.-]+", " ", text.lower())
    return hashlib.blake2b(re.sub(r"[^a-z0-9]+", " ", s).strip().encode("utf-8"), digest_size=12).digest()


# Very common English words, and the commonest words of the languages most often mixed in with English comments.
_EN = frozenset("""the be to of and a in that have i it for not on with he as you do at this but his by from they we say her she or an
will my one all would there their what so up out if about who get which go me when make can like time no just him know take people
into year your good some could them see other than then now look only come its over think also back after use two how our work first
well way even new want because any these give day most us is are was were been has had did am does very really more much why here too
never always still again great every question answer said says saying thing things right wrong should must need man woman world life
country government minister president vote voted election party said tell told lie lies lying truth true false fact facts money tax
taxes jobs love hate best worst bad better worse many few same own off down through where while before those being both each doing
going got made says thanks thank please watch watching video interview show him her them his hers theirs yes not don't isn't can't
won't didn't doesn't it's i'm that's you're he's she's they're we're what's there's let let's ever nothing something everything
anyone everyone someone another around against between under again once since without during""".split())
_OTHER = tuple(frozenset(words.split()) for words in (
    "el la los las de que y en un una es por con para se su al lo como más pero sus le ya este sí porque esta entre cuando muy sin sobre también hasta hay donde quien desde todo nos todos uno les ni contra otros ese eso ellos esto antes qué yo otro él tanto esa estos mucho nada ella estar",
    "le la les de des du et en un une est que qui dans pour pas sur au avec ce il elle ne se sont son sa ses plus par je tu nous vous ils elles mais ou où donc car si leur cette ces être avoir fait très aussi comme tout tous toute sans sous chez",
    "der die das und ist nicht ein eine einen einem einer zu den dem des mit sich auf für von im es auch als wie aber oder wenn dass ich du er sie wir ihr nur noch nach bei aus um über sind war hat haben wird werden kann sehr mehr schon",
    "o os as de que e em um uma é do da dos das no na nos nas por com para não se mais como mas ao ele ela eles elas seu sua ou quando muito já também só pelo pela até isso esse essa este esta entre depois sem mesmo ter",
    "il lo la gli le di che e un una è per non con si da come ma più anche se del della dei delle al alla nel nella sono ha hanno questo questa quello quella io tu lui lei noi voi loro molto tutto tutti perché quando",
    "de het een en van dat op te niet zijn met voor als er maar om aan ook dan bij uit nog naar wel door over ze zij hij ik je wij jullie hun haar dit die deze wat wordt worden heeft hebben",
))


def looks_english(text: str) -> bool | None:
    """True if the text is plainly English, False if it plainly is not, None if it is too short or mixed to tell.

    YouTube gives no language for a comment, so this is worked out here from common words. It is a rough
    test, used only to leave comments out: only a clear True is ever labelled.
    """
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 12:
        return None
    if sum(1 for c in letters if c.isascii()) < 0.9 * len(letters):
        return False
    words = re.findall(r"[a-z']+", text.lower())
    if len(words) < 4:
        return None
    english = sum(1 for w in words if w in _EN)
    other = max(sum(1 for w in words if w in lang) for lang in _OTHER)
    if english >= 2 and english >= 0.2 * len(words) and english > other:
        return True
    return False if other > english else None


def utc_day(stamp) -> str:
    """The UTC date (YYYY-MM-DD) of an ISO 8601 time, or '' if it cannot be read."""
    if not isinstance(stamp, str) or len(stamp) > 40:
        return ""
    try:
        when = dt.datetime.fromisoformat(stamp.strip())
    except ValueError:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    try:
        return when.astimezone(UTC).date().isoformat()
    except (OverflowError, ValueError):
        return ""


class Quiet(Exception):
    """Something went wrong while handling fetched text. It says what kind of error and where, never the text."""


def quietly(stage: str, fn, *args):
    """Run `fn`; if it fails, raise an error that cannot carry any of the text it was working on."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - the original message could quote a post, so it is dropped
        raise Quiet(f"{type(e).__name__} while {stage}") from None


# ================================================================ the classifier

class FakeSentiment:
    """A stand-in used by tests and when PL_FAKE_SENTIMENT=1: counts a few plain words. Never a real measure."""

    name = "fake keyword model (test only, not a real measure)"
    POSITIVE = frozenset("good great love excellent brilliant happy wonderful best".split())
    NEGATIVE = frozenset("bad terrible hate awful angry worst dreadful useless".split())

    def classify(self, texts: list[str]) -> list[str]:
        out = []
        for text in texts:
            words = re.findall(r"[a-z]+", text.lower())
            score = sum(w in self.POSITIVE for w in words) - sum(w in self.NEGATIVE for w in words)
            out.append("pos" if score > 0 else "neg" if score < 0 else "neu")
        return out

    def describe(self) -> dict:
        return {"fake": True, "model": self.name}


class OnnxSentiment:
    """The Cardiff NLP tone model, run on this machine with onnxruntime and tokenizers. No text leaves the runner."""

    def __init__(self, model_path: str | None = None, tokenizer_path: str | None = None, revision: str = MODEL_REVISION, batch: int = 16):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        self.batch = batch
        self.revision = revision
        self.commit = ""
        if model_path is None or tokenizer_path is None:
            from huggingface_hub import hf_hub_download          # caches under HF_HOME, which the workflow keeps between runs
            tokenizer_path = hf_hub_download(MODEL_REPO, TOKENIZER_FILE, revision=revision)
            model_path = hf_hub_download(MODEL_REPO, MODEL_FILE, revision=revision)
            parts = Path(model_path).parts                        # …/snapshots/<commit hash>/onnx/model_quantized.onnx
            if "snapshots" in parts and parts.index("snapshots") + 1 < len(parts):
                self.commit = parts[parts.index("snapshots") + 1]
        self.bytes = Path(model_path).stat().st_size
        self.tok = Tokenizer.from_file(str(tokenizer_path))
        self.tok.enable_truncation(max_length=MAX_TOKENS)
        pad = self.tok.token_to_id("<pad>")
        self.tok.enable_padding(pad_id=1 if pad is None else pad, pad_token="<pad>")
        self.session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        self.inputs = [i.name for i in self.session.get_inputs()]
        unknown = [n for n in self.inputs if n not in ("input_ids", "attention_mask", "token_type_ids")]
        if unknown:
            raise RuntimeError(f"the model file asks for inputs this code does not know: {unknown}")
        pinned = bool(re.fullmatch(r"[0-9a-f]{40}", revision))
        self.pinned = pinned
        self.name = (f"{MODEL_ID} (Cardiff NLP, CC BY 4.0), int8 ONNX copy from {MODEL_REPO}, "
                     f"revision {(self.commit or revision)[:12]}{'' if pinned else ' (not pinned)'}")

    def classify(self, texts: list[str]) -> list[str]:
        np = self.np
        out = [""] * len(texts)
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))   # similar lengths together: less padding
        for start in range(0, len(order), self.batch):
            idx = order[start:start + self.batch]
            enc = self.tok.encode_batch([model_text(texts[i]) for i in idx])
            feeds = {}
            for name in self.inputs:
                rows = [e.ids if name == "input_ids" else e.attention_mask if name == "attention_mask" else e.type_ids for e in enc]
                feeds[name] = np.asarray(rows, dtype=np.int64)
            logits = self.session.run(None, feeds)[0]
            if logits.ndim != 2 or logits.shape != (len(idx), len(LABELS)):
                raise RuntimeError(f"the model returned shape {tuple(logits.shape)}, expected ({len(idx)}, {len(LABELS)})")
            for i, k in zip(idx, logits.argmax(axis=1)):
                out[i] = LABELS[int(k)]
        return out

    def describe(self) -> dict:
        return {"fake": False, "model": MODEL_ID, "weights": f"{MODEL_REPO}/{MODEL_FILE}", "revision_asked": self.revision,
                "commit": self.commit, "pinned": self.pinned, "bytes": self.bytes, "inputs": self.inputs, "max_tokens": MAX_TOKENS}


# Two sentences written for this check (they are not anyone's post). If the model's labels came out in a different
# order from the one this file assumes, these would come back the wrong way round and the model is not used.
_SELF_TEST = (("I love this, it is wonderful and I am so happy.", "pos"), ("This is terrible. I hate it and I am angry.", "neg"))


def load_classifier(env=None) -> tuple[object, dict]:
    """The tone model and what to say about it in the run report. Raises if it cannot be loaded or fails its own check."""
    if (os.environ if env is None else env).get("PL_FAKE_SENTIMENT", "").strip() == "1":
        model = FakeSentiment()
    else:
        model = OnnxSentiment()
    got = model.classify([s for s, _ in _SELF_TEST])
    info = {**model.describe(), "self_test": got}
    if got != [want for _, want in _SELF_TEST]:
        raise RuntimeError(f"the tone model failed its own check (gave {got} for a plainly positive and a plainly negative sentence); "
                           f"it was not used. Details: {info}")
    return model, info


class Tally:
    """Label, count, discard. Holds the run's cap on how many posts may be labelled, across every source."""

    def __init__(self, classifier, cap: int):
        self.classifier = classifier
        self.cap = cap
        self.used = 0

    @property
    def left(self) -> int:
        return max(0, self.cap - self.used)

    def count(self, texts: list[str]) -> tuple[int, int, int] | None:
        """(positive, neutral, negative) for these texts, or None if labelling them would pass the cap (none are labelled)."""
        if len(texts) > self.left:
            return None
        if not texts:
            return (0, 0, 0)
        labels = quietly("labelling posts", self.classifier.classify, texts)
        if not isinstance(labels, list) or len(labels) != len(texts) or any(x not in LABELS for x in labels):
            raise Quiet("the classifier returned something other than one label per text")
        self.used += len(texts)
        c = Counter(labels)
        return (c["pos"], c["neu"], c["neg"])


# ================================================================ HTTP: one small client per source

def make_http(delay: float, budget: int) -> Http:
    """A polite client with its own request budget. Tests replace this to serve fixture answers."""
    return Http(min_delay=delay, timeout=30, budget=budget)


class Got(NamedTuple):
    status: int        # the HTTP status, or 0 when no answer came back at all
    data: object       # the decoded JSON, or None
    error: str         # "" when the answer was usable JSON, else a short reason with no URL and no content in it


class Api:
    """Requests for one source. Every answer becomes (status, data, error); nothing here raises or logs a URL."""

    def __init__(self, http: Http):
        self.http = http
        self.seen: Counter = Counter()      # status code -> how many answers, for the run report

    @property
    def left(self) -> int:
        return max(0, self.http.budget - self.http.count)

    def _note(self, got: Got) -> Got:
        self.seen[str(got.status) if got.status else got.error] += 1
        return got

    def get(self, url: str, params: dict | None = None, headers: dict | None = None) -> Got:
        if self.left <= 0:
            return Got(0, None, "request budget used up")       # not an answer, so not counted in `seen`
        try:
            # One try only: A5 says to stop on 401, 403 or 429, not to press on. These are documented public APIs,
            # so robots.txt (which is about web pages) is not consulted.
            r = self.http.get(url, params=params, headers=headers, robots=False, tries=1)
        except requests.HTTPError as e:
            status, data = 0, None
            if e.response is not None:
                status = e.response.status_code
                try:
                    data = e.response.json()
                except ValueError:
                    data = None
            else:
                m = re.match(r"(\d{3}) ", str(e))
                status = int(m.group(1)) if m else 0
            return self._note(Got(status, data, f"HTTP {status}"))
        except requests.RequestException as e:
            return self._note(Got(0, None, f"no answer ({type(e).__name__})"))
        except RuntimeError:
            return Got(0, None, "request budget used up")
        try:
            data = r.json()
        except ValueError:
            return self._note(Got(r.status_code, None, "answer was not JSON"))
        return self._note(Got(r.status_code, data, ""))

    def post_json(self, url: str, body: dict) -> Got:
        """One POST (used only to sign in to Bluesky). The body is never logged."""
        if self.left <= 0:
            return Got(0, None, "request budget used up")
        self.http.count += 1
        try:
            r = self.http.s.post(url, json=body, timeout=self.http.timeout)
        except requests.RequestException as e:
            return self._note(Got(0, None, f"no answer ({type(e).__name__})"))
        try:
            data = r.json()
        except ValueError:
            data = None
        ok = r.status_code == 200 and isinstance(data, dict)
        return self._note(Got(r.status_code, data, "" if ok else f"HTTP {r.status_code}"))


def _code(value) -> str:
    """A machine error code from an API (letters only, short). Free-text messages are never copied."""
    return re.sub(r"[^A-Za-z]", "", str(value or ""))[:40]


# ================================================================ the totals file

class StoreUnreadable(Exception):
    """ledger/reaction.json exists but cannot be read. Nothing is fetched and the file is left alone."""


def _count(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def _is_day(x) -> bool:
    return isinstance(x, str) and iso_date(x) == x


def months_back(day: dt.date, months: int) -> dt.date:
    """The same day of the month `months` earlier (the last day of that month if it is shorter)."""
    m = day.year * 12 + day.month - 1 - months
    year, month = divmod(m, 12)
    return dt.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def has_query(section: str, source: str) -> bool:
    """Entries found by searching for a name carry the phrase; comments under a video do not."""
    return section == "people" or source == BLUESKY


class Store:
    """The totals in memory, by (section, id, source): tone counts by day, and how many posts were read each day."""

    def __init__(self):
        self.tone: dict[tuple, dict[str, list[int]]] = {}       # day -> [positive, neutral, negative]
        self.volume: dict[tuple, dict[str, list]] = {}          # day -> [posts labelled, the source's own rough count or None]
        self.views: dict[str, dict] = {}                        # person id -> {"article": title, "days": {day: views}}
        self.query: dict[tuple, str] = {}                       # the search phrase as stored, used only if the roster loses the person
        self.model = ""                                         # the model named in the file as read
        self.notes: list[str] = []

    # ---- reading what is already there

    @classmethod
    def load(cls, path: Path) -> "Store":
        s = cls()
        path = Path(path)
        if not path.exists():
            return s
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise StoreUnreadable(f"{path.name} exists but is not readable JSON: left as it is, nothing fetched")
        if isinstance(doc.get("model"), str):
            s.model = doc["model"]
        volume = doc.get("volume") if isinstance(doc.get("volume"), dict) else {}
        dropped = 0
        for section, pattern in (("people", PERSON_ID), ("interviews", INTERVIEW_ID)):
            block = doc.get(section) if isinstance(doc.get(section), dict) else {}
            for key, entries in block.items():
                for e in entries if isinstance(entries, list) else []:
                    if not (isinstance(key, str) and pattern.match(key) and isinstance(e, dict) and e.get("source") in TONE_SOURCES):
                        dropped += 1
                        continue
                    k = (section, key, e["source"])
                    tone = {d[0]: [d[1], d[2], d[3]] for d in e.get("days") or []
                            if isinstance(d, list) and len(d) == 4 and _is_day(d[0]) and all(_count(x) for x in d[1:])}
                    rows = volume.get(key, {}).get(e["source"]) if isinstance(volume.get(key), dict) else None
                    vol = {v[0]: [v[1], v[2]] for v in rows or []
                           if isinstance(v, list) and len(v) == 3 and _is_day(v[0]) and _count(v[1]) and (v[2] is None or _count(v[2]))}
                    for d, c in tone.items():                     # a tone row is the truth about its own day
                        vol[d] = [sum(c), vol.get(d, [0, None])[1]]
                    s.tone[k], s.volume[k] = tone, vol
                    if has_query(section, e["source"]) and isinstance(e.get("query"), str) and QUERY.fullmatch(e["query"]):
                        s.query[k] = e["query"]
        attention = doc.get("attention") if isinstance(doc.get("attention"), dict) else {}
        for pid, a in attention.items():
            if isinstance(pid, str) and PERSON_ID.match(pid) and isinstance(a, dict) and _title(a.get("article")):
                days = {d[0]: d[1] for d in a.get("days") or [] if isinstance(d, list) and len(d) == 2 and _is_day(d[0]) and _count(d[1])}
                s.views[pid] = {"article": _title(a["article"]), "days": days}
            else:
                dropped += 1
        if dropped:
            s.notes.append(f"{dropped} stored entr(ies) were not in the documented shape and were left out")
        return s

    def drop_other_phrases(self, people: dict[str, dict], cfg: dict) -> None:
        """Totals found with a phrase that is no longer the person's are about other posts: that series starts again."""
        gone = [k for k, q in self.query.items() if k[0] == "people" and k[1] in people and q != f'"{phrase_for(people[k[1]], cfg)}"']
        for k in gone:
            for part in (self.tone, self.volume, self.query):
                part.pop(k, None)
        if gone:
            self.notes.append(f"{len(gone)} series started again because the search phrase changed")

    # ---- changes made by a fetch

    def set_day(self, section: str, key: str, source: str, day: str, counts, hits) -> None:
        """Replace everything stored for this day. Fetching a day twice can never count it twice."""
        k = (section, key, source)
        self.tone.setdefault(k, {})[day] = [int(c) for c in counts]
        self.volume.setdefault(k, {})[day] = [int(sum(counts)), hits if _count(hits) else None]

    def clear_day(self, section: str, key: str, source: str, day: str) -> None:
        k = (section, key, source)
        self.tone.get(k, {}).pop(day, None)
        self.volume.get(k, {}).pop(day, None)

    def stored(self, section: str, key: str, source: str) -> dict[str, int]:
        """Day -> posts labelled, as stored for this entry."""
        return {d: v[0] for d, v in self.volume.get((section, key, source), {}).items()}

    def set_views(self, pid: str, article: str, days: dict[str, int]) -> None:
        cur = self.views.get(pid)
        if not cur or cur["article"] != article:                 # a different article is a different series
            cur = self.views[pid] = {"article": article, "days": {}}
        cur["days"].update(days)

    # ---- writing

    def document(self, cfg: dict, today: dt.date, people: dict[str, dict], model_name: str = "") -> tuple[dict, dict]:
        """The file to write, with the retention and small-number rules applied, and a note of what they removed."""
        keep_from = (today - dt.timedelta(days=cfg["keep_days"])).isoformat()
        yt_from = max(keep_from, months_back(today, cfg["sources"]["youtube"]["retention_months"]).isoformat())
        min_day, min_sample = cfg["min_day"], cfg["min_sample"]
        out = {"model": model_name or self.model, "updated": now_iso(), "min_sample": min_sample, "caveat": CAVEAT,
               "people": {}, "interviews": {}, "attention": {}, "volume": {}}
        note = Counter()
        for (section, key, source) in sorted(self.volume, key=lambda k: (k[0], k[1], TONE_SOURCES.index(k[2]))):
            # An interview's own days on Bluesky are read once and never again, so their totals stay as long as the interview does.
            first = yt_from if source == YOUTUBE else "" if section == "interviews" else keep_from
            vol = {d: v for d, v in self.volume[(section, key, source)].items() if d >= first}
            note["days_dropped_as_too_old"] += len(self.volume[(section, key, source)]) - len(vol)
            if not vol:
                continue
            tone = self.tone.get((section, key, source), {})
            chartable = [d for d in sorted(vol) if vol[d][0] >= min_day]
            too_few = sum(vol[d][0] for d in chartable) < min_sample
            days = [] if too_few else [[d, *tone[d]] for d in chartable if d in tone]
            note["thin_days_not_stored_by_tone"] += sum(1 for d in vol if 0 < vol[d][0] < min_day)
            entry = {"source": source}
            if section == "people":
                # The phrase always comes from the roster. If the roster has lost the person (a broken shard, say),
                # the totals are kept with the phrase as stored rather than thrown away.
                entry["query"] = f'"{phrase_for(people[key], cfg)}"' if key in people else self.query.get((section, key, source))
            elif has_query(section, source):
                entry["query"] = self.query.get((section, key, source))      # as searched for on the days themselves
            if "query" in entry and entry["query"] is None:
                note["entries_dropped_no_search_phrase"] += 1
                continue
            entry.update({"n": sum(v[0] for v in vol.values()), "from": min(vol), "to": max(vol), "days": days})
            if too_few:
                entry["too_few"] = True
                note["too_few"] += 1
            out[section].setdefault(key, []).append(entry)
            out["volume"].setdefault(key, {})[source] = [[d, vol[d][0], vol[d][1]] for d in sorted(vol)]
            note["entries"] += 1
        for pid in sorted(self.views):
            a = self.views[pid]
            days = [[d, v] for d, v in sorted(a["days"].items()) if d >= keep_from]
            expected = article_for(people[pid], cfg) if pid in people else ""
            if days and expected and a["article"] != expected:
                note["attention_series_dropped_title_changed"] += 1     # the roster now names a different article
            elif days:
                out["attention"][pid] = {"source": WIKIPEDIA, "article": a["article"], "days": days}
        return out, {k: v for k, v in note.items() if v}


def assert_totals_only(doc: dict, people: dict[str, dict], cfg: dict) -> None:
    """Refuse anything but the documented totals. Raises AssertionError naming the first thing that does not belong.

    This is the last line of defence for the rule that no post, username or id is ever written: every key must
    be a known one, every number a count, every date a date, and the only free text allowed is text this
    pipeline wrote itself (the model name, the caveat, a search phrase taken from the roster, an article title
    taken from the roster or the config).
    """
    def need(ok: bool, what: str) -> None:
        if not ok:
            raise AssertionError(f"reaction.json would hold something that is not a documented total: {what}")

    need(isinstance(doc, dict), "the file is not an object")
    need(set(doc) == {"model", "updated", "min_sample", "caveat", "people", "interviews", "attention", "volume"},
         f"top-level keys {sorted(doc)}")
    need(isinstance(doc["model"], str) and len(doc["model"]) <= 240 and "\n" not in doc["model"], "model")
    need(isinstance(doc["updated"], str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", doc["updated"]) is not None, "updated")
    need(_count(doc["min_sample"]) and doc["min_sample"] >= FLOOR["min_sample"], "min_sample")
    need(doc["caveat"] == CAVEAT, "caveat is not the fixed text")

    def day_rows(rows, width: int, where: str, last_may_be_null: bool = False) -> None:
        need(isinstance(rows, list), f"{where} is not a list")
        seen = ""
        for r in rows:
            need(isinstance(r, list) and len(r) == width and _is_day(r[0]), f"{where} has a row that is not [date, counts]")
            need(r[0] > seen, f"{where} is not in date order, or repeats a day")
            seen = r[0]
            for i, x in enumerate(r[1:], 1):
                need(_count(x) or (last_may_be_null and i == width - 1 and x is None), f"{where} has a value that is not a count")

    for section, pattern in (("people", PERSON_ID), ("interviews", INTERVIEW_ID)):
        need(isinstance(doc[section], dict), f"{section} is not an object")
        for key, entries in doc[section].items():
            need(isinstance(key, str) and pattern.match(key) is not None, f"{section} key is not a record id")
            need(isinstance(entries, list) and entries, f"{section} {key} has no entries")
            need(len({e.get("source") if isinstance(e, dict) else None for e in entries}) == len(entries), f"{section} {key} repeats a source")
            for e in entries:
                where = f"{section} {key}"
                need(isinstance(e, dict), f"{where} entry is not an object")
                phrased = has_query(section, e.get("source"))
                allowed = {"source", "n", "from", "to", "days", "too_few"} | ({"query"} if phrased else set())
                need(set(e) <= allowed, f"{where} has unexpected keys {sorted(set(e) - allowed)}")
                need({"source", "n", "from", "to", "days"} <= set(e), f"{where} is missing a required key")
                need(e["source"] in TONE_SOURCES, f"{where} has an unknown source")
                if phrased:
                    q = e.get("query")
                    need(isinstance(q, str) and QUERY.fullmatch(q) is not None, f"{where} query is not a quoted name")
                    need(section != "people" or key not in people or q == f'"{phrase_for(people[key], cfg)}"', f"{where} query is not the roster's search phrase")
                need(_count(e["n"]), f"{where} n is not a count")
                need(_is_day(e["from"]) and _is_day(e["to"]) and e["from"] <= e["to"], f"{where} from/to are not dates in order")
                day_rows(e["days"], 4, f"{where} days")
                need(all(sum(r[1:]) >= FLOOR["min_day"] for r in e["days"]), f"{where} stores a day with too few posts to keep by tone")
                need("too_few" not in e or (e["too_few"] is True and e["days"] == []), f"{where} too_few must be true with no days")
                vol = doc["volume"].get(key, {}).get(e["source"]) if isinstance(doc["volume"], dict) and isinstance(doc["volume"].get(key), dict) else None
                need(vol is not None, f"{where} has no volume rows")
                need(e["n"] == sum(r[1] for r in vol if isinstance(r, list) and len(r) == 3 and _count(r[1])), f"{where} n does not match its volume rows")
                counted = {r[0]: r[1] for r in vol if isinstance(r, list) and len(r) == 3}
                need(all(counted.get(r[0]) == sum(r[1:]) for r in e["days"]), f"{where} has a tone row that does not match its volume row")

    need(isinstance(doc["volume"], dict), "volume is not an object")
    for key, by_source in doc["volume"].items():
        section = "people" if isinstance(key, str) and PERSON_ID.match(key) else "interviews"
        need(isinstance(key, str) and key in doc[section], "volume has rows for an id with no entry")
        need(isinstance(by_source, dict) and set(by_source) == {e["source"] for e in doc[section][key]}, f"volume {key} does not match its entries")
        for source, rows in by_source.items():
            day_rows(rows, 3, f"volume {key} {source}", last_may_be_null=True)

    need(isinstance(doc["attention"], dict), "attention is not an object")
    for pid, a in doc["attention"].items():
        need(isinstance(pid, str) and PERSON_ID.match(pid) is not None, "attention key is not a person id")
        need(isinstance(a, dict) and set(a) == {"source", "article", "days"} and a["source"] == WIKIPEDIA, f"attention {pid} has unexpected keys")
        need(isinstance(a["article"], str) and a["article"] != "" and _title(a["article"]) == a["article"], f"attention {pid} article is not a title")
        expected = article_for(people[pid], cfg) if pid in people else ""
        need(not expected or a["article"] == expected, f"attention {pid} article is not the recorded title")
        day_rows(a["days"], 2, f"attention {pid} days")

    def walk(x, where: str) -> None:                              # belt and braces: nothing that looks like a handle, an id or a link
        if isinstance(x, dict):
            for k, v in x.items():
                walk(k, where)
                walk(v, where)
        elif isinstance(x, list):
            for v in x:
                walk(v, where)
        elif isinstance(x, str):
            need(len(x) <= 600 and not re.search(r"@|://|did:|\n|\r", x), f"a string that looks like a handle, an id, a link or free text ({where})")
        else:
            need(x is None or isinstance(x, (int, bool)), f"a value that is not a count ({where})")
    walk(doc, "anywhere")


# ================================================================ source: Bluesky

def bluesky_windows(day: str, windows: int) -> list[tuple[str, str]]:
    """Cut one UTC day into equal windows. `since` is included and `until` is not, as the search defines them."""
    start = dt.datetime.fromisoformat(day).replace(tzinfo=UTC)
    step = dt.timedelta(hours=24 // windows)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return [((start + step * i).strftime(fmt), (start + step * (i + 1)).strftime(fmt)) for i in range(windows)]


def bluesky_sign_in(api: Api, handle: str, password: str) -> tuple[str, dict, str]:
    """Create one session. Returns (host to search on, headers, '') or ('', {}, why it failed). Never logs either secret."""
    got = api.post_json(BSKY_LOGIN_URL, {"identifier": handle, "password": password})
    token = got.data.get("accessJwt") if isinstance(got.data, dict) else None
    if got.error or not isinstance(token, str) or not token:
        return "", {}, f"sign-in failed ({got.error or 'no token in the answer'})"
    host = "https://bsky.social"
    doc = got.data.get("didDoc")
    for svc in (doc.get("service") if isinstance(doc, dict) and isinstance(doc.get("service"), list) else []):
        end = svc.get("serviceEndpoint") if isinstance(svc, dict) else None
        if isinstance(end, str) and str(svc.get("id", "")).endswith("atproto_pds"):
            u = urllib.parse.urlsplit(end)
            # The token is only ever sent to a Bluesky-run host, whatever the answer names.
            if u.scheme == "https" and u.hostname and (u.hostname == "bsky.social" or u.hostname.endswith(".bsky.network")) and not u.path.strip("/"):
                host = f"https://{u.hostname}"
    return host, {"Authorization": f"Bearer {token}"}, ""


def _bluesky_page(data, day: str, person: Tracked, seen_text: set, seen_author: set, salt: bytes, info: Counter) -> list[str] | None:
    """The usable texts on one page of search results, or None if the page is not in the documented shape."""
    if not isinstance(data, dict) or not isinstance(data.get("posts"), list):
        return None
    texts = []
    for post in data["posts"]:
        info["posts_received"] += 1
        record = post.get("record") if isinstance(post, dict) else None
        author = post.get("author") if isinstance(post, dict) and isinstance(post.get("author"), dict) else {}
        if not isinstance(record, dict):
            info["missing_record"] += 1
            continue
        labels = author.get("labels") if isinstance(author.get("labels"), list) else []
        if any(isinstance(x, dict) and x.get("val") == BSKY_OPT_OUT for x in labels):
            info["skipped_opted_out"] += 1                        # the account asked not to be shown to logged-out readers
            continue
        who = author.get("did") if isinstance(author.get("did"), str) else author.get("handle") if isinstance(author.get("handle"), str) else ""
        if person.own and person.own in (str(author.get("did", "")).lower(), str(author.get("handle", "")).lower()):
            info["skipped_own_account"] += 1
            continue
        text = record.get("text")
        if not isinstance(text, str) or not text.strip():
            info["missing_text"] += 1
            continue
        made = utc_day(record.get("createdAt"))
        if not made:
            info["missing_created"] += 1
            continue
        if made != day:
            info["skipped_outside_day"] += 1                      # dated outside the day that was asked for
            continue
        langs = record.get("langs")
        if isinstance(langs, list) and langs:
            english = any(isinstance(x, str) and x.lower().split("-")[0] == "en" for x in langs)
        else:
            info["missing_langs"] += 1
            english = looks_english(text) is True
        if not english:
            info["skipped_not_english"] += 1
            continue
        key = _same_text_key(text)
        if key in seen_text:
            info["skipped_duplicate_text"] += 1
            continue
        if who:
            person_key = hashlib.blake2b(who.encode("utf-8"), key=salt, digest_size=12).digest()   # held in memory only
            if person_key in seen_author:
                info["skipped_same_author"] += 1                  # at most one post per author per name per day
                continue
            seen_author.add(person_key)
        else:
            info["missing_author"] += 1
        seen_text.add(key)
        texts.append(text)
    return texts


def starting_at(day: str, names: int) -> int:
    """Which name to begin with. A different one each day, so that when the time runs out it is never the same people who are left as gaps."""
    return dt.date.fromisoformat(day).toordinal() * 37 % names if names else 0


def interview_days(interviews: list[dict], people: dict[str, dict], cfg: dict, today: dt.date, store: Store) -> list[tuple[str, str, Tracked]]:
    """The interview days still to be read, newest interview first: (interview id, day, who was interviewed).

    An interview gets the posts that mention its speaker on the day itself and the day after. Each of those days is read
    once, when it is over, and never again. An interview older than the open search (`interviews_from`) has none.
    """
    c = cfg["sources"]["bluesky"]
    due: list[tuple[str, str, Tracked]] = []
    taken = 0
    for iv in sorted(interviews, key=lambda v: (v["date"], v["id"]), reverse=True):
        who = next((people[pid] for pid in iv["speakers"] if pid in people), None)
        if not iv["date"] or iv["date"] < c["interviews_from"] or not who or unsuitable(who, phrase_for(who, cfg), cfg):
            continue
        first, have = dt.date.fromisoformat(iv["date"]), store.stored("interviews", iv["id"], BLUESKY)
        days = [first + dt.timedelta(days=k) for k in range(c["interview_days_after"] + 1)]
        todo = [d.isoformat() for d in days if d < today and d.isoformat() not in have]
        if todo and taken < c["interviews_per_run"]:
            taken += 1
            due += [(iv["id"], day, as_tracked(who, "interview", cfg)) for day in todo]
    return due


def fetch_bluesky(info: dict, cfg: dict, tracked: list[Tracked], days: list[str], store: Store, tally: Tally, env,
                  talks: list[tuple[str, str, Tracked]] = ()) -> str:
    """Read each tracked name's posts for each day, label them and keep the counts. Returns '' or why the source failed.

    `talks` are the interview days still to be read (see interview_days). They come first: there are few of them, and each is read only once.
    """
    c = cfg["sources"]["bluesky"]
    n = Counter()
    info.update({"names": len(tracked), "days": days, "name_days_stored": 0, "interview_days_due": len(talks), "interview_days_stored": 0,
                 "gaps": 0, "requests": 0, "classified": 0, "hits_reported": 0, "signed_in": "no", "stopped": "", "http": {}, "counts": {}})
    if not tracked and not talks:
        return "no tracked people: check ledger/people and pipeline/config/governments.yml"
    api = Api(make_http(c["delay_seconds"], c["max_requests"]))
    host, headers = BSKY_SEARCH_HOST, None
    handle, password = env.get("BLUESKY_HANDLE", "").strip(), env.get("BLUESKY_APP_PASSWORD", "").strip()
    if handle and password:
        signed_host, signed_headers, why = bluesky_sign_in(api, handle, password)
        if why:
            info["signed_in"] = f"no: {why}; searched without a login"
        else:
            host, headers, info["signed_in"] = signed_host, signed_headers, "yes"
    windows = c["windows_per_day"]
    salt = secrets.token_bytes(16)                                # a new secret each run, so author fingerprints mean nothing afterwards
    turn = starting_at(days[0], len(tracked)) if days else 0
    todo = [("interviews", iid, day, p) for iid, day, p in talks] + [("people", p.id, day, p) for day in days for p in tracked[turn:] + tracked[:turn]]
    known: dict[tuple[str, str], tuple] = {}                      # (person, day) -> what was counted, so that no day is asked for twice in a run
    started = time.monotonic()
    stop, failed_in_a_row, used_before = "", 0, 0

    def read(day: str, p: Tracked, spare: int):
        """One name, one day: (texts, the search's own rough hit count or None, None), or (None, None, the answer that failed)."""
        seen_text, seen_author, texts, hits = set(), set(), [], 0
        for since, until in bluesky_windows(day, windows):
            cursor, page = None, 0
            while True:
                params = {"q": f'"{p.phrase}"', "lang": "en", "sort": "latest", "since": since, "until": until, "limit": c["limit"]}
                if cursor:
                    params["cursor"] = cursor
                got = api.get(host + BSKY_SEARCH_PATH, params=params, headers=headers)
                if got.error:
                    if isinstance(got.data, dict) and got.data.get("error"):
                        n[f"error_code_{_code(got.data.get('error'))}"] += 1
                    return None, None, got
                found = quietly("reading a Bluesky answer", _bluesky_page, got.data, day, p, seen_text, seen_author, salt, n)
                if found is None:
                    n["unexpected_shape"] += 1
                    return None, None, Got(got.status, None, "answer was not in the documented shape")
                texts.extend(found)
                if page == 0:
                    total = got.data.get("hitsTotal")
                    if not _count(total):
                        n["missing_hits_total"] += 1
                        hits = None                               # one window without a figure: no figure for the day
                    elif hits is not None:
                        hits += total
                page += 1
                cursor = got.data.get("cursor") if isinstance(got.data.get("cursor"), str) else None
                # Paging is refused without a login. With one, read on only while spare requests remain.
                if not (headers and cursor and found and page < c["signed_in_pages"] and api.left > spare):
                    break
        return texts, hits, None

    def keep(section: str, key: str, day: str, p: Tracked, counts, hits) -> None:
        store.set_day(section, key, BLUESKY, day, counts, hits)
        if section == "interviews":
            store.query[(section, key, BLUESKY)] = f'"{p.phrase}"'
        info["name_days_stored" if section == "people" else "interview_days_stored"] += 1

    for i, (section, key, day, p) in enumerate(todo):
        if section == "interviews" and (p.id, day) not in known:  # the person's own totals may already hold that day
            k = ("people", p.id, BLUESKY)
            if day in store.tone.get(k, {}) and store.query.get(k, f'"{p.phrase}"') == f'"{p.phrase}"':
                known[(p.id, day)] = (store.tone[k][day], store.volume[k][day][1])
        if (p.id, day) in known:
            keep(section, key, day, p, *known[(p.id, day)])
            continue
        if stop:
            info["gaps"] += 1
            continue
        if api.left < windows:
            stop = f"request budget of {c['max_requests']} used up"
            info["gaps"] += 1
            continue
        if time.monotonic() - started > c["max_minutes"] * 60:
            stop = f"time allowance of {c['max_minutes']} minutes used up"      # what was read is kept; the rest is a gap
            info["gaps"] += 1
            continue
        spare = windows * (len(todo) - i - 1) + windows           # requests the names still to come will need
        texts, hits, bad = read(day, p, spare)
        if bad is not None and headers and bad.status in (401, 403) and info["signed_in"] == "yes":
            # The signed-in route did not work: go back to the plain search A5 tested, once, and try this name again.
            host, headers = BSKY_SEARCH_HOST, None
            info["signed_in"] = f"no: the signed-in search answered HTTP {bad.status}; searched without a login"
            texts, hits, bad = read(day, p, spare)
        if bad is not None:
            info["gaps"] += 1
            failed_in_a_row += 1
            if bad.status in (401, 403, 429):
                stop = f"HTTP {bad.status} from the search: stopped for this run"
            elif bad.error == "request budget used up":
                stop = f"request budget of {c['max_requests']} used up"
            elif failed_in_a_row >= 3:
                stop = f"three name-days in a row failed (last: {bad.error}): stopped for this run"
            continue
        failed_in_a_row = 0
        if len(texts) > c["sample_per_name_day"]:
            n["not_sampled"] += len(texts) - c["sample_per_name_day"]
            texts = random.Random(f"{p.id}|{day}").sample(texts, c["sample_per_name_day"])   # the same sample if fetched again
        counts = tally.count(texts)
        if counts is None:
            stop = f"the run's cap of {tally.cap} labelled posts was reached"
            info["gaps"] += 1
            continue
        known[(p.id, day)] = (counts, hits)
        keep(section, key, day, p, counts, hits)
        info["classified"] += len(texts)
        info["hits_reported"] += hits or 0
        del texts
    info.update({"requests": api.http.count, "stopped": stop, "http": dict(api.seen), "counts": dict(sorted(n.items()))})
    kept = info["name_days_stored"] + info["interview_days_stored"]
    if stop:
        return f"{stop}; {kept} of {len(todo)} name-days stored, {info['gaps']} left as gaps"
    if todo and not kept:
        return f"nothing could be read: {info['gaps']} name-days left as gaps (answers: {dict(api.seen)})"
    return ""


# ================================================================ source: YouTube comments

def youtube_due(interviews: list[dict], cfg: dict, today: dt.date) -> tuple[list[dict], int]:
    """The interviews to read today: daily while new, then weekly, newest first, up to the limit. Also how many were over it."""
    c = cfg["sources"]["youtube"]
    due = []
    for iv in interviews:
        if not iv["video"] or not iv["date"]:
            continue
        age = (today - dt.date.fromisoformat(iv["date"])).days
        if 0 <= age <= c["daily_for_days"] or (c["daily_for_days"] < age <= c["weekly_until_days"] and age % 7 == 0):
            due.append(iv)
    due.sort(key=lambda iv: (iv["date"], iv["id"]), reverse=True)
    return due[:c["max_videos"]], max(0, len(due) - c["max_videos"])


def _youtube_page(data, salt: bytes, info: Counter) -> list[tuple[str, str, bytes]] | None:
    """(day, text, author fingerprint) for each comment on one page, or None if the page is not in the documented shape."""
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return None
    out = []
    for item in data["items"]:
        info["comments_received"] += 1
        try:
            snip = item["snippet"]["topLevelComment"]["snippet"]
        except (KeyError, TypeError):
            snip = None
        if not isinstance(snip, dict):
            info["missing_comment"] += 1
            continue
        text = snip.get("textOriginal") if isinstance(snip.get("textOriginal"), str) else snip.get("textDisplay")
        if not isinstance(text, str) or not text.strip():
            info["missing_text"] += 1
            continue
        day = utc_day(snip.get("publishedAt"))
        if not day:
            info["missing_published"] += 1
            continue
        channel = snip.get("authorChannelId")
        who = channel.get("value") if isinstance(channel, dict) and isinstance(channel.get("value"), str) else ""
        if not who:
            info["missing_author"] += 1
        out.append((day, text, hashlib.blake2b(who.encode("utf-8"), key=salt, digest_size=12).digest() if who else b""))
    return out


def youtube_gate(cfg: dict, env) -> str:
    """'' if YouTube comments may be read, else why not. Both the key and the owner's confirmation are needed."""
    if not cfg["sources"]["youtube"]["enabled"]:
        return "switched off in pipeline/config/reaction.yml"
    if not env.get("YOUTUBE_API_KEY", "").strip():
        return "no YOUTUBE_API_KEY is set"
    if env.get("YOUTUBE_DERIVED_METRICS_ACCEPTED", "").strip().lower() not in ("yes", "true"):
        return ('YOUTUBE_API_KEY is set, but the repository variable YOUTUBE_DERIVED_METRICS_ACCEPTED is not "yes". Set it only after '
                "YouTube has accepted the derived-metrics amendment for this project; until then comment tone may not be published")
    return ""


def fetch_youtube(info: dict, cfg: dict, interviews: list[dict], today: dt.date, store: Store, tally: Tally, env) -> str:
    """Read recent comments on each due interview video, label them and keep per-video daily counts."""
    c = cfg["sources"]["youtube"]
    n = Counter()
    due, over = youtube_due(interviews, cfg, today)
    info.update({"interviews_with_a_video": sum(1 for iv in interviews if iv["video"]), "due_today": len(due), "over_the_limit": over,
                 "videos_stored": 0, "videos_skipped": 0, "requests": 0, "classified": 0, "stopped": "", "http": {}, "counts": {}})
    if not due:
        return ""
    api = Api(make_http(c["delay_seconds"], c["max_requests"]))
    key = env.get("YOUTUBE_API_KEY", "").strip()
    salt = secrets.token_bytes(16)
    first_kept = max((today - dt.timedelta(days=cfg["keep_days"])).isoformat(), months_back(today, c["retention_months"]).isoformat())
    stop, failed_in_a_row, failures = "", 0, 0
    for iv in due:
        if stop:
            break
        comments, token, exhausted, bad = [], None, False, None
        for _ in range(c["pages_per_video"]):
            params = {"part": "snippet", "videoId": iv["video"], "maxResults": 100, "order": "time", "textFormat": "plainText", "key": key}
            if token:
                params["pageToken"] = token
            got = api.get(YT_URL, params=params)
            if got.error:
                bad = got
                break
            page = quietly("reading a YouTube answer", _youtube_page, got.data, salt, n)
            if page is None:
                n["unexpected_shape"] += 1
                bad = Got(got.status, None, "answer was not in the documented shape")
                break
            comments.extend(page)
            token = got.data.get("nextPageToken") if isinstance(got.data.get("nextPageToken"), str) else None
            if not token:
                exhausted = True
                break
        if bad is not None:
            reason = ""
            if isinstance(bad.data, dict) and isinstance(bad.data.get("error"), dict):
                errors = bad.data["error"].get("errors")
                reason = _code(errors[0].get("reason")) if isinstance(errors, list) and errors and isinstance(errors[0], dict) else ""
            n[f"http_{bad.status}_{reason or 'no_reason_given'}"] += 1
            info["videos_skipped"] += 1
            if bad.error == "request budget used up":
                stop = f"request budget of {c['max_requests']} used up"
            elif bad.status == 404 or (bad.status == 403 and reason in ("commentsDisabled", "forbidden")):
                failed_in_a_row = 0                               # this video has no readable comments; the next one may
            elif bad.status in (400, 401, 403, 429):
                failures += 1
                stop = f"HTTP {bad.status}{' ' + reason if reason else ''} from YouTube: stopped for this run"
            else:
                failures += 1
                failed_in_a_row += 1
                if failed_in_a_row >= 3:
                    stop = f"three videos in a row failed (last: {bad.error}): stopped for this run"
            continue
        failed_in_a_row = 0

        # Group by day. Today is not over, so it is left for tomorrow; one comment per author per day; no copies.
        by_day: dict[str, list[str]] = defaultdict(list)
        seen: dict[str, set] = defaultdict(set)
        oldest = min((d for d, _, _ in comments), default="")
        for day, text, who in comments:
            if day >= today.isoformat() or day < first_kept:
                n["skipped_day_not_kept"] += 1
                continue
            if looks_english(text) is not True:
                n["skipped_not_english_or_too_short_to_tell"] += 1
                continue
            text_key = _same_text_key(text)
            if text_key in seen[day] or (who and who in seen[day]):
                n["skipped_duplicate_or_same_author"] += 1
                continue
            seen[day].update(x for x in (text_key, who) if x)
            by_day[day].append(text)
        del comments, seen
        if sum(len(v) for v in by_day.values()) > tally.left:
            stop = f"the run's cap of {tally.cap} labelled posts was reached"
            info["videos_skipped"] += 1
            continue
        had = store.stored("interviews", iv["id"], YOUTUBE)
        # A day is fully covered if every comment on it was in what we read: any day after the oldest comment read,
        # or every day when the list ran out. The oldest day may have been cut short by the page limit, so it only
        # replaces what is stored when it is at least as large a sample.
        for day in sorted(set(by_day) | set(had)):
            if day >= today.isoformat():
                continue
            covered = exhausted or (oldest and day > oldest)
            texts = by_day.get(day, [])
            if not covered and not (day == oldest and len(texts) >= had.get(day, 0) and texts):
                continue
            if not texts:
                store.clear_day("interviews", iv["id"], YOUTUBE, day)      # comments that were removed stop being counted
                continue
            counts = tally.count(texts)
            if counts is None:                                    # cannot happen after the check above; never store a guess
                continue
            store.set_day("interviews", iv["id"], YOUTUBE, day, counts, None)
            info["classified"] += len(texts)
        del by_day
        info["videos_stored"] += 1
    info.update({"requests": api.http.count, "stopped": stop, "http": dict(api.seen), "counts": dict(sorted(n.items()))})
    if stop:
        return f"{stop}; {info['videos_stored']} of {len(due)} videos read"
    if failures and not info["videos_stored"]:
        return f"no video could be read (answers: {dict(api.seen)})"
    return ""


# ================================================================ source: Wikipedia pageviews

def wikidata_titles(api: Api, items: list[str], n: Counter) -> dict[str, str]:
    """The English Wikipedia title for each Wikidata id, as Wikidata links them. An id with no English article is simply missing."""
    out: dict[str, str] = {}
    for i in range(0, len(items), 50):                            # the most ids one call may name
        got = api.get(WIKIDATA_URL, params={"action": "wbgetentities", "ids": "|".join(items[i:i + 50]), "props": "sitelinks", "sitefilter": "enwiki", "format": "json"})
        found = got.data.get("entities") if isinstance(got.data, dict) else None
        if got.error or not isinstance(found, dict):
            n["wikidata_calls_failed"] += 1
            break
        for item, e in found.items():
            link = ((e.get("sitelinks") or {}).get("enwiki") or {}) if isinstance(e, dict) and isinstance(e.get("sitelinks"), dict) else {}
            if item in items and _title(link.get("title")):
                out[item] = _title(link["title"])
    return out


def fetch_wikipedia(info: dict, cfg: dict, tracked: list[Tracked], today: dt.date, store: Store) -> str:
    """Daily views of each tracked person's English Wikipedia article. One call per person; titles are never guessed."""
    c = cfg["sources"]["wikipedia"]
    n = Counter()
    api = Api(make_http(c["delay_seconds"], c["max_requests"]))
    asked = [p for p in tracked if not p.article and p.wikidata]
    titles = wikidata_titles(api, [p.wikidata for p in asked], n) if asked else {}
    for p in asked:                                               # Wikidata not answering today: the title used last time still holds
        if p.wikidata not in titles and n["wikidata_calls_failed"] and p.id in store.views:
            titles[p.wikidata] = store.views[p.id]["article"]
    tracked = [p if p.article else p._replace(article=titles.get(p.wikidata, "")) for p in tracked]
    with_title = [p for p in tracked if p.article]
    info.update({"names": len(tracked), "no_article_title_on_record": len(tracked) - len(with_title), "asked": 0, "with_data": 0,
                 "not_found": 0, "days_received": 0, "requests": 0, "stopped": "", "http": {}, "counts": {},
                 "contact_in_user_agent": bool(os.environ.get("PL_CONTACT", "").strip()),
                 "note": "response shape follows Wikimedia's documentation; A5 could not confirm it with a live call"})
    info["titles_from_wikidata"] = sum(1 for p in asked if titles.get(p.wikidata))
    if not with_title:
        info.update({"requests": api.http.count, "http": dict(api.seen), "counts": dict(sorted(n.items()))})
        return ""
    start = (today - dt.timedelta(days=c["window_days"])).strftime("%Y%m%d")
    end = (today - dt.timedelta(days=1)).strftime("%Y%m%d")
    stop, failed_in_a_row = "", 0
    for p in with_title:
        if api.left <= 0:
            stop = f"request budget of {c['max_requests']} used up"
            break
        article = urllib.parse.quote(p.article.replace(" ", "_"), safe="")
        got = api.get(WIKI_URL.format(article=article, start=start, end=end))
        info["asked"] += 1
        if got.status == 404:
            info["not_found"] += 1                                # Wikimedia answers 404 when it has no views for the title and dates
            failed_in_a_row = 0
            continue
        if got.error or not isinstance(got.data, dict) or not isinstance(got.data.get("items"), list):
            n["unexpected_shape" if not got.error else "failed"] += 1
            failed_in_a_row += 1
            if got.status in (401, 403, 429):
                stop = f"HTTP {got.status} from Wikimedia: stopped for this run"
            elif failed_in_a_row >= 3:
                stop = f"three calls in a row failed (last: {got.error or 'unexpected shape'}): stopped for this run"
            if stop:
                break
            continue
        failed_in_a_row = 0
        days = {}
        for item in got.data["items"]:
            stamp = str(item.get("timestamp", "")) if isinstance(item, dict) else ""
            day = iso_date(f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}") if re.fullmatch(r"\d{8}(\d{2})?", stamp) else ""
            if day and day < today.isoformat() and _count(item.get("views")):
                days[day] = item["views"]
            else:
                n["rows_not_understood"] += 1
        if days:
            store.set_views(p.id, p.article, days)
            info["with_data"] += 1
            info["days_received"] += len(days)
    info.update({"requests": api.http.count, "stopped": stop, "http": dict(api.seen), "counts": dict(sorted(n.items()))})
    if stop:
        return f"{stop}; {info['with_data']} of {len(with_title)} articles read"
    if info["asked"] and not info["with_data"]:
        return (f"no article returned any views ({info['not_found']} of {info['asked']} answered 404): "
                "the endpoint or the title format may differ from the documentation")
    return ""


# ================================================================ the run

class SourceFailed(Exception):
    """A source could not do its job this run. The message holds counts and status codes only."""


def run_source(report: Report, name: str, fn) -> dict:
    """Run one source through the run report. Whatever it had counted is recorded even when it fails."""
    info: dict = {}

    def job():
        problem = fn(info)
        if problem:
            raise SourceFailed(problem)
        return {"skipped": False, **info}

    entry = report.run(name, job)
    if not entry.get("ok"):
        entry.update({"skipped": False, **info})
        report.sources[name] = entry
        report.save()
    return entry


def run(ledger: Path, days: int = 1, max_names: int | None = None, today: dt.date | None = None, config: Path | None = None,
        data_dir: Path | None = None, report_path: Path | None = None, env=None) -> Report:
    """Fetch every source that is switched on, merge into ledger/reaction.json, and return the run report."""
    env = os.environ if env is None else env
    ledger = Path(ledger)
    config = Path(config) if config else CONFIG / "reaction.yml"
    today = today or dt.datetime.now(UTC).date()
    report = Report(report_path)
    cfg = load_config(config)
    which = cfg["sources"]
    names = {"model": "reaction: tone model", BLUESKY: f"reaction: {BLUESKY}", YOUTUBE: f"reaction: {YOUTUBE}",
             WIKIPEDIA: f"reaction: {WIKIPEDIA}", "file": "reaction: totals file"}

    try:
        store = Store.load(ledger / "reaction.json")
    except StoreUnreadable as e:
        for key in ("model", BLUESKY, YOUTUBE, WIKIPEDIA):
            report.skip(names[key], f"not run: {e}")
        run_source(report, names["file"], lambda info: str(e))
        return report

    people = load_people(ledger)
    store.drop_other_phrases(people, cfg)
    interviews = load_interviews(ledger)
    tracked, who = choose_tracked(cfg, people, interviews, config.parent, Path(data_dir) if data_dir else DOCS_DATA, today, max_names)
    print(f"reaction: tracking {len(tracked)} people: " + ", ".join(p.name for p in tracked[:12]) + (" …" if len(tracked) > 12 else ""), flush=True)
    day_list = [(today - dt.timedelta(days=k)).isoformat() for k in range(1, max(1, min(31, days)) + 1)]   # whole UTC days only

    # The tone model is loaded only if a source that needs it is going to run: no model, no reading of posts.
    yt_gate = youtube_gate(cfg, env)
    tally, model_name = None, ""
    if which["bluesky"]["enabled"] or not yt_gate:
        box: dict = {}

        def load(info: dict) -> str:
            box["model"], described = load_classifier(env)
            info.update(described)
            return ""
        if run_source(report, names["model"], load).get("ok"):
            tally = Tally(box["model"], cfg["max_classified_per_run"])
            model_name = box["model"].name
    else:
        report.skip(names["model"], "not needed: no source that reads posts is switched on")

    if not which["bluesky"]["enabled"]:
        report.skip(names[BLUESKY], "switched off in pipeline/config/reaction.yml")
    elif tally is None:
        report.skip(names[BLUESKY], "not run: the tone model could not be loaded, so no posts were read")
    else:
        talks = interview_days(interviews, people, cfg, today, store)
        run_source(report, names[BLUESKY], lambda info: fetch_bluesky(info, cfg, tracked, day_list, store, tally, env, talks))

    if yt_gate:
        report.skip(names[YOUTUBE], yt_gate)
    elif tally is None:
        report.skip(names[YOUTUBE], "not run: the tone model could not be loaded, so no comments were read")
    else:
        run_source(report, names[YOUTUBE], lambda info: fetch_youtube(info, cfg, interviews, today, store, tally, env))

    if not which["wikipedia"]["enabled"]:
        report.skip(names[WIKIPEDIA], "switched off in pipeline/config/reaction.yml")
    else:
        run_source(report, names[WIKIPEDIA], lambda info: fetch_wikipedia(info, cfg, tracked, today, store))

    def save(info: dict) -> str:
        doc, removed = store.document(cfg, today, people, model_name)
        assert_totals_only(doc, people, cfg)                      # if this fails, nothing is written
        write_json(ledger / "reaction.json", doc)
        info.update({"people": len(doc["people"]), "interviews": len(doc["interviews"]), "attention": len(doc["attention"]),
                     "labelled_this_run": tally.used if tally else 0, "label_cap": cfg["max_classified_per_run"],
                     "rules_applied": removed, "who": who, "notes": store.notes})
        return ""
    run_source(report, names["file"], save)
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Fetch public reaction and keep daily totals in ledger/reaction.json.")
    ap.add_argument("--ledger", default=str(LEDGER), help="the ledger folder (default: ledger)")
    ap.add_argument("--days", type=int, default=1, help="how many whole UTC days back to read from Bluesky (default: 1, yesterday)")
    ap.add_argument("--max-names", type=int, default=None, help="track at most this many people this run (never more than the config allows)")
    ap.add_argument("--config", default=str(CONFIG / "reaction.yml"), help="the settings file (governments.yml is read from the same folder)")
    ap.add_argument("--data", default=str(DOCS_DATA), help="the built site data, for the most-linked people (default: docs/data)")
    ap.add_argument("--report", default="", help="where the run report is kept (default: docs/data/status.json)")
    ap.add_argument("--today", default="", help="treat this date (YYYY-MM-DD) as today; for tests")
    args = ap.parse_args(argv)
    if args.today and iso_date(args.today) != args.today:
        ap.error("--today must be a date like 2026-12-24")
    if not 1 <= args.days <= 31:
        ap.error("--days must be between 1 and 31")
    run(Path(args.ledger), days=args.days, max_names=args.max_names, today=dt.date.fromisoformat(args.today) if args.today else None,
        config=Path(args.config), data_dir=Path(args.data), report_path=Path(args.report) if args.report else None)
    return 0                                                      # reaction is optional: it never fails the daily refresh


if __name__ == "__main__":
    sys.exit(main())

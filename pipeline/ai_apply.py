#!/usr/bin/env python3
"""Apply: the gate between what the AI pass wrote and what the site publishes.

    python pipeline/ai_apply.py [--ledger ledger] [--check]

The scheduled Claude session writes its findings to ledger/ai/inbox/ and nothing else
(pipeline/AI.md, AGENT.md), checks them with `--check`, and commits only the inbox. The real
Apply runs in GitHub Actions: it checks every item against the rules below, does all the
arithmetic itself, stamps each accepted item "model, run date, not reviewed" and moves it into
the ledger. Anything that fails is noted in ledger/ai/rejected.jsonl with the reason and is not published.

`--check` is the dry run: the same checks, a line per item saying accepted or refused and why,
nothing written and nothing deleted. Exit status 0 unless it crashed. A check that needs the
network (reading a document to confirm a quote, opening an evidence link) and cannot reach it says
"will be checked when published" instead of refusing. `--offline` asks no site for anything.

The rules (each is marked RULE where it is enforced):

  scale      A verdict or status must be one of the values in schema.py.
  support    Every finding other than "no-evidence" / "not-rated" needs evidence, and a link the
             work file itself supplied is never evidence: not the interview being checked, not the
             document a promise was made in. A candidate fact-check cited as a link counts as a match.
  direction  If any matched fact-check or any figure comparison points the other way, only "mixed"
             or "no-evidence" is accepted, whatever else is cited. "supported" / "contradicted"
             need at least one thing pointing their way. "mixed" cannot rest only on evidence that
             all points one way. "no-evidence" lists no matches. A promise with a measurable target
             is "kept" or "broken" only as the stored figures say.
  arithmetic A figure comparison is worked out here from the stored series. The model supplies only
             the number the speaker said and the period; it must be a figure that is in the statement.
  candidates A matched fact-check or a series must be one the work file offered for that statement.
  links      Every link is http(s), plainly formed, and on a site in config/evidence_domains.yml
             (or a fact-checker in checkers.yml), or is one the work file itself supplied.
  opened     Every evidence link is opened by code (evidence.py). One that is gone, or that leads to a site
             off the list, refuses the item. One that will not let a program in is accepted and stored as unread.
  wording    `why` is at most 60 words, a summary at most 90. Nothing the model wrote (reasons,
             summaries, titles, evidence titles, even its own name) may use a word from
             config/ai.yml banned_words: the site never calls anyone dishonest. With no list, nothing runs.
  numbers    A number in a summary must be a count of the records it was written from, a year in
             them, or a figure written in one of them. A number in a `why` must be in the statement or
             promise, the matched fact-checks, the code's own comparison, or a cited page that code read.
  stale      An item must carry the `digest` of the work it was written from. If the records have
             changed since, it is dropped.
  ai block   An AI promise status is stored beside the promise, never over a tracker's rating.
  documents  A proposed promise must come from a document in config/documents.yml, its words must
             be found in that document by this code, and who made it comes from the list, not the model.
             Its deadline stands only if the quote itself gives it.

Exit status: 0 when the run finished, even if items were rejected (rejection is the check working).
1 if an inbox file could not be read as what it claims to be (it is moved to
ledger/ai/inbox/malformed/ so it cannot block later runs, and everything else is still applied),
or if the rules themselves could not be loaded (then nothing is applied at all).

Needs only requirements.txt (no numpy), so the scheduled session can run it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import unicodedata
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

import ai_queue  # noqa: E402
import common  # noqa: E402
import documents  # noqa: E402
import evidence as links  # noqa: E402
import figures  # noqa: E402
import ledger as ledger_store  # noqa: E402
import reading  # noqa: E402
import schema  # noqa: E402
from common import clean, http_url, iso_date, read_json, read_jsonl, write_json, write_jsonl  # noqa: E402
from reading import quote_problem  # noqa: E402,F401 - the check itself lives with the reader it depends on

REGISTER = "Promise ledger register"       # the same name as register.TRACKER
AI_VIA = "ai-pass"                         # promises the AI pass proposed; kept apart from register.py's own ("register")
SECTION = {"person": "people", "place": "places", "government": "governments"}
AGENT_EVIDENCE_KINDS = ("fact-check", "official", "earlier-statement")    # "official-data" is only ever made here
POSITIVE, NEGATIVE = {"true", "mostly-true"}, {"false", "mostly-false"}
NEITHER = {"mixed", "misleading", "unsupported"}     # findings that say neither "it is so" nor "it is not so"
TITLE_LIMIT = 60                           # AGENT.md: a proposed promise's title is at most 60 characters
NOTE_LIMIT = 80                            # and its deadline_note at most 80
NOT_YET = "will be checked when published"


class Malformed(Exception):
    """An inbox file that is not what AI.md says it should be."""


class RulesError(Exception):
    """The rule book could not be loaded. Nothing is checked without it: better no AI text than unscreened text."""


class Pending(Exception):
    """--check only: everything that could be checked here is in order, and the rest needs a site this session cannot reach."""


# ---------------------------------------------------------------- the rule book

def _yaml(path: Path, default):
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return default
    return default if data is None else data


def plain(text) -> str:
    """Text as the banned-word screen reads it: compatibility forms folded (NFKC), invisible format
    characters removed (a soft hyphen inside "liar" does not hide it), case folded, spaces single."""
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Cf")
    return " ".join(s.casefold().split())


def safe_url(url) -> bool:
    """RULE links: an http(s) address with nothing in it that a browser would read differently from
    this code: no backslash (browsers treat it as "/"), no space or control character, no user name,
    and a host made only of letters, digits, dots and hyphens."""
    if not isinstance(url, str) or not http_url(url):
        return False
    if "\\" in url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        return False
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower().rstrip(".")
    return not (u.username or u.password) and bool(re.fullmatch(r"[a-z0-9.-]+", host)) and "." in host


def _host(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".") if safe_url(url) else ""


class Rules:
    """Everything read from pipeline/config that Apply checks against."""

    def __init__(self, config: Path = common.CONFIG):
        config = Path(config)
        ai = _yaml(config / "ai.yml", None)
        banned = [plain(w) for w in (ai.get("banned_words") if isinstance(ai, dict) else None) or [] if plain(w)]
        if not banned:
            # RULE wording, failing closed: an empty or unreadable list would let "liar" through.
            raise RulesError(f"{config / 'ai.yml'} is missing, unreadable or lists no banned_words: no AI-written text is accepted without it")
        self.banned = sorted(set(banned), key=lambda w: (-len(w), w))
        self._banned = re.compile(r"(?<![^\W_])(?:" + "|".join(r"\s+".join(map(re.escape, w.split())) for w in self.banned) + r")(?![^\W_])")
        words = ai.get("max_words") or {}
        self.max_why = int(words.get("why", 60))
        self.max_summary = int(words.get("summary", 90))
        self.config = config
        self.limit_new = ai_queue.limits(config)["new_promises"]

        dom = _yaml(config / "evidence_domains.yml", {}) or {}
        self.domains: set[str] = set()
        for group, entries in dom.items():
            if group != "suffixes":
                self.domains |= {str(d).strip().lower().lstrip(".") for d in entries or [] if str(d).strip()}
        self.suffixes = {"." + str(s).strip().lower().lstrip(".") for s in dom.get("suffixes") or [] if str(s).strip()}

        # Fact-checkers' own sites, if the list is there. Read at run time; its absence is not an error.
        self.checker_sites: set[str] = set()
        raw = _yaml(config / "checkers.yml", {})
        entries = raw.get("checkers") if isinstance(raw, dict) else raw
        for e in entries or []:
            sites = [e] if isinstance(e, str) else (e.get("sites") or [e.get("site") or e.get("domain") or ""]) if isinstance(e, dict) else []
            sites = [sites] if isinstance(sites, str) else sites
            self.checker_sites |= {str(s).strip().lower().lstrip(".") for s in sites if str(s).strip()}

        govs = _yaml(config / "governments.yml", [])
        govs = govs.get("governments") if isinstance(govs, dict) else govs
        self.governments = {str(g["key"]): g for g in govs or [] if isinstance(g, dict) and g.get("key")}
        docs = _yaml(config / "documents.yml", [])
        docs = docs.get("documents") if isinstance(docs, dict) else docs
        self.documents = {str(d["url"]).strip(): d for d in docs or [] if isinstance(d, dict) and d.get("url")}
        topics = _yaml(config / "topics.yml", {})
        self.topics = {str(t.get("name")) for t in (topics.get("topics") if isinstance(topics, dict) else None) or [] if isinstance(t, dict)}

    # ---- links

    @staticmethod
    def _on(host: str, sites: set[str]) -> bool:
        return any(host == d or host.endswith("." + d) for d in sites)

    def is_checker(self, url: str) -> bool:
        return self._on(_host(url), self.checker_sites)

    def link_problem(self, url, supplied: set[str] = frozenset()) -> str:
        """RULE links. "" if the link may be published, otherwise why not."""
        if not safe_url(url):
            return f"{str(url)[:80]!r} is not a plainly formed http(s) link"
        if url in supplied:
            return ""
        host = _host(url)
        if self._on(host, self.domains) or self._on(host, self.checker_sites) or any(host.endswith(s) and host != s[1:] for s in self.suffixes):
            return ""
        return f"{host} is not on the list of allowed evidence sites"

    # ---- wording

    def banned_in(self, *texts) -> str:
        """RULE wording: the first banned word in any of the texts, or ""."""
        for text in texts:
            m = self._banned.search(plain(text))
            if m:
                return m.group(0)
        return ""

    def wording_problem(self, text, limit: int, what: str) -> str:
        """RULE wording. Length in words, and none of the banned words."""
        if not isinstance(text, str) or not text.strip():
            return f"{what} is missing"
        n = len(text.split())
        if n > limit:
            return f"{what} is {n} words; the limit is {limit}"
        w = self.banned_in(text)
        return f"{what} uses the banned word “{w}”" if w else ""

    def evidence(self, items, supplied: set[str], checker_urls: set[str] = frozenset(), never: dict | None = None) -> tuple[list[dict], str]:
        """The agent's evidence links, cleaned: (items, "") or ([], why the finding is rejected).

        `never` maps a link that may not be cited at all to the reason (the interview being checked,
        the document a promise was made in).
        """
        if items in (None, []):
            return [], ""
        if not isinstance(items, list):
            return [], "evidence is not a list"
        out, seen = [], set()
        for ev in items:
            if not isinstance(ev, dict):
                return [], "an evidence item is not an object"
            url, kind, title = ev.get("url"), ev.get("kind"), clean(ev.get("title"), 200)
            if isinstance(url, str) and url in (never or {}):
                return [], never[url]                  # RULE support
            why = self.link_problem(url, supplied)
            if why:
                return [], f"evidence link rejected: {why}"
            if not isinstance(kind, str) or kind not in AGENT_EVIDENCE_KINDS:
                return [], f"evidence kind {str(kind)[:30]!r} is not one of {', '.join(AGENT_EVIDENCE_KINDS)}"
            if not title:
                return [], "an evidence item has no title"
            w = self.banned_in(title)
            if w:
                return [], f"an evidence title uses the banned word “{w}”"
            # a fact-checker's article must not be passed off as an official source, nor the reverse
            checker = self.is_checker(url) or url in checker_urls
            if kind == "fact-check" and not checker:
                return [], f"{_host(url)} is not a listed fact-checker, so the link cannot be labelled fact-check"
            if kind == "official" and checker:
                return [], f"{_host(url)} is a fact-checker, so the link cannot be labelled official"
            if url not in seen:
                seen.add(url)
                out.append({"title": title, "url": url, "kind": kind})
        return out, ""


# ---------------------------------------------------------------- direction

def direction_problem(verdict: str, ratings: list[str], agrees: list[bool], own: int) -> str:
    """RULE support and direction for a statement. "" if the verdict can stand on what it cites.

    `ratings` are the matched fact-checks' ratings, `agrees` the code's figure comparisons, `own`
    the number of allowed links the model opened itself (never ones the work file supplied).
    """
    pos = sum(r in POSITIVE for r in ratings) + agrees.count(True)
    neg = sum(r in NEGATIVE for r in ratings) + agrees.count(False)
    mid = sum(r in NEITHER for r in ratings)          # "misleading" and "unsupported" back neither side: they can only back "mixed"
    rests = "; ".join(filter(None, ["fact-checks rated " + ", ".join(map(str, ratings)) if ratings else "",
                                    "figures that " + ", ".join("agree" if a else "do not agree" for a in agrees) if agrees else ""]))
    if verdict == "no-evidence":
        return "“no-evidence” cannot list matched fact-checks: if one is the same claim, it is evidence" if ratings else ""
    if not (pos or neg or mid or own):
        return f"“{verdict}” with nothing to rest on: it needs a matched fact-check, a figure comparison or an allowed link the work file did not supply"
    if verdict in ("supported", "contradicted"):
        against, toward = (neg, pos) if verdict == "supported" else (pos, neg)
        if against or mid:
            return f"direction: evidence points the other way ({rests}), so only “mixed” or “no-evidence” can stand"
        if not (toward or own):
            return f"direction: nothing cited points to “{verdict}” ({rests})"
    if verdict == "mixed" and not (mid or own or (pos and neg)):
        return f"direction: “mixed” cannot rest only on evidence that all points one way ({rests})"
    return ""


def statement_direction(st: dict, source_url: str = "", series_pages: set[str] = frozenset()) -> str:
    """The same rule applied to a statement as it is stored or published, for validate.py and build.py."""
    ai = st.get("ai")
    if not isinstance(ai, dict):
        return ""
    matches = [m for m in st.get("matches") or [] if isinstance(m, dict)]
    match_urls = {m.get("url") for m in matches}
    evidence = [e for e in ai.get("evidence") or [] if isinstance(e, dict)]
    agrees = [e["data"].get("agrees") for e in evidence if e.get("kind") == "official-data" and isinstance(e.get("data"), dict)]
    own = sum(1 for e in evidence if e.get("kind") != "official-data" and e.get("url") not in match_urls
              and e.get("url") != source_url and e.get("url") not in series_pages)
    return direction_problem(ai.get("verdict"), [m.get("rating") for m in matches], [a for a in agrees if isinstance(a, bool)], own)


# ---------------------------------------------------------------- numbers

def _subset_sums(counts) -> set[float]:
    """Every total that some of these counts add up to ("false or mostly false")."""
    sums = {0}
    for v in counts:
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            sums |= {s + v for s in sums}
    return {float(s) for s in sums if s}


def _year(value) -> set[float]:
    """Only the year of a date is a number a text may use: days and months are too small to tell apart from counts."""
    d = iso_date(value) or (str(value) if re.fullmatch(r"\d{4}(-\d{2}|-Q[1-4])?", str(value or "")) else "")
    return {float(d[:4])} if d else set()


def _in_text(*texts) -> set[float]:
    return {t["value"] for text in texts for t in figures.number_tokens(text if isinstance(text, str) else "")}


def _tally(records: list[dict], *fields) -> list[dict]:
    out = []
    for f in fields:
        t: dict = {}
        for r in records:
            key = (r.get(f) or "")[:4] if f in ("date", "made_on") else r.get(f)
            if key:
                t[key] = t.get(key, 0) + 1
        out.append(t)
    return out


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:[.,][0-9]+)*", plain(s))


def allowed_numbers(item: dict) -> set[float]:
    """RULE numbers: every number a summary of this work item may contain.

    (a) counts the code can derive: the basis counts, how many records each checker, rating label,
        rating, status, tracker and year has, and any sum of those within one grouping;
    (b) the year of every date in the records, those counted by year and not listed included (not the day or
        the month: "17" and "25" must not become available as counts because a record is dated the 17th);
    (c) every figure written in a record's text or title, or in the item's own name.
    """
    claims = [c for c in item.get("claims") or [] if isinstance(c, dict)]
    promises = [p for p in item.get("promises") or [] if isinstance(p, dict)]
    basis = item.get("basis") or {}
    nums: set[float] = set()
    b = [v for v in (basis.get("claims"), basis.get("promises")) if isinstance(v, (int, float)) and not isinstance(v, bool)]
    nums |= {float(v) for v in b} | {float(sum(b))} | {float(len(claims)), float(len(promises))}
    groupings: list[dict] = []
    counts = item.get("counts")
    if isinstance(counts, dict):                       # code-made counts over every record, when the queue supplied them
        for side in counts.values():
            groupings += [g for g in side.values() if isinstance(g, dict)] if isinstance(side, dict) else []
            for y in (side.get("by_year") or {}) if isinstance(side, dict) else ():
                nums |= _year(f"{y}-01-01")
    else:                                              # otherwise count the records the item lists
        groupings += _tally(claims, "rating", "rating_label", "checker", "date")
        groupings += _tally(promises, "status", "status_label", "tracker", "made_on")
    for g in groupings:
        nums |= _subset_sums(g.values())
    for c in claims:
        nums |= _year(c.get("date")) | _in_text(c.get("text"), c.get("title"))
    for p in promises:
        nums |= _year(p.get("made_on")) | _year(p.get("updated_on")) | _in_text(p.get("title"), p.get("quote"))
    nums |= _in_text(item.get("name"))
    nums.discard(0.0)
    return nums


_QUOTED = re.compile(r"“([^”]{3,})”|\"([^\"]{3,})\"|‘([^’]{3,})’")


def number_problem(text: str, allowed: set[float], record_texts: list[str],
                   what: str = "a count of the records, a year in them or a figure written in them") -> str:
    """RULE numbers. "" if every number in the text is allowed, otherwise the first that is not.

    Ordinals are not numbers (figures.number_tokens leaves them out). A quotation of at least three
    words that is word for word in the records is skipped: its figures are the record's, not the model's.
    """
    for tok in figures.number_tokens(_without_known_quotes(text, record_texts)):
        if tok["value"] == 0 or any(figures.same_number(tok["value"], a) for a in allowed):
            continue
        return f"the number “{tok['text']}” is not {what}"
    return ""


def _without_known_quotes(text: str, record_texts: list[str]) -> str:
    """The text without quotations of three words or more that are word for word in the records."""
    records = [" " + " ".join(_words(t)) + " " for t in record_texts if isinstance(t, str) and t]

    def drop_known_quote(m):
        inner = _words(next(g for g in m.groups() if g))
        return " " if len(inner) >= 3 and any(f" {' '.join(inner)} " in r for r in records) else m.group(0)
    return _QUOTED.sub(drop_known_quote, text or "")


# ---------------------------------------------------------------- one run

def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and not math.isinf(v)


class Run:
    def __init__(self, ledger: Path, rules: Rules, check: bool = False, http=None, online: bool = False):
        self.ledger, self.rules, self.check = Path(ledger), rules, check
        self.links = links.Links(http, online)
        self.reader = reading.Reader(http, keep=not check)
        self.reader.closed = "" if online else "there is no network on this run"
        self.ai = self.ledger / "ai"
        self.inbox = self.ai / "inbox"
        self.work = self.ai / "work"
        self.date = common.today()
        self.rejected: list[dict] = []
        self.done: list[Path] = []            # inbox files dealt with: deleted at the end
        self.malformed: list[tuple[Path, str]] = []
        self.models: set[str] = set()
        self.counts = {k: {"accepted": 0, "rejected": 0} for k in ("interviews", "summaries", "promises", "new_promises", "considered")}
        self.pending = 0                      # --check only: items that wait for a site this session cannot reach
        self.unread = ""                      # which links of the item just checked could not be read, and why (for the log)
        self.published: list[str] = []
        self.out_interviews: dict[str, dict] = {}
        self.out_summaries: dict | None = None
        self.out_assessments: dict | None = None
        self.out_history: list[dict] = []
        self.out_new: list[dict] = []
        self.out_considered: list[dict] = []
        self._series: dict | None = None
        self._claims: dict | None = None

    def series(self) -> dict:
        if self._series is None:
            self._series = figures.load_series(self.ledger)
        return self._series

    def claims(self) -> dict:
        if self._claims is None:
            self._claims = ledger_store.load_claims(self.ledger)
        return self._claims

    def reject(self, group: str, kind: str, ident, reason: str, text="") -> None:
        """Nothing is dropped silently: every refusal is on the record with its reason.

        The refused text itself is not republished in the public repository: at most its first 80
        characters are kept, and none at all when it was refused for its wording.
        """
        self.counts[group]["rejected"] += 1
        kept = "" if "banned word" in reason else clean(text if isinstance(text, str) else "")[:80]
        self.rejected.append({"run": self.date, "kind": kind, "id": str(ident)[:80], "reason": reason, "item": kept})
        print(f"  [refused]  {kind} {str(ident)[:80]}: {reason}", flush=True)

    def accept(self, group: str, kind: str, ident: str, note: str = "") -> None:
        self.counts[group]["accepted"] += 1
        print(f"  [accepted] {kind} {ident}" + (f": {note}" if note else ""), flush=True)

    def wait(self, kind: str, ident: str, what: str) -> None:
        self.pending += 1
        print(f"  [pending]  {kind} {ident}: {what}", flush=True)

    def _not_read(self) -> str:
        return f" (accepted, but not read by code: {self.unread})" if self.unread else ""

    def _open(self, cited: list[dict], mine: set[str]) -> tuple[list[links.Numbers], str]:
        """RULE opened. Opens every evidence link of one item and stamps it with the day code read it, or "".

        Returns (the numbers on the pages read, "") or ([], why the item is refused). `mine` are the links the
        model chose itself, as opposed to ones code supplied.
        """
        pages, shut, waiting = [], [], 0
        for e in cited:
            got = self.links.open(e["url"])
            if got.state == links.GONE:
                return [], f"evidence link {e['url'][:120]}: {got.why}"
            if got.state == links.READ and got.final and got.final != e["url"] and e["url"] in mine:
                problem = self.rules.link_problem(got.final)
                if problem:
                    return [], f"evidence link {e['url'][:120]} leads to another site: {problem}"
            e["opened"] = self.date if got.state == links.READ else ""
            if got.numbers:
                pages.append(got.numbers)
            if got.state != links.READ:
                shut.append(f"{_host(e['url'])}: {got.why}")
                waiting += got.state == links.NO_ANSWER and e["url"] in mine
        if waiting and self.check:
            raise Pending(f"{waiting} evidence link{'s' if waiting > 1 else ''} could not be opened here and {NOT_YET}")
        self.unread = "; ".join(dict.fromkeys(shut))
        return pages, ""

    def _reason(self, why: str, known: list[links.Numbers], records: list[str], cited: list[dict], mine: set[str], where: str) -> str:
        """RULE numbers and RULE opened for one `why`: "" or why the item is refused.

        A number that code already knows needs no page. Any other must be on a cited page that code read.
        """
        self.unread = ""
        text = _without_known_quotes(why, records)
        missing = links.missing_number(text, known)
        if missing and not cited:
            return f"`why`: the number “{missing}” is not {where}"
        pages, problem = self._open(cited, mine)
        if problem:
            return problem
        missing = missing and links.missing_number(text, known + pages)
        if missing:
            return f"`why`: the number “{missing}” is not {where}, nor on a cited page that was read" + (f" (not read: {self.unread})" if self.unread else "")
        return ""

    def _load(self, path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise Malformed(f"not readable as JSON ({type(e).__name__})") from e
        if not isinstance(data, dict):
            raise Malformed("the file is not a JSON object")
        model = data.get("model")
        if not isinstance(model, str) or not model.strip():
            raise Malformed("no `model` name: every accepted item has to say what wrote it")
        if self.rules.banned_in(model):                # RULE wording: the model's name is published too
            raise Malformed("the `model` name uses a banned word")
        data["model"] = clean(model, 120)
        return data

    # ------------------------------------------------------------ interviews

    def interview(self, path: Path) -> None:
        box = self._load(path)
        iid = box.get("id")
        if iid != path.stem or not re.fullmatch(r"iv_[A-Za-z0-9_.-]+", str(iid)):
            raise Malformed(f"`id` is {str(iid)[:40]!r} but the file is called {path.name}")
        if not isinstance(box.get("statements"), list):
            raise Malformed("`statements` is not a list")
        self.models.add(box["model"])
        self.done.append(path)                         # read and judged, whatever the outcome: it is not looked at again
        print(f"interview {iid}: {len(box['statements'])} statement(s) listed", flush=True)
        work = read_json(self.work / "interviews" / f"{iid}.json")
        if not isinstance(work, dict) or not isinstance(work.get("statements"), list):
            return self.reject("interviews", "interview", iid, "there is no work file for this interview")
        # RULE stale: statement numbers only mean something for the transcript they were read from.
        if not work.get("digest") or box.get("digest") != work.get("digest"):
            why = ("the inbox file does not carry the work file's `digest`" if not box.get("digest")
                   else "the transcript has changed since this was written (digest differs)")
            return self.reject("interviews", "interview", iid, why)
        script = read_json(self.ledger / "transcripts" / f"{iid}.json")
        if isinstance(script, dict) and script.get("digest") != work.get("digest"):
            return self.reject("interviews", "interview", iid, "ledger/transcripts and the work file do not agree (digest differs)")
        statements = (script or work)["statements"]
        by_i = {s.get("i"): s for s in work["statements"] if isinstance(s, dict)}
        person = {s.get("name"): s.get("person_id") for s in work.get("speakers") or [] if isinstance(s, dict)}

        judged: dict[int, tuple[list, dict]] = {}
        listed = waiting = 0
        for item in box["statements"]:
            i = item.get("i") if isinstance(item, dict) else None
            ident = f"{iid}#{i if isinstance(i, int) else '?'}"
            if not isinstance(item, dict) or isinstance(i, bool) or not isinstance(i, int) or i not in by_i:
                self.reject("interviews", "interview-statement", ident, "`i` is not the number of a statement in the work file")
                continue
            if item.get("checkworthy") is False:
                continue                               # the agent says it is not a checkable claim: nothing to publish
            listed += 1
            if i in judged:
                self.reject("interviews", "interview-statement", ident, "this statement is listed twice")
                continue
            try:
                result, why = self._statement(item, by_i[i], work, box["model"])
            except Pending as wait:
                listed, waiting = listed - 1, waiting + 1
                self.wait("interview-statement", ident, f"{item['verdict']}; {wait}")
                continue
            if why:
                self.reject("interviews", "interview-statement", ident, why, item.get("why"))
            else:
                judged[i] = result
                self.accept("interviews", "interview-statement", ident, result[1]["verdict"] + self._not_read())

        if listed and not judged:
            # Publishing the page with every finding missing would hide that the checks failed.
            return self.reject("interviews", "interview", iid, "every listed statement was rejected, so nothing was published; it stays in the queue")

        excerpts = work.get("licence") != "open"       # anything not plainly open is treated as excerpts
        out = []
        for s in statements:
            i = s.get("i")
            rec = {"i": i}
            if _is_number(s.get("t")):
                rec["t"] = s["t"]
            rec.update({"speaker": s.get("speaker", ""), "person_id": person.get(s.get("speaker")), "text": s.get("text", "")})
            if i in judged:
                rec.update({"checkworthy": True, "matches": judged[i][0], "ai": judged[i][1]})
            elif excerpts:
                continue                               # only the checked statements of a non-open transcript are published
            else:
                rec.update({"checkworthy": False, "matches": [], "ai": None})
            out.append(rec)

        record = {"id": iid, "title": work.get("title", ""), "date": work.get("date", ""), "outlet": work.get("outlet", ""),
                  "source_url": work.get("source_url", ""), "licence": "open" if not excerpts else "excerpts",
                  "speakers": work.get("speakers") or [], "summary": "", "model": box["model"], "generated": common.now_iso(),
                  "digest": work["digest"], "statements": out}
        if work.get("country"):
            record["country"] = work["country"]
        if waiting and box.get("summary"):               # its counts can only be checked once every finding has been
            self.wait("interview-summary", iid, NOT_YET)
        else:
            record["summary"] = self._interview_summary(box.get("summary"), record, len(statements), iid)
        self.out_interviews[iid] = record
        self.published.append(iid)

    def _statement(self, item: dict, st: dict, work: dict, model: str) -> tuple[tuple[list, dict] | None, str]:
        """Check one finding. Returns ((matches, ai block), "") or (None, reason)."""
        R = self.rules
        verdict = item.get("verdict")
        if not isinstance(verdict, str) or verdict not in schema.AI_VERDICTS:          # RULE scale
            return None, f"verdict {str(verdict)[:30]!r} is not on the scale ({', '.join(schema.AI_VERDICTS)})"
        why = R.wording_problem(item.get("why"), R.max_why, "`why`")
        if why:
            return None, why
        conf = item.get("confidence")
        if conf is not None:
            if not _is_number(conf):
                return None, f"confidence {str(conf)[:30]!r} is not a number"
            conf = round(min(1.0, max(0.0, float(conf))), 3)     # clamped to 0..1

        cands = {c.get("claim_id"): c for c in st.get("candidates") or [] if isinstance(c, dict)}
        by_url = {c.get("url"): cid for cid, c in cands.items()}
        offered = {s.get("key"): s for s in st.get("series") or [] if isinstance(s, dict)}
        source = work.get("source_url") or ""

        # RULE support: a candidate fact-check cited as a link is a match, and is treated as one.
        ids = item.get("matches") or []
        evidence_in = item.get("evidence") or []
        if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
            return None, "`matches` is not a list of claim ids"
        if not isinstance(evidence_in, list):
            return None, "evidence is not a list"

        def candidate_link(e) -> bool:
            return isinstance(e, dict) and isinstance(e.get("url"), str) and e["url"] in by_url
        ids = ids + [by_url[e["url"]] for e in evidence_in if candidate_link(e)]
        evidence_in = [e for e in evidence_in if not candidate_link(e)]

        # RULE candidates: only fact-checks the code itself found close to this statement,
        # each read again from the ledger so that its rating is today's, not the work file's.
        matches = []
        for cid in dict.fromkeys(ids):
            c = cands.get(cid)
            if not c:
                return None, f"match {cid[:20]} is not among this statement's candidates"
            now = self.claims().get(cid) or {}
            c = {**c, **{k: now[k] for k in ("text", "speaker", "rating", "rating_label", "checker", "url", "reviewed_on") if k in now}}
            if not safe_url(c.get("url")) or c.get("rating") not in schema.RATINGS:
                return None, f"candidate {cid[:20]} has no usable link or rating"
            matches.append({k: c.get(k, "") for k in ("claim_id", "sim", "text", "speaker", "rating", "rating_label", "checker", "url", "reviewed_on")})

        # RULE arithmetic: the published figure, the tolerance and whether they agree are all worked out here
        data = item.get("data") or []
        if not isinstance(data, list):
            return None, "`data` is not a list"
        comparisons, scales = [], []
        for d in data:
            if not isinstance(d, dict):
                return None, "a `data` item is not an object"
            key = d.get("series")
            if not isinstance(key, str) or key not in offered:
                return None, f"series {str(key)[:40]!r} is not among this statement's candidate series"
            stored = self.series().get(key)
            if not stored:
                return None, f"series {key!r} is not in ledger/series, so nothing can be compared"
            if not safe_url(stored.get("page_url")):
                return None, f"series {key!r} has no source page to link to"
            value, problem = figures.resolve_claimed(stored, d.get("claimed"), st.get("text", ""))
            if value is None:
                return None, f"series {key}: {problem}"
            cmp = figures.compare(stored, value, d.get("period"))
            if cmp["agrees"] is None:
                return None, f"series {key}: {cmp.get('reason', 'no comparison could be made')}"
            cmp.pop("reason", None)
            name = clean(stored.get("name"), 160) or key
            publisher = clean(stored.get("publisher"), 60)
            comparisons.append({"kind": "official-data", "title": f"{name} ({publisher})" if publisher and publisher not in name else name,
                                "url": stored["page_url"], "data": cmp})
            scales.append(figures.series_unit(stored.get("units"))["scale"])

        # RULE links, and RULE support: the interview being checked is never evidence about itself
        supplied = {s.get("page_url") for s in offered.values() if s.get("page_url")}
        never = {source: "the interview itself cannot be cited as evidence for what was said in it"} if source else {}
        cited, problem = R.evidence(evidence_in, supplied, never=never)
        if problem:
            return None, problem
        own = [e for e in cited if e["url"] not in supplied]           # only links the work file did not supply count

        # RULE support and direction
        agrees = [c["data"]["agrees"] for c in comparisons]
        problem = direction_problem(verdict, [m["rating"] for m in matches], agrees, len(own))
        if problem:
            return None, problem

        # RULE numbers: every number in the reason is one the code can see
        values, dates = [], [work.get("date"), *[m["reviewed_on"] for m in matches]]
        for c, scale in zip(comparisons, scales):
            d = c["data"]
            mine = [d["claimed"], d["published"], d["tolerance"], round(abs(d["claimed"] - d["published"]), 6)]
            values += mine + [round(x * scale, 6) for x in mine]       # 198.5 (thousand) may be written 198,500
            dates += [d["period"], d.get("stated_period")]
        known = [links.Numbers("\n".join([st.get("text", ""), *[m["text"] for m in matches], *[m["rating_label"] for m in matches],
                                          *[c["title"] for c in comparisons]])), links.Known(values, dates)]

        evidence = list(comparisons)
        have = {e["url"] for e in evidence}
        for m in matches:
            if m["url"] not in have:
                have.add(m["url"])
                label = m["rating_label"] or m["rating"]
                evidence.append({"kind": "fact-check", "title": clean(f"{m['checker']}: {label}" if m["checker"] else f"Fact-check: {label}", 200), "url": m["url"]})
        evidence += [e for e in cited if e["url"] not in have]
        problem = self._reason(item["why"], known, [st.get("text", "")] + [m["text"] for m in matches], evidence, {e["url"] for e in own},
                               "in the statement, the matched fact-checks or the code's comparison")
        if problem:
            return None, problem
        ai = {"verdict": verdict, "confidence": conf, "why": clean(item["why"]), "evidence": evidence,
              "model": model, "run": self.date, "reviewed": False}       # the stamp every accepted item carries
        problems = schema.check_ai_statement({"ai": ai})
        if problems:
            return None, "; ".join(problems)
        return (matches, ai), ""

    def _interview_summary(self, text, record: dict, total: int, iid: str) -> str:
        """The optional summary of an interview. A bad one is left out; the findings are still published."""
        if text in (None, ""):
            return ""
        R = self.rules
        why = R.wording_problem(text, R.max_summary, "the summary")
        if not why:
            # Its counts must be the counts of what is actually being published, after rejections.
            checked = [s for s in record["statements"] if s.get("ai")]
            verdicts = {v: sum(1 for s in checked if s["ai"]["verdict"] == v) for v in schema.AI_VERDICTS}
            allowed = {float(total), float(len(checked)), float(total - len(checked)), float(len(record["speakers"])),
                       float(sum(1 for s in checked if s.get("matches")))}
            allowed |= _subset_sums(verdicts.values()) | _year(record.get("date"))
            d = iso_date(record.get("date"))
            allowed |= {float(int(d[8:]))} if d else set()           # "on 30 November 2026": the interview's own day
            texts = [record.get("title", ""), record.get("outlet", "")] + [s.get("text", "") for s in record["statements"]]
            allowed |= _in_text(*texts)
            why = number_problem(text, allowed, texts, "a count of the findings, the interview's date or a figure in a published statement")
        if why:
            self.reject("interviews", "interview-summary", iid, why, text)
            self.counts["interviews"]["rejected"] -= 1     # counted as a note, not as a rejected finding
            return ""
        return clean(text)

    # ------------------------------------------------------------ summaries

    def summaries(self, path: Path) -> None:
        box = self._load(path)
        if not isinstance(box.get("items"), list):
            raise Malformed("`items` is not a list")
        self.models.add(box["model"])
        self.done.append(path)
        print(f"summaries: {len(box['items'])} item(s)", flush=True)
        work = {(w.get("kind"), w.get("id")): w for w in (read_json(self.work / "summaries.json") or {}).get("items") or [] if isinstance(w, dict)}
        stored = read_json(self.ai / "summaries.json")
        stored = stored if isinstance(stored, dict) else {}
        for sec in SECTION.values():
            if not isinstance(stored.get(sec), dict):
                stored[sec] = {}
        R, seen = self.rules, set()
        for item in box["items"]:
            kind, ident = (item.get("kind"), item.get("id")) if isinstance(item, dict) else (None, None)
            if not isinstance(kind, str) or not isinstance(ident, str):
                self.reject("summaries", "summary", "?", "`kind` and `id` must be text")
                continue
            name = f"{kind}:{ident}"
            w = work.get((kind, ident))
            if kind not in SECTION or w is None:
                self.reject("summaries", "summary", name, "this is not an item in the current work file")
                continue
            if (kind, ident) in seen:
                self.reject("summaries", "summary", name, "this item is listed twice")
                continue
            if not w.get("digest") or item.get("digest") != w.get("digest"):     # RULE stale
                self.reject("summaries", "summary", name, "stale: its digest is not the digest of the current records")
                continue
            why = R.wording_problem(item.get("text"), R.max_summary, "the summary")
            if not why:
                texts = [w.get("name", "")] + [c.get("text", "") for c in w.get("claims") or []] + \
                        [p.get(f, "") for p in w.get("promises") or [] for f in ("title", "quote")]
                why = number_problem(item["text"], allowed_numbers(w), texts)
            if why:
                self.reject("summaries", "summary", name, why, item.get("text"))
                continue
            seen.add((kind, ident))
            stored[SECTION[kind]][ident] = {"text": clean(item["text"]), "model": box["model"], "generated": common.now_iso(),
                                            "basis": w.get("basis") or {}, "digest": w["digest"], "run": self.date, "reviewed": False}
            self.accept("summaries", "summary", name)
        if seen:
            self.out_summaries = {sec: dict(sorted(stored[sec].items())) for sec in SECTION.values()}

    # ------------------------------------------------------------ promises

    def promises(self, path: Path) -> None:
        box = self._load(path)
        items, new, considered = box.get("items", []), box.get("new", []), box.get("considered", [])
        if not isinstance(items, list) or not isinstance(new, list):
            raise Malformed("`items` or `new` is not a list")
        self.models.add(box["model"])
        self.done.append(path)
        print(f"promises: {len(items)} assessment(s), {len(new)} proposed", flush=True)
        # The promise as the ledger holds it now, with its figures looked up afresh: not yesterday's work file.
        current = {w["id"]: w for w in ai_queue.promise_items(self.ledger, self.rules.config)}
        stored = read_json(self.ai / "promise_assessments.json")
        stored = stored if isinstance(stored, dict) else {}
        changed, seen = False, set()
        for item in items:
            pid = item.get("id") if isinstance(item, dict) else None
            if not isinstance(pid, str):
                self.reject("promises", "promise", "?", "`id` must be text")
                continue
            w = current.get(pid)
            if w is None:
                self.reject("promises", "promise", pid, "this is not a promise in the ledger's own register")
                continue
            if pid in seen:
                self.reject("promises", "promise", pid, "this promise is listed twice")
                continue
            if item.get("digest") != w["digest"]:      # RULE stale
                self.reject("promises", "promise", pid, "stale: its digest is not the digest of the current record")
                continue
            try:
                result, why = self._assessment(item, w)
            except Pending as wait:
                self.wait("promise", pid, f"{item['status']}; {wait}")
                continue
            if why:
                self.reject("promises", "promise", pid, why, item.get("why"))
                continue
            seen.add(pid)
            before = stored.get(pid) if isinstance(stored.get(pid), dict) else {}
            # RULE ai block: this file sits beside the promise. promises.jsonl and any tracker's rating are not touched.
            stored[pid] = {**result, "model": box["model"], "run": self.date, "reviewed": False, "digest": w["digest"]}
            if before.get("status") != result["status"]:         # the site shows how AI assessments moved
                self.out_history.append({"id": pid, "date": self.date, "status": result["status"], "status_label": "AI-assessed",
                                         "title": result["why"][:100], "url": "", "kind": "ai-assessment"})
            changed = True
            self.accept("promises", "promise", pid, result["status"] + self._not_read())
        if changed:
            self.out_assessments = dict(sorted(stored.items()))
        self._new_promises(new, considered, box["model"])

    def _assessment(self, item: dict, w: dict) -> tuple[dict | None, str]:
        """Check one promise assessment against the promise as the ledger holds it. ({status, why, evidence}, "") or (None, reason)."""
        R = self.rules
        status = item.get("status")
        if not isinstance(status, str) or status not in schema.STATUSES:        # RULE scale
            return None, f"status {str(status)[:30]!r} is not on the scale ({', '.join(schema.STATUSES)})"
        why = R.wording_problem(item.get("why"), R.max_why, "`why`")
        if why:
            return None, why
        pair = w.get("pair") if isinstance(w.get("pair"), dict) else {}
        series = pair.get("series") or {}
        page = series.get("page_url") if safe_url(series.get("page_url")) else ""
        supplied = {u for u in (w.get("tracker_url"), page) if u}
        # RULE support: the document the promise was made in says what was promised, not what happened
        never = {u: "the document the promise was made in cannot be cited as evidence of whether it was kept" for u in (w.get("source_made"),) if u}
        cited, problem = R.evidence(item.get("evidence"), supplied, never=never)
        if problem:
            return None, problem
        own = [e for e in cited if e["url"] not in supplied]
        outcome = pair.get("outcome") or {}
        met = outcome.get("met")
        # RULE direction: where the promise named a number and the deadline has passed, the stored figures decide
        if met is False and status == "kept":
            return None, f"“kept”, but the stored figure {outcome.get('figure')} misses the target of {pair.get('target_value')} ({pair.get('target_direction')})"
        if met is True and status == "broken":
            return None, f"“broken”, but the stored figure {outcome.get('figure')} meets the target of {pair.get('target_value')} ({pair.get('target_direction')})"
        if status in ("kept", "broken") and met is None and not own:
            return None, (f"“{status}” before the stored figures can settle it: it needs an allowed evidence link that is not the promise's own document"
                          if pair else f"“{status}” with no evidence: it needs an allowed link that is not the promise's own document")
        if status != "not-rated" and not own and not (pair and series.get("latest")):       # RULE support
            return None, f"“{status}” with no evidence: only “not-rated” may stand without an allowed link or a stored comparison"
        # RULE numbers and RULE opened
        scale = figures.series_unit(series.get("units"))["scale"]
        values, dates = [], [w.get("made_on"), w.get("deadline"), pair.get("deadline")]
        if _is_number(pair.get("target_value")):
            values.append(pair["target_value"])
        for fig in (series.get("at_made"), series.get("at_deadline"), series.get("latest"), outcome.get("figure")):
            if isinstance(fig, list) and len(fig) == 2 and _is_number(fig[1]):
                values.append(fig[1])
                dates.append(fig[0])
        values += [round(v * scale, 6) for v in values]            # 13,581 (thousand jobs) may be written 13.581 million
        known = [links.Numbers("\n".join([w.get("quote", ""), w.get("title", "")])), links.Known(values, dates)]
        evidence = ([{"title": clean(series.get("name"), 200) or "Official series", "url": page, "kind": "official"}] if page else [])
        evidence += [e for e in cited if e["url"] != page]
        problem = self._reason(item["why"], known, [w.get("quote", "")], evidence, {e["url"] for e in own}, "in the promise, its target or the stored figures")
        if problem:
            return None, problem
        return {"status": status, "why": clean(item["why"]), "evidence": evidence}, ""

    def _offered(self) -> dict[str, dict]:
        """The sentences documents.py put in front of the reader: {id: {"quote", "where", "source_made"}}."""
        listed = (read_json(self.work / "documents.json") or {}).get("documents") or []
        return {c["id"]: {"quote": c.get("quote", ""), "where": documents.told_place(c.get("where", ""), d.get("title", ""), d.get("made_by", "")), "source_made": d.get("url", "")}
                for d in listed if isinstance(d, dict) for c in d.get("candidates") or [] if isinstance(c, dict) and c.get("id")}

    def _candidate(self, item: dict, offered: dict[str, dict]) -> tuple[dict, str]:
        """A proposal that names a candidate, with the candidate's own quote, document and place filled in from the work file."""
        cid = item["candidate"]
        if not isinstance(cid, str) or not re.fullmatch(r"d_[0-9a-f]{12}", cid):
            return item, f"`candidate` {str(cid)[:40]!r} is not a candidate id"
        found = offered.get(cid)
        if found is None:
            given = item.get("source_made"), item.get("quote")
            if all(isinstance(x, str) for x in given) and common.make_id("d", *given) == cid:
                return item, ""                       # the work file has moved on, but the item carries the very words the id was made from
            return item, f"{cid} is not in the current work file (ledger/ai/work/documents.json); it can be proposed again when it is offered again"
        if common.make_id("d", found["source_made"], found["quote"]) != cid:
            return item, f"the work file's words for {cid} are not the ones its id was made from"
        # RULE wording: a document's own heading may hold a word this site does not use of anyone ("What lies ahead"): then the place is left out
        where = "" if self.rules.banned_in(found["where"]) else found["where"]
        return {**item, **found, "where": where}, ""

    def _new_promises(self, new: list, considered, model: str) -> None:
        """RULE documents: promises proposed from the listed documents, for the ledger's own register."""
        R = self.rules
        held, offered = documents.Held(self.ledger), self._offered()
        ids = set(ledger_store.load_promises(self.ledger))
        named: set[str] = set()
        taken = 0                                      # accepted, or waiting for a document this session cannot reach
        for item in new:
            if not isinstance(item, dict):
                self.reject("new_promises", "new-promise", "?", "the item is not an object")
                continue
            title = clean(item.get("title") if isinstance(item.get("title"), str) else "")
            name, why, doc = title[:60] or str(item.get("candidate") or "?")[:60], "", None
            if "candidate" in item:
                named.add(str(item["candidate"]))
                item, why = self._candidate(item, offered)
            who, sha = {}, ""
            if not why:
                who, doc, why = self._new_problem(item, title, held)
            if why in ("", NOT_YET) and taken >= R.limit_new:
                why = f"over the limit of {R.limit_new} new promises in one run"
            if why == NOT_YET:
                taken += 1
                self.wait("new-promise", name, f"the document could not be read here; the quote {NOT_YET}")
                continue
            if why:
                self.reject("new_promises", "new-promise", name, why, item.get("quote"))
                continue
            sha = hashlib.sha1(doc.normed.encode("utf-8")).hexdigest()
            where = clean(item.get("where") if isinstance(item.get("where"), str) else "", 60)
            topic = item.get("topic") if isinstance(item.get("topic"), str) and item.get("topic") in R.topics else ""
            deadline, note, dropped = self._deadline(item, who)
            # Who made the promise, for which government or place, and when: from the hand-kept list, never from the model.
            rec = schema.promise(title=title, made_by=who["made_by"], status_label="", tracker=REGISTER, url=item["source_made"],
                                 quote=item["quote"], made_on=who["made_on"], country=who["country"], party=who["party"], gov=who["gov"],
                                 level=who["level"], area=who["area"], topic=topic, via=AI_VIA, source_made=item["source_made"], uid=_slug(title),
                                 said_in=", ".join(x for x in (who["title"], where) if x), deadline=deadline, deadline_note=note)
            if who["government"]:
                rec["government"] = who["government"]
            if who["date_note"]:
                rec["date_note"] = who["date_note"]
            problems = schema.check_promise(rec)
            if rec["id"] in ids:
                problems.append("a promise with this title from this document is already in the register")
            if R.banned_in(rec["said_in"]):
                problems.append("the document's title in config/documents.yml uses a banned word")
            if problems:
                self.reject("new_promises", "new-promise", name, "; ".join(problems), item.get("quote"))
                continue
            # Kept: the quote, a fingerprint of the document it was found in, and the day it was checked. Never the document.
            rec["added_by"] = {"model": model, "run": self.date, "reviewed": False, "quote_checked": True,
                               "document_sha1": sha, "checked_on": self.date}
            taken += 1
            ids.add(rec["id"])
            held.add(rec)
            self.out_new.append(rec)
            if dropped:
                self.rejected.append({"run": self.date, "kind": "new-promise-deadline", "id": name[:80], "reason": dropped, "item": ""})
            self.accept("new_promises", "new-promise", name, dropped)
        self._considered(considered, named, held)

    def _considered(self, considered, named: set[str], held: documents.Held) -> None:
        """The ids the reader looked at and passed over: kept as id and date only, so that they are not offered again."""
        if not isinstance(considered, list):
            return self.reject("considered", "considered", "?", "`considered` is not a list of candidate ids")
        fresh = []
        for cid in considered:
            if not isinstance(cid, str) or not re.fullmatch(r"d_[0-9a-f]{12}", cid):
                self.reject("considered", "considered", cid if isinstance(cid, str) else "?", "this is not a candidate id")
            elif cid not in named and cid not in held.considered:      # one that was proposed too is judged as a proposal
                held.considered.add(cid)
                fresh.append({"id": cid, "date": self.date})
        if fresh:
            self.out_considered += fresh
            self.counts["considered"]["accepted"] += len(fresh)
            print(f"  [accepted] considered: {len(fresh)} candidate(s) passed over, not to be offered again", flush=True)

    def _deadline(self, item: dict, who: dict) -> tuple[str, str, str]:
        """RULE documents: (deadline, deadline_note, what was dropped and why). A deadline the quote does not give is dropped; the promise stays."""
        note = clean(item.get("deadline_note") if isinstance(item.get("deadline_note"), str) else "")
        given, quote = item.get("deadline"), clean(item["quote"])
        if given in (None, ""):
            return "", note, ""
        office = (self.rules.governments.get(who["gov"]) or {}).get("start")
        problem = documents.deadline_problem(given if isinstance(given, str) else "", quote, who["made_on"], iso_date(office))
        if not problem:
            return iso_date(given), note, ""
        if links.missing_number(note, [links.Numbers(quote), links.Known(dates=[who["made_on"]])]):
            note = ""                                  # "end of 2030" must not outlive the deadline it explained
        return "", note, f"deadline {str(given)[:20]} dropped: {problem}"

    def _new_problem(self, item: dict, title: str, held: documents.Held) -> tuple[dict, reading.Doc | None, str]:
        """(who made it, the document, "") if the proposal can be accepted, else ({}, None, why not)."""
        R = self.rules

        def no(why):
            return {}, None, why
        doc = R.documents.get(item.get("source_made")) if isinstance(item.get("source_made"), str) else None
        if doc is None:
            return no(f"source_made {str(item.get('source_made'))[:80]!r} is not the address of a document in config/documents.yml")
        if not safe_url(item["source_made"]):
            return no("the document's address is not a plainly formed http(s) link")
        who, problem = documents.maker(doc, R.governments)
        if problem:
            return no(problem)
        quote = clean(item.get("quote") if isinstance(item.get("quote"), str) else "")
        if not documents.MIN_QUOTE <= len(quote) <= documents.MAX_QUOTE:
            return no(f"the quote is {len(quote)} characters; it must be {documents.MIN_QUOTE} to {documents.MAX_QUOTE}")
        if held.same(documents.owner(who), quote):
            return no("a promise with the same quote is already in the ledger for this government or place")
        if not title or len(title) > TITLE_LIMIT:
            return no(f"the title is {len(title)} characters; it must be 1 to {TITLE_LIMIT}")
        for field in ("where", "deadline_note"):
            if item.get(field) not in (None, "") and not isinstance(item[field], str):
                return no(f"`{field}` is not text")
        note = clean(item.get("deadline_note") or "")
        if len(note) > NOTE_LIMIT:
            return no(f"`deadline_note` is {len(note)} characters; it must be at most {NOTE_LIMIT}")
        w = R.banned_in(title, item.get("where") or "", note)                                    # RULE wording
        if w:
            return no(f"the title, `where` or `deadline_note` uses the banned word “{w}”")
        deadline, note, _dropped = self._deadline(item, who)
        for what, said in (("the title", title), ("`deadline_note`", note)):                      # RULE numbers
            number = links.missing_number(said, [links.Numbers(quote), links.Known(dates=[deadline, who["made_on"]])])
            if number:
                return no(f"{what}: the number “{number}” is not in the quote" + (" or the deadline" if deadline else ""))
        got = self.reader.read(doc)
        if got.doc is None:
            # RULE documents: no quote goes in on the model's word alone. Refused now, it can be proposed again.
            return no(NOT_YET if self.check else f"document could not be read on this run ({got.why})")
        problem = got.doc.quote_problem(quote)
        return no(problem) if problem else (who, got.doc, "")

    # ------------------------------------------------------------ doing it

    def collect(self) -> None:
        jobs = [(p, self.interview) for p in sorted((self.inbox / "interviews").glob("*.json"))]
        jobs += [(self.inbox / "summaries.json", self.summaries), (self.inbox / "promises.json", self.promises)]
        for path, fn in jobs:
            if not path.is_file():
                continue
            marks = (len(self.done), len(self.out_new), len(self.out_history), len(self.published), len(self.rejected),
                     json.dumps(self.counts), len(self.out_considered))
            try:
                fn(path)
            except Exception as e:  # noqa: BLE001 - one odd value in one file must never stop the others, today or tomorrow
                why = str(e) if isinstance(e, Malformed) else f"it could not be processed ({type(e).__name__})"
                # nothing half-done from this file is kept
                del self.done[marks[0]:], self.out_new[marks[1]:], self.out_history[marks[2]:], self.rejected[marks[4]:]
                for iid in self.published[marks[3]:]:
                    self.out_interviews.pop(iid, None)
                del self.published[marks[3]:]
                self.counts = json.loads(marks[5])
                del self.out_considered[marks[6]:]
                if fn == self.summaries:
                    self.out_summaries = None
                if fn == self.promises:
                    self.out_assessments = None
                self.malformed.append((path, why))
                self.rejected.append({"run": self.date, "kind": "inbox-file", "id": str(path.relative_to(self.inbox)),
                                      "reason": f"malformed: {why}", "item": ""})
                print(f"  [MALFORMED] {path.relative_to(self.inbox)}: {why}", flush=True)

    def summary_line(self) -> dict:
        c = self.counts
        return {"run": self.date, "at": common.now_iso(), "models": sorted(self.models),
                "interviews": {"published": sorted(self.published), **c["interviews"]},
                "summaries": c["summaries"], "promises": c["promises"], "new_promises": c["new_promises"], "considered": c["considered"],
                "links": self.links.counts(), "malformed": [str(p.relative_to(self.inbox)) for p, _ in self.malformed]}

    def write(self) -> None:
        for iid, rec in self.out_interviews.items():
            write_json(self.ledger / "interviews" / f"{iid}.json", rec)
        if self.out_summaries is not None:
            write_json(self.ai / "summaries.json", self.out_summaries)
        if self.out_assessments is not None:
            write_json(self.ai / "promise_assessments.json", self.out_assessments)
        if self.out_new:
            ledger_store.upsert_promises(self.out_new, via=AI_VIA, root=self.ledger, complete=False)
        if self.out_considered:
            path = self.ai / "considered.jsonl"
            write_jsonl(path, read_jsonl(path) + self.out_considered)
        if self.out_history:
            # after upsert_promises, which rewrites the same file; kept in ledger.py's order (id, date, kind)
            hist = read_jsonl(self.ledger / "promise_history.jsonl")
            have = {(h.get("id"), h.get("date"), h.get("kind"), h.get("status")) for h in hist}
            hist += [h for h in self.out_history if (h["id"], h["date"], h["kind"], h["status"]) not in have]
            hist.sort(key=lambda h: (h["id"], h.get("date", ""), h.get("kind", "")))
            write_jsonl(self.ledger / "promise_history.jsonl", hist)
        if self.rejected:
            write_jsonl(self.ai / "rejected.jsonl", read_jsonl(self.ai / "rejected.jsonl") + self.rejected)
        write_jsonl(self.ai / "runs.jsonl", read_jsonl(self.ai / "runs.jsonl") + [self.summary_line()])
        for path in self.done:
            path.unlink(missing_ok=True)
        for path, _why in self.malformed:
            dest = self.inbox / "malformed" / path.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            path.replace(dest)


def _slug(text: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", text).lower()))[:60]


# ---------------------------------------------------------------- re-checking what is stored (validate.py)

def audit_ledger(ledger: Path, rules: Rules) -> tuple[int, list[tuple[str, str]]]:
    """Every AI-written string and link in the ledger, held to the rules above: (things checked, [(where, problem)]).

    For validate.py --strict. A file written by Apply passes by construction; one edited by hand
    into something Apply would have refused does not.
    """
    ledger = Path(ledger)
    pages = {s.get("page_url") for s in figures.load_series(ledger).values() if s.get("page_url")}
    found: list[tuple[str, str]] = []
    n = 0

    def links(where: str, evidence, supplied: set, never: str = "") -> None:
        for e in evidence if isinstance(evidence, list) else []:
            if not isinstance(e, dict):
                found.append((where, "an evidence item is not an object"))
                continue
            if never and e.get("url") == never:
                found.append((where, "cites its own source as evidence"))
            problem = rules.link_problem(e.get("url"), supplied)
            if problem:
                found.append((where, f"evidence link: {problem}"))
            w = rules.banned_in(e.get("title"))
            if w:
                found.append((where, f"an evidence title uses the banned word “{w}”"))
            if e.get("opened", "") != "" and iso_date(e["opened"]) != e["opened"]:
                found.append((where, f"evidence `opened` {str(e['opened'])[:20]!r} is not the day code opened the link"))

    def model_problem(e: dict) -> str:
        return "the model name uses a banned word" if rules.banned_in(e.get("model")) else ""

    for f in sorted((ledger / "interviews").glob("*.json")):
        rec = read_json(f)
        if not isinstance(rec, dict):
            continue
        where = f"interviews/{f.name}"
        n += 1
        for problem in (rec.get("summary") and rules.wording_problem(rec["summary"], rules.max_summary, "the summary"), model_problem(rec)):
            if problem:
                found.append((where, problem))
        for st in rec.get("statements") or []:
            ai = st.get("ai") if isinstance(st, dict) else None
            if not isinstance(ai, dict):
                continue
            n += 1
            at = f"{where} statement {st.get('i', '?')}"
            if ai.get("verdict") not in schema.AI_VERDICTS:
                found.append((at, f"verdict {str(ai.get('verdict'))[:30]!r} is not on the scale"))
                continue
            for problem in (rules.wording_problem(ai.get("why"), rules.max_why, "`why`"), model_problem(ai),
                            statement_direction(st, rec.get("source_url") or "", pages)):
                if problem:
                    found.append((at, problem))
            matches = [m for m in st.get("matches") or [] if isinstance(m, dict)]
            links(at, ai.get("evidence"), pages | {m.get("url") for m in matches}, rec.get("source_url") or "")
            if any(not safe_url(m.get("url")) or not rules.is_checker(m["url"]) for m in matches):
                found.append((at, "a matched fact-check is not on a listed fact-checker's site"))

    data = read_json(ledger / "ai" / "summaries.json")
    for section, entries in (data.items() if isinstance(data, dict) else []):
        for key, e in (entries.items() if isinstance(entries, dict) else []):
            n += 1
            where = f"ai/summaries.json {section} {key}"
            if not isinstance(e, dict):
                found.append((where, "not an object"))
                continue
            for problem in (rules.wording_problem(e.get("text"), rules.max_summary, "the summary"), model_problem(e)):
                if problem:
                    found.append((where, problem))

    data = read_json(ledger / "ai" / "promise_assessments.json")
    promises = read_jsonl(ledger / "promises.jsonl")
    made_in = {p["id"]: p.get("source_made") or p.get("url") for p in promises}
    for pid, e in (data.items() if isinstance(data, dict) else []):
        n += 1
        where = f"ai/promise_assessments.json {pid}"
        if not isinstance(e, dict) or e.get("status") not in schema.STATUSES:
            found.append((where, "the status is not on the scale"))
            continue
        for problem in (rules.wording_problem(e.get("why"), rules.max_why, "`why`"), model_problem(e)):
            if problem:
                found.append((where, problem))
        links(where, e.get("evidence"), pages, made_in.get(pid) or "")
        if e["status"] != "not-rated" and not e.get("evidence"):
            found.append((where, f"“{e['status']}” with no evidence link"))

    for p in promises:
        if p.get("via") == AI_VIA:                     # promises the AI pass proposed: the title and the place are its words
            n += 1
            added = p.get("added_by") if isinstance(p.get("added_by"), dict) else {}
            w = rules.banned_in(p.get("title"), p.get("said_in"), p.get("deadline_note"), added.get("model"))
            if w:
                found.append((f"promises.jsonl {p.get('id')}", f"uses the banned word “{w}”"))
            if added.get("quote_checked") is not True:
                found.append((f"promises.jsonl {p.get('id')}", "an AI-proposed promise whose quote was not checked against its document"))
    return n, found


def apply(ledger: Path = common.LEDGER, config: Path = common.CONFIG, check: bool = False, http=None, online: bool | None = None) -> tuple[int, dict]:
    """Run the whole step. Returns (exit status, the line written to runs.jsonl).

    `online` says whether sites may be asked for anything. From the command line they may, unless --offline is given.
    Called from code (the tests), only when an `http` client is handed in.
    """
    try:
        rules = Rules(Path(config))
    except RulesError as e:
        print(f"STOPPED: {e}", flush=True)
        return 1, {}
    run = Run(Path(ledger), rules, check, http, http is not None if online is None else online)
    run.collect()
    line = run.summary_line()
    if not run.done and not run.malformed:
        print("Nothing in the inbox.", flush=True)
        return 0, line
    if not check:
        run.write()
    c = run.counts
    print(("Would accept" if check else "Accepted") +
          f": {c['interviews']['accepted']} interview finding(s) in {len(run.published)} interview(s), "
          f"{c['summaries']['accepted']} summar(ies), {c['promises']['accepted']} promise assessment(s), "
          f"{c['new_promises']['accepted']} new promise(s), {c['considered']['accepted']} candidate(s) passed over. Refused: {sum(v['rejected'] for v in c.values())}."
          + (f" {run.pending} item(s) {NOT_YET}." if run.pending else "")
          + (" Nothing was written (--check)." if check else " Reasons are in ledger/ai/rejected.jsonl."), flush=True)
    n = run.links.counts()
    if sum(n.values()) and run.links.seen:
        print(f"Evidence links opened: {n['read']} read, {n['unread']} not read, {n['gone']} gone.", flush=True)
    if run.malformed:
        print(f"{len(run.malformed)} inbox file(s) were malformed" + ("" if check else " and were moved to ledger/ai/inbox/malformed/") + ".", flush=True)
    return (1 if run.malformed and not check else 0), line


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ledger", default=str(common.LEDGER))
    ap.add_argument("--config", default=str(common.CONFIG), help="folder holding ai.yml, evidence_domains.yml and the rest")
    ap.add_argument("--check", action="store_true", help="dry run: validate and print what would happen; write and delete nothing")
    ap.add_argument("--offline", action="store_true", help="ask no site for anything: links are stored as unread and documents count as unreadable")
    args = ap.parse_args(argv)
    return apply(Path(args.ledger), Path(args.config), args.check, online=not args.offline)[0]


if __name__ == "__main__":
    sys.exit(main())

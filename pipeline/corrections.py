#!/usr/bin/env python3
"""Read the House of Commons' own record of corrections into the ledger.

    python pipeline/corrections.py [--max-days N] [--recheck-days N] [--window-days N] [--budget N]
                                   [--ledger DIR] [--report FILE]

When something said in the House of Commons was inaccurate, the member corrects the record and Hansard
prints the words as first said and the words as corrected. Until 2024 the section was headed "Ministerial
Corrections" and was for ministers; it is now headed "Written Corrections" and any MP can use it. It is an
official record, not a rating, and nothing in this file judges it.

Where it comes from: the Hansard API, a public service of the UK Parliament described at
https://hansard-api.parliament.uk/swagger/docs/v1. One address gives everything needed, for any range of days:

    /search/contributions/Corrections.json?queryParameters.house=Commons
        &queryParameters.startDate=2016-01-01&queryParameters.endDate=2016-01-31&queryParameters.skip=0&queryParameters.take=100

It answers {"TotalResultCount": 88, "Results": [ … ]}, one result for each paragraph or group of paragraphs
printed, last to first, with the speaker's Parliament id (MemberId), the text as an HTML fragment
(ContributionTextFull), the department (DebateSection) and the ids that make up the address of the page.
Read on 24 December 2026 for early 2016, and beside the same record in the newer form for December 2026
(/debates/debate/<id>.json). Parliament's copyright page puts what either House publishes under the Open
Parliament Licence: https://www.parliament.uk/Site-Information/Copyright

How a correction is printed, old form and new:

    subject                                    Example subject
    where the words come from                  The following is an extract from … on 1 March 2016.
    the words as said, and where printed       … [Official Report, 1 March 2016, Vol. 606, c. 806.]
    who corrected them                         Letter of correction from …:   /   Written correction submitted by …:
    (old form only) what went wrong            An error has been identified in my response …
    (old form only) an introduction            The correct response should have been:
    the words as corrected                     … with the changed words in bold

What is stored: ledger/corrections/<year>.jsonl, one line for each correction, with short excerpts around the
words that changed; and ledger/corrections/state.json, which remembers the days already read. Each run reads
the last three weeks again (Hansard is revised for some days after it is printed) and then up to --max-days
older days not read before, newest first, so the years since 2016 fill in over a few runs.

A member is tied to the roster only by their Parliament id. A correction that cannot be read with confidence
is not stored: it is counted, and a shortened copy goes to ledger/debug/corrections_unread.json for a person
to look at. Any failure is written to the run report and leaves what the ledger holds as it was.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import html
import re
import sys
import urllib.parse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import requests  # noqa: E402

import common  # noqa: E402
import schema  # noqa: E402
from common import FIRST_YEAR, clean, iso_date, read_json, read_jsonl, write_json, write_jsonl  # noqa: E402

API = "https://hansard-api.parliament.uk/search/contributions/Corrections.json"
SITE = "https://hansard.parliament.uk"
NAME = "corrections: House of Commons Hansard"
SOURCE = {"name": "Hansard, House of Commons", "url": SITE + "/", "licence": "Open Parliament Licence v3.0",
          "licence_url": "https://www.parliament.uk/Site-Information/Copyright"}

FIRST_DAY = f"{FIRST_YEAR}-01-01"
MAX_DAYS, RECHECK_DAYS, WINDOW_DAYS, BUDGET = 1200, 21, 31, 150
PAGE, SMALL_PAGE = 100, 20            # results asked for at once; the smaller number is the one seen to work
MAX_PAGES = 60                        # for one range of days
GIVE_UP_AFTER = 3                     # ranges in a row that may fail before the run stops
QUIET_DAYS = 120                      # longer than any recess or election: this many days with no correction at all cannot be right
TEXT = schema.LIMITS["text"]          # characters kept of the words as said, and of the words as corrected
NEWEST = 10                           # corrections.json carries this many of the newest records
DEBUG_SAMPLES, DEBUG_LINES = 20, 14


# ---------------------------------------------------------------- the text of one result, paragraph by paragraph

@dataclass
class Para:
    """One paragraph, as plain text. `bold` holds the places of the words Hansard printed in bold; `italic` is
    true when all of it is in italics, as Hansard's own lines are."""
    text: str
    bold: list
    row: dict = field(default_factory=dict)
    kind: str = "words"
    italic: bool = False
    rest: str = ""                    # what follows the colon when the introduction and the words share a line


_TOKEN = re.compile(r"(<[^<>]*>|\r?\n)")
_BLOCK = {"p", "br", "div", "li", "ul", "ol", "tr", "table", "tbody", "thead", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"}


def paragraphs(fragment: str) -> list[Para]:
    """Split an HTML fragment into paragraphs of plain text, remembering which words were in bold."""
    out, buf, bold, slant = [], [], 0, 0

    def flush():
        chars, spans = [], []
        for text, strong, _em in buf:
            start = len(chars)
            for ch in text:
                if not ch.isspace():
                    chars.append(ch)
                elif chars and chars[-1] != " ":
                    chars.append(" ")
            if strong and len(chars) > start:
                spans.append([start, len(chars)])
        text = "".join(chars).rstrip()
        if text:
            out.append(Para(text, [[a, min(b, len(text))] for a, b in spans if a < len(text)],
                            italic=all(em for t, _strong, em in buf if t.strip())))
        buf.clear()

    for token in _TOKEN.split(fragment or ""):
        if not token:
            continue
        if token.strip() == "":
            if "\n" in token:
                flush()
            else:
                buf.append((" ", False, False))
        elif token[0] == "<" and token[-1] == ">":
            m = re.match(r"<\s*(/?)\s*([a-zA-Z0-9]+)", token)
            name = m[2].lower() if m else ""
            if name in _BLOCK:
                flush()
            elif name in ("strong", "b"):
                bold = max(0, bold + (-1 if m[1] else 1))
            elif name in ("em", "i"):
                slant = max(0, slant + (-1 if m[1] else 1))
        else:
            buf.append((html.unescape(token), bold > 0, slant > 0))
    flush()
    return out


# ---------------------------------------------------------------- what each paragraph is

_REF = re.compile(r"\[\s*(?:Official Report|Vol\.)[^\]]*\]", re.I)
_SOURCE = re.compile(r"^(?:the )?following\b.{0,60}?\b(?:extracts?|exchanges?|answers?|speech|statements?|parts?|passages?|questions?|from)\b", re.I)
_LETTER = re.compile(r"^(?:(?:further |joint )?letters? of correction|(?:further )?(?:written |ministerial )?corrections?)\b.{0,40}?\b(?:from|by)\b", re.I)
_ERROR = re.compile(r"^(?:\w+ ){0,4}errors?\b.{0,120}?\b(?:has|have|was|were|is|are|occurred|identified|made)\b", re.I)
_GIVEN = re.compile(r"^the (?:\w+ )?(?:answer|response|reply|statement|information|extract)\b.{0,60}\b(?:was|is|read)\b(?: as follows)?\s*:$", re.I)
# "The correct response should have been:" on a line of its own, or with the corrected words after the colon
_INTRO = re.compile(r"^the correct(?:ed)? [\w ]{1,60} should (?:have )?(?:been|be|read)$|^(?:.{0,200}\bshould (?:now )?(?:have )?(?:been|be|read|said|say|stated|state)\b.{0,60}|(?:the|my) (?:\w+ )?correct(?:ed)?\b.{0,160}):$", re.I)
_INLINE = re.compile(r"^(?:the|my) (?:\w+ )?correct(?:ed)? \w+\b[^:.]{0,80}\b(?:should (?:have )?(?:been|be|read)|is|are|was|were)\b[^:.]{0,30}:\s+(?P<rest>\S.*)$", re.I)
_HEAD_TAG = re.compile(r"(?:Correction|Hdg)$")
_SKIP_TAG = re.compile(r"(?:ColumnNumber|fDate)$")


def classify(p: Para) -> None:
    """Name the part a paragraph plays: source, ref, letter, error, given, intro, head, skip or plain words."""
    tag, text = str(p.row.get("HRSTag") or ""), p.text
    if _SKIP_TAG.search(tag):
        p.kind = "skip"
    elif _HEAD_TAG.search(tag) and not p.row.get("MemberId") and len(text) <= 250 and not _SOURCE.match(text) and not _LETTER.match(text):
        p.kind = "head"
    elif len(text) <= 500 and _SOURCE.match(text) and (p.italic or "extract" in text.lower()):
        p.kind = "source"
    elif len(text) <= 400 and _LETTER.match(text):
        p.kind = "letter"
    elif len(text) <= 260 and _INTRO.match(text):
        p.kind = "intro"
    elif (m := _INLINE.match(text)):
        p.kind, p.rest = "intro", m["rest"]
    elif len(text) <= 200 and _GIVEN.match(text):
        p.kind = "given"
    elif len(text) <= 600 and _ERROR.match(text):
        p.kind = "error"


def lines_of(rows: list[dict]) -> list[Para]:
    """Every paragraph of a section in the order printed. A reference to the Official Report is cut out as a part of its own."""
    out = []
    for row in rows:
        for p in paragraphs(row.get("ContributionTextFull") or ""):      # ContributionText is cut short, so it is never used
            at = 0
            for m in list(_REF.finditer(p.text)) + [None]:
                end = m.start() if m else len(p.text)
                piece = p.text[at:end]
                lead = len(piece) - len(piece.lstrip())
                text = piece.strip()
                if text:
                    a = at + lead
                    q = Para(text, [[max(x - a, 0), min(y - a, len(text))] for x, y in p.bold if y > a and x < a + len(text)], row, italic=p.italic)
                    classify(q)
                    out.append(q)
                if m:
                    out.append(Para(m[0], [], row, "ref"))
                    at = m.end()
    return out


# ---------------------------------------------------------------- putting the parts of each correction together

@dataclass
class Unit:
    """One correction as printed: where the words came from, the words as said, who corrected them, the words as corrected."""
    subject: str = ""
    source: str = ""
    ref: str = ""
    letter: str = ""
    block: dict | None = None         # the contribution that holds the letter line (or, without one, the reference)
    said: list = field(default_factory=list)
    corrected: list = field(default_factory=list)
    lines: list = field(default_factory=list)


def looks_like_heading(p: Para) -> bool:
    """A short line with no full stop and nothing in bold, such as "Hospital Waiting Times"."""
    return (p.kind == "words" and len(p.text) <= 150 and len(p.text.split()) <= 20 and not p.bold
            and not re.search(r"[.?!:;,…”\"’)]$", p.text) and p.text[0] not in "…(“\"")


def split_units(lines: list[Para]) -> list[Unit]:
    """Sort the paragraphs of one section into its corrections."""
    units: list[Unit] = []
    cur: Unit | None = None
    subject, phase = "", "said"

    def close():
        nonlocal cur
        if cur and (cur.said or cur.letter or cur.corrected or cur.source):
            units.append(cur)
        cur = None

    def printed_by_hansard(p: Para) -> bool:
        """Lines such as "The correct response should have been:" are in the same block as the letter line, or in a
        block with no speaker. The same words inside a member's next contribution are the member's own."""
        return p.row is cur.block or not member_of(p.row)

    def introduced(i: int) -> bool:
        """Is there an introduction ("The correct response should have been:") still to come in this correction?"""
        for later in lines[i + 1:]:
            if later.kind in ("intro", "given") and printed_by_hansard(later):
                return True
            if later.kind in ("source", "head", "letter", "ref"):
                return False
        return False

    for i, p in enumerate(lines):
        if p.kind == "skip":
            continue
        if p.kind == "head":
            close()
            subject = p.text
            continue
        if p.kind == "source":
            if cur and not (cur.source or cur.ref or cur.letter) and cur.said and looks_like_heading(cur.said[-1]):
                subject = cur.said.pop().text              # the subject was printed in the same block as this line
            elif cur and len(cur.corrected) > 1 and cur.corrected[-1].row is p.row is not cur.corrected[-2].row and looks_like_heading(cur.corrected[-1]):
                subject = cur.corrected.pop().text         # the next correction's subject: it opens the block that holds this line
            if cur and cur.source and not (cur.said or cur.letter or cur.corrected):
                cur.source += " " + p.text                 # one source line printed as two paragraphs
            else:
                close()
                cur = Unit(subject, p.text)
            phase = "said"
            cur.lines.append(p)
            continue
        if cur is None:
            cur, phase = Unit(subject), "said"
        if p.kind == "ref":
            if phase == "corrected" and cur.corrected:
                # words with a reference are words as first said: another correction starts here with no line to say so
                moved = [q for q in cur.corrected if q.row is p.row]
                if len(moved) < len(cur.corrected):
                    source = cur.source
                    cur.corrected = [q for q in cur.corrected if q.row is not p.row]
                    close()
                    cur = Unit(subject, source, said=moved)
                    phase = "said"
            if phase == "said" or not cur.ref:
                cur.ref = p.text
                cur.block = cur.block or p.row
        elif p.kind == "letter":
            if cur.letter and cur.corrected:
                source = cur.source
                close()
                cur = Unit(subject, source)
            cur.letter, cur.block, phase = p.text, p.row, "letter"
        elif p.kind == "given" and phase == "letter" and printed_by_hansard(p):
            cur.said, phase = [], "said"                   # "The full answer given was as follows:": the original is printed here
        elif p.kind == "intro" and (phase == "letter" or cur.letter or cur.ref) and phase != "corrected" and printed_by_hansard(p):
            phase = "corrected"
            if p.rest:
                cur.corrected.append(Para(p.rest, [], p.row))
        elif p.kind == "error" and (phase == "letter" or cur.ref) and phase != "corrected" and printed_by_hansard(p):
            pass                                           # says that something was wrong, not what was said
        elif phase == "letter":
            if not introduced(i):                          # the new form: the corrected words follow the letter line at once
                phase = "corrected"
                cur.corrected.append(p)
        elif phase == "corrected":
            cur.corrected.append(p)
        else:
            cur.said.append(p)
        cur.lines.append(p)
    close()
    return units


# ---------------------------------------------------------------- comparing the two texts

_WORDS = re.compile(r"[£$€]?\d(?:[\d.,]*\d)?%?|\w+(?:['’-]\w+)*|[^\w\s]")
_SAME = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-"})
_STOP = re.compile(r"[.?!…][\"”’)\]]*\s+(?=[\"“‘(\[]?[A-Z£$€\d…])")
_SHORT = {"hon", "mr", "mrs", "ms", "dr", "no", "nos", "st", "vol", "c", "cc", "rev", "gen", "lt", "col", "prof", "v", "p", "pp", "e.g", "i.e"}


def words(text: str) -> list[tuple[str, int, int]]:
    """The words, figures and punctuation marks of a text, each with its place in it."""
    return [(m[0].translate(_SAME), m.start(), m.end()) for m in _WORDS.finditer(text)]


def plain(text: str) -> str:
    """The text reduced to its words, for telling whether two texts say the same."""
    return " ".join(w for w, _a, _b in words(text) if re.search(r"\w|%", w)).lower()


def likeness(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, plain(a).split(), plain(b).split(), autojunk=False).ratio()


def sentences(text: str) -> list[tuple[int, int]]:
    """Where each sentence starts and ends. "my hon. Friend" and "Mr. Smith" are not ends of sentences."""
    cuts = [0]
    for m in _STOP.finditer(text):
        before = re.search(r"([A-Za-z][A-Za-z.]*)$", text[:m.start()])
        if text[m.start()] == "." and before and (before[1].lower() in _SHORT or re.fullmatch(r"[A-Z]", before[1])):
            continue
        cuts.append(m.end())
    return [(a, b) for a, b in zip(cuts, cuts[1:] + [len(text)]) if text[a:b].strip()]


def aligned(said: str, corrected: str) -> list[tuple]:
    """The sentences of the two texts side by side: (place in `said` or None, place in `corrected` or None, changed?)."""
    s, c = sentences(said), sentences(corrected)
    ks, kc = [plain(said[a:b]) for a, b in s], [plain(corrected[a:b]) for a, b in c]
    rows = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ks, kc, autojunk=False).get_opcodes():
        if op == "equal":
            rows += [(s[i], c[j], False) for i, j in zip(range(i1, i2), range(j1, j2))]
            continue
        i = i1
        for j in range(j1, j2):                            # pair each new sentence with the old one it most resembles
            best = max(range(i, min(i2, i + 12)), key=lambda k: likeness(ks[k], kc[j]), default=None)
            if best is not None and likeness(ks[best], kc[j]) >= 0.4:
                rows += [(s[k], None, True) for k in range(i, best)] + [(s[best], c[j], True)]
                i = best + 1
            else:
                rows.append((None, c[j], True))
        rows += [(s[k], None, True) for k in range(i, i2)]
    return rows


def around(text: str, start: int, limit: int, left: int) -> str:
    """At most `limit` characters of a text, from whole words, beginning a little before `start`."""
    if len(text) <= limit:
        return text
    a = max(0, min(start - left, len(text) - limit + 2))
    if a:
        a = text.find(" ", a) + 1 or a
    b = len(text) if len(text) - a <= limit - 1 else text.rfind(" ", a, a + limit - 2)
    b = b if b > a else a + limit - 2
    return ("…" if a else "") + text[a:b].strip().rstrip(" ,;:") + ("…" if b < len(text) else "")


def first_change(said: str, corrected: str) -> tuple[int, int]:
    """Where the two texts first differ, as a place in each. The "…" of a cut is not a difference."""
    a, b = ([w for w in words(text) if w[0] != "…"] for text in (said, corrected))
    for op, i1, _i2, j1, _j2 in difflib.SequenceMatcher(None, [w[0] for w in a], [w[0] for w in b], autojunk=False).get_opcodes():
        if op != "equal":
            return a[i1][1] if i1 < len(a) else len(said), b[j1][1] if j1 < len(b) else len(corrected)
    return 0, 0


def excerpts(said: str, corrected: str, bold: list, limit: int = TEXT) -> tuple[str, str]:
    """The part of each text around the words that changed, side by side, neither longer than `limit`.

    Hansard prints the changed words in bold, so that is where to look first; without bold, the first
    sentence that differs. Sentences on either side are added while they fit in both. Hansard often reprints
    more of the original than of the correction: what stands before or after the part they share is left out.
    """
    rows = aligned(said, corrected)
    marked = [n for n, (_s, c, _ch) in enumerate(rows) if c and any(x < c[1] and y > c[0] for x, y in bold)]
    new = [n for n, r in enumerate(rows) if r[1]]
    first, last = (new[0], new[-1]) if new else (0, len(rows) - 1)
    changed = [n for n in range(first, last + 1) if rows[n][2]] or [n for n, r in enumerate(rows) if r[2]]
    focus = next((n for n in marked if rows[n][2]), changed[0] if changed else None)
    if focus is None:
        return around(said, 0, limit, 0), around(corrected, 0, limit, 0)
    first, last = min(first, focus), max(last, focus)

    def cut(text, side, lo, hi):
        places = [r[side] for r in rows[lo:hi + 1] if r[side]]
        if not places:
            return ""
        a, b = places[0][0], places[-1][1]
        body = text[a:b].strip()
        return ("…" if a and not body.startswith("…") else "") + body + (" …" if text[b:].strip() and not body.endswith("…") else "")

    def fits(lo, hi):
        return len(cut(said, 0, lo, hi)) <= limit and len(cut(corrected, 1, lo, hi)) <= limit

    lo = hi = focus
    # a sentence that is only in one text needs a neighbour, or the other side would be blank
    while not (cut(said, 0, lo, hi) and cut(corrected, 1, lo, hi)) and (lo > 0 or hi < len(rows) - 1):
        lo, hi = (lo - 1, hi) if lo > first or hi == len(rows) - 1 else (lo, hi + 1)
    if fits(lo, hi):
        grew = True
        while grew:
            grew = False
            if lo > first and fits(lo - 1, hi):
                lo, grew = lo - 1, True
            if hi < last and fits(lo, hi + 1):
                hi, grew = hi + 1, True
        return cut(said, 0, lo, hi), cut(corrected, 1, lo, hi)
    a, b = cut(said, 0, lo, hi) or said, cut(corrected, 1, lo, hi) or corrected      # one sentence longer than the limit
    x, y = first_change(a, b)
    return around(a, x, limit, 150), around(b, y, limit, 150)


def marks(said: str, corrected: str) -> dict:
    """Which words differ between two excerpts, as places in each: {"said": [[12, 16]], "corrected": [[12, 16]]}.

    Worked out word by word from the two texts, so a page can show the change. Empty when the texts have
    so little in common that marking the differences would mark nearly everything.
    """
    a, b = words(said), words(corrected)
    match = difflib.SequenceMatcher(None, [w[0].lower() for w in a], [w[0].lower() for w in b], autojunk=False)
    out = {"said": [], "corrected": []}
    if match.ratio() < 0.35:
        return out
    for op, i1, i2, j1, j2 in match.get_opcodes():
        if op == "equal":
            continue
        for side, toks, lo, hi, text in (("said", a, i1, i2, said), ("corrected", b, j1, j2, corrected)):
            toks = [t for t in toks[lo:hi] if t[0] != "…"]
            if not any(re.search(r"\w|%", t[0]) for t in toks):
                continue
            start, end = toks[0][1], toks[-1][2]
            if out[side] and not re.search(r"\w", text[out[side][-1][1]:start]):
                out[side][-1][1] = end                     # nothing but a space or a comma in between: one change
            else:
                out[side].append([start, end])
    return out


# ---------------------------------------------------------------- who, when and where

_MONTHS = {m: n for n, m in enumerate("january february march april may june july august september october november december".split(), 1)}
_DAY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS) + r"),?\s+(\d{4})\b", re.I)
_SEAT = re.compile(r",?\s*(?:the\s+)?(?:right\s+)?hon\.?(?:ourable)?\b.{0,60}?\bMember\s+for\b.*$", re.I)
_OFFICE = re.compile(r"\b(?:Minister|Secretary|Chancellor|Attorney|Solicitor|Advocate|Treasurer|Treasury|Paymaster|Leader|Comptroller|"
                     r"Lord (?:Privy|President|High|Commissioner)|Whip|President|Chair|Commissioner|Commission|Speaker)\b")
_GENERIC = re.compile(r"^(?:(?:ministerial|written|other|members?['’]?s?['’]?)\s+)*corrections?$", re.I)


def day_in(text: str) -> str:
    """The first date written out in words, for example "1 March 2016", as 2016-03-01."""
    for m in _DAY.finditer(text or ""):
        try:
            return dt.date(int(m[3]), _MONTHS[m[2].lower()], int(m[1])).isoformat()
        except ValueError:
            continue
    return ""


def office_in(text: str) -> str:
    """The office named in "… submitted by the Minister for Employment, the hon. Member for … (Name):", or "" if none is."""
    s = clean(text).rstrip(" :.")
    s = re.sub(r"\s*\([^()]*\)\s*$", "", s)                                 # the name in brackets at the end
    s = re.sub(r"^.*?\b(?:submitted by|corrections? from|correction,? by|from)\s+", "", s, count=1, flags=re.I)
    s = _SEAT.sub("", s)
    s = re.sub(r"^the\s+", "", s, flags=re.I).strip(" ,")
    return clean(s, 160) if _OFFICE.search(s) else ""


def slug(title: str) -> str:
    """A title as Hansard writes it in an address: "Health and Social Care" becomes HealthAndSocialCare."""
    return "".join(w[:1].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", title or ""))


def address(date: str, section: str, title: str, contribution: str) -> str:
    """The official page for a correction. Without the ids that make up the address, the page for the day."""
    if not re.fullmatch(r"[A-Za-z0-9-]{6,64}", section or ""):
        return f"{SITE}/Commons/{date}"
    url = f"{SITE}/Commons/{date}/debates/{section}/{slug(title) or 'WrittenCorrections'}"
    return url + (f"#contribution-{contribution}" if re.fullmatch(r"[A-Za-z0-9-]{6,64}", contribution or "") else "")


def member_of(row: dict) -> int | None:
    v = row.get("MemberId")
    if isinstance(v, str) and v.strip().isdigit():
        v = int(v)
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


# ---------------------------------------------------------------- one section into records

def blocks(paras: list[Para]) -> list[tuple[dict, str, list]]:
    """The paragraphs of each contribution joined up: (the contribution, its text, where its bold words are)."""
    out: list[tuple[dict, str, list]] = []
    for p in paras:
        if out and out[-1][0] is p.row:
            row, text, bold = out[-1]
            shift = len(text) + 1
            out[-1] = (row, f"{text} {p.text}", bold + [[a + shift, b + shift] for a, b in p.bold])
        else:
            out.append((p.row, p.text, [list(x) for x in p.bold]))
    return out


def choose(unit: Unit) -> tuple:
    """Which of the words as said go with which of the words as corrected, or why that cannot be told.

    An extract often repeats a whole exchange. The pair wanted is by one member, and alike without being
    the same. One text on each side, both under the member's id, leaves no doubt; otherwise the best pair
    must be clearly alike.
    """
    said, corrected = blocks(unit.said), blocks(unit.corrected)
    if not corrected:
        return None, None, "no corrected words found"
    if not said:
        return None, None, "no original words found"
    pairs = [(s, c) for c in corrected for s in said if not (member_of(s[0]) and member_of(c[0])) or member_of(s[0]) == member_of(c[0])]
    if not pairs:
        return None, None, "the original and the corrected words are by different members"
    pairs = [(s, c, likeness(s[1], c[1])) for s, c in pairs if plain(s[1]) != plain(c[1])]
    if not pairs:
        return None, None, "no difference between the two texts"
    best = max(pairs, key=lambda x: (bool(x[1][2]), round(x[2], 3)))       # words in bold mark the text that was changed
    sure = len(said) == len(corrected) == 1 and member_of(best[0][0]) and member_of(best[1][0])
    if best[2] < 0.3 and not sure:
        return None, None, "cannot tell which words were corrected"
    return best[0], best[1], ""


def read_section(rows: list[dict], tally: "Tally") -> list[dict]:
    """The corrections printed in one section of one day (one department), as ledger records without their person."""
    rows = sorted(rows, key=lambda r: (number(r.get("OrderInDebateSection")), number(r.get("ItemId"))))
    date, title = iso_date(rows[0].get("SittingDate")), clean(rows[0].get("DebateSection"))
    section = str(rows[0].get("DebateSectionExtId") or "")
    lines = lines_of(rows)
    tally.lines.update(p.kind for p in lines)
    out, used = [], Counter()
    for unit in split_units(lines):
        said, corrected, why = choose(unit)
        if not why:
            a, b = excerpts(said[1], corrected[1], corrected[2])
            if plain(a) == plain(b):
                why = "no difference between the two texts"
        if why:
            tally.unread(date, title, unit, why, address(date, section, title, ""))
            continue
        if likeness(a, b) < 0.3:
            tally.note("the original and the corrected words have little in common")
        row = said[0] if member_of(said[0]) else corrected[0]
        attributed = clean(row.get("AttributedTo"))
        name = clean(row.get("MemberName") or attributed, 120)
        if not name:                                       # nobody's correction is of no use to anybody
            tally.unread(date, title, unit, "no member is named", address(date, section, title, ""))
            continue
        if not member_of(row):
            tally.note("no Parliament id for the member")
        said_on = day_in(unit.ref) or day_in(unit.source)
        if said_on and not "2000-01-01" <= said_on <= date:
            tally.note("date of the original statement is not possible: left empty")
            said_on = ""
        ext = str(corrected[0].get("ContributionExtId") or corrected[0].get("ItemId") or "")
        used[ext] += 1
        rec = {
            "id": common.make_id("cor", date, section or title, ext, *([used[ext]] if used[ext] > 1 else [])),
            "date": date,
            "said_on": said_on,
            "member_name": name,
            "member_id": member_of(row),
            "person_id": None,
            "office": office_in(unit.letter) or (office_in(attributed) if attributed.lower().startswith("the ") else ""),
            "department": "" if _GENERIC.match(title) else clean(title, 120),
            "said": a,
            "corrected": b,
            "subject": clean(unit.subject, 160),
            "url": address(date, section, title, ext if corrected[0].get("ContributionExtId") else ""),
            "retrieved": common.today(),
        }
        wrong = schema.check_correction(rec)
        if wrong:                                          # one odd record is set aside: it must not stop the whole site from being published
            tally.unread(date, title, unit, wrong[0], address(date, section, title, ""))
            continue
        out.append(rec)
    return out


def number(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


# ---------------------------------------------------------------- what a run saw, for the run report

class Tally:
    def __init__(self):
        self.answer_keys: list = []
        self.result_keys: list = []
        self.sections, self.headings, self.tags, self.lines = Counter(), Counter(), Counter(), Counter()
        self.oddities, self.why = Counter(), Counter()
        self.unread_on: Counter = Counter()        # day -> corrections printed that day that could not be read
        self.samples: list = []

    def note(self, what: str, n: int = 1) -> None:
        self.oddities[what] += n

    def unread(self, date: str, section: str, unit: Unit, why: str, url: str) -> None:
        self.why[why] += 1
        self.unread_on[date] += 1
        if len(self.samples) < DEBUG_SAMPLES:
            lines = [f"{p.kind}: {clean(p.text, 90)}" for p in unit.lines[:DEBUG_LINES]]
            self.samples.append({"date": date, "section": section, "why": why, "url": url, "lines": lines})

    def info(self) -> dict:
        top = lambda c, n: dict(sorted(c.items(), key=lambda kv: (-kv[1], str(kv[0])))[:n])   # noqa: E731
        return {"answer_keys": self.answer_keys, "result_keys": self.result_keys, "sections": top(self.sections, 8),
                "headings": top(self.headings, 12), "tags": top(self.tags, 12), "line_kinds": top(self.lines, 12),
                "unread_why": top(self.why, 8), "oddities": top(self.oddities, 10)}


# ---------------------------------------------------------------- asking the API

class Unexpected(Exception):
    """The API answered, but not in the shape this reader was written for."""


def ask(http, start: str, end: str, skip: int, take: int) -> dict:
    # A documented public data service of Parliament, not web pages, and its host serves no robots.txt (the address answers
    # with a client error, which RFC 9309 says is to be read as "no rules"). So robots.txt is not consulted; the pace is still slow.
    data = http.get(API, params={"queryParameters.house": "Commons", "queryParameters.startDate": start, "queryParameters.endDate": end,
                                 "queryParameters.skip": skip, "queryParameters.take": take}, headers={"Accept": "application/json"}, robots=False).json()
    if not isinstance(data, dict) or not isinstance(data.get("Results"), list):
        keys = ", ".join(sorted(map(str, data))[:8]) if isinstance(data, dict) else type(data).__name__
        raise Unexpected(f"the answer has no list of Results (it has: {keys or 'nothing'})")
    return data


def read_window(http, start: str, end: str, tally: Tally, size: list) -> list[dict]:
    """Every result printed from `start` to `end`. `size` holds the page size in use, which drops if the API refuses it."""
    rows, seen, skip = [], set(), 0
    for _ in range(MAX_PAGES):
        try:
            data = ask(http, start, end, skip, size[0])
        except requests.HTTPError as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status not in (400, 422) or size[0] == SMALL_PAGE:
                raise
            tally.note(f"pages of {size[0]} refused, asked for {SMALL_PAGE} instead")
            size[0] = SMALL_PAGE
            continue
        page = [r for r in data["Results"] if isinstance(r, dict)]
        total = number(data.get("TotalResultCount"))
        if not tally.answer_keys:
            tally.answer_keys = sorted(map(str, data))[:20]
        if page and not tally.result_keys:
            tally.result_keys = sorted(map(str, page[0]))[:30]
        fresh = [r for r in page if (r.get("ItemId"), r.get("ContributionExtId")) not in seen]
        if page and not fresh:
            raise Unexpected("the same page came back twice, so later pages cannot be read")
        seen.update((r.get("ItemId"), r.get("ContributionExtId")) for r in fresh)
        rows += fresh
        skip += len(data["Results"])
        if not page or (skip >= total if total else len(page) < size[0]):
            break
    else:
        raise Unexpected(f"more than {MAX_PAGES} pages for {start} to {end}")
    if len(rows) < total:
        tally.note("fewer results than the total the API stated", total - len(rows))
    kept = []
    for r in rows:
        day = iso_date(r.get("SittingDate"))
        if not day or not start <= day <= end:
            tally.note("a result outside the days asked for")
        elif r.get("House") not in (None, "", "Commons"):
            tally.note("a result from another House")
        elif r.get("Section") and "correction" not in str(r["Section"]).lower():
            tally.note(f"a result from another section: {clean(r['Section'], 40)}")
        else:
            kept.append(r)
            tally.sections[clean(r.get("Section"), 40)] += 1
            tally.headings[clean(r.get("DebateSection"), 60)] += 1
            tally.tags[clean(r.get("HRSTag"), 30)] += 1
    if rows and not kept:
        raise Unexpected("none of the results is a Commons correction from the days asked for")
    return kept


def corrections_in(rows: list[dict], tally: Tally) -> dict[str, list[dict]]:
    """Results sorted into days and sections, and each section read: {day: records}."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        groups[(iso_date(r.get("SittingDate")), number(r.get("DebateSectionOrder")),
                str(r.get("DebateSectionExtId") or r.get("DebateSectionId") or r.get("DebateSection") or ""))].append(r)
    out: dict[str, list[dict]] = {iso_date(r.get("SittingDate")): [] for r in rows}
    for key in sorted(groups):
        try:
            out[key[0]] += read_section(groups[key], tally)
        except Exception as e:  # noqa: BLE001 - one odd section must never stop the run
            tally.note(f"a section could not be read ({type(e).__name__})")
            tally.unread_on[key[0]] += 1
    return out


# ---------------------------------------------------------------- which days to read

def shift(day: str, days: int) -> str:
    return (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()


def span(a: str, b: str) -> int:
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days + 1


def merged(ranges) -> list[list[str]]:
    """Ranges of days in order, joined where they touch. Anything that is not a pair of real days is dropped."""
    good = sorted([a, b] for r in ranges or [] if isinstance(r, (list, tuple)) and len(r) == 2
                  for a, b in [(iso_date(r[0]), iso_date(r[1]))] if a and b and a <= b)
    out: list[list[str]] = []
    for a, b in good:
        if out and a <= shift(out[-1][1], 1):
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def windows(a: str, b: str, size: int) -> list[tuple[str, str]]:
    """The days from a to b in pieces of at most `size` days, newest first."""
    out = []
    while a <= b:
        start = max(a, shift(b, 1 - size))
        out.append((start, b))
        b = shift(start, -1)
    return out


def plan(today: str, done, recheck: int, max_days: int, size: int, first: str = FIRST_DAY) -> tuple[list, list]:
    """What to ask for: the most recent days, always, and then up to `max_days` older days not read yet, newest first."""
    recent = max(first, shift(today, 1 - recheck))
    older, left, end = [], max_days, shift(recent, -1)
    for a, b in reversed(merged(done)):
        if left <= 0 or end < first:
            break
        if b < end:                                        # a gap between what was read before and what comes after it
            start = max(shift(b, 1), first, shift(end, 1 - left))
            older += windows(start, end, size)
            left -= span(start, end)
        end = min(end, shift(a, -1))
    if left > 0 and end >= first:
        older += windows(max(first, shift(end, 1 - left)), end, size)
    return windows(recent, today, size), older


def silences(read: list[tuple[str, str, int]]) -> list[list[str]]:
    """Stretches of QUIET_DAYS or more, among the ranges just read, in which not one result came back."""
    return [[a, b] for a, b in merged([a, b] for a, b, n in read if not n) if span(a, b) >= QUIET_DAYS]


# ---------------------------------------------------------------- the ledger

def load(root: Path) -> dict[str, dict]:
    """Every correction held, by id."""
    out = {}
    for f in sorted((Path(root) / "corrections").glob("*.jsonl")):
        for r in read_jsonl(f):
            out[r["id"]] = r
    return out


def load_state(root: Path) -> dict:
    state = read_json(Path(root) / "corrections" / "state.json", {})
    return state if isinstance(state, dict) else {}


def save(root: Path, records: dict[str, dict]) -> None:
    folder = Path(root) / "corrections"
    by_year: dict[str, list[dict]] = defaultdict(list)
    for r in records.values():
        by_year[r["date"][:4]].append(r)
    for year, rows in by_year.items():
        write_jsonl(folder / f"{year}.jsonl", sorted(rows, key=lambda r: (r["date"], r["id"])))
    for f in folder.glob("*.jsonl"):
        if f.stem not in by_year:
            f.unlink()


def member_links(root: Path) -> dict[int, str]:
    """Parliament's member id -> the person's id in the roster. An id that two people carry links to neither."""
    out: dict[int, str | None] = {}
    for f in sorted((Path(root) / "people").glob("uk-*.jsonl")):
        for p in read_jsonl(f):
            v = str((p.get("ids") or {}).get("parliament") or "")
            if v.isdigit():
                out[int(v)] = None if int(v) in out and out[int(v)] != p["id"] else p["id"]
    return {k: v for k, v in out.items() if v}


def merge(root: Path, found: dict[str, list[dict]]) -> dict:
    """Put what was read into the ledger, day by day, and tie every record to the roster again.

    What Hansard lists for a day replaces what was held for that day, because Hansard is revised after it is
    printed. A day it no longer lists anything for keeps what was held. A record that has not changed keeps
    the date it was first retrieved, so the file only changes when the record does.
    """
    held = load(root)
    by_day: dict[str, list[str]] = defaultdict(list)
    for i, r in held.items():
        by_day[r["date"]].append(i)
    stats = Counter(new=0, changed=0, gone=0)
    same = lambda a, b: all(a.get(k) == b.get(k) for k in a if k not in ("retrieved", "person_id"))   # noqa: E731
    for day, records in found.items():
        if not records:
            continue
        now = {r["id"]: r for r in records}
        for i in by_day.get(day, []):
            if i not in now:
                del held[i]
                stats["gone"] += 1
        for i, r in now.items():
            old = held.get(i)
            if old and same(r, old):
                continue
            stats["changed" if old else "new"] += 1
            held[i] = r
    links = member_links(root)
    for i, r in held.items():
        held[i] = {**r, "person_id": links.get(r.get("member_id"))}
    save(root, held)
    linked = sum(1 for r in held.values() if r["person_id"])
    return {"records": len(held), **stats, "linked": linked, "not_linked": len(held) - linked}


def write_debug(root: Path, tally: Tally) -> None:
    """Shortened copies of corrections that could not be read, for a person to look at. Nothing on the site reads this file."""
    path = Path(root) / "debug" / "corrections_unread.json"
    if tally.samples and tally.samples != (read_json(path, {}) or {}).get("samples"):
        write_json(path, {
            "about": "Printed corrections that pipeline/corrections.py could not read, shortened. Written for debugging.",
            "ran": common.now_iso(), "seen": tally.info(), "samples": tally.samples}, pretty=True)


# ---------------------------------------------------------------- one run

def run(args, http=None) -> dict:
    """Read the days planned for this run and store what they hold. Gives back what the run report should say."""
    root, today = Path(args.ledger), common.today()
    http = http or common.Http(min_delay=1.5, timeout=60, budget=args.budget)
    tally, size = Tally(), [PAGE]
    state = load_state(root)
    done, unread = merged(state.get("done")), dict(state.get("unread") or {})
    recent, older = plan(today, done, args.recheck_days, args.max_days, args.window_days)
    found: dict[str, list[dict]] = {}
    read_now, errors, failed, stopped = [], {}, 0, ""      # read_now: (first day, last day, how many results)
    for start, end in recent + older:
        try:
            rows = read_window(http, start, end, tally, size)
        except common.Blocked:
            raise                                          # the service refuses automated reading: the whole source stops
        except (requests.RequestException, ValueError, RuntimeError, Unexpected) as e:
            errors[f"{start} to {end}"] = common.redact(f"{type(e).__name__}: {e}")[:160]
            failed += 1
            if "request budget" in str(e) or str(e).startswith("429") or failed >= GIVE_UP_AFTER:
                stopped = "request budget used up" if "request budget" in str(e) else f"stopped after {failed} failure(s) in a row"
                break
            continue
        failed = 0
        for day in [d for d in unread if start <= d <= end]:
            del unread[day]                                # counted again below from what was read just now
        found.update(corrections_in(rows, tally))
        read_now.append((start, end, len(rows)))
    if not read_now:
        raise RuntimeError(f"nothing could be read: {next(iter(errors.values()), 'no days were asked for')}")

    # Does it make sense? Nobody is watching when this runs, so doubt means nothing is stored or marked as read.
    results, n_found, n_unread = sum(n for _a, _b, n in read_now), sum(map(len, found.values())), sum(tally.unread_on.values())
    quiet = silences(read_now)
    if quiet and not results:
        raise Unexpected(f"no result for any day from {quiet[0][0]} to {quiet[-1][1]}, which cannot be right: nothing was marked as read")
    if n_unread > n_found and n_unread + n_found >= 20:
        write_debug(root, tally)
        raise Unexpected(f"{n_unread} of {n_unread + n_found} corrections could not be read, so the way they are printed has probably "
                         f"changed: nothing was stored (samples in ledger/debug/corrections_unread.json; reasons: {dict(tally.why)})")

    stats = merge(root, found)
    unread.update(tally.unread_on)
    in_quiet = lambda a, b: any(x <= a and b <= y for x, y in quiet)   # noqa: E731
    older_read = [(a, b) for a, b, _n in read_now if (a, b) in older and not in_quiet(a, b)]
    done, latest = merged(done + older_read), merged((a, b) for a, b, _n in read_now if (a, b) in recent)
    write_json(root / "corrections" / "state.json", {
        "about": "The days of Commons Hansard already read for corrections. Written by pipeline/corrections.py. "
                 "`latest` is read again on every run. `unread` counts corrections, by day, that could not be read.",
        "done": done,
        "latest": latest[-1] if latest else state.get("latest") or [],
        "unread": {d: unread[d] for d in sorted(unread)}}, pretty=True)
    write_debug(root, tally)

    info = {**stats, "found": n_found, "unread": n_unread, "results": results, "requests": getattr(http, "count", 0),
            "read": f"{min(a for a, _b, _n in read_now)} to {max(b for _a, b, _n in read_now)}",
            "older_days_read": sum(span(a, b) for a, b in older_read),
            "older_days_left": max(0, span(FIRST_DAY, shift(today, -args.recheck_days)) - sum(span(a, b) for a, b in done)),
            "stopped": stopped, "failed_ranges": errors, **tally.info()}
    last = max((r["date"] for r in load(root).values()), default="")
    doubt = [f"no result for any day from {a} to {b}: too long to be right, so those days will be asked for again" for a, b in quiet]
    if n_unread > n_found and n_unread >= 5:
        doubt.append(f"{n_unread} of {n_unread + n_found} corrections in the days read could not be read: the way they are printed may have changed")
    if last and span(last, today) > QUIET_DAYS:
        doubt.append(f"no correction printed since {last} has been found, which is unusual: the source may have changed")
    # What was read is kept, but the status table on the site shows the doubt instead of "Working".
    return {**info, "ok": False, "error": ". ".join(doubt)} if doubt else info


# ---------------------------------------------------------------- what the pages read (called by build.py)

def covered(state: dict) -> list[list[str]]:
    """Every range of days that has been read, the most recent days included."""
    latest = state.get("latest")
    return merged(list(state.get("done") or []) + ([latest] if latest else []))


def site_files(root: Path, people: dict, keep=lambda records: records) -> tuple[dict[str, object], Counter]:
    """The files under docs/data for the corrections, and how many each person has. The shapes are in DATA.md.

    `people` is the roster by id: a record tied to someone who is not in it is shown without a link. `keep`
    takes out records the owner has withdrawn.
    """
    state, records = load_state(root), []
    for r in keep(load(root)).values():
        person = people.get(r.get("person_id"))
        rec = {k: v for k, v in r.items() if k != "retrieved"}
        rec["person_id"] = person["id"] if person else None
        if person:
            rec["member_name"] = person.get("name") or rec["member_name"]
        rec["marks"] = marks(r["said"], r["corrected"])
        records.append(rec)
    records.sort(key=lambda r: r["id"])
    records.sort(key=lambda r: r["date"], reverse=True)

    read = covered(state)
    whole = lambda a, b: any(x <= a and b <= y for x, y in read)   # noqa: E731
    read_to = read[-1][1] if read else ""
    months = Counter(r["date"][:7] for r in records)
    years = Counter(int(r["date"][:4]) for r in records)
    ends = [int(d[:4]) for d in ([read[0][0], read_to] if read else [])] + list(years)
    listed = range(min(ends), max(ends) + 1) if ends else []
    of: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        if r["person_id"]:
            of[r["person_id"]].append(r)
    files: dict[str, object] = {"corrections.json": {
        "source": SOURCE, "read_from": read[-1][0] if read else "", "read_to": read_to,
        "n": len(records), "people": len(of), "unread": sum(v for v in (state.get("unread") or {}).values() if isinstance(v, int)),
        "years": [{"year": y, "n": years[y], "complete": whole(f"{y}-01-01", min(f"{y}-12-31", read_to) or f"{y}-12-31")} for y in listed],
        "by_month": [{"m": m, "n": months[m]} for m in sorted(months)],
        "newest": records[:NEWEST]}}
    for pid, rows in of.items():
        files[f"corrections/{pid.replace(':', '-')}.json"] = {"id": pid, "corrections": rows}
    return files, Counter({pid: len(rows) for pid, rows in of.items()})


# ---------------------------------------------------------------- command line

def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Read the House of Commons' own record of corrections into the ledger.")
    ap.add_argument("--max-days", type=int, default=MAX_DAYS, help=f"how many older days, not read before, to read in this run, newest first (default {MAX_DAYS}; 0 reads only the recent ones)")
    ap.add_argument("--recheck-days", type=int, default=RECHECK_DAYS, help=f"the most recent days, read again on every run (default {RECHECK_DAYS})")
    ap.add_argument("--window-days", type=int, default=WINDOW_DAYS, help=f"how many days to ask for at once (default {WINDOW_DAYS})")
    ap.add_argument("--budget", type=int, default=BUDGET, help=f"the most requests to make in one run (default {BUDGET})")
    ap.add_argument("--ledger", default=str(common.LEDGER), help="the ledger folder (default: ledger)")
    ap.add_argument("--report", default="", help="the run report file (default: docs/data/status.json)")
    args = ap.parse_args(argv)
    if min(args.recheck_days, args.window_days, args.budget) < 1 or args.max_days < 0:
        ap.error("--recheck-days, --window-days and --budget must be at least 1, and --max-days not below 0")
    return args


def main(argv=None, http=None) -> int:
    args = parse_args(argv)
    common.Report(args.report or None).run(NAME, run, args, http)
    return 0


if __name__ == "__main__":
    sys.exit(main())

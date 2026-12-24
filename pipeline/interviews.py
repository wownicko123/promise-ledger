#!/usr/bin/env python3
"""Prepare queued interviews for checking: transcript in, numbered statements with candidate evidence out.

    python pipeline/interviews.py [--ledger ledger] [--queue pipeline/config/interviews.yml]

For each entry in the queue that has no work file yet (or whose transcript or entry changed):

  1. read the transcript: a file in this repository, or an https page the entry names. Parliament
     publishes two of these sources for programs, and there they are read: Hansard from its data
     service, which names the speaker of every contribution (the page itself only when that service
     cannot be used), and committee evidence through the Committees API (never from the page, which
     robots.txt keeps programs off);
  2. split it into speaker turns with the reader for that kind of page, chosen by the address (LAYOUTS);
  3. THE GATE (check_turns). A reporter's or an MP's question must never be joined to the answer and
     published as the politician's own words. So a transcript is used only when it is certain who is
     speaking. Otherwise nothing of it is stored, and the run report says why, with the number of
     turns under each label and never a word of the text;
  4. split what the listed speakers said into statements of one to three sentences, at most 400
     characters. Nobody else's words are ever a statement: the question before an answer is kept as
     `context`, under the label of whoever asked it;
  5. attach the stored fact-checks closest in wording (match.py) and the official series whose
     names appear in statements that carry a figure (figures.py);
  6. write ledger/ai/work/interviews/<id>.json for the AI pass and ledger/transcripts/<id>.json
     (the bare statement list) for ai_apply.py to merge findings into.

Only entries marked `licence: open` (an official transcript under an open licence) are prepared.
This repository is public, and a prepared transcript is stored in it whole, so anything else, a
broadcast interview above all, waits: the run report says "needs a transcript under an open
licence" and not a word of it is written anywhere.

Two more things are checked before a transcript is used: the date on the page must be the entry's
date, and a job title used as a label ("The Prime Minister") must be the office the roster says that
person held on that day.

Besides the hand-kept queue it reads ledger/ai/sessions.json, the sessions discover.py found.

Nothing here judges anything. It never fetches an address the queue entry did not give (Parliament's
two services, for the same transcript, are the one exception), never anything but https (redirects
included), and never a page against a site's robots.txt. Whatever cannot be read is reported as
"needs a transcript" in the run report and the run moves on.

Speech-to-text from audio is NOT built yet: see transcribe_audio() below.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import codecs
import hashlib
import html.parser
import ipaddress
import json
import re
import sys
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

import ai_queue  # noqa: E402
import common  # noqa: E402
import figures  # noqa: E402
from common import clean, gen_suffix, http_url, iso_date, name_key, read_json, read_jsonl, write_json  # noqa: E402

STATEMENT_LIMIT = 400        # characters: the same limit DATA.md and validate.py put on a published statement
CONTEXT_LIMIT = 300
SOFT_LENGTH = 200            # a statement this long is closed at the next sentence unless that sentence leans on it
MAX_BYTES = 5_000_000        # a transcript bigger than this is not a transcript

# The gate (check_turns).
MIN_TURNS = 5                # at least this many turns by each listed speaker, and by the people asking
UNPLACED_ONE_IN = 50         # at most one turn in this many may be by nobody we can name
RUN_TOGETHER_ONE_IN = 100    # at most one turn in this many may be a listed speaker's with somebody else's label inside it
DROPPED_ONE_IN = 10          # at most one in this many of a speaker's turns may show that a question's label was lost
LEFT_OUT_ONE_IN = 5          # and at most one in this many may be left out for any reason at all

READER_VERSION = 2           # raise it when the reading or the gate changes: every page is then read again


class NeedsTranscript(Exception):
    """The transcript could not be had. The reason goes in the run report; the run carries on."""


# ---------------------------------------------------------------- reading

def transcribe_audio(entry: dict) -> str:
    """HOOK, NOT BUILT: speech-to-text for an entry that gives `audio`.

    The plan (research note A3) is NVIDIA Parakeet through onnx-asr with sherpa-onnx speaker
    labels, installed from requirements-asr.txt. Until that is built and measured on the runner,
    an entry with only audio is reported as needing a transcript.
    """
    raise NeedsTranscript("speech-to-text is not built yet: add a transcript")


def fetch_https(url: str, http=None, api: bool = False) -> str:
    """One page, only over https, only from a named public host, only if robots.txt allows it.

    `api=True` is for Parliament's two services alone (hansard-api and committees-api.parliament.uk):
    documented public APIs, not web pages, so robots.txt does not apply to them (the rule in
    common.Http.get), and they may not redirect elsewhere.
    """
    u = urllib.parse.urlsplit(url)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or "." not in host or u.username or u.password:
        raise NeedsTranscript("the transcript address is not a plain https address")
    try:
        ipaddress.ip_address(host)
        raise NeedsTranscript("the transcript address is a bare IP address")
    except ValueError:
        pass
    http = http or common.Http()
    try:
        r = http.get(url, robots=False) if api else http.get(url)
        final = str(getattr(r, "url", url) or url)
        # a redirect must not lead where the entry could not have pointed: still https, still allowed by robots.txt
        if final != url and (not final.startswith("https://") or (
                (urllib.parse.urlsplit(final).hostname or "").lower() != host if api else not http.allowed(final))):
            raise NeedsTranscript("the address redirects to a page that may not be fetched")
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding or "utf-8"
        text = r.text
    except NeedsTranscript:
        raise
    except common.Blocked as e:
        raise NeedsTranscript(f"not fetched: {e}") from e
    except Exception as e:  # noqa: BLE001
        status = getattr(getattr(e, "response", None), "status_code", None)
        raise NeedsTranscript(f"could not be fetched ({f'the site answered {status}' if status else type(e).__name__})") from e
    if len(text) > MAX_BYTES * (2 if api else 1):      # an API's answer can hold the page in base64
        raise NeedsTranscript("the page is too large to be a transcript")
    return text


def read_repo_file(path: str) -> str:
    full = (common.ROOT / path).resolve()
    if not full.is_relative_to(common.ROOT.resolve()) or not full.is_file():      # no reading outside the repository
        raise NeedsTranscript(f"transcript file {path!r} is not in the repository")
    if full.stat().st_size > MAX_BYTES:
        raise NeedsTranscript("the transcript file is too large")
    return full.read_text(encoding="utf-8-sig", errors="replace")


# ---------------------------------------------------------------- a web page as text (also used by ai_apply.py to check quotes)

class _Text(html.parser.HTMLParser):
    """The readable text of a page, one block per line. <main> or <article> only, when the page has one."""
    SKIP = {"script", "style", "nav", "header", "footer", "aside", "form", "noscript", "svg", "button", "select", "template"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "blockquote", "section", "article", "main", "dt", "dd"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.all, self.core, self.skip, self.depth = [], [], 0, 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag in ("main", "article"):
            self.depth += 1
        if tag in self.BLOCK:
            self._add("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag in ("main", "article") and self.depth:
            self.depth -= 1
        if tag in self.BLOCK:
            self._add("\n")

    def handle_data(self, data):
        if not self.skip:
            self._add(data)

    def _add(self, s):
        self.all.append(s)
        if self.depth:
            self.core.append(s)


def html_to_text(page: str) -> str:
    p = _Text()
    p.feed(page)
    text = "".join(p.core) if "".join(p.core).strip() else "".join(p.all)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


# ---------------------------------------------------------------- a transcript as its reader sees it: one Line per paragraph

class Line(NamedTuple):
    """One paragraph, heading or list item of a transcript."""
    text: str
    lead: str = ""             # the words in bold or italics that open it
    numbered: bool = False     # an item of a numbered list: the reader sees "12." in front of it


_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"))
_EMPHASIS_STYLE = re.compile(r"font-weight\s*:\s*(?:bold|[6-9]00)|font-style\s*:\s*italic", re.I)
_NOTE_MARK = re.compile(r"\s*[\[(]?(?:\d{1,3}|[*†‡§])[\])]?\s*")


def squash(text: str) -> str:
    """One space between words, and none of the characters that nobody can see."""
    return " ".join(text.translate(_INVISIBLE).split())


class _Page(html.parser.HTMLParser):
    """A transcript page, cut where its reader sees a new line.

    It relies on the page's structure as little as it can, because the pages could not be seen when
    this was written. Unlike _Text it keeps a <header> (names and dates can stand in one) and the line
    breaks of a <pre>, notes which words are bold or italic and which list items the browser numbers,
    and leaves out what the reader does not see. Raised figures that mark a footnote are dropped:
    "4.2" with a raised 1 must not become 4.21.
    """
    SKIP = (_Text.SKIP - {"header"}) | {"iframe", "object"}
    BLOCK = _Text.BLOCK | {"header", "footer", "aside", "nav", "form", "figure", "figcaption", "ul", "ol", "dl", "table", "caption",
                           "hr", "pre", "address", "details", "summary"}
    EMPHASIS = {"b", "strong", "i", "em", "u"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.in_title = "", False
        self.skip: list[str] = []                      # open elements whose content is left out
        self.inline: list[tuple[str, bool]] = []       # open inline elements, and whether each is bold or italic
        self.lists: list[str] = []
        self.core = self.pre = 0                       # how deep inside <main> or <article>, and inside <pre>
        self.raised: str | None = None                 # the text of an open <sup>
        self.chunks: list[tuple[str, str, bool, bool, bool]] = []      # kind, text, in core, emphasised, in <pre>

    def _put(self, kind: str, text: str = "") -> None:
        self.chunks.append((kind, text, bool(self.core), any(e for _, e in self.inline), bool(self.pre)))

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag == self.skip[-1] and tag not in _VOID:
                self.skip.append(tag)                  # the same element again inside it: its end tag comes first
            return
        a = {k: v or "" for k, v in attrs}
        if tag in ("main", "article"):
            self.core += 1
        if tag in self.BLOCK:
            self._put("break")
        if tag not in _VOID and (tag in self.SKIP or "hidden" in a or re.search(r"display\s*:\s*none", a.get("style", ""), re.I)):
            self.skip.append(tag)
            self._put("text", " ")
        elif tag == "title":
            self.in_title = True
        elif tag == "pre":
            self.pre += 1
        elif tag in ("ul", "ol"):
            self.lists.append(tag)
        elif tag == "li" and self.lists[-1:] == ["ol"]:
            self._put("number")
        elif tag in ("td", "th"):
            self._put("text", " ")
        elif tag == "sup":
            self.raised = ""
        elif tag in self.EMPHASIS or tag in ("span", "font", "a"):
            self.inline.append((tag, tag in self.EMPHASIS or bool(_EMPHASIS_STYLE.search(a.get("style", "")))))

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
            return
        if tag == "title":
            self.in_title = False
        elif tag == "sup" and self.raised is not None:
            raised, self.raised = self.raised, None
            if not _NOTE_MARK.fullmatch(raised):
                self._put("text", raised)
        elif tag in ("ul", "ol") and self.lists:
            self.lists.pop()
        at = next((i for i in range(len(self.inline) - 1, -1, -1) if self.inline[i][0] == tag), None)
        if at is not None:
            del self.inline[at]
        if tag in self.BLOCK:
            self._put("break")
        if tag == "pre" and self.pre:
            self.pre -= 1
        if tag in ("main", "article") and self.core:
            self.core -= 1

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif self.raised is not None:
            self.raised += data
        elif not self.skip:
            self._put("text", data)

    def lines(self, core: bool, opens, strict: bool = True) -> list[Line]:
        """The lines of <main>/<article>, or of the whole page. `opens` and `strict` are as for wrapped()."""
        out: list[Line] = []
        held: list[tuple[str, bool, bool]] = []
        numbered = False
        for kind, text, inside, emphasised, pre in [*self.chunks, ("break", "", True, False, False)]:
            if core and not inside:
                continue
            if kind == "text":
                held.append((text, emphasised, pre))
                continue
            if any(p for _, _, p in held):
                out += wrapped("".join(t if p else re.sub(r"\s+", " ", t) for t, _, p in held), opens, strict)
            else:
                whole = squash("".join(t for t, _, _ in held))
                if whole:
                    lead = ""
                    for t, bold, _ in held:
                        if t.strip() and not bold:
                            break
                        lead += t
                    out.append(Line(whole, squash(lead), numbered))
                    numbered = False
            held = []
            numbered = numbered or kind == "number"
        return out


def wrapped(text: str, opens, strict: bool = True) -> list[Line]:
    """Plain text, hard-wrapped or not, as one Line per paragraph.

    `opens(line)` says whether a line begins with a speaker's label: such a line always starts a new
    paragraph. How those lines are set out shows how this text marks a paragraph: by a blank line, by
    indenting its first line, or by indenting all the others. If nothing marks one, every line stands
    alone. Where sentences then run on from line to line, a lost label could hide anywhere, so
    `strict` (every official layout) refuses such a text.
    """
    text = re.sub(r"\[\[Page [^\]\n]*\]\]", " ", text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n"))
    if "``" in text:                                   # the quotation marks and dashes of the government printer's plain text
        text = re.sub(r"(?<!-)--(?!-)", "—", text.replace("``", "“").replace("''", "”"))
    rows: list[tuple[str, int, bool]] = []             # text, indent, after a blank line
    blank = False
    for raw in text.translate(_INVISIBLE).replace("\xa0", " ").expandtabs().split("\n"):
        if raw.strip():
            rows.append((squash(raw), len(raw) - len(raw.lstrip()), blank))
        blank = bool(rows) and not raw.strip()
    first = [opens(t) for t, _, _ in rows]
    heads = Counter(indent for (_, indent, _), f in zip(rows, first) if f)
    bodies = Counter(indent for (_, indent, after), f in zip(rows, first) if not f and not after)
    head = heads.most_common(1)[0][0] if heads else 0
    # the lines that carry a paragraph on: the usual indent that is not the labels' own, if a good part of the lines has it
    body = next((i for i, n in bodies.most_common() if i != head and 5 * n >= sum(bodies.values())), head) if heads else 0
    gaps = [after for (_, _, after), f in zip(rows[1:], first[1:]) if f] or [any(after for _, _, after in rows)]
    spaced = 2 * sum(gaps) > len(gaps)
    if strict and head == body and not spaced and sum(t[0].islower() and not f for (t, _, _), f in zip(rows, first)) > max(2, len(rows) // 10):
        raise NeedsTranscript("its lines are cut at a fixed width and nothing marks where a paragraph begins")
    out: list[Line] = []
    for (t, indent, after), f in zip(rows, first):
        new = after or f or (indent >= head if head > body else indent <= head if head < body else not spaced)
        if new or not out:
            out.append(Line(t))
        else:
            before = out[-1].text
            out[-1] = Line(before + ("" if re.search(r"(?<=\S)[-—]$", before) else " ") + t)
    return out


# ---------------------------------------------------------------- speakers' labels

_CONNECTORS = {"of", "the", "for", "and", "de", "van", "von", "da", "di", "la", "le", "del", "der", "bin", "al", "to",
               "du", "dos", "den", "ten", "ter", "el", "ibn", "ap", "hon", "from"}
# Openers that end in a colon but are the same person carrying on ("Look: we did it").
_DISCOURSE = {"look", "listen", "well", "so", "now", "remember", "first", "second", "third", "firstly", "secondly", "finally",
              "yes", "no", "ok", "okay", "right", "again", "but", "and", "because", "also", "one", "two", "three"}
# Labels for things nobody in the room said.
_NOTES = {"note", "notes", "editor's note", "editors note", "source", "update", "correction", "transcript", "disclaimer", "caption",
          "photo", "video", "watch", "read more", "related", "ends", "published", "location", "delivered on", "date"}
NOTE = "\x00note"
NOBODY = "?"                 # the label of a turn by someone we cannot name
# People named by what they do there. Matched whatever the capitals: "Audience members" is a label too.
_ROLE = re.compile(
    r"(?:the\s+)?(?:(?:unidentified|unknown|male|female|second|third|another|other|several|various|some)\s+)*"
    r"(?:q|a|questions?|questioners?|answers?|interviewers?|interviewee|presenter|host|moderator|reporters?|journalists?|correspondent|press|media|"
    r"speakers?|participants?|audience(?:\s+members?)?|crowd|members?\s+of\s+the\s+(?:audience|public|press)|interpreter|translator|aide|staff(?:er)?|"
    r"announcer|operator|chair(?:man|woman|person)?|clerk|witness(?:es)?|hon\.?\s+members?|voices?|man|woman|child|student|guest|attendee|caller)"
    r"(?:\s*#?\s*\d{1,2})?", re.I)
_ROLE_WORD = re.compile(r"\b(?:reporter|journalist|questioner|question from|interviewer|presenter|moderator|correspondent|audience member)\b", re.I)
_ASKING = re.compile(r"(?:the\s+)?(?:q|questions?|questioners?|interviewers?|reporters?|journalists?|press|media)", re.I)


def without_brackets(text: str) -> str:
    """"Rishi Sunak (Richmond (Yorks)) (Con)" -> "Rishi Sunak"."""
    before = None
    while before != text:
        before, text = text, re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", text)
    return squash(text)


def label_of(text: str) -> str | None:
    """How a line names its speaker ("THE PRESIDENT", "Keir Starmer", "Q"), NOTE for an editor's note, or None.

    Deliberately generous: anything that looks like a name before a colon starts a new turn. A false
    alarm only loses a sentence from the record; a missed label would put one person's words in
    another's mouth.
    """
    label = re.sub(r"^[\W\d_]+", "", without_brackets(text)).strip(" *•–—-")               # "12 Chair", "• Chair"
    low = label.lower().replace("’", "'").strip(". ")
    if low in _NOTES or re.match(r"(?:note|correction|clarification) (?:by|from) ", low):
        return NOTE
    words = label.split()
    if not low or low in _DISCOURSE or len(words) > 14:
        return None
    if _ROLE.fullmatch(low) or len(words) <= 6 and _ROLE_WORD.search(low):
        return label
    if re.search(r"[?!;:“”\"…]", label) or not words[0][:1].isupper():
        return None
    named = all(w[:1].isupper() or w[:1].isdigit() or w[:1] in "&#/" or w.lower().strip(".,") in _CONNECTORS for w in words)
    return label if named else None


def _plain(label: str) -> str:
    """A label without its brackets, closing punctuation and capitals, for comparing."""
    return without_brackets(str(label)).strip(" :.").casefold()


def resolve(label: str, speakers: list[str], labels: dict[str, str]) -> str:
    """The listed speaker a transcript label means, or "" if it is nobody on the list.

    The entry's own `labels` map decides first. Otherwise the whole name must match (titles and case
    aside, "Jr." and the like not), or the label must be the bare surname of exactly one listed speaker.
    A title with a surname is never guessed at: "Mrs. Trump" and "Dr. Biden" are not the President.
    Nor are initials and job titles: "PM" could be the Prime Minister or the presenter.
    """
    low = _plain(label)
    if not low:
        return ""
    for k, v in labels.items():
        if _plain(k) == low:
            return v if v in speakers else ""
    key = name_key(label)
    if not key:
        return ""
    for s in speakers:
        if name_key(s) == key and gen_suffix(s) == gen_suffix(label):
            return s
    if len(low.split()) > 1:
        return ""
    surname = [s for s in speakers if name_key(s).split()[-1:] == [key]]
    return surname[0] if len(surname) == 1 else ""


# ---------------------------------------------------------------- one finder per layout: who starts speaking on this line?

WHO, GAP, ASIDE, END = "who", "gap", "aside", "end"


class Found(NamedTuple):
    """What a line is, when it is not simply more words from whoever was speaking.

    WHO    somebody starts to speak: `label` says who (NOBODY when that cannot be told), `rest` is what they say
    GAP    nobody's words (a heading, "Sitting suspended."): whoever speaks next has to be named
    ASIDE  nobody's words, and it changes nothing ("[Laughter]", "Copy link")
    END    the transcript is over
    """
    kind: str
    label: str = ""
    rest: str = ""
    why: str = ""              # why nobody can be named, when label is NOBODY


_STAMP = r"(?:\d{1,2}:)?\d{1,2}:\d{2}"
_Q = re.compile(r"[Qq](?:\s?\d{1,4})?(?![\w&'’])[.:)]*\s*(?P<rest>.*)|Q(?P<joined>[A-ZÀ-Þ][a-zà-ÿ’'].*)", re.S)     # "Q", "Q.", "Q12", and "QWhen"
_NUMBER = re.compile(r"(?:Q\s?\d{1,4}(?!\d)[.:)]*|\d{1,4}(?:[.)](?!\d)|$))\s*(?P<rest>.*)", re.S)                   # "Q12", "12."
_CLOSED = re.compile(r"[.?!:;,…—–\-\"”’'\])*]$")
_SMALL = _CONNECTORS | {"in", "on", "at", "with", "from", "by", "a", "an", "as", "or", "vs"}


def colon_label(text: str) -> tuple[str, str] | None:
    """("Harriett Baldwin", the words after the colon) when a line begins with somebody's name and a colon."""
    m = re.match(r"([^:]{1,100}?)\s*:(?!//)(.*)$", text, re.S)
    if not m or (m[1][-1:].isdigit() and m[2][:1].isdigit()):          # a time of day
        return None
    label = label_of(m[1])
    return (label, m[2].strip()) if label else None


def name_line(text: str) -> str:
    """The speaker's name when that is all the line holds, the way Hansard sets it; else ""."""
    bare = without_brackets(text)
    label = label_of(bare) if bare and not _CLOSED.search(bare) else None
    return label if label and label != NOTE and len(label.split()) > 1 else ""


def _titled(text: str) -> bool:
    words = [w for w in re.split(r"[\s/]+", text) if w[:1].isalpha() and w.lower() not in _SMALL]
    return bool(words) and sum(w[:1].isupper() for w in words) >= 0.8 * len(words)


def heading(text: str) -> bool:
    """A line that is nobody's sentence: nothing closes it, and it is short or set With Capitals Like a Title."""
    if _CLOSED.search(text):
        return bool(re.search(r"\b(?:Jr|Sr|Inc|Corp|Co|U\.S|D\.C)\.$", text)) and _titled(text)
    return len(text.split()) <= 12 or _titled(text)


# "The Prime Minister indicated assent." and other lines in which the record describes what happened
_ACTION = re.compile(
    r"(?:[\w.’'-]+\s+){0,6}indicated\s+(?:his\s+|her\s+|their\s+)?(?:assent|dissent)\b.{0,20}"
    r"|(?:the\s+)?(?:sitting|committee|meeting|session|proceedings|hearing)\b.{0,60}\b(?:suspended|resumed|adjourned)\b.{0,60}"
    r"|on\s+resuming\b.{0,60}|(?:the\s+)?(?:witness(?:es)?|prime\s+minister|members?)\s+(?:withdrew|nodded|shook\s+\w+\s+heads?)\b.{0,40}"
    r"|.{0,60}\bhon\.\s+members\s+rose\b.{0,10}|examination\s+of\s+witness(?:es)?\b.{0,60}", re.I)


def find_committee(line: Line, cur: dict | None, own) -> Found | None:
    """Select committee evidence: "Q1  Harriett Baldwin: …", "1. Chair: …", "The Prime Minister: …"."""
    m = _NUMBER.fullmatch(line.text) or _Q.fullmatch(line.text)
    rest = (m["rest"] or "") if m else line.text
    if _ACTION.fullmatch(rest):
        return Found(GAP)
    hit = colon_label(rest)
    if hit:
        front = hit[0] == NOTE or hit[0].lower().strip(".") in ("witness", "witnesses", "i", "ii", "iii", "iv", "present")
        return Found(GAP) if front else Found(WHO, *hit)
    if m and line.text[0] in "Qq":
        return Found(WHO, "Q", rest or m.groupdict().get("joined") or "")
    if m or line.numbered:                             # a question's number with no name: nobody can say whose words these are
        return Found(WHO, NOBODY, rest, "a number with no name")
    return Found(GAP) if heading(rest) else None


def find_hansard(line: Line, cur: dict | None, own) -> Found | None:
    """A Hansard page: the speaker's name on a line of its own, "Martin Rhodes (Glasgow North) (Lab)", and the words below it."""
    text = re.sub(r"\s*[\[(]\d{5,7}[\])]$", "", line.text)              # a question's number in the order book
    named = cur is not None and not cur["pieces"]                      # a name has just been given and no words yet
    if re.search(r"\bdebated on\b", text) and find_dates(text):
        return Found(GAP)
    if not without_brackets(text):
        return Found(ASIDE if named else GAP)                          # "(Glasgow North) (Lab)" on the line below the name
    m = _NUMBER.fullmatch(text)
    rest = re.sub(r"^[\[(]\d{5,7}[\])]\s*", "", m["rest"]) if m else text
    name = name_line(rest)
    if name:
        return Found(WHO, name)
    if m:                                              # "Q1. If he will list …" stands under the name of whoever asks it
        return None if cur is not None and not own(cur["label"]) else Found(WHO, "Q", rest)
    if _ACTION.fullmatch(text):
        return Found(GAP)
    if heading(text):                                  # between a name and the words, only the page's own buttons can stand
        return Found(ASIDE if named and len(text.split()) <= 6 and not re.search(r"[.?!,;]", text) else GAP)
    hit = colon_label(text)
    if hit and hit[0] != NOTE and (len(hit[0].split()) > 1 or own(hit[0])):
        return Found(WHO, *hit)
    return None


_FILED = re.compile(r"(?:NOTE|Note|Categories|Locations|Names|Subjects|DCPD Number)\s*:")
_TITLES = set("""mr mrs ms miss mx dr prof professor sir dame lord lady king queen prince princess president vice prime chancellor
    secretary deputy under assistant acting senator sen representative rep congressman congresswoman governor gov lieutenant lt mayor
    speaker leader minister general gen admiral adm colonel col captain capt major maj sergeant sgt chief chairman chairwoman chair
    director administrator ambassador amb attorney press surgeon commissioner judge justice reverend rev pastor father bishop
    archbishop cardinal rabbi pope first crown sheikh emir sultan taoiseach coach officer sheriff inspector special national""".split())
_SHORT = {"mr", "mrs", "ms", "mx", "dr", "prof", "gen", "sen", "rep", "gov", "lt", "col", "adm", "sgt", "capt", "maj", "rev", "hon", "st", "amb", "cmdr", "brig"}
_ROLE_STOP = re.compile(r"((?:(?:Unidentified|Male|Female)\s+)?(?:Audience(?:\s+members?)?|Participants?|Reporters?|Interpreter|Translator|Moderator|"
                        r"Question(?:er)?|Interviewer|Staff|Aide|Member\s+of\s+the\s+audience))\.\s*(.*)$", re.I | re.S)


def stop_label(text: str, own=lambda label: "", sure: bool = False) -> tuple[str, str] | None:
    """("Ms. Liasson", the words after it) when a line begins with a label that ends in a full stop.

    A single word is no label here ("Russia. We …"), unless the entry says so. `sure=True` accepts only
    what can hardly be a sentence: a label the entry gives, a title with a name, or a role.
    """
    m = _ROLE_STOP.match(text)
    if m:
        return m[1], m[2]
    words = text.split()
    for n, w in enumerate(words[:12], 1):
        if not (re.fullmatch(r"[^\W\d_][\w'’.\-]*,?", w) and (w[0].isupper() or w.lower() in _CONNECTORS)):
            return None
        if not w.endswith(".") or w[:-1].lower() in _SHORT or re.fullmatch(r"(?:[A-Z]\.)+", w):
            continue                                   # "Mr." and "Sean M." do not end a label
        label, rest = " ".join(words[:n])[:-1], " ".join(words[n:])
        titled = n > 1 and words[0].lower().rstrip(".") in _TITLES
        if own(label) or titled:
            return label, rest
        return (label, rest) if n > 1 and not sure and not re.match(r"[a-zà-ÿ]", rest) else None
    return None


def find_compilation(line: Line, cur: dict | None, own) -> Found | None:
    """The Compilation of Presidential Documents: "The President. …", "Q. …", "Ms. Liasson. …"; subject headings on their own line."""
    m = _Q.fullmatch(line.text)
    if m:
        return Found(WHO, "Q", m["rest"] or m["joined"] or "")
    if _FILED.match(line.text):
        return Found(END)
    hit = stop_label(line.text, own)
    if hit:
        # The bare name ("Invented Name. He said …") opens a sentence about him. His label has his office or a title in it.
        bare = name_key(hit[0]).split()
        by_name = own(hit[0]) and bare[-1:] == name_key(own(hit[0])).split()[-1:] and len(bare) == len(hit[0].split())
        return Found(WHO, NOBODY, hit[1], "opening with the speaker's own name") if by_name else Found(WHO, *hit)
    hit = colon_label(line.text)                       # a colon typed for the full stop
    if hit:
        return Found(GAP) if hit[0] == NOTE else Found(WHO, *hit)
    return Found(GAP) if heading(line.text) else None


_THE_END = re.compile(r"END(?:\s*|\s+(?:\d{1,2}:\d{2}|OF\b).*)|#{3,}|-\s?30\s?-")
_CAPITALS = re.compile(r"(?:[A-ZÀ-Þ][A-ZÀ-Þ.'’-]+(?:\s+[A-ZÀ-Þ][A-ZÀ-Þ.'’-]+){1,5}|QUESTION|REPORTER|PRESS|AIDE|STAFF)\s*[;,–—-]?\s+(?=\S*[a-zà-ÿ])(?P<rest>.*)", re.S)


def find_whitehouse(line: Line, cur: dict | None, own) -> Found | None:
    """White House transcripts: "THE PRESIDENT:  …", "Q    …", "AIDE:  …", "END  1:53 P.M. EDT"."""
    m = _Q.fullmatch(line.text)
    if m:
        return Found(WHO, "Q", m["rest"] or m["joined"] or "")
    if _THE_END.fullmatch(line.text):
        return Found(END)
    hit = colon_label(line.text)
    if hit:
        return Found(GAP) if hit[0] == NOTE else Found(WHO, *hit)
    m = _CAPITALS.fullmatch(line.text)
    if m:                                              # "MS. EXAMPLE  Thank you", "MS. EXAMPLE; Thank you": a label without its colon
        return Found(WHO, NOBODY, m["rest"], "a label without its colon")
    return Found(GAP) if heading(line.text) else None


def stamped(text: str) -> tuple[float | None, str]:
    """(seconds, the line without its time) for "[01:02:03] …" and "Laura Example (00:05): …"."""
    m = re.match(rf"[\[(]?({_STAMP})[\])]?\s+(?=\S)", text)
    if m:
        return _seconds(m[1]), text[m.end():]
    m = re.match(rf"([^:]{{1,80}}?)\s*[\[(]({_STAMP})[\])]\s*(?=:)", text)
    return (_seconds(m[2]), m[1] + text[m.end():]) if m else (None, text)


def find_plain(line: Line, cur: dict | None, own) -> Found | None:
    """Any other transcript: "Laura Example: …", "Q: …", with or without the time."""
    hit = colon_label(line.text)
    if hit:
        return Found(GAP) if hit[0] == NOTE else Found(WHO, *hit)
    m = _NUMBER.fullmatch(line.text)
    inner = colon_label(m["rest"]) if m else None
    if inner and inner[0] != NOTE:
        return Found(WHO, *inner)
    m = _Q.fullmatch(line.text)
    if m:
        return Found(WHO, "Q", m["rest"] or m["joined"] or "")
    return Found(GAP) if heading(line.text) and _titled(line.text) else None


LAYOUTS = {"committee": find_committee, "hansard": find_hansard, "compilation": find_compilation, "whitehouse": find_whitehouse,
           "plain": find_plain}


def layout_for(address: str) -> str:
    """Which reader a page needs, from its address."""
    u = urllib.parse.urlsplit(address or "")
    host, path = (u.hostname or "").lower(), u.path.lower()
    if host == "committees.parliament.uk" and path.startswith("/oralevidence/"):
        return "committee"
    if host == "hansard.parliament.uk":
        return "hansard"
    if host in ("www.govinfo.gov", "govinfo.gov") and "/dcpd-" in path:
        return "compilation"
    if re.fullmatch(r"(?:www\.)?whitehouse\.gov|[\w-]*whitehouse\d?\.archives\.gov", host):
        return "whitehouse"
    return "plain"


# ---------------------------------------------------------------- the date on the page

_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_M = "|".join(rf"{m[:3]}(?:{m[3:]})?" if m != "september" else "sept?(?:ember)?" for m in _MONTHS)
_DATE = re.compile(rf"\b(?:(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m1>{_M})\.?,?\s+(?P<y1>(?:19|20)\d\d)"
                   rf"|(?P<m2>{_M})\.?\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y2>(?:19|20)\d\d)"
                   rf"|(?P<y3>(?:19|20)\d\d)-(?P<m3>\d\d)-(?P<d3>\d\d))\b", re.I)


def find_dates(text: str) -> list[tuple[str, int, int]]:
    """Every full date in a line as (YYYY-MM-DD, start, end)."""
    out = []
    for m in _DATE.finditer(text):
        day, month, year = m["d1"] or m["d2"] or m["d3"], m["m1"] or m["m2"] or m["m3"], m["y1"] or m["y2"] or m["y3"]
        n = int(month) if month.isdigit() else next(i for i, name in enumerate(_MONTHS, 1) if name[:3] == month[:3].lower())
        iso = iso_date(f"{year}-{n:02d}-{int(day):02d}")
        if iso:
            out.append((iso, m.start(), m.end()))
    return out


def page_dates(reading: Reading) -> list[str]:
    """The day the session took place, as the page gives it above the first words: usually one date, or none.

    The best evidence on the page decides: the sitting day of a Hansard page, then a line that holds
    only a date, then any date in the page's title or opening lines. A date of publication is used
    only when there is nothing else, because a transcript can come out days after the session.
    """
    ranks: dict[int, list[str]] = {}
    for text, said in [(reading.title, False), *reading.head]:
        for iso, start, end in find_dates(text):
            alone = not re.sub(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|\bon\b|\bdate\b|[\W_]", "", text[:start] + text[end:], flags=re.I)
            before = text[max(0, start - 60):start].lower()
            rank = (0 if "debated on" in before else 3 if re.search(r"publish|issued|release|updated|printed|posted|uploaded", before) else 1 if alone else 2)
            if rank < 2 or not said:                   # a date somebody mentions while speaking says nothing about the session
                ranks.setdefault(rank, []).append(iso)
    if reading.layout not in ("committee", "compilation"):              # elsewhere a line with only a date can be the day it was posted
        ranks = {**ranks, 1: ranks.get(1, []) + ranks.pop(2, [])}
    return next((list(dict.fromkeys(ranks[r])) for r in sorted(ranks) if ranks[r]), [])


def in_words(iso: str) -> str:
    return f"{int(iso[8:])} {_MONTHS[int(iso[5:7]) - 1].capitalize()} {iso[:4]}" if iso else "no date"


# ---------------------------------------------------------------- lines -> turns

@dataclass
class Reading:
    """What a reader made of a transcript, before the gate has looked at it."""
    layout: str
    turns: list[dict] = field(default_factory=list)      # {"label", "pieces": [(seconds or None, paragraph)], "gap"}, in order
    head: list[tuple] = field(default_factory=list)      # (line, whether it is part of somebody's turn), above a listed speaker's first words
    loose: list[tuple] = field(default_factory=list)     # words above the first label: nobody is named for them
    title: str = ""
    dated: str = ""                                      # the day of the session, when the source gives it as data
    certain: bool = False                                # the source itself names the speaker of every contribution


_REACTION = re.compile(r"\b(?:applause|laugh(?:ter|s|ing)?|chuckl\w+|inaudible|indiscernible|unintelligible|cross-?\s?talk|music|cheer(?:s|ing)?|"
                       r"pauses?|silence|boo(?:s|ing)?|interruptions?|off[- ]mic\w*|phonetic|ph|sic)\b", re.I)
_BUTTONS = re.compile(r"(?:share|copy|link|jump|go)(?: to| this| a)*(?: specific)?(?: contribution| debate| page| speech| link| section)*|toggle showing location of column.*|"
                      r"column \d+\w*|\d{1,2}[.:]\d{2}\s*(?:am|pm)?|[\[(]\d{5,7}[\])]|back to top|expand(?: all)?|collapse(?: all)?|print|cite|citation|permalink|previous|next", re.I)
_LEADING_NOTE = re.compile(r"(?:[\[(][^\[\]()]*[\])]\s*)+(?=\S)")
_FOOTNOTE = re.compile(r"(?:\[\d{1,3}\]|[*†‡]+)\s*\S.*", re.S)         # "[1] Note by the witness: …" at the foot of the page


def _bold_label(line: Line, own) -> Found | None:
    """A name in bold or italics that opens a line without the punctuation of a label. It ends the turn
    before it, but it never puts words in a listed speaker's mouth."""
    lead = line.lead.rstrip(" .:")
    if not lead or line.lead == line.text or not line.text.startswith(line.lead) or len(lead.split()) > 9:
        return None
    rest = line.text[len(line.lead):].strip()
    if re.fullmatch(r"Q\s?\d{0,4}", lead):
        return Found(WHO, "Q", rest)
    label = label_of(lead)
    if not label or label == NOTE or len(label.split()) < 2:
        return None
    return Found(WHO, NOBODY, rest, "a label without its punctuation") if own(label) else Found(WHO, label, rest)


def collect(lines: list[Line], layout: str, own, title: str = "", page: bool = False) -> Reading:
    """Turns from lines. Words belong to a speaker only while an unbroken run of paragraphs leads back to that speaker's label."""
    find = LAYOUTS[layout]
    turns: list[dict] = []
    head: list[tuple] = []
    loose: list[tuple] = []
    cur: dict | None = None
    gap = begun = False
    for line in lines:
        t, text = stamped(line.text) if layout == "plain" else (None, line.text)
        set_apart = bool(line.lead) and line.lead == line.text
        bare = _LEADING_NOTE.sub("", text, count=1) if text[:1] in "[(" else text        # "(Applause.) THE PRESIDENT: …"
        if _BUTTONS.fullmatch(text):
            found = Found(ASIDE)
        elif not re.search(r"\w", text) or _FOOTNOTE.fullmatch(text):
            found = Found(GAP)                         # "* * *", "[1] Note by the witness: …"
        elif re.fullmatch(r"\[[^\[\]]*\]" if layout == "hansard" else r"[\[(][^\[\]()]*[\])][.,]?", text):
            found = Found(ASIDE if _REACTION.search(text) and len(text.split()) <= 4 else GAP)
        else:
            found = find(line._replace(text=bare), cur, own) or _bold_label(line, own)
            if found is None and page and heading(text):
                found = Found(GAP)
            if found is None and cur and set_apart and not cur["set_apart"]:
                found = Found(WHO, NOBODY, text, "a paragraph set apart")       # in bold among plain ones: an unlabelled question, perhaps
        if found and found.kind == END and any(x["pieces"] for x in turns):
            break
        begun = begun or bool(cur and cur["pieces"] and own(cur["label"])) or bool(found and found.kind == WHO and found.rest and own(found.label))
        if not begun:
            head.append((text, bool(found and found.kind == WHO and found.rest or not found and cur)))
        if found and found.kind == WHO:
            cur = {"label": found.label, "pieces": [(t, found.rest)] if found.rest else [], "gap": gap, "set_apart": set_apart, "why": found.why}
            turns.append(cur)
            gap = False
        elif found and found.kind != ASIDE:
            if cur and cur["pieces"] and heading(text) and not _CLOSED.search(cur["pieces"][-1][1]):
                # the line may be the rest of an unfinished sentence: nobody is quoted with half of one
                cur["label"], cur["why"] = NOBODY, "a sentence cut in two"
            cur, gap = None, True
        elif found:
            continue
        elif cur is not None:
            cur["pieces"].append((t, text))
        elif any(x["pieces"] for x in turns):          # words after a heading or a break, and nobody named: whose are they?
            cur = {"label": NOBODY, "pieces": [(t, text)], "gap": gap, "set_apart": set_apart, "why": "no label after a heading or a note"}
            turns.append(cur)
            gap = False
        else:
            loose.append((t, text))
    return Reading(layout, turns, head, loose, squash(title))


# ---------------------------------------------------------------- captions and JSON -> turns

def _seconds(stamp: str) -> float:
    parts = [float(x) for x in stamp.replace(",", ".").split(":")]
    return round(sum(v * 60 ** i for i, v in enumerate(reversed(parts))), 3)


_CUE_TIME = re.compile(r"((?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})\s*-->\s*((?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})")
_TAG = re.compile(r"<[^>]*>")
_VOICE = re.compile(r"<v(?:\.[\w.]+)?\s+([^>]+)>")


def _own_cues(raw: str) -> list[dict]:
    """A plain reader for .vtt and .srt: blocks of 'start --> end' followed by text. Used when webvtt-py cannot be."""
    cues = []
    for block in re.split(r"\n\s*\n", raw.replace("\r\n", "\n").replace("\r", "\n")):
        lines = block.strip().split("\n")
        at = next((i for i, line in enumerate(lines) if _CUE_TIME.search(line)), None)
        if at is None:
            continue
        body = "\n".join(lines[at + 1:])
        voice = _VOICE.search(body)
        cues.append({"t": _seconds(_CUE_TIME.search(lines[at])[1]), "speaker": voice[1].strip() if voice else "", "text": _TAG.sub("", body)})
    return cues


def caption_cues(raw: str, fmt: str) -> list[dict]:
    """Cues of a .vtt or .srt file as [{t, speaker, text}], through webvtt-py when it is installed and accepts the file."""
    try:
        import webvtt
        cues = [{"t": _seconds(c.start), "speaker": (getattr(c, "voice", None) or "").strip(), "text": c.text}
                for c in webvtt.from_string(raw.lstrip("\ufeff"), format=fmt)]
        if cues:
            return cues
    except Exception:  # noqa: BLE001 - not installed, or a file it will not read: the plain reader below copes with more
        pass
    return _own_cues(raw)


def json_cues(raw: str) -> list[dict]:
    data = json.loads(raw)
    if isinstance(data, dict):
        data = next((data[k] for k in ("segments", "snippets", "transcript", "statements", "cues") if isinstance(data.get(k), list)), [])
    cues = []
    for d in data if isinstance(data, list) else []:
        if isinstance(d, dict) and isinstance(d.get("text"), str):
            t = next((d[k] for k in ("start", "t", "offset") if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool)), None)
            cues.append({"t": None if t is None else float(t), "speaker": str(d.get("speaker") or ""), "text": d["text"]})
    return cues


def cue_turns(cues: list[dict]) -> list[dict]:
    """Turns from caption cues. A cue names its speaker with a voice tag, a "NAME:" prefix, or not at all."""
    turns: list[dict] = []
    last_line = None
    for cue in cues:
        for line in (cue.get("text") or "").split("\n"):
            line = squash(line)
            change = line.startswith(">>") or line.startswith("- ")
            line = line.lstrip(">- ").strip()
            label = cue.get("speaker") or None
            found = find_plain(Line(line), None, lambda _: "") if line else None
            if found and found.kind == WHO:
                label, line = found.label, found.rest
            if not line or line == last_line:          # rolling captions repeat the line before
                continue
            last_line = line
            if label is not None and (not turns or turns[-1]["label"] != label):
                turns.append({"label": label, "pieces": [], "gap": False})
            elif label is None and (not turns or change):
                turns.append({"label": NOBODY, "pieces": [], "gap": False})       # an unnamed change of speaker (">>")
            turns[-1]["pieces"].append((cue.get("t"), line))
    return turns


def sniff(raw: str, name: str = "") -> str:
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if ext in ("vtt", "srt", "json", "html", "htm"):
        return "html" if ext == "htm" else ext
    head = raw.lstrip("\ufeff \n\r\t")[:400]
    if head.startswith("WEBVTT"):
        return "vtt"
    if re.match(r"\d+\s*\n\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->", head):
        return "srt"
    if re.match(r"(?i)<!doctype html|<html", head) or "</p>" in raw[:20000].lower():
        return "html"
    if head[:1] in "[{":
        try:
            json.loads(raw)
            return "json"
        except ValueError:
            pass
    return "text"


def read_transcript(raw: str, fmt: str, own, layout: str = "plain") -> Reading:
    """Any transcript as turns. `own(label)` is the listed speaker a label means, or ""."""
    if fmt in ("vtt", "srt", "json"):
        return Reading("captions", cue_turns(json_cues(raw) if fmt == "json" else caption_cues(raw, fmt)))

    def opens(text: str) -> bool:
        if layout == "compilation":
            return bool(_Q.fullmatch(text) or stop_label(text, own, sure=True))
        found = LAYOUTS[layout](Line(stamped(text)[1] if layout == "plain" else text), None, own)
        return bool(found) and found.kind == WHO and found.label != NOBODY

    if fmt == "html" and re.search(r"<(?:!doctype|html|body|main|article|section|div|p|pre|br|span|li)\b", raw, re.I):
        page = _Page()
        page.feed(raw)
        page.close()
        for core in (True, False):                     # the page's main part, or all of it when nobody we know speaks there
            reading = collect(page.lines(core, opens, layout != "plain"), layout, own, page.title, page=True)
            if any(own(t["label"]) for t in reading.turns):
                break
        return reading
    return collect(wrapped(raw, opens, layout != "plain"), layout, own)


# ---------------------------------------------------------------- Hansard from Parliament's data service

HANSARD_DATA = "https://hansard-api.parliament.uk/debates/debate/{}.json"


def data_address(address: str) -> str:
    """Where Parliament's data service keeps the debate a Hansard page shows (both use the same id), or ""."""
    m = re.search(r"/debates/([0-9A-Za-z-]{8,40})(?:/|$)", urllib.parse.urlsplit(address).path)
    return HANSARD_DATA.format(m[1]) if m else ""


def read_hansard_data(raw: str, own, members: dict[str, str], address: str = "") -> Reading:
    """Turns from the data service, which gives a member's number with every contribution.

    `members` maps the number of each listed speaker to the name. Words are a listed speaker's only
    when the number says so and the printed name does not say otherwise. Paragraphs that are headings
    or set wholly in italics are the record's own words, whoever they stand under.
    """
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise NeedsTranscript("the answer is not JSON") from e
    if not isinstance(data, dict) or not isinstance(data.get("Items"), list):
        raise NeedsTranscript("the answer has no list of contributions")
    overview = data.get("Overview") if isinstance(data.get("Overview"), dict) else {}
    wanted, got = data_address(address).rsplit("/", 1)[-1].removesuffix(".json"), str(overview.get("ExtId") or "")
    if wanted and got and wanted.lower() != got.lower():
        raise NeedsTranscript("the answer is about another debate")

    def items(section: dict):
        yield from (i for i in section.get("Items") or [] if isinstance(i, dict))
        for child in section.get("ChildDebates") or []:
            if isinstance(child, dict):
                yield from items(child)

    turns: list[dict] = []
    printed_as: dict[str, str] = {}
    for item in items(data):
        page = _Page()
        page.feed(re.sub(r"(?:\r?\n[ \t]*){2,}", "<p>", str(item.get("Value") or "")))
        page.close()
        words = [line.text for line in page.lines(False, lambda _: False) if line.lead != line.text and not heading(line.text)]
        if not words:
            continue
        member = str(item["MemberId"]) if item.get("MemberId") else ""
        printed = without_brackets(re.sub(r"<[^>]*>", " ", str(item.get("AttributedTo") or "")))
        mine, named = members.get(member, ""), own(printed)
        if mine:                                       # "Mr Burnham" is the member too: the number decides, unless the name is another's
            surname = name_key(mine).split()[-1:]
            agrees = not printed or named == mine or name_key(printed).split()[-1:] == surname
            who = mine if agrees else None
        else:
            who = None if named or not (member or printed) else ""
        label = printed or printed_as.get(member) or (f"Member {member}" if member else NOBODY)
        if member:
            label = printed_as.setdefault(member, label)
        if turns and member and turns[-1]["member"] == member and turns[-1]["who"] == who:
            turns[-1]["pieces"] += [(None, w) for w in words]
        else:
            turns.append({"label": label, "pieces": [(None, w) for w in words], "gap": False, "who": who, "member": member, "why": "no member's number" if not member else "the number and the name do not agree"})
    return Reading("hansard", turns, dated=iso_date(overview.get("Date")), certain=True)


# ---------------------------------------------------------------- committee evidence through Parliament's Committees API

# Documented in https://committees-api.parliament.uk/swagger/v1/swagger.json: "Return a document for an Oral Evidence".
COMMITTEE_DATA = "https://committees-api.parliament.uk/api/OralEvidence/{}/Document/Html"


def evidence_address(address: str) -> str:
    """Where the Committees API keeps the transcript an oral evidence page shows (both use the same number), or ""."""
    m = re.match(r"/oralevidence/(\d{1,9})(?:/|$)", urllib.parse.urlsplit(address).path, re.I)
    return COMMITTEE_DATA.format(m[1]) if m else ""


def evidence_page(raw: str) -> str:
    """The transcript out of the API's answer, {"fileDataFormat": "Html", "data": "<the page in base64>", …}.

    An answer that only points to a file (`url`) is no transcript: that address is not followed.
    """
    try:
        answer = json.loads(raw)
    except ValueError as e:
        raise NeedsTranscript("the answer is not JSON") from e
    if not isinstance(answer, dict) or not isinstance(answer.get("data"), str) or not answer["data"].strip():
        raise NeedsTranscript("the answer holds no file")
    if answer.get("fileDataFormat") not in (None, "Html"):
        raise NeedsTranscript("the file in the answer is not a web page")
    try:
        body = base64.b64decode(answer["data"], validate=True)
    except (binascii.Error, ValueError) as e:
        raise NeedsTranscript("the file in the answer cannot be decoded") from e
    for mark, name in ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")):
        if body.startswith(mark):
            return body.decode(name, "replace")
    named = re.search(rb"charset=[\"']?([\w-]{3,20})", body[:4000], re.I)
    for name in ([named[1].decode("ascii")] if named else []) + ["utf-8", "cp1252"]:
        try:
            return body.decode(name)
        except (UnicodeDecodeError, LookupError):
            continue
    return body.decode("utf-8", "replace")


# ---------------------------------------------------------------- notes the transcriber put in

_ROUND_NOTE = re.compile(r"\((?:[A-ZÀ-Þ][^()]{0,160}[.!?…]|[^()]{0,40})\)")
_SQUARE_NOTE = re.compile(r"\[([^\[\]]*)\]")
_INSERTED = re.compile(r"\b(?:corrections?|corrected|transcri\w+|at this point|interpret\w*|translat\w*|spoke|speaks|speaking|official report|"
                       r"hon\.? members?|editor\w*|(?:audio|video|recording) \w+|in progress|gestur\w+|off[- ]camera)\b", re.I)


def _clarifies(note: str, before: str, after: str) -> bool:
    """Whether words in square brackets are a short clarification inside a sentence ("[the bill]"), which stays in the quotation."""
    if not 0 < len(note.split()) <= 4 or len(note) > 40 or _REACTION.search(note) or _INSERTED.search(note):
        return False
    if re.search(r"[;:,?!“”\"*]", note) or (note.endswith(".") and not re.fullmatch(r"(?:[A-Z]\.)+", note)):
        return False
    if re.fullmatch(r"\d{1,3}", note) and not re.search(r"\d\S*$", before):
        return False                                   # the number of a footnote, not a corrected figure ("15 [16] million")
    return bool(before and before[-1] not in ".?!…") or after[:1].islower()


def tidy(text: str) -> str:
    """What was said, without the notes put in afterwards: "[Laughter]", "(Applause.)", "[Harris; White House correction]"."""
    text = re.sub(r"Toggle showing location of Column\s+\w+|[\[(]\d{5,7}[\])]", " ", text)     # Hansard's column marks and question numbers
    text = _ROUND_NOTE.sub(lambda m: " " if m[0][-2] in ".!?…" or _REACTION.search(m[0]) or _INSERTED.search(m[0]) else m[0], text)
    text = _SQUARE_NOTE.sub(lambda m: m[0] if _clarifies(m[1].strip(), text[:m.start()].rstrip(), text[m.end():].lstrip()) else " ", text)
    text = re.sub(r"—\s*—", "—", squash(text))
    text = re.sub(r"([.?!])\s?—(?=\s|$)", r"\1", text)               # what is left of ".—[Interruption.]"
    text = re.sub(r"\s+([,.;:?!])(?=\s|$)", r"\1", text)
    return "" if _ACTION.fullmatch(text) or not re.search(r"\w", text) else text


# ---------------------------------------------------------------- the gate: is it certain who is speaking?

@dataclass
class Checked:
    """What the gate decided. `turns` may be used only when `refused` is empty."""
    turns: list[dict] = field(default_factory=list)      # "who" is a listed speaker, "" for anyone else, None for nobody we can name
    refused: str = ""
    counts: Counter = field(default_factory=Counter)     # turns with words in them, by label
    left_out: Counter = field(default_factory=Counter)   # a listed speaker's turns that were not used, by reason
    note: str = ""


SPOKEN_TO_THEM, LABEL_AGAIN, ASKS_LATER = "spoken to them, not by them", "followed by their own label again", "asking a question further on"
_OFFICES = ("prime minister", "vice president", "president")
_LEAD_IN = (r"(?:(?:and|but|so|now|well|yes|no|ok|okay|right|sorry|look|please|finally|again|hello|hi|welcome|with\s+respect|"
            r"good\s+(?:morning|afternoon|evening)|thank\s+you(?:\s+(?:very|so)\s+much)?|thanks(?:\s+very\s+much)?),?\s+)*")
_SPOKEN_TO = {
    "president": re.compile(r"\b(?:mr|mister|madame?)\.?\s+president\b", re.I),
    "vice president": re.compile(r"\b(?:mr|mister|madame?)\.?\s+vice\s+president\b", re.I),
    # "Prime Minister, …", "Thank you, Prime Minister." But not "as Prime Minister, I …" or "Prime Minister Example"
    "prime minister": re.compile(rf"(?:(?:^|[.?!…—:“\"]\s*)(?i:{_LEAD_IN})|,\s+|\b(?i:thank\s+you|thanks)\s+)Prime\s+Minister\s*(?:[,.?!—;:]|$)"),
}
# In the Chamber members speak of the Prime Minister to the Speaker: "Will the Prime Minister …?"
_SPOKEN_OF = re.compile(r"(?:^|[.?!…—,;]\s*|\b(?:and|but|so|or|when|why|how|what|if)\s+)(?:does|did|will|would|can|could|is|has|should|may|might)\s+"
                        r"(?:my\s+(?:right\s+)?hon\.\s+friend,?\s+)?the\s+prime\s+minister\b(?!\s+of\b)"
                        r"|\b(?:thank|ask|urge|invite|congratulate|remind)\s+the\s+prime\s+minister\b(?!\s+of\b)", re.I)
_CALLS_ON = re.compile(r"\b(?:go ahead|questions?|follow-?up|who are you with|where are you from|your name|anybody|anyone|somebody|who else|what else|next|yes, (?:sir|ma[’']am))\b", re.I)


def offices_of(speaker: str, labels: dict[str, str]) -> set[str]:
    """The offices by which the entry's labels name a speaker: {"prime minister"} for "The Prime Minister"."""
    named = {re.sub(r"^the\s+", "", _plain(k)) for k, v in labels.items() if v == speaker}
    return {o for o in _OFFICES if o in named} | ({"prime minister"} if "pm" in named else set())


def speaks_to(text: str, speaker: str, offices: set[str], chamber: bool = False) -> bool:
    """Whether words said to be a speaker's are addressed to that speaker: almost certainly a question that lost its label."""
    if any(_SPOKEN_TO[o].search(text) for o in offices or _OFFICES):
        return True
    if chamber and "prime minister" in (offices or _OFFICES) and _SPOKEN_OF.search(text):
        return True
    first, surname = re.escape(speaker.split()[0]), re.escape(speaker.split()[-1])
    return bool(re.search(rf"(?:^|[.?!…—,“\"]\s*|\b(?:thank you|thanks)\s+)(?:(?:mr|mrs|ms|miss|dr|sir|dame|madame?|president|vice president|prime minister|secretary|senator|"
                          rf"governor)\.?\s+(?:{first}\s+)?{surname}|(?:sir|dame)\s+{first})\s*(?:[,?!]|\.(?:\s|$))", text, re.I))


def asks(paragraph: str) -> bool:
    """Whether a paragraph closes with a question, and not with a call for the next one ("Go ahead. What is your question?")."""
    before, mark, after = paragraph.rpartition("?")
    return bool(mark) and len(after.split()) <= 5 and len(before.split()) >= 6 and not _CALLS_ON.search(paragraph)


_Q_INSIDE = re.compile(r"(?<![\w&'’./-])(?<!John )(?<!Jane )[Qq](?![\w&'’])(?![\s–-]*(?:and|&|['’]?n['’]?)[\s–-]*A\b)|\bQ\s?\d{1,4}[.:]?\s+(?:[A-ZÀ-Þ][\w.'’-]*\s+){0,6}[A-ZÀ-Þ][\w.'’-]*\s*:")
_SEATED = re.compile(r"\b[A-ZÀ-Þ][\w'’-]+(?:\s[A-ZÀ-Þ][\w'’-]+)+\s\([A-ZÀ-Þ][^()]{2,60}\)\s\([A-Z][\w/ -]{1,20}\)")       # Name (Place) (Party)
_NAMED_INSIDE = re.compile(r"(?:^|[.?!…—”\"’)\]]\s+)(?P<label>[A-ZÀ-Þ][\w.'’-]*(?:\s+(?:(?:of|the|for|and|de|van|von)\s+)*[A-ZÀ-Þ][\w.'’-]*){1,6}|[A-Z]{3,})\s*(?:\([^()]*\)\s*)?:\s")


def label_inside(text: str, layout: str, known: set[str]) -> str:
    """Whether a paragraph holds a label in the middle, as when two people's words have run together.

    "sure" for a question marker or a label this transcript uses, "maybe" for what only looks like one, else "".
    """
    if _Q_INSIDE.search(text) or _SEATED.search(text):
        return "sure"
    names = "|".join(sorted((re.escape(k).replace(r"\ ", r"\s+") for k in known if len(k) > 1), key=len, reverse=True))
    if layout == "compilation":                        # "Ms. Liasson." can also be the end of an ordinary sentence
        return "maybe" if names and re.search(rf"(?:^|[.?!…—”\"\]]\s*)(?:{names})\.\s+(?=[“\"(\[—]?[A-Z0-9])", text) else ""
    if names and re.search(rf"(?<![\w'’-])(?:{names})\s*(?:\([^()]*\)\s*)?:(?!//)", text):
        return "sure"
    if names and re.search(rf"(?:^|[.?!…—”\"’)\]]\s+)(?:{names})\s*[;–—]?\s+(?=[“\"]?[A-ZÀ-Þ])", text):
        return "maybe"                                 # "Invented Member  Thank you": the colon is missing
    return "maybe" if any(label_of(m["label"]) not in (None, NOTE) for m in _NAMED_INSIDE.finditer(text)) else ""


def check_turns(reading: Reading, speakers: list[str], labels: dict[str, str] | None = None, sole_speaker: bool = False) -> Checked:
    """THE GATE. Decide who said each turn, and refuse the whole transcript if that is in doubt.

    A transcript passes only if
      * each listed speaker's label and at least one questioner's were found, with MIN_TURNS turns of each;
      * no turn of a listed speaker contains another speaker's label or a question marker, save for one
        in RUN_TOGETHER_ONE_IN: nothing is taken from such a turn, so that leaving it out is as safe as
        refusing the hundred and more clearly labelled turns around it;
      * at most one turn in UNPLACED_ONE_IN has nobody we can name.
    A listed speaker's turn is left out, and counted, when it seems to have swallowed a question that lost its label:
      * it speaks to that very speaker ("Mr. President, …", "Thank you, Prime Minister.");
      * the same label comes again straight after it, so that somebody must have spoken in between;
      * its last paragraph, just before somebody else speaks, puts a question, or any paragraph after
        the first asks "you" one.
    The first two show that a label was lost. More than one in DROPPED_ONE_IN of those, and the labels of
    this transcript cannot be trusted at all. The third is only a precaution: politicians ask questions
    too, and in the first eight sessions read live it fired 13 times while the second never did.
    Of a listed speaker's closing turn, when nobody speaks after it, only the first paragraph is used.

    `sole_speaker` is for a real speech: one listed person and no other label or question marker anywhere.
    """
    labels = labels or {}
    turns: list[dict] = []
    for t in reading.turns:
        pieces = [(at, w) for at, w in ((at, tidy(p)) for at, p in t["pieces"]) if w]
        who = t["who"] if "who" in t else None if t["label"] == NOBODY else resolve(t["label"], speakers, labels)
        turns.append({"label": t["label"].strip(" .:") or NOBODY, "who": who, "pieces": pieces, "gap": t["gap"], "why": t.get("why", "")})
    if sole_speaker:
        return _check_speech(reading, turns, speakers, labels)

    # "Johnson:" is nobody we can name when the transcript also has a "Diana Johnson:"
    others = {name_key(t["label"]).split()[-1] for t in turns if t["who"] == "" and name_key(t["label"])}
    for t in turns:
        if t["who"] and len(_plain(t["label"]).split()) == 1 and name_key(t["label"]) in others and not any(_plain(k) == _plain(t["label"]) for k in labels):
            t["who"], t["why"] = None, "a surname two people share"

    out = Checked(turns)
    said = [t for t in turns if t["pieces"]]
    out.counts = Counter(t["label"] for t in said if t["who"] is not None)
    for s in speakers:
        if not any(t["who"] == s for t in said):
            out.refused = f"no turn by {s} was found (if the transcript uses another label, add it to the entry's `labels`)"
            return out
    asking = {t["label"] for t in said if t["who"] == "" and (_ASKING.fullmatch(t["label"]) or any("?" in w for _, w in t["pieces"]))}
    if not asking:
        out.refused = "no questioner's label was found"
        return out

    # two people's words run together
    known = {t["label"] for t in said if t["who"] is not None and (t["who"] or out.counts[t["label"]] > 1 or " " in t["label"]) and not _ASKING.fullmatch(t["label"])}
    for t in said:
        found = {label_inside(w, reading.layout, known) for _, w in t["pieces"]}
        if t["who"] and "sure" in found:
            t["run_together"] = True
        elif found != {""} and t["who"] is not None:
            t["unsure"] = True                         # not somebody's words for certain, nor a question to quote as context
            if t["who"]:
                t["who"], t["why"] = None, "a name in the middle"

    placed = [i for i, t in enumerate(said) if t["who"] is not None]
    span = said[placed[0]:placed[-1] + 1] if placed else []            # what stands above the first speaker or below the last is the page's own text
    mixed = [t for t in span if "run_together" in t]
    if len(mixed) * RUN_TOGETHER_ONE_IN > len(span):
        out.refused = (f"{len(mixed)} of {len(span)} turns, under the label of {mixed[0]['who']}, contain another speaker's label or a question marker "
                       f"(at most 1 in {RUN_TOGETHER_ONE_IN} may)")
        return out
    for t in mixed:
        t["who"] = None
        out.left_out["holding another speaker's label or a question marker"] += 1
    unclear = Counter(t["why"] or "no label" for t in span if t["who"] is None and "run_together" not in t)
    if unclear.total() * UNPLACED_ONE_IN > len(span):
        out.refused = (f"for {unclear.total()} of {len(span)} turns it is not clear who is speaking (at most 1 in {UNPLACED_ONE_IN} may be unclear): "
                       + ", ".join(f"{why} {n}" for why, n in unclear.most_common()))
        return out

    # The last word. No label follows that could give away a lost one, nor show where the page's own small print
    # begins, so when a listed speaker has it, only the paragraph under the label is sure to be theirs.
    last = max((i for i, t in enumerate(turns) if t["who"] and t["pieces"]), default=None)
    if last is not None and not (reading.certain or reading.layout == "captions"
                                 or {t["label"] for t in turns[:last]} & {t["label"] for t in turns[last + 1:] if t["pieces"]}):
        turns[last]["pieces"] = [x for x in turns[last]["pieces"][:1] if _CLOSED.search(x[1])]
        said = [t for t in turns if t["pieces"]]

    # turns that seem to have swallowed a question
    real = {t["label"] for t in said}
    for i, t in enumerate(turns):
        if not t["who"] or not t["pieces"]:
            continue
        after = next((n for n in turns[i + 1:] if n["pieces"] or n["label"] in real or _ASKING.fullmatch(n["label"])), None)
        if any(speaks_to(w, t["who"], offices_of(t["who"], labels), reading.layout == "hansard") for _, w in t["pieces"]):
            t["drop"] = SPOKEN_TO_THEM
        elif reading.certain:
            continue
        elif after and after["who"] == t["who"] and not after["gap"]:
            if len(t["pieces"]) > 1 or reading.layout not in ("plain", "captions"):         # some transcripts label every paragraph
                t["drop"] = LABEL_AGAIN
        elif len(t["pieces"]) > 1 and (asks(t["pieces"][-1][1]) or any(asks(w) and re.search(r"\byou(?:r|rs)?\b", w, re.I) for _, w in t["pieces"][1:])):
            t["drop"] = ASKS_LATER
    for s in speakers:
        mine = [t for t in said if t["who"] == s]
        why = Counter(t["drop"] for t in mine if "drop" in t)
        reasons = ", ".join(f"{reason} {n}" for reason, n in why.most_common())
        if len(mine) - why.total() < MIN_TURNS:
            out.refused = f"only {len(mine) - why.total()} usable turns by {s} (at least {MIN_TURNS} are needed)" + (f"; left out: {reasons}" if why else "")
        elif why[SPOKEN_TO_THEM] + why[LABEL_AGAIN] > max(1, len(mine) // DROPPED_ONE_IN) or why.total() > max(1, len(mine) // LEFT_OUT_ONE_IN):
            out.refused = f"{why.total()} of {len(mine)} turns under the label of {s} look as if they hold somebody else's question: {reasons}"
    asked = sum(t["label"] in asking for t in said)
    if not out.refused and asked < MIN_TURNS:
        out.refused = f"only {asked} turns by the people asking (at least {MIN_TURNS} are needed)"
    for t in turns:
        if "drop" in t:
            out.left_out[t.pop("drop")] += 1
            t["who"] = None
    return out


def _check_speech(reading: Reading, turns: list[dict], speakers: list[str], labels: dict[str, str]) -> Checked:
    """The gate for `sole_speaker: true`: one person speaking from beginning to end."""
    out = Checked()
    said = [t for t in turns if t["pieces"]]
    out.counts = Counter(t["label"] for t in said)
    if len(speakers) != 1:
        out.refused = "`sole_speaker` needs exactly one name under `speakers`"
        return out
    if reading.layout == "captions" and len(turns) == 1 and turns[0]["who"] is None:
        turns[0]["who"] = speakers[0]                  # captions with no names and no sign of a second voice
    elif not said:
        pieces = [(at, w) for at, w in ((at, tidy(p)) for at, p in reading.loose) if w]
        turns = [{"label": speakers[0], "who": speakers[0], "pieces": pieces, "gap": False}]
    if any(t["who"] != speakers[0] for t in turns if t["pieces"] or _ASKING.fullmatch(t["label"])):
        out.refused = "`sole_speaker` is set, but the transcript has question markers or names other speakers"
        return out
    words = [w for t in turns for _, w in t["pieces"]]
    if not words:
        out.refused = "no words were found"
    elif any(label_inside(w, reading.layout, set()) for w in words) or any(speaks_to(w, speakers[0], offices_of(speakers[0], labels)) for w in words):
        out.refused = "`sole_speaker` is set, but part of the transcript is spoken to the speaker, or holds a label"
    out.turns = turns
    return out


def tally(counts: Counter) -> str:
    """"The Prime Minister 45, Chair 12 and 14 other labels (31)": labels and numbers only, never what was said."""
    often = [(k, n) for k, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:6] if n > 1]
    rest = [n for k, n in counts.items() if k not in dict(often)]
    parts = ", ".join(f"{clean(k, 60)} {n}" for k, n in often)
    more = f"{len(rest)} other label{'s' if len(rest) != 1 else ''} ({sum(rest)})" if rest else ""
    return " and ".join(x for x in (parts, more) if x) or "none"


# ---------------------------------------------------------------- turns -> statements

_ABBR = {"mr", "mrs", "ms", "dr", "prof", "sen", "rep", "gov", "hon", "rt", "st", "vs", "jr", "sr", "gen", "col", "lt", "sgt", "rev",
         "u.s", "u.k", "e.g", "i.e", "a.m", "p.m", "inc", "ltd", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept",
         "oct", "nov", "dec"}
_BREAK = re.compile(r"[.!?]+[\"”’')\]]*\s+")
_LEANS = re.compile(r"^(?:that|this|it|they|those|these|and|but|so|which|because)\b", re.I)


def sentences(text: str) -> list[tuple[int, int]]:
    """(start, end) of each sentence. Titles, initials and decimals do not end one; no sentence is over the limit."""
    spans, start = [], 0
    for m in _BREAK.finditer(text):
        before = text[start:m.start()].split()
        word = before[-1].lower().lstrip("(\"“'") if before else ""
        nxt = text[m.end():m.end() + 1]
        if text[m.start()] == "." and (word in _ABBR or re.fullmatch(r"[a-z]", word) or (word == "no" and nxt.isdigit())):
            continue                                   # "Mr. Smith", "J. Smith", "No. 10"
        if nxt and nxt.islower():
            continue                                   # a new sentence starts with a capital, a figure or a quotation mark
        end = m.start() + len(m.group(0).rstrip())
        spans.append((start, end))
        start = m.end()
    if text[start:].strip():
        spans.append((start, len(text.rstrip())))
    out = []
    for a, b in spans:                                 # a run-on with no full stop is cut at a comma, else at a space
        while b - a > STATEMENT_LIMIT:
            window = text[a:a + STATEMENT_LIMIT]
            cut = max(window.rfind(", "), window.rfind("; "), window.rfind(" – "), window.rfind(" - "))
            cut = cut + 1 if cut > STATEMENT_LIMIT // 3 else window.rfind(" ")
            cut = cut if cut > 0 else STATEMENT_LIMIT
            out.append((a, a + cut))
            a += cut
            while a < b and text[a] == " ":
                a += 1
        if b > a:
            out.append((a, b))
    return out


def group(text: str) -> list[tuple[int, int]]:
    """Sentences gathered into statements: up to three, up to 400 characters.

    A sentence stays with the one before when it leans on it ("That is the lowest since 2008") or is
    only a few words. Two sentences that each carry a figure are kept apart, because each is a
    separate thing to check and a statement gets a single finding.
    """
    out: list[list[int]] = []
    count = 0
    for a, b in sentences(text):
        if out:
            s = out[-1][0]
            leans = bool(_LEANS.match(text[a:b])) or b - a < 40
            both_figures = figures.has_figure(text[a:b]) and figures.has_figure(text[s:out[-1][1]])
            if count < 3 and b - s <= STATEMENT_LIMIT and (leans or (out[-1][1] - s < SOFT_LENGTH and not both_figures)):
                out[-1][1], count = b, count + 1
                continue
        out.append([a, b])
        count = 1
    return [(a, b) for a, b in out]


def statements_from(turns: list[dict]) -> list[dict]:
    """Numbered statements by the listed speakers, from turns the gate has passed.

    Whatever anybody else said is only ever `context`: {"label", "text"} on the first statement of the
    answer that follows, under the label of whoever said it.
    """
    out: list[dict] = []
    asked = None
    for turn in turns:
        text, marks = "", []
        for t, piece in turn["pieces"]:
            text += " " if text else ""
            marks.append((len(text), t))
            text += piece
        if not turn["who"]:
            asked = None
            if text and turn["who"] == "" and not turn.get("unsure"):
                asked = {"label": clean(turn["label"], 80), "text": text if len(text) <= CONTEXT_LIMIT else "…" + text[-(CONTEXT_LIMIT - 1):].split(" ", 1)[-1]}
            continue
        for a, b in group(text):
            st = {"i": len(out)}
            t = next((tm for off, tm in reversed(marks) if off <= a and tm is not None), None)
            if t is not None:
                st["t"] = t
            st.update({"speaker": turn["who"], "text": text[a:b].strip()})
            if asked:
                st["context"], asked = asked, None
            out.append(st)
    return out


# ---------------------------------------------------------------- one entry

ENTRY_FIELDS = ("title", "date", "outlet", "url", "speakers", "licence", "transcript", "format", "country", "labels", "sole_speaker")


def interview_id(url: str) -> str:
    return "iv_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def check_entry(e) -> str:
    if not isinstance(e, dict):
        return "the entry is not a mapping"
    if not http_url(e.get("url")):
        return "`url` is missing or not an http(s) address"
    for k in ("title", "outlet"):
        if not clean(e.get(k)):
            return f"`{k}` is missing"
    if not iso_date(e.get("date")):
        return "`date` is missing or not YYYY-MM-DD"
    sp = e.get("speakers")
    if not isinstance(sp, list) or not sp or not all(isinstance(s, str) and s.strip() for s in sp):
        return "`speakers` must be a list of names"
    if e.get("licence") not in ("open", "excerpts"):
        return "`licence` must be open or excerpts"
    if e.get("country") not in (None, "", "US", "UK"):
        return "`country` must be US or UK"
    labels = e.get("labels")
    if labels and (not isinstance(labels, dict) or not all(clean(v) in [clean(s) for s in sp] for v in labels.values())):
        return "`labels` must map each label to one of the names under `speakers`"
    return ""


def is_address(src: str) -> bool:
    return bool(re.match(r"^[a-z][a-z0-9+.-]*://", src, re.I))


def load_transcript(e: dict, http=None) -> tuple[str, str]:
    """(raw text, format) for an entry, or NeedsTranscript."""
    src = e.get("transcript")
    if isinstance(src, str) and src.strip():
        src = src.strip()
        if is_address(src):
            raw = fetch_https(src, http)               # refuses anything but https
            return raw, e.get("format") or sniff(raw, urllib.parse.urlsplit(src).path)
        raw = read_repo_file(src)
        return raw, e.get("format") or sniff(raw, src)
    if e.get("audio"):
        return transcribe_audio(e), "text"
    raise NeedsTranscript("no transcript given")


def _sha(obj) -> str:
    return hashlib.sha1(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


class People:
    """The roster, read only if an interview needs preparing: who the speakers are, which country, what they held and when."""

    def __init__(self, ledger: Path):
        from link import Linker
        people = [p for f in sorted((ledger / "people").glob("*.jsonl")) for p in read_jsonl(f)]
        self.by_id = {p["id"]: p for p in people}
        self.linker = Linker(people)

    def country(self, pid: str) -> str:
        return self.by_id.get(pid, {}).get("country", "")

    def find(self, name: str, country: str, date: str) -> str | None:
        if country:
            return self.linker.match(name, country, "", date)
        found = {self.linker.match(name, c, "", date) for c in ("US", "UK")} - {None}
        return found.pop() if len(found) == 1 else None      # two different people, one in each country: do not guess

    def held(self, pid: str | None, office: str, date: str) -> bool:
        """Whether the roster gives somebody this office ("prime minister") on this day."""
        return any(office in ((r.get("body") or "").lower(), (r.get("title") or "").lower())
                   and (r.get("start") or "9999") <= date <= (r.get("end") or "9999") for r in self.by_id.get(pid, {}).get("roles") or [])

    def member(self, pid: str | None) -> str:
        """The number Parliament gives a member, which its data service prints with every contribution."""
        return str((self.by_id.get(pid, {}).get("ids") or {}).get("parliament") or "")


def date_problem(reading: Reading, date: str) -> str:
    """Why the page's date rules the transcript out, or ""."""
    found = [reading.dated] if reading.dated else page_dates(reading)
    if not found or date in found:
        return ""
    return f"the page gives {' and '.join(in_words(d) for d in found[:3])}, but the entry says {in_words(date)}"


def read_session(e: dict, speakers: list[str], labels: dict[str, str], members: dict[str, str], http=None) -> tuple[str, Reading, Checked]:
    """(raw text, the reading, the gate's decision) for one entry. NeedsTranscript when there is nothing to read.

    A Hansard debate is read from Parliament's data service first. If that cannot be used, or leaves
    the gate in doubt, the page is read instead, and has to pass the same gate. Committee evidence is
    read through the Committees API or not at all: robots.txt keeps programs off its pages.
    """
    src = str(e.get("transcript") or "").strip()
    address = src if is_address(src) else str(e["url"])
    layout, sole, date = layout_for(address), bool(e.get("sole_speaker")), iso_date(e["date"])

    def own(label: str) -> str:
        return resolve(label, speakers, labels)

    def decide(reading: Reading) -> Checked:
        why = date_problem(reading, date)
        return Checked(refused=why) if why else check_turns(reading, speakers, labels, sole)

    if layout == "committee" and is_address(src):
        try:
            if not evidence_address(src):
                raise NeedsTranscript("the address holds no transcript's number")
            page = evidence_page(fetch_https(evidence_address(src), http, api=True))
        except NeedsTranscript as err:
            raise NeedsTranscript(f"Parliament's Committees API: {err}") from err
        reading = read_transcript(page, "html", own, layout)
        checked = decide(reading)
        checked.note = "read through Parliament's Committees API"
        return page, reading, checked

    instead = ""
    if layout == "hansard" and is_address(src) and data_address(src):
        try:
            if len(members) < len(speakers):
                raise NeedsTranscript("the roster has no member number for a listed speaker")
            raw = fetch_https(data_address(src), http, api=True)
            reading = read_hansard_data(raw, own, members, src)
            checked = decide(reading)
            if not checked.refused or date_problem(reading, date):
                return raw, reading, checked
            instead = checked.refused
        except NeedsTranscript as err:
            instead = str(err)
    try:
        raw, fmt = load_transcript(e, http)
        reading = read_transcript(raw, fmt, own, layout)
    except NeedsTranscript as err:
        raise NeedsTranscript(f"{err}; Parliament's data service: {instead}" if instead else str(err)) from err
    checked = decide(reading)
    if instead:
        checked.note = f"read from the page, because Parliament's data service did not do: {instead}"
    return raw, reading, checked


def forget(ledger: Path, iid: str) -> str:
    """Take away what an earlier run prepared for a session the gate now refuses, so that it cannot be checked or published."""
    if (ledger / "interviews" / f"{iid}.json").exists():
        return " A checked version made earlier is on the site: it needs to be looked at by hand."
    old = [f for f in (ledger / "ai" / "work" / "interviews" / f"{iid}.json", ledger / "transcripts" / f"{iid}.json") if f.exists()]
    for f in old:
        f.unlink()
    return " What an earlier run had prepared was removed." if old else ""


NO_INDEX = "no search index yet: statements were prepared without candidate fact-checks"


def fact_checks_held(ledger: Path) -> int:
    """How many fact-checks the search index holds: what candidates are looked up among. 0 when there is no index yet."""
    years = (read_json(Path(ledger) / "search" / "index.json") or {}).get("years")
    return sum(y["n"] for y in years or [] if isinstance(y, dict) and isinstance(y.get("n"), int))


def look_up(ledger: Path, texts: list[str], k: int, floor: float, info: dict) -> list[list[dict]]:
    """The stored fact-checks closest in wording to each text, or none at all while there is no search index."""
    if not (ledger / "search" / "index.json").exists():
        if NO_INDEX not in info["problems"]:
            info["problems"].append(NO_INDEX)
        return [[] for _ in texts]
    import match                                       # numpy and the model are only needed from here on
    return match.candidates(texts, k=k, floor=floor, ledger=ledger)


def look_again(ledger: Path, work_path: Path, k: int, floor: float, info: dict) -> None:
    """Fact-checks are often published days after an interview: until it has been checked, its candidates are looked up again whenever more are held."""
    work = read_json(work_path) or {}
    held = fact_checks_held(ledger)
    if not work.get("statements") or not held or held == (work.get("source") or {}).get("fact_checks") or (ledger / "interviews" / work_path.name).exists():
        return
    try:
        found = look_up(ledger, [s["text"] for s in work["statements"]], k, floor, info)
    except Exception as err:  # noqa: BLE001 - the candidates it has still stand; try again next run
        info["problems"].append(f"{work.get('title', '')} ({work_path.stem}): similar fact-checks could not be looked up again ({type(err).__name__}: {str(err)[:120]})")
        return
    for st, cands in zip(work["statements"], found):
        st["candidates"] = cands
    work["source"]["fact_checks"] = held
    write_json(work_path, work)
    info["looked_again"] = info.get("looked_again", 0) + 1


def found_sessions(ledger: Path) -> list[dict]:
    """The sessions discover.py found: entries of the same shape as those in the hand-kept queue."""
    data = read_json(Path(ledger) / "ai" / "sessions.json")
    return [e for e in data.get("sessions") or [] if isinstance(e, dict)] if isinstance(data, dict) else []


def passed_over(ledger: Path) -> list[str]:
    """The addresses of sessions that are to stay off the site: refused when they were found, or put there by hand."""
    data = read_json(Path(ledger) / "ai" / "sessions.json")
    return [str(a) for a in data.get("passed_over") or {}] if isinstance(data, dict) else []


def prepare(ledger: Path = common.LEDGER, queue: Path | None = None, config: Path = common.CONFIG, http=None) -> dict:
    ledger = Path(ledger)
    queue = Path(queue) if queue else common.CONFIG / "interviews.yml"
    entries = (yaml.safe_load(queue.read_text(encoding="utf-8")) if queue.exists() else None) or []
    if not isinstance(entries, list):
        raise ValueError(f"{queue} must be a list of interviews")
    by_hand = {interview_id(str(e.get("url"))) for e in entries if isinstance(e, dict)}
    entries = entries + [e for e in found_sessions(ledger) if interview_id(str(e.get("url"))) not in by_hand]
    ai = (yaml.safe_load((Path(config) / "ai.yml").read_text(encoding="utf-8")) if (Path(config) / "ai.yml").exists() else None) or {}
    floor, k = float(ai.get("similarity_floor", 0.72)), int(ai.get("candidates_per_statement", 5))
    # `sessions` and `refused` say in one line each what was made of a transcript: labels and counts, never its text
    info = {"queued": len(entries), "prepared": 0, "unchanged": 0, "sessions": [], "refused": [], "waiting": [], "needs_transcript": [], "problems": []}
    for address in passed_over(ledger):
        if (ledger / "ai" / "work" / "interviews" / f"{interview_id(address)}.json").exists() and interview_id(address) not in by_hand:
            info["refused"].append(f"{address}: passed over in ledger/ai/sessions.json." + forget(ledger, interview_id(address)))
    people = series = None
    for place, e in enumerate(entries, 1):
        why = check_entry(e)
        name = clean(e.get("title"), 80) if isinstance(e, dict) else "?"
        if why:
            info["problems"].append(f"{name or '?'}: {why}")
            continue
        iid = interview_id(e["url"])
        if e["licence"] != "open":
            # Not read, not fetched, not stored: the repository is public and a transcript kept here is published.
            info["waiting"].append(f"{name} ({iid}): needs a transcript under an open licence")
            continue
        work_path = ledger / "ai" / "work" / "interviews" / f"{iid}.json"
        old = (read_json(work_path) or {}).get("source") or {}
        entry_sha = _sha({**{key: e.get(key) for key in ENTRY_FIELDS}, "reader": READER_VERSION})
        # A page already fetched is not fetched again every day; a file in the repository is cheap to re-read.
        if old.get("entry") == entry_sha and is_address(str(e.get("transcript") or "")):
            info["unchanged"] += 1
            look_again(ledger, work_path, k, floor, info)
            continue

        people = people or People(ledger)
        http = http or common.Http()                   # one client for all of them, so that it waits between two pages of one site
        date, country = iso_date(e["date"]), e.get("country") or ""
        speakers = [clean(s) for s in e["speakers"]]
        labels = {str(label): clean(who) for label, who in (e.get("labels") or {}).items()}
        ids = {s: people.find(s, country, date) for s in speakers}
        wrong = next(((s, o) for s in speakers for o in sorted(offices_of(s, labels)) if not people.held(ids[s], o, date)), None)
        if wrong:
            info["refused"].append(f"{name} ({iid}): not prepared: the roster does not give {wrong[0]} as {wrong[1]} on {in_words(date)}." + forget(ledger, iid))
            continue
        try:
            raw, reading, checked = read_session(e, speakers, labels, {people.member(ids[s]): s for s in speakers if people.member(ids[s])}, http)
        except NeedsTranscript as err:
            info["needs_transcript"].append(f"{name} ({iid}): needs a transcript: {err}")
            continue
        except Exception as err:  # noqa: BLE001 - one unreadable transcript must not stop the others
            info["problems"].append(f"{name} ({iid}): the transcript could not be read ({type(err).__name__})")
            continue
        if checked.refused:
            info["refused"].append(f"{name} ({iid}): not prepared: {checked.refused}. Turns per label: {tally(checked.counts)}."
                                   + (f" Note: {checked.note}." if checked.note else "") + forget(ledger, iid))
            continue
        raw_sha = hashlib.sha1(raw.encode("utf-8")).hexdigest()
        if (old.get("entry"), old.get("transcript")) == (entry_sha, raw_sha):
            info["unchanged"] += 1
            look_again(ledger, work_path, k, floor, info)
            continue
        statements = statements_from(checked.turns)

        if not country:
            found = {people.country(pid) for pid in ids.values() if pid}
            country = found.pop() if len(found) == 1 else ""
        series = figures.load_series(ledger) if series is None else series
        try:
            cands = look_up(ledger, [s["text"] for s in statements], k, floor, info)
        except Exception as err:  # noqa: BLE001 - try again next run rather than queue an interview with no candidates
            info["problems"].append(f"{name} ({iid}): similar fact-checks could not be looked up ({type(err).__name__}: {str(err)[:120]})")
            continue
        for st, found in zip(statements, cands):
            st["has_figure"] = figures.has_figure(st["text"])
            st["candidates"] = found
            # official series are only offered where there is a figure to set against them
            st["series"] = figures.find_series(st["text"], series, country, date) if st["has_figure"] else []
        bare = [{key: s[key] for key in ("i", "t", "speaker", "text") if key in s} for s in statements]
        digest = _sha([[s["i"], s["speaker"], s["text"]] for s in statements])
        work = {"id": iid, "title": clean(e["title"], 220), "date": date, "outlet": clean(e["outlet"], 120), "source_url": e["url"],
                "licence": e["licence"], "country": country, "digest": digest, "order": place,
                "source": {"entry": entry_sha, "transcript": raw_sha, "fact_checks": fact_checks_held(ledger)},
                "speakers": [{"name": s, "person_id": ids[s]} for s in speakers], "statements": statements}
        write_json(ledger / "transcripts" / f"{iid}.json", {"id": iid, "digest": digest, "source_url": e["url"],
                                                              "licence": e["licence"], "statements": bare})
        write_json(work_path, work)
        info["prepared"] += 1
        notes = [f"{n} turn{'s' if n > 1 else ''} left out ({reason})" for reason, n in checked.left_out.items()]
        notes += ["read from Parliament's data service"] if reading.certain else [checked.note] if checked.note else []
        notes += [] if reading.dated or page_dates(reading) else ["no date was found on the page to compare with the entry's"]
        info["sessions"].append(f"{name} ({iid}): prepared, {len(statements)} statements. Turns per label: {tally(checked.counts)}." + (f" Note: {'; '.join(notes)}." if notes else ""))
    ai_queue.refresh_index(ledger, config)
    return info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ledger", default=str(common.LEDGER))
    ap.add_argument("--queue", default=str(common.CONFIG / "interviews.yml"))
    ap.add_argument("--config", default=str(common.CONFIG))
    ap.add_argument("--status", default="", help="run report to write to (default docs/data/status.json)")
    args = ap.parse_args(argv)
    report = common.Report(Path(args.status) if args.status else None)
    entry = report.run("Interview transcripts", prepare, Path(args.ledger), Path(args.queue), Path(args.config))
    return 0 if entry.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

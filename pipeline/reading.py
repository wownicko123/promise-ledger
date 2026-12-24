"""Read an official document or a cited page, and turn HTML or PDF into clean text.

One reader for three jobs, so that all three see the same words:

  * documents.py looks for commitments in what this returns;
  * ai_apply.py checks that a proposed promise's quote is in its document, word for word (quote_problem);
  * evidence.py reads the pages a finding cites.

"Clean" means the document's own words, in order, as whole paragraphs. Taken out: menus, page headers and
footers, page numbers, footnotes and their marks, bullet signs, "[Applause]". Put back together: lines broken
by a PDF or by fixed-width text, and words hyphenated at the end of a line. Nothing is added or reworded.

Where the end of a line leaves a real doubt (was it "long-term" or "longterm"? did the sentence go on?) the
place is marked with DOUBT, an invisible character that every comparison in the pipeline ignores. documents.py
offers no sentence that holds one, so a guess of this code can never become a published quotation.

The document itself is kept only under pipeline/cache/, which git ignores.
"""
from __future__ import annotations

import datetime as dt
import functools
import hashlib
import io
import json
import re
import time
import unicodedata
import urllib.parse
from collections import Counter
from pathlib import Path
from typing import NamedTuple

import common
from common import http_url

DOUBT = "\u2061"             # category Cf: dropped by quote_norm(), by Apply's word screen and by every other comparison
FRESH_DAYS = 7               # a cached document older than this is fetched again: a quote is checked against the document as now
MIN_WORDS = 50               # fewer words than this is an error page or a scan, not a document
MAX_BYTES = 80_000_000
PDF_TEXT = 2                 # goes up when pdf_pages() changes what it gives, so that a PDF's stored text from before is not used
FRAGMENT_WORDS, QUOTE_SPAN = 5, 1500       # a quote with an ellipsis: words per fragment, and how far apart its ends may be


class Unreadable(Exception):
    """The document could not be read. The reason is said in the run report or the refusal; nothing is guessed."""

    def __init__(self, why: str, status: int = 0):
        super().__init__(why)
        self.why, self.status = why, status


class Block(NamedTuple):
    """One paragraph, heading or list item, in the document's order."""
    kind: str                 # "h" heading, "p" paragraph, "li" list item
    text: str
    where: str = ""           # on a web page: the heading it stands under
    pages: tuple = ()         # in a PDF: ((offset in the text, page number), ...), the first at offset 0


class Normed(str):
    """Text already through quote_norm(), so a long document is not normalised again for every quote."""

    @functools.cached_property
    def tight(self) -> str:
        """The same text without its spaces."""
        return self.replace(" ", "")


class Doc:
    """A document as read: its blocks, the same words as one text, and everything the page shows (`raw`)."""

    def __init__(self, blocks: list[Block], raw: str, kind: str, hints: tuple[str, ...] = (), title: str = ""):
        self.blocks = [b for b in blocks if b.text.strip()]
        self.raw, self.kind, self.hints, self.title = raw, kind, hints, title
        self.text = "\n".join(b.text for b in self.blocks)

    @functools.cached_property
    def normed(self) -> Normed:
        return Normed(quote_norm(self.text))

    @functools.cached_property
    def raw_normed(self) -> Normed:
        return Normed(quote_norm(self.raw))

    def quote_problem(self, quote: str) -> str:
        """"" if the quote is this document's own words: as cleaned, or exactly as the page shows them."""
        why = quote_problem(quote, self.normed)
        return why and (quote_problem(quote, self.raw_normed) and why)


# ---------------------------------------------------------------- quotes

def quote_norm(s: str) -> str:
    """Whitespace, quotation marks and dashes made uniform, case folded: the only liberties taken with a quote."""
    s = unicodedata.normalize("NFKC", s or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Cf")
    for chars, to in (("‘’‚‛`´", "'"), ("“”„‟«»", '"'), ("‐‑‒–—−", "-")):
        for c in chars:
            s = s.replace(c, to)
    return " ".join(s.casefold().split())


def quote_words(s: str) -> str:
    """Only the words of a quote: two sentences that differ in punctuation alone are the same commitment."""
    return " ".join(re.findall(r"[^\W_]+(?:[.,'][^\W_]+)*|[£$€%]", quote_norm(s)))


def quote_problem(quote: str, document: str) -> str:
    """RULE documents. "" if the quote is the document's own words, otherwise why not.

    Without an ellipsis the whole quote must be there in one piece. With ellipses, every fragment
    must be at least five words, the fragments must come in the document's order, and from the start
    of the first to the end of the last may be at most 1,500 characters: enough to trim a long
    sentence, not enough to stitch a promise together from different parts of a manifesto.

    Spaces do not count. Text taken off a PDF page often has one inside a word ("Securit y") or after the
    hyphen that ended a line ("gigabit- capable"). Every letter, figure and mark must still be there, in order.
    """
    doc = document if isinstance(document, Normed) else Normed(quote_norm(document))
    parts = [quote_norm(p) for p in re.split(r"\[\s*(?:…|\.\.\.)\s*\]|…|\.\s?\.\s?\.", quote or "")]
    parts = [p for p in parts if p]
    if not parts:
        return "the quote is empty"
    if len(parts) == 1:
        return "" if parts[0] in doc or parts[0].replace(" ", "") in doc.tight else "the quote is not in the document"
    short = [p for p in parts if len(p.split()) < FRAGMENT_WORDS]
    if short:
        return f"a part of the quote between ellipses is under {FRAGMENT_WORDS} words (“{short[0][:40]}”)"
    if _in_order(parts, doc) or _in_order([p.replace(" ", "") for p in parts], doc.tight):
        return ""
    return f"the parts of the quote are not found in the document in this order within {QUOTE_SPAN:,} characters"


def _in_order(parts: list[str], doc: str) -> bool:
    """Every part is in the text, one after another, from first to last within QUOTE_SPAN characters."""
    start = doc.find(parts[0])
    while start != -1:
        at, ok = start + len(parts[0]), True
        for p in parts[1:]:
            nxt = doc.find(p, at)
            if nxt == -1:
                ok = False
                break
            at = nxt + len(p)
        if ok and at - start <= QUOTE_SPAN:
            return True
        start = doc.find(parts[0], start + 1)
    return False


# ---------------------------------------------------------------- dates as documents write them

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_ORD = r"(?:st|nd|rd|th)?"
_DATE_FORMS = [re.compile(p, re.I) for p in (
    r"(?<!\d)(?P<y>(?:19|20)\d\d)-(?P<m>\d\d)-(?P<d>\d\d)(?!\d)",                                            # 2026-01-13
    rf"(?<![\d.,])(?P<d>\d{{1,2}}){_ORD}(?:\s+of)?\s+(?P<mon>{_MONTH})\b\.?,?\s+(?P<y>(?:19|20)\d\d)(?!\d)",       # 13 January 2026
    rf"\b(?P<mon>{_MONTH})\b\.?\s+(?P<d>\d{{1,2}}){_ORD},?\s+(?P<y>(?:19|20)\d\d)(?!\d)",                        # January 13, 2026
    rf"(?<!\d)(?P<d>\d{{1,2}})-(?P<mon>{_MONTH})-(?P<y>(?:19|20)?\d\d)(?!\d)",                                 # 13-Jan-26
    r"(?<![\d/.-])(?P<a>\d{1,2})(?P<sep>[/.-])(?P<b>\d{1,2})(?P=sep)(?P<y>(?:19|20)\d\d)(?![\d/]|\.\d)",       # 13/01/2026, 1/13/2026
    r"(?<![\d/.])(?P<a>\d{1,2})/(?P<b>\d{1,2})/(?P<y>\d\d)(?![\d/])",                                          # 1/13/26
    rf"\b(?P<mon>{_MONTH})\b\.?,?\s+(?P<y>(?:19|20)\d\d)(?!\d)",                                               # January 2026
    rf"\b(?P<mon>{_MONTH})-(?P<y>\d\d)(?!\d)",                                                                # Jan-26
    rf"(?<![\d.,£$€])(?P<d>\d{{1,2}}){_ORD}(?:\s+of)?\s+(?P<mon>{_MONTH})\b(?!\.?,?\s+\d)",                      # 13 January
    rf"\b(?P<mon>{_MONTH})\b\.?\s+(?P<d>\d{{1,2}}){_ORD}\b(?![.,]?\d)",                                         # January 13
)]
_DAY_PAIR = re.compile(rf"(?<![\d.,])(?P<d>\d{{1,2}}){_ORD}\s*(?:-|–|and|to|&)\s*(?=\d{{1,2}}{_ORD}\s+(?P<mon>{_MONTH})\b(?:\.?,?\s+(?P<y>(?:19|20)\d\d))?)", re.I)


class Found(NamedTuple):
    """A date written in a text. `year` or `day` is 0 when the text does not give it."""
    start: int
    end: int
    year: int
    month: int
    day: int


def find_dates(text: str) -> list[Found]:
    """Every date in a text, in words or in figures. "4/7/2021" is given both ways round: nothing says which was meant."""
    text = text or ""
    out: list[Found] = []
    work = list(text)

    def add(m, year, month, day):
        try:
            dt.date(year or 2000, month, day or 1)
        except ValueError:
            return False
        out.append(Found(m.start(), m.end(), year, month, day))
        return True

    for m in _DAY_PAIR.finditer(text):                    # the 17 of "17 and 18 December 2026"; the 18 is found below
        add(m, int(m["y"] or 0), _month(m["mon"]), int(m["d"]))
    for form in _DATE_FORMS:
        hits = []
        for m in form.finditer("".join(work)):
            g = m.groupdict()
            year = int(g.get("y") or 0)
            if 0 < year < 100:
                year += 2000 if year <= 40 else 1900
            if g.get("mon"):
                if g["mon"] in ("may", "march", "mar"):   # the verb, not the month
                    continue
                ok = add(m, year, _month(g["mon"]), int(g.get("d") or 0))
            elif g.get("a"):
                a, b = int(g["a"]), int(g["b"])
                ok = add(m, year, b, a)
                ok = (a != b and add(m, year, a, b)) or ok
            else:
                ok = add(m, year, int(g["m"]), int(g["d"]))
            if ok:
                hits.append((m.start(), m.end()))
        for a, b in hits:                                 # a date is found once: the shorter forms do not see its parts
            work[a:b] = "\x00" * (b - a)
    out.sort()
    return out


def _month(name: str) -> int:
    return next(i for i, m in enumerate(MONTHS, 1) if m[:3].lower() == name[:3].lower())


# ---------------------------------------------------------------- sentences

# A full stop after a title never ends a sentence...
_TITLES = {"mr", "mrs", "ms", "mx", "dr", "prof", "sen", "rep", "gov", "lt", "hon", "rt", "gen", "col", "sgt", "capt", "cpl", "maj", "rev", "supt"}
# ...and after one of these, or an initial, it does only when a common opening word follows ("in the U.S. We will").
_ABBR = {"st", "ft", "mt", "vs", "no", "nos", "art", "sec", "secs", "fig", "vol", "ch", "para", "paras", "pp", "approx", "est", "dept", "atty",
         "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "e.g", "i.e", "cf", "al", "ave", "blvd", "rd",
         "etc", "inc", "ltd", "co", "corp", "jr", "sr", "bros"}
_OPENERS = {"we", "i", "the", "this", "that", "these", "those", "our", "my", "it", "its", "in", "and", "but", "so", "for", "if", "as", "when",
            "to", "you", "your", "they", "their", "he", "she", "his", "her", "there", "now", "today", "tonight", "with", "by", "at", "on",
            "from", "let", "thank", "a", "an", "each", "every", "all", "no", "not", "while", "because", "under", "over", "after", "last", "next"}
_STOP = re.compile(r"(?:[.!?]+|…)[\"”’')\]»]*(?=\s|$)")


def sentences(text: str) -> list[tuple[int, int]]:
    """(start, end) of each sentence. Titles, initials, "No. 10" and "H.B. 12" do not end one."""
    spans, start = [], 0
    for m in _STOP.finditer(text):
        after = text[m.end():].lstrip()
        if after:
            nxt = after.lstrip("“\"‘'([«")
            if nxt[:1].islower():
                continue                                  # a sentence starts with a capital, a figure or a sign
            if m[0].startswith("."):
                before = re.search(r"(\S+)$", text[start:m.start()])
                word = before[1].lower().strip("(\"“'‘[") if before else ""
                first = re.match(r"[^\W\d_]+", nxt)
                opener = bool(first) and first[0].lower() in _OPENERS and first[0][:1].isupper()
                if word in _TITLES or word == "no" and nxt[:1].isdigit():
                    continue
                initial = re.fullmatch(r"(?:[a-z]\.)*[a-z]", word) and word not in ("i", "a")
                if (initial or word in _ABBR and word != "no") and not opener:
                    continue                              # "J. Smith", "H.B. 12", "the U.S. Senate"
        if text[start:m.end()].strip():
            spans.append((start, m.end()))
        start = m.end()
    if text[start:].strip():
        spans.append((start, len(text)))
    out = []
    for a, b in spans:
        piece = text[a:b]
        out.append((a + len(piece) - len(piece.lstrip()), a + len(piece.rstrip())))
    return out


# ---------------------------------------------------------------- one line made clean

_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"})
_STAGE = re.compile(r"\s*[\[(]\s*(?:applause|laughter|laughs|inaudible|crosstalk|cross-talk|music|cheers|cheering|cheer|pause|silence|boo(?:s|ing)?|"
                    r"interruption|standing ovation|audience)\b[^\])]{0,60}[\])]", re.I)
_SUPERSCRIPT = re.compile(r"(?<![mMcCkK])[¹²³⁰⁴⁵⁶⁷⁸⁹]+")
_BRACKET_MARK = re.compile(r"(?<=[\w.,;:!?”’\")])\s?\[(?:footnote\s*)?\d{1,3}\]")
# "services.12 We": a footnote mark. The letter, bracket, quotation mark or year before the stop tells it from a decimal.
_STOP_MARK = re.compile(r"(?:(?<=[a-z)”’\"%][.!?,;:])|(?<=\b(?:19|20)\d\d[.,;]))\d{1,3}(?=\s+[\"“‘(]?[A-Z]|\s*$)")
_WORD_MARK = re.compile(r"(?<=[a-z]{4})\d{1,3}(?=[\s,.;:)]|$)")       # "hospitals3 and": probably a mark, so the spot is in doubt
_LONE_MARK = re.compile(r"(?<=[a-z)”’\"%])\s\d{1,3}\s(?=[.,;:])|(?<=[a-z)”’\"%][.!?])\s\d{1,3}(?=\s+[\"“‘(]?[A-Z]|\s*$)")     # "hospitals 3 , and", "hospitals. 3 We"


# A character the file does not explain, most often a joined "fi" or "fl". It is no space, though Python takes some of these for one:
# "within \x1cve years" must never become "within ve years". A sentence with U+FFFD in it is not offered.
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f]")
_UNKNOWN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x84\x86-\x9f\ufffd]")       # in a PDF even a form feed is a letter gone wrong
_SOFT = "\u00ad"                # a soft hyphen: at the end of a line it says that a word was broken there


def tidy(text: str, line: bool = False) -> str:
    """Spaces made plain, ligatures spelled out, invisible characters and stage directions gone.

    For a `line` that will be joined to the next, a soft hyphen at its end is kept.
    """
    s = _CONTROL.sub("\ufffd", (text or "").translate(_LIGATURES))
    broken = _SOFT if line and s.rstrip().endswith(_SOFT) else ""
    kinds = {c: unicodedata.category(c) for c in set(s)}
    s = "".join(" " if kinds[c] == "Cc" else c for c in s if c == DOUBT or kinds[c] != "Cf")
    s = " ".join(s.split())
    if "[" in s or "(" in s:
        cut = _STAGE.sub(" ", s)
        if cut != s:
            s = re.sub(r"\s+([.,;:!?])", r"\1", " ".join(cut.split()))
    return s + broken if s else ""


def unmark(line: str) -> str:
    """Footnote marks taken out of one line. Digits stuck to a word are taken out too, but the spot is marked as a doubt."""
    line = _BRACKET_MARK.sub("", _SUPERSCRIPT.sub("", line))

    def stop(m):
        before = line[:m.start()]
        word = re.search(r"([A-Za-z]+)[.!?,;:]$", before)
        return m[0] if word and word[1].lower() in _ABBR or re.search(r"[£$€]\d{4}[.,;]$", before) else ""       # "No.10" keeps its ten
    line = _STOP_MARK.sub(stop, line)
    return _LONE_MARK.sub(DOUBT, _WORD_MARK.sub(DOUBT, line))


# ---------------------------------------------------------------- broken lines -> paragraphs

# The last two: a sign from a font of symbols, and one the file does not explain, standing alone where a list item begins.
_BULLET = re.compile(r"^\s*(?:[•●▪◦‣∙·■□➢➤✓✔*]|\uf0b7|\uf0a7|o(?=\s+[A-Z])|[\ue000-\uf8ff](?=\s)|\ufffd(?=\s))\s*(?=\S)")
_DASH_BULLET = re.compile(r"^\s*[-–—]\s+(?=[A-Z0-9£$“\"])")
_NUMBERED = re.compile(r"^\s*(?:\(?(?:\d{1,2}|[a-z]|[ivx]{1,5})[.)]|\d{1,2}(?:\.\d{1,2}){1,3}\.?)\s+(?=[A-Z“\"£$])(?!(?:Thousand|Million|Billion|Trillion|Per)\b)")
_ENDS = re.compile(r"[.!?:;…][\"”’')\]»]*$")
_LEADS_ON = re.compile(r"(?:[,(&/–—-]|\b(?:a|an|the|of|to|in|for|and|or|on|at|by|with|from|as|our|your|their|its|his|her|my|this|that|these|those|will|"
                       r"is|are|be|we|not|new|more|than|into|over|under|per|which|who|whose|across|between|through|up|out|every|each|all|any))$", re.I)


_RUNNING = re.compile(r"\b(?:will|shall|we|i)\b", re.I)


class _Line(NamedTuple):
    text: str
    page: int = 0
    indent: int = 0
    gap: bool = False         # an empty line came before it


def _flow(lines: list[_Line], wrapped: bool = True) -> list[Block]:
    """Join the lines of a PDF or of fixed-width text into paragraphs, headings and list items.

    A line is broken either because the next word did not fit or because the writer meant it to be. If the
    next word WOULD have fitted, the break was meant. That, the punctuation and the case of the next letter
    decide almost every line; what they cannot decide is marked with DOUBT on both sides.
    """
    lines = [ln for ln in lines if ln.text]
    if not lines:
        return []
    known = Counter(w for ln in lines for w in re.findall(r"[a-z]+(?:-[a-z]+)*", re.sub("[‐‑]", "-", ln.text.casefold())))
    # Some makers of PDFs mark a broken word with a hyphen of its own (U+2010) and write real hyphens as "-".
    # Where a document plainly does so, there is nothing left to guess.
    own_sign = any(re.search(r"[a-z]‐$", ln.text) for ln in lines) and _plain_dashes(lines)
    width: dict[int, float] = {}
    for page in {ln.page for ln in lines}:
        sizes = sorted(len(ln.text) for ln in lines if ln.page == page)
        width[page] = max(20, sizes[min(len(sizes) - 1, int(len(sizes) * 0.9))])
    if not wrapped or max(width.values()) > 170:          # whole paragraphs on one line: nothing was broken
        out = []
        for ln in lines:
            kind, text = _item(ln.text)
            out.append(Block(kind, text, "", ((0, ln.page),) if ln.page else ()))
        return out

    blocks: list[Block] = []
    kind, text, pages, rows, last = "p", "", [], 0, None

    def close(as_kind=None):
        nonlocal text, pages, rows
        text = text.rstrip(_SOFT)
        if text.strip():
            blocks.append(Block(as_kind or kind, text.strip(), "", tuple(pages)))
        text, pages, rows = "", [], 0

    def alone(n: int) -> bool:
        """A short line with no full stop before a line that starts afresh: a heading, even after a line that was full."""
        ln, after = lines[n], lines[n + 1] if n + 1 < len(lines) else None
        return bool(after) and len(ln.text.split()) <= 14 and not (_ENDS.search(ln.text) or _LEADS_ON.search(ln.text) or _RUNNING.search(ln.text)) and \
            ln.text[:1].isupper() and after.text.lstrip("“\"‘'([")[:1].isupper() and len(ln.text) + 1 + len(after.text.split()[0]) <= 0.9 * width[ln.page]

    for n, ln in enumerate(lines):
        item, body = _item(ln.text)
        if last is None:
            sure = True
            joined = False
        else:
            a, b = text, body
            opening = b.lstrip("“\"‘'([")[:1]
            fits = len(last.text) + 1 + len(ln.text.split()[0]) <= 0.9 * width[last.page]
            loose = ln.gap or ln.indent >= last.indent + 2
            sure = True
            if item == "li":
                joined = False
            elif opening.islower():
                joined = not (ln.gap and _ENDS.search(a))
            elif _ENDS.search(a):
                joined = not (fits or loose or alone(n))
            elif _LEADS_ON.search(a) or not opening.isalpha() and not _NUMBERED.match(ln.text):
                joined = True                             # "of the" + "NHS", or a figure carried over
            elif fits or loose:
                joined = False                            # a heading or a list item needs no full stop; a sentence does
                sure = kind == "li" or rows <= 2 and len(a.split()) <= 14 and not _RUNNING.search(a)
            else:
                joined = True
        if joined:
            if ln.page != pages[-1][1] and ln.page:
                pages.append((len(text) + 1, ln.page))
            text = _join(text, body, known, own_sign)
            rows += 1
        else:
            if last is not None:
                heading = sure and kind == "p" and rows <= 2 and not _ENDS.search(text) and len(text.split()) <= 14
                if not sure:
                    text += DOUBT
                close("h" if heading else None)
            kind = item
            text = body if sure else DOUBT + body
            pages = [(0, ln.page)] if ln.page else [(0, 0)]
            rows = 1
        last = ln
    close("h" if kind == "p" and rows <= 2 and not _ENDS.search(text) and len(text.split()) <= 14 else None)
    return [b if any(p for _o, p in b.pages) else b._replace(pages=()) for b in blocks]


def _item(line: str) -> tuple[str, str]:
    """("li", the item without its bullet) or ("p", the line without a paragraph number)."""
    for sign in (_BULLET, _DASH_BULLET):
        m = sign.match(line)
        if m:
            return "li", line[m.end():]
    m = _NUMBERED.match(line)
    return ("li", line[m.end():]) if m else ("p", line)


def _plain_dashes(lines: list[_Line]) -> bool:
    """Whether the document writes the hyphens inside its lines as "-" and never as U+2010."""
    return any(re.search(r"[a-z]-[a-z]", ln.text) for ln in lines) and not any(re.search(r"\w‐\w", ln.text) for ln in lines)


def _join(a: str, b: str, known: Counter, own_sign: bool = False) -> str:
    """Two halves of a broken line. A word hyphenated at the break is put together the way the document writes it elsewhere."""
    if a.endswith(_SOFT):
        return a[:-1] + ("" if b[:1].isalpha() else " ") + b
    head, tail = re.search(r"([^\W\d_]+)[-‐]$", a), re.match(r"[a-z]+", b)
    if not (head and tail):
        return a + b if re.search(r"[A-Za-z][-‐]$", a) and b[:1].isalpha() else a + " " + b      # "UK-" + "Ireland" keeps its hyphen
    if own_sign:
        return a[:-1] + b if a.endswith("‐") else a + b
    whole, dashed = (head[1] + tail[0]).casefold(), f"{head[1]}-{tail[0]}".casefold()
    if known[whole] or known[dashed]:
        return a[:-1] + b if known[whole] >= known[dashed] else a + b
    return a[:-1] + DOUBT + b                             # neither form is anywhere else in the document: not for quoting


def from_text(text: str) -> Doc:
    """Plain text: fixed-width lines are joined, one-line paragraphs are left as they are."""
    lines, gap = [], False
    for row in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not row.strip():
            gap = True
            continue
        if re.fullmatch(r"\s*\[\[?\s*Page\s+[\w-]+\s*\]?\]\s*", row):      # govinfo's page marks
            continue
        lines.append(_Line(unmark(tidy(row, line=True)), 0, len(row) - len(row.lstrip()), gap))
        gap = False
    return Doc(_flow(lines), text or "", "text")


# ---------------------------------------------------------------- PDF

_PAGE_NUMBER = re.compile(r"^\W*(?:page\s+(?:\d{1,4}|[ivxlc]{1,6})|(?:page\s+)?\d{1,4}\s*(?:of|/|\|)\s*\d{1,4}|[ivxl]{1,6})\W*$", re.I)
_BARE_NUMBER = re.compile(r"^\W*(\d{1,4})\W*$")
_LEADERS = re.compile(r"\.{4,}|(?:\s\.){4,}|…{2,}")


# The commonest short words of English. A character that stands between two of them again and again is a space.
_SHORT_WORDS = frozenset("a an and are as at be by for from has have in is it of on or our that the their they this to was we will with".split())


def own_spaces(text: str) -> set[str]:
    """The characters that a PDF uses for a space without saying so.

    Some fonts keep their space under a number that the file does not explain. A whole paragraph is then one long "word"
    ("remove\ufffdthe\ufffdright\ufffdof"): none of its sentences is offered as a commitment and no quote from it is found. A joined "fi" or
    a lost apostrophe never stands between two common short words, and a hyphen only between the same few ("state-of-the-art").
    """
    found = set()
    for c in set(_UNKNOWN.findall(text)):
        sides, pairs = 0, Counter()
        for run in re.split(r"[ \t\r\n\xa0]+", text):       # not split(), which takes some of these characters for a space without asking
            words = [w.strip(".,;:!?()[]\"'“”‘’").casefold() for w in run.split(c)]
            for a, b in zip(words, words[1:]):
                sides += bool(a and b)
                if a in _SHORT_WORDS and b in _SHORT_WORDS:
                    pairs[a, b] += 1
        if len(pairs) >= 5 and pairs.total() >= sides * 0.03:
            found.add(c)
    return found


def pdf_pages(data: bytes, seconds: int = 120, first: int = 0) -> list[str]:
    """The text of each page, or of the `first` so many. Stops after `seconds`, so one odd file cannot hold up a run."""
    from pypdf import PdfReader
    started, out = time.time(), []
    for page in PdfReader(io.BytesIO(data)).pages:
        out.append(page.extract_text() or "")
        if len(out) == first or time.time() - started > seconds:
            break
    space = own_spaces("\n".join(out))
    return [_UNKNOWN.sub(lambda m: " " if m[0] in space else "\ufffd", p) for p in out]


def from_pages(pages: list[str]) -> Doc:
    """The pages of a PDF, as pdf_pages() gives them."""
    rows = [[t for t in (tidy(r, line=True) for r in re.split(r"\r\n?|\n", p)) if t] for p in pages]
    # A line that stands at the top or foot of three pages or more, page number aside, is furniture.
    edge = lambda page: {i for i in range(len(page)) if i < 4 or i >= len(page) - 4}      # noqa: E731
    shape = lambda line: re.sub(r"\d+", "#", line.casefold())                             # noqa: E731
    spot = lambda page, i: i if i < 4 else i - len(page)                                   # noqa: E731 - lines from the top, or from the foot
    seen: dict[tuple[str, int], dict[int, list[int]]] = {}      # (a line without its numbers, where it stands) -> {page: the numbers it has there}
    for number, page in enumerate(rows, 1):
        for i in edge(page):
            seen.setdefault((shape(page[i]), spot(page, i)), {})[number] = [int(n[:9]) for n in re.findall(r"\d+", page[i])]
    running = {(s, at + d) for (s, at), pages_ in seen.items() if _runs(pages_) for d in (-1, 0, 1)}
    # A bare number there is a page number only if it counts up with the pages. "2028" carried over from "by" does not.
    ahead = Counter(int(m[1]) - number for number, page in enumerate(rows, 1) for i in edge(page) if (m := _BARE_NUMBER.match(page[i])))
    offset, times = ahead.most_common(1)[0] if ahead else (0, 0)
    lines: list[_Line] = []
    for number, page in enumerate(rows, 1):
        at_edge = edge(page)

        def furniture(i, line, page=page, number=number, at_edge=at_edge):
            if i not in at_edge:
                return False
            bare = _BARE_NUMBER.match(line)
            if bare:
                return times >= 2 and int(bare[1]) - number == offset
            return bool(_PAGE_NUMBER.match(line)) or (shape(line), spot(page, i)) in running and len(line) >= 4 and not (
                line[:1].islower() or re.search(r"[-‐,;:\u00ad]$", line))
        kept = [line for i, line in enumerate(page) if not _LEADERS.search(line) and not furniture(i, line)]
        for i, line in enumerate(kept[:_footnotes(kept)]):
            if re.fullmatch(r"\d{1,3}", line) and lines:  # a footnote mark, a table cell, or part of the sentence?
                lines[-1] = lines[-1]._replace(text=lines[-1].text + DOUBT)
                continue
            lines.append(_Line(unmark(line), number))
    return Doc(_flow(lines), "\n".join(pages), "pdf")


def _runs(at: dict[int, list[int]]) -> bool:
    """Whether a line that stands at the edge of these pages is a running header or footer.

    On three pages or more, with numbers that count the pages or never go down ("Chapter 2, page 14").
    The same sentence with another figure each time is a list of promises, and stays.
    """
    if len(at) < 3:
        return False
    pages = sorted(at)
    columns = list(zip(*(at[p] for p in pages)))
    return any(len({n - p for n, p in zip(column, pages)}) == 1 for column in columns) or all(list(column) == sorted(column) for column in columns)


def _footnotes(page: list[str]) -> int:
    """Where the footnotes at the foot of a page begin (its length when it has none).

    A line in the lower part of the page that starts with a number is the first footnote only when that
    same number is stuck to a word or a full stop further up, as a footnote mark is.
    """
    for i in range(int(len(page) * 0.4), len(page)):
        m = re.match(r"(\d{1,3})\s+\S", page[i])
        if m and any(re.search(rf"[a-z)”’\"%][.!?,;:]?{m[1]}(?=[\s,.;:)]|$)", row) for row in page[:i]):
            return i
    return len(page)


# ---------------------------------------------------------------- HTML

_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_NEVER = {"script", "style", "noscript", "template", "svg", "button", "select", "option", "input", "textarea", "iframe", "object",
          "video", "audio", "canvas", "figcaption", "dialog", "head", "title", "meta", "link"}
_BLOCK_TAGS = {"p", "div", "section", "article", "main", "blockquote", "address", "table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption",
               "ul", "ol", "dl", "dt", "dd", "figure", "fieldset", "legend", "details", "summary", "hr", "center", "header", "footer", "aside", "form", "nav"}
_SIDE_TAGS = {"nav", "footer", "aside", "header", "form"}
_SIDE_ROLES = {"navigation", "banner", "contentinfo", "search", "complementary", "dialog", "alertdialog", "alert", "menu", "menubar", "doc-endnotes"}
_SIDE_NAMES = re.compile(r"(?:^|[-_\s])(?:\w*nav|\w*navbar|\w*navigation|\w*menu|breadcrumbs?|cookies?|share|sharing|sharedaddy|social|\w*sidebar|related|skip|newsletter|subscribe|"
                         r"signup|pagination|pager|\w*footer|footnotes|masthead|advert|banner|toolbar|tags|comments|feedback)(?:$|[-_\s])", re.I)
_NOTE_MARK = re.compile(r"\[?\s*(?:footnote\s*)?(?:\d{1,3}|[*†‡§]{1,3}|[ivx]{1,4})\s*\]?", re.I)
_SIDE_SHARE = 0.4            # "furniture" that holds more of the page's words than this is the page itself...
_MENU_SHARE = 0.8            # ...but the menus and the footer of a government site can hold more words than a short speech


def _words(node) -> int:
    return len(node.get_text(" ").split())


def from_html(source: str) -> Doc:
    """A web page: its paragraphs, headings and list items, without the menus, banners and footers around them."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(source, "lxml")
    hints = [t["datetime"] for t in soup.find_all("time") if t.get("datetime")]
    hints += [m["content"] for m in soup.find_all("meta") if re.match(r"\s*\d{4}-\d\d-\d\d", str(m.get("content") or ""))]
    for s in soup.find_all("script"):
        hints += re.findall(r'"date(?:Published|Created|Modified)"\s*:\s*"([^"]{8,40})"', s.get_text() or "")
    title = tidy(soup.title.get_text()) if soup.title else ""
    body = soup.body or soup
    for el in body.find_all(list(_NEVER)):
        el.decompose()
    raw = "\n".join(" ".join(t.split()) for t in body.get_text("\n").split("\n") if t.strip())
    # First what the page itself marks as a side part, then what only its name suggests, as a share of the words that are left.
    for is_side in (_marked_side, _named_side):
        total = _words(body)
        for el in list(body.find_all(True)):
            if el.decomposed or el.name in ("html", "body", "main") or not is_side(el):
                continue
            if _words(el) <= (_MENU_SHARE if el.name in ("nav", "footer") or el.name == "header" and not el.find(["h1", "main", "article"]) else _SIDE_SHARE) * total:
                el.decompose()
    root = body
    for pick in ("main", "[role=main]", "article"):
        found = [el for el in body.select(pick) if not el.decomposed]
        best = max(found, key=_words, default=None)
        if best is not None and _words(best) >= 0.5 * _words(body):
            root = best
            break
    try:
        blocks = _html_blocks(root, title)
    except RecursionError:                                # tags nested hundreds deep: the words, without the headings
        blocks = [Block("p", t) for t in (unmark(tidy(x)) for x in root.get_text("\n").split("\n")) if t]
    return Doc(blocks, raw, "html", tuple(dict.fromkeys(str(h) for h in hints)), title)


def _marked_side(el) -> bool:
    if el.name in _SIDE_TAGS:
        return el.name != "header" or el.find_parent(["main", "article"]) is None
    if el.has_attr("hidden") or el.get("aria-hidden") == "true" or re.search(r"display\s*:\s*none", str(el.get("style") or "")):
        return True
    return str(el.get("role") or "").lower() in _SIDE_ROLES


def _named_side(el) -> bool:
    """By class or id. An article is never one, nor is anything that holds the page's heading: WordPress puts names such as "has-sidebar" there."""
    if el.name == "article" or el.find(["main", "article", "h1"]):
        return False
    names = el.get("class") or []
    return bool(_SIDE_NAMES.search(" ".join([*(names if isinstance(names, list) else [str(names)]), str(el.get("id") or "")])))


def _html_blocks(root, title: str) -> list[Block]:
    from bs4 import NavigableString
    blocks: list[Block] = []
    buf: list[str] = []
    under = ""

    def flush(kind: str) -> None:
        nonlocal under
        text = "".join(buf)
        buf.clear()
        if not text.strip():
            return
        lines, gap = [], False
        for row in text.split("\n"):                      # only <br> puts a line end here
            if not row.strip():
                gap = True
                continue
            lines.append(_Line(unmark(tidy(row)), 0, 0, gap))
            gap = False
        lines = [ln for ln in lines if ln.text]
        if kind == "h":
            text = " ".join(ln.text for ln in lines)
            if text and quote_norm(text) not in quote_norm(title):       # the page's own title says nothing about where on the page
                under = text
            blocks.append(Block("h", text))
        else:
            blocks.extend(Block(k, t, under) for k, t in _rows(lines, kind))

    def walk(node, kind: str) -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                if type(child) is NavigableString:        # not a comment, a doctype or CDATA
                    buf.append(re.sub(r"\s+", " ", str(child)))
                continue
            name = child.name
            if name == "br":
                buf.append("\n")
            elif name in ("sup", "a") and _is_note(child):
                continue
            elif name == "pre":
                flush(kind)
                blocks.extend(b._replace(where=under) for b in from_text(child.get_text()).blocks)
            elif name in _HEADINGS or name == "li":
                flush(kind)
                walk(child, "li" if name == "li" else "h")
                flush("li" if name == "li" else "h")
            elif name in _BLOCK_TAGS:
                flush(kind)
                walk(child, kind)
                flush("h" if name in ("p", "div") and kind == "p" and _is_bold_line(child) else kind)
            else:
                walk(child, kind)

    walk(root, "p")
    flush("p")
    return blocks


def _is_bold_line(el) -> bool:
    """A short paragraph set wholly in bold, with no full stop: a heading in all but name."""
    text = " ".join(el.get_text().split())
    if not text or len(text.split()) > 14 or _ENDS.search(text) or el.find(["p", "div", "ul", "ol", "table", "br"]):
        return False
    return " ".join(" ".join(b.get_text().split()) for b in el.find_all(["b", "strong"]) if not b.find_parent(["b", "strong"])) == text


def _is_note(el) -> bool:
    """A footnote mark: <sup>3</sup>, or a link to a note. "21<sup>st</sup>" is not one."""
    text = el.get_text().strip()
    if not text or not _NOTE_MARK.fullmatch(text):
        return False
    if el.name == "sup":
        return True
    return "noteref" in str(el.get("role") or "") or bool(re.match(r"#_?(?:fn|ftn|edn|footnote|note|end)", str(el.get("href") or ""), re.I))


def _rows(lines: list[_Line], kind: str) -> list[tuple[str, str]]:
    """The lines <br> made inside one paragraph. A line that runs on in lower case is joined; one that may run on is a doubt."""
    out: list[tuple[str, str]] = []
    for ln in lines:
        item, body = _item(ln.text)
        if out and item != "li":
            k, before = out[-1]
            if body.lstrip("“\"‘'([")[:1].islower() and not _ENDS.search(before):
                out[-1] = (k, before + " " + body)
                continue
            if not ln.gap and not _ENDS.search(before) and k == "p":
                out[-1] = (k, before + DOUBT)
                body = DOUBT + body
        out.append(("li" if item == "li" else kind, body))
    return out


# ---------------------------------------------------------------- fetching a listed document

class Reading(NamedTuple):
    """One listed document, read or not."""
    doc: Doc | None
    why: str = ""             # why it could not be read
    status: int = 0           # the HTTP status, 0 when nothing was asked or nobody answered
    source: str = ""          # "fetched", "cache" or "file"


def http_status(e: Exception) -> int:
    """The HTTP status behind an error, or 0. common.Http raises some errors with only the number in the text."""
    code = getattr(getattr(e, "response", None), "status_code", None)
    if isinstance(code, int):
        return code
    hit = re.match(r"\s*(\d{3}) for ", str(e))
    return int(hit[1]) if hit else 0


def address(url: str) -> str:
    """Where a listed document is asked for. Always https; for a file on Google Drive, the file itself and not its viewer."""
    drive = re.match(r"https?://drive\.google\.com/file/d/([\w-]+)", url)
    if drive:
        return f"https://drive.google.com/uc?export=download&id={drive[1]}"
    return "https://" + url[7:] if url[:7].lower() == "http://" else url


class Reader:
    """Reads the documents listed in config/documents.yml, each at most once per run.

    A `text:` path (tests, a private copy) is used when it is there. Otherwise a copy fetched in the last
    week is used if pipeline/cache/ holds one, and if not the document is fetched from its own address with
    the polite client. `keep=False` (a dry run) leaves nothing behind.
    """

    def __init__(self, http=None, keep: bool = True, fresh_days: int = FRESH_DAYS):
        self.http, self.keep, self.fresh_days = http, keep, fresh_days
        self.closed = ""      # set to a reason (no network, no time left) to use only copies that are already here
        self._read: dict[str, Reading] = {}

    def read(self, entry: dict) -> Reading:
        url = str(entry.get("url"))
        if url not in self._read:
            try:
                self._read[url] = self._get(entry, url)
            except Unreadable as e:
                self._read[url] = Reading(None, e.why, e.status)
            except Exception as e:  # noqa: BLE001 - whatever went wrong, the document was not read
                self._read[url] = Reading(None, f"it could not be read ({type(e).__name__})")
        return self._read[url]

    def _get(self, entry: dict, url: str) -> Reading:
        rel = entry.get("text")
        if isinstance(rel, str) and rel.strip():
            path = (common.ROOT / rel).resolve()
            if path.is_relative_to(common.ROOT.resolve()) and path.is_file():
                return Reading(from_text(path.read_text(encoding="utf-8", errors="replace")), "", 0, "file")
        base = common.ROOT / "pipeline" / "cache" / "documents" / hashlib.sha1(url.encode("utf-8")).hexdigest()
        first = entry.get("pages") if isinstance(entry.get("pages"), int) else 0
        kept = self._cached(base, url, first)
        if kept:
            return kept
        if self.closed:
            raise Unreadable(self.closed)
        ask = address(url)
        if not http_url(ask) or not ask.startswith("https://") or urllib.parse.urlsplit(ask).username:
            raise Unreadable("its address is not a plain https address")
        self.http = self.http or common.Http(min_delay=1.0, timeout=30)
        try:
            r = self.http.get(ask, tries=2)
        except common.Blocked as e:
            raise Unreadable("robots.txt does not allow it") from e
        except Exception as e:  # noqa: BLE001
            status = http_status(e)
            raise Unreadable(f"the site answered {status}" if status else f"it could not be fetched ({type(e).__name__})", status) from e
        status, final = int(getattr(r, "status_code", 200) or 200), str(getattr(r, "url", ask) or ask)
        if final != ask and (not final.startswith("https://") or not self.http.allowed(final)):
            raise Unreadable("the address leads on to a page that may not be fetched", status)
        body, sent = r.content or b"", (r.headers.get("Content-Type") or "").lower()
        if len(body) > MAX_BYTES:
            raise Unreadable("the file is too large", status)
        charset = (re.search(r"charset=[\"']?([\w-]+)", sent) or ["", ""])[1]
        if body[:5] == b"%PDF-" or "pdf" in sent:
            kind = "pdf"
            try:
                stored = "\f".join(pdf_pages(body, first=first))
            except Exception as e:  # noqa: BLE001 - pypdf raises many kinds
                raise Unreadable(f"the PDF could not be read ({type(e).__name__})", status) from e
        elif body[:4] == b"PK\x03\x04" or re.match(r"(?:image|audio|video|application/(?:zip|msword|vnd))", sent):
            raise Unreadable(f"it is not a web page or a PDF ({sent or 'a zip file'})", status)
        else:
            kind = "text" if sent.startswith("text/plain") else "html"
            stored = _decode(body, charset)
        doc = _from_stored(kind, stored)
        if len(doc.text.split()) < MIN_WORDS:
            raise Unreadable("no readable text was found in it", status)
        if self.keep:
            base.parent.mkdir(parents=True, exist_ok=True)
            base.with_suffix(".txt").write_text(stored, encoding="utf-8")
            about = {"url": url, "kind": kind, "status": status, "fetched": common.today(), **({"pdf_text": PDF_TEXT, "pages": first} if kind == "pdf" else {})}
            base.with_suffix(".json").write_text(json.dumps(about), encoding="utf-8")
        return Reading(doc, "", status, "fetched")

    def _cached(self, base: Path, url: str, first: int = 0) -> Reading | None:
        about = common.read_json(base.with_suffix(".json"))
        if not isinstance(about, dict) or about.get("url") != url or not base.with_suffix(".txt").is_file():
            return None
        if about.get("kind") == "pdf" and (about.get("pdf_text"), about.get("pages")) != (PDF_TEXT, first):
            return None
        try:
            age = (dt.date.fromisoformat(common.today()) - dt.date.fromisoformat(str(about.get("fetched")))).days
        except ValueError:
            return None
        if not 0 <= age <= self.fresh_days:
            return None
        # newline="" because a PDF's page breaks and a fixed-width page's line ends must come back as they went in
        with base.with_suffix(".txt").open(encoding="utf-8", newline="") as f:
            return Reading(_from_stored(about.get("kind"), f.read()), "", int(about.get("status") or 0), "cache")


def page(body: bytes, sent: str, seconds: int = 60) -> Doc | None:
    """The text of any page or PDF somebody cites, or None when it is neither (a spreadsheet, a picture)."""
    sent = (sent or "").lower()
    if body[:5] == b"%PDF-":
        return from_pages(pdf_pages(body, seconds))
    if body[:4] == b"PK\x03\x04" or re.match(r"(?:image|audio|video|application/(?:zip|pdf|msword|vnd|octet))", sent):
        return None
    charset = (re.search(r"charset=[\"']?([\w-]+)", sent) or ["", ""])[1]
    text = _decode(body, charset)
    return from_html(text) if "html" in sent or "xml" in sent or re.search(r"<(?:!doctype|html|body|p|div)\b", text[:4000], re.I) else from_text(text)


def _from_stored(kind, stored: str) -> Doc:
    return from_pages(stored.split("\f")) if kind == "pdf" else from_text(stored) if kind == "text" else from_html(stored)


def _decode(body: bytes, charset: str) -> str:
    """The page's bytes as text: UTF-8 when they are valid UTF-8 (whatever the header says), else as sent, else as the page says."""
    try:
        return body.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    from bs4.dammit import UnicodeDammit
    found = UnicodeDammit(body, known_definite_encodings=[charset] if charset else [], is_html=True)
    return found.unicode_markup or body.decode("utf-8", "replace")

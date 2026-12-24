"""Open the pages a finding cites, and check the numbers in its reason against them.

ai_apply.py uses this for every evidence link the AI pass leaves:

  * Links opens each address once per run, politely: one GET, robots.txt applies, at most 3 MB of a page or
    8 MB of a PDF. A page that is gone (404, 410, no such host, or a page that says "page not found") refuses the
    finding. A page that will not let a program in (401, 403, 429, robots.txt), that fails or that times out is
    accepted but marked unread: a reader may well be able to open it.
  * number_problem looks for every number of a reason in what is known (the statement or promise, the stored
    figures) and then on the cited pages that were read. It is forgiving about form and strict about value:
    208,820 = 208 820 = 208820; "4 per cent" = "4%"; "£130,691 million" = "130,691" under "£ million";
    "1.5 million" = "1,500,000"; "17 December 2026" = "2026-12-17". A minus sign counts: "-0.3%" is matched by
    "fell by 0.3%" or "-0.3%", never by a bare "0.3%".

The text of a page is used once and thrown away. Nothing of it is stored.
"""
from __future__ import annotations

import re
import socket
import time
import urllib.parse
from typing import NamedTuple

import requests

import common
import figures
import reading

READ, GONE, UNREAD, NO_ANSWER = "read", "gone", "unread", "no answer"
MAX_TEXT = 2_000_000                                     # characters of a page that are searched for numbers
_KNOWN_HOSTS = ("www.gov.uk", "www.congress.gov")        # looked up only to tell "no such host" from "no network"
_NOT_FOUND = re.compile(r"^\W*(?:error\s*)?(?:404|410)\b|\bpage\s+(?:can\s?not|could\s+not|not)\s+(?:be\s+)?found\b|\bpage\s+(?:no\s+longer\s+exists|doesn['’]t\s+exist|does\s+not\s+exist)\b|"
                        r"^\W*not\s+found\W*$", re.I)


class Opened(NamedTuple):
    """What came of opening one link."""
    state: str                    # READ, GONE, UNREAD (the site answered, but not with the page) or NO_ANSWER
    why: str = ""                 # said in a refusal or in the run's log
    final: str = ""               # where the link led
    numbers: "Numbers | None" = None


class Links:
    """Opens each address once per run. With `online=False`, or once the network has shown itself to be down, opens none."""

    def __init__(self, http=None, online: bool = True, minutes: float = 12):
        self.http, self.online = http, online
        self.minutes = minutes                            # for the whole run: what is left after that is stored as unread
        self.seen: dict[str, Opened] = {}
        self._began = 0.0
        self._answered = False                            # has any site answered at all in this run?
        self._silent: set[str] = set()

    def open(self, url: str) -> Opened:
        key = url.split("#", 1)[0]
        if key not in self.seen:
            self.seen[key] = self._open(key)
        return self.seen[key]

    def counts(self) -> dict[str, int]:
        out = {READ: 0, GONE: 0, UNREAD: 0}
        for o in self.seen.values():
            out[o.state if o.state in out else UNREAD] += 1
        return out

    def _open(self, url: str) -> Opened:
        if not self.online:
            return Opened(NO_ANSWER, "there is no network here")
        self._began = self._began or time.time()
        if time.time() - self._began > self.minutes * 60:
            return Opened(NO_ANSWER, "the time for opening links on this run was used up")
        self.http = self.http or common.Http(min_delay=1.0, timeout=20)
        host = urllib.parse.urlsplit(url).netloc
        try:
            got = self.http.look(url)
        except common.Blocked:
            return Opened(UNREAD, "its site's robots.txt does not let a program read it")
        except Exception as e:  # noqa: BLE001 - whatever went wrong, the page was not read
            if no_such_host(e) and self._network_is_up():
                return Opened(GONE, "there is no site at that address")
            if not self._answered:
                self._silent.add(host)
                self.online = len(self._silent) < 3       # three sites and not one answer: it is the network, not the sites
            return Opened(NO_ANSWER, "it timed out" if isinstance(e, requests.Timeout) else f"its site could not be reached ({type(e).__name__})")
        self._answered = True
        if got.status in (404, 410):
            return Opened(GONE, f"the site answers {got.status} (page not found)")
        if not 200 <= got.status < 300:
            return Opened(UNREAD, f"the site answered {got.status}")
        if got.cut and got.body[:5] == b"%PDF-":
            return Opened(UNREAD, "the PDF is over the size limit")
        try:
            doc = reading.page(got.body, got.type)
        except Exception:  # noqa: BLE001 - it opened, but its text could not be got at (a damaged or scanned PDF)
            doc = None
        if doc and doc.kind == "html" and (_NOT_FOUND.search(doc.title) or len(doc.raw) < 1500 and any(
                b.kind == "h" and _NOT_FOUND.search(b.text) for b in doc.blocks[:4])):
            return Opened(GONE, "the page says it was not found")
        return Opened(READ, "", got.url, Numbers((doc.raw if doc.kind != "pdf" else doc.text + "\n" + doc.raw)[:MAX_TEXT]) if doc else None)

    def _network_is_up(self) -> bool:
        if self._answered:
            return True
        for host in _KNOWN_HOSTS:
            try:
                socket.getaddrinfo(host, 443)
                return True
            except OSError:
                continue
        return False


def no_such_host(e: BaseException) -> bool:
    """True when the name of the site does not exist, as opposed to a name server that did not answer."""
    todo, done = [e], set()
    while todo:
        x = todo.pop()
        if not isinstance(x, BaseException) or id(x) in done:
            continue
        done.add(id(x))
        if isinstance(x, socket.gaierror) and x.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)):
            return True
        todo += [x.__cause__, x.__context__, getattr(x, "reason", None), *x.args]
    return False


# ---------------------------------------------------------------- numbers, whatever they look like

_GROUPED = re.compile(r"(?<![\d.,])\d{1,3}(?: \d{3})+(?![\d,]|\.\d{3})")                 # 208 820
_YEARS = re.compile(r"(?<![\d.,£$€-])((?:19|20)\d\d)\s?[-–/]\s?((?:19|20)?\d\d)(?![\d%]|[.,]\d|\s?[-–/]\s?\d)")      # 2024-25, 2024/25, 2024-2025
_FELL = re.compile(r"\b(?:fell|falls?|falling|fallen|down|drop(?:s|ped|ping)?|decreas\w*|declin\w*|lower(?:ed|ing|s)?|reduc\w*|cuts?|cutting|shr[aiu]nk\w*|contract(?:s|ed|ing|ion)?|"
                   r"los(?:s|ses|t|ing|es)|minus|negative|below|less|fewer|deficit|slump\w*|slid|slide[sd]?|weaken\w*|worsen\w*|smaller)\b", re.I)
_SIGN = re.compile(r"(?:^|(?<=[\s(\[|,;:/]))[-−–][£$€]?$")


class _Num(NamedTuple):
    start: int
    end: int
    text: str
    values: tuple            # every number these characters may stand for, the plain reading first
    minus: bool


def _key(v: float) -> float:
    return float(f"{abs(v):.9g}")


def _plain(text: str) -> str:
    """Every kind of space as one plain space, character for character, so that places in the text stay where they are."""
    return re.sub(r"[\s\u00a0\u2000-\u200a\u202f\u205f\u3000]", " ", (text or "").replace("\u2212", "−").replace("\u2011", "-"))


class Numbers:
    """The numbers and dates written in a text, ready to be looked up by value."""

    def __init__(self, text: str = ""):
        self.text = t = _plain(text)
        self.days: set[tuple[int, int, int]] = set()      # (year or 0, month, day)
        self.months: set[tuple[int, int]] = set()
        self.nums: list[_Num] = []
        self.dates: list[reading.Found] = []
        work = list(t)

        def blank(a: int, b: int) -> None:
            work[a:b] = " " * (b - a)

        self.dates = reading.find_dates(t)
        for f in self.dates:
            if f.day:
                self.days.add((f.year, f.month, f.day))
            if f.year:
                self.months.add((f.year, f.month))
                if not any(n.start == f.start and n.values == (float(f.year),) for n in self.nums[-2:]):
                    self.nums.append(_Num(f.start, f.end, str(f.year), (float(f.year),), False))
            blank(f.start, f.end)                         # the 17 of "17 December" is a day, not a count of anything
        for m in _YEARS.finditer("".join(work)):
            first = int(m[1])
            last = int(m[2]) if len(m[2]) == 4 else first // 100 * 100 + int(m[2])
            if first < last <= first + 60:
                self.nums += [_Num(m.start(), m.end(), m[0], (float(first),), False), _Num(m.start(), m.end(), m[0], (float(last),), False)]
                blank(m.start(), m.end())
        for m in _GROUPED.finditer("".join(work)):
            self.nums.append(self._num(m.start(), m.end(), (float(m[0].replace(" ", "")),)))
        for n in figures.number_spans("".join(work)):
            values = [n["value"]]
            # "£130,691 million" is 130,691 in a table headed "£ million". With fewer than three figures
            # ("1.5 million" and a bare "1.5") nothing says that the two are the same.
            if n["scale"] != 1 and len(re.sub(r"\D", "", f"{n['number']:.9g}").strip("0")) >= 3:
                values.append(n["number"])
            self.nums.append(self._num(n["start"], n["end"], tuple(values)))
        self.at: dict[float, list[_Num]] = {}
        for n in self.nums:
            for v in n.values:
                self.at.setdefault(_key(v), []).append(n)

    def _num(self, a: int, b: int, values: tuple) -> _Num:
        return _Num(a, b, self.text[a:b].strip(), values, bool(_SIGN.search(self.text[max(0, a - 3):a])))

    def falls(self, n: _Num) -> bool:
        """A minus sign, or a word such as "fell" close by in the same sentence."""
        if n.minus:
            return True
        before = re.split(r"[.;!?](?=\s)", self.text[max(0, n.start - 60):n.start])[-1]
        after = re.split(r"[.;!?](?=\s|$)", self.text[n.end:n.end + 40])[0]
        return bool(_FELL.search(before) or _FELL.search(after))


class Known(Numbers):
    """Numbers and dates the code itself put in front of the writer: stored figures, targets, the record's own dates."""

    def __init__(self, values=(), dates=(), years=()):
        super().__init__("")
        for v in values:
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                self.at.setdefault(_key(v), []).append(_Num(0, 0, "", (float(v),), v < 0))
        for d in dates:
            self._date(str(d or ""))
        for y in years:
            self.at.setdefault(_key(float(y)), []).append(_Num(0, 0, "", (float(y),), False))

    def _date(self, s: str) -> None:
        m = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?|-Q[1-4])?", s[:10])
        if not m:
            return
        self.at.setdefault(_key(float(m[1])), []).append(_Num(0, 0, "", (float(m[1]),), False))
        if m[2]:
            self.months.add((int(m[1]), int(m[2])))
        if m[3]:
            self.days.add((int(m[1]), int(m[2]), int(m[3])))

    def falls(self, n: _Num) -> bool:
        return n.minus


_UNITS = ((1e3, re.compile(r"\bthousands?\b|(?<!\d)['’,]?000s?\b", re.I)), (1e6, re.compile(r"\bmillions?\b|\bmn\b|[£$€]\s?m\b", re.I)), (1e9, re.compile(r"\bbillions?\b|\bbn\b|[£$€]\s?b\b", re.I)))


def _forms(v: float, src: Numbers) -> list[float]:
    """13.581 million, as a table in thousands prints it: 13,581. Only where the page uses that unit, and only for four figures or more."""
    out = [v]
    if v >= 1e6 and len(f"{v:.0f}".rstrip("0")) >= 4:
        out += [v / unit for unit, said in _UNITS if said.search(src.text)]
    return out


def _has_number(why: Numbers, n: _Num, sources: list[Numbers]) -> bool:
    for src in sources:
        for v in (f for value in n.values for f in _forms(value, src)):
            for hit in src.at.get(_key(v), ()):
                if not n.minus and not hit.minus:
                    return True
                if (n.minus or why.falls(n)) and (hit.minus or src.falls(hit)):
                    return True                           # "fell by 0.3%" and "-0.3%" say the same; "0.3%" alone does not
    return False


def _has_date(f: reading.Found, sources: list[Numbers]) -> bool:
    if not f.day:
        return any(_key(float(f.year)) in s.at for s in sources)
    if f.year:
        return any((f.year, f.month, f.day) in s.days for s in sources) or any(
            (0, f.month, f.day) in s.days and _key(float(f.year)) in s.at for s in sources)
    return any(m == f.month and d == f.day for s in sources for _y, m, d in s.days)


def missing_number(text: str, sources: list[Numbers]) -> str:
    """The first number or date in a text that none of the sources holds, as written, or "" when all are there."""
    why = Numbers(text)
    out: list[tuple[int, str]] = []
    spans: dict[tuple[int, int], list[reading.Found]] = {}
    for f in why.dates:                                   # "4/7/2021" may be read two ways: either will do
        spans.setdefault((f.start, f.end), []).append(f)
    for (a, b), found in spans.items():
        if not any(_has_date(f, sources) for f in found):
            out.append((a, why.text[a:b].strip()))
    grouped = [n for n in why.nums if " " in n.text and n.text.replace(" ", "").isdigit()]
    fine = [n for n in grouped if _has_number(why, n, sources)]
    for n in why.nums:
        if n in grouped or any(a <= n.start < b for a, b in spans) or n.values[0] == 0 or any(g.start <= n.start < g.end for g in fine):
            continue
        if not _has_number(why, n, sources):
            whole = next((g.text for g in grouped if g.start <= n.start < g.end), n.text)
            out.append((n.start, whole))
    return min(out)[1] if out else ""

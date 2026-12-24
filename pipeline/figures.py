"""Figures in what someone said, the official series they may refer to, and the comparison.

(The brief called this module numbers.py. A file of that name in this folder would be imported in
place of Python's own `numbers` module, which numpy needs, so it is called figures.py.)

Everything here is plain arithmetic and pattern matching, done by code so that no model is ever
asked to do it:

  find_figures(text)                the figures in a statement, structured
  has_figure(text)                  whether there is one
  number_tokens(text)               every number in a piece of prose (used to check AI summaries)
  number_spans(text)                the same, with where each stands and how it was written (evidence.py)
  load_series(ledger)               the stored official series
  find_series(text, ...)            series whose everyday names appear in a statement, with the
                                    published values around a date
  resolve_claimed(series, n, text)  turn "the number they said" into the series' own units, or refuse
  compare(series, claimed, period)  claimed against published: {published, period, tolerance, agrees}

Needs only the standard library (ai_apply.py imports it, and Apply must run without numpy).
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
import math
import re
from pathlib import Path

# ---------------------------------------------------------------- words and patterns

_UNITS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
_TEENS = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
          "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_SCALES = {"thousand": 1e3, "k": 1e3, "million": 1e6, "mn": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9, "b": 1e9,
           "trillion": 1e12, "tn": 1e12}
_CURRENCY = {"£": "GBP", "$": "USD", "us$": "USD", "€": "EUR", "pound": "GBP", "pounds": "GBP", "quid": "GBP",
             "dollar": "USD", "dollars": "USD", "bucks": "USD", "euro": "EUR", "euros": "EUR"}
_MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"}

_alt = lambda words: "|".join(sorted(words, key=len, reverse=True))  # noqa: E731 - longest first so "fourteen" beats "four"
NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_W = rf"(?:(?:{_alt(_TENS)})(?:[-\s](?:{_alt(_UNITS)}))?|{_alt(_TEENS)}|{_alt(_UNITS)})"   # two, fourteen, twenty-five
_WQ = rf"(?:half\san?|(?:{_W}|an?)(?:\sand\sa\shalf)?(?:\shundred(?:\sand\s{_W})?)?)"       # a, half a, three hundred and five
_WQ_NO_A = rf"(?:half\san?|{_W}(?:\sand\sa\shalf)?(?:\shundred(?:\sand\s{_W})?)?)"
_SCALE_WORD = r"(?:thousand|million|billion|trillion)"
_SCALE_LETTER = r"(?:mn|bn|tn|k|m)"
_LEFT = r"(?<![\w.])"            # a number does not start in the middle of a word or of another number

# A four-digit number from 1900 to 2100 is read as a year unless one of these follows it.
_COUNT_NOUNS = {
    "people", "persons", "jobs", "police", "officers", "nurses", "doctors", "gps", "teachers", "homes", "houses",
    "troops", "soldiers", "workers", "students", "pupils", "children", "families", "households", "businesses",
    "firms", "companies", "migrants", "refugees", "patients", "beds", "schools", "hospitals", "miles", "votes",
    "seats", "cases", "deaths", "arrests", "crimes", "staff", "more", "extra", "new", "additional", "fewer", "less",
    "men", "women", "members", "places", "apprenticeships", "appointments", "operations", "crossings", "arrivals",
}
# ...and never when one of these comes before it ("in 2024 more people used food banks").
_YEAR_WORDS = {"in", "since", "by", "from", "until", "till", "before", "after", "during", "of", "for", "to", "and",
               "between", "through", "throughout", "early", "late", "mid", "year", "election", "summer", "spring",
               "autumn", "winter", "budget", "manifesto"} | _MONTHS
# A number straight after one of these is a name or a label ("Article 50", "Channel 4"), not a quantity.
_LABEL_WORDS = {
    "section", "article", "title", "clause", "rule", "chapter", "page", "pages", "level", "phase", "step", "stage",
    "tier", "number", "no", "nos", "channel", "radio", "proposition", "prop", "amendment", "schedule", "route",
    "junction", "terminal", "flight", "room", "type", "category", "class", "grade", "version", "item", "figure",
    "table", "annex", "appendix", "paragraph", "para", "volume", "vol", "episode", "season", "series", "round",
    "age", "aged", "top", "bbc", "itv", "sky",
}

_F = re.I | re.U


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _word_value(s: str) -> float | None:
    """'twenty-five' -> 25, 'a' -> 1, 'half a' -> 0.5, 'two and a half' -> 2.5, 'three hundred and five' -> 305."""
    words = s.lower().replace("-", " ").split()
    if not words:
        return None
    if words[0] == "half":
        return 0.5

    def small(ws: list[str]) -> float | None:
        if len(ws) == 1:
            w = ws[0]
            if w in ("a", "an"):
                return 1.0
            for table in (_UNITS, _TEENS, _TENS):
                if w in table:
                    return float(table[w])
            return None
        if len(ws) == 2 and ws[0] in _TENS and ws[1] in _UNITS:
            return float(_TENS[ws[0]] + _UNITS[ws[1]])
        return None

    half = 0.0
    for i in range(len(words) - 2):
        if words[i:i + 3] == ["and", "a", "half"]:
            words, half = words[:i] + words[i + 3:], 0.5
            break
    if "hundred" in words:
        i = words.index("hundred")
        head = small(words[:i])
        tail_words = [w for w in words[i + 1:] if w != "and"]
        tail = small(tail_words) if tail_words else 0.0
        if head is None or tail is None:
            return None
        return (head + half) * 100 + tail
    v = small(words)
    return None if v is None else v + half


def _qty(s: str) -> float | None:
    s = s.strip()
    return _num(s) if s[:1].isdigit() else _word_value(s)


def _scale(s: str | None) -> float:
    return _SCALES.get((s or "").lower(), 1.0)


def _word_before(text: str, start: int) -> str:
    m = re.search(r"([A-Za-z][A-Za-z'.]*)[\s(]*$", text[:start])
    return m.group(1).lower().strip(".'") if m else ""


def _word_after(text: str, end: int) -> str:
    m = re.match(r"[\s,)]*([A-Za-z][A-Za-z']*)", text[end:])
    return m.group(1).lower() if m else ""


def _is_yearlike(raw: str) -> bool:
    return bool(re.fullmatch(r"\d{4}", raw)) and 1900 <= int(raw) <= 2100


def _figure(kind, value, unit, text, start, end, number=None, scale=1.0) -> dict:
    return {"kind": kind, "value": value, "unit": unit, "number": value if number is None else number,
            "scale": scale, "text": text[start:end], "start": start, "end": end}


# ---------------------------------------------------------------- figures in a statement

_PCT_UNIT = r"(?:%|per\s?cent(?:age\spoints?)?\b|pc\b|percentage\spoints?\b|basis\spoints?\b)"
_P_PCT_RANGE = re.compile(rf"{_LEFT}(?P<a>{NUM})\s?(?:-|–|—|to|and)\s?(?P<b>{NUM})\s?(?P<u>{_PCT_UNIT})", _F)
_P_MONEY_PRE = re.compile(rf"(?P<cur>US\$|\$|£|€)\s?(?P<n>{NUM})(?:(?:\s|-)?(?P<s>{_SCALE_WORD}|{_SCALE_LETTER}|b)(?![A-Za-z]))?", _F)
_P_MONEY_POST = re.compile(
    rf"(?:{_LEFT}(?P<n>{NUM})(?:(?:\s|-)?(?P<s>{_SCALE_WORD})|(?P<sl>{_SCALE_LETTER}))?|\b(?P<w>{_WQ})(?:(?:\s|-)(?P<ws>{_SCALE_WORD}))?)"
    rf"\s(?P<cur>pounds?|dollars?|euros?|quid|bucks)\b", _F)
_P_PENNIES = re.compile(rf"{_LEFT}(?P<n>{NUM})\s?(?P<cur>p|pence|cents?)\b", _F)
_P_PCT = re.compile(rf"(?:{_LEFT}(?P<n>{NUM})|\b(?P<w>{_WQ_NO_A}))\s?(?P<u>{_PCT_UNIT})", _F)
_P_RATIO = re.compile(
    rf"(?:{_LEFT}(?P<a>{NUM})|\b(?P<aw>{_W}))\s(?:in|out\sof)\s(?:every\s)?(?:(?P<b>{NUM})|(?P<bw>{_W}))\b"
    rf"(?!\s?(?:%|per\s?cent|{_SCALE_WORD}|years?|months?|weeks?|days?|hours?|minutes?)\b)(?![\d.,]*\d)", _F)
_P_FRACTION = re.compile(r"\b(?:(?P<n>a|one|two|three)[\s-](?P<d>half|third|quarter|fifth|tenth)s?|(?P<h>half))\s(?:of|the|all)\b", _F)
_P_MULTIPLE = re.compile(
    rf"\b(?P<w>doubl(?:ed|ing|es)|double(?=\s(?:the|what|that|its|their|our)\b)|halv(?:ed|ing|es)|tripl(?:ed|ing|es)|"
    rf"trebl(?:ed|ing|es)|quadrupl(?:ed|ing|es)|twice|thrice)\b"
    rf"|(?:{_LEFT}(?P<n>{NUM})|\b(?P<nw>{_W}))[\s-]?fold\b"
    rf"|(?:{_LEFT}(?P<t>{NUM})|\b(?P<tw>{_W}))\stimes\s(?=(?:as|more|higher|lower|greater|bigger|larger|faster|the|what)\b)", _F)
_SCALED = (rf"(?:{_LEFT}(?P<n>{NUM})(?:(?:\s|-)?(?P<s>{_SCALE_WORD})|(?P<sl>{_SCALE_LETTER}))"
           rf"|\b(?P<w>{_WQ})(?:\s|-)(?P<ws>{_SCALE_WORD}))(?![A-Za-z])")
_P_SCALED = re.compile(_SCALED, _F)
# "a quarter of a million", "three quarters of a billion"
_P_FRACTION_SCALED = re.compile(rf"\b(?P<n>a|one|two|three)[\s-](?P<d>half|third|quarter|fifth|tenth)s?\sof\san?\s(?P<s>{_SCALE_WORD})\b", _F)
_P_HUNDRED = re.compile(rf"\b(?P<w>(?:{_W}|an?)\shundred(?:\sand\s{_W})?)\b", _F)
_P_PLAIN = re.compile(rf"{_LEFT}(?P<n>{NUM})(?![\w]|\.\d)", _F)
_WORDS_MULT = {"doubl": 2.0, "double": 2.0, "halv": 0.5, "tripl": 3.0, "trebl": 3.0, "quadrupl": 4.0, "twice": 2.0, "thrice": 3.0}
_FRACTIONS = {"half": 0.5, "third": 1 / 3, "quarter": 0.25, "fifth": 0.2, "tenth": 0.1}


def _attached(text: str, start: int, end: int) -> bool:
    """True when the number is part of a code, a date, a time or a compound word, not a quantity:
    COVID-19, 24/7, 10:30, 2023-24, 18-week. A plain range such as "10-15 people" is two quantities."""
    if start >= 2 and text[start - 2].isalnum():
        sep, prev = text[start - 1], text[start - 2]
        if sep in "/:":
            return True
        if sep in "-–":
            if prev.isalpha():
                return True
            before = re.search(r"(\d+)$", text[:start - 1])
            if before and _is_yearlike(before[1]):
                return True                            # the "24" of 2023-24
    if end + 1 < len(text) and text[end + 1].isalnum():
        sep, nxt = text[end], text[end + 1]
        if sep in "/:":
            return True
        if sep in "-–":
            if nxt.isalpha():
                return True
            if _is_yearlike(text[start:end]):
                return True                            # the "2023" of 2023-24
    return False


def find_figures(text: str) -> list[dict]:
    """Every figure in the text, in the order it appears.

    Each is {kind, value, unit, number, scale, text, start, end}:
      percent   "4.2%", "five per cent"            value 4.2, unit "%"
      points    "2 percentage points"               value 2, unit "pp" (a change, never a level)
      money     "£1.5bn", "20 billion dollars"      value 1500000000.0, unit "GBP" / "USD" / "EUR"
      count     "40,000 nurses", "13 million"       value 40000.0, unit ""
      ratio     "one in five", "half of"            value 0.2, unit "ratio"
      multiple  "doubled", "halved", "threefold"    value 2.0, unit "x"
    `number` is the number as said (1.5) and `scale` what it was multiplied by (1e9).
    Years, dates, times, ordinals, ages in compounds and labels such as "Article 50" are not figures.
    """
    text = text or ""
    work = list(text)          # matched stretches are blanked out so nothing is counted twice
    found: list[dict] = []

    def take(start: int, end: int, fig: dict | None) -> None:
        for i in range(start, end):
            work[i] = " "
        if fig:
            found.append(fig)

    def scan(pattern):
        return list(pattern.finditer("".join(work)))

    # "3 to 4 per cent": both ends are percentages (unless the first is plainly a year: "2023 and 4 per cent")
    for m in scan(_P_PCT_RANGE):
        unit = "pp" if "point" in m["u"].lower() else "%"
        kind = "points" if unit == "pp" else "percent"
        if not _is_yearlike(m["a"]):
            take(m.start("a"), m.end("a"), _figure(kind, _num(m["a"]), unit, text, m.start("a"), m.end("a")))
        take(m.start("b"), m.end(), _figure(kind, _num(m["b"]), unit, text, m.start("b"), m.end()))

    for m in scan(_P_MONEY_PRE):
        n, sc = _num(m["n"]), _scale(m["s"])
        take(m.start(), m.end(), _figure("money", n * sc, _CURRENCY[m["cur"].lower()], text, m.start(), m.end(), n, sc))

    for m in scan(_P_MONEY_POST):
        n = _num(m["n"]) if m["n"] else _word_value(m["w"])
        sc = _scale(m["s"] or m["sl"] or m["ws"])
        if n is None or (m["w"] and m["w"].lower() in ("a", "an") and sc == 1.0):
            continue                                   # "a pound" is not a figure
        take(m.start(), m.end(), _figure("money", n * sc, _CURRENCY[m["cur"].lower()], text, m.start(), m.end(), n, sc))

    for m in scan(_P_PENNIES):
        if _attached(text, m.start(), m.end("n")):
            continue
        n = _num(m["n"])
        unit = "GBP" if m["cur"].lower() in ("p", "pence") else "USD"
        take(m.start(), m.end(), _figure("money", n / 100, unit, text, m.start(), m.end(), n, 0.01))

    for m in scan(_P_PCT):
        n = _num(m["n"]) if m["n"] else _word_value(m["w"])
        if n is None:
            continue
        start = m.start()
        before = text[:start]
        if re.search(r"(?:^|[\s(])[-−]$", before) or re.search(r"\bminus\s$", before, re.I):
            n = -n
        u = m["u"].lower()
        if "basis" in u:
            fig = _figure("points", n / 100, "pp", text, start, m.end(), n, 0.01)
        elif "point" in u:
            fig = _figure("points", n, "pp", text, start, m.end())
        else:
            fig = _figure("percent", n, "%", text, start, m.end())
        take(start, m.end(), fig)

    for m in scan(_P_RATIO):
        a = _num(m["a"]) if m["a"] else _word_value(m["aw"])
        b = _num(m["b"]) if m["b"] else _word_value(m["bw"])
        if a is None or not b or a > b or (m["b"] and _is_yearlike(m["b"])):
            continue                                   # "5 in 2020" is a count and a year, not a ratio
        take(m.start(), m.end(), _figure("ratio", a / b, "ratio", text, m.start(), m.end()))

    for m in scan(_P_FRACTION_SCALED):
        value = {"a": 1, "one": 1, "two": 2, "three": 3}[m["n"].lower()] * _FRACTIONS[m["d"].lower()]
        sc = _scale(m["s"])
        take(m.start(), m.end(), _figure("count", value * sc, "", text, m.start(), m.end(), value, sc))

    for m in scan(_P_FRACTION):
        if m["h"] and _word_before(text, m.start()) in ("first", "second", "last", "latter", "other", "next"):
            continue                                   # "the second half of the year" is a time, not a share
        if m["h"]:
            value = 0.5
        else:
            value = {"a": 1, "one": 1, "two": 2, "three": 3}[m["n"].lower()] * _FRACTIONS[m["d"].lower()]
        end = m.end() - len(m.group(0).split()[-1]) - 1    # leave the "of" / "the" out of the figure's text
        take(m.start(), end, _figure("ratio", value, "ratio", text, m.start(), end))

    for m in scan(_P_MULTIPLE):
        if m["w"]:
            w = m["w"].lower()
            value = next(v for k, v in _WORDS_MULT.items() if w.startswith(k))
        else:
            raw = m["n"] or m["nw"] or m["t"] or m["tw"]
            value = _qty(raw)
            if value is None:
                continue
        end = m.start() + len(m.group(0).rstrip())
        take(m.start(), end, _figure("multiple", value, "x", text, m.start(), end))

    for m in scan(_P_SCALED):
        n = _num(m["n"]) if m["n"] else _word_value(m["w"])
        if n is None:
            continue
        sc = _scale(m["s"] or m["sl"] or m["ws"])
        take(m.start(), m.end(), _figure("count", n * sc, "", text, m.start(), m.end(), n, sc))

    for m in scan(_P_HUNDRED):
        n = _word_value(m["w"])
        if n is not None:
            take(m.start(), m.end(), _figure("count", n, "", text, m.start(), m.end()))

    for m in scan(_P_PLAIN):
        raw, start, end = m["n"], m.start(), m.end()
        if _attached(text, start, end):
            continue
        before, after = _word_before(text, start), _word_after(text, end)
        if _is_yearlike(raw) and (after not in _COUNT_NOUNS or before in _YEAR_WORDS):
            continue                                   # a year ("in 2024 more people..."), not "2000 more nurses"
        if re.fullmatch(r"\d{1,2}", raw) and 1 <= int(raw) <= 31 and (after in _MONTHS or before in _MONTHS):
            continue                                   # a day of the month
        if before in _LABEL_WORDS or after == "downing":
            continue                                   # a name or label
        take(start, end, _figure("count", _num(raw), "", text, start, end))

    found.sort(key=lambda f: (f["start"], f["end"]))
    return found


def has_figure(text: str) -> bool:
    return bool(find_figures(text))


# ---------------------------------------------------------------- numbers in prose (for checking summaries)

_T_SCALED = _P_SCALED
_T_HUNDRED = _P_HUNDRED
_T_PLAIN = re.compile(rf"{_LEFT}(?P<n>{NUM})(?![A-Za-z_]|\.\d)", _F)
_T_WORD = re.compile(rf"\b(?P<w>{_W})\b", _F)


def number_tokens(text: str) -> list[dict]:
    """Every number written in a piece of prose, as {value, text}.

    Digits ("12", "1,200", "4.5%", "£2bn" -> 2000000000) and spelled-out numbers from two upwards
    ("twelve", "twenty-five", "three hundred", "two million"). Left out on purpose:
      * ordinals ("3rd", "first"): a position, not a quantity;
      * numbers inside a code or name ("COVID-19", "HS2");
      * the word "one", which is far more often a pronoun than a count.
    """
    return [{"value": t["value"], "text": t["text"]} for t in number_spans(text)]


def number_spans(text: str) -> list[dict]:
    """The same numbers with where they stand and how they were written: {value, text, start, end, number, scale}.

    "£130,691 million" is value 130691000000.0, number 130691.0, scale 1000000.0. evidence.py needs both, because
    a table headed "£ million" prints only the 130,691.
    """
    text = text or ""
    work = list(text)
    out: list[dict] = []

    def take(m, value, scale=1.0):
        for i in range(m.start(), m.end()):
            work[i] = " "
        out.append({"value": float(value) * scale, "text": text[m.start():m.end()], "start": m.start(), "end": m.end(),
                    "number": float(value), "scale": float(scale)})

    for m in list(_T_SCALED.finditer("".join(work))):
        n = _num(m["n"]) if m["n"] else _word_value(m["w"])
        if n is not None:
            take(m, n, _scale(m["s"] or m["sl"] or m["ws"]))
    for m in list(_T_HUNDRED.finditer("".join(work))):
        n = _word_value(m["w"])
        if n is not None:
            take(m, n)
    for m in list(_T_PLAIN.finditer("".join(work))):
        start, end = m.start(), m.end()
        if start >= 2 and text[start - 1] in "-–/" and text[start - 2].isalpha():
            for i in range(start, end):
                work[i] = " "                          # COVID-19, F-35: part of a name
            continue
        take(m, _num(m["n"]))
    for m in list(_T_WORD.finditer("".join(work))):
        w = m["w"].lower()
        if w == "one":
            continue
        v = _word_value(w)
        if v is not None:
            take(m, v)
    out.sort(key=lambda t: t["start"])
    return out


def same_number(a: float, b: float) -> bool:
    """Two numbers are the same if they agree to nine significant figures (so 0.1 + 0.2 is 0.3)."""
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


# ---------------------------------------------------------------- periods

_PERIOD = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?|-Q([1-4]))?$")


def period_bounds(period) -> tuple[dt.date, dt.date] | None:
    """First and last day of YYYY-MM-DD, YYYY-MM, YYYY-Qn or YYYY. None for anything else."""
    m = _PERIOD.match(str(period or "").strip())
    if not m:
        return None
    y = int(m[1])
    try:
        if m[3]:
            d = dt.date(y, int(m[2]), int(m[3]))
            return d, d
        if m[2]:
            mo = int(m[2])
            return dt.date(y, mo, 1), dt.date(y, mo, calendar.monthrange(y, mo)[1])
        if m[4]:
            mo = (int(m[4]) - 1) * 3 + 1
            return dt.date(y, mo, 1), dt.date(y, mo + 2, calendar.monthrange(y, mo + 2)[1])
        return dt.date(y, 1, 1), dt.date(y, 12, 31)
    except ValueError:
        return None


def _date(value) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _points(series: dict) -> list[tuple[str, float, dt.date, dt.date]]:
    """The series' observations with usable periods and figures, oldest first."""
    out = []
    for pt in series.get("points") or []:
        if not (isinstance(pt, (list, tuple)) and len(pt) == 2):
            continue
        period, value = pt
        b = period_bounds(period)
        if b is None or isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            continue
        out.append((str(period), value, b[0], b[1]))
    out.sort(key=lambda p: (p[3], p[2]))
    return out


def published_before(series: dict, date) -> list | None:
    """The newest figure that could have been known on a date: [period, value].

    A month's, quarter's or year's figure is only counted once that period is over (nobody can
    quote November's inflation on 30 November). A daily figure counts on its own day.
    Publication usually lags further still, which the stored series does not record, so the agent
    is also given the figure a year earlier and the latest one.
    """
    d = _date(date)
    if d is None:
        return None
    best = None
    for period, value, start, end in _points(series):
        if end < d or (start == end and end == d):
            best = [period, value]
    return best


def containing(series: dict, date) -> list | None:
    """The figure for the period a date falls in: [period, value], or None if that period is not published."""
    d = _date(date)
    if d is None:
        return None
    best = None
    for period, value, start, end in _points(series):
        if start <= d <= end:
            best = [period, value]
    return best


def _shift_year(period: str) -> str | None:
    m = _PERIOD.match(period)
    if not m:
        return None
    if m[3] and m[2] == "02" and m[3] == "29":
        return f"{int(m[1]) - 1:04d}-02-28"
    return f"{int(m[1]) - 1:04d}{period[4:]}"


def year_earlier(series: dict, period: str) -> list | None:
    """The figure for the same period one year before: [period, value], or None if there is none."""
    want = _shift_year(period or "")
    if not want:
        return None
    for p, value, _s, _e in _points(series):
        if p == want:
            return [p, value]
    return None


def latest(series: dict) -> list | None:
    pts = _points(series)
    return [pts[-1][0], pts[-1][1]] if pts else None


# How far back the "latest figure at or before the stated period" may be before the comparison is
# refused: the days between the end of that figure's period and the start of the stated one, by how
# often the series comes out. In practice: up to two periods back (a claim about December may be set
# against October's figure, not September's). Without this limit a claim about this month could be
# marked against a figure from years ago just because the series stopped.
_MAX_GAP = {"daily": 10, "weekly": 21, "monthly": 45, "quarterly": 100, "annual": 370, "yearly": 370}


def _frequency(series: dict) -> str:
    f = str(series.get("frequency") or "").lower()
    if f in _MAX_GAP:
        return f
    for p in (pt[0] for pt in _points(series)[-1:]):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p):
            return "daily"
        if re.fullmatch(r"\d{4}-\d{2}", p):
            return "monthly"
        if "Q" in p:
            return "quarterly"
    return "annual"


def observation(series: dict, period) -> tuple[list | None, str]:
    """The figure to set beside a claim about `period`: ([period, value], "") or (None, why not).

    The figure for exactly that period if there is one. Otherwise the newest one that ends on or
    before the stated period's end, provided it is recent enough to stand in for it.
    """
    bounds = period_bounds(period)
    if bounds is None:
        return None, f"period {period!r} is not YYYY, YYYY-Qn, YYYY-MM or YYYY-MM-DD"
    pts = _points(series)
    if not pts:
        return None, "the series has no published figures"
    for p, value, _s, _e in pts:
        if p == str(period).strip():
            return [p, value], ""
    earlier = [pt for pt in pts if pt[3] <= bounds[1]]
    if not earlier:
        return None, f"the series has no figure at or before {period}"
    p, value, _s, end = earlier[-1]
    gap = (bounds[0] - end).days
    if gap > _MAX_GAP[_frequency(series)]:
        return None, f"no figure is published for {period}; the nearest earlier one is {p}, too far back to compare"
    return [p, value], ""


# ---------------------------------------------------------------- units

def series_unit(units) -> dict:
    """What a series' `units` text means for comparing: {kind: percent|level, scale, currency}.

    "%", "percent of GDP"                -> percent
    "thousands of persons", "thousand"   -> level, scale 1000
    "£ million", "$ billion"             -> level, scale 1e6 / 1e9, currency GBP / USD
    "dollars per gallon", "index"        -> level, scale 1
    """
    u = str(units or "").lower()
    if "%" in u or re.search(r"\bper\s?cent\b|\bpercentage\b", u):
        return {"kind": "percent", "scale": 1.0, "currency": ""}
    scale = 1.0
    m = re.search(r"\b(thousand|million|billion|trillion)s?\b", u)
    if m:
        scale = _SCALES[m[1]]
    elif re.search(r"(?:£|\$|€)\s?(mn|bn|tn|m|k)\b", u):
        scale = _SCALES[re.search(r"(?:£|\$|€)\s?(mn|bn|tn|m|k)\b", u)[1]]
    elif re.search(r"(?<!\d)'?000s?\b", u):
        scale = 1e3
    currency = ""
    if "£" in u or re.search(r"\bgbp\b|\bpounds?\b|\bsterling\b", u):
        currency = "GBP"
    elif "$" in u or re.search(r"\busd\b|\bdollars?\b", u):
        currency = "USD"
    elif "€" in u or re.search(r"\beur\b|\beuros?\b", u):
        currency = "EUR"
    return {"kind": "level", "scale": scale, "currency": currency}


def _fmt(x: float) -> str:
    return f"{x:,.10g}"


def resolve_claimed(series: dict, claimed, text: str) -> tuple[float | None, str]:
    """Turn the number the agent reported into the series' own units: (value, "") or (None, why not).

    The agent is told to record "the number they said". Said numbers come with words attached
    ("1.5 million", "£20bn", "4 per cent") and series come in units of their own ("thousands of
    persons"), so the number is looked up in the statement itself and converted by code:

      * it must be a figure that is really in the statement, either as said (1.5), written out in
        full (1500000) or already in the series' units (1500);
      * a percentage is never set against a level, nor pounds against dollars, nor money against
        a head count: those are refused, not compared.
    """
    if isinstance(claimed, bool) or not isinstance(claimed, (int, float)) or claimed != claimed or math.isinf(claimed):
        return None, "the claimed figure is not a number"
    su = series_unit(series.get("units"))
    units = str(series.get("units") or "")
    matches = []
    for f in find_figures(text):
        if f["kind"] in ("multiple", "ratio", "points"):
            continue                                   # a change or a share is not a level the series can be read against
        forms = [f["number"], f["value"], f["value"] / su["scale"]]
        if any(same_number(claimed, x) for x in forms):
            matches.append(f)
    if not matches:
        # a plain number the figure rules passed over (they read "2000" as a year)
        for m in _P_PLAIN.finditer(text or ""):
            if not _attached(text, m.start(), m.end()) and same_number(claimed, _num(m["n"])):
                matches.append(_figure("count", _num(m["n"]), "", text, m.start(), m.end()))
    if not matches:
        return None, f"the figure {_fmt(claimed)} is not in the statement"

    def fits(f: dict) -> bool:
        if su["kind"] == "percent":
            return f["kind"] == "percent" or (f["kind"] == "count" and f["scale"] == 1.0)
        if f["kind"] == "count":
            return True
        return f["kind"] == "money" and bool(su["currency"]) and f["unit"] == su["currency"]

    usable = [f for f in matches if fits(f)]
    if not usable:
        return None, f"the statement gives “{matches[0]['text']}” but the series is in {units or 'other units'}: not compared"
    values = []
    for f in usable:
        v = f["value"] if su["kind"] == "percent" else f["value"] / su["scale"]
        if not any(same_number(v, x) for x in values):
            values.append(v)
    if len(values) > 1:
        return None, f"more than one figure in the statement could be {_fmt(claimed)}: cannot tell which was meant"
    return values[0], ""


# ---------------------------------------------------------------- the comparison

def _decimals(value: float) -> int:
    s = repr(float(value))
    if "e" in s or "E" in s:
        return 0
    return min(len(s.split(".")[1].rstrip("0")), 6) if "." in s else 0


def tolerance_for(series: dict, published: float) -> float:
    """How far apart claimed and published may be and still count as agreeing.

    The series file's own `tolerance` wins when it has one. Otherwise:
      * a percentage: 0.15 percentage points, so "about 2 per cent" agrees with 2.1 but not with
        2.3. If the series is only published to whole numbers, half a unit (its own rounding);
      * a level: 2% of the published figure, so "nearly 200,000" agrees with 198,500. Never less
        than half a unit in the last decimal place the series is published to.
    """
    given = series.get("tolerance")
    if isinstance(given, (int, float)) and not isinstance(given, bool) and given == given and given >= 0:
        return float(given)
    values = [p[1] for p in _points(series)]
    rounding = 0.5 * 10 ** -max((_decimals(v) for v in values), default=0)
    if series_unit(series.get("units"))["kind"] == "percent":
        tol = max(0.15, rounding)
    else:
        tol = max(0.02 * abs(published), rounding)
    return float(f"{tol:.6g}")


def compare(series: dict, claimed, period) -> dict:
    """Set a claimed figure (already in the series' units) beside the published one.

    Returns {series, claimed, published, unit, period, tolerance, agrees}: the block the site shows.
    `period` is the period of the figure actually used. `agrees` is True or False, or None with a
    `reason` when no honest comparison can be made (no figure for that period, or the two numbers
    are so far apart that they are plainly in different units).
    """
    out = {"series": series.get("key", ""), "claimed": claimed, "published": None,
           "unit": str(series.get("units") or ""), "period": None, "tolerance": None, "agrees": None}
    if isinstance(claimed, bool) or not isinstance(claimed, (int, float)) or claimed != claimed or math.isinf(claimed):
        return {**out, "reason": "the claimed figure is not a number"}
    obs, why = observation(series, period)
    if obs is None:
        return {**out, "reason": why}
    published = obs[1]
    out.update({"published": published, "period": obs[0]})
    if str(period).strip() != obs[0]:
        out["stated_period"] = str(period).strip()
    # Off by about a thousand, a million or a billion (or, for a percentage, by a hundred) is a
    # difference of units, not of fact: "1,500" against 1.5 (millions). Refuse rather than report a clash.
    if claimed and published:
        ratio = abs(claimed / published)
        powers = (2, -2) if series_unit(series.get("units"))["kind"] == "percent" else (3, 6, 9, 12, -3, -6, -9, -12)
        for p in powers:
            if 0.9 <= ratio / 10 ** p <= 1.1:
                return {**out, "reason": f"claimed {_fmt(claimed)} against published {_fmt(published)} ({out['unit']}): "
                                         f"the two differ by about a factor of {_fmt(10 ** abs(p))}, which looks like a difference of units"}
    tol = tolerance_for(series, published)
    diff = round(abs(claimed - published), 9)
    out.update({"tolerance": tol, "agrees": bool(diff <= tol + 1e-9)})
    return out


# ---------------------------------------------------------------- finding the series a statement refers to

_TOKEN = re.compile(r"[a-z0-9]+")
_NAMES = {
    "US": ["united states", "america", "american", "americans", "usa", "u s a", "u s"],
    "UK": ["united kingdom", "uk", "u k", "britain", "british", "great britain", "england", "english", "scotland",
           "scottish", "wales", "welsh", "northern ireland"],
}


def _phrase_in(phrase_tokens: list[str], padded: str) -> bool:
    return bool(phrase_tokens) and f" {' '.join(phrase_tokens)} " in padded


def countries_named(text: str) -> set[str]:
    """Which of the two countries a statement names in words ("in America", "the UK economy")."""
    padded = f" {' '.join(_TOKEN.findall((text or '').lower()))} "
    named = {c for c, names in _NAMES.items() if any(_phrase_in(n.split(), padded) for n in names)}
    if re.search(r"\bUS\b", text or ""):       # capitals only: "us" is a pronoun
        named.add("US")
    return named


def load_series(ledger: Path) -> dict[str, dict]:
    """Every readable file in ledger/series, by key."""
    out = {}
    folder = Path(ledger) / "series"
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(s, dict) and s.get("key"):
            out[str(s["key"])] = s
    return out


def find_series(text: str, series: dict[str, dict], country: str, date, limit: int = 5) -> list[dict]:
    """Stored series whose everyday names (`aliases`) appear in the statement as whole words or phrases.

    Only series for the interview's own country are offered, unless the statement names the other
    country: "unemployment" said in a UK interview means UK unemployment. Each comes with the
    figure for the last complete period before the interview, the one a year before that, and the latest.
    The most specific name wins the first place ("unemployment rate" before "unemployment").
    """
    padded = f" {' '.join(_TOKEN.findall((text or '').lower()))} "
    allowed = ({country} if country else set()) | countries_named(text)
    hits = []
    for key in sorted(series):
        s = series[key]
        if s.get("country") not in allowed:
            continue
        best = 0
        for alias in s.get("aliases") or []:
            toks = _TOKEN.findall(str(alias).lower())
            if _phrase_in(toks, padded):
                best = max(best, len(" ".join(toks)))
        if not best:
            continue
        at = published_before(s, date)
        hits.append((-best, key, {
            "key": key, "name": s.get("name", ""), "units": s.get("units", ""), "page_url": s.get("page_url", ""),
            "at_date": at, "year_earlier": year_earlier(s, at[0]) if at else None, "latest": latest(s),
            "caveats": s.get("caveats", "")}))
    hits.sort(key=lambda h: (h[0], h[1]))
    return [h[2] for h in hits[:limit]]

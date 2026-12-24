"""Official statistics: download every series in config/series.yml and store it in the ledger.

    python pipeline/series.py [--ledger ledger] [--only key,key] [--config PATH]

Each series becomes ledger/series/<key>.json:

    {key, country, geography, name, topic, publisher, page_url, units, frequency, caveats, aliases,
     tolerance (if set), confirmed, updated, points: [[period, value], ...]}

`period` is YYYY-MM-DD, YYYY-MM, YYYY-Qn or YYYY, oldest first, never earlier than 2010. Values are numbers.
A period with no published figure is left out.

The rule is "no mistakes", so this module is built to refuse rather than guess:

  * one parser per publisher, each written against a response that was actually seen (the research notes
    in A6 and the fixtures under tests/fixtures/series), each checking that the response is the series asked for;
  * a series marked `confirmed: false` in the config is stored only if the response names the same id and
    every value sits inside the series' `sanity` range;
  * every series runs on its own. If anything is wrong the file already in the ledger is left exactly as
    it was and the reason goes in the run report (HTTP status, the first 120 characters of an unexpected
    response, or which guard failed);
  * a new file never replaces an old one if it is shorter, older or malformed (see `guard`).

Arithmetic is done on decimal numbers taken from the publisher's own digits, so nothing is lost to
binary rounding before the final figure is written. Labels (units, names, caveats) are never generated:
they are copied from the config, where they were written by hand.

No series comes from FRED: its terms forbid storing its data.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import time
import urllib.parse
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

import yaml

from common import CONFIG, LEDGER, Blocked, Http, Report, read_json, redact, today

FIRST_YEAR = 2010          # stored series start here at the earliest
MIN_POINTS = {"daily": 12, "weekly": 12, "monthly": 12, "quarterly": 4, "annual": 4}
REPORT_LIMIT = 6000        # the run report stays under about 6 KB
BLS_V1 = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
BLS_V2 = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
# Hosts that are documented public data APIs. Everything else is a file on a website, where robots.txt is honoured.
API_HOSTS = {"api.beta.ons.gov.uk", "api.fiscaldata.treasury.gov", "markets.newyorkfed.org", "data.cdc.gov",
             "api.worldbank.org", "api.bls.gov"}
WINDOW_NOTE = ("Each figure is a three-month average, filed here under the LAST month of its window "
               "(so 2026-10 is August to October 2026); ONS files it under the middle month. ")

MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
MONTH_NAMES = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
               "november", "december"]
PERIOD_KINDS = {"day": re.compile(r"^\d{4}-\d{2}-\d{2}$"), "month": re.compile(r"^\d{4}-\d{2}$"),
                "quarter": re.compile(r"^\d{4}-Q[1-4]$"), "year": re.compile(r"^\d{4}$")}


class Problem(Exception):
    """One series (or one download) cannot be used. The message is the one-line reason for the run report."""


# ---------------------------------------------------------------- small helpers

def head(text) -> str:
    """The first 120 characters of a response, on one line, for the run report."""
    return re.sub(r"\s+", " ", redact(str(text or "")))[:120]


def num(value) -> Decimal | None:
    """A publisher's figure as an exact decimal, or None when the cell holds no figure.

    Blank cells, 'Not Available', '-', null and anything else that is not a plain number are missing
    observations, not zeros. Thousands separators are not accepted: no source here uses them, so one
    appearing means the layout has changed.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, int):
        d = Decimal(value)
    elif isinstance(value, float):
        d = Decimal(repr(value))
    else:
        s = str(value).strip()
        if not re.fullmatch(r"[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", s):
            return None
        try:
            d = Decimal(s)
        except InvalidOperation:
            return None
    return d if d.is_finite() else None


def as_number(d: Decimal):
    """A decimal as the JSON number to store: an int when it is whole, otherwise a float."""
    return int(d) if d == d.to_integral_value() else float(d)


def decimals_of(d: Decimal) -> int:
    """How many decimal places a figure is given to, ignoring trailing zeros."""
    exp = d.normalize().as_tuple().exponent
    return max(0, -exp) if isinstance(exp, int) else 0


def kind_of(period: str) -> str | None:
    for kind, pattern in PERIOD_KINDS.items():
        if pattern.match(period):
            return kind
    return None


def load_json(text: str):
    """JSON with numbers kept as exact decimals."""
    try:
        return json.loads(text, parse_float=Decimal)
    except (json.JSONDecodeError, TypeError):
        raise Problem(f"not JSON: {head(text)}") from None


def rows_of(text: str) -> list[list[str]]:
    """A CSV file as rows of stripped cells, whatever its quoting. A byte-order mark is dropped."""
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text.lstrip("\ufeff"))) if row]


def load_config(path: Path | None = None) -> list[dict]:
    return yaml.safe_load(Path(path or CONFIG / "series.yml").read_text(encoding="utf-8")) or []


def check_config(entries: list[dict]) -> list[str]:
    """Problems in series.yml that would store a wrong or unlabelled series. Any of these stops the run."""
    errs, keys = [], {}
    for i, e in enumerate(entries):
        name = e.get("key") or f"entry {i + 1}"
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", str(e.get("key") or "")):
            errs.append(f"{name}: key is not kebab-case")
        if e.get("key") in keys:
            errs.append(f"{name}: key used twice")
        keys[e.get("key")] = e
        for f in ("country", "name", "publisher", "page_url", "units", "aliases", "caveats", "family"):
            if not e.get(f):
                errs.append(f"{name}: no {f}")
        if e.get("frequency") not in MIN_POINTS:
            errs.append(f"{name}: frequency {e.get('frequency')!r}")
        if e.get("family") not in PARSERS and e.get("family") not in ("bls", "derived"):
            errs.append(f"{name}: family {e.get('family')!r}")
        if not isinstance(e.get("confirmed"), bool):
            errs.append(f"{name}: confirmed must be true or false")
        sanity = e.get("sanity")
        if e.get("confirmed") is False and not (isinstance(sanity, dict) and "min" in sanity and "max" in sanity):
            errs.append(f"{name}: an unconfirmed series needs sanity: {{min, max}}")
        if re.search(r"\bfred\b|stlouisfed", json.dumps(e), re.I):
            errs.append(f"{name}: mentions FRED, whose data may not be stored")
    for e in entries:
        d = e.get("derived")
        if e.get("family") != "derived":
            continue
        base = keys.get((d or {}).get("from"))
        if not d or d.get("op") not in OPS or base is None or base.get("family") == "derived":
            errs.append(f"{e.get('key')}: derived needs a known op and a `from` that is a downloaded series")
        elif e.get("confirmed") and not base.get("confirmed"):
            errs.append(f"{e.get('key')}: cannot be confirmed while {base['key']} is not")
    return errs


# ---------------------------------------------------------------- the network

class Net:
    """The network, kept behind two calls so the tests can stand in for it."""

    def __init__(self):
        self.http = Http(min_delay=1.0, timeout=60, budget=400)

    @property
    def count(self) -> int:
        return self.http.count

    def get(self, url: str) -> str:
        """Download a file as text. robots.txt is honoured except on documented public data APIs."""
        host = urllib.parse.urlsplit(url).netloc
        return self.http.text(url, robots=host not in API_HOSTS)

    def post_json(self, url: str, payload: dict) -> str:
        """POST a JSON body (the BLS API takes its request this way). Paced and counted like a GET."""
        h, host = self.http, urllib.parse.urlsplit(url).netloc
        if h.count >= h.budget:
            raise RuntimeError(f"request budget of {h.budget} used up")
        wait = h.min_delay - (time.time() - h._last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        h._last[host] = time.time()
        h.count += 1
        r = h.s.post(url, json=payload, timeout=h.timeout)
        r.raise_for_status()
        return r.text


def why(e: Exception) -> str:
    """An exception as a one-line reason. A key can never appear: it is redacted and never put in a message."""
    if isinstance(e, Problem):
        return str(e)[:200]
    if isinstance(e, Blocked):
        return f"not fetched: {e}"[:200]
    status = getattr(getattr(e, "response", None), "status_code", None)
    if status:
        return f"HTTP {status}"
    return redact(f"{type(e).__name__}: {e}")[:160]


# ---------------------------------------------------------------- parsers, one per publisher
# Each takes the downloaded text and the series' config entry and returns [(period, Decimal), ...] in any
# order, raising Problem when the response is not what the research saw. `notes` collects things worth a
# line in the run report that are not failures.

def parse_ons(text: str, spec: dict, notes: list) -> list:
    """ONS time series JSON: {months: [...], quarters: [...], years: [...], description: {cdid, ...}}.

    Each item is {date: '2026 NOV' | '2026 Q3' | '2025', value: '3.6' (a string, '' when blank), label, ...}.
    Labour Force Survey months are three-month averages filed under the MIDDLE month, with the window in
    `label` ('2026 AUG-OCT' for date '2026 SEP'). Those are re-filed under the LAST month of the window,
    and the window is checked item by item: a label that fits neither pattern stops the series.
    """
    data = load_json(text)
    if not isinstance(data, dict) or not isinstance(data.get("description"), dict):
        raise Problem(f"not an ONS time series: {head(text)}")
    cdid = str(data["description"].get("cdid") or "")
    if cdid.upper() != str(spec["series_id"]).upper():
        raise Problem(f"asked for {spec['series_id']} but the response is for {cdid or 'no cdid'}")
    items = data.get(spec["read"])
    if not isinstance(items, list):
        raise Problem(f"no {spec['read']} list in the response: {head(text)}")
    out, shifted, plain = [], 0, 0
    for it in items:
        date = str(it.get("date") or "").strip().upper()
        value = num(it.get("value"))
        if value is None or (spec.get("zero_is_missing") and value == 0):
            continue
        if spec["read"] == "years":
            m = re.fullmatch(r"(\d{4})", date)
            period = m[1] if m else None
        elif spec["read"] == "quarters":
            m = re.fullmatch(r"(\d{4}) Q([1-4])", date)
            period = f"{m[1]}-Q{m[2]}" if m else None
        else:
            m = re.fullmatch(r"(\d{4}) ([A-Z]{3})", date)
            period = None
            if m and m[2] in MONTHS:
                year, month = int(m[1]), MONTHS.index(m[2])          # month is 0 for January
                if year < FIRST_YEAR - 1:
                    continue
                window = re.search(r"\b([A-Z]{3})\s*-\s*(?:\d{4}\s+)?([A-Z]{3})\b", str(it.get("label") or "").upper())
                if window and window[1] in MONTHS and window[2] in MONTHS:
                    first, last = MONTHS.index(window[1]), MONTHS.index(window[2])
                    if (last - first) % 12 != 2:
                        raise Problem(f"label {it.get('label')!r} is not a three-month window")
                    if month == (first + 1) % 12:                    # filed under the middle month: move to the last
                        year, month = (year + 1, 0) if month == 11 else (year, month + 1)
                        shifted += 1
                    elif month == last:                              # already filed under the last month
                        plain += 1
                    else:
                        raise Problem(f"date {date!r} is neither the middle nor the last month of {it.get('label')!r}")
                else:
                    plain += 1
                period = f"{year:04d}-{month + 1:02d}"
        if period is None:
            raise Problem(f"unexpected date {it.get('date')!r} in {spec['read']}")
        out.append((period, value))
    if shifted and plain:
        raise Problem(f"{shifted} items are three-month windows filed under the middle month and {plain} are not")
    if shifted:
        notes.append("window")
    return out


def ons_release(text: str) -> str:
    """The release date of an ONS response when it is an ISO date, else ''."""
    try:
        value = str(load_json(text)["description"].get("releaseDate") or "")
    except (Problem, KeyError, TypeError, AttributeError):
        return ""
    return value[:10] if re.match(r"\d{4}-\d{2}-\d{2}", value) else ""


def parse_boe(text: str, spec: dict, notes: list) -> list:
    """Bank of England IADB CSV (CSVF=TN): 'DATE,<CODE>,<CODE>' then 'DD Mon YYYY,value,value'. Blank = not published."""
    rows = rows_of(text)
    code = str(spec["series_id"])
    if not rows or rows[0][:1] != ["DATE"] or code not in rows[0]:
        raise Problem(f"no column {code} in the Bank of England file: {head(text)}")
    col, out = rows[0].index(code), []
    for row in rows[1:]:
        try:
            day = dt.datetime.strptime(row[0].title(), "%d %b %Y").date()
        except ValueError:
            raise Problem(f"unexpected date {row[0]!r} in the Bank of England file") from None
        value = num(row[col]) if col < len(row) else None
        if value is not None:
            out.append((day.strftime("%Y-%m") if spec["frequency"] == "monthly" else day.isoformat(), value))
    return out


def parse_treasury(text: str, spec: dict, notes: list) -> list:
    """Treasury Fiscal Data. CSV: a quoted header row then rows. JSON: {data: [...], meta: {total-pages, ...}}.

    Amounts are dollars as strings. A monthly series (customs duties) has one record per month dated at month end.
    """
    column = spec["column"]
    if spec.get("format") == "json":
        data = load_json(text)
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise Problem(f"not a Fiscal Data response: {head(text)}")
        if (data.get("meta") or {}).get("total-pages", 1) not in (1, "1"):
            raise Problem(f"the response has {(data.get('meta') or {}).get('total-pages')} pages; only one is read")
        records = data["data"]
        wrong = {str(r.get("classification_desc")) for r in records} - {str(spec["series_id"])}
        if wrong:
            raise Problem(f"asked for {spec['series_id']!r} but the response also holds {sorted(wrong)[:2]}")
    else:
        rows = rows_of(text)
        if not rows or "record_date" not in rows[0] or column not in rows[0]:
            raise Problem(f"no column {column} in the Treasury file: {head(text)}")
        records = [dict(zip(rows[0], r)) for r in rows[1:]]
    out = []
    for r in records:
        date = str(r.get("record_date") or "")
        if column not in r or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise Problem(f"unexpected Treasury record: {head(json.dumps(r, default=str))}")
        value = num(r[column])
        if value is not None:
            out.append((date[:7] if spec["frequency"] == "monthly" else date, value))
    return out


def parse_nyfed(text: str, spec: dict, notes: list) -> list:
    """New York Fed: {refRates: [{effectiveDate, type: 'EFFR', percentRate, targetRateFrom, targetRateTo, ...}]}."""
    data = load_json(text)
    records = data.get("refRates") if isinstance(data, dict) else None
    if not isinstance(records, list) or not records:
        raise Problem(f"no refRates in the response: {head(text)}")
    out = []
    for r in records:
        date = str(r.get("effectiveDate") or "")
        if r.get("type") != spec["series_id"] or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise Problem(f"unexpected New York Fed record: {head(json.dumps(r, default=str))}")
        value = num(r.get(spec["field"]))
        if value is not None:
            out.append((date, value))
    return out


def parse_eia(text: str, spec: dict, notes: list) -> list:
    """EIA Monthly Energy Review CSV: "MSN","YYYYMM","Value","Column_Order","Description","Unit".

    One file stacks every series of a table: keep the rows whose MSN is this series. A YYYYMM ending in 13
    is the annual figure and is skipped. Value can be the words 'Not Available' or 'Not Applicable'.
    """
    rows = rows_of(text)
    if not rows or rows[0][:3] != ["MSN", "YYYYMM", "Value"]:
        raise Problem(f"not a Monthly Energy Review file: {head(text)}")
    mine = [r for r in rows[1:] if r[0] == spec["series_id"]]
    if not mine:
        raise Problem(f"no rows for {spec['series_id']} (the file holds {sorted({r[0] for r in rows[1:]})[:6]})")
    out = []
    for r in mine:
        if len(r) < 3 or not re.fullmatch(r"\d{6}", r[1]):
            raise Problem(f"unexpected Monthly Energy Review row: {head(','.join(r))}")
        value = num(r[2])
        if value is not None and 1 <= int(r[1][4:]) <= 12:
            out.append((f"{r[1][:4]}-{r[1][4:]}", value))
    return out


def parse_freddiemac(text: str, spec: dict, notes: list) -> list:
    """Freddie Mac PMMS history: 'date,pmms30,...' with dates as M/D/YYYY. Quoting changes partway through the file."""
    rows = rows_of(text)
    column = spec["column"]
    if not rows or rows[0][:1] != ["date"] or column not in rows[0]:
        raise Problem(f"no column {column} in the Freddie Mac file: {head(text)}")
    col, out = rows[0].index(column), []
    for row in rows[1:]:
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", row[0])
        try:
            day = dt.date(int(m[3]), int(m[1]), int(m[2])) if m else None
        except ValueError:
            day = None
        if day is None:
            raise Problem(f"unexpected date {row[0]!r} in the Freddie Mac file")
        value = num(row[col]) if col < len(row) else None
        if value is not None:
            out.append((day.isoformat(), value))
    return out


def parse_cdc(text: str, spec: dict, notes: list) -> list:
    """data.cdc.gov (Socrata) JSON: a list of rows {state, year, month ('March'), period, indicator, <field>, ...}.

    Rows come in no useful order. Only United States rows for this indicator and the 12-month-ending period are kept.
    """
    data = load_json(text)
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        raise Problem(f"not a list of rows: {head(text)}")
    limit = re.search(r"\$limit=(\d+)", str(spec.get("data_url") or ""))
    if limit and len(data) >= int(limit[1]):
        raise Problem(f"the response is full ({len(data)} rows): some rows were cut off")
    out = []
    for r in data:
        if r.get("state") != "US" or r.get("indicator") != spec["series_id"] or r.get("period") != "12 month-ending":
            continue
        month = str(r.get("month") or "").lower()
        if month not in MONTH_NAMES or not re.fullmatch(r"\d{4}", str(r.get("year") or "")):
            raise Problem(f"unexpected CDC row: {head(json.dumps(r, default=str))}")
        value = num(r.get(spec["field"]))
        if value is not None:
            out.append((f"{r['year']}-{MONTH_NAMES.index(month) + 1:02d}", value))
    if not out:
        raise Problem(f"no United States rows for {spec['series_id']!r}: {head(text)}")
    return out


def parse_worldbank(text: str, spec: dict, notes: list) -> list:
    """World Bank API JSON: [paging, [{indicator: {id}, countryiso3code, date: '2025', value: number or null}, ...]]."""
    data = load_json(text)
    if not (isinstance(data, list) and len(data) == 2 and isinstance(data[0], dict) and isinstance(data[1], list)):
        raise Problem(f"not a World Bank response: {head(text)}")
    if data[0].get("pages", 1) not in (1, "1"):
        raise Problem(f"the response has {data[0].get('pages')} pages; only one is read")
    out = []
    for r in data[1]:
        got = (str((r.get("indicator") or {}).get("id")), str(r.get("countryiso3code")))
        if got != (str(spec["series_id"]), str(spec["country_code"])) or not re.fullmatch(r"\d{4}", str(r.get("date"))):
            raise Problem(f"asked for {spec['series_id']} {spec['country_code']} but a row is {got[0]} {got[1]} {r.get('date')}")
        value = num(r.get("value"))
        if value is not None:
            out.append((str(r["date"]), value))
    return out


PARSERS = {"ons": parse_ons, "boe": parse_boe, "treasury": parse_treasury, "nyfed": parse_nyfed, "eia": parse_eia,
           "freddiemac": parse_freddiemac, "cdc": parse_cdc, "worldbank": parse_worldbank}


# ---------------------------------------------------------------- BLS (one POST serves every BLS series)

def bls_download(net, specs: list[dict], last_year: int) -> list[str]:
    """Ask the BLS Public Data API for every BLS series at once, in as few spans of years as its limits allow.

    Without a key (v1): 25 series and 10 years a request, 25 requests a day. With BLS_API_KEY (v2): 50 series
    and 20 years, and `catalog` returns each series' title so it can be checked. The key travels in the request
    body only and is never written anywhere.
    """
    key = os.environ.get("BLS_API_KEY", "").strip()
    url, span = (BLS_V2, 20) if key else (BLS_V1, 10)
    ids = sorted({str(s["series_id"]) for s in specs})
    if len(ids) > (50 if key else 25):
        raise Problem(f"{len(ids)} BLS series is more than one request may carry")
    texts, start = [], FIRST_YEAR
    while start <= last_year:
        end = min(start + span - 1, last_year)
        payload = {"seriesid": ids, "startyear": str(start), "endyear": str(end)}
        if key:
            payload.update({"registrationkey": key, "catalog": True})
        texts.append(net.post_json(url, payload))
        start = end + 1
    return texts


def parse_bls(texts: list[str], spec: dict, notes: list) -> list:
    """BLS API JSON, as its documentation describes it (no live response was seen when this was written):

        {"status": "REQUEST_SUCCEEDED", "message": [...],
         "Results": {"series": [{"seriesID": "LNS14000000", "catalog": {"series_title": ...},
                                 "data": [{"year": "2026", "period": "M11", "periodName": "November", "value": "4.4"}]}]}}

    Monthly periods are M01 to M12; M13 is the annual average and is skipped. A value that is not a number
    (BLS prints '-' for a month it did not collect) is a missing month. The series must be named in every
    response, and when a title comes back it must contain the words in `title_must_contain`.
    """
    out, wanted, title = [], str(spec["series_id"]), ""
    for text in texts:
        data = load_json(text)
        if not isinstance(data, dict) or data.get("status") != "REQUEST_SUCCEEDED":
            said = data.get("message") if isinstance(data, dict) else None
            raise Problem(f"BLS did not answer the request: {head(said or text)}")
        series = (data.get("Results") or {}).get("series") if isinstance(data.get("Results"), dict) else None
        if not isinstance(series, list):
            raise Problem(f"no Results.series in the BLS response: {head(text)}")
        mine = [s for s in series if isinstance(s, dict) and s.get("seriesID") == wanted]
        if len(mine) != 1:
            raise Problem(f"the BLS response does not name {wanted} (it names {[s.get('seriesID') for s in series][:6]}; "
                          f"BLS said: {head(data.get('message'))[:60]})")
        title = title or str((mine[0].get("catalog") or {}).get("series_title") or "")
        for row in mine[0].get("data") or []:
            m = re.fullmatch(r"M(\d{2})", str(row.get("period") or ""))
            if not re.fullmatch(r"\d{4}", str(row.get("year") or "")):
                raise Problem(f"unexpected BLS row: {head(json.dumps(row, default=str))}")
            value = num(row.get("value"))
            if m and 1 <= int(m[1]) <= 12 and value is not None:
                out.append((f"{row['year']}-{m[1]}", value))
    if title:
        missing = [w for w in spec.get("title_must_contain") or [] if w.lower() not in title.lower()]
        if missing:
            raise Problem(f"{wanted} is titled {title[:70]!r}, which does not mention {missing}")
        notes.append(f"title {title[:60]!r}")
    else:
        notes.append("title not checked (no BLS key)")
    return out


# ---------------------------------------------------------------- derived series

def _year_before(period: str) -> str:
    return f"{int(period[:4]) - 1:04d}{period[4:]}"


def _base_value(points: dict, d: dict) -> Decimal:
    date = str(d.get("date") or "")
    if date not in points:
        raise Problem(f"the base series has no figure for {date or 'the date in the config'}")
    return points[date]


def op_pct_change_year(points: dict, d: dict) -> list:
    """% change on the same period a year earlier. No value where either figure is missing."""
    return [(p, (v / points[_year_before(p)] - 1) * 100) for p, v in points.items()
            if points.get(_year_before(p)) not in (None, Decimal(0))]


def op_change_since(points: dict, d: dict) -> list:
    """Each figure minus the figure at `date`, from `date` onward."""
    base = _base_value(points, d)
    return [(p, v - base) for p, v in points.items() if p >= str(d["date"])]


def op_pct_change_since(points: dict, d: dict) -> list:
    """% change from the figure at `date`, from `date` onward."""
    base = _base_value(points, d)
    if base == 0:
        raise Problem("the base figure is zero")
    return [(p, (v / base - 1) * 100) for p, v in points.items() if p >= str(d["date"])]


def op_index_to(points: dict, d: dict) -> list:
    """Each figure as an index where the figure at `date` is 100."""
    base = _base_value(points, d)
    if base == 0:
        raise Problem("the base figure is zero")
    return [(p, v / base * 100) for p, v in points.items()]


def op_scale(points: dict, d: dict) -> list:
    """Each figure multiplied by `factor` (written as text in the config so it is exact)."""
    factor = num(d.get("factor"))
    if factor is None:
        raise Problem("scale needs a numeric factor")
    return [(p, v * factor) for p, v in points.items()]


def op_sum_financial_year(points: dict, d: dict) -> list:
    """Twelve monthly figures, April to March, added up and filed under the final March. Incomplete years are left out."""
    out = []
    for year in sorted({int(p[:4]) for p in points}):
        months = [f"{year}-{m:02d}" for m in range(4, 13)] + [f"{year + 1}-{m:02d}" for m in range(1, 4)]
        if all(m in points for m in months):
            out.append((f"{year + 1}-03", sum(points[m] for m in months)))
    return out


OPS = {"pct_change_year": op_pct_change_year, "change_since": op_change_since, "pct_change_since": op_pct_change_since,
       "index_to": op_index_to, "scale": op_scale, "sum_financial_year": op_sum_financial_year}


def derive(base_points: list, d: dict) -> list:
    """Apply one operation to a stored series. `round: n` then rounds to n decimal places, halves away from zero."""
    points = dict(base_points)
    if d["op"] == "sum_financial_year" and any(kind_of(p) != "month" for p in points):
        raise Problem("a financial-year total needs a monthly series")
    out = OPS[d["op"]](points, d)
    if d.get("round") is not None:
        step = Decimal(1).scaleb(-int(d["round"]))
        out = [(p, v.quantize(step, rounding=ROUND_HALF_UP)) for p, v in out]
    return out


# ---------------------------------------------------------------- checks before a file is replaced

def arrival_checks(spec: dict, points: list) -> None:
    """Every value must sit inside the series' `sanity` range. An unconfirmed series must have one."""
    sanity = spec.get("sanity")
    if not sanity:
        if not spec.get("confirmed"):
            raise Problem("unconfirmed and no sanity range in the config: nothing stored")
        return
    low, high = Decimal(str(sanity["min"])), Decimal(str(sanity["max"]))
    bad = [(p, v) for p, v in points if not low <= v <= high]
    if bad:
        raise Problem(f"{len(bad)} value(s) outside the sanity range {sanity['min']} to {sanity['max']}, "
                      f"first {bad[0][0]} = {bad[0][1]}: nothing stored")


def guard(spec: dict, points: list, old: dict | None) -> None:
    """The last line of defence before a file is replaced. `points` are [(period, Decimal)], already sorted."""
    periods = [p for p, _v in points]
    kinds = {kind_of(p) for p in periods}
    if None in kinds or len(kinds) > 1:
        raise Problem(f"guard: periods are not all of one kind ({sorted(str(k) for k in kinds)})")
    if len(set(periods)) != len(periods):
        dup = next(p for p in periods if periods.count(p) > 1)
        raise Problem(f"guard: period {dup} appears more than once")
    if any(a >= b for a, b in zip(periods, periods[1:])):
        raise Problem("guard: periods are not strictly increasing")
    if any(not v.is_finite() for _p, v in points):
        raise Problem("guard: a value is not a finite number")
    need = MIN_POINTS[spec["frequency"]]
    if len(points) < need:
        raise Problem(f"guard: only {len(points)} points; a {spec['frequency']} series needs at least {need}")
    old_points = [pt for pt in (old or {}).get("points") or [] if isinstance(pt, list) and len(pt) == 2]
    if old_points:
        old_newest = str(old_points[-1][0])
        if kind_of(old_newest) != kind_of(periods[-1]):
            raise Problem(f"guard: periods changed kind (stored {old_newest}, new {periods[-1]})")
        if periods[-1] < old_newest:
            raise Problem(f"guard: newest period {periods[-1]} is older than the stored file's {old_newest}")
        if len(points) < 0.8 * len(old_points):
            raise Problem(f"guard: {len(points)} points is fewer than 80% of the stored file's {len(old_points)}")


def merge_previous(points: list, old: dict | None) -> list:
    """For a source that only returns a recent window: keep the stored figures and lay the new ones over them."""
    merged = {}
    for pt in (old or {}).get("points") or []:
        value = num(pt[1]) if isinstance(pt, list) and len(pt) == 2 else None
        if value is not None:
            merged[str(pt[0])] = value
    merged.update(dict(points))
    return list(merged.items())


def write_series(path: Path, record: dict) -> None:
    """Write atomically, one point per line, so a daily update shows in git as the few lines that changed."""
    head_part = {k: v for k, v in record.items() if k != "points"}
    lines = [json.dumps({k: v}, ensure_ascii=False, separators=(",", ":"))[1:-1] for k, v in head_part.items()]
    points = [json.dumps(pt, separators=(",", ":")) for pt in record["points"]]
    text = "{" + ",\n".join(lines) + ',\n"points":[\n' + ",\n".join(points) + "\n]}\n"
    json.loads(text)                                     # never write a file that does not read back
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def finish(spec: dict, raw: list, root: Path, notes: list) -> list:
    """Checks, guards and the write for one series. Returns the stored points as [(period, Decimal)]."""
    path = root / "series" / f"{spec['key']}.json"
    old = read_json(path)
    factor = num(spec.get("multiply"))
    points = [(p, v * factor if factor is not None else v) for p, v in raw if p[:4] >= str(FIRST_YEAR)]
    if spec.get("merge_previous"):
        points = merge_previous(points, old)
    points.sort(key=lambda pt: pt[0])
    arrival_checks(spec, points)
    guard(spec, points, old)
    caveats = spec["caveats"]
    if "window" in notes:
        notes.remove("window")
        caveats = WINDOW_NOTE + caveats
    record = {k: spec.get(k, "") for k in ("key", "country", "geography", "name", "topic", "publisher", "page_url",
                                           "units", "frequency")}
    if spec.get("frequency_note"):
        record["frequency_note"] = spec["frequency_note"]
    record["caveats"] = caveats
    record["aliases"] = list(spec.get("aliases") or [])
    if spec.get("tolerance") is not None:
        places = spec.get("decimals")
        if places is not None and max(decimals_of(v) for _p, v in points) > int(places):
            notes.append(f"tolerance left out: values have more than {places} decimal place(s)")
        else:
            record["tolerance"] = spec["tolerance"]
    record["confirmed"] = bool(spec.get("confirmed"))
    record["updated"] = today()
    record["points"] = [[p, as_number(v)] for p, v in points]
    write_series(path, record)
    return points


# ---------------------------------------------------------------- the run

def _fetch_ons(net, spec: dict) -> str:
    """ONS: the documented API host first, the website second. Where the same series is also published in a
    faster dataset (`alternates`), the response with the later release date is used."""
    errors, text = [], None
    for url in (spec.get("alt_data_url"), spec.get("data_url")):
        if not url:
            continue
        try:
            text = net.get(url)
            break
        except Exception as e:  # noqa: BLE001 - the second address is the fallback for any failure of the first
            errors.append(why(e))
    if text is None:
        raise Problem("; ".join(errors)[:200] or "no address in the config")
    for url in spec.get("alternates") or []:
        try:
            other = net.get(url)
            if ons_release(other) > ons_release(text) and parse_ons(other, spec, []):
                text = other
        except Exception:  # noqa: BLE001 - the alternate is a bonus; the main response stands without it
            continue
    return text


def run(root: Path = LEDGER, only: list[str] | None = None, config: Path | None = None, net=None) -> dict:
    entries = load_config(config)
    errs = check_config(entries)
    if errs:
        raise ValueError("series.yml has problems: " + "; ".join(errs[:8]))
    by_key = {e["key"]: e for e in entries}
    wanted = set(only or by_key)
    unknown = wanted - set(by_key)
    if unknown:
        raise ValueError(f"not in series.yml: {', '.join(sorted(unknown))}")
    # a derived series needs its base downloaded in the same run, so both come from one download
    wanted |= {by_key[k]["derived"]["from"] for k in wanted if by_key[k]["family"] == "derived"}
    todo = [e for e in entries if e["key"] in wanted]
    net = net or Net()
    root = Path(root)
    failed: dict[str, str] = {}
    lines: dict[str, list] = {}
    stored: dict[str, list] = {}
    cache: dict[str, object] = {}       # one download per address: the text, or the Problem it raised

    def download(spec):
        address = "bls" if spec["family"] == "bls" else spec.get("alt_data_url") or spec.get("data_url") or ""
        if address not in cache:
            try:
                if spec["family"] == "bls":
                    group = [e for e in todo if e["family"] == "bls"]
                    cache[address] = bls_download(net, group, dt.date.fromisoformat(today()).year)
                elif spec["family"] == "ons":
                    cache[address] = _fetch_ons(net, spec)
                else:
                    cache[address] = net.get(spec["data_url"])
            except Exception as e:  # noqa: BLE001 - one source failing must never take the others down
                cache[address] = Problem(why(e))
        if isinstance(cache[address], Problem):
            raise cache[address]
        return cache[address]

    for spec in todo:
        key, notes = spec["key"], []
        try:
            if spec["family"] == "derived":
                base = spec["derived"]["from"]
                if base not in stored:
                    raise Problem(f"not calculated: {base} was not stored in this run")
                raw = derive(stored[base], spec["derived"])
            else:
                payload = download(spec)
                raw = (parse_bls if spec["family"] == "bls" else PARSERS[spec["family"]])(payload, spec, notes)
            stored[key] = finish(spec, raw, root, notes)
            lines[key] = notes
        except Exception as e:  # noqa: BLE001 - each series stands alone; the stored file is untouched
            failed[key] = why(e)

    # Report.run() adds its own `ok` (did the step run) and `error`, so the counts here use other names.
    report = {"series": len(todo), "stored": len(stored), "failed": len(failed), "requests": getattr(net, "count", None)}
    if failed:      # shown in the site's status table, so a series that kept its old copy is never silent
        names = ", ".join(list(failed)[:4]) + (f" and {len(failed) - 4} more" if len(failed) > 4 else "")
        report["error"] = f"{len(failed)} of {len(todo)} series kept their last good copy: {names}"
    report["unconfirmed"] = {}
    for key, points in stored.items():
        if not by_key[key].get("confirmed"):
            extra = "; ".join(lines[key])
            report["unconfirmed"][key] = (f"stored, id and range checks passed; {len(points)} points, latest "
                                          f"{points[-1][0]} = {as_number(points[-1][1])}" + (f"; {extra}" if extra else ""))[:170]
    report["notes"] = [f"{k}: {'; '.join(v)}"[:150] for k, v in lines.items() if v and by_key[k].get("confirmed")][:6]
    report["failed_why"] = {k: v[:150] for k, v in failed.items()}
    while len(json.dumps(report)) > REPORT_LIMIT and report["failed_why"]:
        report["failed_why"].popitem()
        report["failed_more"] = len(failed) - len(report["failed_why"])
    if failed and not stored:
        first = "; ".join(f"{k}: {v}" for k, v in list(failed.items())[:3])
        raise RuntimeError(f"no series could be stored ({len(failed)} failed). First: {first}")
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Download official statistical series into the ledger.")
    ap.add_argument("--ledger", default=str(LEDGER))
    ap.add_argument("--only", default="", help="comma-separated keys from series.yml")
    ap.add_argument("--config", default="", help="a series.yml other than pipeline/config/series.yml")
    a = ap.parse_args()
    Report().run("official statistics", run, Path(a.ledger), only=[k for k in a.only.split(",") if k.strip()] or None,
                 config=Path(a.config) if a.config else None)

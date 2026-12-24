"""Turn fact-checkers' own ClaimReview metadata into ledger claim records.

Fact-checkers publish a small block of metadata with each fact-check, in the schema.org ClaimReview
standard, so that others can reuse it: what was claimed, who said it, when, and the rating given.
This module reads that metadata in the two forms it reaches us:

  * the feed form: one ClaimReview object from the Data Commons "Fact Check Markup Tool" feed;
  * the API form:  one claim from the Google Fact Check Tools API (claims:search).

Everything here is a plain function: no network and no files, apart from reading config/checkers.yml.
Each function gives back ledger claim records built by schema.claim(), or nothing.

What is kept: the claim as stated, who said it, when, the rating label in the fact-checker's own
words, the review's headline, web address and date, the fact-checker (named from checkers.yml), and
the licence of the metadata when it gives one. Nothing else in a record is copied. Article text never is.

Nothing is guessed. A missing field stays empty. A rating given only as a number gets no label.
A date that is not written in a form with one meaning is treated as missing. A review with no usable
date takes the one its own web address prints, where the fact-checker prints one there: the day for The
Washington Post, only the month for FactCheck.org. A record that is too odd to read is skipped and
counted, and a shortened copy is kept so a person can see why.

FactCheck.org translates some of its checks into Spanish. The translation says what the English check
says, so it is skipped and counted: storing both would count one finding twice.
"""
from __future__ import annotations

import datetime as dt
import html
import re
import unicodedata
import urllib.parse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

import schema
from common import CONFIG, FIRST_YEAR, address_date, clean, http_url, is_translation, iso_date

FEED_VIA = "datacommons-feed"
API_VIA = "google-factcheck-api"
TRANSLATION = "Spanish translation of an English check"    # why a record is skipped; factchecks.py reports the count
EARLIEST = f"{FIRST_YEAR - 60}-01-01"        # schema.py rejects any date before this year

MAX_SAMPLES = 20                             # raw records kept for a person to look at
SAMPLES_PER_REASON = 3                       # so one common fault cannot use up all twenty
MAX_COUNTER_KEYS = 5000                      # no tally may grow without limit on a strange feed


# ---------------------------------------------------------------- the fact-checkers we accept

@dataclass(frozen=True)
class Checker:
    name: str
    sites: tuple
    country: str
    note: str = ""
    uk_sections: tuple = ()


class Checkers:
    """The list in config/checkers.yml, with the test of whether a web address is on a listed site."""

    def __init__(self, entries: list):
        self.entries = list(entries)
        self._by_site = {site: c for c in self.entries for site in c.sites}

    def sites(self) -> list:
        """Every listed site, in the order of the file."""
        return [site for c in self.entries for site in c.sites]

    def match(self, url: str):
        """(checker, listed site) if the address is on a listed site or a subdomain of one, else None.

        The host is compared whole label by whole label, so "www.example.org" and "news.example.org"
        match "example.org" but "notexample.org" and "example.org.elsewhere.net" do not.
        """
        labels = host_of(url).split(".")
        for i in range(len(labels) - 1):          # never down to a bare suffix such as "org"
            site = ".".join(labels[i:])
            if site in self._by_site:
                return self._by_site[site], site
        return None

    def country(self, checker: Checker, url: str) -> str:
        """The checker's country, or UK when the address sits in one of its listed UK sections."""
        if checker.uk_sections:
            try:
                folders = [p.lower() for p in urllib.parse.urlsplit(url).path.split("/") if p]
            except ValueError:
                folders = []
            if any(f in checker.uk_sections for f in folders):
                return "UK"
        return checker.country


_SITE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")
# Suffixes under which anyone can register a name. Listing one as a "site" would accept every site under it.
_BARE_SUFFIXES = {"co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "ltd.uk", "plc.uk", "net.uk", "sch.uk",
                  "com.au", "co.nz", "co.za", "co.in", "com.br", "github.io", "wordpress.com", "blogspot.com",
                  "substack.com", "medium.com"}


def load_checkers(path: Path | None = None) -> Checkers:
    """Read checkers.yml. A mistake in the file stops the run here, with a message naming the entry."""
    path = Path(path) if path else CONFIG / "checkers.yml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    rows = doc.get("checkers") if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{path.name}: expected a list under 'checkers'")
    entries, names, sites_seen = [], set(), {}
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"{path.name}: entry {n} is not a mapping")
        name = clean(row.get("name"))
        where = f"{path.name}: entry {n} ({name or 'no name'})"
        if not name or len(name) > 60:
            raise ValueError(f"{where}: needs a name of at most 60 characters")
        if name.lower() in names:
            raise ValueError(f"{where}: this name is listed twice")
        names.add(name.lower())
        country = row.get("country")
        if country not in schema.COUNTRIES:
            raise ValueError(f"{where}: country must be one of {schema.COUNTRIES}")
        raw_sites = row.get("sites")
        if not isinstance(raw_sites, list) or not raw_sites:
            raise ValueError(f"{where}: needs at least one site")
        sites = []
        for s in raw_sites:
            site = str(s).strip().lower().rstrip(".")
            site = site[4:] if site.startswith("www.") else site
            if not _SITE.match(site) or site in _BARE_SUFFIXES:
                raise ValueError(f"{where}: {s!r} is not a site's own domain")
            if site in sites_seen:
                raise ValueError(f"{where}: {site} is already listed for {sites_seen[site]}")
            sites_seen[site] = name
            sites.append(site)
        sections = row.get("uk_sections") or []
        if not isinstance(sections, list):
            raise ValueError(f"{where}: uk_sections must be a list")
        entries.append(Checker(name=name, sites=tuple(sites), country=country, note=clean(row.get("note")),
                               uk_sections=tuple(str(x).strip().lower().strip("/") for x in sections if str(x).strip())))
    return Checkers(entries)


# ---------------------------------------------------------------- web addresses

_TRACKING = {"fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid", "yclid", "twclid"}


def host_of(url) -> str:
    """The host of a web address in lower case, without port; '' if there is none."""
    try:
        return (urllib.parse.urlsplit(str(url or "").strip()).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def site_label(url) -> str:
    """The host without a leading www, for tallies of sites."""
    h = host_of(url)
    return h[4:] if h.startswith("www.") else h


def url_canon(value) -> str:
    """The review's address as it will be stored, or '' if it is not a usable http(s) address.

    Only changes that cannot break the link are made: spaces around it go, the scheme and host go to
    lower case, the #fragment goes, and visitor-tracking parameters (utm_..., fbclid and the like) go.
    "www." and http/https are left as published, because the other form may not work on every site.
    Both channels pass through here, so the same published address always gives the same record id.
    """
    s = html.unescape(str(value).strip()) if isinstance(value, str) else ""
    s = http_url(s)
    if not s:
        return ""
    try:
        p = urllib.parse.urlsplit(s)
        host = (p.hostname or "").lower().rstrip(".")
        port = p.port
    except ValueError:
        return ""
    if not host or "." not in host:
        return ""
    scheme = p.scheme.lower()
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    kept = [q for q in p.query.split("&") if q and not _is_tracking(q)]
    return urllib.parse.urlunsplit((scheme, host, p.path, "&".join(kept), ""))


def _is_tracking(pair: str) -> bool:
    name = pair.split("=", 1)[0].lower()
    return name.startswith("utm_") or name in _TRACKING


def url_key(url: str) -> str:
    """A looser form used only to spot the same review arriving twice: no scheme, no www, no last slash."""
    try:
        p = urllib.parse.urlsplit(url or "")
    except ValueError:
        return url or ""
    host = (p.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    query = "&".join(sorted(q for q in p.query.split("&") if q))
    return host + p.path.rstrip("/") + ("?" + query if query else "")


# ---------------------------------------------------------------- text

_HTML_TAGS = ("a|abbr|article|aside|audio|b|blockquote|body|br|button|caption|center|cite|code|dd|del|details|div|dl|dt|em|"
              "embed|figcaption|figure|font|footer|form|h[1-6]|head|header|hr|html|i|iframe|img|input|ins|label|li|link|"
              "main|mark|meta|nav|object|ol|p|picture|pre|q|s|section|small|source|span|strike|strong|style|script|sub|"
              "summary|sup|svg|table|tbody|td|tfoot|th|thead|time|title|tr|u|ul|video|wbr")
_BLOCKS = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_TAG = re.compile(rf"</?(?:{_HTML_TAGS})(?:\s[^<>]*)?/?>", re.I)
_INVISIBLE = re.compile("[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\u00ad\u200b-\u200f\u2028\u2029\u2060\ufeff]")


def strip_html(text: str) -> str:
    """Take out HTML tags and turn entities (&amp; &#39; &nbsp;) into the characters they stand for.

    Only real HTML tag names are removed, so "5 < 10" and "<name>" survive. It runs up to three
    times because some metadata is escaped twice (&lt;b&gt; hiding a <b>).
    """
    s = text
    for _ in range(3):
        t = _TAG.sub(" ", _COMMENT.sub(" ", _BLOCKS.sub(" ", s)))
        t = html.unescape(t)
        if t == s:
            break
        s = t
    return s


def tidy(value) -> str:
    """One clean line of text from a field: no HTML, no invisible characters, single spaces."""
    if not isinstance(value, str):
        return ""
    s = strip_html(value)
    s = _INVISIBLE.sub("", s)
    return clean(unicodedata.normalize("NFC", s))


def text_key(text: str) -> str:
    """Claim text reduced to its letters and digits, to spot the same claim written with other quote marks or capitals."""
    s = unicodedata.normalize("NFKC", text or "").casefold()
    return re.sub(r"[\W_]+", " ", s).strip()


def dedupe_key(record: dict) -> tuple:
    """Two records with the same key are the same fact-check of the same claim."""
    return (url_key(record.get("url", "")), text_key(record.get("text", "")))


def label_key(label: str) -> str:
    """The same comparison schema.py uses for rating labels: case and punctuation do not count."""
    return re.sub(r"[^a-z0-9]+", " ", (label or "").lower()).strip()


# ---------------------------------------------------------------- reading fields that may be any shape

def _plain(key) -> str:
    """'schema:claimReviewed', 'http://schema.org/claimReviewed', 'claim_reviewed' and 'ClaimReviewed' all become 'claimreviewed'."""
    return re.sub(r"[^a-z0-9]", "", re.split(r"[:/#]", str(key))[-1].lower())


def field(obj, *names):
    """The value of the first of `names` found in a JSON object, however the key is spelled.

    Tries the exact key first, then the same word in another case or with underscores or a
    namespace in front, then inside a nested "properties" object (a shape some exporters use).
    Returns None if `obj` is not an object or has no such key.
    """
    if not isinstance(obj, dict):
        return None
    for n in names:
        if n in obj:
            return obj[n]
    want = {_plain(n) for n in names}
    for k, v in obj.items():
        if _plain(k) in want:
            return v
    props = obj.get("properties")
    if isinstance(props, dict) and props is not obj:
        return field(props, *names)
    return None


def texts(value, _depth: int = 0) -> list:
    """Every piece of text in a value that should have been a string: a string, a list of them, or a JSON-LD {"@value": …}."""
    if isinstance(value, str):
        return [value]
    if _depth > 3 or value is None:
        return []
    if isinstance(value, list):
        return [t for v in value[:20] for t in texts(v, _depth + 1)]
    if isinstance(value, dict):
        for k in ("@value", "value", "text", "name"):
            inner = field(value, k)
            if inner is not None:
                return texts(inner, _depth + 1)
    return []                                   # numbers and true/false are not text


def first_object(value, tally: "Tally", what: str):
    """The object a field should hold. A list gives its first object; anything else gives None. Oddities are counted."""
    if isinstance(value, dict):
        return value
    if value is None:
        return None
    if isinstance(value, list):
        tally.note(f"{what} is a list")
        return next((v for v in value if isinstance(v, dict)), None)
    tally.note(f"{what} is {_kind(value)}, not an object")
    return None


def _kind(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true/false"
    if isinstance(v, str):
        return "text"
    if isinstance(v, (int, float)):
        return "a number"
    if isinstance(v, list):
        return "a list"
    if isinstance(v, dict):
        return "an object"
    return type(v).__name__


# ---------------------------------------------------------------- dates

_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}
_MONTHS.update({m[:3]: i for m, i in list(_MONTHS.items())})
_MONTHS["sept"] = 9
_YMD_OTHER = re.compile(r"^(\d{4})[/.](\d{1,2})[/.](\d{1,2})(?!\d)")
_YMD_TIGHT = re.compile(r"^(\d{4})(\d{2})(\d{2})(?:T|$)")
_DMY_WORDS = re.compile(r"^(?:[A-Za-z]{3,9},?\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})(?!\d)")
_MDY_WORDS = re.compile(r"^(?:[A-Za-z]{3,9},?\s+)?([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)")


def latest_day() -> str:
    """Tomorrow (UTC): a source a few hours ahead of UTC may already carry tomorrow's date."""
    return (dt.datetime.now(dt.timezone.utc).date() + dt.timedelta(days=1)).isoformat()


def read_date(value) -> tuple:
    """(YYYY-MM-DD, "") for a date we can read, or ("", why) when we cannot.

    Read: 2020-10-07 with or without a time after it, 2020/10/07, 20201007, "7 October 2020",
    "Oct 7, 2020". Not read, because it could mean two different days: 07/10/2020.
    The day is taken as written; a time zone is not applied. A date before 1956 or after tomorrow
    is a slip in the metadata and is treated as unreadable.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "", "not understood"              # a bare number could be seconds, milliseconds or a year
    for s in texts(value):
        s = s.strip()
        if s:
            break
    else:
        return "", "missing"
    day = iso_date(s)
    if not day:
        y = m = d = None
        hit = _YMD_OTHER.match(s) or _YMD_TIGHT.match(s)
        if hit:
            y, m, d = int(hit[1]), int(hit[2]), int(hit[3])
        else:
            hit = _DMY_WORDS.match(s)
            if hit and hit[2].lower() in _MONTHS:
                y, m, d = int(hit[3]), _MONTHS[hit[2].lower()], int(hit[1])
            else:
                hit = _MDY_WORDS.match(s)
                if hit and hit[1].lower() in _MONTHS:
                    y, m, d = int(hit[3]), _MONTHS[hit[1].lower()], int(hit[2])
        if y is None:
            return "", "not understood"
        try:
            day = dt.date(y, m, d).isoformat()
        except ValueError:
            return "", "not understood"
    if day < EARLIEST or day > latest_day():
        return "", "out of range"
    return day, ""


# ---------------------------------------------------------------- language

_NO_LANGUAGE = {"", "und", "unknown", "mul", "zxx", "none", "null"}


def not_english(value) -> bool:
    """True only when a language field is present and names a language other than English."""
    found = []
    for v in (value if isinstance(value, list) else [value]):
        if isinstance(v, dict):
            found += texts(field(v, "alternateName")) + texts(field(v, "name")) + texts(field(v, "identifier")) + texts(field(v, "@value"))
        else:
            found += texts(v)
    codes = [c.strip().lower().replace("_", "-") for c in found]
    codes = [c for c in codes if c not in _NO_LANGUAGE]
    if not codes:
        return False                             # no language given: nothing says it is not English
    return not any(c in ("en", "eng", "english") or c.startswith("en-") or c.startswith("english") for c in codes)


# ---------------------------------------------------------------- counting what was seen

class Tally:
    """Everything one channel saw, counted. None of this is stored in the ledger; it goes to the run report."""

    def __init__(self):
        self.elements = 0                        # entries in the feed's list (or claims from the API)
        self.reviews = 0                         # ClaimReview objects looked at
        self.top_keys: dict = {}                 # top-level key of the feed -> what its value was
        self.element_keys = Counter()            # keys of the feed's entries (the DataFeedItem wrapper)
        self.item_shapes = Counter()             # what "item" held
        self.review_types = Counter()            # @type of each entry inside "item"
        self.key_paths = Counter()               # every key path inside a ClaimReview, with the kind of value
        self.skipped = Counter()                 # records left out, by reason
        self.oddities = Counter()                # records kept or not, where a field had an unexpected shape
        self.unlisted_sites = Counter()          # sites of reviews that are not in checkers.yml
        self.by_checker = Counter()              # filled by summarise(): records kept, by fact-checker
        self.ratings = Counter()                 # filled by summarise(): records kept, by common rating
        self.unmapped = Counter()                # filled by summarise(): labels that labels.yml does not list
        self.samples: list = []                  # shortened copies of records that could not be read
        self._per_reason = Counter()

    @staticmethod
    def _bump(counter: Counter, key: str) -> None:
        if key not in counter and len(counter) >= MAX_COUNTER_KEYS:
            key = "(everything else)"
        counter[key] += 1

    def note(self, what: str) -> None:
        self._bump(self.oddities, what)

    def skip(self, reason: str, raw=None) -> list:
        """Count a record that is left out. Pass `raw` when a person should see it: it is kept, shortened."""
        self._bump(self.skipped, reason)
        if raw is not None and len(self.samples) < MAX_SAMPLES and self._per_reason[reason] < SAMPLES_PER_REASON:
            self._per_reason[reason] += 1
            self.samples.append({"why": reason, "record": shorten(raw)})
        return []


def shorten(obj, max_text: int = 160, max_items: int = 8, depth: int = 5):
    """A copy of a raw record small enough to keep: long strings cut, long lists cut, deep nesting cut."""
    if isinstance(obj, str):
        return obj if len(obj) <= max_text else obj[: max_text - 1] + "…"
    if isinstance(obj, (int, float, bool)) or obj is None:
        return obj
    if depth <= 0:
        return "…"
    if isinstance(obj, list):
        out = [shorten(v, max_text, max_items, depth - 1) for v in obj[:max_items]]
        return out + [f"… and {len(obj) - max_items} more"] if len(obj) > max_items else out
    if isinstance(obj, dict):
        out = {shorten(str(k), 60): shorten(v, max_text, max_items, depth - 1) for k, v in list(obj.items())[:25]}
        if len(obj) > 25:
            out["…"] = f"and {len(obj) - 25} more keys"
        return out
    return shorten(str(obj), max_text)


def key_paths(obj, prefix: str = "", depth: int = 0) -> set:
    """Every path to a value inside one object, with the kind of value: 'reviewRating.alternateName:text'."""
    out: set = set()
    if isinstance(obj, dict):
        if not obj:
            out.add(f"{prefix}:empty object")
        for k, v in obj.items():
            p = (f"{prefix}.{k}" if prefix else str(k))[:120]
            if depth >= 6:
                out.add(p + ":…")
            else:
                out |= key_paths(v, p, depth + 1)
    elif isinstance(obj, list):
        if not obj:
            out.add(f"{prefix}:empty list")
        for v in obj[:20]:
            out |= key_paths(v, prefix + "[]", depth + 1)
    elif obj is None:
        out.add(f"{prefix}:null")
    elif isinstance(obj, bool):
        out.add(f"{prefix}:true/false")
    elif isinstance(obj, str):
        out.add(f"{prefix}:{'text' if obj.strip() else 'empty text'}")
    else:
        out.add(f"{prefix}:number")
    return out


def summarise(records: list, tally: Tally) -> None:
    """Count the records that were kept: by fact-checker, by rating, and the labels labels.yml does not list."""
    tally.by_checker, tally.ratings, tally.unmapped = Counter(), Counter(), Counter()
    for r in records:
        tally.by_checker[r["checker"]] += 1
        tally.ratings[r["rating"]] += 1
        label = r.get("rating_label", "")
        if label and not schema.known_label(label, "rating"):     # no label at all is not a label to map
            tally._bump(tally.unmapped, clean(label, 60))


# ---------------------------------------------------------------- one record

_ONLY_NUMBERS = re.compile(r"^[\d\s.,/:%+\-]+$")
_LOOKS_LIKE_URL = re.compile(r"^(https?:)?//|^www\.", re.I)


def rating_label(rating, tally: Tally) -> str:
    """The fact-checker's own wording for the rating, or '' if it gave none.

    Taken from reviewRating.alternateName, else reviewRating.name. A rating that exists only as
    numbers (ratingValue 2 of 5) gives '': what a number means differs from one fact-checker to the
    next, so no wording is made up for it and the record shows as "No rating given".
    """
    if rating is None:
        tally.note("no reviewRating")
        return ""
    if isinstance(rating, list):
        tally.note("reviewRating is a list")
        rating = next((x for x in rating if isinstance(x, (dict, str)) and x), None)
    if isinstance(rating, str):
        tally.note("reviewRating is text, not an object")
        candidates = [rating]
    elif isinstance(rating, dict):
        candidates = texts(field(rating, "alternateName")) + texts(field(rating, "name"))
    else:
        tally.note("reviewRating is neither an object nor text")
        return ""
    for c in candidates:
        label = tidy(c)
        if label and not _ONLY_NUMBERS.match(label):
            return label
    has_numbers = isinstance(rating, dict) and (
        any(field(rating, k) not in (None, "") for k in ("ratingValue", "bestRating", "worstRating"))
        or any(isinstance(field(rating, k), (int, float)) and not isinstance(field(rating, k), bool)
               for k in ("alternateName", "name")))                     # a number where the wording should be
    has_numbers = has_numbers or any(tidy(c) for c in candidates)       # a "label" that was only digits
    tally.note("rating given only as a number: no label kept" if has_numbers else "reviewRating has no label")
    return ""


def speaker_name(claim, tally: Tally) -> str:
    """Who made the claim: itemReviewed.author.name. Empty when the metadata does not say."""
    author = field(claim, "author")
    if author is None:
        return ""
    if isinstance(author, list):
        tally.note("itemReviewed.author is a list")
    names = []
    for a in (author if isinstance(author, list) else [author]):
        if isinstance(a, str):
            tally.note("itemReviewed.author is text, not an object")
            names.append(a)
        elif isinstance(a, dict):
            names += texts(field(a, "name"))
    seen, out = set(), []
    for n in names:
        n = tidy(n)
        if n and not _LOOKS_LIKE_URL.match(n) and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return ", ".join(out)


def licence_of(value) -> str:
    """sdLicense as text: usually a web address, sometimes an object holding one."""
    if isinstance(value, dict):
        value = field(value, "url") or field(value, "@id") or field(value, "name")
    found = [tidy(t) for t in texts(value)]
    return clean(next((t for t in found if t), ""), 200)


def _build(*, claim_texts, speaker, label, url, title, said, reviewed, licence, via, checkers: Checkers,
           tally: Tally, raw, foreign: bool = False) -> list:
    """The checks every record goes through, whichever channel it came by. Gives back the records to keep."""
    if not url:
        return tally.skip("review has no web address", raw)
    canon = url_canon(url)
    if not canon:
        return tally.skip("review's web address is not http(s)", raw)
    hit = checkers.match(canon)
    if hit is None:
        tally._bump(tally.unlisted_sites, site_label(canon) or "(no host)")
        return tally.skip("site is not in checkers.yml")
    checker, site = hit
    if is_translation(canon):
        return tally.skip(TRANSLATION)
    if foreign:
        return tally.skip("not in English")

    seen, wanted = set(), []
    for t in claim_texts:
        t = tidy(t)
        k = text_key(t)
        if k and k not in seen:
            seen.add(k)
            wanted.append(t)
    if not wanted:
        return tally.skip("no claim text", raw)
    if len(wanted) > 1:
        tally.note("one review of several claims: one record each")

    said_on, why_said = read_date(said)
    reviewed_on, why_reviewed = read_date(reviewed)
    printed = "" if reviewed_on else address_date(canon)             # the date the review's own address prints, if it does
    if printed:
        tally.note(f"review date {why_reviewed}: {'day' if len(printed) == 10 else 'month'} taken from the address")
        reviewed_on, why_reviewed = printed, ""
    for what, why in (("claim date", why_said), ("review date", why_reviewed)):
        if why and why != "missing":
            tally.note(f"{what} {why}: left empty")
    if max(reviewed_on[:4], said_on[:4]) < str(FIRST_YEAR):          # the ledger starts on 1 January; "" sorts before every year
        if not reviewed_on and not said_on:
            return tally.skip("no usable date (neither the review nor the claim has one)", raw)
        return tally.skip(f"dated before {FIRST_YEAR}")

    out = []
    for text in wanted:
        rec = schema.claim(text=text, speaker=speaker, rating_label=label, checker=checker.name, url=canon,
                           title=title, said_on=said_on, reviewed_on=reviewed_on,
                           country=checkers.country(checker, canon), via=via, checker_site=site)
        if licence:
            rec["licence"] = licence
        problems = schema.check_claim(rec)
        if problems:
            tally.skip(f"failed the record check: {problems[0]}", raw)
            continue
        out.append(rec)
    return out


def from_feed_review(review, checkers: Checkers, tally: Tally | None = None, via: str = FEED_VIA) -> list:
    """Zero or more claim records from one ClaimReview object as the Data Commons feed gives it.

    Expected fields (each may be missing, null, or the wrong shape; all of that is tolerated):
      url, claimReviewed, datePublished, headline or name, inLanguage, sdLicense,
      itemReviewed {author {name}, datePublished}, reviewRating {alternateName or name, ratingValue …}.
    The review's publisher is not read from the record: it is whoever checkers.yml lists for the site.
    """
    tally = tally if tally is not None else Tally()
    if not isinstance(review, dict):
        return tally.skip(f"entry in item is {_kind(review)}, not an object", review)
    tally.reviews += 1
    for p in key_paths(review):
        tally._bump(tally.key_paths, p)

    kinds = [t for t in texts(field(review, "@type"))]
    for k in kinds or ["(no @type)"]:
        tally._bump(tally.review_types, clean(k, 40))
    claim_value = field(review, "claimReviewed")
    typed = any("claimreview" in _plain(k) for k in kinds)
    if claim_value is None and not typed:
        return tally.skip("not a ClaimReview (other @type, no claimReviewed)" if kinds
                          else "not a ClaimReview (no @type, no claimReviewed)", review)
    if kinds and not typed:
        tally.note("has claimReviewed although @type is not ClaimReview: read as one")

    if isinstance(claim_value, list):
        tally.note("claimReviewed is a list")
    elif claim_value is not None and not isinstance(claim_value, str):
        tally.note(f"claimReviewed is {_kind(claim_value)}")
    url_value = field(review, "url")
    if isinstance(url_value, (list, dict)):
        tally.note(f"url is {_kind(url_value)}")
    url = next((u.strip() for u in texts(url_value) if u.strip()), "")
    if not url and field(review, "mainEntityOfPage") is not None:
        tally.note("no url, but mainEntityOfPage is present (not used)")

    claim = first_object(field(review, "itemReviewed"), tally, "itemReviewed")
    title = next((tidy(t) for t in texts(field(review, "headline")) + texts(field(review, "name")) if tidy(t)), "")
    return _build(claim_texts=texts(claim_value), speaker=speaker_name(claim, tally),
                  label=rating_label(field(review, "reviewRating"), tally), url=url, title=title,
                  said=field(claim, "datePublished"), reviewed=field(review, "datePublished"),
                  licence=licence_of(field(review, "sdLicense", "sdLicence")), via=via,
                  checkers=checkers, tally=tally, raw=review,
                  foreign=not_english(field(review, "inLanguage", "language")))


def looks_like_review(obj) -> bool:
    """True for an object that is itself a ClaimReview rather than the feed's wrapper around one."""
    if not isinstance(obj, dict):
        return False
    if any("claimreview" in _plain(k) for k in texts(field(obj, "@type"))):
        return True
    return field(obj, "claimReviewed") is not None


def from_feed_element(element, checkers: Checkers, tally: Tally | None = None, via: str = FEED_VIA) -> list:
    """Claim records from one entry of the feed's list.

    The documented shape is a DataFeedItem {url, dateCreated, item}, where `item` is a list of
    ClaimReview objects. Also handled: `item` as one object, null, missing or empty; null or
    non-object entries inside it; and an entry that is a ClaimReview with no wrapper at all.
    """
    tally = tally if tally is not None else Tally()
    tally.elements += 1
    if not isinstance(element, dict):
        tally._bump(tally.item_shapes, f"entry is {_kind(element)}")
        return tally.skip(f"feed entry is {_kind(element)}, not an object", element)
    for k in element:
        tally._bump(tally.element_keys, str(k)[:60])

    item = field(element, "item")
    if item is None and "item" not in element and field(element, "items") is not None:
        item = field(element, "items")
        tally.note("feed entry uses 'items', not 'item'")
    if item is None and looks_like_review(element):
        tally._bump(tally.item_shapes, "entry is itself a ClaimReview")
        return from_feed_review(element, checkers, tally, via)

    if item is None:
        shape = "null" if any(_plain(k) in ("item", "items") for k in element) else "missing"
        tally._bump(tally.item_shapes, shape)
        # a wrapper with nothing in it is a known, harmless shape: counted, not sampled
        return tally.skip(f"feed entry has no item ({shape})", element if shape == "missing" else None)
    if isinstance(item, dict):
        tally._bump(tally.item_shapes, "one object")
        entries = [item]
    elif isinstance(item, list):
        tally._bump(tally.item_shapes, f"list of {len(item) if len(item) < 4 else '4 or more'}")
        if not item:
            return tally.skip("feed entry has no item (empty list)")
        entries = item
    else:
        tally._bump(tally.item_shapes, _kind(item))
        return tally.skip(f"item is {_kind(item)}, not an object or a list", element)

    out = []
    for entry in entries:
        if entry is None:
            tally.skip("entry in item is null")
            continue
        if not isinstance(entry, dict):
            tally.skip(f"entry in item is {_kind(entry)}, not an object", element)
            continue
        if not texts(field(entry, "url")) and texts(field(element, "url")):
            tally.note("review has no url of its own; the feed entry has one (not used)")
        if field(entry, "datePublished") is None and field(element, "dateCreated") is not None:
            tally.note("review has no datePublished; the feed entry has dateCreated (not used)")
        out += from_feed_review(entry, checkers, tally, via)
    return out


def from_api_claim(claim, checkers: Checkers, tally: Tally | None = None, via: str = API_VIA) -> list:
    """Zero or more claim records from one claim of the Google Fact Check Tools API (claims:search).

    Documented shape: {text, claimant, claimDate, claimReview: [{publisher {name, site}, url, title,
    reviewDate, textualRating, languageCode}]}. One record is made for each review on a listed site.
    """
    tally = tally if tally is not None else Tally()
    tally.elements += 1
    if not isinstance(claim, dict):
        return tally.skip(f"claim is {_kind(claim)}, not an object", claim)
    reviews = field(claim, "claimReview")
    if isinstance(reviews, dict):
        tally.note("claimReview is one object, not a list")
        reviews = [reviews]
    if not isinstance(reviews, list) or not reviews:
        return tally.skip("claim has no review", claim)
    claimant = next((tidy(t) for t in texts(field(claim, "claimant")) if tidy(t)), "")
    if _LOOKS_LIKE_URL.match(claimant):
        claimant = ""
    out = []
    for review in reviews:
        if not isinstance(review, dict):
            tally.skip(f"review is {_kind(review)}, not an object", claim)
            continue
        tally.reviews += 1
        label = next((tidy(t) for t in texts(field(review, "textualRating")) if tidy(t)), "")
        if label and _ONLY_NUMBERS.match(label):
            tally.note("rating given only as a number: no label kept")
            label = ""
        out += _build(claim_texts=texts(field(claim, "text")), speaker=claimant, label=label,
                      url=next((u.strip() for u in texts(field(review, "url")) if u.strip()), ""),
                      title=next((tidy(t) for t in texts(field(review, "title")) if tidy(t)), ""),
                      said=field(claim, "claimDate"), reviewed=field(review, "reviewDate"), licence="",
                      via=via, checkers=checkers, tally=tally, raw={"claim": claim},
                      foreign=not_english(field(review, "languageCode")))
    return out

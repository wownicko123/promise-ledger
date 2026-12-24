"""Shared plumbing for the Promise ledger pipeline.

Polite HTTP (robots.txt honoured, one host at a time, identified user agent), stable ids,
file helpers that keep diffs small, and the run report that every fetcher writes to so a
failed source is visible on the site instead of silently missing.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
import traceback
import unicodedata
import urllib.parse
import urllib.robotparser
from pathlib import Path
from typing import NamedTuple

import requests

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "ledger"
DOCS_DATA = ROOT / "docs" / "data"
CONFIG = ROOT / "pipeline" / "config"

REPO_URL = "https://github.com/wownicko123/promise-ledger"
FIRST_YEAR = 2016  # the ledger starts on 1 January 2016


def today() -> str:
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def user_agent() -> str:
    """Sites are told who is asking and how to reach the owner. PL_CONTACT is an Actions secret."""
    contact = os.environ.get("PL_CONTACT", "").strip()
    return f"promise-ledger/1.0 (+{REPO_URL}" + (f"; {contact}" if contact else "") + ")"


# ---------------------------------------------------------------- ids and text

def make_id(prefix: str, *parts: str) -> str:
    """A short stable id from the parts that identify a record (normally its source URL)."""
    h = hashlib.sha1("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{h}"


_WS = re.compile(r"\s+")


def clean(text, limit: int | None = None) -> str:
    """Collapse whitespace, strip, and cut at a word boundary with an ellipsis if too long."""
    if text is None:
        return ""
    s = _WS.sub(" ", str(text)).strip()
    if limit and len(s) > limit:
        s = s[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return s


_TITLES = re.compile(
    r"^(the\s+)?(rt\.?\s+hon\.?|right\s+honourable|hon\.?|sir|dame|lord|lady|baroness|baron|dr\.?|mr\.?|mrs\.?|ms\.?|miss|"
    r"sen\.?|senator|rep\.?|representative|gov\.?|governor|president|vice\s+president|prime\s+minister|"
    r"congressman|congresswoman|speaker|mayor|secretary|chancellor|u\.?s\.?)\s+",
    re.I,
)
_PEER = re.compile(r"\b(lord|baron|lady|baroness)\s+\S+\s*$", re.I)
_SUFFIX = re.compile(r",?\s+(jr\.?|sr\.?|ii|iii|iv|mp|msp|ms|mla|kc|qc|cbe|obe|mbe|phd|md)\.?$", re.I)


_GEN = re.compile(r",?\s+(jr|sr|junior|senior|ii|iii|iv)\.?\s*$", re.I)
_GEN_SAME = {"junior": "jr", "senior": "sr"}
_TAIL = re.compile(r",?\s+(mp|msp|ms|mla|kc|qc|cbe|obe|mbe|phd|md)\.?\s*$", re.I)


def gen_suffix(name: str) -> str:
    """"jr", "sr", "ii", "iii" or "iv" when the name ends with one, else "".

    name_key() drops these so that "Robert F. Kennedy Jr." and "Robert F. Kennedy, Jr" compare equal.
    The linker reads them back with this, because a son is not his father: "Donald Trump Jr." must
    never be tied to "Donald Trump".
    """
    s = re.sub(r"\([^)]*\)", " ", name or "").strip()
    prev = None
    while prev != s:                      # honours and letters after the name can follow the suffix
        prev = s
        s = _TAIL.sub("", s).strip()
    m = _GEN.search(s)
    if not m:
        return ""
    g = m[1].lower()
    return _GEN_SAME.get(g, g)


def name_key(name: str) -> str:
    """A comparison key for a person's name: no accents, titles, suffixes, punctuation or case."""
    s = unicodedata.normalize("NFKD", name or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("’", "'").replace("‘", "'")
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r'"[^"]*"', " ", s)
    original = s.strip()
    prev = None
    while prev != s:
        prev = s
        s = _TITLES.sub("", s.strip())
        s = _SUFFIX.sub("", s.strip())
    s = re.sub(r"[^a-zA-Z' -]", " ", s).lower().replace("'", "")
    s = _WS.sub(" ", s.replace("-", " ")).strip()
    # A peer is known by title and one name ("Lord Frost"). Stripping the title would leave a bare
    # surname, which never links, so for peers the title stays as part of the name.
    m = _PEER.search(original)
    if m and len(s.split()) == 1:
        s = f"{'lord' if m[1].lower() in ('lord', 'baron') else 'baroness'} {s}"
    return s


_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def iso_date(value) -> str:
    """Return YYYY-MM-DD from an ISO-like string or a datetime, or '' if it is not a real date."""
    if not value:
        return ""
    if isinstance(value, (dt.date, dt.datetime)):
        return value.strftime("%Y-%m-%d")
    m = _DATE.match(str(value).strip())
    if not m:
        return ""
    try:
        dt.date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return ""
    return f"{m[1]}-{m[2]}-{m[3]}"


def day_or_month(value) -> str:
    """A full date when the value is one, "YYYY-MM" when it names only a real month, else "".

    Some fact-checks can be dated to the month and no closer (see address_date). They keep the month as it
    is: a day is never made up. "2020-10" sorts before every day of October 2020, so lists, year files and
    comparisons treat it as the start of that month without anything having to say so.
    """
    s = value.strip() if isinstance(value, str) else value
    if isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}", s):
        return s if iso_date(f"{s}-01") else ""
    return iso_date(s)


# Two fact-checkers print the date of publication in the address of every check, and what it looks like there.
_ADDRESS_DATES = {
    "factcheck.org": re.compile(r"^/(\d{4})/(\d{2})/[^/]"),                        # /2021/10/title/: the month only
    "washingtonpost.com": re.compile(r"/(\d{4})/(\d{2})/(\d{2})/[^/]"),            # /politics/2021/07/16/title/: the day
}


def _on_site(url, sites) -> tuple[str, str]:
    """(site, path) when a web address is on one of these sites or a subdomain of it, else ("", "")."""
    try:
        u = urllib.parse.urlsplit(url if isinstance(url, str) else "")
    except ValueError:
        return "", ""
    host = (u.hostname or "").lower().rstrip(".")
    site = next((s for s in sites if host == s or host.endswith("." + s)), "")
    return site, u.path if site else ""


def address_date(url) -> str:
    """The date of publication a fact-check's own web address gives: "2021-07-16", or "2021-10" when the address
    names only the month, or "" when it gives none. Never more exact than the address is."""
    site, path = _on_site(url, _ADDRESS_DATES)
    hit = _ADDRESS_DATES[site].search(path) if site else None
    found = day_or_month("-".join(hit.groups())) if hit else ""
    tomorrow = (dt.datetime.now(dt.timezone.utc).date() + dt.timedelta(days=1)).isoformat()
    return found if found <= tomorrow else ""


def is_translation(url) -> bool:
    """True for FactCheck.org's Spanish pages (factcheck.org/es/...), each a translation of one of its English checks.

    Storing both would count one finding twice, so only the English check is kept.
    """
    site, path = _on_site(url, ("factcheck.org",))
    return bool(site) and path.lower().startswith("/es/")


_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def http_url(value) -> str:
    """Only http(s) URLs are ever stored, and only ones every program reads the same way.

    A backslash, a control character or anything odd in the host is refused: browsers treat "\\" as
    "/", so "https://evil.example\\.gov.uk/" would pass a check on the host's ending and open evil.example.
    """
    s = (value or "").strip() if isinstance(value, str) else ""
    if not re.match(r"^https?://[^\s<>\"\\]+$", s, re.I) or any(ord(c) < 32 or ord(c) == 127 for c in s):
        return ""
    rest = s.split("://", 1)[1]
    authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
    authority = authority.rsplit("@", 1)[-1]              # the part after any user name is the host a browser opens
    host = authority.rsplit(":", 1)[0] if re.search(r":\d*$", authority) else authority
    return s if _HOST.match(host.lower()) else ""


# ---------------------------------------------------------------- files

def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data, pretty: bool = False) -> None:
    """Write atomically. Compact by default; keys keep the order the caller gave them."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=1 if pretty else None, separators=None if pretty else (",", ":"))
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    tmp.replace(path)


def withdrawn(config: Path | None = None) -> dict[str, str]:
    """Records taken off the site by hand, with the reason: {id: reason} from config/withdrawn.yml."""
    import yaml
    f = Path(config or CONFIG) / "withdrawn.yml"
    data = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
    return {str(k): str(v or "") for k, v in data.items()} if isinstance(data, dict) else {}


def read_jsonl(path: Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def write_jsonl(path: Path, rows: list[dict]) -> None:
    """One record per line, so git shows exactly which records changed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    tmp.replace(path)


# ---------------------------------------------------------------- polite HTTP

class Blocked(Exception):
    """The site's robots.txt does not allow this path. The fetcher stops; it does not work around it."""


class Look(NamedTuple):
    """What one look at a page brought back (Http.look)."""
    status: int       # the HTTP status of the last page reached
    url: str          # its address, after any redirects
    type: str         # its Content-Type, as sent
    body: bytes       # at most the limit that was asked for
    cut: bool         # True when there was more than that, so `body` is only the start


class Http:
    """A small client that behaves: it identifies itself, obeys robots.txt and waits between requests."""

    def __init__(self, min_delay: float = 1.0, timeout: int = 40, budget: int = 4000):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": user_agent(), "Accept-Language": "en-GB,en;q=0.8"})
        self.min_delay = min_delay
        self.timeout = timeout
        self.budget = budget          # hard cap on requests in one run, per client
        self.count = 0
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._delay: dict[str, float] = {}

    def _robot(self, host: str, scheme: str):
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.s.get(f"{scheme}://{host}/robots.txt", timeout=self.timeout)
                if r.status_code == 200:
                    rp.parse(r.text.splitlines())
                    d = rp.crawl_delay(user_agent()) or rp.crawl_delay("*")
                    if d:
                        self._delay[host] = min(float(d), 30.0)
                elif r.status_code in (401, 403):
                    rp.parse(["User-agent: *", "Disallow: /"])   # refused outright: treat as "no"
                else:
                    rp.parse([])                                  # no robots.txt: nothing is disallowed
                self._robots[host] = rp
            except requests.RequestException:
                self._robots[host] = None                         # unreachable: let the real request fail
        return self._robots[host]

    def allowed(self, url: str) -> bool:
        u = urllib.parse.urlsplit(url)
        rp = self._robot(u.netloc, u.scheme)
        return True if rp is None else rp.can_fetch(user_agent(), url)

    def get(self, url: str, *, params=None, headers=None, robots: bool = True, tries: int = 3) -> requests.Response:
        """GET with retries. `robots=False` is only for documented public APIs, never for web pages."""
        full = requests.Request("GET", url, params=params).prepare().url
        u = urllib.parse.urlsplit(full)
        if robots and not self.allowed(full):
            raise Blocked(f"robots.txt disallows {u.netloc}{u.path}")
        last_err: Exception | None = None
        for attempt in range(tries):
            if self.count >= self.budget:
                raise RuntimeError(f"request budget of {self.budget} used up")
            self._turn(u.netloc)
            try:
                r = self.s.get(full, headers=headers, timeout=self.timeout)
            except requests.RequestException as e:
                last_err = e
                time.sleep(2 ** attempt * 2)
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                retry = r.headers.get("Retry-After", "")
                time.sleep(min(float(retry) if retry.isdigit() else 2 ** attempt * 5, 120))
                last_err = requests.HTTPError(f"{r.status_code} for {u.netloc}{u.path}")
                continue
            r.raise_for_status()
            return r
        raise last_err or RuntimeError(f"failed to fetch {full}")

    def _turn(self, host: str) -> None:
        """Wait until this host may be asked again, and count the request."""
        wait = max(self.min_delay, self._delay.get(host, 0)) - (time.time() - self._last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        self._last[host] = time.time()
        self.count += 1

    def look(self, url: str, *, max_bytes: int = 3_000_000, max_pdf: int = 8_000_000, timeout: int = 25,
             seconds: int = 60, hops: int = 5) -> Look:
        """One look at a page somebody cites: a single GET, no second try, whatever status comes back.

        robots.txt is asked again at every redirect to another site. Reading stops at `max_bytes`
        (`max_pdf` for a PDF) or after `seconds`, so one huge or slow page cannot hold up a run.
        Raises Blocked when robots.txt says no, and requests' own errors when nobody answers.
        """
        started = time.time()
        for _hop in range(hops + 1):
            u = urllib.parse.urlsplit(url)
            if not self.allowed(url):
                raise Blocked(f"robots.txt disallows {u.netloc}{u.path}")
            if self.count >= self.budget:
                raise RuntimeError(f"request budget of {self.budget} used up")
            self._turn(u.netloc)
            r = self.s.get(url, timeout=timeout, stream=True, allow_redirects=False)
            try:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                    onward = http_url(urllib.parse.urljoin(url, r.headers["Location"].strip()))
                    if not onward:
                        return Look(r.status_code, url, "", b"", False)      # it points nowhere a browser would go
                    url = onward
                    continue
                kind = r.headers.get("Content-Type") or ""
                body, limit = bytearray(), max_pdf if "pdf" in kind.lower() else max_bytes
                for part in r.iter_content(65536):
                    if not body and part[:5] == b"%PDF-":
                        limit = max_pdf                                     # a PDF sent under another name
                    body += part
                    if len(body) > limit or time.time() - started > seconds:
                        return Look(r.status_code, url, kind, bytes(body[:limit]), True)
                return Look(r.status_code, url, kind, bytes(body), False)
            finally:
                r.close()
        raise requests.TooManyRedirects(f"more than {hops} redirects from {urllib.parse.urlsplit(url).netloc}")

    def json(self, url: str, **kw):
        return self.get(url, **kw).json()

    def text(self, url: str, **kw) -> str:
        r = self.get(url, **kw)
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding or "utf-8"
        return r.text


def redact(text: str) -> str:
    """Keys travel in query strings for some APIs. Never let one reach a log or the run report."""
    return re.sub(r"(?i)\b(key|api_key|apikey|token|access_token|userid|registrationkey)=[^&\s'\"]+", r"\1=***", text or "")


# ---------------------------------------------------------------- run report

class Report:
    """What each source did this run. Written to docs/data/status.json and shown on the site.

    A source that fails keeps the data it had: the report says when it last worked.
    """

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else DOCS_DATA / "status.json"
        prev = read_json(self.path, {}) or {}
        self.sources: dict[str, dict] = prev.get("sources", {})

    def run(self, name: str, fn, *args, **kw):
        """Run one source on its own. Any error is recorded and the pipeline carries on."""
        entry = self.sources.get(name, {})
        started = now_iso()
        try:
            result = fn(*args, **kw)
            info = result if isinstance(result, dict) else {"records": result if isinstance(result, int) else None}
            entry.update({"ok": True, "ran": started, "last_success": started, "error": "", **info})
            print(f"[ok]   {name}: {json.dumps(info, default=str)}", flush=True)
        except Blocked as e:
            entry.update({"ok": False, "ran": started, "error": f"Not fetched: {e}", "blocked": True})
            print(f"[skip] {name}: {e}", flush=True)
        except Exception as e:  # noqa: BLE001 - one source must never take the others down
            msg = redact(f"{type(e).__name__}: {e}")[:400]
            entry.update({"ok": False, "ran": started, "error": msg})
            print(f"[FAIL] {name}: {msg}\n{redact(traceback.format_exc())}", flush=True)
        self.sources[name] = entry
        self.save()
        return entry

    def skip(self, name: str, why: str):
        entry = self.sources.get(name, {})
        entry.update({"ok": False, "ran": now_iso(), "error": why, "skipped": True})
        self.sources[name] = entry
        print(f"[skip] {name}: {why}", flush=True)
        self.save()

    def save(self):
        write_json(self.path, {"generated": now_iso(), "sources": dict(sorted(self.sources.items()))}, pretty=True)

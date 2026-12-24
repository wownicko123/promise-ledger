#!/usr/bin/env python3
"""Prepare queued interviews for checking: transcript in, numbered statements with candidate evidence out.

    python pipeline/interviews.py [--ledger ledger] [--queue pipeline/config/interviews.yml]

For each entry in the queue that has no work file yet (or whose transcript or entry changed):

  1. read the transcript: a file in this repository, or an https page the entry names;
  2. split it into speaker turns and then into statements of one to three sentences, at most 400
     characters, keeping only what the listed speakers said. Interviewers' questions are not
     statements to check; the question before an answer is kept as `context` for the reader;
  3. attach the stored fact-checks closest in wording (match.py) and the official series whose
     names appear in statements that carry a figure (figures.py);
  4. write ledger/ai/work/interviews/<id>.json for the AI pass and ledger/transcripts/<id>.json
     (the bare statement list) for ai_apply.py to merge findings into.

Only entries marked `licence: open` (an official transcript under an open licence) are prepared.
This repository is public, and a prepared transcript is stored in it whole, so anything else, a
broadcast interview above all, waits: the run report says "needs a transcript under an open
licence" and not a word of it is written anywhere.

Nothing here judges anything. It never fetches an address the queue entry did not give, never
anything but https (redirects included), and never against a site's robots.txt. Whatever cannot
be read is reported as "needs a transcript" in the run report and the run moves on.

Speech-to-text from audio is NOT built yet: see transcribe_audio() below.
"""
from __future__ import annotations

import argparse
import hashlib
import html.parser
import ipaddress
import json
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

import ai_queue  # noqa: E402
import common  # noqa: E402
import figures  # noqa: E402
from common import clean, http_url, iso_date, name_key, read_json, read_jsonl, write_json  # noqa: E402

STATEMENT_LIMIT = 400        # characters: the same limit DATA.md and validate.py put on a published statement
CONTEXT_LIMIT = 300
SOFT_LENGTH = 200            # a statement this long is closed at the next sentence unless that sentence leans on it
MAX_BYTES = 5_000_000        # a transcript bigger than this is not a transcript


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


def fetch_https(url: str, http=None) -> str:
    """One page, only over https, only from a named public host, only if robots.txt allows it."""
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
        r = http.get(url)
        final = str(getattr(r, "url", url) or url)
        # a redirect must not lead where the entry could not have pointed: still https, still allowed by robots.txt
        if final != url and (not final.startswith("https://") or not http.allowed(final)):
            raise NeedsTranscript("the address redirects to a page that may not be fetched")
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding or "utf-8"
        text = r.text
    except NeedsTranscript:
        raise
    except common.Blocked as e:
        raise NeedsTranscript(f"not fetched: {e}") from e
    except Exception as e:  # noqa: BLE001
        raise NeedsTranscript(f"could not be fetched ({type(e).__name__})") from e
    if len(text) > MAX_BYTES:
        raise NeedsTranscript("the page is too large to be a transcript")
    return text


def read_repo_file(path: str) -> str:
    full = (common.ROOT / path).resolve()
    if not full.is_relative_to(common.ROOT.resolve()) or not full.is_file():      # no reading outside the repository
        raise NeedsTranscript(f"transcript file {path!r} is not in the repository")
    if full.stat().st_size > MAX_BYTES:
        raise NeedsTranscript("the transcript file is too large")
    return full.read_text(encoding="utf-8-sig", errors="replace")


# ---------------------------------------------------------------- formats -> cues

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


# ---------------------------------------------------------------- cues and lines -> turns

_STAMP = r"(?:\d{1,2}:)?\d{1,2}:\d{2}"
_LABEL = re.compile(rf"^\s*(?:[\[(]?(?P<a>{_STAMP})[\])]?\s+)?(?P<label>[^:\n]{{1,80}}?)\s*(?:[\[(](?P<b>{_STAMP})[\])])?\s*:(?:\s+(?P<rest>.*))?$")
_STAGE = re.compile(r"\s*[\[(]\s*(?:applause|laughter|laughs|inaudible|crosstalk|cross-talk|music|cheers|cheering|pause|silence|booing|interruption)[^\])]*[\])]", re.I)
_CONNECTORS = {"of", "the", "for", "and", "de", "van", "von", "da", "di", "la", "le", "del", "der", "bin", "al", "to"}
# Openers that end in a colon but are the same person carrying on ("Look: we did it").
_DISCOURSE = {"look", "listen", "well", "so", "now", "remember", "first", "second", "third", "firstly", "secondly", "finally",
              "yes", "no", "ok", "okay", "right", "again", "but", "and", "because", "also", "one", "two", "three"}
# Labels for things nobody in the room said.
_NOTES = {"note", "notes", "editor's note", "editors note", "source", "update", "correction", "transcript", "disclaimer", "caption",
          "photo", "video", "watch", "read more", "related", "ends", "published", "location", "delivered on", "date"}
NOTE = "\x00note"


def label_of(text: str) -> str | None:
    """How a line names its speaker ("THE PRESIDENT", "Keir Starmer", "Q"), NOTE for an editor's note, or None.

    Deliberately generous: anything that looks like a name before a colon starts a new turn. A false
    alarm only loses a sentence from the record; a missed label would put one person's words in
    another's mouth.
    """
    label = re.sub(r"\s*\([^)]*\)", "", text).strip()
    low = label.lower().strip(". ")
    if low in _NOTES:
        return NOTE
    words = label.split()
    if not words or len(words) > 7 or low in _DISCOURSE or re.search(r"[^A-Za-zÀ-ÿ.'’,&\- ]", label):
        return None
    if all(w[:1].isupper() or w.lower() in _CONNECTORS for w in words) and (words[0][:1].isupper()):
        return label
    return label if low in ("q", "a", "interviewer", "presenter", "host", "reporter", "moderator", "question", "answer") else None


def text_turns(raw: str) -> list[dict]:
    """Turns of a plain-text transcript: [{label, pieces: [(t, text)]}]. `label` is "" before any speaker is named."""
    turns: list[dict] = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = _STAGE.sub(" ", line).strip()
        if not line:
            continue
        m = _LABEL.match(line)
        label = label_of(m["label"]) if m else None
        if label is not None:
            stamp = m["a"] or m["b"]
            turns.append({"label": label, "pieces": [(_seconds(stamp) if stamp else None, m["rest"] or "")]})
            continue
        stamp = re.match(rf"^[\[(]?({_STAMP})[\])]?\s*(.*)$", line)
        t, line = (_seconds(stamp[1]), stamp[2]) if stamp else (None, line)
        if not turns:
            turns.append({"label": "", "pieces": []})
        turns[-1]["pieces"].append((t, line))
    return turns


def cue_turns(cues: list[dict]) -> list[dict]:
    """Turns from caption cues. A cue names its speaker with a voice tag, a "NAME:" prefix, or not at all."""
    turns: list[dict] = []
    last_line = None
    for cue in cues:
        for line in _STAGE.sub(" ", cue.get("text") or "").split("\n"):
            line = " ".join(line.split())
            change = line.startswith(">>") or line.startswith("- ")
            line = line.lstrip(">- ").strip()
            label = cue.get("speaker") or None
            m = _LABEL.match(line)
            if m and label_of(m["label"]) is not None:
                label, line = label_of(m["label"]), m["rest"] or ""
            if not line or line == last_line:          # rolling captions repeat the line before
                continue
            last_line = line
            if label is not None and (not turns or turns[-1]["label"] != label):
                turns.append({"label": label, "pieces": []})
            elif label is None and (not turns or (change and line)):
                # an unnamed change of speaker (">>"): a new turn by nobody we can name
                turns.append({"label": "" if not turns or not turns[-1]["label"] else "?", "pieces": []})
            turns[-1]["pieces"].append((cue.get("t"), line))
    return turns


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


def resolve(label: str, speakers: list[str], labels: dict[str, str]) -> str:
    """The listed speaker a transcript label means, or "" if it is nobody on the list.

    The entry's own `labels` map decides first. Otherwise the whole name must match (titles and
    case aside), or the label must be the surname of exactly one listed speaker. Initials and job
    titles are never guessed at: "PM" could be the Prime Minister or the presenter.
    """
    low = " ".join(label.lower().rstrip(":").split())
    for k, v in labels.items():
        if " ".join(str(k).lower().rstrip(":").split()) == low:
            return v if v in speakers else ""
    key = name_key(label)
    if not key:
        return ""
    for s in speakers:
        if name_key(s) == key:
            return s
    surname = [s for s in speakers if name_key(s).split()[-1:] == [key]]
    return surname[0] if len(surname) == 1 else ""


def statements_from(turns: list[dict], speakers: list[str], labels: dict[str, str], sole_speaker: bool) -> tuple[list[dict], list[str]]:
    """Numbered statements by the listed speakers, and the labels in the transcript that matched nobody."""
    turns = [t for t in turns if t["label"] != NOTE]
    labelled = any(t["label"] not in ("", "?") for t in turns)
    out, unknown, question = [], [], ""
    for turn in turns:
        text, marks = "", []
        for t, piece in turn["pieces"]:
            piece = " ".join((piece or "").split())
            if not piece:
                continue
            text += (" " if text else "")
            marks.append((len(text), t))
            text += piece
        if not text:
            continue
        if labelled:
            who = resolve(turn["label"], speakers, labels) if turn["label"] not in ("", "?") else ""
            if not who:
                if turn["label"] not in ("", "?") and turn["label"] not in unknown:
                    unknown.append(turn["label"])
                question = text                        # somebody else speaking: context for the next answer, not a statement
                continue
        else:
            # No names in the transcript at all. The words are only pinned on someone when the entry says
            # the whole thing is one listed person speaking; otherwise they stay unattributed.
            who = speakers[0] if sole_speaker and len(speakers) == 1 else ""
        first = True
        for a, b in group(text):
            st = {"i": len(out)}
            t = next((tm for off, tm in reversed(marks) if off <= a and tm is not None), None)
            if t is not None:
                st["t"] = t
            st.update({"speaker": who, "text": text[a:b].strip()})
            if first and question:
                st["context"] = question if len(question) <= CONTEXT_LIMIT else "…" + question[-(CONTEXT_LIMIT - 1):].split(" ", 1)[-1]
            first = False
            out.append(st)
        question = ""
    return out, unknown


def parse(raw: str, fmt: str, speakers: list[str], labels: dict | None = None, sole_speaker: bool = False) -> tuple[list[dict], list[str]]:
    """Transcript text in any supported format -> (statements, unmatched labels)."""
    if fmt in ("vtt", "srt"):
        turns = cue_turns(caption_cues(raw, fmt))
    elif fmt == "json":
        turns = cue_turns(json_cues(raw))
    else:
        turns = text_turns(html_to_text(raw) if fmt == "html" else raw)
    return statements_from(turns, speakers, labels or {}, sole_speaker)


# ---------------------------------------------------------------- one entry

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
    return ""


def load_transcript(e: dict, http=None) -> tuple[str, str]:
    """(raw text, format) for an entry, or NeedsTranscript."""
    src = e.get("transcript")
    if isinstance(src, str) and src.strip():
        src = src.strip()
        if re.match(r"^[a-z][a-z0-9+.-]*://", src, re.I):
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
    """The roster, read only if an interview needs preparing: who the speakers are, and which country."""

    def __init__(self, ledger: Path):
        from link import Linker
        people = [p for f in sorted((ledger / "people").glob("*.jsonl")) for p in read_jsonl(f)]
        self.country = {p["id"]: p.get("country", "") for p in people}
        self.linker = Linker(people)

    def find(self, name: str, country: str, date: str) -> str | None:
        if country:
            return self.linker.match(name, country, "", date)
        found = {self.linker.match(name, c, "", date) for c in ("US", "UK")} - {None}
        return found.pop() if len(found) == 1 else None      # two different people, one in each country: do not guess


def prepare(ledger: Path = common.LEDGER, queue: Path | None = None, config: Path = common.CONFIG, http=None) -> dict:
    ledger = Path(ledger)
    queue = Path(queue) if queue else common.CONFIG / "interviews.yml"
    entries = (yaml.safe_load(queue.read_text(encoding="utf-8")) if queue.exists() else None) or []
    if not isinstance(entries, list):
        raise ValueError(f"{queue} must be a list of interviews")
    ai = (yaml.safe_load((Path(config) / "ai.yml").read_text(encoding="utf-8")) if (Path(config) / "ai.yml").exists() else None) or {}
    floor, k = float(ai.get("similarity_floor", 0.72)), int(ai.get("candidates_per_statement", 5))
    info = {"queued": len(entries), "prepared": 0, "unchanged": 0, "waiting": [], "needs_transcript": [], "problems": []}
    people = series = None
    for e in entries:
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
        old = read_json(work_path) or {}
        entry_sha = _sha({key: e.get(key) for key in ("title", "date", "outlet", "url", "speakers", "licence", "transcript", "format",
                                                         "country", "labels", "sole_speaker")})
        src = str(e.get("transcript") or "")
        in_repo = bool(src) and not re.match(r"^[a-z][a-z0-9+.-]*://", src, re.I)
        # A page already fetched is not fetched again every day; a file in the repository is cheap to re-read.
        if old and (old.get("source") or {}).get("entry") == entry_sha and not in_repo:
            info["unchanged"] += 1
            continue
        try:
            raw, fmt = load_transcript(e, http)
        except NeedsTranscript as err:
            info["needs_transcript"].append(f"{name} ({iid}): needs a transcript: {err}")
            continue
        raw_sha = hashlib.sha1(raw.encode("utf-8")).hexdigest()
        if old and (old.get("source") or {}) == {"entry": entry_sha, "transcript": raw_sha}:
            info["unchanged"] += 1
            continue
        speakers = [clean(s) for s in e["speakers"]]
        try:
            statements, unknown = parse(raw, fmt, speakers, e.get("labels") if isinstance(e.get("labels"), dict) else {}, bool(e.get("sole_speaker")))
        except Exception as err:  # noqa: BLE001 - one unreadable transcript must not stop the others
            info["problems"].append(f"{name} ({iid}): the transcript could not be read as {fmt} ({type(err).__name__})")
            continue
        if not statements:
            hint = f" The transcript names: {', '.join(unknown[:8])}. Add `labels:` to the entry to say who they are." if unknown else ""
            info["problems"].append(f"{name} ({iid}): no statements by the listed speakers were found.{hint}")
            continue

        people = people or People(ledger)
        date = iso_date(e["date"])
        country = e.get("country") or ""
        ids = {s: people.find(s, country, date) for s in speakers}
        if not country:
            found = {people.country.get(pid) for pid in ids.values() if pid}
            country = found.pop() if len(found) == 1 else ""
        series = figures.load_series(ledger) if series is None else series
        try:
            if (ledger / "search" / "index.json").exists():
                import match                           # numpy and the model are only needed from here on
                cands = match.candidates([s["text"] for s in statements], k=k, floor=floor, ledger=ledger)
            else:
                cands = [[] for _ in statements]
                if "no search index yet: statements were prepared without candidate fact-checks" not in info["problems"]:
                    info["problems"].append("no search index yet: statements were prepared without candidate fact-checks")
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
                "licence": e["licence"], "country": country, "digest": digest,
                "source": {"entry": entry_sha, "transcript": raw_sha},
                "speakers": [{"name": s, "person_id": ids[s]} for s in speakers], "statements": statements}
        write_json(ledger / "transcripts" / f"{iid}.json", {"id": iid, "digest": digest, "source_url": e["url"],
                                                              "licence": e["licence"], "statements": bare})
        write_json(work_path, work)
        info["prepared"] += 1
        if unknown:
            info["problems"].append(f"{name} ({iid}): prepared, but these transcript labels matched no listed speaker and were treated as "
                                    f"other people: {', '.join(unknown[:8])}")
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

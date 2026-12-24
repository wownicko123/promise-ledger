#!/usr/bin/env python3
"""Find commitments in official documents, by code, for the AI pass to choose from.

    python pipeline/documents.py [--ledger ledger] [--minutes 20] [--only TEXT]

Runs daily in GitHub Actions, after register.py and after ai_apply.py (which must see the work file the inbox
was written from) and before build.py. For every document in config/documents.yml:

  1. read it (reading.py: politely, robots.txt applies, one copy a week kept under pipeline/cache/);
  2. keep only the maker's own words: not the audience's, not another person quoted in a press release, and
     in a legislature's journal only the leader's address;
  3. pick the sentences that commit the maker to something ("we will", "my government will", "a Bill will be
     introduced"), leaving out thanks, questions, sentiments, anything that hangs on what others do, and mere
     proposals ("I am proposing", "my budget includes $..."): those are kept the moment they are spoken;
  4. rank them by how testable they are (a figure, a date, a named law or body, a concrete verb) and take the
     best, spread over the whole document.

The result is ledger/ai/work/documents.json: short quotations with an id each, never the text. The AI pass picks
from it and ai_apply.py checks every pick against the document again. What was already dealt with (in the
register, or in ledger/ai/considered.jsonl) is not offered again.

Which quotation is a promise worth recording is a judgement, and this file does not make it: it only finds
sentences that could be one. It must never offer words that are not the document's, or not the maker's.

Fails soft: a document that cannot be read keeps the candidates it had, and the run report says why.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

import ai_queue  # noqa: E402
import common  # noqa: E402
import figures  # noqa: E402
import reading  # noqa: E402
import schema  # noqa: E402
from common import clean, http_url, iso_date, make_id, read_json, read_jsonl, write_json  # noqa: E402
from reading import DOUBT, Block, Doc, quote_words  # noqa: E402

SOURCE = "official documents"             # the name in the run report
CAPS = {"open": 60, "party": 30}          # candidates per document, if config/ai.yml does not say
MIN_QUOTE, MAX_QUOTE = 12, 400            # the same limits Apply puts on a quote
WHERE_LIMIT = 60
SHORT_TEXT = 5000                         # characters: under this, an "address" is probably a press summary of it
UK_AREAS = set(ai_queue.UK_NATIONS)


# ---------------------------------------------------------------- the list of documents

def load(config: Path = common.CONFIG) -> list[dict]:
    try:
        raw = yaml.safe_load((Path(config) / "documents.yml").read_text(encoding="utf-8"))
    except OSError:
        return []
    raw = raw.get("documents") if isinstance(raw, dict) else raw
    return [e for e in raw or [] if isinstance(e, dict) and e.get("url")]


def load_governments(config: Path = common.CONFIG) -> dict[str, dict]:
    try:
        raw = yaml.safe_load((Path(config) / "governments.yml").read_text(encoding="utf-8")) or []
    except (OSError, yaml.YAMLError):
        return {}
    raw = raw.get("governments") if isinstance(raw, dict) else raw
    return {str(g["key"]): g for g in raw or [] if isinstance(g, dict) and g.get("key")}


def made_on(date) -> tuple[str, str]:
    """A document's date as a promise may carry it: (YYYY-MM-DD, note).

    A promise needs a whole date. For a document of which only the month or the year is known, the first
    day of that period stands in, and the note says so wherever the promise is shown.
    """
    s = str(date if date is not None else "").strip()
    if iso_date(s):
        return iso_date(s), ""
    m = re.fullmatch(r"(\d{4})(?:-(0[1-9]|1[0-2]))?", s)
    if not m:
        return "", ""
    if m[2]:
        return f"{s}-01", f"only the month is known, {reading.MONTHS[int(m[2]) - 1]} {m[1]}: its first day stands for it"
    return f"{s}-01-01", f"only the year is known, {s}: its first day stands for it"


def maker(entry: dict, governments: dict[str, dict]) -> tuple[dict, str]:
    """Who made what a document promises, taken from config/documents.yml and never from a model: (fields, "") or ({}, why not).

    A national document names a government (`gov`). A state, devolved or local one names a `level`, an `area`
    and an `office`; its promises then stand under "Governor of Texas, Greg Abbott" and under no national government.
    """
    problem = ("config/documents.yml does not give this document a `made_by`, a country, and either a government of that country "
               "or a `level`, an `area` and an `office`")
    who, country = clean(entry.get("made_by")), entry.get("country")
    if not who or country not in schema.COUNTRIES:
        return {}, problem
    day, note = made_on(entry.get("date"))
    out = {"made_by": who, "country": country, "made_on": day, "date_note": note, "title": clean(entry.get("title")),
           "party": str(entry.get("party") or "")}
    gov = entry.get("gov")
    key = gov if isinstance(gov, str) else (gov or [""])[0]
    if key:
        g = governments.get(key)
        if not g or g.get("country") != country:
            return {}, problem
        return {**out, "gov": key, "level": "national", "area": "", "office": "", "government": "",
                "party": out["party"] or str(g.get("party") or "")}, ""
    level, area, office = entry.get("level"), str(entry.get("area") or ""), clean(entry.get("office"))
    known = area in UK_AREAS if country == "UK" else bool(re.fullmatch(r"[A-Z]{2}", area))
    if level not in ("state", "devolved", "local") or not known or not office:
        return {}, problem
    return {**out, "gov": "", "level": level, "area": area, "office": office,
            "government": office if office == who else f"{office}, {who}"}, ""


def owner(rec: dict) -> str:
    """Whose promises a document's or a promise's belong with: its national government, or its state or nation."""
    return str(rec.get("gov") or "") or "-".join(str(rec.get(k) or "") for k in ("country", "area"))


# ---------------------------------------------------------------- the maker's own words

_PARTY_NAMES = {"Lab": r"labour", "Con": r"(?:the\s+)?conservatives?(?:\s+party)?", "R": r"(?:the\s+)?republicans?(?:\s+party)?",
                "D": r"(?:the\s+)?democrats?(?:ic\s+party)?", "LD": r"(?:the\s+)?liberal\s+democrats?", "SNP": r"(?:the\s+)?snp",
                "PC": r"plaid(?:\s+cymru)?", "Grn": r"(?:the\s+)?greens?(?:\s+party)?", "Ref": r"reform(?:\s+uk)?"}
_ANY_PARTY = "|".join(["labour", "conservative", "tory", "republican", "democrat(?:ic)?", "liberal democrat", "snp", "plaid", "green", "reform"])
# A shout from the floor, a speaker's label ("The President.", "GOVERNOR KELLY:", "Representative Jane Roe."), and a name in capitals.
_FLOOR = re.compile(r"^(?:(?:audience(?:\s+members?)?|participants?)\s*[:.]|(?:members?|crowd|voices?|protesters?|unidentified\s+\w+)\s*:)\s", re.I)
_ROLE = (r"(?:(?i:the\s+)?(?i:vice\s+president|president(?:\s+pro\s+tem\w*)?|governor|gov\.|lt\.?\s+gov(?:ernor|\.)|lieutenant\s+governor|speaker|senator|sen\.|"
         r"representative|rep\.|delegate|congress(?:man|woman)|clerk|secretary|chair(?:man|woman)?|mayor|first\s+minister|prime\s+minister|moderator|interviewer|reporter|"
         r"questioner|question|presiding\s+officer|mr\.|mrs\.|ms\.|dr\.))")
_LABEL = re.compile(rf"^(?P<who>{_ROLE}(?:\s+[A-Z][\w.'’-]*){{0,4}}|Q\d*)\s*(?:\([^)]{{0,60}}\)\s*)?:\s+(?=\S)|"
                    rf"^(?P<who2>The\s+(?:Vice\s+)?President|The\s+Governor|The\s+(?:Prime|First)\s+Minister|(?:Representative|Senator|Speaker|Delegate)(?:\s+[A-Z][\w.'’-]*){{1,4}}?|Q)\.\s+(?=[A-Z“\"(\[])")
_CAPS_LABEL = re.compile(r"^(?P<who>[A-Z][A-Z.'’ -]{2,40}[A-Z.])\s*(?:\([^)]{0,60}\)\s*)?:\s+(?=\S)")
_SAID = r"(?:said|says|added|adds|commented|stated|noted|explained|remarked|continued|told|wrote|declared|announced)"
_LEAD_IN = re.compile(rf"(?P<who>[^.;”\"]{{2,170}}?)\b{_SAID}\b[^.;:”\"]{{0,60}}:\s*$")                                          # "Jane Roe, chief executive of X, said:"
_BEFORE = re.compile(rf"(?:^|[.;”\"]\s*)(?P<who>[^.;”\"]{{1,170}}?)\b{_SAID}\b[^.;”\"]{{0,60}}[,:]?\s*$")                            # Jane Roe said, “...
_CREDIT = re.compile(rf"^[”\"]\s*,?\s*(?:{_SAID}\s+(?P<a>[^.;”\"]{{2,170}})|(?P<b>[^.;”\"]{{1,170}}?)\s+{_SAID}\b)")                  # ...,” said Jane Roe
_OPEN, _SHUT = "“", "”"


class Voice:
    """Tells the maker's own words from everybody else's.

    A document belongs to one maker, but a transcript holds the audience's shouts, a press release quotes a
    charity or a company, and a legislature's journal prints other people's speeches. None of that may be
    put down as the maker's promise.
    """

    def __init__(self, who: dict, governments: dict[str, dict]):
        leader = clean((governments.get(who.get("gov") or "") or {}).get("leader"))
        names = [who["made_by"], leader if re.search(r"(?i)office|house|government", who["made_by"]) else ""]
        self.surnames = {n.split()[-1].casefold() for n in names if len(n.split()) >= 2 and not re.search(r"(?i)office|house|government|party|executive", n.split()[-1])}
        self.offices = {re.sub(r"\s+of\s+.*", "", who["office"]).casefold()} if who.get("office") else set()
        if who.get("gov") and (who["made_by"] == leader or not self.surnames or len(names[1]) > 0):
            self.offices.add("president" if who["country"] == "US" else "prime minister")
        self.offices.discard("")

    def own(self, label: str) -> bool:
        low = " ".join(label.casefold().replace("’", "'").split())
        if re.search(r"\b(?:former|vice|deputy|lieutenant|lt)\b", low):
            return False
        if any(re.search(rf"\b{re.escape(s)}\b", low) for s in self.surnames):
            return True
        return any(re.search(rf"\b{re.escape(o)}\b(?!\s+(?:of|pro)\b)", low) for o in self.offices) and not re.search(
            r"\b(?:secretary|minister for|spokes\w+|chief|director|chair\w*|mayor|senator|representative)\b", low)


def _voices(blocks: list[Block], voice: Voice) -> list[tuple[Block, str]]:
    """The blocks the maker speaks or writes, each with whoever a quotation in it is credited to by the lines above.

    Speakers' labels change whose words follow only in a transcript, that is, where one of the labels is the
    maker's own. Elsewhere "Senator Roe: ..." is one quoted line, and "WATER: We will ..." is a heading.
    """
    def label(text: str) -> re.Match | None:
        return _LABEL.match(text) or (_CAPS_LABEL.match(text) if transcript else None)

    transcript = False
    transcript = any(m and voice.own(_who(m)) for m in (_LABEL.match(b.text) or _CAPS_LABEL.match(b.text) for b in blocks))
    out, own, credit = [], True, ""
    for b in blocks:
        text = b.text
        if _FLOOR.match(text):
            continue                                      # this paragraph only
        m = label(text)
        if m:
            mine = voice.own(_who(m))
            if transcript:
                own = mine
            elif not mine:
                credit = _who(m)
                continue
            cut = m.end()
            text = text[cut:]
            b = b._replace(text=text, pages=tuple((max(0, o - cut), p) for o, p in b.pages))
        if not own:
            continue
        if text.lstrip()[:1] not in (_OPEN, '"'):
            lead = _LEAD_IN.search(text)
            credit = lead["who"] if lead else ""
        out.append((b, credit))
    return out


def _who(m: re.Match) -> str:
    return next(g for g in m.groups() if g)


def _quoted_by(text: str, at: int) -> str | None:
    """Who is speaking at a place in a paragraph: None outside quotation marks, else the credit given there ("" when there is none)."""
    marks = [(m.start(), m[0]) for m in re.finditer(r"[“”\"]", text)]
    depth, opened = 0, -1
    for pos, sign in marks:
        if pos >= at:
            break
        if sign == _OPEN or sign == '"' and depth == 0:
            depth, opened = 1, pos
        else:
            depth = 0
    if not depth:
        return None
    before = _BEFORE.search(text[:opened])
    if before:
        return before["who"].strip(" ,") or "?"
    shut = next((pos for pos, sign in marks if pos >= at and sign in (_SHUT, '"')), -1)
    credit = _CREDIT.match(text[shut:]) if shut >= 0 else None
    return (credit["a"] or credit["b"] or "").strip(" ,") if credit else ""


# ---- a legislature's journal: only the address

_ADDRESS = re.compile(r"\bstate\s+of\s+the\s+(?:state|commonwealth)\b|\bgovernor['’]?s?\s+(?:address|message|remarks|speech)\b|"
                      r"\b(?:address|message|remarks|speech)\s+(?:of|by|from)\s+(?:the\s+)?(?:honorable\s+)?(?:the\s+)?gov(?:ernor|\.)|\bgovernor\b.{0,120}\bas\s+follows\b|"
                      r"\bgovernor\b.{0,40}\bthen\s+addressed\s+the\b", re.I)
_MINUTES = re.compile(r"^(?:on\s+motion|the\s+(?:president|speaker|joint|committee|house|senate|governor\s+(?:retired|was|withdrew|and))|pursuant\s+to|by\s+direction|"
                      r"whereupon|thereupon|at\s+\d|upon\s+motion|motions?\b|reports?\s+of|messages?\s+from|introduction|bills?\b|adjourn|dissolution|call\s+of|roll\s+call|"
                      r"senate\s+(?:bill|resolution|concurrent)|house\s+(?:bill|resolution|concurrent)|[HS]\.?\s?[BR]\.?\s?\d)", re.I)
_FIRST_PERSON = re.compile(r"\b(?:I|we|our|my|us|you|your)\b")


def address_only(blocks: list[Block], voice: Voice) -> list[Block]:
    """The leader's address out of a legislature's journal, or [] when it cannot be told apart from the other business.

    It starts after a line that announces it and names the governor, and ends where the minutes take over again
    (a line of procedure followed by paragraphs in which nobody says "I", "we" or "you").
    """
    speaks = [bool(_FIRST_PERSON.search(b.text)) for b in blocks]
    best: list[Block] = []
    for i, b in enumerate(blocks):
        near = " ".join(x.text for x in blocks[max(0, i - 3):i + 4])
        if not _ADDRESS.search(b.text) or not any(re.search(rf"\b{re.escape(s)}\b", near, re.I) for s in voice.surnames):
            continue
        end = i + 1
        while end < len(blocks):
            ahead = speaks[end:end + 8]
            if _MINUTES.match(blocks[end].text) and sum(ahead) <= len(ahead) * 0.35:
                break
            end += 1
        span = blocks[i + 1:end]
        for j in range(len(span) - 1, -1, -1):            # nothing after the closing words belongs to the address
            if re.search(r"\b(?:god\s+bless|thank\s+you)\b", span[j].text, re.I):
                span = span[:j + 1]
                break
        words = sum(len(x.text.split()) for x in span)
        said = sum(1 for x in span if _FIRST_PERSON.search(x.text))
        if words >= 600 and said >= 0.3 * len(span) and words > sum(len(x.text.split()) for x in best):
            best = span
    return best


# ---------------------------------------------------------------- what counts as a commitment

# Verbs that name something a later reader could check. The model decides; this only orders what it reads first.
_STRONG = set("""build cut hire ban introduce raise repeal open recruit abolish scrap end increase reduce double halve triple treble quadruple extend expand
 launch establish create set invest spend fund provide give guarantee pay legislate pass sign veto require prohibit outlaw restore reinstate replace close shut
 deliver complete start begin publish appoint train freeze cap lower eliminate remove renew upgrade electrify plant insulate deport fire withdraw leave
 renegotiate nationalise nationalize privatise privatize devolve roll plug add offer waive exempt refund forgive cancel bring move transfer allow permit stop halt
 suspend reverse rescind revoke overturn amend enact codify ratify approve award allocate commission construct convert buy purchase sell hold mandate impose levy
 redirect merge finish house seal terminate declassify pardon prosecute criminalise criminalize decriminalise legalise legalize license ration lift slash axe
 make rebuild reopen resettle reform settle clear enrol enroll vaccinate send deploy equip grant subsidise subsidize submit rename dissolve bar""".split())
_MEDIUM = set("""strengthen improve boost protect secure unlock accelerate speed simplify streamline modernise modernize overhaul maintain expand transform tackle
 meet target tighten toughen increase widen broaden enhance bolster adopt implement update review consult develop design put take turn conduct hold work
 enforce crack root digitise digitize combat match keep preserve direct order call ask""".split())
_WEAK = set("""continue support help ensure stand fight strive seek aim look explore consider focus champion back promote encourage celebrate honour honor respect
 listen engage collaborate partner lead drive foster embrace address defend uphold prioritise prioritize recognise recognize pursue press push remain want need
 advocate""".split())
_NOT_A_PROMISE = set("""forget remember see hear say tell talk speak discuss share highlight mention return come go get have be become need face lose miss find know
 learn win succeed prevail overcome rise try hope pray admit agree explain show prove judge do let thank wait rest tolerate accept apologise apologize pretend hide sit
 bow yield waver sleep all each both like love always feel believe understand think read quote repeat conclude never reach give-up watch grow thrive benefit enjoy
 suffer regret stay live die pause note touch dwell spare soon""".split())
# "We will not allow it to happen" and "we will not stop until" are sentiments; "we will not raise" is a promise.
_NOT_WHEN_NEGATED = {"allow", "permit", "stop", "halt", "end", "finish", "start", "begin", "leave", "settle", "shut", "close", "turn", "give", "take", "move", "hold", "meet",
                     "fight", "make", "keep", "stand", "ask", "put", "work", "back", "bring", "set", "lift"}
_ADVERB = (r"(?:(?:also|now|then|therefore|immediately|finally|further|today|tonight|again|instead|always|once|still|even|only|just|first|together|as\s+a\s+\w+|"
           r"\w{3,}ly)\s*,?\s+)*")
_WILL = rf"(?:(?:\s+(?:will|shall):?|['’]ll)(?P<no>\s+(?:not|never))?|\s+won['’]?t(?P<no2>)|(?:\s+(?:are|am|is)|['’](?:re|m))(?P<no3>\s+not)?\s+going\s+to)\s+{_ADVERB}(?:(?:not|never)\s+)?"


def _patterns(who: dict) -> list[tuple[str, re.Pattern]]:
    """The forms a commitment by this maker can take. Another party's "will" is a warning about it, not a promise."""
    own = _PARTY_NAMES.get(who["party"], r"(?!x)x")
    ours = rf"(?:(?:new|next|incoming|uk|british|scottish|welsh|federal|first|whole|current|{own})\s+){{0,3}}"
    body = r"(?:government|administration|ministers|executive|cabinet)"
    vow = r"(?:pledge|promise|commit|vow|guarantee|undertake)"
    thing = (r"(?:legislation|(?:(?:a|an|the|this|two|three|new|draft|further|my)\s+)*(?:[\w’'-]+\s+){0,5}?(?:bills?|measures|proposals|reforms|laws?|regulations|steps|plans?|"
             r"funding|powers?|targets?))")
    brought = (r"(?:introduced|brought\s+(?:forward|in|before)|published|taken|put\s+(?:forward|in\s+place|to)|made|set\s+out|passed|enacted|strengthened|extended|created|"
               r"established|given|provided|increased|reduced|repealed|implemented|delivered|laid|presented|tabled|enshrined|reformed|changed|amended|abolished|updated)")
    found = [
        ("self", rf"\b(?P<who>we|I){_WILL}(?P<verb>[\w-]+)"),
        ("self", rf"\b(?P<who>we|I)\s+(?:are|am|have|want|believe|support|back)\b[^.;:]{{3,140}}?\s(?:and|but)\s+(?:will|shall)(?P<no>\s+(?:not|never))?\s+{_ADVERB}(?P<verb>[\w-]+)"),
        ("vow", rf"\b(?P<who>we|I)\s+(?:also\s+|hereby\s+|today\s+|\w+ly\s+)?{vow}(?:\s+(?:ourselves|myself))?\s+(?:that\s+(?:we|I)\s+will\s+|to\s+){_ADVERB}(?:(?P<no>not|never)\s+)?(?P<verb>[\w-]+)"),
        ("vow", rf"\b(?P<who>we|I)(?:\s+(?:are|am)|['’](?:re|m))\s+(?:\w+ly\s+|also\s+)?(?:committed|committing)\s+to\s+{_ADVERB}(?:(?P<no>not|never)\s+)?(?P<verb>[\w-]+)"),
        ("doing", rf"\b(?P<who>we|I)(?:\s+(?:are|am)|['’](?:re|m))\s+{_ADVERB}(?P<verb>\w{{2,}}ing)\b"),
        ("government", rf"\b(?P<who>(?:my|our|this|the|a|your|(?:his|her)\s+majesty['’]s)\s+{ours}{body}|(?:my|our)\s+ministers){_WILL}(?P<verb>[\w-]+)"),
        ("government", rf"\b(?P<who>(?:my|our|this|the|a)\s+{ours}{body}|we|I)\s+(?:is\s+|are\s+)?(?:commits?|pledges?|committed)\s+to\s+{_ADVERB}(?P<verb>[\w-]+)"),
        ("bill", rf"\b(?P<who>{thing})(?:\s+(?:to|for|on)\s+[^.;:]{{3,120}}?)?\s+will\s+{_ADVERB}be\s+(?:\w+ly\s+)?(?P<verb>{brought})\b"),
        ("passive", rf"(?P<who>\S+)\s+will\s+{_ADVERB}be\s+(?:\w+ly\s+)?(?P<verb>\w+(?:ed|en)|built|cut|set|made|paid|spent|put|given|frozen|shut|split|brought|held|laid)\b"),
        ("effect", r"(?P<who>\S+)\s+will\s+(?:also\s+)?(?P<verb>rise|increase|fall|go\s+up|come\s+down|double|start|open|close|take\s+effect|come\s+into\s+force|receive|get|pay|have|"
                   r"be\s+(?:free|able|entitled|eligible))\b"),
        ("there", r"\b(?P<who>there)\s+will\s+be\s+(?P<verb>no\s+(?:increase|rise|cut|return|new|change|reduction|further|more)|[\d£$€][\d,.]*|an?\s+(?:extra|additional|new|further))\b"),
    ]
    if who["party"] in _PARTY_NAMES and re.search(r"(?i)\bparty$", who["made_by"]):
        found.insert(1, ("party", rf"\b(?P<who>{own}){_WILL}(?P<verb>[\w-]+)"))
        found.insert(2, ("party", rf"\b(?P<who>{own})\s+(?:commits?|pledges?|are\s+committed|is\s+committed)\s+to\s+{_ADVERB}(?P<verb>[\w-]+)"))
    return [(kind, re.compile(p, re.I)) for kind, p in found]


_THANKS = re.compile(r"\b(?:thank(?:s|ed|ful)?|grateful|gratitude|congratulat\w*|god\s+bless|honou?red\s+to|proud\s+(?:of|to)|welcome\s+to|"
                     r"measures\s+will\s+be\s+laid\s+before\s+you)\b", re.I)                                                        # how every King's Speech ends
_IF = re.compile(r"\b(?:if|unless|provided\s+that|assuming|should\s+(?:they|he|she|the|congress|parliament))\b", re.I)
_IF_FINE = re.compile(r"\bif\s+(?:(?:I|we)(?:\s+(?:am|are)|['’](?:m|re))?\s+)?(?:re-?)?elected\b|\bif\s+(?:we|I)\s+(?:win|form\s+(?:a|the\s+next)\s+government)\b|"
                      r"\bif\s+(?:necessary|needed|required|possible|appropriate)\b|\b(?:even|as)\s+if\b", re.I)
_HANGS = re.compile(r"\b(?:once|when|as\s+soon\s+as|after)\s+(?:congress|the\s+(?:legislature|senate|house|assembly|opposition|courts?)|they|he|she)\b", re.I)
_THEY_SAY = re.compile(r"\b(?:they|he|she|some|people|others|critics|opponents|nobody|no\s+one|many|experts?|the\s+opposition)\b[^.;]{0,40}\b(?:say|said|says|tell|told|think|thought|"
                       r"believe[sd]?|claim(?:s|ed)?|predict(?:s|ed)?|warn(?:s|ed)?|doubt(?:s|ed)?)\b", re.I)
_LEADS = re.compile(r"\b(?:hope|believe|think|confident|certain|sure|whether|how|what|where|when|until|wonder|know|say|says|said|claim|expect|imagine|day|if|like|as)\s*(?:that\s*)?(?:\w+\s+){0,2}$", re.I)
_WHY = re.compile(r"\bwhy\s*$", re.I)
_FORECAST = re.compile(r"\b(?:forecast|expect|predict|project|estimate|projection|OBR|CBO|inflation|GDP|borrowing|unemployment|receipts|deficit|growth)\w*\b[^.;]{0,60}$", re.I)
_BARE = re.compile(r"^(?:it|this|that|these|those|they|he|she|which|who|you|there|what|one|everyone|nobody|nothing|all|some|many)$", re.I)
_REFERS_BACK = re.compile(r"^\s*(?:it|that|this|them|so|these|those|just\s+that|exactly\s+that)\b(?:\s+(?:by|in|within|before|now|today|together|again|for|with|to)\b[^,;]*)?[.!”\"]*$", re.I)
_DATED = re.compile(r"\bby\s+the\s+end\s+of\b|\bwithin\s+(?:the\s+)?(?:next\s+|first\s+|coming\s+)?(?:[\w-]+\s+){0,2}(?:days?|weeks?|months?|years?|decade)\b|"
                    r"\b(?:in|over|for)\s+(?:the|my|our)\s+(?:next|first|coming)\s+(?:[\w-]+\s+){0,2}(?:days?|weeks?|months?|years?|decade|session|term)\b|"
                    r"\b(?:this|next)\s+(?:year|month|week|spring|summer|autumn|fall|winter|session|parliament|term|legislative\s+session|fiscal\s+year|decade)\b|"
                    r"\b(?:day\s+one|first\s+day|tomorrow|on\s+taking\s+office)\b", re.I)
_NAMED = re.compile(r"(?<=[\w,;:’'”)]\s)(?:[A-Z][\w’'-]*\s+(?:(?:of|for|and|the|to|on|in)\s+)*){1,6}?(?:Act|Bill|Fund|Programme|Program|Scheme|Agency|Authority|Commission|Department|"
                    r"Council|Office|Treaty|Convention|Initiative|Service|Bank|Board|Trust|Partnership|Plan|Strategy|Agreement|Court|Corps|Project|Code|Amendment|Railway|"
                    r"Line|University|Institute|Taskforce|Force|Grant|Allowance|Credit|Benefit|Tax|Wage|Guarantee|Union|Order|Law)\b")
_ACRONYM = re.compile(r"\b(?!(?:US|UK|EU|OK|TV|AM|PM|USA|I|II|III|IV|WE|THE|AND|OUR|FOR|NOT)\b)[A-Z][A-Z&]{1,6}\d?s?\b")
_NAMES = re.compile(r"(?<=[a-z,;]\s)[A-Z][a-z’'-]+\s+(?:(?:of|for|and|the|to)\s+)*[A-Z][a-z’'-]+")
_LAW = re.compile(r"\b(?:legislation|laws?|bills?|tax(?:es)?|credit|ban|vat|duty|levy|statute|constitution\w*|regulations?|executive\s+order)\b", re.I)
_VAGUE = re.compile(r"\b(?:better|brighter|stronger|greater|fairer|world-class|every(?:one|body)|future|opportunit\w+|proud|dreams?|values|together|potential|great\s+again)\b", re.I)
_REDACTED = re.compile(r"\[[^\]]*(?:redacted|political\s+content)[^\]]*\]", re.I)
_SPLIT_WORD = re.compile(r"(?<![\w’'.&/-])(?![AaIOo&]\b)[A-Za-z]\s(?=[a-z]{1,})")            # "W e will": letters a PDF pulled apart


def _stem(verb: str) -> str:
    """"building" and "built" as "build": only as far as the lists above need."""
    v = verb.casefold()
    known = _STRONG | _MEDIUM | _WEAK | _NOT_A_PROMISE
    irregular = {"built": "build", "spent": "spend", "paid": "pay", "given": "give", "made": "make", "brought": "bring", "sold": "sell", "held": "hold", "frozen": "freeze",
                 "gone": "go", "seen": "see", "done": "do", "taken": "take", "put": "put", "sent": "send", "left": "leave", "bought": "buy", "laid": "lay", "won": "win"}
    if v in known:
        return v
    if v in irregular:
        return irregular[v]
    for end in ("ing", "ed", "es", "s", "d"):
        if v.endswith(end) and len(v) > len(end) + 2:
            base = v[:-len(end)]
            for form in (base, base + "e", base[:-1] if len(base) > 2 and base[-1] == base[-2] else base):
                if form in known:
                    return form
    return v


def _verb_weight(kind: str, m: re.Match, sentence: str) -> float | None:
    """How concrete the promised action is, or None when these words promise nothing."""
    g = m.groupdict()
    said, rest = g["verb"].casefold(), sentence[m.end():]
    negated = bool(g.get("no") or g.get("no3")) or g.get("no2") is not None or bool(re.search(r"\b(?:not|never)\b", m[0][-30:], re.I))
    if kind == "bill":
        return 3.0
    if kind == "effect":
        return None if negated else 1.0
    if kind == "there":
        return 3.0 if said.startswith("no") else 1.0
    if kind == "doing":                                   # a Budget's "I am extending the freeze until 2028": the figure or date is what makes it testable
        return 1.0 if _stem(said) in _STRONG and _stem(said) != said and not negated else None
    if said in ("be", "have"):                            # "will be investing", "will have built"
        nxt = re.match(r"\s+(?:also\s+|now\s+)?(\w+)", rest)
        word = nxt[1].casefold() if nxt else ""
        if said == "have" and not negated and figures.has_figure(rest[:80]) and re.search(r"\b(?:20[1-6]\d|by\s+the\s+end)\b", sentence):
            return 1.0                                    # "by 2030 we'll have 25,000 more homes"
        if not (word.endswith("ing") and said == "be" or said == "have" and _stem(word) in _STRONG and word not in _STRONG):
            return None
        said, rest = word, rest[nxt.end():]
    verb = _stem(said)
    if verb in _NOT_A_PROMISE and verb not in _STRONG:
        return None
    if negated and (verb not in _STRONG or verb in _NOT_WHEN_NEGATED):
        return None
    if _REFERS_BACK.match(rest):
        return None                                       # "We will deliver it." says nothing on its own
    if verb == "turn" and re.match(r"\s+(?:now\s+|first\s+)?to\b", rest, re.I) or verb in ("start", "begin", "close", "end", "finish") and re.match(r"\s+(?:today\s+|now\s+)?with\b", rest, re.I):
        return None                                       # "I will now turn to the public finances": where the speech goes next
    if verb in ("make", "take", "keep", "put", "set", "start", "begin", "end", "finish", "close", "leave", "bring", "give", "turn", "open", "move", "hold", "stop", "call", "add"):
        if re.match(r"\s+(?:sure|clear|no\s+mistake|every|this|that|it|you|with|by\s+\w+ing|on\s+(?:a|the)|my\s+(?:remarks|speech)|our\s+(?:heads?|eyes?|faith|word)|"
                    r"(?:the\s+)?(?:case|time|moment|opportunity|fight|challenge)|going|fighting|working|moving|pushing|up\s+(?:on|the\s+fight)|(?:the\s+|an?\s+)?(?:\w+\s+)?(?:choices?|decisions?|difference|progress)|"
                    r"back\s+(?:to|now)|to\b|together|action\b|steps?\b|everything|questions?|pride|heart|inspiration|hope)\b", rest, re.I) and not figures.has_figure(rest):
            return -1.0
    if verb in _STRONG:
        return 3.0
    if verb in _WEAK:
        return -1.0
    return 1.0 if verb in _MEDIUM else 0.5


def weigh(sentence: str, who: dict, patterns: list, implied: bool = False) -> float | None:
    """How testable a sentence is as a commitment of this maker: a score, or None when it is not one.

    `implied` is for a list item under "We will:", whose own words begin with the verb.
    """
    s = sentence
    if DOUBT in s or _REDACTED.search(s) or s.rstrip("”\"’') ").endswith("?") or _THANKS.search(s) or _SPLIT_WORD.search(s):
        return None
    if any(unicodedata.category(c) in ("Co", "Cn", "Cs", "So", "Cc") for c in s) or max((len(w) for w in s.split()), default=0) > 45:
        return None                                       # letters a PDF did not give up properly
    if _IF.search(_IF_FINE.sub(" ", s)) or _HANGS.search(s) or _THEY_SAY.search(s):
        return None
    year = int((who.get("made_on") or "2016")[:4])
    figure = figures.has_figure(s)
    dated = bool(_DATED.search(s)) or any(int(y) >= year for y in re.findall(r"\b(20[1-6]\d)\b", s))
    best = None
    if implied:
        first = re.match(r"[“\"']?(?:and\s+|to\s+)?([\w-]+)", s)
        verb = _stem(first[1]) if first else ""
        best = 3.0 if verb in _STRONG else 1.0 if verb in _MEDIUM or figure else None
    else:
        for kind, pattern in patterns:
            for m in pattern.finditer(s):
                before = s[:m.start()]
                w = _verb_weight(kind, m, s)
                if w is None or _LEADS.search(before) or _WHY.search(before) and not re.search(r"(?:is|['’]s)\s+(?:also\s+|exactly\s+)?why\s*$", before, re.I):
                    continue
                if kind == "government" and re.search(rf"\b(?:{_ANY_PARTY})\b", m["who"], re.I) and not re.search(_PARTY_NAMES.get(who["party"], r"(?!x)x"), m["who"], re.I):
                    continue                              # "the Conservative government will" in Labour's manifesto
                if kind == "doing" and not (figure or dated):
                    continue
                if kind in ("passive", "effect"):
                    if _BARE.match(m["who"].strip("“”\"'’(),")) or _FORECAST.search(before + " " + m["who"]):
                        continue
                    everyone = re.search(r"\b(?:every|all|each|no)\b[^,;]*$", before + m["who"], re.I)
                    if kind == "passive" and _stem(m["verb"].split()[0]) not in _STRONG or not (figure and dated if kind == "effect" and not everyone else figure or dated):
                        continue
                    w = 2.0 if kind == "passive" else 1.0
                if kind == "there" and not (figure or dated) and (w < 3 or len(s.split()) < 8 and not _LAW.search(s)):
                    continue                              # "There will be no more excuses."
                best = w if best is None else max(best, w)
    if best is None:
        return None
    score = best + (4 if figure else 0) + (3 if dated else 0)
    score += 2 if _NAMED.search(s) else 1 if _ACRONYM.search(s) or _NAMES.search(s) else 0
    score += 1 if _LAW.search(s) else 0
    n = len(s.split())
    score -= (1 if len(s) > 300 else 0) + (1 if n < 8 else 0)
    if not (figure or dated):
        score -= 2 if _VAGUE.search(s) else 0
        if n < 5 and not implied and not re.search(r"\s[A-Z]\w{2,}", s):
            return None                                   # "We will cut taxes.", though not "We will repeal Obamacare."
    return score if score >= (3 if figure or dated else 2) and (figure or dated or best >= 3) else None


# ---------------------------------------------------------------- one document

_LIST_LEAD = re.compile(r"(?:[.;,]\s+|^)([^.;,]{2,60}:)\s*$")


def commitments(doc: Doc, who: dict, voice: Voice, journal: bool = False) -> tuple[list[dict], int]:
    """Every commitment found in a document, in its order: ([{quote, where, score, at}], sentences read)."""
    blocks = address_only(doc.blocks, voice) if journal else doc.blocks
    if journal and not blocks:
        raise reading.Unreadable("the leader's own address could not be told apart from the other business in this journal")
    patterns = _patterns(who)
    said = _voices(blocks, voice)
    found: list[dict] = []
    seen: set[str] = set()
    total, lead = 0, ""

    def offer(text: str, b: Block, start: int, score: float, note: str = "") -> None:
        quote = fit(text.strip())
        key = quote_words(quote)
        if not quote or key in seen or len(quote) < MIN_QUOTE or reading.quote_problem(quote, doc.normed):
            return
        seen.add(key)
        found.append({"quote": quote, "where": place(b, start, note), "score": score, "at": total})

    for b, credit in said:
        spans = reading.sentences(b.text)
        total += len(spans)
        if b.kind == "h":
            lead = ""
            continue
        if b.kind == "li" and lead:
            whole = b.text.rstrip("; ").strip()
            first = b.text[spans[0][0]:spans[0][1]] if len(whole) > MAX_QUOTE and spans else whole
            score = weigh(first, who, patterns, implied=True)
            if score is not None:
                offer(re.sub(r"[;,]?\s*(?:and|or)?$", "", first), b, 0, score, f"after “{lead}”")
                continue
        elif b.kind != "li":
            m = _LIST_LEAD.search(b.text)
            opened = b.text[m.start(1):] if m else ""
            lead = " ".join(opened.split()[-6:]) if m and any(p.search(opened[:-1] + " build homes") for k, p in patterns if k not in ("passive", "effect")) else ""
        for a, z in spans:
            text = b.text[a:z]
            if b.kind == "p" and not re.search(r"[.!;:][\"”’')\]]*$", text):
                continue                                  # a sentence cut off by the layout, or not a sentence
            if len(text) > 1500:
                continue
            score = weigh(text, who, patterns)
            if score is None:
                continue
            text, start = _own_quote(b.text, a, z, credit, voice, patterns)
            if text:
                offer(text, b, start, score)
    return found, total


def _own_quote(block: str, a: int, z: int, credit: str, voice: Voice, patterns: list) -> tuple[str, int]:
    """The sentence as it may be quoted, or ("", 0) when somebody else is speaking.

    “We will build 5,000 homes by 2028,” the Governor said. -> We will build 5,000 homes by 2028
    """
    text = block[a:z]
    hit = min((m.start("who") for _k, p in patterns if (m := p.search(text))), default=0)
    while text[hit:hit + 1] in ("“", '"', "‘", "("):
        hit += 1                                          # inside the marks, not on them
    by = _quoted_by(block, a + hit)
    if by is None:                                        # not inside quotation marks: the maker's own prose
        return text, a
    name = by or credit
    if re.fullmatch(r"(?i)(?:he|she|they|who|and|but)?", name.strip()):
        name = credit                                     # "he said": whoever was named last
    if name and not voice.own(name):
        return "", 0
    if by and re.search(r"(?i)\bI\b", by):
        return "", 0                                      # "I said, “We will ...”": telling a story, not promising
    start = text.rfind(_OPEN, 0, hit + 1) + 1 or (text.rfind('"', 0, hit + 1) + 1)
    end = min((i for i in (text.find(_SHUT, hit), text.find('"', hit)) if i > hit), default=len(text))
    inner = text[start:end]
    return inner.strip().rstrip(",").strip(), a + start


def fit(text: str) -> str:
    """The sentence, or its first whole clauses when it is over the limit. "" when it cannot be cut without changing what it says."""
    text = text.strip()
    if text.startswith(("“", '"')) and not re.search(r"[”\"]", text[1:]):
        text = text[1:].strip()                           # a quotation opened here and closed elsewhere
    if len(text) <= MAX_QUOTE:
        return text
    cut = text[:MAX_QUOTE].rfind(";")
    return text[:cut].strip() if cut >= 60 else ""


def place(b: Block, at: int, note: str = "") -> str:
    """Where in the document the words stand: the page of a PDF, or the heading they come under."""
    if b.pages:
        page = [p for o, p in b.pages if o <= at][-1:] or [b.pages[0][1]]
        where = f"page {page[0]} of the PDF"
    else:
        where = clean(b.where.replace(DOUBT, ""), WHERE_LIMIT - (len(note) + 2 if note else 0))
    return clean(", ".join(x for x in (where, note) if x), WHERE_LIMIT)


_FURNITURE = re.compile(r"share\s+buttons?|newsroom|\bmenu\b|cookie|subscribe|skip\s+to|breadcrumb|log\s?in", re.I)
_SAYS_NOTHING = set("""the and for its this that with from before address addresses remarks speech speeches statement message delivered delivery prepared state states union session
 joint congress legislature assembly general term president governor prime minister mrs january february march april may june july august september october november december
 monday tuesday wednesday thursday friday saturday sunday""".split())


def told_place(where: str, title: str = "", made_by: str = "") -> str:
    """The heading a quotation stands under, or "" when it says nothing about the place: stars, a date, the site's own furniture, the document's title or its maker's name."""
    where = clean(where)
    said = set(re.findall(r"[^\W\d_]{3,}", where.casefold()))
    known = _SAYS_NOTHING | set(re.findall(r"[^\W\d_]{3,}", f"{title} {made_by}".casefold()))
    return "" if said <= known or _FURNITURE.search(where) else where


def spread(found: list[dict], cap: int) -> list[dict]:
    """The best `cap`, spread over the document: it is cut into ten parts, and each part gives its best in turn."""
    if not found:
        return []
    last = max(f["at"] for f in found) or 1
    parts: dict[int, list[dict]] = defaultdict(list)
    for f in found:
        parts[min(9, f["at"] * 10 // (last + 1))].append(f)
    for p in parts.values():
        p.sort(key=lambda f: (-f["score"], f["at"]))
    out: list[dict] = []
    while len(out) < cap and any(parts.values()):
        heads = sorted((p for p in parts.values() if p), key=lambda p: (-p[0]["score"], p[0]["at"]))
        out += [p.pop(0) for p in heads]
    return out[:cap]


# ---------------------------------------------------------------- the date check

def date_check(doc: Doc, date) -> tuple[str, list[str]]:
    """Whether the document shows the date the list gives it: ("page" | "code" | "no" | "", dates it does show).

    "code" means it is only in the page's own data (a date for search engines), not in what a reader sees.
    """
    s = str(date or "").strip()
    m = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", s)
    if not m:
        return "", []
    y, mo, d = int(m[1]), int(m[2] or 0), int(m[3] or 0)

    def has(text: str) -> bool:
        if not mo:
            return bool(re.search(rf"(?<!\d){y}(?!\d)", text))
        return any(f.year == y and f.month == mo and (not d or f.day == d) for f in reading.find_dates(text))
    if has(doc.raw) or has(doc.title):
        return "page", []
    if any(has(h[:10]) for h in doc.hints):
        return "code", []
    top = [f for f in reading.find_dates(doc.raw[:6000]) if f.year] + [f for h in doc.hints for f in reading.find_dates(h[:10])]
    shown = [f"{f.year}-{f.month:02d}" + (f"-{f.day:02d}" if f.day else "") for f in top]
    return "no", list(dict.fromkeys(shown))[:4]


# ---------------------------------------------------------------- what a quote says about time (used by ai_apply.py)

_COUNT = {"a": 1, "an": 1, "one": 1, "hundred": 100, "a hundred": 100, "one hundred": 100, "": 1}
_PERIOD = re.compile(r"\b(?:within|in|over|during|for|across)\s+(?:(?:the|my|our|his|her|their|its|this|that)\s+)?(?:(?P<first>first)|next|coming|following)?\s*"
                     r"(?P<n>\d{1,3}|(?:an?\s+|one\s+)?hundred|[a-z]+(?:-[a-z]+)?)?[\s-]+(?P<unit>days?|weeks?|months?|years?|decades?)\b", re.I)


def _add(day: dt.date, unit: str, n: int) -> dt.date:
    if unit in ("day", "week"):
        return day + dt.timedelta(days=n * (7 if unit == "week" else 1))
    months = day.month - 1 + n * {"month": 1, "year": 12, "decade": 120}[unit]
    year, month = day.year + months // 12, months % 12 + 1
    return next(dt.date(year, month, d) for d in (day.day, 30, 29, 28) if _real(year, month, d))


def _real(y: int, m: int, d: int) -> bool:
    try:
        dt.date(y, m, d)
        return True
    except ValueError:
        return False


def deadline_problem(deadline: str, quote: str, made: str, took_office: str = "") -> str:
    """"" if a proposed deadline follows from the quote's own words, otherwise why it does not.

    Its year must be written in the quote ("by 2028", "in 2027-28"), and if the quote names a month of that year,
    the month too. Or the quote gives a period ("within five years", "in the first 100 days") that ends then,
    counted from the document's date or, for one written before taking office, from the first day in office.
    """
    day = iso_date(deadline)
    if not day:
        return "it is not a date in the form YYYY-MM-DD"
    end = dt.date.fromisoformat(day)
    years = {int(y) for y in re.findall(r"(?<!\d)(20\d\d)(?!\d)", quote)}
    years |= {int(a[:2] + b) for a, b in re.findall(r"(?<!\d)(20\d\d)\s?[-–/]\s?(\d\d)(?!\d)", quote)}
    if end.year in years:
        months = {(f.month, f.day) for f in reading.find_dates(quote) if f.year == end.year}
        if months and not any(m == end.month and d in (0, end.day) for m, d in months):
            return "the quote gives another date in that year"
        return ""
    base = iso_date(made)
    starts = [dt.date.fromisoformat(x) for x in dict.fromkeys((base, iso_date(took_office) if iso_date(took_office) > base else "")) if x]
    for m in _PERIOD.finditer(quote):
        n, unit = (m["n"] or "").casefold(), re.sub("s$", "", m["unit"].casefold())
        count = int(n) if n.isdigit() else _COUNT.get(" ".join(n.split()), figures._word_value(n))
        if not count or not m["first"] and not m["n"] and unit != "decade":
            continue                                      # "over the years"
        for start in starts[-1:] if m["first"] else starts:
            stop = _add(start, unit, int(count))
            slack = {"day": 10, "week": 10, "month": 31}.get(unit, 31)
            if abs((end - stop).days) <= slack or unit in ("year", "decade") and end.year == stop.year:
                return ""
    if starts:
        said = starts[0].year
        if end.year == said and re.search(r"\b(?:this|the)\s+(?:calendar\s+)?year\b", quote, re.I) or end.year == said + 1 and re.search(r"\bnext\s+year\b", quote, re.I):
            return ""
        if re.search(r"\b(?:this|the)\s+decade\b", quote, re.I) and end.year in (said // 10 * 10 + 9, said // 10 * 10 + 10):
            return ""
    return "its year is not in the quote, and the quote gives no period that ends then"


# ---------------------------------------------------------------- what is already dealt with

class Held:
    """Commitments already in the register, and candidates the reader has already passed over."""

    def __init__(self, ledger: Path):
        self.words: dict[str, set[str]] = defaultdict(set)
        self.parts: dict[str, list[str]] = defaultdict(list)
        for p in read_jsonl(Path(ledger) / "promises.jsonl"):
            self.add(p)
        self.considered = {r.get("id") for r in read_jsonl(Path(ledger) / "ai" / "considered.jsonl")}

    def add(self, p: dict) -> None:
        key = owner(p)
        self.words[key].add(quote_words(p.get("quote", "")))
        for part in re.split(r"…|\.\s?\.\s?\.", p.get("quote") or ""):
            words = quote_words(part)
            if len(words.split()) >= 5:
                self.parts[key].append(words)

    def same(self, key: str, quote: str) -> bool:
        """The same words are already held for this government (or this state or nation)."""
        return quote_words(quote) in self.words[key] - {""}

    def has(self, key: str, quote: str) -> bool:
        """The same words, or a passage of the register that holds them or lies inside them."""
        words = f" {quote_words(quote)} "
        return self.same(key, quote) or any(f" {p} " in words or words in f" {p} " for p in self.parts[key])


# ---------------------------------------------------------------- the run

def caps(config: Path = common.CONFIG) -> dict[str, int]:
    try:
        given = (yaml.safe_load((Path(config) / "ai.yml").read_text(encoding="utf-8")) or {}).get("candidates_per_document") or {}
    except (OSError, yaml.YAMLError):
        given = {}
    return {k: int(given.get(k, v)) for k, v in CAPS.items()}


def share_out(pools: dict[str, list[tuple[int, list[dict]]]], dealt: Counter, limit: int) -> dict[int, list[dict]]:
    """Hand out this run's places one at a time, in rounds, so that every government, state and nation gets its turn.

    `pools` holds, for each owner, its documents as (index, candidates best first). Whoever has had the fewest
    candidates dealt with so far goes first in each round, and within an owner the documents take turns.
    """
    order = sorted(pools, key=lambda k: (dealt[k], min(i for i, _c in pools[k])))
    out: dict[int, list[dict]] = defaultdict(list)
    left = limit
    while left > 0:
        gave = False
        for key in order:
            open_ = [(len(out[i]), i, cands) for i, cands in pools[key] if len(out[i]) < len(cands)]
            if not open_ or left <= 0:
                continue
            taken, i, cands = min(open_, key=lambda x: (x[0], x[1]))
            out[i].append(cands[taken])
            left -= 1
            gave = True
        if not gave:
            break
    return out


def label(entry: dict) -> str:
    """How a document is named in the run report: "TX: State of the State address, 2 February 2025"."""
    gov = entry.get("gov")
    return f"{entry.get('area') or (gov if isinstance(gov, str) else (gov or ['?'])[0])}: {clean(entry.get('title'), 90)}"


def run(ledger: Path = common.LEDGER, config: Path = common.CONFIG, http=None, minutes: float = 20, only: str = "") -> dict:
    ledger, config = Path(ledger), Path(config)
    work = ledger / "ai" / "work" / "documents.json"
    entries = [e for e in load(config) if not only or only.casefold() in " ".join(str(v) for v in e.values()).casefold()]
    governments, limit, cap = load_governments(config), ai_queue.limits(config)["candidates"], caps(config)
    held = Held(ledger)
    before = {d.get("url"): d for d in (read_json(work) or {}).get("documents") or [] if isinstance(d, dict)}
    reader = reading.Reader(http)
    began = time.time()
    rows: list[dict] = [{} for _ in entries]
    each: list[str] = ["" for _ in entries]
    warnings: list[str] = []
    pools: dict[str, list[tuple[int, list[dict]]]] = defaultdict(list)
    dealt: Counter = Counter()
    states: Counter = Counter()

    # Another document comes first each day, so that a run short of time never leaves the same ones out.
    turn = dt.date.fromisoformat(common.today()).toordinal() % max(1, len(entries))
    for i in [*range(turn, len(entries)), *range(turn)]:
        entry = entries[i]
        url, name = str(entry["url"]).strip(), label(entry)
        licence = "open" if entry.get("licence") == "open" else "party"
        row = {"url": url, "title": clean(entry.get("title")), "country": entry.get("country", ""), "gov": entry.get("gov") or "", "level": entry.get("level") or "national",
               "area": entry.get("area") or "", "office": entry.get("office") or "", "made_by": clean(entry.get("made_by")), "party": "", "date": str(entry.get("date") or ""),
               "licence": licence, "read": False, "why_not": "", "sentences": 0, "found": 0, "candidates": []}
        rows[i] = row
        who, problem = maker(entry, governments)
        if not problem and (not http_url(url) or not who["made_on"]):
            problem = "config/documents.yml gives no usable address or date for it"
        if problem:
            row["why_not"] = problem
            each[i] = f"not read: {problem}"
            warnings.append(f"{name}: {problem}")
            continue
        row["party"] = who["party"]
        key = owner(who)
        if time.time() - began > minutes * 60:
            reader.closed = "not reached in the time this run was given"
        got = reader.read(entry)
        voice = Voice(who, governments)
        why, found, total = got.why, [], 0
        if got.doc:
            try:
                found, total = commitments(got.doc, who, voice, journal=bool(entry.get("journal")))
            except reading.Unreadable as e:
                why = e.why
            except Exception as e:  # noqa: BLE001 - one odd document must not stop the others
                why = f"it was fetched but could not be searched ({type(e).__name__}: {clean(e, 80)})"
        status = f"HTTP {got.status}" if got.status else ""
        if why:
            row["why_not"] = why
            states["not read"] += 1
            kept = [c for c in (before.get(url) or {}).get("candidates") or [] if c.get("id") not in held.considered and not held.has(key, c.get("quote", ""))]
            pools[key].append((i, kept))                  # what it offered when it was last read still stands: Apply checks each quote anyway
            each[i] = "; ".join(x for x in (f"not read: {why}", status, f"{len(kept)} candidate(s) kept from an earlier run" if kept else "") if x)
            continue
        for f in found:
            f["id"] = make_id("d", url, f["quote"])
        gone = [f for f in found if f["id"] in held.considered or held.has(key, f["quote"])]
        left = [f for f in found if f not in gone]
        # A party's own document is only ever quoted briefly: its limit covers what was already dealt with. An official
        # document under an open licence goes on giving its next best until there are none left.
        room = max(0, cap["party"] - len(gone)) if licence == "party" else cap["open"]
        pools[key].append((i, spread(left, room)))
        dealt[key] += len(gone)
        states["read"] += 1
        row.update({"read": True, "sentences": total, "found": len(found)})
        seen, shown = date_check(got.doc, entry.get("date"))
        said = {"page": "its date is on the page", "code": "its date is only in the page's own data", "": "it has no date"}.get(seen, "")
        if seen == "no":
            said = f"DATE NOT FOUND: the list says {row['date']}" + (f", the page shows {', '.join(shown)}" if shown else ", and the page shows none")
            warnings.append(f"{name}: {said}")
        chars = len(got.doc.text)
        if chars < SHORT_TEXT:
            warnings.append(f"{name}: only {chars:,} characters of text, so this may be a summary and not the document itself")
        each[i] = f"read ({got.source}{', ' + status if status else ''}); {chars:,} characters, {total:,} sentences, {len(found):,} commitments; {said}"

    given = share_out(pools, dealt, limit)
    for i, cands in given.items():
        cands = sorted(cands, key=lambda c: c.get("at", 0))                               # in the document's own order
        rows[i]["candidates"] = [{"id": c["id"], "quote": c["quote"], "where": told_place(c["where"], rows[i]["title"], rows[i]["made_by"])} for c in cands]
    offered = sum(len(r.get("candidates") or []) for r in rows)
    info = {"documents": len(entries), "read": states["read"], "not_read": len(entries) - states["read"], "commitments_found": sum(r.get("found", 0) for r in rows),
            "offered": offered, "limit": limit, "already_considered": len(held.considered), "requests": getattr(reader.http, "count", 0) if reader.http else 0,
            "warnings": warnings[:80], "each": {label(e): each[i] + (f"; {len(rows[i]['candidates'])} offered" if rows[i].get("candidates") else "") for i, e in enumerate(entries)}}
    if only:
        for r in rows:
            print(f"\n{r['title']} ({r['made_by']})" + (f": not read: {r['why_not']}" if r["why_not"] else ""), flush=True)
            for c in r["candidates"]:
                print(f"  {c['id']}  [{c['where']}]  {c['quote']}", flush=True)
        return info
    if entries and not states["read"]:
        raise RuntimeError("not one document could be read, so the candidates stay as they were: " + "; ".join(f"{label(e)}: {each[i]}" for i, e in list(enumerate(entries))[:4]))
    new = {"documents": rows}
    if read_json(work) != new:
        write_json(work, new, pretty=True)
    return info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ledger", default=str(common.LEDGER))
    ap.add_argument("--config", default=str(common.CONFIG))
    ap.add_argument("--status", default="", help="run report to write to (default docs/data/status.json)")
    ap.add_argument("--minutes", type=float, default=20, help="stop fetching after this long; what is left waits for the next run")
    ap.add_argument("--only", default="", help="a trial: read only the documents whose entry holds this text, print what is found, write nothing")
    args = ap.parse_args(argv)
    if args.only:
        print(run(Path(args.ledger), Path(args.config), None, args.minutes, args.only))
        return 0
    report = common.Report(Path(args.status) if args.status else None)
    entry = report.run(SOURCE, run, Path(args.ledger), Path(args.config), None, args.minutes)
    return 0 if entry.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

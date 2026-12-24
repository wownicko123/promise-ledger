"""Invented question-and-answer sessions, set out the way each official source sets out its transcripts.

Every person, place, figure and sentence is made up; only the layouts are real. Each paragraph of a
question carries the word ASKED, so that a question that ends up as a statement is seen at once, and
each paragraph of an answer carries its own number, so that a missing one is seen as well.
"""
from __future__ import annotations

import base64
import html
import json
import re
import textwrap

import interviews

PERSON = "Invented Placeholder"
DAY = "2026-11-24"
MEMBERS = ["Chair", "Invented Member", "Dame Other Example", "Mr Third Sample", "Chloë D’Example-Šmith"]
SEATS = ["", " (Invented North) (Lab)", " (Sample and Example) (Con)", " (Third Vale (West)) (LD)", " (Upper Test) (SNP)"]

ADDRESS = {
    "committee": "https://committees.parliament.uk/oralevidence/99999/html/",
    "hansard": "https://hansard.parliament.uk/Commons/2026-11-24/debates/00000000-0000-4000-8000-000000000000/Engagements",
    "compilation": "https://www.govinfo.gov/content/pkg/DCPD-202699999/html/DCPD-202699999.htm",
    "whitehouse": "https://inventedwhitehouse.archives.gov/briefings-statements/invented-press-conference/",
    "plain": "https://www.gov.uk/government/speeches/invented",
}
OWN = {"committee": "The Prime Minister: ", "hansard": "The Prime Minister", "compilation": "The President. ", "whitehouse": "THE PRESIDENT:  ",
       "plain": "Invented Placeholder: "}
LABELS = {
    "committee": {"The Prime Minister": PERSON},
    "hansard": {"The Prime Minister (Invented Placeholder)": PERSON, "The Prime Minister": PERSON},
    "compilation": {"The President.": PERSON, "The President": PERSON},
    "whitehouse": {"THE PRESIDENT": PERSON},
    "plain": {},
}
FRONT = {
    "committee": ["Liaison Committee", "Oral evidence: Work of the Prime Minister, HC 999", "Tuesday 24 November 2026",
                  "Ordered by the House of Commons to be published on 26 November 2026.", "Watch the meeting",
                  "Members present: Dame Invented Chair (Chair); Invented Member; Dame Other Example.", "Questions 1 - 99", "Witness",
                  "I: Rt Hon Invented Placeholder MP, Prime Minister.", "Examination of witness", "Witness: Invented Placeholder."],
    "hansard": ["Commons Chamber", "Engagements", "Volume 999: debated on Tuesday 24 November 2026"],
    "compilation": ["Administration of Invented Placeholder, 2026", "The President's News Conference", "November 24, 2026"],
    "whitehouse": ["Remarks by the President in Press Conference", "Issued on: November 25, 2026", "(November 24, 2026)", "Invented Briefing Room", "5:51 P.M. EDT"],
    "plain": ["Invented interview", "24 November 2026"],
}
BACK = {
    "compilation": ["NOTE: The President's news conference began at 5:51 p.m. in the invented room.", "Categories: Invented category : News conferences.",
                    "Names: Example, Invented.", "Subjects: Invented subject : Invented homes.", "DCPD Number: DCPD202699999."],
    "whitehouse": ["END    6:53 P.M. EDT"],
}
SETTINGS = ["text", "text, blank lines", "text, wrapped", "p", "div", "br", "nbsp", "bold", "italic", "pre, indented", "pre, blank lines", "pre, hanging"]


def session(n: int = 8, last_word: str = "Chair") -> list[tuple[str, int, list[str]]]:
    """n questions and answers as [("asks" or "answers", number, paragraphs)]. Some of each run over two or three paragraphs."""
    turns = []
    for k in range(1, n + 1):
        asked = [f"ASKED number {k}: is the invented figure of {k}00 homes right, and will you stand by it?"]
        if k % 3 == 1:
            asked.insert(0, f"ASKED with an invented remark first, number {k}, over two paragraphs.")
        answer = [f"We built {k + 1}00,000 invented homes, says answer {k}a. That is an invented record."]
        if k % 2:
            answer += [f"Invented spending rose by {k}.5 per cent as well, says answer {k}b.", f"And invented prices fell, says answer {k}c."]
        turns += [("asks", k, asked), ("answers", k, answer)]
    return turns + ([("asks", 0, ["ASKED nothing more. Thank you."])] if last_word else [])


def label(kind: str, k: int, place: int, layout: str, met: set[str]) -> str:
    """The label of a turn, as this source prints it."""
    if kind == "answers":
        return OWN[layout] + (f" ({PERSON})" if layout == "hansard" and k == 1 else "")
    if layout == "committee":                              # "Q1  Name:" in 2024, "1. Name:" in 2026, and no number on a follow-up
        return ["", f"Q{place}  ", f"{place}. "][k % 3] + MEMBERS[k % 5] + ": "
    if layout == "hansard":
        name = MEMBERS[k % 5] if k % 5 else "Mr Speaker"
        full = name if name in met else name + SEATS[k % 5]
        met.add(name)
        return full
    return {"compilation": "Ms. Sample. " if k % 4 == 3 else "Q. ", "whitehouse": "Q    ", "plain": "Laura Example: "}[layout]


def lines(turns, layout: str, lose=()) -> list[tuple[str, str]]:
    """[(label or "", words)], one for each paragraph. `lose` holds the places of turns whose label is left out."""
    out, met = [], set()
    for place, (kind, k, paragraphs) in enumerate(turns):
        name = "" if place in lose else label(kind, k, place, layout, met)
        if layout == "hansard":                            # the name stands on its own line
            out += [(name, "")] if name else []
            out += [("", p) for p in paragraphs]
        else:
            out += [(name if i == 0 else "", p) for i, p in enumerate(paragraphs)]
    return out


def page(body: str, title: str = "Invented page") -> str:
    return (f"<!DOCTYPE html>\n<html><head><title>{title}</title><script>var a = 'THE PRESIDENT: not this';</script></head><body><header><nav>Home</nav></header>"
            f"<main>{body}</main><footer>We use cookies on this invented site.</footer></body></html>")


def write(turns, layout: str, setting: str = "p", lose=()) -> tuple[str, str]:
    """(the transcript, its format)"""
    rows = lines(turns, layout, lose)
    everything = FRONT[layout] + [name + words for name, words in rows] + BACK.get(layout, [])
    if setting == "text":
        return "\n".join(everything), "text"
    if setting == "text, blank lines":
        return "\n\n".join(everything), "text"
    if setting == "text, wrapped":
        return "\n\n".join(textwrap.fill(x, 60) for x in everything), "text"
    if setting.startswith("pre"):
        body = {"pre, indented": "\n".join(textwrap.fill(x, 70, initial_indent="    ") for x in everything),
                "pre, blank lines": "\n\n".join(textwrap.fill(x, 70) for x in everything),
                "pre, hanging": "\n".join(textwrap.fill(x, 70, subsequent_indent="      ") for x in everything),
                "pre, nothing marks a paragraph": "\n".join(textwrap.fill(x, 70) for x in everything)}[setting]
        return f"<html><head><title>Invented</title></head><body><pre>\n{html.escape(body, quote=False)}\n</pre></body></html>", "html"

    def name_in(text: str) -> str:
        shown = html.escape(text)
        gap = "" if layout == "hansard" else " "
        if setting == "nbsp":
            return shown.replace("  ", "&nbsp; &nbsp;").replace(" ", "&nbsp;")
        if setting == "bold":
            return f"<b>{shown.rstrip()}</b>{gap}"
        if setting == "italic":
            return f'<span style="font-style: italic">{shown.rstrip()}</span>{gap}'
        return shown

    marked = [html.escape(x) for x in FRONT[layout]] + [(name_in(n) if n else "") + html.escape(w) for n, w in rows] + [html.escape(x) for x in BACK.get(layout, [])]
    if setting == "br":
        return page("<br />\n".join(marked)), "html"
    if setting == "list":                                  # the browser writes the numbers of the questions
        marked = [f'<ol start="{m[1]}"><li><p>{m[2]}</p></li></ol>' if (m := re.match(r"(?:Q(?=\d))?(\d+)\.?\s+(.*)", x, re.S)) else f"<p>{x}</p>" for x in marked]
        return page("\n".join(marked)), "html"
    tag = "div" if setting == "div" else "p"
    return page("\n".join(f"<{tag}>{x}</{tag}>" for x in marked)), "html"


def words_of(turns, kind: str) -> str:
    return " ".join(p for k, _, paragraphs in turns if k == kind for p in paragraphs)


def parse(raw: str, fmt: str, speakers=(PERSON,), labels=None, sole_speaker: bool = False, address: str = "") -> tuple[list[dict], interviews.Checked]:
    """(statements, what the gate decided), by the steps prepare() takes. No statements when the gate refused."""
    speakers, labels = list(speakers), labels or {}
    reading = interviews.read_transcript(raw, fmt, lambda name: interviews.resolve(name, speakers, labels), interviews.layout_for(address))
    checked = interviews.check_turns(reading, speakers, labels, sole_speaker)
    return ([] if checked.refused else interviews.statements_from(checked.turns)), checked


def read(turns, layout: str, setting: str = "p", lose=()) -> tuple[list[dict], interviews.Checked]:
    return parse(*write(turns, layout, setting, lose), labels=LABELS[layout], address=ADDRESS[layout])


# ---------------------------------------------------------------- Parliament's data service

def contribution(member, name, value: str, tag: str = "hs_Para") -> dict:
    return {"ItemType": "Contribution", "ItemId": 1, "MemberId": member, "AttributedTo": name, "Value": value, "OrderInSection": 1,
            "Timecode": None, "ExternalId": "", "HRSTag": tag, "HansardSection": "1", "UIN": None, "IsReiteration": False}


def debate(turns, own_id: int = 77) -> list[dict]:
    """The contributions of a session, as the data service gives them."""
    out = [contribution(None, None, "Engagements", "hs_8Question"),
           contribution(None, None, '<span class="column-number" data-column-number="101"></span>', "hs_ColumnNumber")]
    met: set[str] = set()
    for place, (kind, k, paragraphs) in enumerate(turns):
        out.append(contribution(own_id if kind == "answers" else 500 + k % 5, label(kind, k, place, "hansard", met), "\r\n\r\n".join(paragraphs)))
    return out


def answer(items: list[dict], day: str = DAY, ident: str = "00000000-0000-4000-8000-000000000000", children=()) -> dict:
    return {"Overview": {"Id": 1, "ExtId": ident, "Title": "Engagements", "Date": f"{day}T00:00:00", "House": "Commons"}, "Navigator": [],
            "Items": items, "ChildDebates": list(children)}


# ---------------------------------------------------------------- the web, as far as these tests need it

def evidence(page: str, **over) -> str:
    """The Committees API's answer for one transcript, in the shape its specification gives."""
    return json.dumps({"fileName": "invented.html", "fileSize": len(page), "fileDataFormat": "Html", "url": None, "documentPurpose": "Default", "format": "text/html",
                       "data": base64.b64encode(page.encode("utf-8")).decode("ascii"), **over})


def served(layout: str, page: str) -> dict[str, str]:
    """{address: answer} for a page of one of the official sources, at the address where it is really read."""
    if layout == "committee":
        return {interviews.evidence_address(ADDRESS[layout]): evidence(page)}
    return {ADDRESS[layout]: page}

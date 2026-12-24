"""Transcript intake, from the queue to the work file: plain text with speaker names, .vtt, .srt, JSON cues and
web pages become numbered statements by the listed speakers. Every speaker and sentence here is invented.

(The official layouts and the gate are in tests/test_interviews_readers.py; tests/test_interviews.py is the
browser test of the interviews page and belongs to the page builder.)
"""
import base64
import builtins
import json
import re

import pytest
import requests
import yaml

import common
import embed
import interviews
import ledger as ledger_store
import schema
from invented_sessions import ADDRESS, DAY, LABELS, PERSON, answer, debate, evidence, parse, served, session, words_of, write

TEXT = """Invented transcript of an invented interview
Note: this invented transcript has been lightly edited.

Laura Example: Invented question one. How many invented homes were built last year?
Invented Speaker: We built 200,000 invented homes last year. That is the highest invented figure since 2008. [Applause]
Look: nobody invented thought it could be done.
Laura Example: And invented unemployment?
INVENTED SPEAKER (Lab): Invented unemployment is 4.2 per cent. Mr. Example knows that. It was 4.6 per cent a year ago, and the invented U.S. rate is higher.
Audience Member: This invented remark is from someone else.
Speaker: The invented surname alone is enough.
Laura Example: Invented question three?
Invented Speaker: Invented answer three.
Laura Example: Invented question four?
Invented Speaker: Invented answer four.
Laura Example: Invented question five?
Invented Speaker: Invented answer five.
"""


def texts(statements):
    return [s["text"] for s in statements]


def said(statements):
    return " ".join(texts(statements))


def more(n=6, own="Invented Speaker", ask="Laura Example"):
    """Enough invented questions and answers to pass the gate, to follow the lines a test is about."""
    return "".join(f"{ask}: Invented question {k}?\n{own}: Invented further answer {k}.\n" for k in range(1, n + 1))


def test_plain_text_with_speaker_prefixes():
    sts, checked = parse(TEXT, "text", ["Invented Speaker"])
    assert checked.refused == "" and all(s["speaker"] == "Invented Speaker" for s in sts)
    assert [s["i"] for s in sts] == list(range(len(sts)))
    joined = said(sts)
    # the interviewer, the audience member, the heading and the editor's note are not statements
    for other in ("Invented question", "someone else", "lightly edited", "Invented transcript of"):
        assert other not in joined
    assert "nobody invented thought it could be done" in joined            # "Look:" is the same person carrying on
    assert "Applause" not in joined
    assert "The invented surname alone is enough." in joined               # "Speaker:" is the listed speaker's surname
    assert sts[0]["context"] == {"label": "Laura Example", "text": "Invented question one. How many invented homes were built last year?"}
    second = next(s for s in sts if "4.2 per cent" in s["text"])
    assert second["context"] == {"label": "Laura Example", "text": "And invented unemployment?"}
    assert "Mr. Example knows that." in second["text"]                     # a title does not end a sentence
    assert "U.S. rate is higher." in joined
    assert checked.counts["Laura Example"] == 5 and checked.counts["Audience Member"] == 1
    assert all(0 < len(s["text"]) <= 400 for s in sts)


def test_labels_map_names_a_role_and_other_roles_stay_other_people():
    raw = "THE PRESIDENT: The invented economy grew 3 percent.\nQ: Invented question?\nTHE PRESIDENT: Invented answer about 5 million jobs.\nMR. OTHER: Invented aside.\n" + more(6, "THE PRESIDENT", "Q")
    sts, checked = parse(raw, "text", ["Invented President"], {"THE PRESIDENT": "Invented President"})
    assert texts(sts)[:2] == ["The invented economy grew 3 percent.", "Invented answer about 5 million jobs."] and "aside" not in said(sts)
    assert "context" not in sts[0] and sts[1]["context"] == {"label": "Q", "text": "Invented question?"} and checked.counts["MR. OTHER"] == 1
    none, checked = parse(raw, "text", ["Invented President"])             # without the map a job title is never guessed at
    assert none == [] and "add it to the entry's `labels`" in checked.refused and "THE PRESIDENT 8" in interviews.tally(checked.counts)


def test_text_without_any_names_is_nobodys_unless_the_entry_says_one_person_spoke():
    raw = "Invented opening line of a speech. It has no speaker names at all.\n\nInvented second paragraph with 12 invented points.\n"
    assert parse(raw, "text", ["Invented Speaker"])[0] == []
    sts, _ = parse(raw, "text", ["Invented Speaker"], sole_speaker=True)
    assert len(sts) == 1 and sts[0]["speaker"] == "Invented Speaker"
    assert parse(raw, "text", ["Invented Speaker", "Invented Other"], sole_speaker=True)[0] == []      # two names: cannot be one person speaking


def test_timestamps_in_plain_text():
    raw = "Laura Example (00:05): Invented question?\nInvented Speaker (01:15): Invented answer one.\n[01:02:03] Invented Speaker: Invented answer two.\n(01:02:09) It carries on.\n" + more()
    sts, _ = parse(raw, "text", ["Invented Speaker"])
    assert [(s["t"], s["text"]) for s in sts[:2]] == [(75.0, "Invented answer one."), (3723.0, "Invented answer two. It carries on.")]


def cues(n=6, start=100):
    return "".join(f"\n00:{start // 60 + k:02d}:01.000 --> 00:{start // 60 + k:02d}:04.000\n<v {who}>{what} {k}.\n"
                   for k in range(n) for who, what in (("Laura Example", "Invented question"), ("Invented Speaker", "Invented further answer")))


VTT = """WEBVTT

1
00:00:01.000 --> 00:00:04.000
<v Laura Example>Invented question about invented prices?

2
00:00:05.500 --> 00:00:09.000
<v Invented Speaker>Invented prices rose 2.3 per cent.

3
00:00:09.000 --> 00:00:12.250
<v Invented Speaker>That is the lowest invented rate in five years.

4
00:01:10.000 --> 00:01:15.000
<v Invented Speaker>We also hired 40,000 invented nurses, and the invented waiting list fell to 7.2 million, which nobody invented expected.
""" + cues()


@pytest.mark.parametrize("own_reader", [False, True])
def test_vtt_with_voice_tags_and_times(monkeypatch, own_reader):
    if own_reader:                                                         # as if webvtt-py were not installed
        real = builtins.__import__
        monkeypatch.setattr(builtins, "__import__", lambda name, *a, **k: (_ for _ in ()).throw(ImportError(name)) if name == "webvtt" else real(name, *a, **k))
    sts, checked = parse(VTT.replace("Invented question 0.", "Invented question 0?"), "vtt", ["Invented Speaker"])
    assert [(s["t"], s["text"]) for s in sts[:2]] == [
        (5.5, "Invented prices rose 2.3 per cent. That is the lowest invented rate in five years."),
        (70.0, "We also hired 40,000 invented nurses, and the invented waiting list fell to 7.2 million, which nobody invented expected.")]
    assert sts[0]["context"] == {"label": "Laura Example", "text": "Invented question about invented prices?"} and checked.counts["Laura Example"] == 7


SRT = """1
00:00:01,000 --> 00:00:03,000
LAURA EXAMPLE: Invented question?

2
00:00:04,000 --> 00:00:07,500
INVENTED SPEAKER: Invented answer with 3 invented parts.

3
00:00:07,500 --> 00:00:09,000
Invented answer with 3 invented parts.

4
00:00:09,000 --> 00:00:12,000
It carries on in the next invented cue.
""" + "".join(f"\n{5 + 2 * k}\n00:01:{k:02d},000 --> 00:01:{k:02d},400\nLAURA EXAMPLE: Invented question {k}?\n\n{6 + 2 * k}\n00:01:{k:02d},500 --> 00:01:{k:02d},900\nINVENTED SPEAKER: Invented further answer {k}.\n" for k in range(6))


def test_srt_with_name_prefixes_and_repeated_lines():
    assert interviews.sniff(SRT) == "srt" and interviews.sniff(VTT) == "vtt" and interviews.sniff(TEXT) == "text"
    sts, _ = parse(SRT, "srt", ["Invented Speaker"])
    assert (sts[0]["t"], sts[0]["text"]) == (4.0, "Invented answer with 3 invented parts. It carries on in the next invented cue.")


def test_json_cues_and_captions_without_names():
    raw = json.dumps([{"text": "invented captions have no names", "start": 0.0, "duration": 2}, {"text": "and no full stops", "start": 2.0}])
    assert interviews.sniff(raw) == "json"
    assert parse(raw, "json", ["Invented Speaker"])[0] == []               # nobody is named: these words are nobody's
    sts, _ = parse(raw, "json", ["Invented Speaker"], sole_speaker=True)
    assert [(s["t"], s["speaker"], s["text"]) for s in sts] == [(0.0, "Invented Speaker", "invented captions have no names and no full stops")]
    second_voice = json.dumps([{"text": "invented captions"}, {"text": ">> and a second voice"}])
    assert parse(second_voice, "json", ["Invented Speaker"], sole_speaker=True)[0] == []


def test_captions_with_an_unnamed_change_of_speaker_are_refused():
    raw = VTT.replace("<v Laura Example>Invented question 3.", ">> Invented question 3.")
    sts, checked = parse(raw, "vtt", ["Invented Speaker"])
    assert sts == [] and "it is not clear who is speaking" in checked.refused


def test_html_page_keeps_the_article_and_drops_the_furniture():
    page = """<!DOCTYPE html><html><head><title>Invented</title><script>var x = "Invented Speaker: not this";</script></head><body>
    <nav>Invented Speaker: Invented menu</nav><main><h1>Invented speech</h1>
    <p>Laura Example: Invented question?</p><p>Invented Speaker: Invented answer &amp; 2 invented figures.</p>MORE</main>
    <footer>Invented Speaker: Invented footer</footer></body></html>""".replace("MORE", "".join(f"<p>{x}</p>" for x in more().splitlines()))
    assert interviews.sniff(page) == "html"
    sts, _ = parse(page, "html", ["Invented Speaker"])
    assert texts(sts) == ["Invented answer & 2 invented figures."] + [f"Invented further answer {k}." for k in range(1, 7)]


def test_statements_are_one_to_three_sentences_and_never_over_400_characters():
    after = " ".join(f"Invented further answer {k}." for k in range(1, 7))
    long = " ".join(f"Invented sentence number {n} is here to fill the invented page with words." for n in range(30))
    sts, _ = parse(f"Invented Speaker: {long}\n" + more(), "text", ["Invented Speaker"])
    assert len(sts) >= 16 and all(len(s["text"]) <= 400 for s in sts)
    assert all(1 <= len(interviews.sentences(s["text"])) <= 3 for s in sts)
    assert said(sts) == f"{long} {after}"                                   # nothing lost, nothing added
    run_on = ", ".join(["invented words with no full stop"] * 40)
    sts, _ = parse(f"Invented Speaker: {run_on}\n" + more(), "text", ["Invented Speaker"])
    assert len(sts) > 8 and all(len(s["text"]) <= 400 for s in sts)
    assert said(sts) == f"{run_on} {after}"


@pytest.mark.parametrize("text,n", [
    ("Invented growth was 4.2 per cent. It rose again.", 2),
    ("Mr. Example met Dr. Invented at No. 10 today.", 1),
    ("The invented U.S. figure fell. The U.K. one rose!", 2),
    ("Is that invented? Yes. No doubt.", 3),
    ("He said \"it is invented.\" Then he left.", 2),
    ("invented text with no capital. then more", 1),
])
def test_sentence_splitting(text, n):
    assert len(interviews.sentences(text)) == n


def test_entry_checks():
    good = {"title": "Invented", "date": "2026-11-30", "outlet": "Invented", "url": "https://invented.example/1", "speakers": ["Invented Speaker"], "licence": "open"}
    assert interviews.check_entry(good) == ""
    assert interviews.check_entry({**good, "labels": {"THE PRESIDENT": "Invented Speaker"}}) == ""
    for change in ({"licence": "free"}, {"speakers": "Invented Speaker"}, {"date": "30 November"}, {"url": "ftp://x"}, {"country": "FR"},
                   {"labels": ["THE PRESIDENT"]}, {"labels": {"THE PRESIDENT": "Invented Nobody"}}):
        assert interviews.check_entry({**good, **change})
    assert interviews.interview_id("https://invented.example/1").startswith("iv_") and len(interviews.interview_id("x")) == 15


# ---------------------------------------------------------------- the whole step

@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A stand-in repository: a ledger with two fact-checks and one series, and an empty queue."""
    monkeypatch.setenv("PL_FAKE_EMBED", "1")
    monkeypatch.setattr(common, "ROOT", tmp_path)
    monkeypatch.setattr(common, "today", lambda: "2026-12-24")
    ledger = tmp_path / "ledger"
    claims = [schema.claim(text="Invented unemployment is 4.2 per cent", speaker="Invented Speaker", rating_label="False", checker="Invented Checker",
                           url="https://checker.invented.example/1", reviewed_on="2026-11-01", country="UK"),
              schema.claim(text="Invented schools got 500 invented teachers", speaker="Invented Other", rating_label="True", checker="Invented Checker",
                           url="https://checker.invented.example/2", reviewed_on="2026-10-01", country="UK")]
    ledger_store.upsert_claims(claims, via="test", root=ledger)
    embed.build_index(ledger)
    common.write_json(ledger / "series" / "invented-uk-unemployment.json", {
        "key": "invented-uk-unemployment", "country": "UK", "name": "Invented unemployment rate", "publisher": "Invented statistics office",
        "page_url": "https://statistics.invented.example/unemployment", "units": "%", "frequency": "monthly", "caveats": "Invented caveat.",
        "aliases": ["unemployment", "unemployment rate"], "points": [["2025-10", 4.6], ["2026-10", 4.2], ["2026-11", 4.4]]})
    common.write_jsonl(ledger / "people" / "uk-commons.jsonl", [{
        "id": "uk:99999", "name": "Invented Speaker", "country": "UK", "level": "national", "body": "House of Commons", "area": "England",
        "roles": [{"body": "House of Commons", "start": "2019-12-12", "end": ""}]}, {
        "id": "uk:88888", "name": PERSON, "country": "UK", "level": "national", "body": "House of Commons", "area": "England", "ids": {"parliament": "77"},
        "roles": [{"body": "UK Government", "title": "Prime Minister", "start": "2026-07-20", "end": ""}, {"body": "President", "start": "2025-01-20", "end": ""}]}])
    (tmp_path / "transcripts").mkdir()
    (tmp_path / "transcripts" / "invented.txt").write_text(TEXT, encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "ai.yml").write_text(yaml.safe_dump({"limits": {"interviews": 3}, "similarity_floor": 0.72}))

    class Repo:
        root, config, queue = tmp_path, tmp_path / "config", tmp_path / "config" / "interviews.yml"

        @staticmethod
        def entry(**over):
            e = {"title": "Invented interview", "date": "2026-11-30", "outlet": "Invented Outlet", "url": "https://invented.example/interview-1",
                 "speakers": ["Invented Speaker"], "licence": "open", "transcript": "transcripts/invented.txt"}
            e.update(over)
            return {k: v for k, v in e.items() if v is not None}

        @staticmethod
        def official(layout, **over):
            """An entry for an invented session on one of the official sites."""
            return Repo.entry(**{"title": f"Invented session, {layout}", "date": DAY, "url": ADDRESS[layout], "transcript": ADDRESS[layout], "format": "html",
                                 "speakers": [PERSON], "country": "UK", "labels": LABELS[layout], **over})

        @staticmethod
        def files(url):
            """(work file, bare transcript) of a prepared session, or (None, None)."""
            name = f"{interviews.interview_id(url)}.json"
            return common.read_json(ledger / "ai" / "work" / "interviews" / name), common.read_json(ledger / "transcripts" / name)

        @staticmethod
        def run(*entries, http=None):
            Repo.queue.write_text(yaml.safe_dump(list(entries)))
            return interviews.prepare(ledger, Repo.queue, Repo.config, http)
    Repo.ledger = ledger
    return Repo


def test_candidates_are_looked_up_again_when_more_fact_checks_are_held_until_the_session_is_checked(repo, monkeypatch):
    """The first live run (24 December 2026) prepared eight sessions before there was a search index: their candidates have to come later."""
    folder = repo.ledger / "search"
    hidden = repo.ledger / "hidden"
    folder.rename(hidden)
    info = repo.run(repo.entry())
    assert info["prepared"] == 1 and info["problems"] == [interviews.NO_INDEX]
    work, script = repo.files("https://invented.example/interview-1")
    assert all(st["candidates"] == [] for st in work["statements"]) and work["source"]["fact_checks"] == 0
    assert repo.run(repo.entry())["unchanged"] == 1 and repo.files("https://invented.example/interview-1")[0] == work          # still no index: nothing changes

    hidden.rename(folder)
    info = repo.run(repo.entry())
    assert (info["unchanged"], info["looked_again"], info["problems"]) == (1, 1, [])
    again, same_script = repo.files("https://invented.example/interview-1")
    st = next(s for s in again["statements"] if "4.2 per cent" in s["text"])
    assert st["candidates"][0]["rating"] == "false" and again["source"]["fact_checks"] == 2
    assert again["digest"] == work["digest"] and same_script == script                                                          # the statements are the same
    assert "looked_again" not in repo.run(repo.entry())                                                                         # as many as last time

    ledger_store.upsert_claims([schema.claim(text="Invented schools got 500 new invented teachers", speaker="Invented Other", rating_label="False", checker="Invented Checker",
                                             url="https://checker.invented.example/3", reviewed_on="2026-12-01", country="UK")], via="test", root=repo.ledger, complete=False)
    embed.build_index(repo.ledger)
    common.write_json(repo.ledger / "interviews" / f"{again['id']}.json", {"id": again["id"]})                                  # it has been checked: left as it is
    assert "looked_again" not in repo.run(repo.entry())
    (repo.ledger / "interviews" / f"{again['id']}.json").unlink()
    assert repo.run(repo.entry())["looked_again"] == 1 and repo.files("https://invented.example/interview-1")[0]["source"]["fact_checks"] == 3


def test_prepare_writes_the_work_file_and_the_transcript(repo):
    info = repo.run(repo.entry())
    assert info["prepared"] == 1 and info["needs_transcript"] == info["refused"] == info["problems"] == []
    assert len(info["sessions"]) == 1 and "Turns per label: Laura Example 5, Invented Speaker 4 and 3 other labels (3)" in info["sessions"][0]
    assert "no date was found on the page" in info["sessions"][0] and "4.2" not in info["sessions"][0]
    iid = interviews.interview_id("https://invented.example/interview-1")
    work = common.read_json(repo.ledger / "ai" / "work" / "interviews" / f"{iid}.json")
    assert {k: work[k] for k in ("id", "title", "date", "outlet", "source_url", "licence", "country")} == {
        "id": iid, "title": "Invented interview", "date": "2026-11-30", "outlet": "Invented Outlet",
        "source_url": "https://invented.example/interview-1", "licence": "open", "country": "UK"}     # the country comes from the speaker
    assert work["speakers"] == [{"name": "Invented Speaker", "person_id": "uk:99999"}]
    st = next(s for s in work["statements"] if "4.2 per cent" in s["text"])
    assert st["has_figure"] is True
    assert st["candidates"] and st["candidates"][0]["rating"] == "false" and st["candidates"][0]["sim"] >= 0.72
    assert set(st["candidates"][0]) == {"claim_id", "sim", "text", "speaker", "rating", "rating_label", "checker", "url", "reviewed_on"}
    assert st["series"] == [{"key": "invented-uk-unemployment", "name": "Invented unemployment rate", "units": "%",
                             "page_url": "https://statistics.invented.example/unemployment",
                             "at_date": ["2026-10", 4.2], "year_earlier": ["2025-10", 4.6], "latest": ["2026-11", 4.4], "caveats": "Invented caveat."}]
    # a question is context under the label of whoever asked it: no statement, no candidates, no series, not in the bare transcript
    assert st["context"] == {"label": "Laura Example", "text": "And invented unemployment?"} and set(st["context"]) == {"label", "text"}
    assert all("question" not in s["text"] and s["speaker"] == "Invented Speaker" for s in work["statements"])
    script = common.read_json(repo.ledger / "transcripts" / f"{iid}.json")
    assert script["digest"] == work["digest"] and len(script["statements"]) == len(work["statements"])
    assert all(set(s) <= {"i", "t", "speaker", "text"} for s in script["statements"])                # no questions, no candidates
    assert common.read_json(repo.ledger / "ai" / "work" / "index.json")["interviews"] == [iid]


def test_prepare_is_idle_until_the_transcript_changes(repo):
    repo.run(repo.entry())
    iid = interviews.interview_id("https://invented.example/interview-1")
    path = repo.ledger / "ai" / "work" / "interviews" / f"{iid}.json"
    before = path.read_bytes()
    assert repo.run(repo.entry())["unchanged"] == 1 and path.read_bytes() == before
    (repo.root / "transcripts" / "invented.txt").write_text(TEXT + "Invented Speaker: One more invented sentence about 9 things.\n", encoding="utf-8")
    assert repo.run(repo.entry())["prepared"] == 1
    assert json.loads(path.read_bytes())["digest"] != json.loads(before)["digest"]


class Http:
    """A stand-in for the polite client: one page, or {address: page}, optionally reached through a redirect."""

    def __init__(self, text="", final=None, blocked=False, allow=True):
        self.page, self.final, self.blocked, self.allow, self.calls, self.asked = text, final, blocked, allow, [], []

    def allowed(self, url):
        return self.allow

    def get(self, url, **kw):
        self.calls.append(url)
        self.asked.append(kw)
        if self.blocked:
            raise common.Blocked("robots.txt disallows invented.example/t")
        if isinstance(self.page, dict) and url not in self.page:
            raise requests.HTTPError("404", response=type("Answer", (), {"status_code": 404})())
        page, final = self.page[url] if isinstance(self.page, dict) else self.page, self.final or url

        class R:
            text, encoding, apparent_encoding = page, "utf-8", "utf-8"
        R.url = final
        return R()


def test_what_cannot_be_read_is_reported_and_the_run_moves_on(repo):
    info = repo.run(
        repo.entry(url="https://invented.example/a", transcript=None),                                  # nothing to read
        repo.entry(url="https://www.youtube.com/watch?v=abcdefghijk", transcript=None),                 # a video link is not a transcript
        repo.entry(url="https://invented.example/b", transcript="http://invented.example/t"),           # not https
        repo.entry(url="https://invented.example/c", transcript="https://invented.example/t"),          # robots.txt says no
        repo.entry(url="https://invented.example/d", transcript="../outside.txt"),                      # outside the repository
        repo.entry(url="https://invented.example/e", audio="invented.mp3", transcript=None),            # speech-to-text is not built
        repo.entry(url="https://invented.example/f", speakers=["Invented Nobody"]),                     # no such speaker in the transcript
        repo.entry(url="https://invented.example/g", licence="public"),                                 # a bad entry
        repo.entry(),                                                                                    # and a good one, still prepared
        http=Http(blocked=True))
    assert info["prepared"] == 1 and len(info["needs_transcript"]) == 6
    assert all("needs a transcript" in n for n in info["needs_transcript"])
    reasons = " | ".join(info["needs_transcript"])
    for needle in ("no transcript given", "not a plain https address", "robots.txt disallows", "not in the repository", "speech-to-text is not built yet"):
        assert needle in reasons
    assert "`licence` must be open or excerpts" in " | ".join(info["problems"])
    assert len(info["refused"]) == 1 and "no turn by Invented Nobody was found" in info["refused"][0] and "add it to the entry's `labels`" in info["refused"][0]


PAGE = "<html><body><main><p>Laura Example: Invented question?</p><p>Invented Speaker: Invented answer about 4.2 per cent unemployment.</p>" + "".join(
    f"<p>{x}</p>" for x in more().splitlines()) + "</main></body></html>"


def test_https_transcript_is_fetched_once_through_the_polite_client(repo):
    http = Http(PAGE)
    e = repo.entry(transcript="https://www.gov.uk/government/speeches/invented")
    assert repo.run(e, http=http)["prepared"] == 1
    assert repo.run(e, http=http)["unchanged"] == 1 and http.calls == ["https://www.gov.uk/government/speeches/invented"]
    work, _ = repo.files(e["url"])
    assert work["statements"][0]["text"] == "Invented answer about 4.2 per cent unemployment." and work["licence"] == "open"


def test_a_redirect_is_followed_only_to_https_and_only_where_robots_allows(repo):
    e = repo.entry(transcript="https://www.gov.uk/government/speeches/invented")
    for http in (Http(PAGE, final="http://www.gov.uk/elsewhere"), Http(PAGE, final="https://elsewhere.invented.example/x", allow=False)):
        info = repo.run(e, http=http)
        assert info["prepared"] == 0 and "redirects to a page that may not be fetched" in info["needs_transcript"][0]
    assert repo.run(e, http=Http(PAGE, final="https://www.gov.uk/government/speeches/invented-moved"))["prepared"] == 1


def test_only_open_licence_entries_are_prepared_and_nothing_else_is_stored(repo):
    """A broadcast interview waits: this repository is public, so nothing of its transcript may be written anywhere."""
    http = Http(PAGE)
    info = repo.run(repo.entry(licence="excerpts"), repo.entry(url="https://invented.example/broadcast", licence="excerpts",
                                                                transcript="https://broadcaster.invented.example/t"), http=http)
    assert info["prepared"] == 0 and info["needs_transcript"] == [] and http.calls == []          # not even fetched
    assert len(info["waiting"]) == 2 and all("needs a transcript under an open licence" in w for w in info["waiting"])
    written = [f for f in repo.ledger.rglob("*") if f.is_file() and ("transcripts" in f.parts or "interviews" in f.parts)]
    assert written == []
    assert "Invented answer" not in "".join(f.read_text(errors="ignore") for f in (repo.ledger / "ai").rglob("*.json"))


# ---------------------------------------------------------------- the official sources, from the queue to the work file

DATA = interviews.data_address(ADDRESS["hansard"])


@pytest.mark.parametrize("layout", ["committee", "hansard", "compilation", "whitehouse"])
def test_an_official_page_becomes_a_work_file(repo, layout):
    turns = session(8)
    info = repo.run(repo.official(layout), http=Http(served(layout, write(turns, layout)[0])))
    assert info["prepared"] == 1 and info["refused"] == info["needs_transcript"] == info["problems"] == []
    work, script = repo.files(ADDRESS[layout])
    assert said(work["statements"]) == said(script["statements"]) == words_of(turns, "answers")
    assert work["speakers"] == [{"name": PERSON, "person_id": "uk:88888"}] and work["order"] == 1
    assert sum("context" in s for s in work["statements"]) == 8 and "ASKED" not in json.dumps(script)
    assert "ASKED" not in info["sessions"][0] and "no date" not in info["sessions"][0]
    if layout == "hansard":                                                # the data service was asked first and had no answer
        assert "read from the page, because Parliament's data service did not do: could not be fetched (the site answered 404)" in info["sessions"][0]


def test_hansard_is_read_from_the_data_service_when_it_answers(repo):
    turns = session(8)
    http = Http({DATA: json.dumps(answer(debate(turns)))})                 # the page itself is not even needed
    info = repo.run(repo.official("hansard"), http=http)
    assert info["prepared"] == 1 and "read from Parliament's data service" in info["sessions"][0]
    assert http.calls == [DATA] and http.asked == [{"robots": False}]      # a documented public API, not a web page
    assert said(repo.files(ADDRESS["hansard"])[0]["statements"]) == words_of(turns, "answers")
    assert repo.run(repo.official("hansard"), http=http)["unchanged"] == 1 and len(http.calls) == 1


def test_the_page_is_the_fallback_and_passes_the_same_gate(repo):
    turns = session(8)
    page = write(turns, "hansard")[0]
    nameless = json.dumps(answer([{**x, "MemberId": None} for x in debate(turns)]))
    info = repo.run(repo.official("hansard"), http=Http({DATA: nameless, ADDRESS["hansard"]: page}))
    assert info["prepared"] == 1 and "read from the page, because Parliament's data service did not do: no turn by" in info["sessions"][0]
    broken = write(turns, "hansard", lose=range(0, 16, 2))[0]              # every question has lost its label
    other = "https://hansard.parliament.uk/Commons/2026-11-24/debates/11111111-0000-4000-8000-000000000000/Engagements"
    info = repo.run(repo.official("hansard", url=other, transcript=other), http=Http({interviews.data_address(other): "<html>", other: broken}))
    assert info["prepared"] == 0 and len(info["refused"]) == 1 and "the answer is not JSON" in info["refused"][0]
    # a different day is settled by the data service alone: the page is not tried
    third = other.replace("1111", "2222")
    http = Http({interviews.data_address(third): json.dumps(answer(debate(turns), day="2026-11-25", ident=third.split("/")[-2])), third: page})
    info = repo.run(repo.official("hansard", url=third, transcript=third), http=http)
    assert "the page gives 25 November 2026, but the entry says 24 November 2026" in info["refused"][0] and len(http.calls) == 1


EVIDENCE = interviews.evidence_address(ADDRESS["committee"])


def test_committee_evidence_is_read_through_the_api_and_never_from_the_page(repo):
    """robots.txt keeps programs off committees.parliament.uk/oralevidence; Parliament offers the same transcripts to programs."""
    page = write(session(8), "committee", "list")[0]
    http = Http({EVIDENCE: evidence(page), ADDRESS["committee"]: page})
    info = repo.run(repo.official("committee"), http=http)
    assert info["prepared"] == 1 and "read through Parliament's Committees API" in info["sessions"][0]
    assert http.calls == [EVIDENCE] == ["https://committees-api.parliament.uk/api/OralEvidence/99999/Document/Html"] and http.asked == [{"robots": False}]
    assert repo.files(ADDRESS["committee"])[0]["source_url"] == ADDRESS["committee"]        # readers are sent to the page as before


@pytest.mark.parametrize("given,why", [
    ("<html>", "the answer is not JSON"), ("[]", "the answer holds no file"), (evidence("x", data=None, url="https://committees.parliament.uk/oralevidence/99999/html/"), "the answer holds no file"),
    (evidence("x", fileDataFormat="Pdf"), "the file in the answer is not a web page"), (evidence("x", data="not base64!"), "the file in the answer cannot be decoded"),
    (None, "the site answered 404"),
])
def test_an_answer_without_the_transcript_is_reported_and_nothing_else_is_tried(repo, given, why):
    http = Http({} if given is None else {EVIDENCE: given})
    info = repo.run(repo.official("committee"), http=http)
    assert info["prepared"] == 0 and why in info["needs_transcript"][0] and "Parliament's Committees API" in info["needs_transcript"][0]
    assert http.calls == [EVIDENCE] and stored(repo) == []                 # not the page, and not the address the answer points to


@pytest.mark.parametrize("body", ["Chloë’s £5".encode("utf-8"), b"\xef\xbb\xbf" + "Chloë’s £5".encode("utf-8"), "Chloë’s £5".encode("utf-16"),
                                  "Chloë’s £5".encode("cp1252"), b'<meta charset="windows-1252">' + "Chloë’s £5".encode("cp1252")])
def test_the_file_in_the_answer_is_read_in_its_own_alphabet(body):
    assert interviews.evidence_page(json.dumps({"data": base64.b64encode(body).decode()})).endswith("Chloë’s £5")


def stored(repo):
    return [f for f in repo.ledger.rglob("*") if f.is_file() and ("transcripts" in f.parts or "interviews" in f.parts)]


def test_a_refused_session_leaves_nothing_behind_and_says_why_without_its_words(repo):
    turns = session(8)
    page = {**served("committee", write(turns, "committee")[0]), **served("whitehouse", write(turns, "whitehouse", lose={4, 8, 12, 14})[0]),
            **served("compilation", write(session(3), "compilation")[0])}
    info = repo.run(repo.official("committee", date="2026-11-26"), repo.official("whitehouse"), repo.official("compilation"), http=Http(page))
    assert info["prepared"] == 0 and stored(repo) == []
    assert [r.split(": not prepared: ")[1] for r in info["refused"]] == [
        "the page gives 24 November 2026, but the entry says 26 November 2026. Turns per label: none. Note: read through Parliament's Committees API.",
        "only 4 usable turns by Invented Placeholder (at least 5 are needed); left out: followed by their own label again 4. Turns per label: THE PRESIDENT 8, Q 5.",
        "only 3 usable turns by Invented Placeholder (at least 5 are needed). Turns per label: Q 3, The President 3 and 1 other label (1)."]
    assert "ASKED" not in json.dumps(info) and "homes" not in json.dumps(info)
    assert common.read_json(repo.ledger / "ai" / "work" / "index.json")["interviews"] == []


@pytest.mark.parametrize("day,labels,why", [
    ("2026-07-19", {"The Prime Minister": PERSON}, "the roster does not give Invented Placeholder as prime minister on 19 July 2026"),
    ("2024-11-24", {"THE PRESIDENT": PERSON}, "the roster does not give Invented Placeholder as president on 24 November 2024"),
    ("2026-11-24", {"THE VICE PRESIDENT": PERSON}, "the roster does not give Invented Placeholder as vice president on 24 November 2026"),
])
def test_a_job_title_must_be_the_office_the_person_held_that_day(repo, day, labels, why):
    http = Http({})
    info = repo.run(repo.official("whitehouse", date=day, labels=labels), http=http)
    assert info["prepared"] == 0 and why in info["refused"][0] and http.calls == []         # settled before anything is fetched


def test_what_an_earlier_run_prepared_is_removed_when_the_gate_now_refuses(repo):
    entry = repo.official("committee")
    good, bad = write(session(8), "committee")[0], write(session(8), "committee", lose=range(0, 16, 2))[0]
    assert repo.run(entry, http=Http(served("committee", good)))["prepared"] == 1 and len(stored(repo)) == 2
    changed = {**entry, "title": "Invented session with a new title"}      # a changed entry is read again
    info = repo.run(changed, http=Http(served("committee", bad)))
    assert "What an earlier run had prepared was removed." in info["refused"][0] and stored(repo) == []
    # one that is already on the site is left for a person to look at
    repo.run(entry, http=Http(served("committee", good)))
    published = repo.ledger / "interviews" / f"{interviews.interview_id(entry['url'])}.json"
    common.write_json(published, {"id": published.stem})
    info = repo.run(changed, http=Http(served("committee", bad)))
    assert "needs to be looked at by hand" in info["refused"][0] and len(stored(repo)) == 3


def test_a_new_reader_reads_every_page_again(repo, monkeypatch):
    http = Http(served("committee", write(session(8), "committee")[0]))
    assert repo.run(repo.official("committee"), http=http)["prepared"] == 1
    digest = repo.files(ADDRESS["committee"])[0]["digest"]
    monkeypatch.setattr(interviews, "READER_VERSION", interviews.READER_VERSION + 1)
    assert repo.run(repo.official("committee"), http=http)["prepared"] == 1 and len(http.calls) == 2
    assert repo.files(ADDRESS["committee"])[0]["digest"] == digest         # the same words: what has been checked stays checked


def test_all_pages_are_fetched_by_one_polite_client(repo, monkeypatch):
    clients = []
    monkeypatch.setattr(common, "Http", lambda: clients.append(Http({a: b for k in ("committee", "compilation", "whitehouse") for a, b in served(k, write(session(8), k)[0]).items()})) or clients[-1])
    assert repo.run(*(repo.official(k) for k in ("committee", "compilation", "whitehouse")))["prepared"] == 3
    assert len(clients) == 1 and len(clients[0].calls) == 3
    assert [repo.files(ADDRESS[k])[0]["order"] for k in ("committee", "compilation", "whitehouse")] == [1, 2, 3]


# ---------------------------------------------------------------- the queue as it ships

def queue():
    return yaml.safe_load((common.CONFIG / "interviews.yml").read_text(encoding="utf-8"))


def test_every_session_in_the_queue_is_well_formed():
    entries = queue()
    assert len(entries) == 16 and len({interviews.interview_id(e["url"]) for e in entries}) == 16
    for e in entries:
        assert interviews.check_entry(e) == "" and e["licence"] == "open" and set(e) <= set(interviews.ENTRY_FIELDS)
        assert interviews.layout_for(e["transcript"]) != "plain"           # each comes from a source whose layout has a reader
        own = [name for name in e["labels"] if interviews.resolve(name, e["speakers"], e["labels"]) == e["speakers"][0]]
        assert own == list(e["labels"]) and interviews.offices_of(e["speakers"][0], e["labels"])
        assert interviews.layout_for(e["transcript"]) != "hansard" or interviews.data_address(e["transcript"])
        assert interviews.layout_for(e["transcript"]) != "committee" or interviews.evidence_address(e["transcript"])
        # an address that holds a date, and the title, must agree with the entry
        for found in re.findall(r"/(20\d\d)[-/](\d\d)[-/](\d\d)/", e["transcript"]) + re.findall(r"-(20\d\d)$", e["transcript"].rstrip("/")):
            assert "-".join(found) == e["date"] if isinstance(found, tuple) else found == e["date"][:4]
        assert interviews.find_dates(e["title"])[0][0] == e["date"]


def test_no_party_is_checked_ahead_of_the_others():
    party = {"Rishi Sunak": "Con", "Boris Johnson": "Con", "Theresa May": "Con", "David Cameron": "Con", "Andy Burnham": "Lab", "Keir Starmer": "Lab",
             "Joe Biden": "Dem", "Kamala Harris": "Dem", "Barack Obama": "Dem", "Donald Trump": "Rep"}
    entries = queue()
    order = [party[e["speakers"][0]] for e in entries]
    assert order == ["Con", "Dem", "Lab", "Rep"] * 4                       # the four groups take turns
    for group in set(order):
        dates = [e["date"] for e, g in zip(entries, order) if g == group]
        assert dates == sorted(dates, reverse=True)                        # newest first within each


def test_the_roster_confirms_every_office_in_the_queue():
    people = interviews.People(common.LEDGER)
    for e in queue():
        name = e["speakers"][0]
        pid = people.find(name, e["country"], e["date"])
        assert pid and all(people.held(pid, office, e["date"]) for office in interviews.offices_of(name, e["labels"])), name
        assert interviews.layout_for(e["transcript"]) != "hansard" or people.member(pid)            # needed to know him in Hansard's data

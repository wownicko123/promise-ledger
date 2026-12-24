"""Transcript intake: plain text with speaker names, .vtt, .srt, JSON cues and web pages become
numbered statements by the listed speakers. Every speaker and sentence here is invented.

(tests/test_interviews.py is the browser test of the interviews page and belongs to the page builder.)
"""
import builtins
import json

import pytest
import yaml

import common
import embed
import interviews
import ledger as ledger_store
import schema

TEXT = """Invented transcript of an invented interview
Note: this invented transcript has been lightly edited.

Laura Example: Invented question one. How many invented homes were built last year?
Invented Speaker: We built 200,000 invented homes last year. That is the highest invented figure since 2008. [Applause]
Look: nobody invented thought it could be done.
Laura Example: And invented unemployment?
INVENTED SPEAKER (Lab): Invented unemployment is 4.2 per cent. Mr. Example knows that. It was 4.6 per cent a year ago, and the invented U.S. rate is higher.
Audience Member: This invented remark is from someone else.
Speaker: The invented surname alone is enough.
"""


def texts(statements):
    return [s["text"] for s in statements]


def test_plain_text_with_speaker_prefixes():
    sts, unknown = interviews.parse(TEXT, "text", ["Invented Speaker"])
    assert all(s["speaker"] == "Invented Speaker" for s in sts)
    assert [s["i"] for s in sts] == list(range(len(sts)))
    joined = " ".join(texts(sts))
    # the interviewer, the audience member, the heading and the editor's note are not statements
    for other in ("Invented question", "someone else", "lightly edited", "Invented transcript of"):
        assert other not in joined
    assert "nobody invented thought it could be done" in joined            # "Look:" is the same person carrying on
    assert "Applause" not in joined
    assert "The invented surname alone is enough." in joined               # "Speaker:" is the listed speaker's surname
    assert sts[0]["context"] == "Invented question one. How many invented homes were built last year?"
    second = next(s for s in sts if "4.2 per cent" in s["text"])
    assert second["context"] == "And invented unemployment?"
    assert "Mr. Example knows that." in second["text"]                     # a title does not end a sentence
    assert "U.S. rate is higher." in joined
    assert unknown == ["Laura Example", "Audience Member"]
    assert all(0 < len(s["text"]) <= 400 for s in sts)


def test_labels_map_names_a_role_and_other_roles_stay_other_people():
    raw = "THE PRESIDENT: The invented economy grew 3 percent.\nQ: Invented question?\nTHE PRESIDENT: Invented answer about 5 million jobs.\nMR. OTHER: Invented aside.\n"
    sts, unknown = interviews.parse(raw, "text", ["Invented President"], {"THE PRESIDENT": "Invented President"})
    assert texts(sts) == ["The invented economy grew 3 percent.", "Invented answer about 5 million jobs."]
    assert sts[1]["context"] == "Invented question?" and unknown == ["Q", "MR. OTHER"]
    none, unknown = interviews.parse(raw, "text", ["Invented President"])   # without the map a job title is never guessed at
    assert none == [] and "THE PRESIDENT" in unknown


def test_text_without_any_names_is_unattributed_unless_the_entry_says_one_person_spoke():
    raw = "Invented opening line of a speech. It has no speaker names at all.\n\nInvented second paragraph with 12 invented points.\n"
    sts, _ = interviews.parse(raw, "text", ["Invented Speaker"])
    assert sts and all(s["speaker"] == "" for s in sts)
    sts, _ = interviews.parse(raw, "text", ["Invented Speaker"], sole_speaker=True)
    assert all(s["speaker"] == "Invented Speaker" for s in sts)
    sts, _ = interviews.parse(raw, "text", ["Invented Speaker", "Invented Other"], sole_speaker=True)
    assert all(s["speaker"] == "" for s in sts)                            # two names: cannot be one person speaking


def test_timestamps_in_plain_text():
    raw = "Laura Example (00:05): Invented question?\nInvented Speaker (01:15): Invented answer one.\n[01:02:03] Invented Speaker: Invented answer two.\n"
    sts, _ = interviews.parse(raw, "text", ["Invented Speaker"])
    assert [(s["t"], s["text"]) for s in sts] == [(75.0, "Invented answer one."), (3723.0, "Invented answer two.")]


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
"""


@pytest.mark.parametrize("own_reader", [False, True])
def test_vtt_with_voice_tags_and_times(monkeypatch, own_reader):
    if own_reader:                                                         # as if webvtt-py were not installed
        real = builtins.__import__
        monkeypatch.setattr(builtins, "__import__", lambda name, *a, **k: (_ for _ in ()).throw(ImportError(name)) if name == "webvtt" else real(name, *a, **k))
    sts, unknown = interviews.parse(VTT, "vtt", ["Invented Speaker"])
    assert [(s["t"], s["text"]) for s in sts] == [
        (5.5, "Invented prices rose 2.3 per cent. That is the lowest invented rate in five years."),
        (70.0, "We also hired 40,000 invented nurses, and the invented waiting list fell to 7.2 million, which nobody invented expected.")]
    assert sts[0]["context"] == "Invented question about invented prices?" and unknown == ["Laura Example"]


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
"""


def test_srt_with_name_prefixes_and_repeated_lines():
    assert interviews.sniff(SRT) == "srt" and interviews.sniff(VTT) == "vtt" and interviews.sniff(TEXT) == "text"
    sts, _ = interviews.parse(SRT, "srt", ["Invented Speaker"])
    assert [(s["t"], s["text"]) for s in sts] == [(4.0, "Invented answer with 3 invented parts. It carries on in the next invented cue.")]


def test_json_cues_and_captions_without_names():
    raw = json.dumps([{"text": "invented captions have no names", "start": 0.0, "duration": 2}, {"text": "and no full stops", "start": 2.0}])
    assert interviews.sniff(raw) == "json"
    sts, _ = interviews.parse(raw, "json", ["Invented Speaker"])
    assert [(s["t"], s["speaker"], s["text"]) for s in sts] == [(0.0, "", "invented captions have no names and no full stops")]


def test_html_page_keeps_the_article_and_drops_the_furniture():
    page = """<!DOCTYPE html><html><head><title>Invented</title><script>var x = "Invented Speaker: not this";</script></head><body>
    <nav>Invented Speaker: Invented menu</nav><main><h1>Invented speech</h1>
    <p>Laura Example: Invented question?</p><p>Invented Speaker: Invented answer &amp; 2 invented figures.</p></main>
    <footer>Invented Speaker: Invented footer</footer></body></html>"""
    assert interviews.sniff(page) == "html"
    sts, _ = interviews.parse(page, "html", ["Invented Speaker"])
    assert texts(sts) == ["Invented answer & 2 invented figures."]


def test_statements_are_one_to_three_sentences_and_never_over_400_characters():
    long = "Invented Speaker: " + " ".join(f"Invented sentence number {n} is here to fill the invented page with words." for n in range(30))
    sts, _ = interviews.parse(long, "text", ["Invented Speaker"])
    assert len(sts) >= 10 and all(len(s["text"]) <= 400 for s in sts)
    assert all(1 <= len(interviews.sentences(s["text"])) <= 3 for s in sts)
    assert " ".join(texts(sts)) == long.split(": ", 1)[1]                   # nothing lost, nothing added
    run_on = "Invented Speaker: " + ", ".join(["invented words with no full stop"] * 40)
    sts, _ = interviews.parse(run_on, "text", ["Invented Speaker"])
    assert len(sts) > 2 and all(len(s["text"]) <= 400 for s in sts)
    assert " ".join(texts(sts)) == run_on.split(": ", 1)[1]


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
    for change in ({"licence": "free"}, {"speakers": "Invented Speaker"}, {"date": "30 November"}, {"url": "ftp://x"}, {"country": "FR"}):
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
        "roles": [{"body": "House of Commons", "start": "2019-12-12", "end": ""}]}])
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
        def run(*entries, http=None):
            Repo.queue.write_text(yaml.safe_dump(list(entries)))
            return interviews.prepare(ledger, Repo.queue, Repo.config, http)
    Repo.ledger = ledger
    return Repo


def test_prepare_writes_the_work_file_and_the_transcript(repo):
    info = repo.run(repo.entry())
    assert info["prepared"] == 1 and info["needs_transcript"] == []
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
    """A stand-in for the polite client: one page, optionally reached through a redirect."""

    def __init__(self, text="", final=None, blocked=False, allow=True):
        self.page, self.final, self.blocked, self.allow, self.calls = text, final, blocked, allow, []

    def allowed(self, url):
        return self.allow

    def get(self, url, **kw):
        self.calls.append(url)
        if self.blocked:
            raise common.Blocked("robots.txt disallows invented.example/t")
        page, final = self.page, self.final or url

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
    problems = " | ".join(info["problems"])
    assert "no statements by the listed speakers" in problems and "Add `labels:`" in problems and "`licence` must be open or excerpts" in problems


PAGE = "<html><body><main><p>Laura Example: Invented question?</p><p>Invented Speaker: Invented answer about 4.2 per cent unemployment.</p></main></body></html>"


def test_https_transcript_is_fetched_once_through_the_polite_client(repo):
    http = Http(PAGE)
    e = repo.entry(transcript="https://www.gov.uk/government/speeches/invented")
    assert repo.run(e, http=http)["prepared"] == 1
    assert repo.run(e, http=http)["unchanged"] == 1 and http.calls == ["https://www.gov.uk/government/speeches/invented"]
    work = common.read_json(repo.ledger / "ai" / "work" / "interviews" / f"{interviews.interview_id(e['url'])}.json")
    assert [s["text"] for s in work["statements"]] == ["Invented answer about 4.2 per cent unemployment."] and work["licence"] == "open"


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


def test_the_shipped_queue_is_empty_and_valid():
    queue = yaml.safe_load((common.CONFIG / "interviews.yml").read_text(encoding="utf-8"))
    assert queue == []

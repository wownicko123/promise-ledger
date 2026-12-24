"""The commitment finder: which sentences it offers, whose they are, and what it leaves out.
Every name, figure and quotation here is invented."""
import re

import pytest
import tiny_pdf
import yaml

import common
import documents
import reading

FILL = "Invented filler sentence about nothing in particular. "
GOVERNOR = {"url": "https://governor.invented.example/address", "title": "Invented State of the State 2026", "country": "US", "level": "state", "area": "TX",
            "office": "Governor of Texas", "made_by": "Pat Example", "party": "R", "date": "2026-01-13", "licence": "open"}
CABINET = {"url": "https://office.invented.example/speech", "title": "Invented programme speech", "country": "UK", "gov": "uk-invented", "made_by": "Sam Sample",
           "date": "2024-07-17", "licence": "open"}
MANIFESTO = {"url": "https://party.invented.example/manifesto", "title": "Invented manifesto 2024", "country": "UK", "gov": "uk-invented", "made_by": "Labour Party",
             "date": "2024-06-13", "licence": "party"}
GOVERNMENTS = [{"key": "uk-invented", "country": "UK", "label": "Invented 2024 to now", "leader": "Sam Sample", "party": "Lab", "start": "2024-07-05", "end": ""},
               {"key": "us-invented", "country": "US", "label": "Invented US", "leader": "Robin Placeholder", "party": "D", "start": "2021-01-20", "end": ""}]
BY_KEY = {g["key"]: g for g in GOVERNMENTS}


def found(entry, text, html=False, journal=False):
    """The commitments in a text, as {quote: where}."""
    doc = reading.from_html(text) if html else reading.from_text(text)
    who, problem = documents.maker(entry, BY_KEY)
    assert problem == ""
    hits, _n = documents.commitments(doc, who, documents.Voice(who, BY_KEY), journal)
    return {h["quote"]: h["where"] for h in hits}


def score(entry, sentence):
    who, _ = documents.maker(entry, BY_KEY)
    return documents.weigh(sentence, who, documents._patterns(who))


# ---------------------------------------------------------------- which sentences commit the speaker to something

@pytest.mark.parametrize("entry,sentence", [
    (GOVERNOR, "We will build 5,000 invented homes for veterans by 2028."),
    (GOVERNOR, "I will veto any bill that raises the invented sales tax."),
    (GOVERNOR, "We're going to cut the invented income tax to 3 percent within five years."),
    (GOVERNOR, "That is why we will hire 1,000 new invented troopers."),
    (GOVERNOR, "I am asking the legislature to act, and I will sign the Invented Water Act this session."),
    (CABINET, "My Government will introduce a Bill to ban invented fees."),
    (CABINET, "My Ministers will bring forward proposals to reform the invented courts."),
    (CABINET, "Legislation will be introduced to give invented renters new rights."),
    (CABINET, "A Bill will be brought forward to strengthen the powers of the Invented Water Regulator."),
    (CABINET, "The new invented railway will be delivered by 2028."),
    (CABINET, "We commit to opening 40 invented hospitals."),
    (CABINET, "I pledge to halve invented waiting lists by the end of the Parliament."),
    (CABINET, "We will not raise the invented tax."),
    (MANIFESTO, "Labour will set up an invented energy company, and will end the invented levy."),
    (GOVERNOR, "There will be no increase in the invented fuel tax."),
    (GOVERNOR, "We will repeal Inventedcare."), (GOVERNOR, "We will build an invented border wall.")])
def test_a_commitment_is_found(entry, sentence):
    assert score(entry, sentence) is not None


@pytest.mark.parametrize("entry,sentence", [
    (GOVERNOR, "We will never forget the invented flood."), (GOVERNOR, "We will see what the invented vote brings."), (GOVERNOR, "I will be brief tonight."),
    (GOVERNOR, "I will never stop thanking our 5,000 invented first responders."), (GOVERNOR, "Will we build 5,000 invented homes by 2028?"),
    (GOVERNOR, "They said we would never build 5,000 invented homes by 2028."), (GOVERNOR, "We did not cut 200 invented schools last year."),
    (GOVERNOR, "If the legislature sends me 12 invented bills, we will celebrate."), (GOVERNOR, "Critics say we will miss the 2028 invented target."),
    (GOVERNOR, "I am proposing $50 million for invented rural clinics."), (GOVERNOR, "My budget includes $200 million for invented water pipes."),
    (GOVERNOR, "We will cut taxes."), (GOVERNOR, "There will be no more excuses."), (CABINET, "Other measures will be laid before you."),
    (GOVERNOR, "I hope we will pass 20 invented bills this year."), (GOVERNOR, "We will win the future."), (GOVERNOR, "Together, we will write the next invented chapter."),
    (CABINET, "The OBR forecasts that invented borrowing will fall by £4 billion by 2028."), (CABINET, "Inflation will fall to 2% by 2026."),
    (CABINET, "I will now turn to the public finances, which will improve by £4 billion in 2028."), (CABINET, "We will deliver it."),
    (MANIFESTO, "The Conservatives will cut 5,000 invented nurses by 2028."), (MANIFESTO, "The Conservative government will raise the invented tax by 2 per cent.")])
def test_what_is_not_the_makers_commitment_is_left_out(entry, sentence):
    assert score(entry, sentence) is None


def test_the_more_a_sentence_can_be_tested_the_higher_it_stands():
    assert score(GOVERNOR, "We will help invented families.") is None
    order = ["We will build new invented homes.", "We will build 5,000 invented homes.",
             "We will build 5,000 invented homes by 2028.", "We will build 5,000 invented homes by 2028 under the Invented Housing Act."]
    scores = [score(GOVERNOR, s) for s in order]
    assert scores == sorted(scores) and len(set(scores)) == len(scores), scores


# ---------------------------------------------------------------- whose words they are

RELEASE = f"""<html><head><title>Governor Example unveils invented plan</title></head><body><main><article><h1>Governor Example unveils invented plan</h1>
<p>January 13, 2026</p><p>{FILL * 6}The administration will invest $40 million in invented roads by 2028.</p>
<p>“We will build 5,000 invented homes by 2028,” Governor Example said. “And we will cut the invented fee to $10.”</p>
<p>“We will open 12 invented stores across the state by 2027,” said Jane Roe, chief executive of Invented Stores.</p>
<p>Lieutenant Governor Sam Other said: “We will recruit 900 invented officers by 2029.”</p>
<p>John Doe, president of the Invented Union, said:</p><p>“We will train 700 invented apprentices this year.</p>
<p>The Governor added: “I will sign the Invented Water Act<sup>3</sup> this session.”</p>
<h2>Schools</h2><p>We will:</p><ul><li>Repeal the invented school levy</li><li>Protect what matters most</li></ul></article></main></body></html>"""


def test_a_press_release_gives_only_the_makers_own_words():
    got = found(GOVERNOR, RELEASE, html=True)
    assert set(got) == {"The administration will invest $40 million in invented roads by 2028.", "We will build 5,000 invented homes by 2028",
                        "And we will cut the invented fee to $10.", "I will sign the Invented Water Act this session.", "Repeal the invented school levy"}
    assert got["Repeal the invented school levy"] == "Schools, after “We will:”"          # a list item says what it hangs on
    doc = reading.from_html(RELEASE)
    assert all(doc.quote_problem(q) == "" for q in got)                                   # each is in the document, word for word


TRANSCRIPT = """The President. Three years ago we began. We will build 500 miles of invented road by early 2027.

Audience members. We will have four more years by 2028!

The President. Thank you. We will hire 10,000 invented officers. """ + FILL * 20 + """

Representative Jane Other. We will stop you by 2026, and we will cut 40 invented offices!

The President. We will cut the invented tax by $4 billion within 2 years."""


def test_a_transcript_gives_only_what_stands_under_the_makers_own_name():
    got = found({**CABINET, "country": "US", "gov": "us-invented", "made_by": "Robin Placeholder"}, TRANSCRIPT)
    assert set(got) == {"We will build 500 miles of invented road by early 2027.", "We will hire 10,000 invented officers.",
                        "We will cut the invented tax by $4 billion within 2 years."}


def test_a_heading_with_a_colon_is_not_a_speaker():
    got = found(GOVERNOR, f"Water Infrastructure: We will replace 1,000 miles of invented pipe within ten years, and we will do it here in the state.\n\n{FILL * 12}")
    assert list(got) == ["Water Infrastructure: We will replace 1,000 miles of invented pipe within ten years, and we will do it here in the state."]


def test_a_legislatures_journal_gives_only_the_address():
    address = "\n\n".join([f"This year we will invest ${10 + n} million in invented project {n}, and I will send you the bill. {FILL * 2}You know why we need it." for n in range(30)])
    minutes = "\n\n".join(f"On motion of Senator Invented, the Senate took up H.B. {n}. The clerk will print {n} copies by 2027. The bill was read." for n in range(20))
    text = (f"{minutes}\n\nJOINT ASSEMBLY\n\nGovernor Example then delivered the State of the State address as follows:\n\n{address}\n\nGod bless you all.\n\n"
            f"Senator Other, on a point of order: we will sue by 2027.\n\n{minutes}")
    got = found(GOVERNOR, text, journal=True)
    assert len(got) == 30 and all(q.startswith("This year we will invest $") for q in got)
    maine = text.replace("Governor Example then delivered the State of the State address as follows:", "Governor Example then addressed the Convention.")
    assert found(GOVERNOR, maine, journal=True) == got                                     # as Maine's record introduces it
    who, _ = documents.maker(GOVERNOR, BY_KEY)
    with pytest.raises(reading.Unreadable, match="told apart|address"):                    # nothing at all when it cannot be told apart
        documents.commitments(reading.from_text(minutes), who, documents.Voice(who, BY_KEY), True)


# ---------------------------------------------------------------- what the list says about a document

def test_who_made_it_comes_from_the_list_for_governments_and_for_places():
    who, problem = documents.maker(CABINET, BY_KEY)
    assert problem == "" and (who["gov"], who["level"], who["party"], who["government"]) == ("uk-invented", "national", "Lab", "")
    who, problem = documents.maker(GOVERNOR, BY_KEY)
    assert problem == "" and (who["gov"], who["level"], who["area"], who["party"]) == ("", "state", "TX", "R")
    assert who["government"] == "Governor of Texas, Pat Example" and documents.owner(who) == "US-TX"
    who, _ = documents.maker({**GOVERNOR, "country": "UK", "level": "devolved", "area": "Wales", "office": "Welsh Government", "made_by": "Welsh Government"}, BY_KEY)
    assert who["government"] == "Welsh Government"
    for wrong in ({"area": "Texas"}, {"office": ""}, {"level": "national"}, {"made_by": ""}, {"country": "FR"}):
        assert documents.maker({**GOVERNOR, **wrong}, BY_KEY)[1], wrong
    assert documents.maker({**CABINET, "country": "US"}, BY_KEY)[1]                        # the government belongs to the other country


def test_a_date_known_only_to_the_month_or_year_stands_as_its_first_day_and_says_so():
    assert documents.made_on("2026-09-15") == ("2026-09-15", "")
    assert documents.made_on("2026-09") == ("2026-09-01", "only the month is known, September 2026: its first day stands for it")
    assert documents.made_on("2025") == documents.made_on(2025) == ("2025-01-01", "only the year is known, 2025: its first day stands for it")
    assert documents.made_on("soon") == ("", "")


def test_the_date_check_says_where_the_date_is():
    page = reading.from_html(f'<html><head><meta property="article:modified_time" content="2026-01-15T00:00"></head><body><main><p>January 13, 2026</p><p>{FILL * 9}</p></main></body></html>')
    assert documents.date_check(page, "2026-01-13")[0] == "page" and documents.date_check(page, "2026-01")[0] == "page" and documents.date_check(page, 2026)[0] == "page"
    assert documents.date_check(page, "2026-01-15")[0] == "code"                           # only in the page's own data
    assert documents.date_check(page, "2026-02-01") == ("no", ["2026-01-13", "2026-01-15"]) and documents.date_check(page, "")[0] == ""


def test_the_real_list_can_be_used_as_it_stands():
    entries, governments = documents.load(), documents.load_governments()
    assert len({e["url"] for e in entries}) == len(entries) >= 90
    for e in entries:
        who, problem = documents.maker(e, governments)
        assert problem == "" and who["made_on"] and who["title"], e["url"]
        assert e.get("licence") in ("open", "party") and reading.address(e["url"]).startswith("https://"), e["url"]
        assert not set(e) - {"url", "title", "country", "gov", "level", "area", "office", "made_by", "party", "date", "licence", "journal", "format", "text", "pages"}, e
        assert not re.search(r"politifact|fullfact", e["url"])
    states = {e["area"] for e in entries if e.get("level") == "state"}
    assert len(states) == 50 and sorted(e["area"] for e in entries if e.get("level") == "devolved") == ["Northern Ireland", "Scotland", "Wales"]


# ---------------------------------------------------------------- the run

class Site:
    def __init__(self, pages):
        self.pages, self.count, self.asked = pages, 0, []

    def allowed(self, url):
        return True

    def get(self, url, **_kw):
        self.count += 1
        self.asked.append(url)
        got = self.pages.get(url)
        if got is None:
            raise RuntimeError(f"404 for {url}")
        kind = "application/pdf" if got[:5] == b"%PDF-" else "text/html"
        return type("R", (), {"content": got, "headers": {"Content-Type": kind}, "status_code": 200, "url": url})()


def speech(date, *commitments, n=0):
    lines = list(commitments) + [f"We will build {100 + k} invented homes in invented district {k} by 2028." for k in range(n)]
    return f"<html><body><main><p>{date}</p><p>{FILL * 8}</p>{''.join(f'<p>{FILL}{c}</p>' for c in lines)}</main></body></html>".encode()


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT", tmp_path)
    monkeypatch.setattr(common, "today", lambda: "2026-12-24")
    config, ledger = tmp_path / "config", tmp_path / "ledger"
    config.mkdir()
    (config / "governments.yml").write_text(yaml.safe_dump(GOVERNMENTS))

    def go(entries, pages, limits=None, per=None, **kw):
        (config / "documents.yml").write_text(yaml.safe_dump(entries))
        (config / "ai.yml").write_text(yaml.safe_dump({"limits": limits or {}, "candidates_per_document": per or {}}))
        info = documents.run(ledger, config, Site(pages), **kw)
        return info, {d["url"]: d for d in (common.read_json(ledger / "ai" / "work" / "documents.json") or {"documents": []})["documents"]}
    go.ledger, go.root = ledger, tmp_path
    return go


def test_the_work_file_holds_the_candidates_and_never_the_document(desk):
    pdf = tiny_pdf.make([["Invented programme for government, 17 July 2024", FILL[:-1], "We will plant one million invented trees by 2029 in every one of the", "invented counties of this land."],
                         [FILL[:-1]] * 7 + ["We will cut the invented fee by 5 per cent."]])
    pages = {GOVERNOR["url"]: speech("January 13, 2026", "We will hire 300 invented nurses by 2027."), CABINET["url"]: pdf}
    info, rows = desk([GOVERNOR, CABINET, MANIFESTO], pages)
    one = rows[GOVERNOR["url"]]
    assert {k: v for k, v in one.items() if k != "candidates"} == {
        "url": GOVERNOR["url"], "title": GOVERNOR["title"], "country": "US", "gov": "", "level": "state", "area": "TX", "office": "Governor of Texas", "made_by": "Pat Example",
        "party": "R", "date": "2026-01-13", "licence": "open", "read": True, "why_not": "", "sentences": 11, "found": 1}
    assert one["candidates"] == [{"id": common.make_id("d", GOVERNOR["url"], "We will hire 300 invented nurses by 2027."), "quote": "We will hire 300 invented nurses by 2027.", "where": ""}]
    two = {c["quote"]: c["where"] for c in rows[CABINET["url"]]["candidates"]}
    assert two == {"We will plant one million invented trees by 2029 in every one of the invented counties of this land.": "page 1 of the PDF",
                   "We will cut the invented fee by 5 per cent.": "page 2 of the PDF"}
    gone = rows[MANIFESTO["url"]]
    assert gone["read"] is False and gone["why_not"] == "the site answered 404" and gone["candidates"] == [] and gone["party"] == "Lab"
    assert "Invented filler" not in "".join(p.read_text(encoding="utf-8") for p in desk.ledger.rglob("*") if p.is_file())
    # the report says, for each document, what was seen
    assert (info["documents"], info["read"], info["not_read"], info["offered"]) == (3, 2, 1, 3)
    said = info["each"]["TX: Invented State of the State 2026"]
    assert "HTTP 200" in said and "11 sentences" in said and "1 commitments" in said and "its date is on the page" in said and "1 offered" in said
    assert "the site answered 404" in info["each"]["uk-invented: Invented manifesto 2024"]


def test_a_date_that_is_not_on_the_page_is_a_warning_and_not_a_failure(desk):
    info, rows = desk([{**GOVERNOR, "date": "2025-01-20"}], {GOVERNOR["url"]: speech("January 13, 2026", "We will hire 300 invented nurses by 2027.")})
    assert rows[GOVERNOR["url"]]["read"] and len(rows[GOVERNOR["url"]]["candidates"]) == 1
    assert any("DATE NOT FOUND: the list says 2025-01-20, the page shows 2026-01-13" in w for w in info["warnings"])


def test_what_is_in_the_register_or_was_passed_over_is_not_offered_again(desk):
    pages = {GOVERNOR["url"]: speech("January 13, 2026", n=4)}
    _, rows = desk([GOVERNOR], pages)
    first, second, *rest = rows[GOVERNOR["url"]]["candidates"]
    common.write_jsonl(desk.ledger / "promises.jsonl", [{"id": "p_1", "gov": "", "country": "US", "area": "TX", "quote": first["quote"].upper()},
                                                        {"id": "p_2", "gov": "", "country": "US", "area": "OH", "quote": rest[0]["quote"]}])      # another state's
    common.write_jsonl(desk.ledger / "ai" / "considered.jsonl", [{"id": second["id"], "date": "2026-12-23"}])
    _, rows = desk([GOVERNOR], pages)
    assert [c["id"] for c in rows[GOVERNOR["url"]]["candidates"]] == [c["id"] for c in rest]


def test_an_open_document_goes_on_to_its_next_best_and_a_party_document_does_not(desk):
    pages = {GOVERNOR["url"]: speech("January 13, 2026", n=9), MANIFESTO["url"]: speech("13 June 2024", n=9)}
    per = {"open": 4, "party": 3}
    _, rows = desk([GOVERNOR, MANIFESTO], pages, per=per)
    offered = {u: [c["id"] for c in rows[u]["candidates"]] for u in pages}
    assert {u: len(v) for u, v in offered.items()} == {GOVERNOR["url"]: 4, MANIFESTO["url"]: 3}
    common.write_jsonl(desk.ledger / "ai" / "considered.jsonl", [{"id": i, "date": "2026-12-24"} for v in offered.values() for i in v])
    _, rows = desk([GOVERNOR, MANIFESTO], pages, per=per)
    again = {u: [c["id"] for c in rows[u]["candidates"]] for u in pages}
    assert len(again[GOVERNOR["url"]]) == 4 and not set(again[GOVERNOR["url"]]) & set(offered[GOVERNOR["url"]])
    assert again[MANIFESTO["url"]] == []                       # three was all this party's document will ever give


def test_the_runs_places_are_shared_out_so_that_everybody_gets_a_turn(desk):
    ohio = {**GOVERNOR, "url": "https://governor.invented.example/ohio", "area": "OH", "office": "Governor of Ohio", "made_by": "Alex Other"}
    pages = {GOVERNOR["url"]: speech("January 13, 2026", n=30), ohio["url"]: speech("January 13, 2026", n=30), CABINET["url"]: speech("17 July 2024", n=2)}
    _, rows = desk([GOVERNOR, ohio, CABINET], pages, limits={"candidates": 12})
    assert sorted(len(r["candidates"]) for r in rows.values()) == [2, 5, 5]
    # the one that has had the most dealt with stands at the back of the queue
    common.write_jsonl(desk.ledger / "ai" / "considered.jsonl", [{"id": c["id"], "date": "2026-12-24"} for c in rows[GOVERNOR["url"]]["candidates"]])
    _, rows = desk([GOVERNOR, ohio, CABINET], pages, limits={"candidates": 5})
    assert {u: len(r["candidates"]) for u, r in rows.items()} == {GOVERNOR["url"]: 1, ohio["url"]: 2, CABINET["url"]: 2}


def test_candidates_are_spread_over_the_document():
    hits = [{"quote": str(n), "score": 9 if n < 50 else 1, "at": n} for n in range(100)]
    got = [h["at"] for h in documents.spread(hits, 20)]
    assert sum(1 for n in got if n >= 50) == 10                # the second half gets its share although every sentence in the first scores more


def test_a_document_that_cannot_be_read_today_keeps_what_it_offered(desk, monkeypatch):
    pages = {GOVERNOR["url"]: speech("January 13, 2026", n=2), CABINET["url"]: speech("17 July 2024", n=2)}
    _, before = desk([GOVERNOR, CABINET], pages)
    monkeypatch.setattr(common, "today", lambda: "2027-01-24")                              # the cached copy is too old
    info, after = desk([GOVERNOR, CABINET], {CABINET["url"]: pages[CABINET["url"]]})
    assert after[GOVERNOR["url"]]["read"] is False and after[GOVERNOR["url"]]["candidates"] == before[GOVERNOR["url"]]["candidates"]
    assert "2 candidate(s) kept from an earlier run" in info["each"]["TX: Invented State of the State 2026"]


def test_with_no_document_read_the_step_fails_and_the_old_file_stays(desk, monkeypatch):
    _, before = desk([GOVERNOR], {GOVERNOR["url"]: speech("January 13, 2026", n=2)})
    monkeypatch.setattr(common, "today", lambda: "2027-01-24")
    with pytest.raises(RuntimeError, match="not one document could be read"):
        desk([GOVERNOR], {})
    assert common.read_json(desk.ledger / "ai" / "work" / "documents.json")["documents"] == list(before.values())
    # as a step of the refresh that is a line in the run report and exit status 1, not a crash
    status = desk.root / "status.json"
    monkeypatch.setattr(common, "Http", lambda **_kw: Site({}))
    assert documents.main(["--ledger", str(desk.ledger), "--config", str(desk.root / "config"), "--status", str(status)]) == 1
    assert "not one document could be read" in str(common.read_json(status))


def test_a_run_short_of_time_leaves_the_rest_for_the_next_one(desk):
    info, rows = desk([GOVERNOR, CABINET], {GOVERNOR["url"]: speech("January 13, 2026", n=2), CABINET["url"]: speech("17 July 2024", n=2)}, minutes=60)
    assert info["read"] == 2
    with pytest.raises(RuntimeError, match="not reached in the time"):
        desk([{**GOVERNOR, "url": "https://governor.invented.example/new"}], {}, minutes=-1)


def test_a_trial_prints_and_writes_nothing(desk, capsys):
    info, rows = desk([GOVERNOR, CABINET], {GOVERNOR["url"]: speech("January 13, 2026", "We will hire 300 invented nurses by 2027.")}, only="texas")
    assert rows == {} and info["documents"] == 1 and "We will hire 300 invented nurses by 2027." in capsys.readouterr().out


# ---------------------------------------------------------------- a deadline must follow from the quote

@pytest.mark.parametrize("deadline,quote,ok", [
    ("2028-12-31", "We will build 500 invented homes by 2028.", True), ("2028-03-31", "in 2027-28 we will spend £5 million", True), ("2030-12-31", "We will build them by 2028.", False),
    ("2028-06-30", "We will finish by June 2028.", True), ("2028-09-30", "We will finish by June 2028.", False), ("2029-06-13", "within five years we will halve it", True),
    ("2029-12-31", "within five years we will halve it", True), ("2031-06-13", "within five years we will halve it", False), ("2024-10-13", "in our first 100 days we will act", True),
    ("2024-09-21", "in our first 100 days we will act", False), ("2024-12-31", "we will do it this year", True), ("2025-12-31", "we will do it next year", True),
    ("2029-12-31", "we will do it this decade", True), ("2028-12-31", "We will build homes over the years.", False), ("2028", "We will build them by 2028.", False)])
def test_a_deadline_is_kept_only_when_the_quote_gives_it(deadline, quote, ok):
    """The document is of 13 June 2024 and the government took office on 5 July 2024: its first 100 days run from then."""
    assert (documents.deadline_problem(deadline, quote, "2024-06-13", "2024-07-05") == "") is ok


def test_a_heading_that_says_nothing_about_the_place_is_left_out():
    told = documents.told_place
    for where in ("***", "January 8, 2026", "Address Before a Joint Session of the Congress on the…", "Pat Example (1st Term)", "AddToAny share buttons", "", "Tuesday, 13 January 2026",
                  "Invented State of the State 2026"):
        assert told(where, "Invented State of the State address, 2026", "Pat Example") == "", where
    for where in ("page 4 of the PDF", "Securing the invented water", "2. Secure the Border", "Tax", "Tax, after “we will:”"):
        assert told(where, "Invented State of the State address, 2026", "Pat Example") == where

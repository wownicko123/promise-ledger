"""New sessions find themselves: the latest Prime Minister's Questions and presidential news conferences.

Every answer here is invented: the people, the words, the numbers and the documents. The shapes are those
of Parliament's Hansard search and of govinfo's feed of new items.
"""
import json
import re

import pytest
import requests
import yaml

import common
import discover
import interviews
from invented_sessions import PERSON, answer, debate, session, write

TODAY = "2026-12-24"                                   # a Thursday
LEADER = "Invented Commander"
SITTINGS = {"2026-12-16": "aaaaaaaa-0000-4000-8000-000000000016", "2026-12-09": "aaaaaaaa-0000-4000-8000-000000000009", "2026-12-02": "aaaaaaaa-0000-4000-8000-000000000002"}
DOCUMENTS = {   # number: (title, day)
    745: ("Remarks in a Roundtable Discussion on Invented Homes and an Exchange With Reporters", "2026-12-15"),
    744: ("Remarks in an Exchange With Reporters Prior to Departure for Inventedville, Ohio", "2026-12-12"),
    738: ("The President's News Conference With Prime Minister Example in Example City", "2026-12-08"),
    737: ("Message on National Invented Month", "2026-12-07"),
    700: ("Remarks and an Exchange With Reporters Upon Arrival at an Invented Airport", "2026-12-01"),
    199: ("Exchange With Reporters in Invented Springs", "2026-03-02"),
}


def document(n):
    return f"DCPD-2026{n:05d}"


def in_us_words(day):
    return re.sub(r"^(\d+) (\w+) (\d+)$", r"\2 \1, \3", interviews.in_words(day))


def feed(numbers=DOCUMENTS):
    items = "".join(f"<item><title>{DOCUMENTS[n][0]}</title><link>https://www.govinfo.gov/app/details/{document(n)}</link><guid isPermaLink=\"false\">{document(n)}</guid>"
                    f"<pubDate>Thu, 17 Dec 2026 21:54:00 +0000</pubDate></item>" for n in sorted(numbers))
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Compilation of Presidential Documents - New items on GovInfo</title>{items}</channel></rss>'


def said_on(day, member=77, before=60, after=900, newest_first=True):
    """What the search gives for a sitting: other questions first, then Prime Minister's Questions, then the rest of the day."""
    def row(section, ident, who):
        return {"MemberId": who, "MemberName": "Invented", "AttributedTo": "Invented", "ContributionText": "…", "DebateSection": section, "DebateSectionExtId": ident,
                "SittingDate": f"{day}T00:00:00", "Section": "Debate", "House": "Commons", "OrderInDebateSection": 1}
    rows = [row("Invented Office", "bbbbbbbb-0000-4000-8000-000000000001", 500)] * before
    rows += [row("Engagements", SITTINGS[day], member if n % 2 else 501) for n in range(70)]
    rows += [row("Invented Bill", "bbbbbbbb-0000-4000-8000-000000000002", 502)] * after
    return rows[::-1] if newest_first else rows


class Web:
    """A stand-in for the polite client, holding only what the two sources would answer."""

    def __init__(self, rows=None, pages=None, down=()):
        self.rows = {day: said_on(day) for day in SITTINGS} if rows is None else rows
        self.pages = {discover.FEED: feed()}
        for n, (_, day) in DOCUMENTS.items():
            self.pages[discover.DOCUMENT.format(document(n))] = write(session(8), "compilation")[0].replace("November 24, 2026", in_us_words(day))
        for day, ident in SITTINGS.items():
            self.pages[f"https://hansard-api.parliament.uk/debates/debate/{ident}.json"] = json.dumps(answer(debate(session(8)), day=day, ident=ident))
        self.pages.update(pages or {})
        self.down, self.calls = down, []

    def allowed(self, url):
        return True

    def get(self, url, params=None, headers=None, robots=True):
        self.calls.append((url, (params or {}).get("queryParameters.startDate", ""), robots))
        if any(d in url for d in self.down) or url not in self.pages and url != discover.SPOKEN:
            raise requests.HTTPError("no", response=type("Answer", (), {"status_code": 503 if any(d in url for d in self.down) else 404})())
        assert robots or url.startswith("https://hansard-api.parliament.uk/")                # robots.txt is asked everywhere but at the documented API
        body = self.pages.get(url)
        if url == discover.SPOKEN and body is None:
            rows, skip = self.rows.get(params["queryParameters.startDate"], []), params["queryParameters.skip"]
            body = json.dumps({"TotalResultCount": len(rows), "SpokenResultCount": len(rows), "Results": rows[skip:skip + params["queryParameters.take"]]})

        class R:
            text, encoding, apparent_encoding = body, "utf-8", "utf-8"

            @staticmethod
            def json():
                return json.loads(body)
        R.url = url
        return R()


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "today", lambda: TODAY)
    ledger, queue = tmp_path / "ledger", tmp_path / "interviews.yml"
    common.write_jsonl(ledger / "people" / "uk-commons.jsonl", [
        {"id": "uk:88888", "name": PERSON, "country": "UK", "level": "national", "body": "House of Commons", "area": "England", "ids": {"parliament": "77"},
         "roles": [{"body": "UK Government", "title": "Prime Minister", "start": "2026-07-20", "end": ""}]}])
    common.write_jsonl(ledger / "people" / "us-federal.jsonl", [
        {"id": "us:X000001", "name": LEADER, "country": "US", "level": "national", "body": "President", "area": "",
         "roles": [{"body": "President", "start": "2025-01-20", "end": ""}]}])
    queue.write_text("[]")

    class Place:
        file = ledger / "ai" / "sessions.json"

        @staticmethod
        def run(web=None, today=TODAY, by_hand=None):
            monkeypatch.setattr(common, "today", lambda: today)
            if by_hand is not None:
                queue.write_text(yaml.safe_dump(by_hand))
            return discover.run(ledger, queue, web or Web())

        @staticmethod
        def found():
            return (common.read_json(Place.file) or {}).get("sessions", [])
    Place.ledger, Place.queue = ledger, queue
    return Place


def test_the_newest_session_of_each_country_is_added_and_prepared(place):
    web = Web()
    info = place.run(web)
    assert info["added"] == ["Prime Minister's Questions, 16 December 2026",
                             "Remarks in an Exchange With Reporters Prior to Departure for Inventedville, Ohio, 12 December 2026"] and info["problems"] == []
    uk, us = place.found()
    assert uk == {"title": "Prime Minister's Questions, 16 December 2026", "date": "2026-12-16", "outlet": "Hansard, House of Commons",
                  "url": f"https://hansard.parliament.uk/Commons/2026-12-16/debates/{SITTINGS['2026-12-16']}/Engagements", "speakers": [PERSON], "licence": "open",
                  "transcript": uk["url"], "format": "html", "country": "UK", "labels": {"The Prime Minister": PERSON}, "added": TODAY}
    assert us["transcript"] == "https://www.govinfo.gov/content/pkg/DCPD-202600744/html/DCPD-202600744.htm" and us["labels"] == {"The President": LEADER, "President Commander": LEADER}
    for e in (uk, us):                                 # the same shape as the hand-kept list, and read after it
        assert interviews.check_entry(e) == "" and set(e) - {"added"} <= set(interviews.ENTRY_FIELDS)
    done = interviews.prepare(place.ledger, place.queue, place.ledger, web)
    assert done["queued"] == done["prepared"] == 2 and done["refused"] == []
    work = [common.read_json(f) for f in (place.ledger / "ai" / "work" / "interviews").glob("*.json")]
    assert {w["speakers"][0]["person_id"] for w in work} == {"uk:88888", "us:X000001"} and not any("ASKED" in s["text"] for w in work for s in w["statements"])


def test_one_a_week_for_each_country_newest_first(place):
    place.run()
    again = place.run(today="2026-12-30")
    assert again["added"] == [] and all("the next is due on 2026-12-31" in n for n in again["notes"])
    assert place.run(today="2026-12-31")["added"] == ["Prime Minister's Questions, 9 December 2026", "The President's News Conference With Prime Minister Example in Example City, 8 December 2026"]
    later = place.run(today="2027-01-07")
    assert later["added"] == ["Prime Minister's Questions, 2 December 2026", "Remarks and an Exchange With Reporters Upon Arrival at an Invented Airport, 1 December 2026"]
    none = place.run(today="2027-01-14")               # the only document left took place in March: too old
    assert none["added"] == [] and len(place.found()) == 6 and "it took place on 2026-03-02" in none["passed_over"][0]
    assert "the House did not sit" in " ".join(none["notes"])


def test_nothing_that_is_known_is_added_again(place):
    by_hand = [{"title": "Invented", "date": "2026-12-16", "url": f"https://hansard.parliament.uk/commons/2026-12-16/debates/{SITTINGS['2026-12-16'].upper()}/Engagements"},
               {"title": "Invented", "url": "https://www.govinfo.gov/content/pkg/DCPD-202600744/html/DCPD-202600744.htm"}]
    common.write_json(place.ledger / "interviews" / "iv_1.json", {"source_url": "https://www.govinfo.gov/content/pkg/DCPD-202600738/html/DCPD-202600738.htm"})      # checked
    common.write_json(place.ledger / "ai" / "work" / "interviews" / "iv_2.json", {"source_url": "https://hansard.parliament.uk/Commons/2026-12-09/debates/some-other-id/Engagements"})
    web = Web()
    assert [t.rsplit(", ", 1)[1] for t in place.run(web, by_hand=by_hand)["added"]] == ["2 December 2026", "1 December 2026"]
    assert not any(day in ("2026-12-16", "2026-12-09") for _, day, _ in web.calls)           # a day we have is not even asked for
    # and a session the owner lists by hand later on is not prepared twice
    place.queue.write_text(yaml.safe_dump([{**place.found()[0], "title": "Invented title by hand"}]))
    assert interviews.prepare(place.ledger, place.queue, place.ledger, web)["queued"] == 2


def test_a_session_passed_over_by_hand_is_withdrawn_and_stays_away(place):
    web = Web()
    place.run(web)
    interviews.prepare(place.ledger, place.queue, place.ledger, web)
    state = common.read_json(place.file)
    uk, us = state["sessions"]
    common.write_json(place.file, {"sessions": [us], "passed_over": {uk["url"]: {"on": TODAY, "why": "taken out by hand"}}})
    info = interviews.prepare(place.ledger, place.queue, place.ledger, web)
    assert info["queued"] == 1 and "What an earlier run had prepared was removed." in info["refused"][0]
    assert [f.stem for f in (place.ledger / "ai" / "work" / "interviews").glob("*.json")] == [interviews.interview_id(us["url"])]
    assert interviews.prepare(place.ledger, place.queue, place.ledger, web)["refused"] == []          # said once
    assert place.run(web)["added"] == ["Prime Minister's Questions, 9 December 2026"]                   # and it does not come back


def test_a_session_the_gate_refuses_is_passed_over_and_the_next_newest_tried(place):
    broken = write(session(8), "compilation", lose=range(0, 16, 2))[0].replace("November 24, 2026", "December 12, 2026")
    web = Web(pages={discover.DOCUMENT.format("DCPD-202600744"): broken})
    info = place.run(web)
    assert info["added"][1].startswith("The President's News Conference With Prime Minister Example") and len(info["passed_over"]) == 1
    noted = common.read_json(place.file)["passed_over"][discover.DOCUMENT.format("DCPD-202600744")]
    assert noted["on"] == TODAY and "usable turns by Invented Commander" in noted["why"] and "ASKED" not in json.dumps(info)
    calls = [c for c in web.calls if "DCPD-202600744" in c[0]]
    assert len(calls) == 1                             # looked at once, not fetched again for the gate
    assert not any("DCPD-202600744" in c[0] for c in (lambda w: (place.run(w, today="2026-12-31"), w.calls)[1])(Web()))     # and not looked at again next week


def test_no_more_than_a_few_are_tried_in_one_run(place, monkeypatch):
    monkeypatch.setattr(discover, "TRIES", 2)
    short = {discover.DOCUMENT.format(document(n)): write(session(2), "compilation")[0].replace("November 24, 2026", in_us_words(DOCUMENTS[n][1])) for n in (744, 738, 700)}
    info = place.run(Web(pages=short))
    assert len(info["passed_over"]) == 2 and len(place.found()) == 1
    assert len(place.run(Web(pages=short))["passed_over"]) == 2                              # the next day goes on where this one stopped: 700, and the one from March


@pytest.mark.parametrize("roles,why", [
    ([], "the roster does not say for certain who was Prime Minister"),
    ([{"body": "UK Government", "title": "Prime Minister", "start": "2026-12-20", "end": ""}], "the roster does not say for certain who was Prime Minister"),
])
def test_nobody_is_named_when_the_roster_does_not_say(place, roles, why):
    people = common.read_jsonl(place.ledger / "people" / "uk-commons.jsonl")
    common.write_jsonl(place.ledger / "people" / "uk-commons.jsonl", [{**people[0], "roles": roles}])
    info = place.run()
    assert [e["country"] for e in place.found()] == ["US"] and why in " ".join(info["notes"])


def test_two_holders_of_an_office_are_nobody(place):
    leader = common.read_jsonl(place.ledger / "people" / "us-federal.jsonl")[0]
    common.write_jsonl(place.ledger / "people" / "us-federal.jsonl", [leader, {**leader, "id": "us:X000002", "name": "Invented Successor"}])
    info = place.run()
    assert [e["country"] for e in place.found()] == ["UK"] and "who was President on 2026-12-12" in info["passed_over"][0]


def test_questions_that_somebody_else_answered_are_not_the_prime_ministers(place):
    info = place.run(Web(rows={"2026-12-16": said_on("2026-12-16", member=78), "2026-12-09": said_on("2026-12-09")}))
    assert info["added"][0] == "Prime Minister's Questions, 9 December 2026"


@pytest.mark.parametrize("newest_first", [True, False])
@pytest.mark.parametrize("before,after", [(0, 0), (20, 15), (350, 1500), (199, 1)])
def test_the_debate_is_found_from_either_end_of_the_list(newest_first, before, after):
    web = Web(rows={"2026-12-16": said_on("2026-12-16", before=before, after=after, newest_first=newest_first)})
    assert discover.engagements(web, "2026-12-16", "77") == (SITTINGS["2026-12-16"], "") and len(web.calls) <= discover.MAX_PAGES


@pytest.mark.parametrize("web,problem", [
    (dict(down=("govinfo.gov",)), "US: not looked for: could not be fetched (the site answered 503)"),
    (dict(pages={discover.FEED: "<html>an invented notice</html"}), "US: not looked for: govinfo's feed is not XML"),
    (dict(pages={discover.FEED: "<rss><channel/></rss>"}), "US: not looked for: govinfo's feed lists no presidential documents"),
    (dict(down=("hansard-api",)), "UK: not looked for: HTTPError"),
    (dict(pages={discover.SPOKEN: '{"Message": "invented error"}'}), "UK: not looked for: the search of Hansard gave no list of results"),
])
def test_a_source_that_fails_changes_nothing_for_its_country_and_is_named(place, web, problem):
    info = place.run(Web(**web))
    assert any(problem in p for p in info["problems"])
    assert [e["country"] for e in place.found()] == (["UK"] if problem.startswith("US") else ["US"])


def test_a_run_that_finds_nothing_writes_nothing_and_says_so(place):
    info = place.run(Web(rows={}, pages={discover.FEED: feed([745, 737])}))
    assert info["added"] == [] and not place.file.exists() and [n.split(" (")[0] for n in info["notes"]] == ["UK: nothing new was found", "US: nothing new was found"]
    info = place.run(Web(down=("govinfo.gov", "hansard-api")))
    assert len(info["problems"]) == 2 and not place.file.exists()


def test_one_missing_page_does_not_stop_the_search(place):
    web = Web()
    del web.pages[discover.DOCUMENT.format("DCPD-202600744")]
    info = place.run(web)
    assert info["added"][1].startswith("The President's News Conference With") and "DCPD-202600744" not in place.file.read_text()      # tried again another day


def test_a_debate_that_cannot_be_read_today_is_looked_at_again(place):
    info = place.run(Web(down=("/debates/debate/",), pages={}))
    assert any("Prime Minister's Questions, 16 December 2026 could not be read" in p for p in info["problems"])
    assert common.read_json(place.file)["passed_over"] == {}
    assert place.run()["added"] == ["Prime Minister's Questions, 16 December 2026"]


def test_a_damaged_list_is_never_overwritten(place, tmp_path, capsys):
    place.file.parent.mkdir(parents=True, exist_ok=True)
    place.file.write_text('{"sessions": [')
    with pytest.raises(ValueError, match="nothing is changed until it is put right"):
        place.run()
    status = tmp_path / "status.json"
    assert discover.main(["--ledger", str(place.ledger), "--queue", str(place.queue), "--status", str(status)]) == 1
    assert common.read_json(status)["sources"]["New sessions to check"]["ok"] is False and place.file.read_text() == '{"sessions": ['

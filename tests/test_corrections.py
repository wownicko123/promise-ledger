"""Tests for pipeline/corrections.py: reading Hansard's corrections, planning the days, and what reaches the pages.

EVERY SAMPLE HERE IS CONSTRUCTED. The members, their words, the figures and the ids are made up. Only the shape
is real: the field names, the tags, the order of the parts and Hansard's fixed phrases follow answers read from
the Hansard API on 24 December 2026 (one from early 2016, one from December 2026). Nothing touches the network
or the real ledger.
"""
from __future__ import annotations

import json
import types

import pytest
import requests

import common
import corrections as co
import sample
import schema
from common import read_json, read_jsonl, write_json, write_jsonl

OLD, NEW = "2016-03-09", "2026-12-01"
GUID = "0A1B2C3D-0000-4000-8000-00000000000{}"


# ---------------------------------------------------------------- constructed results

def row(n, text, member=None, name="", *, day=NEW, tag="hs_Para", section="Health", sid=GUID.format(1), order=4, attributed=None):
    """One result as /search/contributions/Corrections.json gives it."""
    item = int(f"{day[2:4]}{day[5:7]}{day[8:10]}{order:02d}{n:03d}")
    plain = co.clean(co.re.sub(r"<[^>]*>", "", text))
    return {"MemberName": name or None, "MemberId": member, "AttributedTo": (attributed or name) or None, "ItemId": item,
            "ContributionExtId": f"{item:08X}-AAAA-4AAA-8AAA-AAAAAAAAAAAA" if member else f"{item}",
            "ContributionText": plain[:250], "ContributionTextFull": text, "HRSTag": tag, "HansardSection": "1-5", "Timecode": None,
            "DebateSection": section, "DebateSectionId": 100000 + order, "DebateSectionExtId": sid, "SittingDate": f"{day}T00:00:00",
            "Section": "Written Corrections", "House": "Commons", "OrderInDebateSection": n, "DebateSectionOrder": order, "Rank": 0}


def ref(day, col):
    return f'<span class="cross-reference"><em>[Official Report, {day}, Vol. 999, c. {col}.]</em></span>'


ADA, BO = (9001, "Ada Exampleton"), (9002, "Bo Samplewick")


def old_section(day=OLD):
    """The form in use in 2016: two corrections in one department. The second one's source line is printed at the
    end of the first one's corrected words, and the letter, the error and the introduction end the original words."""
    letter = ("\r\n\r\n<em>Letter of correction from Ada Exampleton:</em>\r\n\r\nAn error has been identified in my response to the hon. Member for "
              "Sampleshire (Bo Samplewick).\r\n\r\nThe correct response should have been:")
    return [
        row(1, "Hospital Building: North", tag="hs_8Correction", day=day),
        row(2, "<em>The following is an extract from the statement on hospitals on 1 March 2016.</em>", day=day),
        row(3, "We have opened 12 new hospitals since May. " + ref("1 March 2016", 806) + letter, *ADA, day=day),
        row(4, "We have opened <strong>two</strong> new hospitals since May.\r\n\r\n<em>The following is an extract from questions to the "
               "Secretary of State for Health on 2 March 2016.</em>", *ADA, day=day),
        row(5, "My hon. Friend is right. Waiting times fell by 3% last year. " + ref("2 March 2016", 950) + letter, *ADA, day=day),
        row(6, "My hon. Friend is right. Waiting times <strong>rose</strong> by 3% last year.", *ADA, day=day),
    ]


def new_sections(day=NEW):
    """The form in use in 2026: a minister's correction inside an exchange, then another member's, whose subject and
    source line are printed in one block under the member's own id."""
    other = dict(day=day, section="Other Correction", sid="26120132000002", order=5)
    return [
        row(0, "<em>Tuesday 1 December 2026</em>", tag="hs_6fDate", day=day, section="Written Corrections", sid="26120132000003", order=2),
        row(1, "Levels of Example Spending", tag="hs_8Correction", day=day),
        row(2, "<em>The following extract is from Department of Health questions on 23 November 2026.</em>", day=day),
        row(3, "We are making good progress on the example programme.", *ADA, day=day),
        row(4, "Review after review. When will the Minister act?", *BO, day=day),
        row(5, "I have listed what we have done. Spending fell by <strong>0.6%</strong> in real terms. More will follow. "
               "<em>[Official Report, 23 November 2026; Vol. 999, c. 12.]</em>\r\n\r\n<em>Written correction submitted by the Minister for "
               "Examples, the hon. Member for Exampleton North (Ada Exampleton):</em>", *ADA, day=day),
        row(6, "I have listed what we have done. Spending fell by <strong>0.4%</strong> in real terms. More will follow.", *ADA, day=day),
        row(1, "Example Awareness Month\r\n\r\n<em>The following extract is from the Westminster Hall debate on Example Awareness Month on "
               "26 November 2026.</em>", *BO, tag="hs_6bMember", **other),
        row(2, "…I congratulate my hon. Friend on securing the debate. Nearly half of all recorded incidents involve examples, which is a "
               "disgrace. <em>[Official Report, 26 November 2026; Vol. 999, c. 241WH.]</em>\r\n\r\n<em>Written correction submitted by the right "
               "hon. Member for Sampleshire (Bo Samplewick):</em>", *BO, **other),
        row(3, "…Nearly half of all recorded <strong>religious</strong> incidents involve examples, which is a disgrace.", *BO, **other),
    ]


def read(rows):
    tally = co.Tally()
    days = co.corrections_in(list(reversed(rows)), tally)       # the API answers last to first
    return [r for d in sorted(days) for r in days[d]], tally


# ---------------------------------------------------------------- reading the text

def test_paragraphs_are_plain_text_with_the_places_of_the_bold_words():
    got = co.paragraphs('One <strong>two &amp; three</strong>, four.\r\n\r\n<em>Next</em>\u00a0<em>line</em><br/><span id="11WC" class="column-number"></span><p>Last</p>')
    assert [(p.text, p.italic) for p in got] == [("One two & three, four.", False), ("Next line", True), ("Last", False)]
    assert [got[0].text[a:b] for a, b in got[0].bold] == ["two & three"]
    assert co.paragraphs("") == [] and co.paragraphs(None) == []


def test_the_old_form_gives_two_corrections_from_one_section():
    got, tally = read(old_section())
    assert [(r["said"], r["corrected"]) for r in got] == [
        ("We have opened 12 new hospitals since May.", "We have opened two new hospitals since May."),
        ("My hon. Friend is right. Waiting times fell by 3% last year.", "My hon. Friend is right. Waiting times rose by 3% last year.")]
    assert [r["said_on"] for r in got] == ["2016-03-01", "2016-03-02"] and {r["date"] for r in got} == {OLD}
    assert {(r["member_id"], r["member_name"], r["department"], r["subject"], r["office"]) for r in got} == {
        (9001, "Ada Exampleton", "Health", "Hospital Building: North", "")}
    assert len({r["id"] for r in got}) == 2 and not tally.unread_on
    assert got[0]["url"].startswith(f"https://hansard.parliament.uk/Commons/2016-03-09/debates/{GUID.format(1)}/Health#contribution-")


def test_the_new_form_picks_the_wrong_answer_out_of_the_exchange():
    got, tally = read(new_sections())
    minister, other = got
    assert minister["said"] == "I have listed what we have done. Spending fell by 0.6% in real terms. More will follow."
    assert minister["corrected"] == "I have listed what we have done. Spending fell by 0.4% in real terms. More will follow."
    assert (minister["office"], minister["department"], minister["subject"], minister["said_on"], minister["member_id"]) == (
        "Minister for Examples", "Health", "Levels of Example Spending", "2026-11-23", 9001)
    # the other member's: no office, no department, the subject taken from the block it shares with the source line
    assert (other["office"], other["department"], other["subject"], other["said_on"], other["member_id"]) == (
        "", "", "Example Awareness Month", "2026-11-26", 9002)
    # a sentence printed only among the original words is context, not a change
    assert other["said"] == "…Nearly half of all recorded incidents involve examples, which is a disgrace."
    assert other["corrected"] == "…Nearly half of all recorded religious incidents involve examples, which is a disgrace."
    assert not tally.unread_on and tally.lines["letter"] == 2


def test_every_record_passes_the_schema_check():
    for r in read(old_section() + new_sections())[0]:
        assert schema.check_correction(r) == [], r


def test_a_members_own_sentence_is_never_taken_for_hansards_line():
    """The introduction only counts in the block that holds the letter line; the same words in a speech are speech."""
    rows = [
        row(1, "Example Plans", tag="hs_8Correction"),
        row(2, "<em>The following extract is from the debate on example plans on 23 November 2026.</em>"),
        row(3, "The House should be told this: an error was made in 2010, and the plan costs £5 million. <em>[Official Report, 23 November 2026; "
               "Vol. 999, c. 12.]</em>\r\n\r\n<em>Written correction submitted by the Minister for Examples (Ada Exampleton):</em>", *ADA),
        row(4, "The House should be told this: an error was made in 2010, and the plan costs <strong>£5 billion</strong>.", *ADA),
    ]
    (r,), _tally = read(rows)
    assert r["said"].startswith("The House should be told this: an error") and r["said"].endswith("£5 million.")
    assert r["corrected"].startswith("The House should be told this: an error") and r["corrected"].endswith("£5 billion.")


def test_a_section_with_two_other_corrections_keeps_each_subject_with_its_own():
    other = dict(section="Other Corrections", sid="26120132000002", order=5)
    rows = []
    for n, (who, subject, was, now) in enumerate([(BO, "Example Awareness Month", "ten", "two"), (ADA, "Example Safety Week", "May", "June")]):
        rows += [row(3 * n + 1, f"{subject}\r\n\r\n<em>The following extract is from the debate on examples on 26 November 2026.</em>", *who, tag="hs_6bMember", **other),
                 row(3 * n + 2, f"It happened in {was}. <em>[Official Report, 26 November 2026; Vol. 999, c. 1WH.]</em>\r\n\r\n<em>Written correction submitted by "
                                f"the hon. Member for Somewhere ({who[1]}):</em>", *who, **other),
                 row(3 * n + 3, f"It happened in <strong>{now}</strong>.", *who, **other)]
    got, tally = read(rows)
    assert [(r["subject"], r["said"], r["corrected"], r["member_id"]) for r in got] == [
        ("Example Awareness Month", "It happened in ten.", "It happened in two.", 9002), ("Example Safety Week", "It happened in May.", "It happened in June.", 9001)]
    assert not tally.unread_on


def test_a_short_last_line_of_the_corrected_words_is_not_taken_for_a_heading():
    rows = old_section()
    rows[2]["ContributionTextFull"] = rows[2]["ContributionTextFull"].replace("We have opened 12 new hospitals since May.", "The number built since May is:\r\n\r\n45,000 homes")
    rows[3]["ContributionTextFull"] = rows[3]["ContributionTextFull"].replace("We have opened <strong>two</strong> new hospitals since May.", "The number built since May is:\r\n\r\n54,000 homes")
    got, _tally = read(rows)
    assert (got[0]["said"], got[0]["corrected"]) == ("The number built since May is: 45,000 homes", "The number built since May is: 54,000 homes")
    assert got[1]["subject"] == "Hospital Building: North"


def test_the_original_can_be_printed_after_the_letter_and_the_corrected_words_on_the_introductions_own_line():
    rows = [row(1, "Example Schemes", tag="hs_8Correction"),
            row(2, "To ask the Minister how many schemes there are. " + ref("4 February 2016", 7) + "\r\n\r\n<em>Letter of correction from Ada Exampleton:</em>\r\n\r\n"
                   "An error has been identified in the written answer given to the hon. Member for Sampleshire (Bo Samplewick).\r\n\r\n"
                   "The full answer given was as follows:", day=OLD),
            row(3, "There are 40 schemes in England.", *ADA, day=OLD),
            row(4, "The correct answer should have been: There are 14 schemes in England.", day=OLD)]
    rows[0]["SittingDate"] = f"{OLD}T00:00:00"
    (r,), _tally = read(rows)
    assert (r["said"], r["corrected"]) == ("There are 40 schemes in England.", "There are 14 schemes in England.")
    assert (r["member_id"], r["said_on"]) == (9001, "2016-02-04")


@pytest.mark.parametrize("change, why", [
    (lambda rows: rows.pop(), "no corrected words found"),
    (lambda rows: rows.pop(2), "no corrected words found"),                                  # the letter went with the original words
    (lambda rows: rows[3].update(MemberId=9002), "the original and the corrected words are by different members"),
    (lambda rows: rows[3].update(ContributionTextFull="We have opened 12 new hospitals since May"), "no difference between the two texts"),
])
def test_what_cannot_be_read_is_counted_and_never_guessed(change, why):
    rows = old_section()[:4]
    rows[3]["ContributionTextFull"] = "We have opened <strong>two</strong> new hospitals since May."
    change(rows)
    got, tally = read(rows)
    assert got == [] and tally.why == {why: 1} and tally.unread_on == {OLD: 1}
    assert tally.samples[0]["why"] == why and tally.samples[0]["url"].startswith("https://hansard.parliament.uk/")


def test_missing_fields_and_odd_results_do_not_stop_the_run():
    rows = new_sections()
    for r in rows:
        for k in ("HRSTag", "DebateSectionExtId", "ContributionExtId", "HansardSection", "AttributedTo", "DebateSectionOrder"):
            r.pop(k)
    got, tally = read(rows + [{"SittingDate": f"{NEW}T00:00:00", "ContributionTextFull": 17}])
    assert [r["said_on"] for r in got] == ["2026-11-23", "2026-11-26"]
    assert {r["url"] for r in got} == {"https://hansard.parliament.uk/Commons/2026-12-01"}          # the page for the day
    assert tally.oddities["a section could not be read (TypeError)"] == 1
    assert all(schema.check_correction(r) == [] for r in got)


def test_an_impossible_date_is_left_empty():
    rows = old_section()[:4]
    rows[2]["ContributionTextFull"] = rows[2]["ContributionTextFull"].replace("1 March 2016", "31 March 2016")     # after it was printed
    (r,), tally = read(rows)
    assert r["said_on"] == "" and tally.oddities["date of the original statement is not possible: left empty"] == 1
    assert co.day_in("on 31 February 2016 and 1st March, 2016") == "2016-03-01"


def test_offices_are_read_only_where_hansard_prints_one():
    assert co.office_in("Letter of correction from the Secretary of State for Examples, the right hon. Member for Exampleton (Ada Exampleton):") == "Secretary of State for Examples"
    assert co.office_in("Written correction submitted by the Minister for Crime, Policing and Examples (Ada Exampleton):") == "Minister for Crime, Policing and Examples"
    assert co.office_in("The Parliamentary Under-Secretary of State for Examples (Ada Exampleton)") == "Parliamentary Under-Secretary of State for Examples"
    for nobody in ("Letter of correction from Ada Exampleton:", "Written correction submitted by the hon. Member for Sampleshire (Bo Samplewick):",
                   "Letter of correction from Bo Lord:", ""):
        assert co.office_in(nobody) == ""


# ---------------------------------------------------------------- excerpts and the words that changed

LONG = " ".join(f"Sentence number {n} says something about my hon. Friend and the example programme." for n in range(1, 21))


def test_long_statements_are_cut_to_the_part_that_changed():
    said = LONG.replace("Sentence number 12 says", "Sentence number 12 costs £45 million and says")
    corrected = LONG.replace("Sentence number 12 says", "Sentence number 12 costs £54 million and says")
    a, b = co.excerpts(said, corrected, [])
    assert "£45 million" in a and "£54 million" in b and len(a) <= 400 and len(b) <= 400 and len(a) > 250
    assert a.startswith("…Sentence number") and a.endswith("programme. …")
    assert a.replace("£45", "£54") == b                                                    # the same sentences on both sides


def test_bold_words_decide_which_of_two_changes_is_shown():
    said = LONG
    corrected = LONG.replace("number 3 says", "number 3 states").replace("number 17 says", "number 17 denies")
    at = corrected.index("denies")
    assert "number 17 denies" in co.excerpts(said, corrected, [[at, at + 6]])[1]
    assert "number 3 states" in co.excerpts(said, corrected, [])[1]


def test_one_very_long_sentence_is_cut_around_the_change():
    stem = " and ".join(f"clause {n} of the example" for n in range(60))
    a, b = co.excerpts(stem.replace("clause 40", "clause forty"), stem.replace("clause 40", "clause fourteen"), [])
    assert "clause forty" in a and "clause fourteen" in b and max(len(a), len(b)) <= 400
    assert a.startswith("…") and a.endswith("…") and "  " not in a


def test_the_change_is_found_in_a_long_sentence_that_follows_extra_context():
    stem = "The programme covers " + " and ".join(f"clause {n} of the example" for n in range(60)) + "."
    a, b = co.excerpts("I thank my hon. Friend. " + stem, stem.replace("clause 40", "clause fourteen"), [])
    assert "clause 40" in a and "clause fourteen" in b and max(len(a), len(b)) <= 400


def test_a_sentence_added_or_taken_out_is_shown_with_its_neighbour():
    base = "We met the target. The cost was agreed."
    a, b = co.excerpts(base, base + " It was agreed in 2019, not 2018.", [])
    assert a == base and b == base + " It was agreed in 2019, not 2018."
    a, b = co.excerpts(base + " It was the first in Europe.", base, [])
    assert "first in Europe" in a and b == base


def test_a_sentence_added_at_the_end_of_the_corrected_words_is_kept_and_extra_context_in_the_original_is_not():
    said = "I thank my hon. Friend. Spending fell by 3%. I commend the plan to the House."
    a, b = co.excerpts(said, "Spending fell by 2%. That figure is for England only.", [])
    assert (a, b) == ("…Spending fell by 3%. …", "Spending fell by 2%. That figure is for England only.")


@pytest.mark.parametrize("said, corrected, want", [
    ("Spending fell by 0.6% in real terms.", "Spending fell by 0.4% in real terms.", (["0.6%"], ["0.4%"])),
    ("Nearly half of all incidents.", "Nearly half of all religious incidents.", ([], ["religious"])),
    ("It rose from 1,200, or 5%, to 1,400.", "It rose from 1,250, or 5%, to 1,450.", (["1,200", "1,400"], ["1,250", "1,450"])),
    ("“We’ve won”", '"We\'ve won"', ([], [])),                                               # only the quotation marks differ
    ("Yes.", "I will write to the hon. Gentleman about that.", ([], [])),                    # nothing in common: marking it all says nothing
])
def test_marks_point_at_the_words_that_changed(said, corrected, want):
    m = co.marks(said, corrected)
    assert ([said[a:b] for a, b in m["said"]], [corrected[a:b] for a, b in m["corrected"]]) == want


def test_hon_friend_does_not_end_a_sentence():
    text = "My hon. Friend and Mr. Sample agree. It cost £5 million. … “Yes.” No. 10 said so."
    assert [text[a:b].strip() for a, b in co.sentences(text)] == ["My hon. Friend and Mr. Sample agree.", "It cost £5 million.", "…", "“Yes.”", "No. 10 said so."]


# ---------------------------------------------------------------- which days are asked for

def test_the_plan_reads_the_recent_days_every_time_and_older_ones_newest_first():
    recent, older = co.plan("2026-12-24", [], recheck=21, max_days=40, size=31)
    assert recent == [("2026-12-04", "2026-12-24")]
    assert older == [("2026-11-03", "2026-12-03"), ("2026-10-25", "2026-11-02")]
    # the next run carries on where that one stopped, and first fills a gap that a failure left
    done = [["2026-10-25", "2026-10-31"], ["2026-11-03", "2026-12-03"]]
    assert co.plan("2026-12-24", done, 21, 10, 31)[1] == [("2026-11-01", "2026-11-02"), ("2026-10-17", "2026-10-24")]
    assert co.plan("2026-12-24", done, 21, 0, 31)[1] == []


def test_the_plan_ends_at_the_first_day_of_the_ledger():
    done = [["2016-01-20", "2026-12-03"]]
    assert co.plan("2026-12-24", done, 21, 1200, 31)[1] == [("2016-01-01", "2016-01-19")]
    assert co.plan("2026-12-24", [["2016-01-01", "2026-12-03"]], 21, 1200, 31)[1] == []
    assert co.merged([["2020-01-01", "2020-01-05"], ["2020-01-06", "2020-01-09"], ["nonsense", 3], ["2020-02-02", "2020-02-01"]]) == [["2020-01-01", "2020-01-09"]]


# ---------------------------------------------------------------- whole runs against a stand-in for the API

class Api:
    """Answers as the real address does: a date range, newest first, a page at a time."""

    def __init__(self, rows, cap=1000, refuse_over=None, fail=()):
        self.rows, self.cap, self.refuse_over, self.fail = rows, cap, refuse_over, set(fail)
        self.count, self.asked = 0, []

    def get(self, url, *, params=None, headers=None, robots=True, tries=3):
        assert url == co.API and robots is False and params["queryParameters.house"] == "Commons"
        self.count += 1
        start, end = params["queryParameters.startDate"], params["queryParameters.endDate"]
        skip, take = params["queryParameters.skip"], params["queryParameters.take"]
        self.asked.append((start, end, skip, take))
        if self.refuse_over and take > self.refuse_over:
            raise requests.HTTPError("400 Client Error", response=types.SimpleNamespace(status_code=400))
        if start in self.fail:
            raise requests.ConnectionError("no answer")
        hits = [r for r in self.rows if start <= r["SittingDate"][:10] <= end]
        hits.sort(key=lambda r: (r["SittingDate"], r["DebateSectionOrder"], r["OrderInDebateSection"]), reverse=True)
        page = hits[skip:skip + min(take, self.cap)]
        return types.SimpleNamespace(json=lambda: {"SearchTerms": None, "CorrectionsResultCount": 0, "TotalResultCount": len(hits), "Results": page})


def steady(first, last, every=60):
    """Two corrections every so often from `first` to `last`, so that no stretch is too silent to be believed."""
    days = [first]
    while co.shift(days[-1], every) <= last:
        days.append(co.shift(days[-1], every))
    return [r for d in days for r in old_section(d)], days


MP = sample.person("uk:201", "Ada Exampleton", "House of Commons", country="UK", party="Lab", area="England", district="Exampleton North", start="2015-05-07")
MP["ids"] = {"parliament": "9001"}


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "today", lambda: "2026-12-24")
    root = tmp_path / "ledger"
    write_jsonl(root / "people" / "uk-commons.jsonl", [MP])
    return root


def go(ledger, api, *extra):
    report = ledger.parent / "status.json"
    assert co.main(["--ledger", str(ledger), "--report", str(report), *extra], http=api) == 0
    return read_json(report)["sources"][co.NAME]


def test_a_first_run_stores_links_and_remembers(ledger):
    info = go(ledger, Api(new_sections() + old_section("2026-12-10")), "--max-days", "60")
    assert info["ok"] is True and info["error"] == ""
    assert (info["records"], info["new"], info["linked"], info["not_linked"], info["unread"]) == (4, 4, 3, 1, 0)
    assert (info["older_days_read"], info["requests"], info["read"]) == (60, 3, "2026-10-05 to 2026-12-24")
    assert "ContributionTextFull" in info["result_keys"] and "TotalResultCount" in info["answer_keys"] and info["sections"] == {"Written Corrections": 16}
    held = read_jsonl(ledger / "corrections" / "2026.jsonl")
    assert [r["date"] for r in held] == ["2026-12-01", "2026-12-01", "2026-12-10", "2026-12-10"]
    assert {(r["member_id"], r["person_id"]) for r in held} == {(9001, "uk:201"), (9002, None)}        # tied by id only
    state = read_json(ledger / "corrections" / "state.json")
    assert state["done"] == [["2026-10-05", "2026-12-03"]] and state["latest"] == ["2026-12-04", "2026-12-24"] and state["unread"] == {}
    assert not (ledger / "debug").exists()


def test_a_second_run_changes_nothing_and_carries_on_further_back(ledger):
    earlier, days = steady("2016-01-10", "2026-10-01")
    api = Api(new_sections() + earlier)
    go(ledger, api, "--max-days", "60")
    before = read_jsonl(ledger / "corrections" / "2026.jsonl")
    info = go(ledger, api, "--max-days", "4000")
    assert info["ok"] is True and info["records"] == 2 + 2 * len(days) and info["new"] == 2 * len(days) and info["changed"] == 0 and info["older_days_left"] == 0
    assert [r for r in read_jsonl(ledger / "corrections" / "2026.jsonl") if r["date"] > "2026-10-04"] == before
    assert read_json(ledger / "corrections" / "state.json")["done"] == [["2016-01-01", "2026-12-03"]]
    api.asked.clear()
    assert go(ledger, api)["older_days_read"] == 0 and len(api.asked) == 1                             # from now on, the recent days only


def test_what_hansard_revises_is_replaced_and_what_it_drops_is_kept(ledger):
    rows = new_sections("2026-12-10")
    go(ledger, Api(rows), "--max-days", "0")
    first = read_jsonl(ledger / "corrections" / "2026.jsonl")
    revised = [dict(r) for r in rows]
    revised[6]["ContributionTextFull"] = revised[6]["ContributionTextFull"].replace("0.4%", "0.45%")
    info = go(ledger, Api(revised), "--max-days", "0")
    second = read_jsonl(ledger / "corrections" / "2026.jsonl")
    assert (info["changed"], info["new"], len(second)) == (1, 0, 2) and any("0.45%" in r["corrected"] for r in second)
    assert {r["id"] for r in first} == {r["id"] for r in second}
    go(ledger, Api([]), "--max-days", "0")                                                              # an empty answer takes nothing away
    assert read_jsonl(ledger / "corrections" / "2026.jsonl") == second


def test_pages_are_followed_whatever_size_the_api_allows(ledger):
    rows = new_sections("2026-12-10") + old_section("2026-12-11")
    api = Api(rows, cap=7)
    assert go(ledger, api, "--max-days", "0")["records"] == 4
    assert [a[2] for a in api.asked] == [0, 7, 14]
    api = Api(rows, refuse_over=20)
    info = go(ledger, api, "--max-days", "31")
    assert [a[3] for a in api.asked] == [100, 20, 20] and "pages of 100 refused, asked for 20 instead" in info["oddities"]


def test_a_range_that_fails_is_left_for_the_next_run(ledger):
    rows = new_sections("2026-11-20") + old_section("2026-10-10")
    info = go(ledger, Api(rows, fail=["2026-11-03"]), "--max-days", "62")
    assert info["ok"] is True and info["records"] == 2 and list(info["failed_ranges"]) == ["2026-11-03 to 2026-12-03"]
    assert read_json(ledger / "corrections" / "state.json")["done"] == [["2026-10-03", "2026-11-02"]]
    info = go(ledger, Api(rows), "--max-days", "31")
    assert info["records"] == 4 and read_json(ledger / "corrections" / "state.json")["done"] == [["2026-10-03", "2026-12-03"]]


def test_nothing_is_lost_when_the_whole_source_fails(ledger):
    go(ledger, Api(new_sections("2026-12-10")), "--max-days", "0")
    held, state = (ledger / "corrections" / "2026.jsonl").read_bytes(), (ledger / "corrections" / "state.json").read_bytes()

    class Down(Api):
        def get(self, *a, **k):
            raise requests.ConnectionError("no answer")

    class NoRobots(Api):
        def get(self, *a, **k):
            raise common.Blocked("robots.txt disallows hansard-api.parliament.uk/search")

    class Moved(Api):
        def get(self, *a, **k):
            return types.SimpleNamespace(json=lambda: {"message": "gone"})

    class Stuck(Api):
        def get(self, *a, **k):
            return types.SimpleNamespace(json=lambda: {"TotalResultCount": 99, "Results": self.rows[:2]})

    for api, words in ((Down([]), "no answer"), (NoRobots([]), "Not fetched: robots.txt"), (Moved([]), "has no list of Results"),
                       (Stuck(new_sections("2026-12-10")), "same page came back twice")):
        info = go(ledger, api)
        assert info["ok"] is False and words in info["error"], info
        assert (ledger / "corrections" / "2026.jsonl").read_bytes() == held and (ledger / "corrections" / "state.json").read_bytes() == state


def test_a_long_silence_is_not_taken_for_an_empty_record(ledger):
    info = go(ledger, Api([]), "--max-days", "400")
    assert info["ok"] is False and "from 2025-10-30 to 2026-12-24, which cannot be right" in info["error"] and not (ledger / "corrections" / "state.json").exists()


def test_a_silent_stretch_beside_good_days_is_reported_and_asked_for_again(ledger):
    """The list could stop short of a change in how Hansard is published. That must never look like a clean record."""
    api = Api(old_section("2026-05-20"))                                                                # nothing at all for the seven months since
    info = go(ledger, api, "--max-days", "300")
    assert info["ok"] is False and "from 2026-06-01 to 2026-12-24" in info["error"] and "since 2026-05-20" in info["error"]
    assert info["records"] == 2                                                                         # what was found is kept
    done = read_json(ledger / "corrections" / "state.json")["done"]
    assert done and done[-1][1] == "2026-05-31"                                                         # and the silent days are not marked as read
    assert co.silences([("2024-05-25", "2024-07-08", 0), ("2024-07-09", "2024-07-31", 4), ("2024-08-01", "2024-09-02", 0)]) == []   # an election and a recess


def test_nothing_is_stored_when_most_corrections_cannot_be_read(ledger):
    """If Hansard changes its fixed phrases, the run stops and says so. It does not store the few it can still make out."""
    rows = []
    for n in range(24):
        day = common.iso_date(f"2026-12-{4 + n % 20:02d}")
        for r in old_section(day)[:4]:
            r = dict(r, DebateSectionExtId=f"SECTION-{n:03d}", ItemId=r["ItemId"] * 100 + n, ContributionExtId=f"{r['ContributionExtId']}-{n}")
            r["ContributionTextFull"] = r["ContributionTextFull"].replace("Letter of correction from", "Amended version supplied by").replace("The correct response should have been:", "Now reads")
            rows.append(r)
    info = go(ledger, Api(rows), "--max-days", "0")
    assert info["ok"] is False and "48 of 48 corrections could not be read" in info["error"]          # each sample also opens a second one
    assert not (ledger / "corrections").exists() and len(read_json(ledger / "debug" / "corrections_unread.json")["samples"]) == 20


def test_a_daily_run_that_meets_a_few_unreadable_ones_says_so_at_once(ledger):
    rows = [dict(r, ContributionTextFull=r["ContributionTextFull"].replace("Letter of correction from", "Amended version supplied by").replace("The correct response should have been:", "Now reads"))
            for n in (4, 7, 9) for r in old_section(f"2026-12-{n:02d}")]
    info = go(ledger, Api(rows + new_sections("2026-12-10")), "--max-days", "0")
    assert info["ok"] is False and "6 of 8 corrections in the days read could not be read" in info["error"] and info["records"] == 2


def test_the_introduction_is_known_with_or_without_its_colon():
    for text in ("The correct response should have been:", "The correct answer should have been", "The correct information should be as follows:",
                 "My response should have read:", "The correct figures are:"):
        q = co.Para(text, []); co.classify(q)
        assert q.kind == "intro" and not q.rest, text
    for text in ("The correct response should have been given by the Department.", "We should be clear about the cost.", "The figure should be higher"):
        q = co.Para(text, []); co.classify(q)
        assert q.kind == "words", text


def test_texts_with_nothing_in_common_are_kept_only_under_the_members_own_id():
    def rows(member):
        return [row(1, "<em>The following is an extract from questions on 1 March 2016.</em>", day=OLD),
                row(2, "Yes. " + ref("1 March 2016", 5) + "\r\n\r\n<em>Letter of correction from Ada Exampleton:</em>\r\n\r\nThe correct response should have been:", *ADA, day=OLD),
                row(3, "I will write to the hon. Gentleman.", member, "Ada Exampleton" if member else "", day=OLD)]
    (r,), tally = read(rows(9001))
    assert (r["said"], r["corrected"]) == ("Yes.", "I will write to the hon. Gentleman.") and tally.oddities["the original and the corrected words have little in common"] == 1
    got, tally = read(rows(None))
    assert got == [] and tally.why == {"cannot tell which words were corrected": 1}


def test_a_correction_that_names_nobody_or_breaks_the_record_check_is_set_aside_and_stops_nothing(ledger, monkeypatch):
    """The first live run (24 December 2026): one printed correction in 1,125 named no member, and the strict check then held back the whole site."""
    nobody = [{**r, "MemberName": None, "MemberId": None, "AttributedTo": None} for r in old_section("2026-12-08")]
    got, tally = read(nobody)
    assert got == [] and tally.why == {"no member is named": 2}
    info = go(ledger, Api(nobody + new_sections("2026-12-10")), "--max-days", "0")
    assert info["ok"] is True and info["unread_why"] == {"no member is named": 2}
    kept = [r for f in (ledger / "corrections").glob("*.jsonl") for r in read_jsonl(f)]
    assert kept and all(schema.check_correction(r) == [] for r in kept)
    real = schema.check_correction
    monkeypatch.setattr(co.schema, "check_correction", lambda r: ["something new is wrong"] if r["member_name"] == ADA[1] else real(r))
    got, tally = read(new_sections())
    assert [r["member_name"] for r in got] == [BO[1]] and tally.why == {"something new is wrong": 1}


def test_the_request_budget_ends_a_run_cleanly(ledger):
    class Small(Api):
        def get(self, *a, **k):
            if self.count >= 2:
                raise RuntimeError("request budget of 2 used up")
            return super().get(*a, **k)
    info = go(ledger, Small(new_sections("2026-12-10")), "--max-days", "400")
    assert info["ok"] is True and info["stopped"] == "request budget used up" and info["older_days_read"] == 31


def test_unread_corrections_are_counted_by_day_and_a_sample_is_kept(ledger):
    broken = [r for r in new_sections("2026-12-10") if r["OrderInDebateSection"] != 6]
    info = go(ledger, Api(broken), "--max-days", "0")
    assert info["records"] == 1 and info["unread"] == 1 and info["unread_why"] == {"no corrected words found": 1}
    assert read_json(ledger / "corrections" / "state.json")["unread"] == {"2026-12-10": 1}
    debug = read_json(ledger / "debug" / "corrections_unread.json")
    assert debug["samples"][0]["lines"][0].startswith("source: The following extract is from")
    go(ledger, Api(new_sections("2026-12-10")), "--max-days", "0")                                      # printed in full since: no longer unread
    assert read_json(ledger / "corrections" / "state.json")["unread"] == {}


def test_a_member_who_joins_the_roster_later_is_linked_then(ledger):
    api = Api(new_sections())
    go(ledger, api, "--max-days", "31")
    late = {**MP, "id": "uk:202", "name": "Bo Samplewick", "ids": {"parliament": "9002"}}
    write_jsonl(ledger / "people" / "uk-commons.jsonl", [MP, late])
    assert go(ledger, Api([]), "--max-days", "0")["linked"] == 2
    write_jsonl(ledger / "people" / "uk-lords.jsonl", [{**late, "id": "uk:203"}])                        # one id, two people: no link
    assert go(ledger, Api([]), "--max-days", "0")["linked"] == 1


# ---------------------------------------------------------------- what the pages read

def test_the_site_files_count_by_year_and_by_person(ledger):
    earlier, days = steady("2016-03-09", "2026-09-30", every=100)
    go(ledger, Api(new_sections() + earlier), "--max-days", "4000")
    files, counts = co.site_files(ledger, {"uk:201": {**MP, "name": "Ada B. Exampleton"}})
    doc = files["corrections.json"]
    n = 2 + 2 * len(days)
    assert (doc["n"], doc["people"], doc["unread"], doc["read_from"], doc["read_to"]) == (n, 1, 0, "2016-01-01", "2026-12-24")
    assert [y["year"] for y in doc["years"]] == list(range(2016, 2027)) and sum(y["n"] for y in doc["years"]) == sum(m["n"] for m in doc["by_month"]) == n
    assert doc["years"][0] == {"year": 2016, "n": 2 * sum(d < "2017" for d in days), "complete": True} and all(y["complete"] for y in doc["years"])
    assert doc["by_month"][0] == {"m": "2016-03", "n": 2} and doc["by_month"][-1] == {"m": "2026-12", "n": 2} and len(doc["newest"]) == 10
    assert counts == {"uk:201": n - 1} and set(files) == {"corrections.json", "corrections/uk-201.json"}  # the other member is in no roster
    mine = files["corrections/uk-201.json"]["corrections"]
    assert mine[0]["date"] == NEW and mine[-1]["date"] == OLD and all("retrieved" not in r for r in mine)
    assert {r["member_name"] for r in mine} == {"Ada B. Exampleton"}                                     # the roster's name, as on the rest of the site
    assert [mine[0]["corrected"][a:b] for a, b in mine[0]["marks"]["corrected"]] == ["0.4%"]


def test_a_year_that_is_only_partly_read_says_so(ledger):
    go(ledger, Api(new_sections() + steady("2025-11-05", "2026-10-31")[0]), "--max-days", "400")
    years = {y["year"]: y["complete"] for y in co.site_files(ledger, {})[0]["corrections.json"]["years"]}
    assert years == {2025: False, 2026: True}


def test_before_the_first_run_the_file_is_there_and_empty(tmp_path):
    files, counts = co.site_files(tmp_path / "ledger", {})
    assert files == {"corrections.json": {"source": co.SOURCE, "read_from": "", "read_to": "", "n": 0, "people": 0, "unread": 0,
                                          "years": [], "by_month": [], "newest": []}} and not counts


def test_a_withdrawn_record_leaves_the_site_but_not_the_ledger(ledger):
    go(ledger, Api(new_sections()), "--max-days", "31")
    gone = read_jsonl(ledger / "corrections" / "2026.jsonl")[0]["id"]
    files, _counts = co.site_files(ledger, {}, keep=lambda rs: {i: r for i, r in rs.items() if i != gone})
    assert files["corrections.json"]["n"] == 1 and gone not in json.dumps(files)


def test_the_command_line_refuses_nonsense():
    with pytest.raises(SystemExit):
        co.parse_args(["--max-days", "-1"])
    assert co.parse_args([]).max_days == co.MAX_DAYS


def test_a_broken_state_file_is_treated_as_nothing_read(ledger):
    write_json(ledger / "corrections" / "state.json", ["not", "an", "object"])
    assert go(ledger, Api(new_sections()), "--max-days", "31")["records"] == 2


# ---------------------------------------------------------------- through the real build and the gate

@pytest.fixture
def site(tmp_path, monkeypatch):
    """The tests' small ledger with four corrections in it, built: (ledger folder, data folder)."""
    import validate
    monkeypatch.setattr(common, "today", lambda: "2026-12-24")
    monkeypatch.setattr(validate, "AI_CONFIG", tmp_path / "no-ai.yml")
    root = sample.tiny_ledger(tmp_path)
    write_jsonl(root / "people" / "uk-commons.jsonl", [MP, sample.MP, sample.NEAR_MISS])
    go(root, Api(new_sections() + old_section()), "--max-days", "4000")
    out = tmp_path / "out"
    sample.run_build(root, out)
    return root, out


def gate(site, capsys, *flags):
    import validate
    capsys.readouterr()
    return validate.main(["--ledger", str(site[0]), "--data", str(site[1]), *flags]), capsys.readouterr().out


def test_the_build_files_corrections_under_the_person_and_passes_the_gate(site, capsys):
    _root, out = site
    people = {p["id"]: p for p in read_json(out / "people" / "uk-commons.json")["people"]}
    assert people["uk:201"]["corrections"] == {"n": 3} and "corrections" not in people["uk:101"]          # only those who have any
    assert read_json(out / "corrections.json")["n"] == 4 and len(read_json(out / "corrections" / "uk-201.json")["corrections"]) == 3
    code, said = gate(site, capsys)
    assert code == 0, said
    assert "corrections are sound and add up" in said and "corrections pass the schema check" in said


def test_a_build_with_no_corrections_still_writes_the_file(tmp_path, capsys, monkeypatch):
    import validate
    monkeypatch.setattr(validate, "AI_CONFIG", tmp_path / "no-ai.yml")
    root, out = sample.tiny_ledger(tmp_path), tmp_path / "out"
    (out / "corrections").mkdir(parents=True)
    (out / "corrections" / "uk-999.json").write_text("{}")                                                # left by an earlier build
    sample.run_build(root, out)
    assert read_json(out / "corrections.json")["newest"] == [] and not (out / "corrections" / "uk-999.json").exists()
    assert gate((root, out), capsys)[0] == 0


@pytest.mark.parametrize("where, change, words", [
    ("out/corrections.json", lambda d: d.update(n=9), "do not add up to n"),
    ("out/corrections.json", lambda d: next(r for r in d["newest"] if r["person_id"]).update(url="https://example.org/x"), "two files hold different copies"),
    ("out/corrections.json", lambda d: d["newest"].reverse(), "not newest first"),
    ("out/corrections/uk-201.json", lambda d: d["corrections"].pop(), "the people files count 3 for 1 people"),
    ("out/corrections/uk-201.json", lambda d: d["corrections"][0].update(person_id="uk:404"), "is not in the people files"),
    ("out/corrections/uk-201.json", lambda d: d["corrections"][0]["marks"].update(said=[[5, 9999]]), "marks for said do not fit"),
])
def test_the_gate_catches_a_damaged_file(site, capsys, where, change, words):
    path = site[1].parent / where
    doc = json.loads(path.read_text(encoding="utf-8"))
    change(doc)
    write_json(path, doc)
    code, said = gate(site, capsys)
    assert code == 1 and words in said, said


@pytest.mark.parametrize("change, words", [
    (dict(corrected=""), "no text in corrected"), (dict(url="hansard"), "no source url"), (dict(said="x" * 401), "said is too long"),
    (dict(said_on="2026-12-02"), "bad date in said_on"), (dict(date="2025-12-01"), "filed under the wrong year"), (dict(member_id="9001"), "member_id '9001'"),
])
def test_the_gate_catches_a_damaged_ledger_line(site, capsys, change, words):
    path = site[0] / "corrections" / "2026.jsonl"
    rows = read_jsonl(path)
    write_jsonl(path, [{**rows[0], **change}] + rows[1:])
    code, said = gate(site, capsys)
    assert code == 1 and words in said, said


def test_strict_wants_every_link_to_go_to_hansard(site, capsys):
    path = site[0] / "corrections" / "2026.jsonl"
    write_jsonl(path, [{**r, "url": "https://example.org/page"} for r in read_jsonl(path)])
    sample.run_build(*site)
    assert gate(site, capsys)[0] == 0
    assert "the link is not to Hansard" in gate(site, capsys, "--strict")[1]

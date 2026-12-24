"""Tests for pipeline/people.py.

The first part checks the tricky logic on small made-up samples. The second part looks at the real
ledger/people files and is skipped when they have not been built yet.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

import people as P  # noqa: E402
import schema  # noqa: E402
from common import gen_suffix, name_key, read_jsonl  # noqa: E402
from link import Linker  # noqa: E402
from places import STATE_NAME  # noqa: E402

TODAY = "2026-12-24"


def settle(raw, joins=lambda a, b: P.follows_on(a, b, 7), today=TODAY):
    notes = []
    return P.settle_roles(raw, today, joins, notes, "test"), notes


def senate(start, end, party="D", name="Democrat", state="WA"):
    return P.raw_role("US Senate", "national", start, end, party=party, party_name=name, area=state)


# ---------------------------------------------------------------- dates

def test_date_span_reads_full_and_partial_dates():
    import datetime as dt
    assert P.date_span("2024-07-05") == ("2024-07-05", "2024-07-05")
    assert P.date_span(dt.date(2024, 7, 5)) == ("2024-07-05", "2024-07-05")     # YAML hands back date objects
    assert P.date_span("2027-11") == ("2027-11-01", "2027-11-30")
    assert P.date_span("2024-02") == ("2024-02-01", "2024-02-29")
    assert P.date_span("1997") == ("1997-01-01", "1997-12-31")
    assert P.date_span("") == P.date_span(None) == P.date_span("soon") == P.date_span("2024-13") == ("", "")


def test_days_apart_needs_two_full_dates():
    assert P.days_apart("2019-01-03", "2019-01-03") == 0
    assert P.days_apart("2017-05-03", "2017-06-09") == 37
    assert P.days_apart("2017", "2017-06-09") is None
    assert P.days_apart("", "2017-06-09") is None


# ---------------------------------------------------------------- term merging, current and ended

def test_back_to_back_terms_become_one_role():
    roles, notes = settle([senate("2001-01-03", "2007-01-03"), senate("2007-01-04", "2013-01-03"),
                           senate("2013-01-03", "2019-01-03"), senate("2019-01-03", "2025-01-03"),
                           senate("2025-01-03", "2031-01-03")])
    assert [(r["start"], r["end"]) for r in roles] == [("2001-01-03", "")]      # ends in the future: in office
    assert notes == []


def test_a_break_in_service_keeps_two_roles():
    roles, _ = settle([senate("2011-01-03", "2017-01-03"), senate("2019-01-03", "2025-01-03")])
    assert [(r["start"], r["end"]) for r in roles] == [("2011-01-03", "2017-01-03"), ("2019-01-03", "2025-01-03")]


def test_terms_are_not_joined_across_a_change_of_party_seat_or_body():
    roles, _ = settle([senate("2013-01-03", "2019-01-03"), senate("2019-01-03", "2025-01-03", party="I", name="Independent")])
    assert [(r["party"], r["start"], r["end"]) for r in roles] == [("D", "2013-01-03", "2019-01-03"), ("I", "2019-01-03", "2025-01-03")]
    house = [P.raw_role("US House", "national", "2017-01-03", "2023-01-03", party="R", party_name="Republican", area="TX", district="TX-21"),
             P.raw_role("US House", "national", "2023-01-03", "2025-01-03", party="R", party_name="Republican", area="TX", district="TX-35")]
    assert len(settle(house)[0]) == 2
    moved = [P.raw_role("US House", "national", "2017-01-03", "2019-01-03", party="R", party_name="Republican", area="TX", district="TX-21"),
             P.raw_role("US Senate", "national", "2019-01-03", "2025-01-03", party="R", party_name="Republican", area="TX")]
    assert [r["body"] for r in settle(moved)[0]] == ["US House", "US Senate"]


def test_small_parties_are_only_joined_when_the_party_name_is_the_same():
    a = P.raw_role("House of Commons", "national", "2020-01-01", "2021-01-01", party="Oth", party_name="Independent", district="X")
    b = P.raw_role("House of Commons", "national", "2021-01-01", "2022-01-01", party="Oth", party_name="Reclaim", district="X")
    c = P.raw_role("House of Commons", "national", "2022-01-01", "2023-01-01", party="Oth", party_name="Reclaim", district="X")
    assert [(r["start"], r["end"]) for r in settle([a, b, c])[0]] == [("2020-01-01", "2021-01-01"), ("2021-01-01", "2023-01-01")]


def test_roles_that_ended_before_2016_are_dropped_but_a_role_spanning_2016_keeps_its_start():
    roles, _ = settle([senate("1973-01-03", "2009-01-15", state="DE"),
                       P.raw_role("Vice President", "national", "2009-01-20", "2013-01-20", party="D", party_name="Democrat"),
                       P.raw_role("Vice President", "national", "2013-01-20", "2017-01-20", party="D", party_name="Democrat"),
                       P.raw_role("President", "national", "2021-01-20", "2025-01-20", party="D", party_name="Democrat")])
    assert [(r["body"], r["start"], r["end"]) for r in roles] == [
        ("Vice President", "2009-01-20", "2017-01-20"), ("President", "2021-01-20", "2025-01-20")]
    assert settle([senate("2009-01-03", "2015-12-31")])[0] == []
    assert len(settle([senate("2010-01-03", "2016-01-01")])[0]) == 1               # 1 January 2016 itself counts


def test_an_end_date_that_has_passed_means_the_role_ended():
    roles, _ = settle([P.raw_role("Governor", "state", "2022-12-05", "2026-12-07", area="HI")])
    assert roles[0]["end"] == "2026-12-07"
    roles, _ = settle([P.raw_role("Governor", "state", "2022-12-05", "2026-12-07", area="HI")], today="2026-12-06")
    assert roles[0]["end"] == ""


def test_open_roles_and_roles_without_a_start_date():
    roles, _ = settle([P.raw_role("Texas House", "state", None, None, area="TX", district="30")])
    assert (roles[0]["start"], roles[0]["end"]) == ("", "")
    roles, _ = settle([P.raw_role("Mayor", "local", None, "2024-12-31", area="AL", district="Ozark")])
    assert (roles[0]["start"], roles[0]["end"]) == ("", "2024-12-31")


def test_partial_dates_are_never_written_as_days():
    roles, notes = settle([P.raw_role("House of Lords", "national", "1997", None)])
    assert (roles[0]["start"], roles[0]["end"]) == ("", "") and notes == []         # year-only start: unknown day
    roles, notes = settle([P.raw_role("Mayor", "local", None, "2027-11", area="TX", district="Houston")])
    assert roles[0]["end"] == "" and notes == []                                    # a month still to come: in office
    assert settle([P.raw_role("Mayor", "local", None, "2015-01", area="TX", district="Houston")]) == ([], [])
    roles, notes = settle([P.raw_role("Mayor", "local", None, "2019-05", area="TX", district="Houston")])
    assert roles == [] and "has no day" in notes[0]                                 # cannot say which day: not kept
    roles, notes = settle([P.raw_role("Mayor", "local", None, "sometime", area="TX", district="Houston")])
    assert roles == [] and "cannot be read" in notes[0]


def test_a_role_that_has_not_started_yet_is_left_out():
    assert settle([senate("2027-01-03", "2033-01-03")])[0] == []


def test_roles_come_out_oldest_first_and_the_latest_seat_is_found():
    roles, _ = settle([senate("2023-01-03", "2025-01-09", party="R", name="Republican", state="OH"),
                       P.raw_role("Vice President", "national", "2025-01-20", "2029-01-20", party="R", party_name="Republican")])
    assert [r["body"] for r in roles] == ["US Senate", "Vice President"]
    assert P.latest_seat(roles)["body"] == "Vice President"
    ended, _ = settle([senate("2017-01-03", "2021-01-18"),
                       P.raw_role("Vice President", "national", "2021-01-20", "2025-01-20", party="D", party_name="Democrat")])
    assert P.latest_seat(ended)["body"] == "Vice President"
    assert P.latest_seat([]) is None


# ---------------------------------------------------------------- parties

def test_us_federal_party_keys():
    assert P.us_party("Democrat") == ("D", "Democrat")
    assert P.us_party("Republican") == ("R", "Republican")
    assert P.us_party("Independent") == ("I", "Independent")
    assert P.us_party("Libertarian") == ("Oth", "Libertarian")
    assert P.us_party(None) == ("", "")


def test_state_party_keys():
    assert P.state_party("Democratic") == ("D", "Democratic")
    assert P.state_party("Democratic-Farmer-Labor") == ("D", "Democratic-Farmer-Labor")
    assert P.state_party("Democratic/Working Families") == ("D", "Democratic/Working Families")
    assert P.state_party("Republican/Conservative/Independence") == ("R", "Republican/Conservative/Independence")
    assert P.state_party("Republican/Democratic") == ("Oth", "Republican/Democratic")       # both big parties: neither
    assert P.state_party("Progressive/Democratic") == ("Oth", "Progressive/Democratic")     # a Progressive first
    assert P.state_party("Nonpartisan") == ("Oth", "Nonpartisan")
    assert P.state_party("Partido Nuevo Progresista")[0] == "Oth"
    assert P.state_party("Independent") == ("I", "Independent")
    assert P.state_party("") == ("", "")


def test_party_on_a_day_follows_dated_party_entries():
    switched = [{"name": "Republican"}, {"name": "Democratic", "end_date": "2013-01-02"}]
    assert P.party_on(switched, "2012-06-01") == "Democratic"
    assert P.party_on(switched, "2020-06-01") == "Republican"
    assert P.party_on([{"name": "Democratic"}], "2001-01-01") == "Democratic"
    assert P.party_on([], TODAY) == ""
    assert P.party_on([{"name": "A"}, {"name": "B"}], TODAY) == ""                 # two current parties: not known
    earlier = [{"name": "Green", "end_date": "2010-01-01"}, {"name": "Democratic", "end_date": "2015-01-01"}, {"name": "Independent"}]
    assert [P.party_on(earlier, d) for d in ("2009-06-01", "2012-06-01", "2016-06-01")] == ["Green", "Democratic", "Independent"]
    dated = [{"name": "Republican", "start_date": "2020-03-01"}, {"name": "Democratic", "end_date": "2020-02-29"}]
    assert P.party_on(dated, "2019-01-01") == "Democratic" and P.party_on(dated, "2021-01-01") == "Republican"


def test_uk_party_keys_follow_the_data_contract():
    assert P.UK_PARTY["labour"] == P.UK_PARTY["labourco-operative"] == "Lab"
    assert P.UK_PARTY["conservative"] == "Con" and P.UK_PARTY["liberal-democrat"] == "LD"
    assert P.UK_PARTY["alliance"] == "APNI" and P.UK_PARTY["crossbench"] == "XB"
    for small in ("speaker", "independent", "bishop", "traditional-unionist-voice", "ukip"):
        assert small not in P.UK_PARTY                                              # these become "Oth"
    allowed = set("Con Lab LD SNP Grn Ref PC DUP SF SDLP APNI UUP XB".split())
    assert set(P.UK_PARTY.values()) == allowed


# ---------------------------------------------------------------- names and aliases

def test_aliases_drop_repeats_single_words_and_the_main_name():
    got = P.tidy_aliases("J.D. Vance", ["J.D. Vance", "James David Vance", "JD Vance", "Vance", "j. d. vance", "James David Vance"])
    assert got == ["JD Vance", "James David Vance"] or got == ["James David Vance", "JD Vance"]
    assert P.tidy_aliases("Keir Starmer", ["Sir Keir Starmer", "Keir Starmer MP"]) == []     # titles do not make a new name
    assert P.tidy_aliases("Thérèse Coffey", ["Th&#233;r&#232;se Coffey", "Therese Coffey"]) == []


def test_dotted_initials_also_match_when_written_closed_up():
    assert P.spellings("J.D. Vance") == ["J.D. Vance", "JD Vance"]
    assert P.spellings("Donald J. Trump") == ["Donald J. Trump"]
    assert P.tidy_aliases("A.J. Louderback", ["Louderback, A.J."]) == ["AJ Louderback", "Louderback, A.J.", "Louderback, AJ"]


def test_federal_name_forms():
    block = {"first": "Charles", "middle": "E.", "last": "Schumer", "nickname": "Chuck", "official_full": "Charles E. Schumer"}
    assert P.federal_name_forms(block) == ["Charles E. Schumer", "Charles Schumer", "Chuck Schumer", "Charles E. Schumer"]
    assert P.federal_name_forms({"first": "Donald", "middle": "J.", "last": "Trump"}) == ["Donald Trump", "Donald J. Trump"]


def test_federal_id_prefers_bioguide_and_falls_back_to_wikidata():
    assert P.federal_id({"bioguide": "B000444", "wikidata": "Q6279"}) == "us:B000444"
    assert P.federal_id({"govtrack": 412733, "wikidata": "Q22686"}) == "us:wdQ22686"
    assert P.federal_id({"govtrack": 1}) == ""
    assert re.match(r"^(us|usst|uk):[A-Za-z0-9._-]+$", "us:wdQ22686")


def test_federal_districts():
    assert P.federal_district({"type": "rep", "state": "TX", "district": 21}) == "TX-21"
    assert P.federal_district({"type": "rep", "state": "AK", "district": 0}) == "AK-AL"
    assert P.federal_district({"type": "rep", "state": "DC", "district": 0}) == "DC-AL"       # a non-voting delegate
    assert P.federal_district({"type": "sen", "state": "TX"}) == ""
    assert P.federal_district({"type": "rep", "state": "TX", "district": -1}) == ""
    assert P.federal_district({"type": "rep", "state": "TX"}) == ""


def test_a_term_with_a_party_change_is_split_at_the_change():
    term = {"type": "rep", "start": "2019-01-03", "end": "2021-01-03", "state": "NJ", "district": 2, "party": "Republican",
            "party_affiliations": [{"start": "2019-01-03", "end": "2019-12-18", "party": "Democrat"},
                                   {"start": "2019-12-19", "end": "2021-01-03", "party": "Republican"}]}
    later = {"type": "rep", "start": "2021-01-03", "end": "2027-01-03", "state": "NJ", "district": 2, "party": "Republican"}
    roles, _ = settle(P.federal_roles([term, later]))
    assert [(r["party"], r["start"], r["end"]) for r in roles] == [("D", "2019-01-03", "2019-12-18"), ("R", "2019-12-19", "")]


LEGISLATOR = {"id": {"bioguide": "B000444", "govtrack": 300008, "wikidata": "Q6279", "wikipedia": "Joe Biden"},
              "name": {"first": "Joseph", "middle": "R.", "last": "Biden", "suffix": "Jr."},
              "terms": [{"type": "sen", "start": "1973-01-03", "end": "2009-01-15", "state": "DE", "party": "Democrat",
                         "url": "http://biden.senate.gov"}]}
EXECUTIVE = {"id": {"bioguide": "B000444", "wikidata": "Q6279"},
             "name": {"first": "Joseph", "middle": "Robinette", "last": "Biden", "suffix": "Jr.", "nickname": "Joe"},
             "terms": [{"type": "viceprez", "start": "2009-01-20", "end": "2013-01-20", "party": "Democrat"},
                       {"type": "viceprez", "start": "2013-01-20", "end": "2017-01-20", "party": "Democrat"},
                       {"type": "prez", "start": "2021-01-20", "end": "2025-01-20", "party": "Democrat"}]}


def test_one_person_across_the_legislator_and_executive_files():
    p = P.federal_person("us:B000444", [LEGISLATOR, EXECUTIVE], TODAY, [])
    assert schema.check_person(p) == []
    assert (p["name"], p["sort"], p["body"], p["party"], p["party_name"]) == ("Joe Biden", "Biden, Joseph", "President", "D", "Democrat")
    assert (p["area"], p["area_name"], p["district"], p["current"], p["start"], p["end"]) == ("", "", "", False, "2021-01-20", "2025-01-20")
    assert [(r["body"], r["start"], r["end"]) for r in p["roles"]] == [
        ("Vice President", "2009-01-20", "2017-01-20"), ("President", "2021-01-20", "2025-01-20")]
    assert set(p["roles"][0]) == set(P.ROLE_FIELDS)
    assert p["aliases"] == ["Joseph Biden", "Joseph R. Biden", "Joseph Robinette Biden"]
    assert p["ids"] == {"bioguide": "B000444", "govtrack": "300008", "wikidata": "Q6279", "wikipedia": "Joe Biden"}
    assert p["links"] == []                               # the latest term (the presidency) lists no site
    assert "claims" not in p and "promises" not in p


def test_someone_whose_service_ended_before_2016_is_not_in_the_roster():
    assert P.federal_person("us:X", [LEGISLATOR], TODAY, []) is None


def test_a_sitting_senator_record():
    entry = {"id": {"bioguide": "C001098", "wikidata": "Q2036942"},
             "name": {"first": "Rafael", "middle": "Edward", "last": "Cruz", "nickname": "Ted", "official_full": "Ted Cruz"},
             "terms": [{"type": "sen", "start": "2013-01-03", "end": "2019-01-03", "state": "TX", "party": "Republican"},
                       {"type": "sen", "start": "2019-01-03", "end": "2025-01-03", "state": "TX", "party": "Republican"},
                       {"type": "sen", "start": "2025-01-03", "end": "2031-01-03", "state": "TX", "party": "Republican",
                        "url": "https://www.cruz.senate.gov"}]}
    p = P.federal_person("us:C001098", [entry], TODAY, [])
    assert (p["name"], p["body"], p["area"], p["area_name"], p["current"], p["start"], p["end"]) == (
        "Ted Cruz", "US Senate", "TX", "Texas", True, "2013-01-03", "")
    assert p["links"] == [{"label": "Official site", "url": "https://www.cruz.senate.gov"}]
    assert {"Rafael Cruz", "Rafael Edward Cruz"} <= set(p["aliases"])


# ---------------------------------------------------------------- US states

def state_role(kind, jurisdiction, **extra):
    role = {"type": kind, "jurisdiction": jurisdiction, **extra}
    places = {"ocd-jurisdiction/country:us/state:tx/place:mckinney/government": "McKinney"}
    return P.state_role(role, [{"name": "Republican"}], places, TODAY)


def test_state_bodies_and_districts():
    tx = "ocd-jurisdiction/country:us/state:tx/government"
    assert (state_role("lower", tx, district="30")["body"], state_role("upper", tx, district=4)["district"]) == ("Texas House", "4")
    assert state_role("upper", tx)["body"] == "Texas Senate"
    assert state_role("lower", "ocd-jurisdiction/country:us/state:ca/government")["body"] == "California Assembly"
    assert state_role("lower", "ocd-jurisdiction/country:us/state:va/government")["body"] == "Virginia House of Delegates"
    assert state_role("legislature", "ocd-jurisdiction/country:us/state:ne/government")["body"] == "Nebraska Legislature"
    assert state_role("legislature", "ocd-jurisdiction/country:us/district:dc/government")["body"] == "District of Columbia Council"
    assert state_role("lower", "ocd-jurisdiction/country:us/territory:pr/government")["body"] == "Puerto Rico House"
    for kind, body in (("governor", "Governor"), ("lt_governor", "Lieutenant Governor"), ("secretary of state", "Secretary of State"),
                       ("attorney general", "Attorney General"), ("chief election officer", "Chief Election Officer"), ("treasurer", "Treasurer")):
        r = state_role(kind, tx, district="ignored")
        assert (r["body"], r["level"], r["area"], r["district"]) == (body, "state", "TX", "")


def test_mayors_are_local_and_take_the_place_name():
    r = state_role("mayor", "ocd-jurisdiction/country:us/state:tx/place:mckinney/government")
    assert (r["body"], r["level"], r["area"], r["district"]) == ("Mayor", "local", "TX", "McKinney")
    r = state_role("mayor", "ocd-jurisdiction/country:us/state:tx/place:san_antonio/government")      # not in the list of places
    assert r["district"] == "San Antonio"
    r = state_role("mayor", "ocd-jurisdiction/country:us/state:hi/county:honolulu/government")
    assert (r["level"], r["district"]) == ("local", "Honolulu")
    dc = state_role("governor", "ocd-jurisdiction/country:us/district:dc/government")                  # DC has a mayor, not a governor
    assert (dc["body"], dc["level"], dc["district"]) == ("Mayor", "local", "District of Columbia")


def test_unknown_jurisdictions_are_not_guessed():
    assert state_role("upper", "ocd-jurisdiction/country:ca/province:on/government") is None
    assert state_role("upper", "ocd-jurisdiction/country:us/state:zz/government") is None


def test_state_person_record():
    doc = {"id": "ocd-person/dd3e49ca-2b2b-4a83-ae63-0ade6ccef73f", "name": "A.J. Louderback", "given_name": "A.J.",
           "family_name": "Louderback", "party": [{"name": "Republican"}],
           "roles": [{"start_date": "2025-01-14", "type": "lower", "jurisdiction": "ocd-jurisdiction/country:us/state:tx/government", "district": "30"}],
           "links": [{"url": "https://house.texas.gov/members/4620"}, {"url": "ftp://no", "note": "webform"}],
           "other_names": [{"name": "A. Louderback"}, {"name": "Louderback, A.J."}]}
    p = P.state_person(doc, {}, TODAY, [])
    assert schema.check_person(p) == []
    assert (p["id"], p["sort"], p["level"], p["body"], p["party"], p["area"], p["area_name"], p["district"], p["current"]) == (
        "usst:dd3e49ca-2b2b-4a83-ae63-0ade6ccef73f", "Louderback, A.J.", "state", "Texas House", "R", "TX", "Texas", "30", True)
    assert p["links"] == [{"label": "Website", "url": "https://house.texas.gov/members/4620"}]         # only http(s) links
    assert "A. Louderback" in p["aliases"] and "AJ Louderback" in p["aliases"]
    assert P.state_person({"id": "not-an-id", "name": "X"}, {}, TODAY, []) is None
    old = dict(doc, roles=[{"end_date": "2014-12-31", "type": "lower", "jurisdiction": "ocd-jurisdiction/country:us/state:tx/government", "district": "30"}])
    assert P.state_person(old, {}, TODAY, []) is None


# ---------------------------------------------------------------- UK

def test_peer_and_plain_names():
    assert P.uk_name({"given_name": "Keir", "family_name": "Starmer", "honorific_prefix": "Sir"}) == "Keir Starmer"
    assert P.uk_name({"honorific_prefix": "Baroness", "lordname": "Adams", "lordofname": "Craigielea"}) == "Baroness Adams of Craigielea"
    assert P.uk_name({"honorific_prefix": "Lord", "lordname": "Botham", "lordofname": ""}) == "Lord Botham"
    assert P.uk_name({"honorific_prefix": "Bishop", "lordname": "", "lordofname": "Coventry"}) == "Bishop of Coventry"


def test_uk_names_keep_real_names_and_drop_office_titles():
    cameron = {"other_names": [
        {"name": "The Prime Minister", "note": "Alternate", "start_date": "2010-05-06"},
        {"end_date": "2023-11-16", "family_name": "Cameron", "given_name": "David", "note": "Main"},
        {"given_name": "David", "honorific_prefix": "Lord", "lordname": "Cameron", "lordofname": "Chipping Norton", "note": "Main", "start_date": "2023-11-17"}]}
    name, sort, others = P.uk_names(cameron, [])
    assert (name, sort) == ("Lord Cameron of Chipping Norton", "Cameron, David")
    assert "David Cameron" in others and "The Prime Minister" not in others
    assert P.tidy_aliases(name, others) == ["David Cameron"]

    miliband = {"other_names": [{"family_name": "Miliband", "given_name": "Ed", "note": "Main"},
                                {"family_name": "Milliband", "note": "Alternate"}, {"name": "Edward Miliband", "note": "Alternate"},
                                {"name": "Speaker", "note": "Alternate"}, {"name": "The Deputy Prime Minister", "note": "Alternate"}]}
    name, sort, others = P.uk_names(miliband, [{"name": {"given_name": "Edward", "family_name": "Miliband"}}])
    assert (name, sort) == ("Ed Miliband", "Miliband, Ed")
    assert P.tidy_aliases(name, others) == ["Ed Milliband", "Edward Miliband"]

    bishop = {"other_names": [{"given_name": "Sophie", "honorific_prefix": "Bishop", "lordname": "", "lordofname": "Coventry",
                               "note": "Main", "surname": "Jelley"}]}
    name, sort, others = P.uk_names(bishop, [])
    assert name == "Bishop of Coventry" and set(P.tidy_aliases(name, others)) == {"The Bishop of Coventry", "Sophie Jelley"}


def test_office_titles_lose_only_a_leading_the():
    assert P.uk_office_title("The Prime Minister") == "Prime Minister"
    assert P.uk_office_title(" The Deputy Prime Minister ") == "Deputy Prime Minister"
    assert P.uk_office_title("Minister of State (Theatre)") == "Minister of State (Theatre)"


def test_seats_are_joined_across_a_dissolution_but_not_a_resignation():
    def seat(start, end, start_reason, end_reason, party="Ref", name="Reform UK"):
        return P.raw_role("House of Commons", "national", start, end, party=party, party_name=name, area="England",
                          district="Clacton", start_reason=start_reason, end_reason=end_reason)
    through_elections = [seat("2015-05-08", "2017-05-03", "general_election", "dissolution"),
                         seat("2017-06-09", "2019-11-06", "general_election", "dissolution"),
                         seat("2019-12-13", None, "general_election", "")]
    assert [(r["start"], r["end"]) for r in settle(through_elections, P.uk_seat_joins)[0]] == [("2015-05-08", "")]
    by_election = [seat("2024-07-05", "2026-07-08", "general_election", "resigned"), seat("2026-08-14", None, "by_election", "")]
    assert [(r["start"], r["end"]) for r in settle(by_election, P.uk_seat_joins)[0]] == [("2024-07-05", "2026-07-08"), ("2026-08-14", "")]
    no_reasons = [seat("2015-05-08", "2017-05-03", "", ""), seat("2017-06-09", None, "", "")]
    assert len(settle(no_reasons, P.uk_seat_joins)[0]) == 2                         # the source does not say why: not joined


class FakeNations:
    def nation(self, post):
        return {"Holborn and St Pancras": "England", "Glasgow Southside": "Scotland"}.get(post.get("area", {}).get("name", ""), "")


POSTS = {"cons/1": {"id": "cons/1", "organization_id": "house-of-commons", "area": {"name": "Holborn and St Pancras"}},
         "cons/2": {"id": "cons/2", "organization_id": "scottish-parliament", "area": {"name": "Glasgow Southside"}},
         "cons/3": {"id": "cons/3", "organization_id": "london-assembly", "area": {"name": "Greater London"}}}
PARTIES = {"labour": "Labour", "scottish-national-party": "Scottish National Party", "speaker": "Speaker", "crossbench": "Crossbench"}


def uk(person, memberships, offices=()):
    notes = []
    return P.uk_person(person, memberships, list(offices), POSTS, PARTIES, FakeNations(), TODAY, notes), notes


def test_uk_mp_who_was_prime_minister():
    person = {"id": "uk.org.publicwhip/person/25353",
              "identifiers": [{"identifier": "4514", "scheme": "datadotparl_id"}, {"identifier": "Q6383803", "scheme": "wikidata"}],
              "other_names": [{"family_name": "Starmer", "given_name": "Keir", "note": "Main"}]}
    memberships = [
        {"person_id": person["id"], "post_id": "cons/1", "on_behalf_of_id": "labour", "start_date": "2015-05-08", "end_date": "2017-05-03",
         "start_reason": "general_election", "end_reason": "dissolution"},
        {"person_id": person["id"], "post_id": "cons/1", "on_behalf_of_id": "labour", "start_date": "2017-06-09", "end_date": "2026-09-01",
         "start_reason": "general_election", "end_reason": "resigned"}]
    offices = [{"role": "The Prime Minister", "start_date": "2024-07-05", "end_date": "2026-07-20", "source": "datadotparl/governmentpost"}]
    (shard, p), notes = uk(person, memberships, offices)
    assert shard == "uk-commons" and notes == [] and schema.check_person(p) == []
    assert (p["id"], p["name"], p["sort"], p["level"], p["body"], p["party"], p["party_name"]) == (
        "uk:25353", "Keir Starmer", "Starmer, Keir", "national", "House of Commons", "Lab", "Labour")
    assert (p["area"], p["area_name"], p["district"], p["current"], p["start"], p["end"]) == (
        "England", "England", "Holborn and St Pancras", False, "2015-05-08", "2026-09-01")
    assert p["roles"] == [
        {"body": "House of Commons", "party": "Lab", "area": "England", "district": "Holborn and St Pancras",
         "start": "2015-05-08", "end": "2026-09-01", "title": ""},
        {"body": "UK Government", "party": "Lab", "area": "", "district": "", "start": "2024-07-05", "end": "2026-07-20", "title": "Prime Minister"}]
    assert p["links"] == [{"label": "TheyWorkForYou", "url": "https://www.theyworkforyou.com/mp/25353"},
                          {"label": "UK Parliament", "url": "https://members.parliament.uk/member/4514"}]
    linker = Linker([p], aliases={})
    assert linker.match("Sir Keir Starmer", "UK") == "uk:25353"
    assert linker.match("Keir Starmer", "US") == "uk:25353"       # link.py links a foreign leader only if a role is titled Prime Minister


def test_uk_shards_levels_and_the_latest_seat():
    msp = {"id": "uk.org.publicwhip/person/14105", "identifiers": [{"identifier": "1848", "scheme": "scotparl_id"}],
           "other_names": [{"family_name": "Sturgeon", "given_name": "Nicola", "note": "Main"}]}
    (shard, p), _ = uk(msp, [{"post_id": "cons/2", "on_behalf_of_id": "scottish-national-party", "start_date": "2011-05-06"}])
    assert (shard, p["level"], p["body"], p["party"], p["area"], p["current"]) == ("uk-devolved", "devolved", "Scottish Parliament", "SNP", "Scotland", True)
    assert [l["label"] for l in p["links"]] == ["TheyWorkForYou"] and p["ids"] == {"twfy": "14105", "scotparl": "1848"}

    peer = {"id": "uk.org.publicwhip/person/10777", "other_names": [
        {"end_date": "2023-11-16", "family_name": "Cameron", "given_name": "David", "note": "Main"},
        {"given_name": "David", "honorific_prefix": "Lord", "lordname": "Cameron", "lordofname": "Chipping Norton", "note": "Main"}]}
    memberships = [{"post_id": "cons/1", "on_behalf_of_id": "labour", "start_date": "2015-05-08", "end_date": "2016-09-12"},
                   {"organization_id": "house-of-lords", "on_behalf_of_id": "crossbench", "start_date": "1997"}]
    (shard, p), _ = uk(peer, memberships)
    assert (shard, p["body"], p["party"], p["party_name"], p["area"], p["district"], p["start"], p["end"], p["current"]) == (
        "uk-lords", "House of Lords", "XB", "Crossbench", "", "", "", "", True)

    speaker = {"id": "uk.org.publicwhip/person/1", "other_names": [{"family_name": "Hoyle", "given_name": "Lindsay", "note": "Main"}]}
    (_, p), _ = uk(speaker, [{"post_id": "cons/1", "on_behalf_of_id": "speaker", "start_date": "2019-12-13"}])
    assert (p["party"], p["party_name"]) == ("Oth", "Speaker")


def test_uk_people_without_a_seat_since_2016_are_left_out():
    person = {"id": "uk.org.publicwhip/person/2", "other_names": [{"family_name": "Old", "given_name": "Member", "note": "Main"}]}
    assert uk(person, [{"post_id": "cons/1", "on_behalf_of_id": "labour", "start_date": "2001-06-07", "end_date": "2015-03-30"}])[0] is None
    assert uk(person, [{"post_id": "cons/3", "on_behalf_of_id": "labour", "start_date": "2021-05-08"}])[0] is None    # London Assembly only
    minister_only = [{"role": "The Prime Minister", "start_date": "2024-07-05", "source": "datadotparl/governmentpost"}]
    assert uk(person, [], minister_only)[0] is None


def test_seat_nations_use_the_2025_table_then_the_2010_layout(tmp_path):
    (tmp_path / "2025-constituencies").mkdir()
    (tmp_path / "2025-constituencies" / "parl_constituencies_2025_nogeom.csv").write_text(
        "name,gss_code,nation,region\nAberafan Maesteg,W07000081,Wales,Wales\nAberdeen North,S14000060,Scotland,Scotland\n", encoding="utf-8")
    (tmp_path / "hexmaps" / "maps").mkdir(parents=True)
    (tmp_path / "hexmaps" / "maps" / "constituencies.hexjson").write_text(
        json.dumps({"hexes": {"W07000049": {"n": "Aberavon"}, "N06000001": {"n": "Belfast East"}}}), encoding="utf-8")
    notes = []
    nations = P.SeatNations(tmp_path, notes)
    assert notes == []
    assert nations.nation({"area": {"name": "Somewhere else"}, "identifiers": [{"scheme": "gss", "identifier": "S14000060"}]}) == "Scotland"
    assert nations.nation({"area": {"name": "Aberafan  Maesteg"}}) == "Wales"            # by name when the post has no code
    assert nations.nation({"area": {"name": "Aberavon"}}) == "Wales"                     # a seat abolished in 2024
    assert nations.nation({"area": {"name": "Belfast East"}}) == "Northern Ireland"
    assert nations.nation({"area": {"name": "Nowhere"}}) == ""                           # not recorded: left empty
    (tmp_path / "hexmaps" / "maps" / "constituencies.hexjson").unlink()
    notes = []
    assert P.SeatNations(tmp_path, notes).nation({"area": {"name": "Aberavon"}}) == "" and len(notes) == 1


# ---------------------------------------------------------------- the lists kept by hand: the US Cabinet and the missing governors

LIST_SOURCE = "https://example.org/former-secretaries"


def on_roster(pid, name, *roles, aliases=()):
    """A record as the sources give it. Each role is (body, level, party, area, district, start, end)."""
    raw = [P.raw_role(b, lv, s, e, party=pt, party_name={"D": "Democrat", "R": "Republican"}.get(pt, ""), area=a, district=d) for b, lv, pt, a, d, s, e in roles]
    return P.person_record(pid=pid, name=name, sort=P.sort_name(name), country="US", roles=settle(raw)[0], aliases=list(aliases), ids={}, links=[],
                           area_names=STATE_NAME)


def secretary(name, *roles, **more):
    """A row of cabinet.yml. Each role is (title, start, end)."""
    return {"name": name, "source": LIST_SOURCE, **more,
            "roles": [{"title": t, "department": "Department of Examples", "start": s, "end": e, "president": "Pat Leaderman"} for t, s, e in roles]}


def cabinet(rows, *people, kept=(), today=TODAY):
    """add_cabinet() on a small roster: (the shard us-cabinet, everyone by id, notes, errors)."""
    shards, notes, errors = {"us-federal": list(people)}, [], []
    P.add_cabinet(rows, shards, {"us-state-TX": list(kept)} if kept else {}, today, notes, errors)
    return shards["us-cabinet"], {p["id"]: p for rows_ in shards.values() for p in rows_}, notes, errors


def test_a_cabinet_member_with_no_other_record_gets_one():
    own, _, notes, errors = cabinet([secretary("Dale R. Invented Jr.", ("Secretary of Examples", "2025-02-13", ""),
                                               aliases=["DRI Jr.", "Dale Invented Jr."], official="https://www.example.gov/cabinet/")])
    p, = own
    assert (notes, errors) == ([], []) and schema.check_person(p) == []
    assert (p["id"], p["sort"], p["country"], p["level"], p["body"], p["party"], p["party_name"], p["area"], p["area_name"], p["district"]) == (
        "us:cab-dale-r-invented-jr", "Invented, Dale R.", "US", "national", "US Cabinet", "", "", "", "", "")
    assert (p["current"], p["start"], p["end"]) == (True, "2025-02-13", "")
    assert p["roles"] == [{"body": "US Cabinet", "party": "", "area": "", "district": "", "start": "2025-02-13", "end": "", "title": "Secretary of Examples"}]
    assert p["links"] == [{"label": "example.gov", "url": "https://www.example.gov/cabinet/"}, {"label": "Dates in office (example.org)", "url": LIST_SOURCE}]
    linker = Linker([p], aliases={})
    for printed in ("Dale R. Invented Jr.", "Dale R. Invented, Jr.", "Dale. R. Invented Jr.", "Secretary Dale Invented Jr.", "DRI Jr.", "DRI, Jr."):
        assert linker.match(printed, "US") == p["id"], printed
    for printed in ("DRI", "Invented Jr.", "Invented", "Dale R. Invented Sr."):                    # one word, or somebody else
        assert linker.match(printed, "US") is None, printed


def test_a_cabinet_role_goes_on_the_record_someone_already_has():
    senator = on_roster("us:S1", "Ana Testwell", ("US Senate", "national", "R", "FL", "", "2011-01-05", "2025-01-20"))
    governor = on_roster("usst:g1", "Bo Governo", ("Governor", "state", "D", "RI", "", "2015-01-06", "2021-03-02"))
    own, by_id, notes, errors = cabinet([secretary("Ana Testwell", ("Secretary of State", "2025-01-21", ""), **{"is": "us:S1"}),
                                         secretary("Bo Governo", ("Secretary of Commerce", "2021-03-03", "2025-01-20"), **{"is": "usst:g1"})], senator, governor)
    assert (own, notes, errors) == ([], [], []) and set(by_id) == {"us:S1", "usst:g1"}                    # nobody is listed twice
    p = by_id["us:S1"]
    assert schema.check_person(p) == [] and [r["body"] for r in p["roles"]] == ["US Senate", "US Cabinet"]
    assert (p["level"], p["body"], p["party"], p["party_name"], p["area"], p["area_name"], p["current"], p["start"], p["end"]) == (
        "national", "US Cabinet", "R", "Republican", "", "", True, "2025-01-21", "")                       # the party of the seat they left
    assert p["roles"][0]["area"] == "FL" and p["links"][-1]["url"] == LIST_SOURCE
    g = by_id["usst:g1"]
    assert (g["level"], g["body"], g["party"], g["area"], g["current"], g["end"]) == ("national", "US Cabinet", "D", "", False, "2025-01-20")
    linker = Linker(list(by_id.values()), aliases={})
    assert linker.match("Bo Governo", "US", on="2018-05-01") == linker.match("Bo Governo", "US", on="2023-05-01") == "usst:g1"


def test_a_seat_won_after_the_cabinet_is_the_latest_one_again():
    member = on_roster("us:H1", "Cy Return", ("US House", "national", "R", "MT", "MT-AL", "2015-01-06", "2017-03-01"),
                       ("US House", "national", "R", "MT", "MT-1", "2023-01-03", "2027-01-03"))
    _, by_id, _, errors = cabinet([secretary("Cy Return", ("Secretary of the Interior", "2017-03-01", "2019-01-02"), **{"is": "us:H1"})], member)
    p = by_id["us:H1"]
    assert errors == [] and [(r["body"], r["title"], r["party"]) for r in p["roles"]] == [("US House", "", "R"), ("US Cabinet", "Secretary of the Interior", "R"), ("US House", "", "R")]
    assert (p["body"], p["area"], p["area_name"], p["district"], p["current"], p["start"]) == ("US House", "MT", "Montana", "MT-1", True, "2023-01-03")


def test_a_party_on_the_list_wins_over_the_party_of_an_old_seat():
    def member():
        return on_roster("us:H2", "Tam Switched", ("US House", "national", "D", "HI", "HI-2", "2013-01-03", "2021-01-03"))
    row = secretary("Tam Switched", ("Director of Examples", "2025-02-12", "2026-06-19"), **{"is": "us:H2"})
    for more, party in (({}, ("D", "Democrat")), ({"party": "Republican"}, ("R", "Republican"))):
        p = cabinet([{**row, **more}], member())[1]["us:H2"]
        assert (p["party"], p["party_name"]) == party and [r["party"] for r in p["roles"]] == ["D", party[0]], more
    mayor = on_roster("usst:m1", "Kit Mayor", ("Mayor", "local", "", "MA", "Boston", "", "2022-12-31"))
    p = cabinet([secretary("Kit Mayor", ("Secretary of Labor", "2021-03-23", "2023-03-11"), **{"is": "usst:m1"})], mayor)[1]["usst:m1"]
    assert (p["body"], p["party"], p["party_name"]) == ("US Cabinet", "", "")                                 # no source states one: none is guessed


def test_someone_who_enters_congress_after_the_cabinet_is_not_listed_twice():
    row = secretary("Robin Q. Newseat", ("Secretary of Examples", "2021-02-03", "2025-01-20"), aliases=["Robin Newseat"])
    assert [p["id"] for p in cabinet([row])[0]] == ["us:cab-robin-q-newseat"]                              # before: a record of their own
    elected = on_roster("us:N1", "Robin Newseat", ("US Senate", "national", "D", "MI", "", "2026-01-03", "2032-01-03"))
    own, by_id, notes, errors = cabinet([row], elected)
    assert (own, errors) == ([], []) and set(by_id) == {"us:N1"}
    p = by_id["us:N1"]
    assert (p["body"], p["area"], p["current"]) == ("US Senate", "MI", True) and [r["body"] for r in p["roles"]] == ["US Cabinet", "US Senate"]
    assert p["roles"][0]["party"] == ""                                                                    # the Senate seat came later: it says nothing about the party then
    assert "Robin Q. Newseat" in p["aliases"] and len(notes) == 1 and "is taken to be us:N1" in notes[0]


def test_a_namesake_is_not_taken_for_a_cabinet_member():
    row = secretary("Lee Common Jr.", ("Secretary of Examples", "2021-02-03", "2025-01-20"))
    served_together = on_roster("us:C1", "Lee Common", ("US House", "national", "R", "TN", "TN-7", "2019-01-03", "2025-07-20"))
    son = on_roster("us:C2", "Lee Common III", ("US House", "national", "D", "MA", "MA-4", "2026-01-03", "2028-01-03"))
    legislator = on_roster("usst:c3", "Lee Common", ("Ohio House", "state", "R", "OH", "12", "2017-01-03", "2019-01-03"))
    for other, said in ((served_together, True), (son, False), (legislator, True)):
        own, by_id, notes, errors = cabinet([row], other)
        assert [p["id"] for p in own] == ["us:cab-lee-common-jr"] and errors == [], other["id"]
        assert len(by_id[other["id"]]["roles"]) == 1 and bool(notes) == said, (other["id"], notes)              # the owner is told of a namesake
        assert cabinet([{**row, "not": [other["id"]]}], other)[2] == []                                        # and can settle it
    later = on_roster("us:C4", "Lee Common", ("US House", "national", "R", "TN", "TN-7", "2026-01-03", "2028-01-03"))
    assert [p["id"] for p in cabinet([{**row, "not": ["us:C4"]}], later)[0]] == ["us:cab-lee-common-jr"]


def test_an_id_that_is_wrong_or_gone():
    senator = on_roster("us:S1", "Ana Testwell", ("US Senate", "national", "R", "FL", "", "2011-01-05", "2025-01-20"))
    row = secretary("Bo Governo", ("Secretary of Commerce", "2021-03-03", "2025-01-20"))
    own, by_id, _, errors = cabinet([{**row, "is": "us:S1"}], senator)                                     # a mistyped id must not put his office on her page
    assert own == [] and len(by_id["us:S1"]["roles"]) == 1 and errors == ["cabinet.yml: Bo Governo: us:S1 is Ana Testwell in the roster"]
    own, _, notes, errors = cabinet([{**row, "is": "usst:gone"}], senator)
    assert [p["id"] for p in own] == ["us:cab-bo-governo"] and errors == [] and "usst:gone is not in the roster" in notes[0]
    assert "twice" in cabinet([row, row])[3][0]


def test_a_row_with_a_mistake_is_refused_and_the_others_are_used():
    good = secretary("Ana Testwell", ("Secretary of State", "2025-01-21", ""))
    def spoil(**role):
        return {**good, "roles": [{**good["roles"][0], **role}]}
    bad = {"no source": {k: v for k, v in good.items() if k != "source"}, "not a web address": {**good, "source": "former secretaries page"},
           "no name": {**good, "name": ""}, "no roles": {**good, "roles": []}, "a role that is text": {**good, "roles": ["Secretary of State"]},
           "a typing slip in an entry": {**good, "alias": ["Ana T. Testwell"]}, "a typing slip in a role": spoil(ends="2025-01-20"),
           "a surname alone": {**good, "aliases": ["Testwell"]}, "aliases as text": {**good, "aliases": "Ana T. Testwell"},
           "a year is not a day": spoil(start="2025"), "a day that is not one": spoil(end="2025-02-30"), "an end before the start": spoil(end="2024-12-31"),
           "a forgotten end": spoil(end=None), "no title": spoil(title=""), "no president": spoil(president=""), "no department": spoil(department=None),
           "official": {**good, "official": "whitehouse.gov"}}
    for what, row in bad.items():
        own, _, _, errors = cabinet([row, secretary("Bo Governo", ("Secretary of Commerce", "2021-03-03", "2025-01-20"))])
        assert [p["name"] for p in own] == ["Bo Governo"] and len(errors) == 1, what
    assert cabinet([good])[3] == []


def test_a_role_before_2016_or_still_to_come_is_left_out():
    rows = [secretary("Old Hand", ("Secretary of State", "2009-01-21", "2013-02-01")), secretary("Not Yet", ("Secretary of State", "2027-01-20", ""))]
    own, _, notes, errors = cabinet(rows)
    assert (own, notes, errors) == ([], [], [])


def test_a_source_that_failed_does_not_split_anyone_in_two():
    """Last week's file is kept when a source fails. The people in it already have their Cabinet roles, so they are left alone."""
    row = secretary("Bo Governo", ("Secretary of Commerce", "2021-03-03", "2025-01-20"))
    kept = cabinet([{**row, "is": "usst:g1"}], on_roster("usst:g1", "Bo Governo", ("Governor", "state", "D", "RI", "", "2015-01-06", "2021-03-02")))[1]["usst:g1"]
    for again in ({**row, "is": "usst:g1"}, row):                                                          # named by id, or recognised by name last week
        before = json.dumps(kept)
        own, _, _, errors = cabinet([again], kept=[kept])
        assert (own, errors) == ([], []) and json.dumps(kept) == before


def governors(rows, *people, kept=None):
    shards, notes, errors = {"us-state-AK": [p for p in people if p["area"] == "AK"], "us-state-HI": [p for p in people if p["area"] == "HI"]}, [], []
    for state in kept or {}:
        shards.pop(state)
    done = P.add_governors(rows, shards, kept or {}, TODAY, notes, errors)
    return {p["id"]: p for rows_ in shards.values() for p in rows_}, notes, errors, done


def governor_row(name, state, start, end, **more):
    return {"name": name, "source": LIST_SOURCE, "roles": [{"state": state, "start": start, "end": end}], **more}


def test_a_governor_the_source_shows_as_gone_carries_on():
    first_term = on_roster("usst:h1", "Josie Verde", ("Governor", "state", "D", "HI", "", "2022-12-05", "2026-12-07"))
    by_id, notes, errors, _ = governors([governor_row("Josie Verde", "HI", "2026-12-07", "", party="Democratic", **{"is": "usst:h1"})], first_term)
    p = by_id["usst:h1"]
    assert (notes, errors) == ([], []) and schema.check_person(p) == []
    assert [(r["start"], r["end"]) for r in p["roles"]] == [("2022-12-05", "")] and p["current"] and p["area"] == "HI"          # one unbroken role


def test_a_new_governor_and_an_earlier_one():
    legislator = on_roster("usst:a1", "Jo Sitka", ("Alaska House", "state", "D", "AK", "35", "", "2023-01-17"))
    last = on_roster("usst:a2", "Max Before", ("Governor", "state", "R", "AK", "", "2018-12-03", "2026-12-07"))
    rows = [governor_row("Jo Sitka", "AK", "2026-12-07", "", **{"is": "usst:a1"}), governor_row("Bill Earlier", "AK", "2014-12-01", "2018-12-03", party="Independent")]
    by_id, notes, errors, _ = governors(rows, legislator, last)
    assert (notes, errors) == ([], []) and set(by_id) == {"usst:a1", "usst:a2", "usst:gov-bill-earlier"}
    assert [p["name"] for p in by_id.values() if p["current"] and p["body"] == "Governor"] == ["Jo Sitka"]                    # one at a time
    new, old = by_id["usst:a1"], by_id["usst:gov-bill-earlier"]
    assert (new["body"], new["level"], new["party"], new["district"], new["start"]) == ("Governor", "state", "D", "", "2026-12-07")
    assert (old["body"], old["level"], old["party"], old["area_name"], old["end"], old["current"]) == ("Governor", "state", "I", "Alaska", "2018-12-03", False)
    assert schema.check_person(new) == schema.check_person(old) == []


def test_a_governor_row_stands_down_when_the_source_catches_up():
    row = governor_row("Jo Sitka", "AK", "2026-12-07", "", **{"is": "usst:a1"})
    member = ("Alaska House", "state", "D", "AK", "35", "", "2023-01-17")
    same_record = on_roster("usst:a1", "Jo Sitka", member, ("Governor", "state", "D", "AK", "", "2026-12-07", "2030-12-02"))
    new_record = [on_roster("usst:a1", "Jo Sitka", member), on_roster("usst:new", "Jonathan Sitka", ("Governor", "state", "D", "AK", "", "2026-12-07", ""))]
    for people in ([same_record], new_record):
        by_id, notes, errors, done = governors([row], *people)
        assert errors == [] and done["not_needed"] == 1 and "can go" in notes[0]
        assert sum(p["current"] and p["body"] == "Governor" for p in by_id.values()) == 1                                # never two in one state
    assert governors([row], kept={"us-state-AK": [on_roster("usst:a1", "Jo Sitka", member)]})[0] == {}                    # the source failed: last week's file stays


def test_governor_rows_are_checked_like_the_others():
    for bad in (governor_row("Jo Sitka", "Alaska", "2026-12-07", ""), governor_row("Jo Sitka", "AK", "2026-12", ""), {**governor_row("Jo Sitka", "AK", "2026-12-07", ""), "source": ""},
                {**governor_row("Jo Sitka", "AK", "2026-12-07", ""), "is": "usst:h1"}):
        by_id, _, errors, _ = governors([bad], on_roster("usst:h1", "Josie Verde", ("Governor", "state", "D", "HI", "", "2022-12-05", "2026-12-07")))
        assert set(by_id) == {"usst:h1"} and len(errors) == 1, bad


def test_small_helpers_of_the_lists():
    assert (P.name_slug("Julián Castro"), P.name_slug("Robert F. Kennedy Jr.")) == ("julian-castro", "robert-f-kennedy-jr")
    assert [P.sort_name(n) for n in ("Robert F. Kennedy Jr.", "Lloyd J. Austin III", "Linda Thomas-Greenfield", "Cher")] == [
        "Kennedy, Robert F.", "Austin, Lloyd J.", "Thomas-Greenfield, Linda", "Cher"]
    assert P.source_name("https://en.wikipedia.org/wiki/Cabinet_of_Joe_Biden") == "Wikipedia: Cabinet of Joe Biden"
    assert P.source_name("https://raw.githubusercontent.com/owner/data/master/x.csv") == P.source_name("https://github.com/owner/data") == "GitHub: owner/data"
    assert P.source_name("https://www.example.gov/a/b") == "example.gov"
    role = lambda s, e: {"start": s, "end": e}                                                             # noqa: E731
    assert P.overlap_days(role("2020-01-01", "2020-02-01"), role("2020-01-11", "")) == 21
    assert P.overlap_days(role("2020-01-01", "2020-02-01"), role("2020-02-01", "")) == P.overlap_days(role("", "2020-02-01"), role("2021-02-01", "")) == 0


# ---------------------------------------------------------------- the whole run, on a made-up sources folder

def make_sources(root: Path) -> Path:
    import yaml
    cl = root / "congress-legislators"
    cl.mkdir(parents=True)
    current = [{"id": {"bioguide": "C001098", "wikidata": "Q1"}, "name": {"first": "Rafael", "last": "Cruz", "nickname": "Ted", "official_full": "Ted Cruz"},
                "terms": [{"type": "sen", "start": "2013-01-03", "end": "2019-01-03", "state": "TX", "party": "Republican"},
                          {"type": "sen", "start": "2019-01-03", "end": "2031-01-03", "state": "TX", "party": "Republican"}]}]
    (cl / "legislators-current.yaml").write_text(yaml.safe_dump(current), encoding="utf-8")
    (cl / "legislators-historical.yaml").write_text(yaml.safe_dump([LEGISLATOR]), encoding="utf-8")
    trump = {"id": {"govtrack": 412733, "wikidata": "Q22686"}, "name": {"first": "Donald", "middle": "J.", "last": "Trump"},
             "terms": [{"type": "prez", "start": "2017-01-20", "end": "2021-01-20", "party": "Republican"},
                       {"type": "prez", "start": "2025-01-20", "end": "2029-01-20", "party": "Republican"}]}
    (cl / "executive.yaml").write_text(yaml.safe_dump([EXECUTIVE, trump]), encoding="utf-8")

    tx = root / "openstates-people" / "data" / "tx"
    for folder in ("legislature", "executive", "municipalities", "retired"):
        (tx / folder).mkdir(parents=True)
    (root / "openstates-people" / "data" / "us" / "legislature").mkdir(parents=True)        # must be ignored
    (tx / "municipalities.yml").write_text(yaml.safe_dump(
        [{"name": "McKinney", "id": "ocd-jurisdiction/country:us/state:tx/place:mckinney/government"}]), encoding="utf-8")
    state = "ocd-jurisdiction/country:us/state:tx/government"
    docs = {
        "legislature/a.yml": {"id": "ocd-person/00000000-0000-0000-0000-000000000001", "name": "Ann Example", "given_name": "Ann",
                              "family_name": "Example", "party": [{"name": "Democratic"}],
                              "roles": [{"type": "upper", "jurisdiction": state, "district": "4", "start_date": "2023-01-10"}]},
        "executive/g.yml": {"id": "ocd-person/00000000-0000-0000-0000-000000000002", "name": "Greg Sample", "given_name": "Greg",
                            "family_name": "Sample", "party": [{"name": "Republican"}],
                            "roles": [{"type": "governor", "jurisdiction": state, "start_date": "2015-01-20", "end_date": "2019-01-15"},
                                      {"type": "governor", "jurisdiction": state, "start_date": "2019-01-15", "end_date": "2027-01-19"}]},
        "municipalities/m.yml": {"id": "ocd-person/00000000-0000-0000-0000-000000000003", "name": "May Or",
                                 "roles": [{"type": "mayor", "end_date": "2029-05-01",
                                            "jurisdiction": "ocd-jurisdiction/country:us/state:tx/place:mckinney/government"}]},
        "retired/r.yml": {"id": "ocd-person/00000000-0000-0000-0000-000000000004", "name": "Long Gone", "party": [{"name": "Republican"}],
                          "roles": [{"type": "lower", "jurisdiction": state, "district": "9", "end_date": "2011-01-10"}]},
    }
    for rel, doc in docs.items():
        (tx / rel).write_text(yaml.safe_dump(doc), encoding="utf-8")

    pp = root / "parlparse" / "members"
    pp.mkdir(parents=True)
    people = {
        "organizations": [{"id": k, "name": v} for k, v in PARTIES.items()],
        "posts": [{"id": "cons/1", "organization_id": "house-of-commons", "area": {"name": "Holborn and St Pancras"},
                   "identifiers": [{"scheme": "gss", "identifier": "E14001290"}]},
                  {"id": "cons/2", "organization_id": "scottish-parliament", "area": {"name": "Glasgow Southside"}}],
        "persons": [{"id": "uk.org.publicwhip/person/25353", "other_names": [{"family_name": "Starmer", "given_name": "Keir", "note": "Main"}]},
                    {"id": "uk.org.publicwhip/person/14105", "other_names": [{"family_name": "Sturgeon", "given_name": "Nicola", "note": "Main"}]},
                    {"id": "uk.org.publicwhip/person/10003", "other_names": [
                        {"given_name": "Irene", "honorific_prefix": "Baroness", "lordname": "Adams", "lordofname": "Craigielea", "note": "Main"}]},
                    {"id": "uk.org.publicwhip/person/9", "redirect": "uk.org.publicwhip/person/25353"}],
        "memberships": [
            {"id": "m1", "person_id": "uk.org.publicwhip/person/25353", "post_id": "cons/1", "on_behalf_of_id": "labour", "start_date": "2024-07-05"},
            {"id": "m2", "person_id": "uk.org.publicwhip/person/14105", "post_id": "cons/2", "on_behalf_of_id": "scottish-national-party",
             "start_date": "2021-05-08", "end_date": "2026-04-09"},
            {"id": "m3", "person_id": "uk.org.publicwhip/person/10003", "organization_id": "house-of-lords", "on_behalf_of_id": "labour",
             "start_date": "2005-07-18"},
            {"id": "m4", "redirect": "m1"}],
    }
    (pp / "people.json").write_text(json.dumps(people), encoding="utf-8")
    (pp / "ministers-2010.json").write_text(json.dumps({"memberships": [
        {"person_id": "uk.org.publicwhip/person/25353", "role": "The Prime Minister", "start_date": "2024-07-05", "source": "datadotparl/governmentpost"},
        {"person_id": "uk.org.publicwhip/person/25353", "role": "Leader of HM Official Opposition", "start_date": "2020-04-04",
         "end_date": "2024-07-05", "source": "datadotparl/oppositionpost"}]}), encoding="utf-8")
    (root / "2025-constituencies").mkdir()
    (root / "2025-constituencies" / "parl_constituencies_2025_nogeom.csv").write_text(
        "name,gss_code,nation,region\nHolborn and St Pancras,E14001290,England,London\n", encoding="utf-8")
    return root


def test_build_writes_sorted_valid_shards(tmp_path):
    sources, out = make_sources(tmp_path / "sources"), tmp_path / "people"
    summary = P.build(sources, out, TODAY, cabinet=None, governors=None)
    assert summary["errors"] == []
    assert summary["shards"] == {"us-federal": 3, "us-state-TX": 3, "uk-commons": 1, "uk-lords": 1, "uk-devolved": 1}
    assert sorted(f.name for f in out.iterdir()) == ["uk-commons.jsonl", "uk-devolved.jsonl", "uk-lords.jsonl", "us-federal.jsonl", "us-state-TX.jsonl"]
    federal = read_jsonl(out / "us-federal.jsonl")
    assert [p["id"] for p in federal] == ["us:B000444", "us:C001098", "us:wdQ22686"]             # Biden, Cruz, Trump: by sort key
    assert [p["current"] for p in federal] == [False, True, True]
    texas = {p["name"]: p for p in read_jsonl(out / "us-state-TX.jsonl")}
    assert set(texas) == {"Ann Example", "Greg Sample", "May Or"}                                 # "Long Gone" left before 2016
    assert (texas["Greg Sample"]["body"], texas["Greg Sample"]["start"], texas["Greg Sample"]["end"]) == ("Governor", "2015-01-20", "")
    assert (texas["May Or"]["level"], texas["May Or"]["district"], texas["May Or"]["party"]) == ("local", "McKinney", "")
    pm = read_jsonl(out / "uk-commons.jsonl")[0]
    assert [r["title"] for r in pm["roles"]] == ["", "Prime Minister"]                            # the opposition post is not a government office
    for f in out.iterdir():
        rows = read_jsonl(f)
        assert rows == sorted(rows, key=lambda p: (p["sort"], p["id"]))
        assert all(schema.check_person(p) == [] for p in rows)
    assert summary["current_by_body"]["President"] == 1


def test_build_adds_the_two_lists_kept_by_hand(tmp_path):
    import shutil
    import yaml
    sources, out = make_sources(tmp_path / "sources"), tmp_path / "people"
    cab, gov = tmp_path / "cabinet.yml", tmp_path / "governors.yml"
    cab.write_text(yaml.safe_dump([secretary("Ted Cruz", ("Secretary of Examples", "2026-11-02", ""), **{"is": "us:C001098"}),
                                   secretary("Sam Appointed", ("Secretary of Labor", "2021-03-23", "2023-03-11"))]), encoding="utf-8")
    gov.write_text(yaml.safe_dump([governor_row("Pat Paston", "TX", "2011-01-18", "2016-01-20")]), encoding="utf-8")
    summary = P.build(sources, out, TODAY, cabinet=cab, governors=gov)
    assert summary["errors"] == [] and summary["listed"] == {"governors": {"people": 0, "not_needed": 1}, "cabinet": {"people": 2, "roles": 2, "added_to_a_record": 1}}
    assert summary["shards"] == {"us-cabinet": 1, "us-federal": 3, "us-state-TX": 3, "uk-commons": 1, "uk-lords": 1, "uk-devolved": 1}
    assert [p["id"] for p in read_jsonl(out / "us-cabinet.jsonl")] == ["us:cab-sam-appointed"]
    cruz = next(p for p in read_jsonl(out / "us-federal.jsonl") if p["id"] == "us:C001098")
    assert (cruz["body"], cruz["area"], cruz["current"]) == ("US Cabinet", "", True)                       # his Senate term is still open in the made-up source
    for f in out.iterdir():
        assert all(schema.check_person(p) == [] and set(p) == RECORD_KEYS for p in read_jsonl(f)), f.name

    # one source fails: its file is left as it was, and the two people still have one record each
    before = (out / "us-federal.jsonl").read_bytes()
    shutil.rmtree(sources / "congress-legislators")
    summary = P.build(sources, out, TODAY, cabinet=cab, governors=gov)
    assert len(summary["errors"]) == 1 and summary["errors"][0].startswith("US federal:")
    assert (out / "us-federal.jsonl").read_bytes() == before and [p["id"] for p in read_jsonl(out / "us-cabinet.jsonl")] == ["us:cab-sam-appointed"]

    # a list that cannot be read fails the run, and what it held last time is kept
    cab.write_text("- name: [unclosed", encoding="utf-8")
    summary = P.build(sources, out, TODAY, cabinet=cab, governors=gov)
    assert any(e.startswith("cabinet.yml:") for e in summary["errors"]) and [p["id"] for p in read_jsonl(out / "us-cabinet.jsonl")] == ["us:cab-sam-appointed"]


def test_one_missing_source_does_not_stop_the_others_and_a_shrunken_shard_is_not_written(tmp_path):
    import shutil
    sources, out = make_sources(tmp_path / "sources"), tmp_path / "people"
    shutil.rmtree(sources / "parlparse")
    summary = P.build(sources, out, TODAY, cabinet=None, governors=None)
    assert len(summary["errors"]) == 1 and summary["errors"][0].startswith("UK:")
    assert (out / "us-federal.jsonl").is_file() and not (out / "uk-commons.jsonl").exists()

    filler = [{"id": f"us:X{i:05d}", "sort": "x"} for i in range(40)]
    (out / "us-federal.jsonl").write_text("".join(json.dumps(r) + "\n" for r in filler), encoding="utf-8")
    summary = P.build(sources, out, TODAY, cabinet=None, governors=None)
    assert any("kept the old file" in e for e in summary["errors"])
    assert len(read_jsonl(out / "us-federal.jsonl")) == 40


# ================================================================ the real output (skipped until it exists)

PEOPLE_DIR = ROOT / "ledger" / "people"
built = pytest.mark.skipif(not (PEOPLE_DIR / "us-federal.jsonl").is_file() or not (PEOPLE_DIR / "uk-commons.jsonl").is_file(),
                           reason="ledger/people has not been built yet")
SHARD_NAME = re.compile(r"^(us-federal|us-cabinet|us-state-[A-Z]{2}|uk-commons|uk-lords|uk-devolved)$")
RECORD_KEYS = {"id", "name", "sort", "country", "level", "body", "party", "party_name", "area", "area_name", "district",
               "current", "start", "end", "roles", "ids", "links", "aliases"}
US_KEYS = {"D", "R", "I", "Oth", ""}
UK_KEYS = set("Con Lab LD SNP Grn Ref PC DUP SF SDLP APNI UUP XB Oth".split()) | {""}
NATIONS = {"England", "Scotland", "Wales", "Northern Ireland"}
STATES_50 = set(STATE_NAME) - {"DC", "PR", "GU", "VI", "AS", "MP"}


@pytest.fixture(scope="module")
def shards():
    return {f.stem: read_jsonl(f) for f in sorted(PEOPLE_DIR.glob("*.jsonl"))}


@pytest.fixture(scope="module")
def everyone(shards):
    return [p for rows in shards.values() for p in rows]


@pytest.fixture(scope="module")
def by_id(everyone):
    return {p["id"]: p for p in everyone}


def sitting(people, body):
    return [p for p in people if p["current"] and p["body"] == body]


def held(person, body, start, end, **more):
    """True if the person has a role in that body with exactly these dates (and any other fields given)."""
    return any(r["body"] == body and r["start"] == start and r["end"] == end and all(r[k] == v for k, v in more.items())
               for r in person["roles"])


@built
def test_real_shard_names_and_sizes(shards):
    assert all(SHARD_NAME.match(name) for name in shards), [n for n in shards if not SHARD_NAME.match(n)]
    for name in ("us-federal", "us-cabinet", "uk-commons", "uk-lords", "uk-devolved", "us-state-TX", "us-state-CA", "us-state-NE", "us-state-DC"):
        assert shards.get(name), f"{name} is missing or empty"
    assert len([n for n in shards if n.startswith("us-state-")]) >= 50


@built
def test_real_every_record_passes_the_schema(shards):
    for name, rows in shards.items():
        for p in rows:
            assert schema.check_person(p) == [], (name, p["id"])
            assert set(p) == RECORD_KEYS, (name, p["id"], set(p) ^ RECORD_KEYS)
            assert all(set(r) == set(P.ROLE_FIELDS) for r in p["roles"]), p["id"]


@built
def test_real_ids_are_unique_across_all_shards(everyone):
    twice = [i for i, n in Counter(p["id"] for p in everyone).items() if n > 1]
    assert twice == []


@built
def test_real_shards_are_sorted_and_ids_fit_their_shard(shards):
    for name, rows in shards.items():
        assert rows == sorted(rows, key=lambda p: (p["sort"], p["id"])), name
        prefix = "us:" if name == "us-federal" else "us:cab-" if name == "us-cabinet" else "usst:" if name.startswith("us-state-") else "uk:"
        country = "UK" if name.startswith("uk-") else "US"
        assert all(p["id"].startswith(prefix) and p["country"] == country for p in rows), name
    assert {p["body"] for p in shards["uk-commons"]} == {"House of Commons"}
    assert {p["body"] for p in shards["uk-lords"]} == {"House of Lords"}
    assert {p["body"] for p in shards["uk-devolved"]} == {"Scottish Parliament", "Senedd", "Northern Ireland Assembly"}
    assert {p["body"] for p in shards["us-federal"]} == {"President", "Vice President", "US Cabinet", "US Senate", "US House"}
    assert {p["body"] for p in shards["us-cabinet"]} == {"US Cabinet"}


@built
def test_real_records_agree_with_their_own_roles(everyone):
    for p in everyone:
        seats = [r for r in p["roles"] if r["body"] != P.GOVERNMENT]
        assert seats, p["id"]
        latest = max(seats, key=lambda r: (r["end"] == "", r["end"], r["start"]))
        assert (p["body"], p["party"], p["area"], p["district"], p["start"], p["end"]) == (
            latest["body"], latest["party"], latest["area"], latest["district"], latest["start"], latest["end"]), p["id"]
        assert p["current"] == any(r["end"] == "" for r in seats), p["id"]
        assert all(r["end"] == "" or r["end"] >= "2016-01-01" for r in p["roles"]), p["id"]       # nothing from before the ledger
        assert all(not r["start"] or not r["end"] or r["start"] <= r["end"] for r in p["roles"]), p["id"]
        keys = [(r["start"] or r["end"] or "9999-12-31", r["end"] or "9999-12-31") for r in p["roles"]]
        assert keys == sorted(keys), p["id"]                                                      # oldest first
        assert p["name"] and p["sort"] and name_key(p["name"]), p["id"]
        assert all((len(name_key(a).split()) >= 2 or gen_suffix(a)) and name_key(a) != name_key(p["name"]) for a in p["aliases"]), p["id"]
        assert all(l["url"].startswith(("http://", "https://")) and l["label"] for l in p["links"]), p["id"]


@built
def test_real_party_keys_levels_and_areas(everyone):
    for p in everyone:
        if p["country"] == "US":
            assert all(r["party"] in US_KEYS for r in p["roles"]), p["id"]
            assert all(r["area"] in STATE_NAME or (r["area"] == "" and r["body"] in ("President", "Vice President", "US Cabinet")) for r in p["roles"]), p["id"]
            assert all((r["area"], r["district"]) == ("", "") and r["title"] for r in p["roles"] if r["body"] == "US Cabinet"), p["id"]   # no seat, no place, always an office
            assert p["area_name"] == STATE_NAME.get(p["area"], ""), p["id"]
            assert p["level"] == ("national" if p["id"].startswith("us:") or p["body"] == "US Cabinet" else "local" if p["body"] == "Mayor" else "state"), p["id"]
        else:
            assert all(r["party"] in UK_KEYS for r in p["roles"]), p["id"]
            assert all(r["area"] in NATIONS | {""} for r in p["roles"]), p["id"]
            assert p["level"] == ("devolved" if p["body"] in ("Scottish Parliament", "Senedd", "Northern Ireland Assembly") else "national"), p["id"]
            assert p["area_name"] == p["area"]
        assert (p["party"] == "") == (p["party_name"] == ""), p["id"]                             # a group key always has the source's wording


@built
def test_real_seat_counts(shards):
    """No body may have more sitting members than it has seats. It may have a few fewer (vacancies),
    or none at all for a body that dissolves before an election; the Senate never does."""
    federal = shards["us-federal"]
    senators = sitting(federal, "US Senate")
    house = sitting(federal, "US House")
    voting = [p for p in house if p["area"] in STATES_50]
    assert 90 <= len(senators) <= 100
    assert all(n <= 2 for n in Counter(p["area"] for p in senators).values())                     # two per state
    assert len(voting) == 0 or 392 <= len(voting) <= 435
    assert all(n == 1 for n in Counter(p["district"] for p in house).values())                    # one member per district
    assert {p["area"] for p in house} - STATES_50 <= {"DC", "PR", "GU", "VI", "AS", "MP"} and len(house) - len(voting) <= 6
    assert len(sitting(federal, "President")) <= 1 and len(sitting(federal, "Vice President")) <= 1
    for shard, body, seats in (("uk-commons", "House of Commons", 650), ("uk-devolved", "Scottish Parliament", 129),
                               ("uk-devolved", "Senedd", 96), ("uk-devolved", "Northern Ireland Assembly", 90)):
        n = len(sitting(shards[shard], body))
        assert n == 0 or 0.9 * seats <= n <= seats, (body, n)
    mps = sitting(shards["uk-commons"], "House of Commons")
    assert all(n == 1 for n in Counter(p["district"] for p in mps).values())                      # one MP per constituency
    assert 600 <= len(sitting(shards["uk-lords"], "House of Lords")) <= 1000


@built
def test_real_state_executives(shards):
    for name, rows in shards.items():
        if name.startswith("us-state-"):
            governors = [p for p in rows if p["current"] and p["body"] == "Governor"]
            assert len(governors) <= 1, (name, [p["name"] for p in governors])
            assert all(p["area"] == name[-2:] for p in rows if p["level"] == "state"), name
    all_governors = [p for name, rows in shards.items() if name.startswith("us-state-") for p in rows if p["current"] and p["body"] == "Governor"]
    assert 40 <= len(all_governors) <= 51                                                          # 50 states and Puerto Rico
    assert {"AK", "HI"} <= {p["area"] for p in all_governors}                                      # config/governors.yml until the source has them
    assert not any(p["body"] == "Governor" for p in shards["us-state-DC"])                         # DC has a mayor
    nebraska = {p["body"] for p in shards["us-state-NE"] if p["level"] == "state" and "Nebraska" in p["body"]}
    assert nebraska == {"Nebraska Legislature"}
    assert len(sitting(shards["us-state-NE"], "Nebraska Legislature")) <= 49
    assert len(sitting(shards["us-state-CA"], "California Senate")) <= 40 and len(sitting(shards["us-state-CA"], "California Assembly")) <= 80
    assert len(sitting(shards["us-state-TX"], "Texas Senate")) <= 31 and len(sitting(shards["us-state-TX"], "Texas House")) <= 150


@built
def test_real_presidents_and_vice_presidents(by_id):
    trump, biden, obama = by_id["us:wdQ22686"], by_id["us:B000444"], by_id["us:O000167"]
    assert trump["name"] == "Donald Trump" and trump["body"] == "President" and trump["party"] == "R"
    assert held(trump, "President", "2017-01-20", "2021-01-20")
    assert any(r["body"] == "President" and r["start"] == "2025-01-20" for r in trump["roles"])
    assert biden["name"] == "Joe Biden" and held(biden, "President", "2021-01-20", "2025-01-20") and held(biden, "Vice President", "2009-01-20", "2017-01-20")
    assert not biden["current"] and biden["party"] == "D"
    assert obama["body"] == "President" and held(obama, "President", "2009-01-20", "2017-01-20") and not obama["current"]
    assert held(by_id["us:P000587"], "Vice President", "2017-01-20", "2021-01-20")                 # Mike Pence
    harris = by_id["us:H001075"]
    assert held(harris, "Vice President", "2021-01-20", "2025-01-20") and held(harris, "US Senate", "2017-01-03", "2021-01-18", area="CA")
    assert any(r["body"] == "Vice President" and r["start"] == "2025-01-20" for r in by_id["us:V000137"]["roles"])   # J.D. Vance
    linker = Linker(list(by_id.values()), aliases={})
    for printed, pid in (("Donald Trump", "us:wdQ22686"), ("Donald J. Trump", "us:wdQ22686"), ("Joe Biden", "us:B000444"),
                         ("Barack Obama", "us:O000167"), ("Kamala Harris", "us:H001075"), ("JD Vance", "us:V000137")):
        assert linker.match(printed, "US") == pid, printed


@built
def test_real_members_of_congress_and_governors(by_id, everyone):
    sanders = by_id["us:S000033"]
    assert any(r["body"] == "US Senate" and r["area"] == "VT" and r["party"] == "I" and r["start"] == "2007-01-04" for r in sanders["roles"])
    assert "Bernie Sanders" in [sanders["name"]] + sanders["aliases"]
    assert any(r["body"] == "US Senate" and r["area"] == "KY" and r["start"] == "1985-01-03" for r in by_id["us:M000355"]["roles"])   # Mitch McConnell
    sinema = by_id["us:S001191"]                                                                   # changed party in mid-term
    assert held(sinema, "US Senate", "2019-01-03", "2022-12-08", party="D") and held(sinema, "US Senate", "2022-12-09", "2025-01-03", party="I")
    assert held(sinema, "US House", "2013-01-03", "2019-01-03", district="AZ-9")
    delegates = [p for p in everyone if p["body"] == "US House" and p["area"] == "DC"]
    assert delegates and all(p["district"] == "DC-AL" for p in delegates)
    governors = {(p["area"], p["name"]): p for p in everyone if any(r["body"] == "Governor" for r in p["roles"])}
    assert any(r["body"] == "Governor" and r["start"] == "2015-01-20" for r in governors[("TX", "Greg Abbott")]["roles"])
    assert any(r["body"] == "Governor" and r["start"] == "2019-01-07" for r in governors[("CA", "Gavin Newsom")]["roles"])
    assert held(governors[("NY", "Andrew Cuomo")], "Governor", "2011-01-01", "2021-08-23")


@built
def test_real_prime_ministers_carry_the_title_link_py_looks_for(by_id, everyone):
    past = {"uk:10777": ("2010-05-11", "2016-07-13"), "uk:10426": ("2016-07-13", "2019-07-24"), "uk:10999": ("2019-07-24", "2022-09-06"),
            "uk:24941": ("2022-09-06", "2022-10-25"), "uk:25428": ("2022-10-25", "2024-07-05")}   # Cameron, May, Johnson, Truss, Sunak
    for pid, (start, end) in past.items():
        assert held(by_id[pid], "UK Government", start, end, title="Prime Minister"), pid
    assert any(r["title"] == "Prime Minister" and r["start"] == "2024-07-05" for r in by_id["uk:25353"]["roles"])     # Keir Starmer
    terms = sorted((r["start"], r["end"]) for p in everyone for r in p["roles"] if r["title"] == "Prime Minister")
    assert sum(1 for _, end in terms if end == "") <= 1                                            # one Prime Minister at a time
    assert all(a[1] == b[0] for a, b in zip(terms, terms[1:])), terms                              # each hands over to the next
    assert not any(r["body"] == P.GOVERNMENT and not r["title"] for p in everyone for r in p["roles"])
    assert not any(r["title"].startswith("The ") for p in everyone for r in p["roles"])
    linker = Linker(everyone, aliases={})
    assert linker.match("Boris Johnson", "US", on="2021-03-01") == "uk:10999"                      # a foreign leader, linked by the title
    assert linker.match("The Prime Minister", "UK") is None                                        # an office is not a name


@built
def test_real_uk_members(by_id, shards):
    cameron = by_id["uk:10777"]
    assert cameron["name"] == "Lord Cameron of Chipping Norton" and "David Cameron" in cameron["aliases"]
    assert held(cameron, "House of Commons", "2001-06-07", "2016-09-12", district="Witney", area="England", party="Con")
    corbyn = by_id["uk:10133"]
    assert any(r["district"] == "Islington North" and r["party"] == "Lab" and r["end"] == "2020-10-28" for r in corbyn["roles"])
    hoyle = by_id["uk:10295"]
    assert any(r["party"] == "Oth" and r["district"] == "Chorley" for r in hoyle["roles"])        # the Speaker
    sturgeon = by_id["uk:14105"]
    assert (sturgeon["body"], sturgeon["level"], sturgeon["area"], sturgeon["district"], sturgeon["party"]) == (
        "Scottish Parliament", "devolved", "Scotland", "Glasgow Southside", "SNP")
    oneill = by_id["uk:13915"]
    assert (oneill["body"], oneill["area"], oneill["party"], oneill["district"]) == ("Northern Ireland Assembly", "Northern Ireland", "SF", "Mid Ulster")
    assert all(p["area"] == "" and p["district"] == "" for p in shards["uk-lords"])                # peers sit for no place
    assert all(p["links"][0]["url"] == f"https://www.theyworkforyou.com/mp/{p['id'][3:]}" for name in ("uk-commons", "uk-lords", "uk-devolved")
               for p in shards[name])
    starmer = by_id["uk:25353"]
    assert {"label": "UK Parliament", "url": "https://members.parliament.uk/member/4514"} in starmer["links"]


# ---------------------------------------------------------------- config/cabinet.yml and config/governors.yml themselves

DEPARTMENTS = {f"Department of {d}" for d in ("State", "the Treasury", "Defense", "Justice", "the Interior", "Agriculture", "Commerce", "Labor", "Health and Human Services",
                                              "Housing and Urban Development", "Transportation", "Energy", "Education", "Veterans Affairs", "Homeland Security")}


def listed_heads():
    """Every role in cabinet.yml as (department, start, end, title, name, president); an open end is a far-off day."""
    return [(r["department"], P.iso_date(r["start"]), P.iso_date(r["end"]) or "9999-12-31", r["title"], row["name"], r["president"])
            for row in P.read_list(P.CABINET_FILE) for r in row["roles"]]


def test_the_real_lists_have_no_mistakes():
    for path, body in ((P.CABINET_FILE, P.CABINET), (P.GOVERNORS_FILE, "Governor")):
        rows = P.read_list(path)
        assert {row.get("name"): wrong for row in rows for wrong in [P.listed_roles(row, body)[1]] if wrong} == {}
        assert len({row["name"] for row in rows}) == len(rows)
    order = [P.place_key(P.sort_name(row["name"])) for row in P.read_list(P.CABINET_FILE)]
    assert order == sorted(order), next((a, b) for a, b in zip(order, order[1:]) if a > b)               # by surname, so a row is easy to find


def test_the_real_cabinet_list_is_whole_and_agrees_with_itself():
    heads = listed_heads()
    assert DEPARTMENTS <= {h[0] for h in heads}
    by_department = {d: sorted(h[1:] for h in heads if h[0] == d) for d in {h[0] for h in heads}}
    for department, rows in by_department.items():
        for (start, end, title, name, _), (start_2, _, title_2, name_2, _) in zip(rows, rows[1:]):
            # two people in one post at once is a mistyped date. Mick Mulvaney kept the budget office while Russell Vought ran it for him.
            assert end <= start_2 or {name, name_2} == {"Mick Mulvaney", "Russell Vought"}, (department, name, end, name_2, start_2)
            if department in DEPARTMENTS:                      # a longer gap than any there has been means somebody is missing
                assert P.days_apart(end, start_2) <= 124, (department, name, end, name_2, start_2)
    for department, start, end, title, name, _ in heads:
        assert not title.startswith("Acting ") or P.days_apart(start, min(end, TODAY)) >= 90, (name, title)      # shorter spells are left out
    assert all(start >= "2009-01-20" for _, start, *_ in heads) and all(end >= "2016-01-01" for _, _, end, *_ in heads)


@built
def test_real_cabinet_roles_fall_within_the_president_s_time(by_id):
    terms = {name: [(r["start"], r["end"] or "9999-12-31") for r in by_id[pid]["roles"] if r["body"] == "President"]
             for name, pid in (("Barack Obama", "us:O000167"), ("Donald Trump", "us:wdQ22686"), ("Joe Biden", "us:B000444"))}
    for department, start, end, title, name, president in listed_heads():
        assert any(a <= start and end <= b for a, b in terms[president]), (name, title, president, start, end)


@built
def test_real_roster_and_lists_agree(by_id, everyone):
    """Everyone on the lists is in the roster once, with every role, whether under an id the sources gave or one of our own."""
    named = Counter(name_key(p["name"]) for p in everyone if p["country"] == "US" and any(r["body"] == P.CABINET for r in p["roles"]))
    assert [n for n, k in named.items() if k > 1] == []
    for row in P.read_list(P.CABINET_FILE):
        assert not row.get("is") or row["is"] in by_id, row["name"]
        person = by_id.get(row.get("is") or f"us:cab-{P.name_slug(row['name'])}")
        assert person, f"{row['name']} has no record: run people.py again, or write `is:` if they are in the roster under another id"
        for role in row["roles"]:
            assert held(person, P.CABINET, P.iso_date(role["start"]), P.iso_date(role["end"]), title=role["title"]), (row["name"], role["title"])
        assert all(pid in by_id for pid in row.get("not") or []), row["name"]
    assert len([p for p in everyone if p["body"] == P.CABINET and p["current"]]) >= 15                           # a full Cabinet, give or take a vacancy


@built
def test_real_cabinet_members(by_id, everyone):
    kennedy = by_id["us:cab-robert-f-kennedy-jr"]
    assert (kennedy["name"], kennedy["level"], kennedy["body"], kennedy["area"], kennedy["district"]) == ("Robert F. Kennedy Jr.", "national", "US Cabinet", "", "")
    assert any(r["title"] == "Secretary of Health and Human Services" and r["start"] == "2025-02-13" for r in kennedy["roles"])
    rubio = by_id["us:R000595"]
    assert [(r["body"], r["title"]) for r in rubio["roles"]][:2] == [("US Senate", ""), ("US Cabinet", "Secretary of State")] and rubio["party"] == "R"
    assert held(by_id["usst:60943317-fcc2-4cdf-be4e-54c6335483f6"], "Governor", "2016-12-15", "2024-12-15", area="ND")              # Doug Burgum keeps his years as governor
    assert held(by_id["us:Z000018"], "US Cabinet", "2017-03-01", "2019-01-02") and by_id["us:Z000018"]["body"] == "US House"        # Ryan Zinke went back to the House
    linker = Linker(everyone)                                                                                                  # with the real aliases.yml
    for printed in ("Robert F. Kennedy Jr.", "Robert F. Kennedy, Jr.", "Robert. F. Kennedy Jr.", "Robert Kennedy Jr.", "RFK Jr.", "Secretary Robert F. Kennedy Jr."):
        assert linker.match(printed, "US", on="2025-06-01") == kennedy["id"], printed
    for printed in ("Robert F. Kennedy", "Robert Kennedy", "Bobby Kennedy", "RFK", "Kennedy", "Robert F. Kennedy Sr.", "Robert F. Kennedy III"):    # his father, his son, or nobody in particular
        assert linker.match(printed, "US", on="2025-06-01") is None and not linker.national_namesake(printed, "US"), printed
    for printed, on, pid in (("Marco Rubio", "2016-02-01", "us:R000595"), ("Marco Rubio", "2025-08-01", "us:R000595"), ("John Kelly", "2018-02-01", "us:cab-john-kelly"),
                             ("Kristi Noem", "2017-05-01", "us:N000184"), ("Kristi Noem", "2021-05-01", "usst:e76e3662-0567-4615-9142-655989f08ff4"),
                             ("Kristi Noem", "2025-05-01", "usst:e76e3662-0567-4615-9142-655989f08ff4"), ("Marty Walsh", "2022-05-01", "usst:c5d2b098-b520-48a3-956e-98710ac0baec"),
                             ("Deb Haaland", "2022-05-01", "us:H001080"), ("Hillary Clinton", "2016-05-01", None)):
        assert linker.match(printed, "US", on=on) == pid, (printed, on)

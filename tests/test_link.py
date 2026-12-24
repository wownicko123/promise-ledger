"""Tying a printed name to a person (pipeline/link.py). Every roster here is constructed for the test."""
from link import Linker
from sample import person

SENATOR = person("us:S1", "José Álvarez", "US Senate", area="TX", aliases=["Joe Alvarez"])
US_CARTER = person("us:H1", "Alex Carter", "US House", area="OH", district="OH-3")
UK_CARTER = person("uk:1", "Alex Carter", "House of Commons", country="UK", party="Lab", area="England", district="Barchester")
PRESIDENT = person("us:P1", "Pat Leaderman", "President", party="D", start="2021-01-20")
PM = person("uk:2", "Priya Minister", "House of Commons", country="UK", party="Con", area="England", district="Casterbridge",
            roles=[{"body": "House of Commons", "party": "Con", "area": "England", "district": "Casterbridge", "start": "2015-05-08", "end": "", "title": ""},
                   {"body": "UK Government", "party": "Con", "area": "", "district": "", "start": "2022-10-25", "end": "2024-07-05", "title": "Prime Minister"}])
TX_REP = person("usst:tx1", "Sam Statehouse", "Texas House", level="state", area="TX", district="12")
OK_REP = person("usst:ok1", "Sam Statehouse", "Oklahoma House", level="state", area="OK", district="7")
MSP = person("uk:3", "Morag Holyrood", "Scottish Parliament", level="devolved", country="UK", party="SNP", area="Scotland", district="Glen")


def linker(*people, aliases=None):
    return Linker(list(people), aliases or {})


def test_a_unique_national_name_links_despite_titles_accents_and_suffixes():
    lk = linker(SENATOR, US_CARTER, PRESIDENT)
    for printed in ("José Álvarez", "Jose Alvarez", "Sen. Jose Alvarez", "U.S. Sen. JOSE ALVAREZ", "Jose Alvarez (R-Texas)"):
        assert lk.match(printed, "US") == "us:S1", printed
    assert lk.match("Joe Alvarez", "US") == "us:S1"                # a name the roster records as an alternative
    assert lk.match("Maria Alvarez", "US") is None                 # a different person
    assert lk.match("", "US") is None


def test_surname_alone_never_links():
    lk = linker(SENATOR, PRESIDENT)                                # each surname is unique in this roster
    for printed in ("Alvarez", "Sen. Alvarez", "Leaderman", "President Leaderman", "Mr. Leaderman"):
        assert lk.match(printed, "US") is None, printed


def test_same_name_in_two_countries_goes_to_the_record_s_own_country():
    lk = linker(US_CARTER, UK_CARTER)
    assert lk.match("Alex Carter", "US") == "us:H1"
    assert lk.match("Alex Carter", "UK") == "uk:1"
    assert lk.match("Alex Carter", "") is None                     # no country on the record: not sure, so no link
    assert lk.ambiguous["alex carter"] == 1


def test_a_foreign_name_links_only_for_heads_of_government():
    lk = linker(SENATOR, PRESIDENT, PM, UK_CARTER)
    assert lk.match("Pat Leaderman", "UK") == "us:P1"              # UK fact-checkers do check a US President
    assert lk.match("Priya Minister", "US") == "uk:2"              # and US ones a Prime Minister
    assert lk.match("Jose Alvarez", "UK") is None                  # but a senator named in a UK record is not assumed
    assert lk.match("Alex Carter", "US") is None


def test_a_state_legislator_needs_the_area():
    lk = linker(TX_REP, OK_REP, SENATOR)
    assert lk.match("Sam Statehouse", "US") is None                # thousands of legislators: a bare name is not enough
    assert lk.match("Sam Statehouse", "US", "TX") == "usst:tx1"
    assert lk.match("Sam Statehouse", "US", "OK") == "usst:ok1"
    assert lk.match("Sam Statehouse", "US", "CA") is None
    assert lk.match("Sam Statehouse", "UK", "TX") is None          # right state, wrong country


def test_a_devolved_member_needs_the_nation():
    lk = linker(MSP)
    assert lk.match("Morag Holyrood", "UK") is None
    assert lk.match("Morag Holyrood", "UK", "Scotland") == "uk:3"
    assert lk.match("Morag Holyrood", "UK", "Wales") is None


def test_the_alias_file_decides_outright_but_only_for_real_ids():
    lk = linker(SENATOR, PRESIDENT, aliases={"The Texas Senator": "us:S1", "Old Nickname": "us:GONE", "Leaderman": "us:P1"})
    assert lk.match("the texas senator", "US") == "us:S1"
    assert lk.match("The Texas Senator", "UK") == "us:S1"          # hand-checked, so the country does not matter
    assert lk.match("Leaderman", "US") == "us:P1"                  # the one way a single word can link: someone checked it by hand
    assert lk.match("Old Nickname", "US") is None                  # points at nobody in the roster
    assert "old nickname" not in lk.aliases


def test_two_national_candidates_with_one_name_are_left_unlinked():
    twin = person("us:H2", "Alex Carter", "US Senate", area="NV")
    lk = linker(US_CARTER, twin)
    assert lk.match("Alex Carter", "US") is None
    assert lk.match("Rep. Alex Carter", "US", "OH") is None        # even the state does not make a national name safe
    assert lk.ambiguous["alex carter"] == 2


def test_a_national_name_shared_with_a_legislator_in_the_named_state_is_ambiguous():
    namesake = person("usst:tx9", "Alex Carter", "Texas Senate", level="state", area="TX", district="4")
    lk = linker(US_CARTER, namesake)
    assert lk.match("Alex Carter", "US") is None                   # a namesake sits in another state: the name alone cannot say who
    assert lk.match("Alex Carter", "US", "OH") == "us:H1"
    assert lk.match("Alex Carter", "US", "TX") is None             # Texas is named: it could be either
    assert lk.ambiguous["alex carter"] == 2


def test_dates_separate_namesakes_from_different_eras():
    old = person("us:H3", "Robin Eras", "US House", area="IA", district="IA-1", start="1995-01-04", end="2003-01-03")
    new = person("us:H4", "Robin Eras", "US House", area="GA", district="GA-2", start="2021-01-03")
    lk = linker(old, new)
    assert lk.match("Robin Eras", "US", on="2024-03-01") == "us:H4"
    assert lk.match("Robin Eras", "US", on="2001-06-01") == "us:H3"
    assert lk.match("Robin Eras", "US") is None                    # undated: both could be meant


def test_a_single_word_name_is_never_indexed():
    mononym = person("us:H5", "Cher", "US House", area="CA", district="CA-1", aliases=["Madonna"])
    lk = linker(mononym)
    assert lk.match("Cher", "US") is None and lk.match("Madonna", "US") is None
    assert not lk.index

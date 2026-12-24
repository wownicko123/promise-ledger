"""Figures in statements, the series they refer to, periods and the tolerance rule (pipeline/figures.py).

The module is figures.py, not numbers.py: a file called numbers.py beside numpy's caller would be
imported in place of Python's own `numbers` module. Every statement and series here is invented.
"""
import datetime as dt
import subprocess
import sys
from pathlib import Path

import pytest

import figures as F


def found(text):
    return [(f["kind"], f["value"], f["unit"]) for f in F.find_figures(text)]


@pytest.mark.parametrize("text,expected", [
    # ---- percentages
    ("Invented inflation is 4.2%.", [("percent", 4.2, "%")]),
    ("Invented inflation is 4.2 per cent.", [("percent", 4.2, "%")]),
    ("It was 11 percent and is now 3pc.", [("percent", 11.0, "%"), ("percent", 3.0, "%")]),
    ("Five per cent, then twenty-five percent.", [("percent", 5.0, "%"), ("percent", 25.0, "%")]),
    ("Growth of -0.3% then minus 2 per cent.", [("percent", -0.3, "%"), ("percent", -2.0, "%")]),
    ("Between 3 and 4 per cent.", [("percent", 3.0, "%"), ("percent", 4.0, "%")]),
    ("A rise of 2 percentage points, or 25 basis points.", [("points", 2.0, "pp"), ("points", 0.25, "pp")]),
    ("In 2023 and 4 per cent growth.", [("percent", 4.0, "%")]),
    # ---- money
    ("We spent £1.5bn.", [("money", 1.5e9, "GBP")]),
    ("That is £350 million a week.", [("money", 3.5e8, "GBP")]),
    ("A $2 trillion package and US$3bn more.", [("money", 2e12, "USD"), ("money", 3e9, "USD")]),
    ("It costs $1,200 or £5m or £40k.", [("money", 1200.0, "USD"), ("money", 5e6, "GBP"), ("money", 4e4, "GBP")]),
    ("20 billion pounds, ten million dollars.", [("money", 2e10, "GBP"), ("money", 1e7, "USD")]),
    ("About 50p a litre and 99 cents a gallon.", [("money", 0.5, "GBP"), ("money", 0.99, "USD")]),
    ("$15 an hour is the invented wage.", [("money", 15.0, "USD")]),
    ("I would not give a pound for it.", []),
    # ---- counts
    ("40,000 more nurses.", [("count", 40000.0, "")]),
    ("13 million people and 1.2m homes and 40k jobs.", [("count", 1.3e7, ""), ("count", 1.2e6, ""), ("count", 4e4, "")]),
    ("Two million jobs, a hundred thousand troops.", [("count", 2e6, ""), ("count", 1e5, "")]),
    ("Half a million homes; a quarter of a million people.", [("count", 5e5, ""), ("count", 2.5e5, "")]),
    ("Two and a half million invented pensioners.", [("count", 2.5e6, "")]),
    ("Three hundred and five MPs voted.", [("count", 305.0, "")]),
    ("Between 10-15 people came.", [("count", 10.0, ""), ("count", 15.0, "")]),
    ("We hired 2000 more nurses.", [("count", 2000.0, "")]),
    ("I am sure, and I am told, that 7 invented things happened.", [("count", 7.0, "")]),
    # ---- shares and multiples
    ("One in five children; 1 in 4 pensioners.", [("ratio", 0.2, "ratio"), ("ratio", 0.25, "ratio")]),
    ("9 out of 10 invented dentists.", [("ratio", 0.9, "ratio")]),
    ("Half of all pensioners and two thirds of pupils.", [("ratio", 0.5, "ratio"), ("ratio", 2 / 3, "ratio")]),
    ("Invented crime has doubled.", [("multiple", 2.0, "x")]),
    ("Invented waiting lists halved and costs trebled.", [("multiple", 0.5, "x"), ("multiple", 3.0, "x")]),
    ("A tenfold rise, three times as many, twice the rate.", [("multiple", 10.0, "x"), ("multiple", 3.0, "x"), ("multiple", 2.0, "x")]),
    # ---- not figures: years, dates, times, ordinals, labels, codes, vague amounts
    ("In 2024 more people used invented food banks than in 2019.", []),
    ("Since 2010 and by 2030.", []),
    ("On 29 March 2017 and on May 5, 2024.", []),
    ("The 2023-24 invented budget.", []),
    ("At 10:30 on Channel 4, 24/7.", []),
    ("He came 1st, then 3rd; it was the 1990s.", []),
    ("Article 50, Section 21, Title 42 and Number 10.", []),
    ("COVID-19, the G7, HS2 and the F-35.", []),
    ("An 18-week target, a 10-point plan and 16-year-olds.", []),
    ("The second half of the year.", []),
    ("We built 5 in 10 years.", [("count", 5.0, ""), ("count", 10.0, "")]),
    ("Millions of people and hundreds of thousands of homes.", []),
    ("A double standard on his behalf.", []),
    ("", []),
])
def test_figure_parsing(text, expected):
    got = found(text)
    assert len(got) == len(expected), got
    for (kind, value, unit), (ekind, evalue, eunit) in zip(got, expected):
        assert (kind, unit) == (ekind, eunit) and value == pytest.approx(evalue), got


def test_figure_carries_what_was_said_and_where():
    text = "Invented spending of £1.5bn."
    (f,) = F.find_figures(text)
    assert (f["number"], f["scale"], f["text"], text[f["start"]:f["end"]]) == (1.5, 1e9, "£1.5bn", "£1.5bn")
    assert F.has_figure(text) and not F.has_figure("Invented words with no figure, said in 2024.")


def test_numbers_in_prose_for_the_summary_check():
    got = [(t["value"], t["text"]) for t in F.number_tokens(
        "Of 12 fact-checks, five were rated False; 1,200 words; twenty-one in 2024; COVID-19; the 3rd; one; £2bn; two million; 4.5%")]
    assert got == [(12.0, "12"), (5.0, "five"), (1200.0, "1,200"), (21.0, "twenty-one"), (2024.0, "2024"), (2e9, "2bn"),
                   (2e6, "two million"), (4.5, "4.5")]
    assert F.number_tokens("I am the first one to say it.") == []


# ---------------------------------------------------------------- periods

@pytest.mark.parametrize("period,start,end", [
    ("2026-10-15", (2026, 10, 15), (2026, 10, 15)), ("2026-02", (2026, 2, 1), (2026, 2, 28)), ("2024-02", (2024, 2, 1), (2024, 2, 29)),
    ("2026-Q3", (2026, 7, 1), (2026, 9, 30)), ("2026-Q4", (2026, 10, 1), (2026, 12, 31)), ("2026", (2026, 1, 1), (2026, 12, 31))])
def test_period_bounds(period, start, end):
    assert F.period_bounds(period) == (dt.date(*start), dt.date(*end))


@pytest.mark.parametrize("bad", ["", None, "2026-13", "2026-Q5", "2026-02-30", "October 2026", "2026/10", "26-10"])
def test_bad_periods(bad):
    assert F.period_bounds(bad) is None


MONTHLY = {"key": "m", "country": "UK", "name": "Invented monthly rate", "units": "%", "frequency": "monthly", "page_url": "https://statistics.invented.example/m",
           "aliases": ["unemployment rate", "unemployment"], "caveats": "Invented.",
           "points": [["2025-09", 4.7], ["2025-10", 4.6], ["2026-08", 4.5], ["2026-09", 4.3], ["2026-10", 4.2], ["2026-11", 4.4]]}
QUARTERLY = {"key": "q", "country": "UK", "units": "thousand", "frequency": "quarterly", "points": [["2026-Q1", 31.4], ["2026-Q2", 33.0], ["2026-Q3", 32.8]]}
ANNUAL = {"key": "a", "country": "US", "units": "$ billion", "frequency": "annual", "points": [["2024", 1800.0], ["2025", 504.0]]}
DAILY = {"key": "d", "country": "US", "units": "$ per gallon", "frequency": "daily", "points": [["2026-11-27", 3.11], ["2026-11-30", 3.05], ["2026-12-01", 3.2]]}


def test_values_around_a_date():
    # a month's figure only counts once the month is over: on 30 November the newest usable one is October's
    assert F.published_before(MONTHLY, "2026-11-30") == ["2026-10", 4.2]
    assert F.published_before(MONTHLY, "2026-12-01") == ["2026-11", 4.4]
    assert F.published_before(MONTHLY, "2025-09-15") is None
    assert F.published_before(DAILY, "2026-11-30") == ["2026-11-30", 3.05]                    # a daily figure counts on its day
    assert F.published_before(QUARTERLY, "2026-08-10") == ["2026-Q2", 33.0]
    assert F.containing(MONTHLY, "2026-10-17") == ["2026-10", 4.2] and F.containing(MONTHLY, "2026-12-05") is None
    assert F.year_earlier(MONTHLY, "2026-10") == ["2025-10", 4.6] and F.year_earlier(MONTHLY, "2026-08") is None
    assert F.year_earlier(ANNUAL, "2025") == ["2024", 1800.0]
    assert F.latest(MONTHLY) == ["2026-11", 4.4] and F.latest({"points": []}) is None


@pytest.mark.parametrize("series,period,expected", [
    (MONTHLY, "2026-10", ["2026-10", 4.2]),            # the stated period itself
    (MONTHLY, "2026-10-17", ["2026-09", 4.3]),         # a day inside October: the last month finished by then
    (MONTHLY, "2026-12", ["2026-11", 4.4]),            # not out yet: the latest before it, one month back
    (MONTHLY, "2026", ["2026-11", 4.4]),               # a year: the latest month in it
    (QUARTERLY, "2026-08", ["2026-Q2", 33.0]),
    (ANNUAL, "2026-06", ["2025", 504.0]),
    (DAILY, "2026-11-29", ["2026-11-27", 3.11]),       # a weekend: the last trading day
])
def test_period_selection(series, period, expected):
    assert F.observation(series, period) == (expected, "")


@pytest.mark.parametrize("series,period,why", [
    (MONTHLY, "2027-06", "too far back"),              # the series stopped months before: no stand-in
    (MONTHLY, "2026-01", "too far back"),              # a gap in the series
    (MONTHLY, "2025-01", "no figure at or before"),
    (MONTHLY, "autumn 2026", "is not YYYY"),
    ({"points": []}, "2026", "no published figures"),
])
def test_period_selection_refuses(series, period, why):
    obs, reason = F.observation(series, period)
    assert obs is None and why in reason


# ---------------------------------------------------------------- tolerance and comparison

@pytest.mark.parametrize("claimed,agrees", [(4.2, True), (4.3, True), (4.35, True), (4.05, True), (4.4, False), (4.0, False), (2.0, False)])
def test_percentages_agree_within_015_points(claimed, agrees):
    out = F.compare(MONTHLY, claimed, "2026-10")
    assert out == {"series": "m", "claimed": claimed, "published": 4.2, "unit": "%", "period": "2026-10", "tolerance": 0.15, "agrees": agrees}


def test_tolerance_rule():
    assert F.tolerance_for({"units": "%", "points": [["2026", 4], ["2025", 5]]}, 4) == 0.5          # whole numbers: half a unit
    assert F.tolerance_for({"units": "percent of GDP", "points": [["2026", 84.93]]}, 84.93) == 0.15
    assert F.tolerance_for(QUARTERLY, 32.8) == pytest.approx(0.656)                                 # a level: 2% of the figure
    assert F.tolerance_for({"units": "people", "points": [["2026", 10]]}, 10) == 0.5                # never under half a unit
    assert F.tolerance_for({**QUARTERLY, "tolerance": 1.5}, 32.8) == 1.5                            # the series file's own wins
    assert F.tolerance_for({**MONTHLY, "tolerance": 0}, 4.2) == 0.0


def test_levels_agree_within_two_per_cent():
    assert F.compare(QUARTERLY, 33.0, "2026-Q3")["agrees"] is True                                  # 0.2 apart, tolerance 0.656
    assert F.compare(QUARTERLY, 34.0, "2026-Q3")["agrees"] is False
    out = F.compare(MONTHLY, 4.2, "2026-12")
    assert (out["period"], out["stated_period"], out["published"], out["agrees"]) == ("2026-11", "2026-12", 4.4, False)


def test_compare_refuses_what_it_cannot_reconcile():
    for series, claimed, period, why in [
            (QUARTERLY, 32800, "2026-Q3", "difference of units"),          # 32,800 against 32.8 (thousand)
            (ANNUAL, 0.5, "2025", "difference of units"),                  # 0.5 (trillion?) against 504 ($ billion)
            (MONTHLY, 0.042, "2026-10", "difference of units"),            # a fraction against a percentage
            (MONTHLY, 4.2, "2030-01", "too far back"),
            (MONTHLY, "4.2", "2026-10", "not a number"),
            (MONTHLY, float("nan"), "2026-10", "not a number")]:
        out = F.compare(series, claimed, period)
        assert out["agrees"] is None and why in out["reason"], out


@pytest.mark.parametrize("units,expected", [
    ("%", ("percent", 1.0, "")), ("percent, not seasonally adjusted", ("percent", 1.0, "")), ("% of GDP", ("percent", 1.0, "")),
    ("thousand", ("level", 1e3, "")), ("thousands of persons, seasonally adjusted", ("level", 1e3, "")), ("million", ("level", 1e6, "")),
    ("£ million, current prices", ("level", 1e6, "GBP")), ("$ billion", ("level", 1e9, "USD")), ("millions of dollars", ("level", 1e6, "USD")),
    ("dollars per gallon", ("level", 1.0, "USD")), ("£ per head", ("level", 1.0, "GBP")), ("index, 1982-84 = 100", ("level", 1.0, "")),
    ("police officers, headcount", ("level", 1.0, "")), ("", ("level", 1.0, ""))])
def test_series_units(units, expected):
    u = F.series_unit(units)
    assert (u["kind"], u["scale"], u["currency"]) == expected


@pytest.mark.parametrize("series,claimed,text,value", [
    (MONTHLY, 4.2, "Invented unemployment is 4.2 per cent.", 4.2),
    (MONTHLY, 4, "Invented unemployment is at 4, the lowest ever.", 4.0),                          # "per cent" left unsaid
    (QUARTERLY, 200000, "We built 200,000 invented homes.", 200.0),                                 # as said
    (QUARTERLY, 200, "We built 200,000 invented homes.", 200.0),                                    # already in the series' units
    (QUARTERLY, 1.5, "We built 1.5 million invented homes.", 1500.0),                               # "1.5" of "1.5 million"
    (ANNUAL, 1.8, "The invented deficit is 1.8 trillion dollars.", 1800.0),
    (ANNUAL, 504, "The invented deficit was $504bn.", 504.0),
    (DAILY, 3.05, "Invented petrol is $3.05 a gallon.", 3.05),
    (QUARTERLY, 2000, "We hired 2000 invented staff of all kinds.", 2.0),                           # read as a year by the figure rules, still found
])
def test_claimed_figure_is_put_into_the_series_units(series, claimed, text, value):
    got, why = F.resolve_claimed(series, claimed, text)
    assert why == "" and got == pytest.approx(value)


@pytest.mark.parametrize("series,claimed,text,why", [
    (MONTHLY, 3.9, "Invented unemployment is 4.2 per cent.", "is not in the statement"),            # a number nobody said
    (MONTHLY, 2, "Invented unemployment has doubled.", "is not in the statement"),                  # a multiple is not a level
    (QUARTERLY, 5, "Invented house building rose 5 per cent.", "not compared"),                     # a percentage against a level
    (MONTHLY, 2, "There are 2 million invented jobless.", "not compared"),                          # a head count against a rate
    (ANNUAL, 500, "The invented deficit is £500 billion.", "not compared"),                         # pounds against dollars
    (QUARTERLY, 3, "It cost £3 million to build them.", "not compared"),                            # money against a head count
    (QUARTERLY, 5, "We built 5 thousand invented homes and 5 million invented roads.", "cannot tell which"),
    (MONTHLY, "many", "Invented.", "not a number"),
])
def test_claimed_figure_is_refused_when_it_cannot_be_reconciled(series, claimed, text, why):
    got, reason = F.resolve_claimed(series, claimed, text)
    assert got is None and why in reason


# ---------------------------------------------------------------- which series a statement means

STORE = {"m": MONTHLY, "a": {**ANNUAL, "aliases": ["deficit", "budget deficit"], "name": "Invented US deficit"},
         "us-m": {**MONTHLY, "key": "us-m", "country": "US", "aliases": ["unemployment rate", "jobless rate"]}}


def keys(text, country="UK", date="2026-11-30"):
    return [s["key"] for s in F.find_series(text, STORE, country, date)]


def test_series_are_found_by_whole_word_aliases_in_the_interviews_country():
    (s,) = F.find_series("The invented unemployment rate is 4.2 per cent.", STORE, "UK", "2026-11-30")
    assert s == {"key": "m", "name": "Invented monthly rate", "units": "%", "page_url": "https://statistics.invented.example/m",
                 "at_date": ["2026-10", 4.2], "year_earlier": ["2025-10", 4.6], "latest": ["2026-11", 4.4], "caveats": "Invented."}
    assert keys("Invented Unemployment-Rate figures are 4%.") == ["m"]                             # case and punctuation aside
    assert keys("The unemployed number 4 million.") == []                                           # "unemployed" is not "unemployment"
    assert keys("The invented deficit is $500bn.") == []                                            # a US series, a UK interview
    assert keys("The invented deficit is $500bn.", country="US") == ["a"]
    assert keys("The jobless rate is 6%.", country="US") == ["us-m"]


def test_the_other_country_only_when_the_statement_names_it():
    assert keys("In America the unemployment rate is 6%, here it is 4%.") == ["m", "us-m"]
    assert keys("The U.S. unemployment rate is 6%.") == ["m", "us-m"]
    assert keys("The US deficit is $500bn.") == ["a"]
    assert keys("Tell us the unemployment rate.") == ["m"]                                          # "us" the pronoun names nobody
    assert keys("The British unemployment rate is 4%.", country="US") == ["m", "us-m"]
    assert keys("The unemployment rate is 4%.", country="") == []                                   # country unknown and none named
    assert F.countries_named("Britain and the United States") == {"UK", "US"}


def test_series_files_are_loaded_by_key(tmp_path):
    import json
    folder = tmp_path / "series"
    folder.mkdir()
    (folder / "m.json").write_text(json.dumps(MONTHLY))
    (folder / "broken.json").write_text("{not json")
    (folder / "nokey.json").write_text("{}")
    assert list(F.load_series(tmp_path)) == ["m"] and F.load_series(tmp_path / "nowhere") == {}


def test_the_module_does_not_shadow_pythons_own_numbers_module():
    pipeline = Path(F.__file__).parent
    assert not (pipeline / "numbers.py").exists()
    code = "import sys; sys.path.insert(0, sys.argv[1]); import numbers, figures; assert hasattr(numbers, 'Integral')"
    assert subprocess.run([sys.executable, "-c", code, str(pipeline)]).returncode == 0
